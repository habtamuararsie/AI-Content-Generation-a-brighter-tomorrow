"""Gemini API & Placeholder narration providers.

By default (and whenever `allow_paid_api` is False), the pipeline uses
`PlaceholderNarrationProvider` so you can build and review the radio cut
offline with zero API calls or cost.
"""

from __future__ import annotations

import io
import math
import re
import struct
import time
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pipeline.config import PipelineConfig
from pipeline.logger import (
    ModelCallLogContext,
    RunLogEntry,
    prompt_digest_metadata,
    resolve_model_call_context,
    safe_append_run_log,
)
from pipeline.retry import (
    NonRetryableError,
    RetryableError,
    classify_http_status,
    parse_retry_after,
    run_with_retry,
)

_TRANSIENT_TRANSPORT_CLASS_NAMES = {
    "TimeoutException",
    "ConnectTimeout",
    "ReadTimeout",
    "WriteTimeout",
    "PoolTimeout",
    "ConnectError",
    "NetworkError",
    "TransportError",
    "RemoteProtocolError",
    "CloseError",
    "Timeout",
}
_STATUS_CODE_RE = re.compile(
    r"(?:^|[\s(:=])(400|401|403|404|408|422|429|5\d{2})\b"
)


def _is_transient_transport_exception(err: Exception) -> bool:
    if isinstance(err, (TimeoutError, ConnectionError)):
        return True
    return any(cls.__name__ in _TRANSIENT_TRANSPORT_CLASS_NAMES for cls in type(err).__mro__)


def _parse_google_retry_delay(delay_value: Any) -> float | None:
    if not isinstance(delay_value, str):
        return None
    raw = delay_value.strip().lower()
    if raw.endswith("ms"):
        try:
            ms = float(raw[:-2])
            return ms / 1000.0 if ms > 0 else None
        except ValueError:
            return None
    if raw.endswith("s"):
        try:
            sec = float(raw[:-1])
            return sec if sec > 0 else None
        except ValueError:
            return None
    return None


def _extract_gemini_retry_delay(err: Exception) -> float | None:
    response = getattr(err, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        retry_after = parse_retry_after(headers.get("Retry-After") or headers.get("retry-after"))
        if retry_after is not None:
            return retry_after

    details = getattr(err, "details", None)
    if isinstance(details, dict):
        detail_items = details.get("details")
        if not isinstance(detail_items, list) and isinstance(details.get("error"), dict):
            detail_items = details["error"].get("details")
        if isinstance(detail_items, list):
            for item in detail_items:
                if isinstance(item, dict) and "retryDelay" in item:
                    parsed = _parse_google_retry_delay(item.get("retryDelay"))
                    if parsed is not None:
                        return parsed
    return None


def _extract_http_status_code(err: Exception) -> int | None:
    for attr in ("code", "status_code"):
        val = getattr(err, attr, None)
        if isinstance(val, int) and not isinstance(val, bool) and 100 <= val < 600:
            return val
    response = getattr(err, "response", None)
    resp_code = getattr(response, "status_code", None)
    if isinstance(resp_code, int) and not isinstance(resp_code, bool) and 100 <= resp_code < 600:
        return resp_code
    details = getattr(err, "details", None)
    if isinstance(details, dict):
        for candidate in (
            details.get("code"),
            details.get("error", {}).get("code") if isinstance(details.get("error"), dict) else None,
        ):
            if isinstance(candidate, int) and not isinstance(candidate, bool) and 100 <= candidate < 600:
                return candidate
    match = _STATUS_CODE_RE.search(str(err))
    return int(match.group(1)) if match else None


def _classify_gemini_exception(err: Exception) -> Exception:
    if isinstance(err, (RetryableError, NonRetryableError)):
        return err
    if _is_transient_transport_exception(err):
        return RetryableError(f"Transient Gemini network/timeout error: {err}")

    status_code = _extract_http_status_code(err)
    retry_after = _extract_gemini_retry_delay(err)
    provider_status = getattr(err, "status", None)
    details = getattr(err, "details", None)
    msg = getattr(err, "message", None) or str(err)

    if status_code is not None:
        return classify_http_status(
            status_code,
            str(msg),
            retry_after_sec=retry_after,
            provider_status=str(provider_status) if provider_status else None,
            payload=details,
        )

    upper_status = str(provider_status or "").strip().upper()
    if upper_status in {"UNAVAILABLE", "DEADLINE_EXCEEDED", "ABORTED"}:
        return RetryableError(f"Transient Gemini status {upper_status}: {msg}", retry_after_sec=retry_after)
    if upper_status == "RESOURCE_EXHAUSTED":
        return classify_http_status(
            429,
            str(msg),
            retry_after_sec=retry_after,
            provider_status=upper_status,
            payload=details,
        )
    if upper_status in {"INVALID_ARGUMENT", "UNAUTHENTICATED", "PERMISSION_DENIED", "NOT_FOUND"}:
        return NonRetryableError(f"Non-retryable Gemini status {upper_status}: {msg}")

    return err


# _ALLOWED_GEMINI_FINISH_REASONS = {"", "STOP", "FINISH_REASON_UNSPECIFIED"}
_ALLOWED_GEMINI_FINISH_REASONS = {"STOP"}
_SUPPORTED_PCM_BASE_MIMES = {"audio/pcm", "audio/l16", "audio/raw"}
_SUPPORTED_WAV_BASE_MIMES = {"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"}
_EXPECTED_AUDIO_SAMPLE_RATE = 24000
_EXPECTED_AUDIO_CHANNELS = 1
_EXPECTED_AUDIO_SAMPLE_WIDTH = 2


def _normalize_enum_or_str(value: Any) -> str:
    if value is None:
        return ""
    raw = getattr(value, "value", value)
    return str(raw).strip().upper()


def _normalize_audio_mime(mime_type: Any) -> tuple[str, tuple[tuple[str, str], ...]]:
    raw = str(mime_type or "").strip()
    if not raw:
        return "", ()
    segments = [seg.strip().lower() for seg in raw.split(";") if seg.strip()]
    base = segments[0]
    params: list[tuple[str, str]] = []
    for seg in segments[1:]:
        if "=" in seg:
            key, val = seg.split("=", 1)
            params.append((key.strip(), val.strip()))
    params.sort()
    return base, tuple(params)


def _validate_wav_bytes(wav_bytes: bytes, model_name: str) -> None:
    if len(wav_bytes) < 12 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned invalid WAV header."
        )
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            frames = wf.readframes(nframes)
    except (wave.Error, EOFError, struct.error, OSError) as exc:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned invalid WAV framing: {exc}"
        ) from exc

    if channels < 1 or sampwidth < 1 or framerate <= 0 or nframes <= 0:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned empty or malformed WAV parameters."
        )
    if (
        channels != _EXPECTED_AUDIO_CHANNELS
        or sampwidth != _EXPECTED_AUDIO_SAMPLE_WIDTH
        or framerate != _EXPECTED_AUDIO_SAMPLE_RATE
    ):
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned incompatible WAV format "
            f"({channels}ch, {sampwidth * 8}-bit, {framerate}Hz); expected "
            f"{_EXPECTED_AUDIO_CHANNELS}ch, {_EXPECTED_AUDIO_SAMPLE_WIDTH * 8}-bit, "
            f"{_EXPECTED_AUDIO_SAMPLE_RATE}Hz."
        )
    expected_bytes = nframes * channels * sampwidth
    if len(frames) != expected_bytes:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned truncated WAV audio "
            f"(expected {expected_bytes} frame bytes, got {len(frames)})."
        )
    if round(nframes / float(framerate), 3) <= 0.0:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned zero-duration WAV audio."
        )


def _validate_pcm_alignment(pcm_bytes: bytes, model_name: str) -> None:
    if len(pcm_bytes) < _EXPECTED_AUDIO_SAMPLE_WIDTH or len(pcm_bytes) % _EXPECTED_AUDIO_SAMPLE_WIDTH != 0:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned invalid or misaligned 16-bit PCM audio "
            f"({len(pcm_bytes)} bytes)."
        )


def _validate_pcm_bytes(pcm_bytes: bytes, model_name: str) -> None:
    _validate_pcm_alignment(pcm_bytes, model_name)
    nframes = len(pcm_bytes) // _EXPECTED_AUDIO_SAMPLE_WIDTH
    if round(nframes / float(_EXPECTED_AUDIO_SAMPLE_RATE), 3) <= 0.0:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned zero-duration PCM audio."
        )


def _extract_and_validate_tts_audio(response: Any, model_name: str) -> tuple[bytes, bool]:
    """Validate Gemini TTS candidate completion, merge compatible parts, and verify audio.

    Returns ``(audio_bytes, is_wav)`` so callers never wrap an existing WAV container twice.
    """
    prompt_feedback = getattr(response, "prompt_feedback", None)
    block_reason = _normalize_enum_or_str(getattr(prompt_feedback, "block_reason", None))
    if block_reason and block_reason != "BLOCK_REASON_UNSPECIFIED":
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) blocked prompt (block_reason={block_reason})."
        )

    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned no candidates."
        )
    if len(candidates) != 1:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned {len(candidates)} candidates; "
            "expected 1 candidate."
        )

    wav_parts: list[bytes] = []
    pcm_parts: list[tuple[bytes, tuple[str, tuple[tuple[str, str], ...]]]] = []

    candidate = candidates[0]
    finish_reason = _normalize_enum_or_str(getattr(candidate, "finish_reason", None))
    continuation_token = getattr(candidate, "continuation_token", None)
    if continuation_token or finish_reason == "CONTINUATION":
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned an incomplete continuation response "
            f"(finish_reason={finish_reason or 'CONTINUATION'}); refusing partial audio."
        )
    if finish_reason not in _ALLOWED_GEMINI_FINISH_REASONS:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) did not finish cleanly "
            f"(finish_reason={finish_reason})."
        )

    content = getattr(candidate, "content", None)
    for part in getattr(content, "parts", None) or []:
        inline = getattr(part, "inline_data", None)
        if inline is None:
            continue
        raw_data = getattr(inline, "data", None)
        if raw_data is None or len(raw_data) == 0:
            raise NonRetryableError(
                f"Gemini TTS ({model_name}) returned an empty inline_data audio part."
            )
        chunk = bytes(raw_data)
        base_mime, mime_params = _normalize_audio_mime(getattr(inline, "mime_type", None))
        is_riff_wave = len(chunk) >= 12 and chunk[:4] == b"RIFF" and chunk[8:12] == b"WAVE"
        is_wav_decl = base_mime in _SUPPORTED_WAV_BASE_MIMES

        if is_wav_decl or (is_riff_wave and base_mime not in _SUPPORTED_PCM_BASE_MIMES):
            if not is_riff_wave:
                raise NonRetryableError(
                    f"Gemini TTS ({model_name}) declared WAV mime_type '{base_mime}' "
                    "without a valid RIFF/WAVE header."
                )
            wav_parts.append(chunk)
            continue

        if base_mime and base_mime not in _SUPPORTED_PCM_BASE_MIMES:
            raise NonRetryableError(
                f"Unsupported Gemini TTS audio mime_type '{base_mime}'. "
                "Expected raw PCM or WAV."
            )

        param_map = dict(mime_params)
        if "rate" in param_map and param_map["rate"] != str(_EXPECTED_AUDIO_SAMPLE_RATE):
            raise NonRetryableError(
                f"Unsupported Gemini TTS PCM sample rate '{param_map['rate']}'; "
                f"expected {_EXPECTED_AUDIO_SAMPLE_RATE} Hz."
            )
        if "channels" in param_map and param_map["channels"] != str(_EXPECTED_AUDIO_CHANNELS):
            raise NonRetryableError(
                f"Unsupported Gemini TTS PCM channel count '{param_map['channels']}'; expected mono."
            )
        if "endianness" in param_map and param_map["endianness"] != "little-endian":
            raise NonRetryableError(
                f"Unsupported Gemini TTS PCM endianness '{param_map['endianness']}'."
            )

        _validate_pcm_alignment(chunk, model_name)
        pcm_parts.append((chunk, (base_mime, mime_params)))

    if wav_parts and pcm_parts:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned mixed WAV and PCM parts; refusing ambiguous concatenation."
        )
    if len(wav_parts) > 1:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned {len(wav_parts)} WAV parts; "
            "refusing unsafe concatenation of complete WAV containers."
        )
    if wav_parts:
        _validate_wav_bytes(wav_parts[0], model_name)
        return wav_parts[0], True

    if not pcm_parts:
        raise NonRetryableError(
            f"Gemini TTS ({model_name}) returned no audio payload."
        )

    if len(pcm_parts) > 1:
        first_fmt = pcm_parts[0][1]
        for _, fmt in pcm_parts[1:]:
            if fmt != first_fmt:
                raise NonRetryableError(
                    f"Gemini TTS ({model_name}) returned incompatible PCM audio parts: "
                    f"{first_fmt} vs {fmt}."
                )

    merged_pcm = b"".join(chunk for chunk, _ in pcm_parts)
    _validate_pcm_bytes(merged_pcm, model_name)
    return merged_pcm, False


_GEMINI_TTS_PRICING_CUTOFF_UTC = datetime(2027, 1, 1, tzinfo=timezone.utc)


def _as_nonneg_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _extract_modality_counts(details: Any) -> dict[str, int] | None:
    if not isinstance(details, (list, tuple)) or len(details) == 0:
        return None
    counts: dict[str, int] = {}
    for item in details:
        raw_modality = getattr(item, "modality", None) if not isinstance(item, dict) else item.get("modality")
        raw_count = getattr(item, "token_count", None) if not isinstance(item, dict) else item.get("token_count")
        count = _as_nonneg_int(raw_count)
        mod = _normalize_enum_or_str(raw_modality)
        if not mod or count is None:
            return None
        if mod == "MODALITY_UNSPECIFIED":
            mod = "TEXT"
        counts[mod] = counts.get(mod, 0) + count
    return counts


def _estimate_gemini_tts_cost_usd(
    usage_metadata: Any,
    *,
    now_utc: datetime | None = None,
) -> tuple[float | None, dict[str, Any]]:
    """Estimate Gemini 3.8 Flash TTS USD cost per COSTS.md when modality tokens are verified."""
    if usage_metadata is None:
        return None, {"cost_status": "unavailable_missing_usage_metadata"}

    def _get(attr: str) -> Any:
        if isinstance(usage_metadata, dict):
            return usage_metadata.get(attr)
        return getattr(usage_metadata, attr, None)

    prompt_tokens = _as_nonneg_int(_get("prompt_token_count"))
    candidates_tokens = _as_nonneg_int(_get("candidates_token_count"))
    thoughts_tokens = _as_nonneg_int(_get("thoughts_token_count"))
    cached_tokens = _as_nonneg_int(_get("cached_content_token_count"))
    total_tokens = _as_nonneg_int(_get("total_token_count"))
    prompt_details = _extract_modality_counts(_get("prompt_tokens_details"))
    cand_details = _extract_modality_counts(_get("candidates_tokens_details"))

    meta: dict[str, Any] = {}
    if prompt_tokens is not None:
        meta["prompt_token_count"] = prompt_tokens
    if candidates_tokens is not None:
        meta["candidates_token_count"] = candidates_tokens
    if thoughts_tokens is not None:
        meta["thoughts_token_count"] = thoughts_tokens
    if cached_tokens is not None:
        meta["cached_content_token_count"] = cached_tokens
    if total_tokens is not None:
        meta["total_token_count"] = total_tokens
    if prompt_details is not None:
        meta["prompt_modality_tokens"] = prompt_details
    if cand_details is not None:
        meta["candidate_modality_tokens"] = cand_details

    if cached_tokens is not None and cached_tokens > 0:
        meta["cost_status"] = "unavailable_cached_input_pricing_unverified"
        return None, meta
    if thoughts_tokens is not None and thoughts_tokens > 0:
        meta["cost_status"] = "unavailable_unpriced_thoughts_tokens"
        return None, meta
    if cand_details is None or "AUDIO" not in cand_details:
        meta["cost_status"] = "unavailable_missing_audio_modality_details"
        return None, meta
    non_audio_out = {k: v for k, v in cand_details.items() if k != "AUDIO" and v > 0}
    if non_audio_out:
        meta["cost_status"] = "unavailable_non_audio_output_modality"
        return None, meta

    text_in_tokens: int | None
    if prompt_details is not None:
        non_text_in = {k: v for k, v in prompt_details.items() if k != "TEXT" and v > 0}
        if non_text_in or "TEXT" not in prompt_details:
            meta["cost_status"] = "unavailable_non_text_input_modality"
            return None, meta
        text_in_tokens = prompt_details["TEXT"]
    else:
        text_in_tokens = prompt_tokens

    if text_in_tokens is None:
        meta["cost_status"] = "unavailable_missing_prompt_tokens"
        return None, meta

    audio_out_tokens = cand_details["AUDIO"]
    ts = now_utc or datetime.now(timezone.utc)
    if ts < _GEMINI_TTS_PRICING_CUTOFF_UTC:
        in_rate_per_m, out_rate_per_m = 0.50, 9.00
    else:
        in_rate_per_m, out_rate_per_m = 1.00, 18.00

    est_usd = round((text_in_tokens * in_rate_per_m + audio_out_tokens * out_rate_per_m) / 1_000_000.0, 8)
    meta["prompt_text_tokens"] = text_in_tokens
    meta["audio_output_tokens"] = audio_out_tokens
    meta["cost_status"] = "estimated_from_usage_metadata"
    meta["cost_basis"] = "COSTS.md_paid_rate_upper_bound"
    return est_usd, meta


def _aggregate_attempt_costs(attempt_costs: list[float | None]) -> float | None:
    """Return total USD cost across attempts only when every actual attempt has a known cost."""
    if not attempt_costs or any(cost is None for cost in attempt_costs):
        return None
    return round(sum(float(cost) for cost in attempt_costs if cost is not None), 8)


@dataclass(frozen=True)
class NarrationResult:
    """Output produced by any narration provider."""

    output_path: Path
    provider: str
    model: str
    duration_sec: float
    is_placeholder: bool
    estimated_cost_usd: float | None


def write_soft_cue_wav(output_path: Path, duration_sec: float, freq_hz: float = 220.0) -> None:
    """Write a gentle low-volume WAV cue for offline radio-cut timing tests."""
    sample_rate = 24000
    num_samples = max(1, int(round(duration_sec * sample_rate)))
    fade_samples = min(int(0.08 * sample_rate), num_samples // 4)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(output_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)

        frames = bytearray()
        for i in range(num_samples):
            t = i / sample_rate
            # Subtle pulsing warm tone so reviewers can hear shot boundaries clearly
            env = 0.06
            if fade_samples > 0:
                if i < fade_samples:
                    env *= i / fade_samples
                elif i > num_samples - fade_samples:
                    env *= (num_samples - i) / fade_samples
            val = int(32767 * env * math.sin(2.0 * math.pi * freq_hz * t))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))


def measure_wav_duration_sec(wav_path: Path) -> float:
    """Measure exact duration of a PCM WAV file in seconds."""
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        return round(frames / float(rate), 3) if rate > 0 else 0.0


def estimate_spoken_duration_sec(text: str, words_per_sec: float = 2.2) -> float:
    """Estimate spoken English duration from word count for placeholder audio."""
    words = len(text.split())
    return round(max(2.5, words / words_per_sec), 3)


def generate_placeholder_narration(
    text: str,
    output_path: Path,
    shot_index: int = 0,
) -> NarrationResult:
    """Create a clearly labeled placeholder WAV matching estimated spoken duration."""
    duration = estimate_spoken_duration_sec(text)
    freq = 220.0 + (shot_index % 5) * 22.0
    write_soft_cue_wav(output_path, duration, freq_hz=freq)
    actual_dur = measure_wav_duration_sec(output_path)
    return NarrationResult(
        output_path=output_path,
        provider="placeholder",
        model="placeholder_spoken_timing_cue",
        duration_sec=actual_dur,
        is_placeholder=True,
        estimated_cost_usd=0.0,
    )


def generate_gemini_tts_narration(
    config: PipelineConfig,
    text: str,
    style_instruction: str,
    output_path: Path,
    log_context: ModelCallLogContext | None = None,
) -> NarrationResult:
    """Generate English narration via Gemini TTS (requires explicit `allow_paid_api=True`)."""
    if not config.allow_paid_api:
        raise NonRetryableError(
            "External Gemini API calls are blocked because ALLOW_PAID_API=false. "
            "Use placeholder narration for the radio cut or set ALLOW_PAID_API=true when approved."
        )
    if not config.gemini_api_key or config.gemini_api_key.startswith("your_"):
        raise NonRetryableError("Missing valid GEMINI_API_KEY in .env.")

    try:
        from google import genai  # type: ignore
        from google.genai import types  # type: ignore
    except ImportError as exc:
        raise NonRetryableError(
            "google-genai package is not installed. Run `pip install -r requirements.txt`."
        ) from exc

    prompt_text = f"{style_instruction}: {text}" if style_instruction else text
    request_parameters: dict[str, Any] = {
        "voice_name": config.gemini_tts_voice,
        "response_modalities": ["AUDIO"],
        "automatic_continuation": False,
        "sdk_retry_attempts": 1,
        "has_style_instruction": bool(style_instruction),
        **prompt_digest_metadata(prompt_text),
    }
    ctx = resolve_model_call_context(config, output_path, log_context)
    attempt_state: dict[str, Any] = {"count": 0, "costs": []}

    def _call() -> tuple[bytes, bool]:
        attempt_state["count"] += 1
        attempt_num = int(attempt_state["count"])
        req_t0 = time.perf_counter()
        http_outcome = "not_started"
        http_status: int | None = None
        resp_outcome = "not_run"
        call_status = "attempt_failed"
        call_error: str | None = None
        attempt_cost: float | None = None
        extra_meta: dict[str, Any] = {"cost_status": "unknown_on_failed_attempt"}

        try:
            client = genai.Client(
                api_key=config.gemini_api_key,
                http_options=types.HttpOptions(
                    retry_options=types.HttpRetryOptions(attempts=1)
                ),
            )
            try:
                response = client.models.generate_content(
                    model=config.gemini_tts_model,
                    contents=prompt_text,
                    config=types.GenerateContentConfig(
                        response_modalities=["AUDIO"],
                        automatic_continuation=False,
                        speech_config=types.SpeechConfig(
                            voice_config=types.VoiceConfig(
                                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                    voice_name=config.gemini_tts_voice
                                )
                            )
                        ),
                    ),
                )
            except Exception as err:
                http_status = _extract_http_status_code(err)
                if _is_transient_transport_exception(err):
                    http_outcome = "transport_error"
                elif http_status is not None:
                    http_outcome = "http_error"
                else:
                    http_outcome = "sdk_error"
                classified = _classify_gemini_exception(err)
                extra_meta["error_type"] = classified.__class__.__name__
                if classified is err:
                    raise
                raise classified from err

            http_outcome = "http_ok"
            sdk_http_resp = getattr(response, "sdk_http_response", None)
            sdk_status = getattr(sdk_http_resp, "status_code", None)
            http_status = sdk_status if isinstance(sdk_status, int) and not isinstance(sdk_status, bool) else 200

            candidates = getattr(response, "candidates", None) or []
            if candidates:
                cand0_reason = _normalize_enum_or_str(getattr(candidates[0], "finish_reason", None))
                if cand0_reason:
                    extra_meta["finish_reason"] = cand0_reason

            attempt_cost, cost_meta = _estimate_gemini_tts_cost_usd(
                getattr(response, "usage_metadata", None)
            )
            extra_meta.update(cost_meta)

            extracted = _extract_and_validate_tts_audio(response, config.gemini_tts_model)
            resp_outcome = "ok"
            call_status = "success"
            return extracted
        except Exception as exc:
            call_error = str(exc) or exc.__class__.__name__
            if http_outcome == "http_ok":
                resp_outcome = "failed"
            else:
                resp_outcome = "not_run"
            extra_meta.setdefault("error_type", exc.__class__.__name__)
            raise
        finally:
            attempt_state["costs"].append(attempt_cost)
            req_latency = round(time.perf_counter() - req_t0, 4)
            extra_meta["http_outcome"] = http_outcome
            extra_meta["http_status"] = http_status
            extra_meta["response_processing_outcome"] = resp_outcome
            safe_append_run_log(
                ctx.logs_path,
                RunLogEntry(
                    run_id=ctx.run_id,
                    stage=ctx.stage,
                    shot_id=ctx.shot_id,
                    provider="gemini_tts",
                    model=config.gemini_tts_model,
                    status=call_status,
                    cache_hit=False,
                    seed=None,
                    latency_sec=req_latency,
                    estimated_cost_usd=attempt_cost,
                    actual_hardware="gemini_api",
                    error=call_error,
                    metadata=extra_meta,
                    record_type="model_call",
                    attempt=attempt_num,
                    parameters=request_parameters,
                ),
                extra_secrets=ctx.extra_secrets,
            )

    audio_bytes, is_wav = run_with_retry(_call)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # Gemini TTS commonly returns raw PCM (24kHz mono 16-bit) or a complete WAV container
    if is_wav:
        output_path.write_bytes(audio_bytes)
    else:
        with wave.open(str(output_path), "wb") as wf:
            wf.setnchannels(_EXPECTED_AUDIO_CHANNELS)
            wf.setsampwidth(_EXPECTED_AUDIO_SAMPLE_WIDTH)
            wf.setframerate(_EXPECTED_AUDIO_SAMPLE_RATE)
            wf.writeframes(audio_bytes)

    try:
        actual_dur = measure_wav_duration_sec(output_path)
    except Exception:
        output_path.unlink(missing_ok=True)
        raise
    if actual_dur <= 0.0:
        output_path.unlink(missing_ok=True)
        raise NonRetryableError(
            f"Gemini TTS ({config.gemini_tts_model}) produced zero-duration audio."
        )
    return NarrationResult(
        output_path=output_path,
        provider="gemini_tts",
        model=config.gemini_tts_model,
        duration_sec=actual_dur,
        is_placeholder=False,
        estimated_cost_usd=_aggregate_attempt_costs(attempt_state["costs"]),
    )
