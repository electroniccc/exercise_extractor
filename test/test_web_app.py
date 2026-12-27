import os
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from exercise_extractor.web_app import app, _run_extraction


class TestWebApp(unittest.TestCase):
    def setUp(self):
        self.settings_directory = tempfile.TemporaryDirectory()
        self.settings_patch = patch.dict(os.environ, {
            'EXERCISE_EXTRACTOR_WEB_SETTINGS_FILE': str(Path(self.settings_directory.name) / 'settings.json'),
        })
        self.settings_patch.start()

    def tearDown(self):
        self.settings_patch.stop()
        self.settings_directory.cleanup()

    @staticmethod
    def _section(image_src=None):
        image = f'<img src="{image_src}" />' if image_src else ''
        return [{
            'title': 'Exercises 1',
            'path': 'Exercises 1',
            'is_answers': False,
            'exercises': [{'number': '1', 'content': f'*1.* Question {image}', 'answer': '', 'solution_steps': '', 'bbox': [], 'question_type': 'calculation'}],
            'content': {'original': f'*1.* Question {image}'},
        }]

    @staticmethod
    def _ready_cache(root: Path) -> tuple[Path, Path]:
        page = root / 'page_1'
        (page / 'imgs').mkdir(parents=True)
        (page / 'READY').write_text('ready\n', encoding='utf-8')
        (page / 'page.md').write_text('cached markdown', encoding='utf-8')
        (page / 'page.json').write_text('{"parsing_res_list": []}', encoding='utf-8')
        image = page / 'imgs' / 'figure.png'
        image.write_bytes(b'png-data')
        return root, image

    def test_ocr_configuration_reaches_extractor(self):
        env = {
            'EXERCISE_EXTRACTOR_VL_REC_SERVER_URL': 'http://localhost:8081/v1',
            'EXERCISE_EXTRACTOR_VL_REC_API_MODEL_NAME': 'PaddleOCR-VL-1.8-0.9B',
            'EXERCISE_EXTRACTOR_OCR_ENGINE': 'onnxruntime',
            'EXERCISE_EXTRACTOR_OCR_DEVICE': 'cpu',
        }
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.pdf'
            source.write_bytes(b'pdf')
            env['EXERCISE_EXTRACTOR_MODEL_DIR'] = directory
            with patch.dict(os.environ, env), \
                    patch('exercise_extractor.web_app._prepare_source', return_value=(str(source), 'pdf', '')), \
                    patch('exercise_extractor.web_app.extract_exercise', return_value=[]) as extract:
                _run_extraction([str(source)], 'test', 'exercise_book')
        for key, value in env.items():
            self.assertEqual(extract.call_args.kwargs[key.removeprefix('EXERCISE_EXTRACTOR_').lower()], value)

    def test_image_input_keeps_image_semantics_and_unconfigured_keys_are_not_passed(self):
        with tempfile.TemporaryDirectory() as directory:
            prepared_pdf = Path(directory) / 'prepared.pdf'
            prepared_pdf.write_bytes(b'generated pdf')
            image_path = str(Path(directory) / 'scan.png')
            settings = {
                'model_dir': directory,
                'ocr_engine': '',
                'ocr_device': '',
                'vl_rec_server_url': 'https://page.example/v1?api_key=embedded',
                'vl_rec_api_model_name': 'PaddleOCR-VL-1.8-0.9B',
                'vl_rec_api_key': 'stale-page-key',
                'vl_rec_max_concurrency': 2,
                'toc_api_base_url': '',
                'toc_vllm_name': 'qwen3.7-flash',
                'toc_api_key': 'stale-toc-key',
                'toc_ocr_engine': '',
                'toc_ocr_device': '',
            }
            with patch('exercise_extractor.web_app._prepare_source', return_value=(str(prepared_pdf), 'image', '')), patch(
                    'exercise_extractor.web_app.extract_exercise', return_value=[]) as extract:
                _run_extraction([image_path], 'scan', 'exercise_book', settings)
            self.assertEqual(extract.call_args.args[0], [image_path])
            self.assertEqual(extract.call_args.kwargs['vl_rec_server_url'], '')
            self.assertEqual(extract.call_args.kwargs['vl_rec_api_key'], '')
            self.assertEqual(extract.call_args.kwargs['toc_api_key'], '')

    def test_empty_extraction_reports_error(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch('exercise_extractor.web_app._run_extraction', return_value=([], Path(directory))):
            response = TestClient(app).post('/api/extract', files={'files': ('page.png', b'test', 'image/png')})
        self.assertEqual(response.status_code, 422)
        self.assertIn('No exercises found', response.json()['detail'])

    def test_config_reports_oss_only_when_all_required_values_exist(self):
        from exercise_extractor.web_app import get_config
        with patch.dict(os.environ, {}, clear=True):
            os.environ['EXERCISE_EXTRACTOR_WEB_SETTINGS_FILE'] = str(Path(self.settings_directory.name) / 'settings.json')
            self.assertEqual(get_config(), {'oss_available': False})
        config = {
            'EXERCISE_EXTRACTOR_OSS_ENDPOINT': 'localhost:9000',
            'EXERCISE_EXTRACTOR_OSS_ACCESS_KEY': 'key',
            'EXERCISE_EXTRACTOR_OSS_SECRET_KEY': 'secret',
            'EXERCISE_EXTRACTOR_OSS_BUCKET': 'bucket',
        }
        with patch.dict(os.environ, config, clear=True):
            self.assertEqual(get_config(), {'oss_available': True})

    def test_extract_returns_local_preview_and_zip_with_relative_image(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as directory:
            cache_root, image = self._ready_cache(Path(directory) / 'cache' / 'markdown')
            env = {
                'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': str(Path(directory) / 'results'),
                'EXERCISE_EXTRACTOR_OSS_ENDPOINT': '',
                'EXERCISE_EXTRACTOR_OSS_ACCESS_KEY': '',
                'EXERCISE_EXTRACTOR_OSS_SECRET_KEY': '',
                'EXERCISE_EXTRACTOR_OSS_BUCKET': '',
            }
            with patch.dict(os.environ, env), patch(
                    'exercise_extractor.web_app._run_extraction',
                    return_value=(self._section(str(image)), cache_root)):
                response = client.post('/api/extract', files={'files': ('source.pdf', b'pdf', 'application/pdf')})
                self.assertEqual(response.status_code, 200, response.text)
                body = response.json()
                self.assertEqual(body['storage'], 'local')
                self.assertRegex(body['image_base_url'], r'^/api/results/[0-9a-f]{32}/$')
                self.assertIn(body['image_base_url'], body['sections'][0]['content']['original'])
                asset = body['sections'][0]['content']['original'].split('src="', 1)[1].split('"', 1)[0]
                self.assertEqual(client.get(asset).content, b'png-data')
                download = client.get(body['download_url'])
                self.assertEqual(download.status_code, 200)
                with zipfile.ZipFile(BytesIO(download.content)) as archive:
                    self.assertEqual(set(archive.namelist()) - {'images/'}, {'collection.md', 'collection.json', next(item for item in archive.namelist() if item.startswith('images/') and item != 'images/')})
                    markdown = archive.read('collection.md').decode()
                    self.assertRegex(markdown, r'images/page_1/[0-9a-f]{16}_figure\.png')
                    self.assertIn('"question_type": "calculation"', archive.read('collection.json').decode())

    def test_extract_rejects_local_image_from_another_cache(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as directory:
            cache_root, _ = self._ready_cache(Path(directory) / 'current' / 'markdown')
            other = Path(directory) / 'other' / 'page_1' / 'imgs' / 'secret.png'
            other.parent.mkdir(parents=True)
            other.write_bytes(b'other')
            env = {'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': str(Path(directory) / 'results')}
            with patch.dict(os.environ, env), patch(
                    'exercise_extractor.web_app._run_extraction',
                    return_value=(self._section(str(other)), cache_root)):
                response = client.post('/api/extract', files={'files': ('source.pdf', b'pdf', 'application/pdf')})
            self.assertEqual(response.status_code, 422)
            self.assertIn('settings or source data', response.json()['detail'])

    def test_oss_preview_uses_public_url_and_requires_configuration(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as directory:
            cache_root, image = self._ready_cache(Path(directory) / 'cache' / 'markdown')
            env = {
                'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': str(Path(directory) / 'results'),
                'EXERCISE_EXTRACTOR_OSS_ENDPOINT': 'localhost:9000',
                'EXERCISE_EXTRACTOR_OSS_ACCESS_KEY': 'key',
                'EXERCISE_EXTRACTOR_OSS_SECRET_KEY': 'secret',
                'EXERCISE_EXTRACTOR_OSS_BUCKET': 'exercises',
            }
            def public_urls(images, result_dir, run_id, settings):
                return {relative: f'https://images.example/{run_id}/{relative}' for relative in images.values()}
            with patch.dict(os.environ, env), patch(
                    'exercise_extractor.web_app._run_extraction',
                    return_value=(self._section(str(image)), cache_root)), patch(
                    'exercise_extractor.web_app._upload_oss', side_effect=public_urls) as upload:
                response = client.post('/api/extract', data={'use_oss': 'true'}, files={'files': ('source.pdf', b'pdf', 'application/pdf')})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['storage'], 'oss')
            self.assertIn('https://images.example/', response.json()['sections'][0]['content']['original'])
            upload.assert_called_once()

    def test_legacy_markdown_endpoint_still_returns_markdown(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, {'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': directory}), patch(
                    'exercise_extractor.web_app._run_extraction',
                    return_value=(self._section(), Path(directory) / 'unused')):
            response = client.post('/api/export-markdown', files={'files': ('source.pdf', b'pdf', 'application/pdf')})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('*1.* Question', response.text)
