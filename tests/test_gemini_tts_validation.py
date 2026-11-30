"""Mocked tests for Gemini TTS completion checks, multi-part handling, and audio validation."""

from __future__ import annotations

import io
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from google.genai import types

from pipeline.config import load_config
from pipeline.providers.gemini_client import generate_gemini_tts_narration, measure_wav_duration_sec
from pipeline.providers.local_audio import generate_local_tts_narration
from pipeline.retry import NonRetryableError


def _fake_gemini_config(root: Path, api_key: str = "AIza" + "FakeValidationKey1234567890") -> object:
    return replace(
        load_config(root),
        allow_paid_api=True,
        gemini_api_key=api_key,
        narration_provider="gemini_tts",
    )


def _pcm_chunk(num_samples: int = 2400, sample_bytes: bytes = b"\x10\x00") -> bytes:
    return sample_bytes * num_samples


def _wav_bytes(
    num_samples: int = 2400,
    sample_rate: int = 24000,
    channels: int = 1,
    sampwidth: int = 2,
) -> bytes:
    buf = io.BytesIO()
    frame_unit = b"\x10" * sampwidth
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(frame_unit * (num_samples * channels))
    return buf.getvalue()


def _make_response(
    parts: list[SimpleNamespace],
    *,
    finish_reason: object = types.FinishReason.STOP,
    continuation_token: bytes | None = None,
    block_reason: object = None,
) -> SimpleNamespace:
    candidate = SimpleNamespace(
        content=SimpleNamespace(parts=parts),
        finish_reason=finish_reason,
        continuation_token=continuation_token,
    )
    prompt_feedback = (
        SimpleNamespace(block_reason=block_reason) if block_reason is not None else None
    )
    return SimpleNamespace(candidates=[candidate], prompt_feedback=prompt_feedback)


def _audio_part(data: bytes, mime_type: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(inline_data=SimpleNamespace(data=data, mime_type=mime_type))


class GeminiTtsValidationTests(unittest.TestCase):
    def test_complete_tts_response_enforces_single_attempt_and_disables_continuation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)
            out_wav = root / "shot_01.wav"
            resp = _make_response(
                [_audio_part(_pcm_chunk(4800), mime_type="audio/L16;rate=24000")],
                finish_reason=types.FinishReason.STOP,
            )

            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(return_value=resp))
            )
            with patch("google.genai.Client", return_value=fake_client) as mock_client_cls:
                res = generate_gemini_tts_narration(cfg, "Hello Ethiopia", "Warm", out_wav)

            self.assertEqual(res.provider, "gemini_tts")
            self.assertEqual(res.duration_sec, 0.2)
            self.assertTrue(out_wav.exists())
            self.assertEqual(measure_wav_duration_sec(out_wav), 0.2)

            client_kwargs = mock_client_cls.call_args.kwargs
            self.assertEqual(client_kwargs["http_options"].retry_options.attempts, 1)

            gen_kwargs = fake_client.models.generate_content.call_args.kwargs
            self.assertFalse(gen_kwargs["config"].automatic_continuation)

    def test_continuation_response_with_partial_audio_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret = "AIza" + "FakeSecretShouldNeverLeak99"
            cfg = _fake_gemini_config(root, api_key=secret)
            out_wav = root / "shot_partial.wav"
            resp = _make_response(
                [_audio_part(_pcm_chunk(2400), mime_type="audio/pcm;rate=24000")],
                finish_reason=types.FinishReason.CONTINUATION,
                continuation_token=b"next-hop-token",
            )
            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(return_value=resp))
            )

            with (
                patch("google.genai.Client", return_value=fake_client),
                self.assertRaises(NonRetryableError) as ctx,
            ):
                generate_gemini_tts_narration(cfg, "Story text", "Warm", out_wav)

            self.assertEqual(fake_client.models.generate_content.call_count, 1)
            self.assertFalse(out_wav.exists())
            self.assertIn("CONTINUATION", str(ctx.exception))
            self.assertNotIn(secret, str(ctx.exception))

    def test_unsuccessful_finish_reasons_and_prompt_block_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)

            cases = [
                _make_response(
                    [_audio_part(_pcm_chunk(2400), mime_type="audio/pcm")],
                    finish_reason=types.FinishReason.MAX_TOKENS,
                ),
                _make_response(
                    [_audio_part(_pcm_chunk(2400), mime_type="audio/pcm")],
                    finish_reason=types.FinishReason.SAFETY,
                ),
                _make_response(
                    [],
                    finish_reason=types.FinishReason.STOP,
                    block_reason="SAFETY",
                ),
            ]
            for idx, resp in enumerate(cases):
                out_wav = root / f"bad_finish_{idx}.wav"
                fake_client = SimpleNamespace(
                    models=SimpleNamespace(generate_content=Mock(return_value=resp))
                )
                with (
                    patch("google.genai.Client", return_value=fake_client),
                    self.assertRaises(NonRetryableError),
                ):
                    generate_gemini_tts_narration(cfg, "Text", "Warm", out_wav)
                self.assertEqual(fake_client.models.generate_content.call_count, 1)
                self.assertFalse(out_wav.exists())

    def test_multiple_compatible_pcm_parts_are_merged_accurately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)
            out_wav = root / "merged.wav"
            part1 = _audio_part(_pcm_chunk(2400, b"\x01\x00"), mime_type="audio/L16; rate=24000")
            part2 = _audio_part(_pcm_chunk(4800, b"\x02\x00"), mime_type="audio/l16;rate=24000")
            resp = _make_response([part1, part2], finish_reason=types.FinishReason.STOP)

            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(return_value=resp))
            )
            with patch("google.genai.Client", return_value=fake_client):
                res = generate_gemini_tts_narration(cfg, "Two parts", "Warm", out_wav)

            self.assertEqual(res.duration_sec, 0.3)
            with wave.open(str(out_wav), "rb") as wf:
                self.assertEqual(wf.getnframes(), 7200)
                self.assertEqual(wf.getframerate(), 24000)

    def test_tiny_pcm_fragments_merge_when_combined_duration_is_positive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)
            out_wav = root / "tiny_merged.wav"
            # Each fragment is 10 samples (0.0004s -> rounds to 0.000s individually),
            # but 4 compatible fragments total 40 samples (0.002s > 0.0s).
            parts = [
                _audio_part(_pcm_chunk(10, b"\x05\x00"), mime_type="audio/pcm;rate=24000")
                for _ in range(4)
            ]
            resp = _make_response(parts, finish_reason=types.FinishReason.STOP)
            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(return_value=resp))
            )
            with patch("google.genai.Client", return_value=fake_client):
                res = generate_gemini_tts_narration(cfg, "Tiny chunks", "Warm", out_wav)

            self.assertEqual(res.duration_sec, 0.002)
            with wave.open(str(out_wav), "rb") as wf:
                self.assertEqual(wf.getnframes(), 40)

    def test_valid_wav_and_incompatible_wav_parameters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)

            ok_out = root / "valid_24k_wav.wav"
            expected_frames = _pcm_chunk(4800, b"\x12\x00")
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(24000)
                wf.writeframes(expected_frames)
            wav_payload = buf.getvalue()

            ok_resp = _make_response(
                [_audio_part(wav_payload, "audio/wav")],
                finish_reason=types.FinishReason.STOP,
            )
            fake_ok_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(return_value=ok_resp))
            )
            with patch("google.genai.Client", return_value=fake_ok_client):
                res = generate_gemini_tts_narration(cfg, "Valid WAV", "Warm", ok_out)
            self.assertEqual(res.duration_sec, 0.2)
            self.assertTrue(ok_out.exists())
            raw_written = ok_out.read_bytes()
            self.assertEqual(raw_written.count(b"RIFF"), 1)
            self.assertEqual(raw_written.count(b"WAVE"), 1)
            with wave.open(str(ok_out), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 24000)
                self.assertEqual(wf.getnframes(), 4800)
                actual_frames = wf.readframes(4800)
            self.assertEqual(actual_frames, expected_frames)
            self.assertFalse(actual_frames.startswith(b"RIFF"))

            # Raw PCM labeled audio/pcm whose sample bytes happen to begin with "RIFF" wraps cleanly
            pcm_riff_out = root / "pcm_literal_riff_samples.wav"
            pcm_riff_payload = b"RIFF" + _pcm_chunk(2398, b"\x03\x00")
            pcm_riff_resp = _make_response(
                [_audio_part(pcm_riff_payload, "audio/pcm;rate=24000")],
                finish_reason=types.FinishReason.STOP,
            )
            fake_pcm_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(return_value=pcm_riff_resp))
            )
            with patch("google.genai.Client", return_value=fake_pcm_client):
                pcm_res = generate_gemini_tts_narration(cfg, "PCM edge", "Warm", pcm_riff_out)
            self.assertEqual(pcm_res.duration_sec, 0.1)
            with wave.open(str(pcm_riff_out), "rb") as wf:
                self.assertEqual(wf.getnframes(), 2400)
                self.assertEqual(wf.readframes(2400), pcm_riff_payload)

            incompatible_wavs = [
                _wav_bytes(2400, sample_rate=24000, channels=1, sampwidth=1),
                _wav_bytes(2400, sample_rate=24000, channels=1, sampwidth=3),
                _wav_bytes(2400, sample_rate=16000, channels=1, sampwidth=2),
                _wav_bytes(2400, sample_rate=48000, channels=1, sampwidth=2),
                _wav_bytes(2400, sample_rate=24000, channels=2, sampwidth=2),
            ]
            for idx, bad_wav in enumerate(incompatible_wavs):
                bad_out = root / f"bad_wav_fmt_{idx}.wav"
                resp = _make_response([_audio_part(bad_wav, "audio/wav")])
                fake_client = SimpleNamespace(
                    models=SimpleNamespace(generate_content=Mock(return_value=resp))
                )
                with (
                    patch("google.genai.Client", return_value=fake_client),
                    self.assertRaises(NonRetryableError),
                ):
                    generate_gemini_tts_narration(cfg, "Text", "Warm", bad_out)
                self.assertFalse(bad_out.exists())

    def test_zero_and_multiple_candidates_and_stop_with_continuation_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)

            cand_a = SimpleNamespace(
                content=SimpleNamespace(parts=[_audio_part(_pcm_chunk(2400), "audio/pcm")]),
                finish_reason=types.FinishReason.STOP,
                continuation_token=None,
            )
            cand_b = SimpleNamespace(
                content=SimpleNamespace(parts=[_audio_part(_pcm_chunk(2400), "audio/pcm")]),
                finish_reason=types.FinishReason.STOP,
                continuation_token=None,
            )

            cases = [
                SimpleNamespace(candidates=[], prompt_feedback=None),
                SimpleNamespace(candidates=[cand_a, cand_b], prompt_feedback=None),
                _make_response(
                    [_audio_part(_pcm_chunk(2400), "audio/pcm")],
                    finish_reason=types.FinishReason.STOP,
                    continuation_token=b"unexpected-token",
                ),
            ]
            for idx, resp in enumerate(cases):
                out_wav = root / f"cand_edge_{idx}.wav"
                fake_client = SimpleNamespace(
                    models=SimpleNamespace(generate_content=Mock(return_value=resp))
                )
                with (
                    patch("google.genai.Client", return_value=fake_client),
                    self.assertRaises(NonRetryableError),
                ):
                    generate_gemini_tts_narration(cfg, "Text", "Warm", out_wav)
                self.assertFalse(out_wav.exists())

    def test_empty_inline_part_post_write_zero_duration_cleanup_and_mime_edges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)

            # Empty inline_data mixed with valid PCM must fail rather than skip
            ambiguous_empty = _make_response(
                [
                    _audio_part(b"", "audio/pcm;rate=24000"),
                    _audio_part(_pcm_chunk(2400), "audio/pcm;rate=24000"),
                ]
            )
            bad_mime_and_wav = [
                ambiguous_empty,
                # WAV mime_type without RIFF framing
                _make_response([_audio_part(b"NOT_A_RIFF_CONTAINER", "audio/wav")]),
                # Incompatible PCM MIME parameters
                _make_response([_audio_part(_pcm_chunk(2400), "audio/pcm;rate=24000;channels=2")]),
                _make_response([_audio_part(_pcm_chunk(2400), "audio/pcm;rate=24000;endianness=big-endian")]),
                _make_response(
                    [
                        _audio_part(_pcm_chunk(2400), "audio/pcm;rate=24000"),
                        _audio_part(_pcm_chunk(2400), "audio/l16;rate=24000"),
                    ]
                ),
            ]
            for idx, resp in enumerate(bad_mime_and_wav):
                out_wav = root / f"mime_edge_{idx}.wav"
                fake_client = SimpleNamespace(
                    models=SimpleNamespace(generate_content=Mock(return_value=resp))
                )
                with (
                    patch("google.genai.Client", return_value=fake_client),
                    self.assertRaises(NonRetryableError),
                ):
                    generate_gemini_tts_narration(cfg, "Text", "Warm", out_wav)
                self.assertFalse(out_wav.exists())

            # Post-write zero duration failure must unlink invalid written file
            post_write_out = root / "post_write_zero.wav"
            valid_resp = _make_response([_audio_part(_pcm_chunk(2400), "audio/pcm")])
            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(return_value=valid_resp))
            )
            with (
                patch("google.genai.Client", return_value=fake_client),
                patch("pipeline.providers.gemini_client.measure_wav_duration_sec", return_value=0.0),
                self.assertRaises(NonRetryableError),
            ):
                generate_gemini_tts_narration(cfg, "Text", "Warm", post_write_out)
            self.assertFalse(post_write_out.exists())

    def test_multiple_wav_parts_and_incompatible_formats_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)

            bad_responses = [
                # Two full WAV containers must not be concatenated raw
                _make_response([_audio_part(_wav_bytes(), "audio/wav"), _audio_part(_wav_bytes(), "audio/wav")]),
                # Mixed WAV + raw PCM
                _make_response([_audio_part(_wav_bytes(), "audio/wav"), _audio_part(_pcm_chunk(2400), "audio/pcm")]),
                # Mismatched PCM metadata across parts
                _make_response(
                    [
                        _audio_part(_pcm_chunk(2400), "audio/pcm;rate=24000"),
                        _audio_part(_pcm_chunk(2400), ""),
                    ]
                ),
                # Unsupported non-PCM/non-WAV compressed format
                _make_response([_audio_part(b"ID3mp3data", "audio/mpeg")]),
                # Unsupported PCM sample rate
                _make_response([_audio_part(_pcm_chunk(1600), "audio/L16;rate=16000")]),
            ]
            for idx, resp in enumerate(bad_responses):
                out_wav = root / f"incompat_{idx}.wav"
                fake_client = SimpleNamespace(
                    models=SimpleNamespace(generate_content=Mock(return_value=resp))
                )
                with (
                    patch("google.genai.Client", return_value=fake_client),
                    self.assertRaises(NonRetryableError),
                ):
                    generate_gemini_tts_narration(cfg, "Text", "Warm", out_wav)
                self.assertFalse(out_wav.exists())

    def test_invalid_truncated_or_empty_audio_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)

            valid_wav = _wav_bytes(2400)
            truncated_wav = valid_wav[:60]

            bad_responses = [
                # Empty payload
                _make_response([_audio_part(b"", "audio/pcm")]),
                # Misaligned odd-byte 16-bit PCM
                _make_response([_audio_part(b"\x01\x00\x02", "audio/pcm")]),
                # Sub-millisecond PCM rounding to 0.0s
                _make_response([_audio_part(b"\x01\x00\x02\x00", "audio/pcm")]),
                # Corrupt RIFF header
                _make_response([_audio_part(b"RIFF\x24\x00\x00\x00WAVEfake", "audio/wav")]),
                # Truncated RIFF/WAV frames
                _make_response([_audio_part(truncated_wav, "audio/wav")]),
                # Zero-frame WAV container
                _make_response([_audio_part(_wav_bytes(0), "audio/wav")]),
            ]
            for idx, resp in enumerate(bad_responses):
                out_wav = root / f"invalid_audio_{idx}.wav"
                fake_client = SimpleNamespace(
                    models=SimpleNamespace(generate_content=Mock(return_value=resp))
                )
                with (
                    patch("google.genai.Client", return_value=fake_client),
                    self.assertRaises(NonRetryableError),
                ):
                    generate_gemini_tts_narration(cfg, "Text", "Warm", out_wav)
                self.assertFalse(out_wav.exists())

    def test_local_tts_remains_unaffected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp))
            out_wav = Path(tmp) / "local_shot.wav"
            res = generate_local_tts_narration(
                config=cfg,
                text="From misty highland mornings to a glowing AI lab.",
                style_instruction="Warm documentary",
                output_path=out_wav,
            )
            self.assertTrue(out_wav.exists())
            self.assertGreater(res.duration_sec, 1.0)
            self.assertEqual(res.estimated_cost_usd, 0.0)


if __name__ == "__main__":
    unittest.main()
