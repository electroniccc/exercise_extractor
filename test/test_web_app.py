import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from exercise_extractor.web_app import app, _run_extraction


class TestWebApp(unittest.TestCase):
    def test_ocr_configuration_reaches_extractor(self):
        env = {
            'EXERCISE_EXTRACTOR_VL_REC_SERVER_URL': 'http://localhost:8081/v1',
            'EXERCISE_EXTRACTOR_VL_REC_API_MODEL_NAME': 'PaddleOCR-VL-1.8-0.9B',
            'EXERCISE_EXTRACTOR_OCR_ENGINE': 'onnxruntime',
            'EXERCISE_EXTRACTOR_OCR_DEVICE': 'cpu',
        }
        with patch.dict(os.environ, env), patch('exercise_extractor.web_app.extract_exercise', return_value=[]) as extract:
            _run_extraction(['page.png'], 'test', 'exercise_book')
        for key, value in env.items():
            self.assertEqual(extract.call_args.kwargs[key.removeprefix('EXERCISE_EXTRACTOR_').lower()], value)

    def test_empty_extraction_reports_error(self):
        with patch('exercise_extractor.web_app._run_extraction', return_value=[]):
            response = TestClient(app).post('/api/export-markdown', files={'files': ('page.png', b'test', 'image/png')})
        self.assertEqual(response.status_code, 422)
        self.assertIn('No exercises found', response.json()['detail'])
