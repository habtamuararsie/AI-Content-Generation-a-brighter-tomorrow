"""Structured append-only JSONL logging to `logs/runs.jsonl`."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pipeline.config import is_missing_or_placeholder

_URL_KEY_PARAM_RE = re.compile(
    r"([?&](?:api_)?key=)[^&\s\"']+", re.IGNORECASE
)
_URL_TOKEN_PARAM_RE = re.compile(
    r"([?&](?:access_)?token=)[^&\s\"']+", re.IGNORECASE
)
_BEARER_RE = re.compile(
    r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE
)
_GEMINI_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z\-_]{10,}\b")
_HF_TOKEN_RE = re.compile(r"\bhf_[0-9A-Za-z]{8,}\b")


def secrets_from_config(config: Any) -> tuple[str, ...]:
    """Extract non-empty secret values from a PipelineConfig-like object for redaction."""
    candidates = (
        getattr(config, "gemini_api_key", ""),
        getattr(config, "cloudflare_api_token", ""),
        getattr(config, "hf_token", ""),
    )
    return tuple(
        val.strip()
        for val in candidates
        if isinstance(val, str) and val.strip() and not is_missing_or_placeholder(val)
    )


def redact_secrets(text: str, extra_secrets: Sequence[str] | None = None) -> str:
    """Scrub API keys, Bearer tokens, URL query secrets, and configured secret literals."""
    if not text:
        return text

    sanitized = _URL_KEY_PARAM_RE.sub(r"\1[REDACTED]", text)
    sanitized = _URL_TOKEN_PARAM_RE.sub(r"\1[REDACTED]", sanitized)
    sanitized = _BEARER_RE.sub(r"\1[REDACTED]", sanitized)
    sanitized = _GEMINI_KEY_RE.sub("[REDACTED]", sanitized)
    sanitized = _HF_TOKEN_RE.sub("[REDACTED]", sanitized)

    if extra_secrets:
        ordered = sorted(
            {
                s.strip()
                for s in extra_secrets
                if isinstance(s, str) and len(s.strip()) >= 8 and not is_missing_or_placeholder(s)
            },
            key=len,
            reverse=True,
        )
        for secret in ordered:
            sanitized = sanitized.replace(secret, "[REDACTED]")

    return sanitized


def _sanitize_metadata(value: Any, extra_secrets: Sequence[str] | None = None) -> Any:
    """Recursively redact secret strings inside structured log metadata."""
    if isinstance(value, str):
        return redact_secrets(value, extra_secrets)
    if isinstance(value, dict):
        return {k: _sanitize_metadata(v, extra_secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_metadata(v, extra_secrets) for v in value]
    if isinstance(value, tuple):
        return tuple(_sanitize_metadata(v, extra_secrets) for v in value)
    return value


def new_run_id() -> str:
    """Generate a short unique identifier for one CLI invocation."""
    return uuid.uuid4().hex[:12]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ModelCallLogContext:
    """Optional correlation context passed from stage runners into inference providers."""

    logs_path: Path
    run_id: str
    stage: str
    shot_id: str
    extra_secrets: tuple[str, ...] = ()


def prompt_digest_metadata(prompt: str) -> dict[str, Any]:
    """Return safe, fixed-size prompt telemetry without storing full raw text."""
    return {
        "prompt_chars": len(prompt),
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16],
    }


def resolve_model_call_context(
    config: Any,
    output_path: Path,
    log_context: ModelCallLogContext | None = None,
) -> ModelCallLogContext:
    """Return active ModelCallLogContext, creating a safe default for direct provider calls."""
    cfg_secrets = secrets_from_config(config)
    if log_context is None:
        return ModelCallLogContext(
            logs_path=config.logs_path,
            run_id=new_run_id(),
            stage="direct_model_call",
            shot_id=output_path.stem,
            extra_secrets=cfg_secrets,
        )
    merged_secrets = tuple(dict.fromkeys((*log_context.extra_secrets, *cfg_secrets)))
    return replace(log_context, extra_secrets=merged_secrets)


@dataclass
class RunLogEntry:
    """One structured event in `runs.jsonl`. Never include secret values."""

    run_id: str
    stage: str
    shot_id: str
    provider: str
    model: str
    status: str
    cache_hit: bool = False
    seed: int | None = None
    latency_sec: float = 0.0
    estimated_cost_usd: float | None = 0.0
    actual_hardware: str = "cpu"
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp_utc: str = field(default_factory=utc_now_iso)
    record_type: str = "stage"
    attempt: int | None = None
    parameters: dict[str, Any] = field(default_factory=dict)


def append_run_log(
    logs_path: Path,
    entry: RunLogEntry,
    extra_secrets: Sequence[str] | None = None,
) -> None:
    """Append a single secret-redacted JSON line to `logs/runs.jsonl`."""
    logs_path.parent.mkdir(parents=True, exist_ok=True)
    safe_error = (
        redact_secrets(entry.error, extra_secrets)
        if entry.error is not None
        else None
    )
    safe_metadata = (
        _sanitize_metadata(entry.metadata, extra_secrets)
        if entry.metadata
        else entry.metadata
    )
    safe_parameters = (
        _sanitize_metadata(entry.parameters, extra_secrets)
        if entry.parameters
        else entry.parameters
    )
    safe_entry = replace(
        entry,
        error=safe_error,
        metadata=safe_metadata,
        parameters=safe_parameters,
    )
    payload = json.dumps(asdict(safe_entry), ensure_ascii=False)
    with logs_path.open("a", encoding="utf-8") as handle:
        handle.write(payload + "\n")


def safe_append_run_log(
    logs_path: Path,
    entry: RunLogEntry,
    extra_secrets: Sequence[str] | None = None,
) -> None:
    """Write a run-log entry without allowing logging failures to mask caller execution."""
    try:
        append_run_log(logs_path, entry, extra_secrets=extra_secrets)
    except Exception as log_exc:
        safe_msg = redact_secrets(str(log_exc) or log_exc.__class__.__name__, extra_secrets)
        print(f"WARNING: failed to append runs.jsonl telemetry: {safe_msg}", file=sys.stderr)


@contextmanager
def track_stage_failure(
    logs_path: Path,
    *,
    run_id: str,
    stage: str,
    shot_id: str,
    provider: str,
    model: str,
    seed: int | None = None,
    estimated_cost_usd: float | None = 0.0,
    actual_hardware: str = "cpu",
    extra_secrets: Sequence[str] | None = None,
) -> Iterator[None]:
    """Measure elapsed time and log a redacted failed stage RunLogEntry before re-raising."""
    t0 = time.perf_counter()
    try:
        yield
    except Exception as exc:
        elapsed = round(time.perf_counter() - t0, 3)
        safe_append_run_log(
            logs_path,
            RunLogEntry(
                run_id=run_id,
                stage=stage,
                shot_id=shot_id,
                provider=provider,
                model=model,
                status="failed",
                cache_hit=False,
                seed=seed,
                latency_sec=elapsed,
                estimated_cost_usd=estimated_cost_usd,
                actual_hardware=actual_hardware,
                error=str(exc) or exc.__class__.__name__,
                record_type="stage",
                attempt=None,
            ),
            extra_secrets=extra_secrets,
        )
        raise
