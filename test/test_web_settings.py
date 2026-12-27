import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import exercise_extractor.web_health
from exercise_extractor.web_app import app
from exercise_extractor.web_settings import (
    SECRET_FIELDS,
    SettingsError,
    get_settings,
    public_settings,
    update_settings,
)


class TestWebSettings(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings_file = Path(self.temp.name) / "private-settings.json"
        self.env_patch = patch.dict(os.environ, {
            "EXERCISE_EXTRACTOR_WEB_SETTINGS_FILE": str(self.settings_file),
            "EXERCISE_EXTRACTOR_MODEL_DIR": "/models/default",
            "TOC_FORGE_API_BASE_URL": "https://toc-old.example/v1",
            "TOC_FORGE_API_KEY": "old-toc-secret",
            "EXERCISE_EXTRACTOR_VL_REC_SERVER_URL": "https://page-old.example/v1",
            "EXERCISE_EXTRACTOR_VL_REC_API_KEY": "old-page-secret",
        }, clear=True)
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.temp.cleanup()

    def test_environment_defaults_and_get_hide_secret_values(self):
        result = public_settings(get_settings())
        self.assertEqual(result["values"]["model_dir"], "/models/default")
        self.assertEqual(result["values"]["toc_api_base_url"], "https://toc-old.example/v1")
        self.assertTrue(result["has_secret"]["toc_api_key"])
        self.assertTrue(result["has_secret"]["vl_rec_api_key"])
        self.assertTrue(SECRET_FIELDS.isdisjoint(result["values"]))

        self.assertEqual(result["values"]["vl_rec_api_model_name"], "PaddleOCR-VL-1.8-0.9B")
        with patch.dict(os.environ, {}, clear=True):
            os.environ["EXERCISE_EXTRACTOR_WEB_SETTINGS_FILE"] = str(self.settings_file)
            self.assertEqual(get_settings()["vl_rec_server_url"], "http://127.0.0.1:8081/v1")

    def test_endpoint_update_clears_old_environment_key_and_writes_private_file(self):
        before = dict(os.environ)
        result = update_settings({"toc_api_base_url": "https://toc-new.example/v1"})
        self.assertEqual(result["toc_api_key"], "")
        response = public_settings(result)
        self.assertFalse(response["has_secret"]["toc_api_key"])
        self.assertEqual(dict(os.environ), before)
        self.assertEqual(stat.S_IMODE(self.settings_file.stat().st_mode), 0o600)
        saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["overrides"]["toc_api_key"], "")
        self.assertEqual(get_settings()["toc_api_key"], "")

    def test_secret_partial_update_preserves_then_empty_string_clears(self):
        update_settings({"toc_api_key": "new-secret"})
        self.assertEqual(get_settings()["toc_api_key"], "new-secret")
        update_settings({"toc_vllm_name": "different-model"})
        self.assertEqual(get_settings()["toc_api_key"], "new-secret")
        update_settings({"toc_api_key": ""})
        self.assertEqual(get_settings()["toc_api_key"], "")

    def test_new_key_can_be_saved_with_a_new_endpoint_in_same_update(self):
        result = update_settings({
            "vl_rec_server_url": "http://127.0.0.1:8081/v1",
            "vl_rec_api_key": "new-page-secret",
        })
        self.assertEqual(result["vl_rec_api_key"], "new-page-secret")

    def test_invalid_service_url_query_credentials_and_ports_are_rejected(self):
        invalid = [
            "https://user:pass@example.com/v1",
            "https://example.com/v1?api_key=secret",
            "https://example.com:99999/v1",
            "https://example.com:notaport/v1",
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(SettingsError):
                update_settings({"toc_api_base_url": value})
        with self.assertRaises(SettingsError):
            update_settings({"oss_endpoint": "localhost:99999"})

    def test_settings_routes_never_return_secret_text(self):
        client = TestClient(app)
        put = client.put("/api/settings", json={"toc_api_key": "do-not-return-this"})
        self.assertEqual(put.status_code, 200, put.text)
        get = client.get("/api/settings")
        self.assertEqual(get.status_code, 200, get.text)
        self.assertNotIn("do-not-return-this", put.text)
        self.assertNotIn("do-not-return-this", get.text)
        self.assertTrue(get.json()["has_secret"]["toc_api_key"])

    def test_status_route_passes_private_snapshot_and_scrubs_keys_from_details(self):
        async def check(values):
            self.assertEqual(values["toc_api_key"], "test-secret")
            return {
                "toc": {"state": "online", "detail": "online test-secret"},
                "page": {"state": "unconfigured", "detail": "page idle"},
            }

        with patch.dict(os.environ, {"EXERCISE_EXTRACTOR_TOC_API_KEY": "test-secret"}), patch(
            "exercise_extractor.web_health.check_ocr_status", new=check,
        ):
            response = TestClient(app).get("/api/ocr-status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["toc"], {"state": "online", "detail": "online [hidden]"})
        self.assertNotIn("test-secret", response.text)


if __name__ == "__main__":
    unittest.main()
