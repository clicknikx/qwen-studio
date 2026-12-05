"""Smoke tests for Qwen Studio configuration, presets, and FastAPI app."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class QwenStudioSmokeTests(unittest.TestCase):
    def test_presets_and_public_settings_masking(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            os.environ["COMFY_ROOT"] = str(tmp_path / "comfy")
            from studio import config as C
            from studio.presets import ASPECTS, QUALITY_STEPS, TASKS, render_task_prompt

            orig_data_dir = C.DATA_DIR
            orig_settings_file = C.SETTINGS_FILE
            try:
                C.DATA_DIR = tmp_path / "data"
                C.SETTINGS_FILE = tmp_path / "data" / "settings.json"
                C.DATA_DIR.mkdir(parents=True, exist_ok=True)

                C.save_settings({"lutheos_api_key": "lrsk-test-secret-value-123456"})
                masked = C.public_settings()
                self.assertNotIn("lutheos_api_key", masked)
                self.assertTrue(masked["lutheos_key_set"])
                self.assertNotIn("secret", masked["lutheos_key_hint"])
            finally:
                C.DATA_DIR = orig_data_dir
                C.SETTINGS_FILE = orig_settings_file

            self.assertTrue(ASPECTS)
            self.assertTrue(QUALITY_STEPS)
            self.assertTrue(TASKS)
            rendered = render_task_prompt(TASKS[0], "golden light", 1)
            self.assertIsInstance(rendered, str)
            self.assertGreater(len(rendered), 0)

    def test_fastapi_routes_registered(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ.setdefault("COMFY_ROOT", str(Path(tmp) / "comfy"))
            import server

            paths = {route.path for route in server.app.routes}
            for expected in ("/api/status", "/api/meta", "/api/settings", "/api/tools", "/ws"):
                self.assertIn(expected, paths)


if __name__ == "__main__":
    unittest.main()
