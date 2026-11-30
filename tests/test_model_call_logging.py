"""Mocked tests verifying per-attempt external AI model-call logging in logs/runs.jsonl."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
import wave
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from google.genai import errors as genai_errors, types
from PIL import Image


class ReadTimeout(Exception):
    """Local synthetic transport timeout matching Gemini client's MRO class-name check."""


from pipeline.config import load_config
from pipeline.logger import new_run_id
from pipeline.providers.cloudflare_flux import generate_flux_image, verify_cloudflare_token
from pipeline.providers.gemini_client import _estimate_gemini_tts_cost_usd, generate_gemini_tts_narration
from pipeline.retry import NonRetryableError, RetryableError
from pipeline.stage1_reference import run_stage1_reference
from pipeline.stage2_storyboard import run_stage2_storyboard
from pipeline.stage3_visuals import run_stage3_keyframes
from pipeline.stage4_audio import run_stage4_audio
from pipeline.stage5_qa import run_stage5_qa
from pipeline.stage6_assemble import run_stage6_radio_cut

REPO_ROOT = Path(__file__).resolve().parent.parent


def _copy_contracts(root: Path) -> None:
    shutil.copy(REPO_ROOT / "storyboard.json", root / "storyboard.json")
    shutil.copy(REPO_ROOT / "storyboard.schema.json", root / "storyboard.schema.json")


def _fake_cf_config(root: Path, token: str = "cf_fake_model_call_token_123456") -> object:
    return replace(
        load_config(root),
        allow_paid_api=True,
        cloudflare_account_id="0123456789abcdef0123456789abcdef",
        cloudflare_api_token=token,
        cloudflare_token_type="user",
        image_provider="cloudflare_flux",
    )


def _fake_gemini_config(root: Path, api_key: str = "AIza" + "FakeModelCallKey1234567890") -> object:
    return replace(
        load_config(root),
        allow_paid_api=True,
        gemini_api_key=api_key,
        narration_provider="gemini_tts",
    )


def _pcm_bytes(num_samples: int = 2400) -> bytes:
    return b"\x05\x00" * num_samples


def _gemini_response(
    *,
    usage_metadata: object = None,
    finish_reason: object = types.FinishReason.STOP,
    continuation_token: bytes | None = None,
) -> SimpleNamespace:
    part = SimpleNamespace(
        inline_data=SimpleNamespace(data=_pcm_bytes(4800), mime_type="audio/pcm;rate=24000")
    )
    candidate = SimpleNamespace(
        content=SimpleNamespace(parts=[part]),
        finish_reason=finish_reason,
        continuation_token=continuation_token,
    )
    return SimpleNamespace(
        candidates=[candidate],
        prompt_feedback=None,
        usage_metadata=usage_metadata,
        sdk_http_response=SimpleNamespace(status_code=200),
    )


class PerAttemptModelCallLoggingTests(unittest.TestCase):
    def test_cloudflare_retries_record_one_entry_per_attempt_excluding_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_contracts(root)
            cfg = _fake_cf_config(root)
            run_id = new_run_id()
            cfg.references_dir.mkdir(parents=True, exist_ok=True)
            for ref_name in (
                "character_sheet_selected.png",
                "ref_childhood.png",
                "ref_adolescence.png",
                "ref_young_adulthood.png",
            ):
                Image.new("RGB", (64, 64), (40, 80, 120)).save(cfg.references_dir / ref_name, format="PNG")
            storyboard, _ = run_stage2_storyboard(cfg, run_id=run_id)

            err_503 = SimpleNamespace(
                status_code=503,
                headers={},
                text="Backend temporarily busy",
                json=lambda: {"success": False},
            )
            ok_resp = SimpleNamespace(
                status_code=200,
                headers={"content-type": "image/png"},
                content=b"\x89PNG\r\n\x1a\nfakeimg",
                text="",
            )

            with (
                patch(
                    "requests.post",
                    side_effect=[
                        requests.exceptions.ConnectionError("reset by peer"),
                        err_503,
                        ok_resp,
                    ],
                ) as mock_post,
                patch("time.sleep") as mock_sleep,
            ):
                results = run_stage3_keyframes(cfg, storyboard, run_id=run_id, shot_id_filter="shot_01")

            self.assertEqual(mock_post.call_count, 3)
            self.assertEqual(mock_sleep.call_count, 2)
            self.assertTrue(results["shot_01"].exists())

            rows = [json.loads(line) for line in cfg.logs_path.read_text(encoding="utf-8").splitlines()]
            model_calls = [r for r in rows if r["record_type"] == "model_call"]
            stage_rows = [
                r for r in rows if r["record_type"] == "stage" and r["stage"] == "stage3_keyframes"
            ]

            self.assertEqual(len(model_calls), 3)
            self.assertEqual([r["attempt"] for r in model_calls], [1, 2, 3])
            self.assertEqual(
                [r["status"] for r in model_calls],
                ["attempt_failed", "attempt_failed", "success"],
            )
            self.assertTrue(all(r["run_id"] == run_id and r["shot_id"] == "shot_01" for r in model_calls))
            self.assertTrue(all(r["model"] == cfg.image_model and r["seed"] == 1001 for r in model_calls))
            self.assertTrue(all(r["estimated_cost_usd"] is None for r in model_calls))
            self.assertTrue(all(r["latency_sec"] >= 0.0 and r["latency_sec"] < 1.0 for r in model_calls))

            self.assertEqual(model_calls[0]["metadata"]["http_outcome"], "transport_error")
            self.assertIsNone(model_calls[0]["metadata"]["http_status"])
            self.assertEqual(model_calls[0]["metadata"]["response_processing_outcome"], "not_run")

            self.assertEqual(model_calls[1]["metadata"]["http_outcome"], "http_error")
            self.assertEqual(model_calls[1]["metadata"]["http_status"], 503)

            self.assertEqual(model_calls[2]["metadata"]["http_outcome"], "http_ok")
            self.assertEqual(model_calls[2]["metadata"]["http_status"], 200)
            self.assertEqual(model_calls[2]["metadata"]["response_processing_outcome"], "ok")
            self.assertEqual(model_calls[2]["parameters"]["width"], 1024)
            self.assertEqual(model_calls[2]["parameters"]["height"], 576)

            self.assertEqual(len(stage_rows), 1)
            self.assertEqual(stage_rows[0]["status"], "success")
            self.assertIsNone(stage_rows[0]["attempt"])
            self.assertIsNone(stage_rows[0]["estimated_cost_usd"])

    def test_exhausted_retries_record_three_attempts_and_one_terminal_stage_failure(self) -> None:
        fake_cf = "cf_fake_exhaust_secret_7890"
        fake_gem = "AIza" + "FakeExhaustSecret7890abcd"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_contracts(root)
            cf_cfg = _fake_cf_config(root, token=fake_cf)
            gem_cfg = _fake_gemini_config(root, api_key=fake_gem)
            run_id = new_run_id()
            storyboard, _ = run_stage2_storyboard(cf_cfg, run_id=run_id)

            cf_err = requests.exceptions.ReadTimeout(
                f"timeout with Bearer {fake_cf} on ?token=UrlSecret777"
            )
            with (
                patch("requests.post", side_effect=[cf_err, cf_err, cf_err]),
                patch("time.sleep"),
                self.assertRaises(RetryableError),
            ):
                run_stage1_reference(cf_cfg, storyboard, run_id=run_id, num_candidates=1)

            gem_err = genai_errors.ServerError(
                503,
                {"error": {"code": 503, "message": f"overloaded ?key={fake_gem}", "status": "UNAVAILABLE"}},
            )
            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(side_effect=[gem_err, gem_err, gem_err]))
            )
            with (
                patch("google.genai.Client", return_value=fake_client),
                patch("time.sleep"),
                self.assertRaises(RetryableError),
            ):
                run_stage4_audio(gem_cfg, storyboard, run_id=run_id, shot_id_filter="shot_01")

            log_text = cf_cfg.logs_path.read_text(encoding="utf-8")
            self.assertNotIn(fake_cf, log_text)
            self.assertNotIn(fake_gem, log_text)
            self.assertNotIn("UrlSecret777", log_text)

            rows = [json.loads(line) for line in log_text.splitlines()]
            stage_failed = [r for r in rows if r["status"] == "failed"]
            model_failed = [r for r in rows if r["record_type"] == "model_call"]

            # Step 2 contract preserved cleanly: 1 terminal stage failure per exhausted stage call
            self.assertEqual(len(stage_failed), 2)
            self.assertTrue(all(r["record_type"] == "stage" and r["attempt"] is None for r in stage_failed))
            self.assertTrue(all(r["estimated_cost_usd"] is None for r in stage_failed))

            # Every individual HTTP attempt (3 + 3) was recorded as attempt_failed
            self.assertEqual(len(model_failed), 6)
            self.assertEqual([r["attempt"] for r in model_failed[:3]], [1, 2, 3])
            self.assertEqual([r["attempt"] for r in model_failed[3:]], [1, 2, 3])
            self.assertTrue(all(r["status"] == "attempt_failed" for r in model_failed))
            self.assertTrue(all("[REDACTED]" in (r["error"] or "") for r in model_failed))

    def test_gemini_retries_usage_cost_calculation_and_missing_usage_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_contracts(root)
            cfg = _fake_gemini_config(root)
            run_id = new_run_id()
            cfg.references_dir.mkdir(parents=True, exist_ok=True)
            for ref_name in (
                "character_sheet_selected.png",
                "ref_childhood.png",
                "ref_adolescence.png",
                "ref_young_adulthood.png",
            ):
                Image.new("RGB", (64, 64), (40, 80, 120)).save(cfg.references_dir / ref_name, format="PNG")
            storyboard, _ = run_stage2_storyboard(cfg, run_id=run_id)

            # 1. Retry sequence ending with verified TEXT + AUDIO modality token counts (pre-2027 rate)
            rate_429 = genai_errors.ClientError(
                429,
                {
                    "error": {
                        "code": 429,
                        "message": "Rate limit exceeded on generate_content_free_tier_requests",
                        "status": "RESOURCE_EXHAUSTED",
                        "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "2s"}],
                    }
                },
            )
            verified_usage = types.GenerateContentResponseUsageMetadata(
                prompt_token_count=20,
                candidates_token_count=100,
                total_token_count=120,
                prompt_tokens_details=[
                    types.ModalityTokenCount(modality=types.MediaModality.TEXT, token_count=20)
                ],
                candidates_tokens_details=[
                    types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=100)
                ],
            )
            ok_resp = _gemini_response(usage_metadata=verified_usage)
            fake_client = SimpleNamespace(
                models=SimpleNamespace(
                    generate_content=Mock(
                        side_effect=[ReadTimeout("timeout"), rate_429, ok_resp]
                    )
                )
            )
            with (
                patch("google.genai.Client", return_value=fake_client),
                patch("time.sleep"),
            ):
                audio_out = run_stage4_audio(cfg, storyboard, run_id=run_id, shot_id_filter="shot_01")

            self.assertEqual(fake_client.models.generate_content.call_count, 3)
            # Verified formula: (20 * 0.50 + 100 * 9.00) / 1_000_000 = 0.00091
            rows = [json.loads(line) for line in cfg.logs_path.read_text(encoding="utf-8").splitlines()]
            gem_calls = [r for r in rows if r["record_type"] == "model_call" and r["shot_id"] == "shot_01"]
            nar_stage = [
                r for r in rows if r["record_type"] == "stage" and r["stage"] == "stage4_narration"
            ]
            self.assertEqual(len(gem_calls), 3)
            self.assertEqual([r["attempt"] for r in gem_calls], [1, 2, 3])
            self.assertIsNone(gem_calls[0]["estimated_cost_usd"])
            self.assertIsNone(gem_calls[1]["estimated_cost_usd"])
            self.assertAlmostEqual(gem_calls[2]["estimated_cost_usd"], 0.00091, places=8)
            self.assertIsNone(gem_calls[2]["seed"])
            self.assertEqual(gem_calls[2]["parameters"]["voice_name"], cfg.gemini_tts_voice)
            self.assertFalse(gem_calls[2]["parameters"]["automatic_continuation"])
            self.assertEqual(gem_calls[2]["metadata"]["prompt_text_tokens"], 20)
            self.assertEqual(gem_calls[2]["metadata"]["audio_output_tokens"], 100)
            self.assertEqual(len(nar_stage), 1)
            # Attempts 1 (ReadTimeout) and 2 (HTTP 429) have unknown cost -> complete aggregate is None
            self.assertIsNone(nar_stage[0]["estimated_cost_usd"])
            self.assertTrue(audio_out.narration_paths["shot_01"].exists())

            # 1b. Single successful attempt with known usage returns its exact known cost in Stage 4 summary
            run_single = new_run_id()
            single_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(return_value=ok_resp))
            )
            with patch("google.genai.Client", return_value=single_client):
                run_stage4_audio(cfg, storyboard, run_id=run_single, shot_id_filter="shot_02")
            single_rows = [
                json.loads(line)
                for line in cfg.logs_path.read_text(encoding="utf-8").splitlines()
                if json.loads(line).get("run_id") == run_single
            ]
            single_calls = [r for r in single_rows if r["record_type"] == "model_call" and r["shot_id"] == "shot_02"]
            single_stage = [r for r in single_rows if r["record_type"] == "stage" and r["stage"] == "stage4_narration"]
            self.assertEqual(len(single_calls), 1)
            self.assertAlmostEqual(single_calls[0]["estimated_cost_usd"], 0.00091, places=8)
            self.assertEqual(len(single_stage), 1)
            self.assertAlmostEqual(single_stage[0]["estimated_cost_usd"], 0.00091, places=8)

            # 1c. Multiple attempts where attempt 1 incurs known cost then fails audio validation
            # (retrying to attempt 2 with known cost) returns exact sum in NarrationResult and Stage 4 summary
            usage_attempt2 = types.GenerateContentResponseUsageMetadata(
                prompt_token_count=40,
                candidates_token_count=200,
                total_token_count=240,
                prompt_tokens_details=[
                    types.ModalityTokenCount(modality=types.MediaModality.TEXT, token_count=40)
                ],
                candidates_tokens_details=[
                    types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=200)
                ],
            )
            resp_attempt1 = _gemini_response(usage_metadata=verified_usage)   # 0.00091
            resp_attempt2 = _gemini_response(usage_metadata=usage_attempt2)   # 0.00182
            agg_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(side_effect=[resp_attempt1, resp_attempt2]))
            )
            run_agg = new_run_id()
            with (
                patch("google.genai.Client", return_value=agg_client),
                patch("time.sleep"),
                patch(
                    "pipeline.providers.gemini_client._extract_and_validate_tts_audio",
                    side_effect=[RetryableError("transient corrupt stream"), (_pcm_bytes(4800), False)],
                ),
            ):
                run_stage4_audio(cfg, storyboard, run_id=run_agg, shot_id_filter="shot_03")

            agg_rows = [
                json.loads(line)
                for line in cfg.logs_path.read_text(encoding="utf-8").splitlines()
                if json.loads(line).get("run_id") == run_agg
            ]
            agg_calls = [r for r in agg_rows if r["record_type"] == "model_call" and r["shot_id"] == "shot_03"]
            agg_stage = [r for r in agg_rows if r["record_type"] == "stage" and r["stage"] == "stage4_narration"]
            self.assertEqual(len(agg_calls), 2)
            self.assertEqual([r["status"] for r in agg_calls], ["attempt_failed", "success"])
            self.assertEqual(agg_calls[0]["metadata"]["http_outcome"], "http_ok")
            self.assertEqual(agg_calls[0]["metadata"]["response_processing_outcome"], "failed")
            self.assertAlmostEqual(agg_calls[0]["estimated_cost_usd"], 0.00091, places=8)
            self.assertAlmostEqual(agg_calls[1]["estimated_cost_usd"], 0.00182, places=8)
            self.assertEqual(len(agg_stage), 1)
            self.assertAlmostEqual(agg_stage[0]["estimated_cost_usd"], 0.00273, places=8)

            # 1d. Direct call with known attempt 1 + unknown attempt 2 returns None aggregate
            mixed_client = SimpleNamespace(
                models=SimpleNamespace(
                    generate_content=Mock(
                        side_effect=[resp_attempt1, _gemini_response(usage_metadata=None)]
                    )
                )
            )
            with (
                patch("google.genai.Client", return_value=mixed_client),
                patch("time.sleep"),
                patch(
                    "pipeline.providers.gemini_client._extract_and_validate_tts_audio",
                    side_effect=[RetryableError("transient corrupt stream"), (_pcm_bytes(4800), False)],
                ),
            ):
                mixed_res = generate_gemini_tts_narration(cfg, "Hello", "Warm", root / "mixed_unknown.wav")
            self.assertIsNone(mixed_res.estimated_cost_usd)

            # 2. Missing or incomplete modality metadata must return None (never fabricate 0.0)
            out_direct = root / "direct_no_usage.wav"
            incomplete_usage = types.GenerateContentResponseUsageMetadata(
                prompt_token_count=20,
                candidates_token_count=100,
                candidates_tokens_details=None,
            )
            for idx, usage in enumerate((None, incomplete_usage)):
                resp = _gemini_response(usage_metadata=usage)
                direct_client = SimpleNamespace(
                    models=SimpleNamespace(generate_content=Mock(return_value=resp))
                )
                with patch("google.genai.Client", return_value=direct_client):
                    res = generate_gemini_tts_narration(cfg, "Hello", "Warm", out_direct)
                self.assertIsNone(res.estimated_cost_usd)

            mixed_rows = [
                json.loads(line)
                for line in cfg.logs_path.read_text(encoding="utf-8").splitlines()
                if json.loads(line).get("stage") == "direct_model_call"
                and json.loads(line).get("shot_id") == "mixed_unknown"
            ]
            self.assertEqual(len(mixed_rows), 2)
            self.assertAlmostEqual(mixed_rows[0]["estimated_cost_usd"], 0.00091, places=8)
            self.assertIsNone(mixed_rows[1]["estimated_cost_usd"])

            direct_rows = [
                json.loads(line)
                for line in cfg.logs_path.read_text(encoding="utf-8").splitlines()
                if json.loads(line).get("stage") == "direct_model_call"
                and json.loads(line).get("shot_id") == "direct_no_usage"
            ]
            self.assertEqual(len(direct_rows), 2)
            self.assertTrue(all(r["record_type"] == "model_call" and r["attempt"] == 1 for r in direct_rows))
            self.assertTrue(all(r["estimated_cost_usd"] is None for r in direct_rows))
            self.assertEqual(direct_rows[1]["metadata"]["candidates_token_count"], 100)

            # Verify pre/post-2027 rate switch directly
            cost_2027, _ = _estimate_gemini_tts_cost_usd(
                verified_usage,
                now_utc=datetime(2027, 2, 1, tzinfo=timezone.utc),
            )
            self.assertAlmostEqual(cost_2027, 0.00182, places=8)

    def test_fail_fast_post_http_200_validation_failures_and_preflight_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cf_cfg = _fake_cf_config(root)
            gem_cfg = _fake_gemini_config(root)

            # 1. Preflight rejections (ALLOW_PAID_API=false / missing keys) emit ZERO model_call logs
            blocked_cf = replace(cf_cfg, allow_paid_api=False)
            blocked_gem = replace(gem_cfg, allow_paid_api=False)
            with self.assertRaises(NonRetryableError):
                generate_flux_image(blocked_cf, "prompt", root / "blocked.png")
            with self.assertRaises(NonRetryableError):
                generate_gemini_tts_narration(blocked_gem, "text", "warm", root / "blocked.wav")
            self.assertFalse(cf_cfg.logs_path.exists())

            # 2. Cloudflare HTTP 401 -> 1 model_call row (attempt_failed, http_status=401)
            resp_401 = SimpleNamespace(
                status_code=401,
                headers={},
                text="Unauthorized",
                json=lambda: {"success": False},
            )
            with (
                patch("requests.post", return_value=resp_401) as mock_post,
                self.assertRaises(NonRetryableError),
            ):
                generate_flux_image(cf_cfg, "prompt", root / "cf_401.png", seed=99)
            self.assertEqual(mock_post.call_count, 1)

            # 3. Cloudflare HTTP 200 with invalid JSON -> STILL logs attempt 1 with http_ok + response_processing_outcome=failed
            bad_json_resp = SimpleNamespace(
                status_code=200,
                headers={"content-type": "application/json"},
                json=Mock(side_effect=ValueError("bad json")),
                text="{not json",
            )
            with (
                patch("requests.post", return_value=bad_json_resp) as mock_post,
                self.assertRaises(NonRetryableError),
            ):
                generate_flux_image(cf_cfg, "prompt", root / "cf_badjson.png", seed=100)
            self.assertEqual(mock_post.call_count, 1)

            # 4. Gemini HTTP 200 with CONTINUATION -> STILL logs attempt 1 with http_ok + response_processing_outcome=failed
            cont_resp = _gemini_response(
                finish_reason=types.FinishReason.CONTINUATION,
                continuation_token=b"tok",
            )
            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(return_value=cont_resp))
            )
            with (
                patch("google.genai.Client", return_value=fake_client),
                self.assertRaises(NonRetryableError),
            ):
                generate_gemini_tts_narration(gem_cfg, "text", "warm", root / "gem_cont.wav")
            self.assertEqual(fake_client.models.generate_content.call_count, 1)

            rows = [json.loads(line) for line in cf_cfg.logs_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(r["record_type"] == "model_call" and r["attempt"] == 1 for r in rows))
            self.assertTrue(all(r["status"] == "attempt_failed" for r in rows))

            self.assertEqual(rows[0]["metadata"]["http_outcome"], "http_error")
            self.assertEqual(rows[0]["metadata"]["http_status"], 401)
            self.assertEqual(rows[0]["metadata"]["response_processing_outcome"], "not_run")

            self.assertEqual(rows[1]["metadata"]["http_outcome"], "http_ok")
            self.assertEqual(rows[1]["metadata"]["http_status"], 200)
            self.assertEqual(rows[1]["metadata"]["response_processing_outcome"], "failed")

            self.assertEqual(rows[2]["metadata"]["http_outcome"], "http_ok")
            self.assertEqual(rows[2]["metadata"]["http_status"], 200)
            self.assertEqual(rows[2]["metadata"]["response_processing_outcome"], "failed")
            self.assertEqual(rows[2]["metadata"]["finish_reason"], "CONTINUATION")

    def test_redaction_covers_parameters_metadata_and_logging_failure_never_masks_provider_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_cf = "cf_secret_token_must_redact_123"
            fake_gem = "AIza" + "FakeSecretKeyMustRedact4567"
            cf_cfg = _fake_cf_config(root, token=fake_cf)
            gem_cfg = _fake_gemini_config(root, api_key=fake_gem)

            # Fake error payload echoing secret in URL/header & ref filename
            sensitive_ref = root / f"ref_Bearer {fake_cf}.png"
            sensitive_ref.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            err_500 = SimpleNamespace(
                status_code=500,
                headers={},
                text=f"Error Bearer {fake_cf} ?token=QuerySecret99",
                json=lambda: {"nested": {"token": f"Bearer {fake_cf}"}},
            )
            with (
                patch("requests.post", return_value=err_500),
                patch("time.sleep"),
                self.assertRaises(RetryableError),
            ):
                generate_flux_image(
                    cf_cfg,
                    f"Prompt accidentally mentioning {fake_cf}",
                    root / "out.png",
                    reference_images=[sensitive_ref],
                )

            # Successful response whose content-type header echoes a secret token (metadata redaction)
            ok_meta_resp = SimpleNamespace(
                status_code=200,
                headers={"content-type": f"image/png; auth=Bearer {fake_cf}"},
                content=b"\x89PNG\r\n\x1a\nfakeimg",
                text="",
            )
            with patch("requests.post", return_value=ok_meta_resp):
                generate_flux_image(cf_cfg, "clean prompt", root / "out_ok.png")

            log_text = cf_cfg.logs_path.read_text(encoding="utf-8")
            self.assertNotIn(fake_cf, log_text)
            self.assertNotIn("QuerySecret99", log_text)
            self.assertNotIn("Authorization", log_text)
            rows_cf = [json.loads(line) for line in log_text.splitlines()]
            self.assertIn("[REDACTED]", rows_cf[0]["error"])
            self.assertIn("[REDACTED]", rows_cf[0]["parameters"]["reference_names"][0])
            self.assertIn("[REDACTED]", rows_cf[-1]["metadata"]["response_content_type"])

            # Logging failure (OSError) must never mask original NonRetryableError or add retries
            resp_401 = genai_errors.ClientError(
                401, {"error": {"code": 401, "message": "Invalid API key", "status": "UNAUTHENTICATED"}}
            )
            fake_client = SimpleNamespace(
                models=SimpleNamespace(generate_content=Mock(side_effect=resp_401))
            )
            stderr_buf = io.StringIO()
            with (
                patch("google.genai.Client", return_value=fake_client),
                patch("pipeline.logger.append_run_log", side_effect=OSError("disk full")),
                contextlib.redirect_stderr(stderr_buf),
                self.assertRaises(NonRetryableError),
            ):
                generate_gemini_tts_narration(gem_cfg, "hello", "warm", root / "nope.wav")
            self.assertEqual(fake_client.models.generate_content.call_count, 1)
            self.assertIn("WARNING: failed to append runs.jsonl telemetry", stderr_buf.getvalue())

    def test_cached_local_and_non_inference_operations_never_log_model_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _copy_contracts(root)
            cfg = replace(
                _fake_cf_config(root),
                image_provider="offline_local",
                narration_provider="placeholder",
                music_provider="placeholder_temp",
            )
            run_id = new_run_id()
            cfg.references_dir.mkdir(parents=True, exist_ok=True)
            for ref_name in (
                "character_sheet_selected.png",
                "ref_childhood.png",
                "ref_adolescence.png",
                "ref_young_adulthood.png",
            ):
                Image.new("RGB", (64, 64), (40, 80, 120)).save(cfg.references_dir / ref_name, format="PNG")
            storyboard, _ = run_stage2_storyboard(cfg, run_id=run_id)
            run_stage3_keyframes(cfg, storyboard, run_id=run_id, shot_id_filter="shot_01")
            audio_out = run_stage4_audio(cfg, storyboard, run_id=run_id)
            run_stage5_qa(cfg, storyboard, audio_out, run_id=run_id, mode="radio_cut")
            run_stage6_radio_cut(cfg, storyboard, audio_out, run_id=run_id)

            # Second run hits cache everywhere
            run_stage3_keyframes(cfg, storyboard, run_id=new_run_id(), shot_id_filter="shot_01")
            run_stage4_audio(cfg, storyboard, run_id=new_run_id())

            # Utility Cloudflare token verification is NOT a model inference call
            ok_verify = SimpleNamespace(
                status_code=200,
                headers={"content-type": "application/json"},
                json=lambda: {"success": True, "result": {"status": "active"}},
            )
            with patch("requests.get", return_value=ok_verify):
                verify_cloudflare_token(cfg)

            rows = [json.loads(line) for line in cfg.logs_path.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(len(rows) > 0)
            self.assertEqual([r for r in rows if r.get("record_type") == "model_call"], [])
            self.assertTrue(all(r.get("record_type") == "stage" and r.get("attempt") is None for r in rows))


if __name__ == "__main__":
    unittest.main()
