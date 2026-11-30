"""Mocked unit & integration tests for provider error classification and retry handling."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests
from google.genai import errors as genai_errors, types


class ConnectError(Exception):
    """Local synthetic transport error matching Gemini client's MRO class-name check."""


class ReadTimeout(Exception):
    """Local synthetic transport timeout matching Gemini client's MRO class-name check."""


from pipeline.config import load_config
from pipeline.logger import new_run_id
from pipeline.providers.cloudflare_flux import generate_flux_image, verify_cloudflare_token
from pipeline.providers.gemini_client import generate_gemini_tts_narration
from pipeline.retry import NonRetryableError, RetryableError, classify_http_status, parse_retry_after
from pipeline.stage2_storyboard import run_stage2_storyboard
from pipeline.stage3_visuals import run_stage3_keyframes
from pipeline.stage4_audio import run_stage4_audio

REPO_ROOT = Path(__file__).resolve().parent.parent


def _fake_cf_config(root: Path, token: str = "cf_fake_test_token_123456") -> object:
    return replace(
        load_config(root),
        allow_paid_api=True,
        cloudflare_account_id="0123456789abcdef0123456789abcdef",
        cloudflare_api_token=token,
        cloudflare_token_type="user",
        image_provider="cloudflare_flux",
    )


def _fake_gemini_config(root: Path, api_key: str = "AIza" + "FakeGeminiTestKey1234567890") -> object:
    return replace(
        load_config(root),
        allow_paid_api=True,
        gemini_api_key=api_key,
        narration_provider="gemini_tts",
    )


def _make_valid_wav_bytes(num_samples: int = 2400) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x01\x00" * num_samples)
    return buf.getvalue()


def _mock_gemini_response(audio_payload: bytes | None = None) -> SimpleNamespace:
    payload = _make_valid_wav_bytes() if audio_payload is None else audio_payload
    part = SimpleNamespace(inline_data=SimpleNamespace(data=payload))
    candidate = SimpleNamespace(
        content=SimpleNamespace(parts=[part]),
        finish_reason=types.FinishReason.STOP,
    )
    return SimpleNamespace(candidates=[candidate])


class ProviderRetryAndClassificationTests(unittest.TestCase):
    def test_parse_retry_after_seconds_and_invalid_values(self) -> None:
        self.assertEqual(parse_retry_after("4"), 4.0)
        self.assertEqual(parse_retry_after("2.5"), 2.5)
        self.assertIsNone(parse_retry_after(None))
        self.assertIsNone(parse_retry_after("0"))
        self.assertIsNone(parse_retry_after("not-a-date"))

    def test_cloudflare_retries_connection_error_timeout_and_5xx_then_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_cf_config(root)
            out_png = root / "out.png"

            ok_resp = SimpleNamespace(
                status_code=200,
                headers={"content-type": "image/png"},
                content=b"\x89PNG\r\n\x1a\nfake",
                text="",
            )
            err_503 = SimpleNamespace(
                status_code=503,
                headers={},
                text="Service temporarily unavailable",
                json=lambda: {"success": False},
            )

            scenarios = [
                [requests.exceptions.ConnectionError("connection reset"), ok_resp],
                [requests.exceptions.Timeout("read timed out"), ok_resp],
                [err_503, ok_resp],
            ]

            for side_effects in scenarios:
                sleeps: list[float] = []
                with (
                    patch("requests.post", side_effect=side_effects) as mock_post,
                    patch("time.sleep", side_effect=sleeps.append),
                ):
                    res = generate_flux_image(cfg, "test prompt", out_png)
                self.assertEqual(mock_post.call_count, 2)
                self.assertEqual(len(sleeps), 1)
                self.assertTrue(res.output_path.exists())
                out_png.unlink()

    def test_cloudflare_respects_retry_after_header_and_fails_fast_on_401_and_400(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_cf_config(root)
            out_png = root / "out.png"

            rate_resp = SimpleNamespace(
                status_code=429,
                headers={"Retry-After": "4"},
                text="Too many requests",
                json=lambda: {"errors": [{"message": "rate limit"}]},
            )
            ok_resp = SimpleNamespace(
                status_code=200,
                headers={"content-type": "image/png"},
                content=b"\x89PNG\r\n\x1a\nfake",
                text="",
            )
            sleeps: list[float] = []
            with (
                patch("requests.post", side_effect=[rate_resp, ok_resp]) as mock_post,
                patch("time.sleep", side_effect=sleeps.append),
            ):
                generate_flux_image(cfg, "test prompt", out_png)
            self.assertEqual(mock_post.call_count, 2)
            self.assertEqual(len(sleeps), 1)
            self.assertGreaterEqual(sleeps[0], 4.0)

            for perm_code in (401, 400, 422):
                perm_resp = SimpleNamespace(
                    status_code=perm_code,
                    headers={},
                    text=f"HTTP {perm_code} permanent error",
                    json=lambda: {"success": False},
                )
                perm_sleeps: list[float] = []
                with (
                    patch("requests.post", return_value=perm_resp) as mock_post,
                    patch("time.sleep", side_effect=perm_sleeps.append),
                    self.assertRaises(NonRetryableError),
                ):
                    generate_flux_image(cfg, "test prompt", out_png)
                self.assertEqual(mock_post.call_count, 1)
                self.assertEqual(perm_sleeps, [])

    def test_gemini_retries_transport_timeout_5xx_and_rate_limit_retry_delay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)
            out_wav = root / "shot_01.wav"
            ok_resp = _mock_gemini_response()

            server_503 = genai_errors.ServerError(
                503,
                {"error": {"code": 503, "message": "400ms overload", "status": "UNAVAILABLE"}},
            )
            rate_429_rpm = genai_errors.ClientError(
                429,
                {
                    "error": {
                        "code": 429,
                        "message": "Rate limit exceeded on generate_content_free_tier_requests",
                        "status": "RESOURCE_EXHAUSTED",
                        "details": [
                            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "3.5s"}
                        ],
                    }
                },
            )

            scenarios = [
                ([ConnectError("dns fail"), ok_resp], 0.0),
                ([ReadTimeout("socket timeout"), ok_resp], 0.0),
                ([server_503, ok_resp], 0.0),
                ([rate_429_rpm, ok_resp], 3.5),
            ]

            for side_effects, min_sleep in scenarios:
                sleeps: list[float] = []
                fake_client = SimpleNamespace(
                    models=SimpleNamespace(generate_content=unittest.mock.Mock(side_effect=side_effects))
                )
                with (
                    patch("google.genai.Client", return_value=fake_client),
                    patch("pipeline.providers.gemini_client.measure_wav_duration_sec", return_value=2.0),
                    patch("time.sleep", side_effect=sleeps.append),
                ):
                    res = generate_gemini_tts_narration(cfg, "Hello roots", "Warm", out_wav)
                self.assertEqual(fake_client.models.generate_content.call_count, 2)
                self.assertEqual(len(sleeps), 1)
                self.assertGreaterEqual(sleeps[0], min_sleep)
                self.assertEqual(res.provider, "gemini_tts")

    def test_gemini_fails_fast_on_auth_invalid_model_and_billing_quota(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _fake_gemini_config(root)
            out_wav = root / "shot_01.wav"

            auth_401 = genai_errors.ClientError(
                401, {"error": {"code": 401, "message": "API key invalid", "status": "UNAUTHENTICATED"}}
            )
            missing_404 = genai_errors.ClientError(
                404, {"error": {"code": 404, "message": "Model not found", "status": "NOT_FOUND"}}
            )
            billing_429 = genai_errors.ClientError(
                429,
                {
                    "error": {
                        "code": 429,
                        "message": "You exceeded your current quota, please check your plan and billing details.",
                        "status": "RESOURCE_EXHAUSTED",
                    }
                },
            )

            for err in (auth_401, missing_404, billing_429):
                sleeps: list[float] = []
                fake_client = SimpleNamespace(
                    models=SimpleNamespace(generate_content=unittest.mock.Mock(side_effect=err))
                )
                with (
                    patch("google.genai.Client", return_value=fake_client),
                    patch("time.sleep", side_effect=sleeps.append),
                    self.assertRaises(NonRetryableError),
                ):
                    generate_gemini_tts_narration(cfg, "Hello", "Warm", out_wav)
                self.assertEqual(fake_client.models.generate_content.call_count, 1)
                self.assertEqual(sleeps, [])

            # Sanity-check direct classify_http_status helper distinction as well
            self.assertIsInstance(classify_http_status(429, "rate limited"), RetryableError)
            self.assertIsInstance(classify_http_status(429, "insufficient_quota billing disabled"), NonRetryableError)

    def test_exhausted_retries_preserve_original_error_and_log_safely(self) -> None:
        fake_cf = "cf_fake_exhaust_secret_123456"
        fake_gem = "AIza" + "FakeExhaustGeminiKey1234567"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(REPO_ROOT / "storyboard.json", root / "storyboard.json")
            shutil.copy(REPO_ROOT / "storyboard.schema.json", root / "storyboard.schema.json")

            cf_cfg = _fake_cf_config(root, token=fake_cf)
            gem_cfg = _fake_gemini_config(root, api_key=fake_gem)
            run_id = new_run_id()
            storyboard, _ = run_stage2_storyboard(cf_cfg, run_id=run_id)

            # 1. Cloudflare timeout exhaustion preserves ReadTimeout cause and redacts log
            timeout_exc = requests.exceptions.ReadTimeout(f"timeout using {fake_cf}")
            with (
                patch("requests.post", side_effect=[timeout_exc, timeout_exc, timeout_exc]) as mock_post,
                patch("time.sleep"),
                self.assertRaises(RetryableError) as cf_ctx,
            ):
                run_stage3_keyframes(cf_cfg, storyboard, run_id=run_id)
            self.assertEqual(mock_post.call_count, 3)
            self.assertIs(cf_ctx.exception.__cause__, timeout_exc)

            # 2. Gemini 503 exhaustion preserves ServerError cause and redacts URL key in log
            gemini_503 = genai_errors.ServerError(
                503,
                {"error": {"code": 503, "message": f"Backend error on ?key={fake_gem}", "status": "UNAVAILABLE"}},
            )
            fake_client = SimpleNamespace(
                models=SimpleNamespace(
                    generate_content=unittest.mock.Mock(side_effect=[gemini_503, gemini_503, gemini_503])
                )
            )
            with (
                patch("google.genai.Client", return_value=fake_client),
                patch("time.sleep"),
                self.assertRaises(RetryableError) as gem_ctx,
            ):
                run_stage4_audio(gem_cfg, storyboard, run_id=run_id)
            self.assertEqual(fake_client.models.generate_content.call_count, 3)
            self.assertIs(gem_ctx.exception.__cause__, gemini_503)

            log_text = cf_cfg.logs_path.read_text(encoding="utf-8")
            self.assertNotIn(fake_cf, log_text)
            self.assertNotIn(fake_gem, log_text)

            rows = [json.loads(line) for line in log_text.splitlines()]
            failed = [
                r
                for r in rows
                if r.get("record_type", "stage") == "stage" and r["status"] == "failed"
            ]
            self.assertEqual(len(failed), 2)
            self.assertEqual(failed[0]["stage"], "stage3_keyframes")
            self.assertIn("[REDACTED]", failed[0]["error"])
            self.assertEqual(failed[1]["stage"], "stage4_narration")
            self.assertIn("[REDACTED]", failed[1]["error"])

    def test_cloudflare_ssl_error_fails_fast_while_connection_error_retries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _fake_cf_config(Path(tmp))
            out_path = Path(tmp) / "ssl_check.png"

            ssl_exc = requests.exceptions.SSLError("CERTIFICATE_VERIFY_FAILED")
            with (
                patch("requests.post", side_effect=[ssl_exc]) as mock_post,
                patch("time.sleep") as mock_sleep,
                self.assertRaises(NonRetryableError) as ctx,
            ):
                generate_flux_image(cfg, "test prompt", out_path)
            self.assertEqual(mock_post.call_count, 1)
            self.assertIs(ctx.exception.__cause__, ssl_exc)
            mock_sleep.assert_not_called()

            ok_resp = SimpleNamespace(
                status_code=200,
                headers={"content-type": "image/png"},
                content=b"\x89PNG\r\n\x1a\nfake",
            )
            with (
                patch(
                    "requests.post",
                    side_effect=[requests.exceptions.ConnectionError("reset"), ok_resp],
                ) as mock_post,
                patch("time.sleep") as mock_sleep,
            ):
                result = generate_flux_image(cfg, "test prompt", out_path)
            self.assertEqual(mock_post.call_count, 2)
            mock_sleep.assert_called_once()
            self.assertTrue(result.output_path.exists())

    def test_verify_cloudflare_token_retries_connection_error_and_fails_fast_on_401(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _fake_cf_config(Path(tmp))

            ok_resp = SimpleNamespace(
                status_code=200,
                headers={"content-type": "application/json"},
                json=lambda: {"success": True, "result": {"status": "active"}},
            )
            with (
                patch(
                    "requests.get",
                    side_effect=[requests.exceptions.ConnectionError("temporary reset"), ok_resp],
                ) as mock_get,
                patch("time.sleep") as mock_sleep,
            ):
                verified = verify_cloudflare_token(cfg)
            self.assertTrue(verified["success"])
            self.assertEqual(verified["result"]["status"], "active")
            self.assertEqual(mock_get.call_count, 2)
            mock_sleep.assert_called_once()

            auth_fail_resp = SimpleNamespace(
                status_code=401,
                headers={},
                text="Invalid access token",
                json=lambda: {"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]},
            )
            with (
                patch("requests.get", side_effect=[auth_fail_resp]) as mock_get,
                patch("time.sleep") as mock_sleep,
            ):
                with self.assertRaises(NonRetryableError):
                    verify_cloudflare_token(cfg)
            self.assertEqual(mock_get.call_count, 1)
            mock_sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
