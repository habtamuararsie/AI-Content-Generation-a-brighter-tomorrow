"""Automated CLI tests verifying read-only validation and pipeline command dispatch."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from pipeline import cli
from pipeline.config import load_config

REPO_ROOT = Path(__file__).resolve().parent.parent


class CliReadOnlyValidationTests(unittest.TestCase):
    def _copy_contracts(self, root: Path) -> None:
        shutil.copy(REPO_ROOT / "storyboard.json", root / "storyboard.json")
        shutil.copy(REPO_ROOT / "storyboard.schema.json", root / "storyboard.schema.json")

    def _run_cli(self, root: Path, argv: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        cfg = load_config(root)
        with (
            patch("pipeline.cli.load_config", return_value=cfg),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            code = cli.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_validate_is_read_only_and_preserves_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._copy_contracts(root)

            # 1. Clean workspace: must not create outputs/ or logs/
            code, out, err = self._run_cli(root, ["validate"])
            self.assertEqual(code, 0, msg=err)
            self.assertIn("VALID: 10 shots", out)
            self.assertFalse((root / "outputs").exists())
            self.assertFalse((root / "logs").exists())

            # 2. Pre-existing manifest & log: must remain byte-identical
            manifest_path = root / "outputs" / "manifests" / "storyboard_manifest.json"
            logs_path = root / "logs" / "runs.jsonl"
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            logs_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text('{"sentinel": true}\n', encoding="utf-8")
            logs_path.write_text('{"sentinel": 1}\n', encoding="utf-8")

            code2, _, err2 = self._run_cli(root, ["validate"])
            self.assertEqual(code2, 0, msg=err2)
            self.assertEqual(manifest_path.read_text(encoding="utf-8"), '{"sentinel": true}\n')
            self.assertEqual(logs_path.read_text(encoding="utf-8"), '{"sentinel": 1}\n')

            # 3. Invalid storyboard: returns exit code 1 with error message, still read-only
            sb = json.loads((root / "storyboard.json").read_text(encoding="utf-8"))
            sb["shots"] = sb["shots"][:3]
            (root / "storyboard.json").write_text(json.dumps(sb), encoding="utf-8")

            code3, _, err3 = self._run_cli(root, ["validate"])
            self.assertEqual(code3, 1)
            self.assertIn("Storyboard validation failed", err3)
            self.assertEqual(manifest_path.read_text(encoding="utf-8"), '{"sentinel": true}\n')
            self.assertEqual(logs_path.read_text(encoding="utf-8"), '{"sentinel": 1}\n')

    def test_validate_images_is_read_only_and_preserves_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._copy_contracts(root)

            keyframes_dir = root / "outputs" / "keyframes"
            keyframes_dir.mkdir(parents=True, exist_ok=True)
            for idx in range(1, 11):
                Image.new("RGB", (640, 480), (idx * 20, 80, 120)).save(
                    keyframes_dir / f"shot_{idx:02d}.png", format="PNG"
                )

            manifest_path = root / "outputs" / "manifests" / "storyboard_manifest.json"
            logs_path = root / "logs" / "runs.jsonl"
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            logs_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text('{"sentinel": true}\n', encoding="utf-8")
            logs_path.write_text('{"sentinel": 1}\n', encoding="utf-8")

            # Valid keyframes: exit 0 and no manifest/log mutation
            code, out, err = self._run_cli(root, ["validate-images"])
            self.assertEqual(code, 0, msg=err)
            self.assertIn("EXTERNAL IMAGES VALID (10 shots)", out)
            self.assertEqual(manifest_path.read_text(encoding="utf-8"), '{"sentinel": true}\n')
            self.assertEqual(logs_path.read_text(encoding="utf-8"), '{"sentinel": 1}\n')

            # Missing keyframe: exit 1, error message on stderr, still no mutation
            (keyframes_dir / "shot_01.png").unlink()
            code2, _, err2 = self._run_cli(root, ["validate-images"])
            self.assertEqual(code2, 1)
            self.assertIn("External keyframe validation failed", err2)
            self.assertEqual(manifest_path.read_text(encoding="utf-8"), '{"sentinel": true}\n')
            self.assertEqual(logs_path.read_text(encoding="utf-8"), '{"sentinel": 1}\n')

    def test_pipeline_command_still_executes_stage2_and_writes_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._copy_contracts(root)

            code, out, err = self._run_cli(root, ["radio-cut"])
            self.assertEqual(code, 0, msg=err)
            self.assertIn("Radio cut WAV ready:", out)
            self.assertTrue((root / "outputs" / "manifests" / "storyboard_manifest.json").exists())
            self.assertTrue((root / "logs" / "runs.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
