"""Tests for secret redaction, failure logging in runs.jsonl, and clean CLI error exits."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from pipeline import cli
from pipeline.config import load_config
from pipeline.logger import RunLogEntry, append_run_log, new_run_id, redact_secrets, secrets_from_config
from pipeline.retry import NonRetryableError, RetryableError
from pipeline.stage2_storyboard import run_stage2_storyboard
from pipeline.stage3_visuals import run_stage3_keyframes, run_stage3_videos
from pipeline.stage4_audio import run_stage4_audio

REPO_ROOT = Path(__file__).resolve().parent.parent


class FailureLoggingAndRedactionTests(unittest.TestCase):
    def _copy_contracts(self, root: Path) -> None:
        shutil.copy(REPO_ROOT / "storyboard.json", root / "storyboard.json")
        shutil.copy(REPO_ROOT / "storyboard.schema.json", root / "storyboard.schema.json")

    def test_redact_secrets_masks_all_required_secret_patterns(self) -> None:
        fake_cf = "cf_fake_literal_secret_987654"
        fake_gem = "AIza" + "FakeGeminiKey1234567890abcd"
        fake_hf = "hf_" + "FakeHuggingFaceToken987654"
        fake_bearer = "eyJhbGciOiFakeBearerTokenValue"
        fake_query_key = "QuerySecretValue999"
        fake_query_tok = "UrlTokenValue888"

        raw = (
            f"POST https://generativelanguage.googleapis.com/v1/models?key={fake_gem}&alt=json | "
            f"https://example.org/hook?api_key={fake_query_key}&token={fake_query_tok} | "
            f"Authorization: Bearer {fake_bearer} | "
            f"HF={fake_hf} | CF={fake_cf}"
        )
        redacted = redact_secrets(raw, extra_secrets=(fake_cf,))

        for secret in (fake_cf, fake_gem, fake_hf, fake_bearer, fake_query_key, fake_query_tok):
            self.assertNotIn(secret, redacted)
        self.assertIn("[REDACTED]", redacted)
        self.assertIn("&alt=json", redacted)

    def test_append_run_log_preserves_success_and_redacts_error_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logs_path = Path(tmp) / "logs" / "runs.jsonl"
            append_run_log(
                logs_path,
                RunLogEntry(
                    run_id="run_ok_1",
                    stage="stage4_narration",
                    shot_id="shot_01",
                    provider="local_tts",
                    model="windows_winrt:Microsoft George",
                    status="success",
                    latency_sec=1.25,
                    metadata={"duration_sec": 5.0},
                ),
            )
            fake_err_key = "AIza" + "FakeKey000111222333"
            fake_meta_tok = "hf_" + "FakeTokenMeta12345"
            append_run_log(
                logs_path,
                RunLogEntry(
                    run_id="run_err_2",
                    stage="stage1_reference",
                    shot_id="ref_candidate_1",
                    provider="cloudflare_workers_ai",
                    model="flux-2-klein-4b",
                    status="failed",
                    latency_sec=0.42,
                    error=f"HTTP 401 Bearer FakeBearerTokenXYZ123?key={fake_err_key}",
                    metadata={"detail": fake_meta_tok},
                ),
            )

            rows = [json.loads(line) for line in logs_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["status"], "success")
            self.assertIsNone(rows[0]["error"])
            self.assertEqual(rows[0]["metadata"], {"duration_sec": 5.0})

            self.assertEqual(rows[1]["status"], "failed")
            self.assertIn("[REDACTED]", rows[1]["error"])
            self.assertNotIn("FakeBearerTokenXYZ123", rows[1]["error"])
            self.assertNotIn(fake_err_key, rows[1]["error"])
            self.assertEqual(rows[1]["metadata"]["detail"], "[REDACTED]")

    def test_stage_failure_records_failed_entry_before_reraising(self) -> None:
        fake_gem = "AIza" + "FakeStageGeminiKey1234567890"
        fake_cf = "cf_fake_configured_secret_123456"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._copy_contracts(root)
            cfg = replace(
                load_config(root),
                allow_paid_api=True,
                gemini_api_key=fake_gem,
                cloudflare_api_token=fake_cf,
                narration_provider="gemini_tts",
                image_provider="cloudflare_flux",
            )
            run_id = new_run_id()
            storyboard, _ = run_stage2_storyboard(cfg, run_id=run_id)

            boom_msg = (
                f"Transient HTTP 429 from https://api.example.com/tts?key={fake_gem} "
                f"with Bearer FakeHeaderSecret999 and cf={fake_cf}"
            )
            with (
                patch(
                    "pipeline.stage4_audio.generate_gemini_tts_narration",
                    side_effect=RetryableError(boom_msg),
                ),
                self.assertRaises(RetryableError),
            ):
                run_stage4_audio(cfg, storyboard, run_id=run_id)

            # Also verify stage3_videos failure logging on missing GPU clip
            with self.assertRaises(NonRetryableError):
                run_stage3_videos(
                    replace(cfg, video_provider="wan22"),
                    storyboard,
                    run_id=run_id,
                )

            # Also verify stage3_keyframes failure logging on external missing file
            with self.assertRaises(NonRetryableError):
                run_stage3_keyframes(
                    replace(cfg, image_provider="external_local"),
                    storyboard,
                    run_id=run_id,
                )

            log_text = cfg.logs_path.read_text(encoding="utf-8")
            self.assertNotIn(fake_gem, log_text)
            self.assertNotIn(fake_cf, log_text)
            self.assertNotIn("FakeHeaderSecret999", log_text)

            rows = [json.loads(line) for line in log_text.splitlines()]
            failed_rows = [r for r in rows if r["status"] == "failed"]
            self.assertEqual(len(failed_rows), 3)

            nar_fail = failed_rows[0]
            self.assertEqual(nar_fail["run_id"], run_id)
            self.assertEqual(nar_fail["stage"], "stage4_narration")
            self.assertEqual(nar_fail["shot_id"], "shot_01")
            self.assertGreaterEqual(nar_fail["latency_sec"], 0.0)
            self.assertIn("[REDACTED]", nar_fail["error"])

            self.assertEqual(failed_rows[1]["stage"], "stage3_videos")
            self.assertEqual(failed_rows[2]["stage"], "stage3_keyframes")

    def test_cli_handles_retryable_and_non_retryable_errors_without_leaking_secrets(self) -> None:
        fake_hf = "hf_" + "FakeCliToken1234567890"
        fake_cf = "cf_fake_cli_secret_value_abc"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._copy_contracts(root)
            cfg = replace(
                load_config(root),
                cloudflare_api_token=fake_cf,
                hf_token=fake_hf,
                narration_provider="gemini_tts",
            )
            self.assertEqual(secrets_from_config(cfg), (fake_cf, fake_hf))

            for exc_cls in (RetryableError, NonRetryableError):
                err_text = (
                    f"Call failed: Bearer FakeBearerCli999 ?token=QueryTok123 "
                    f"hf={fake_hf} cf={fake_cf}"
                )
                stdout = io.StringIO()
                stderr = io.StringIO()
                with (
                    patch("pipeline.cli.load_config", return_value=cfg),
                    patch("pipeline.cli.run_stage4_audio", side_effect=exc_cls(err_text)),
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                ):
                    code = cli.main(["radio-cut"])

                self.assertEqual(code, 1)
                err_out = stderr.getvalue()
                self.assertIn("ERROR:", err_out)
                self.assertIn("[REDACTED]", err_out)
                self.assertNotIn("FakeBearerCli999", err_out)
                self.assertNotIn("QueryTok123", err_out)
                self.assertNotIn(fake_hf, err_out)
                self.assertNotIn(fake_cf, err_out)


if __name__ == "__main__":
    unittest.main()
