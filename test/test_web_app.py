import asyncio
import json
import os
import tempfile
import threading
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import UploadFile
from fastapi.testclient import TestClient
from exercise_extractor.web_app import app, extract_stream, _run_extraction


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

    def test_web_extraction_has_cpu_defaults_and_no_required_model_setting(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.pdf'
            source.write_bytes(b'pdf')
            with patch.dict(os.environ, {'XDG_CACHE_HOME': directory}), patch(
                    'exercise_extractor.web_app.extract_exercise', return_value=[]) as extract:
                _run_extraction([str(source)], 'test', 'exercise_book', {
                    'model_dir': '', 'ocr_engine': '', 'ocr_device': '',
                    'toc_ocr_engine': '', 'toc_ocr_device': '',
                })
                defaults = extract.call_args.kwargs
                _run_extraction([str(source)], 'test', 'exercise_book', {'ocr_device': 'gpu'})
                override = extract.call_args.kwargs
        self.assertEqual(defaults['model_dir'], str(Path(directory) / 'exercise_extractor' / 'models'))
        self.assertEqual((defaults['ocr_engine'], defaults['ocr_device']), ('onnxruntime', 'cpu'))
        self.assertEqual((defaults['toc_ocr_engine'], defaults['toc_ocr_device']), ('onnxruntime', 'cpu'))
        self.assertEqual(override['ocr_device'], 'gpu')
        self.assertEqual(override['toc_ocr_device'], 'cpu')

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

    @staticmethod
    def _sse_event(frame):
        event, data = frame.strip().split('\n', 1)
        return event.removeprefix('event: '), json.loads(data.removeprefix('data: '))

    def test_stream_delivers_sections_before_the_archive_is_published(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_root, image = self._ready_cache(Path(directory) / 'cache' / 'markdown')
            results = Path(directory) / 'results'
            first = self._section(str(image))[0]
            second = {**self._section()[0], 'title': 'Exercises 2'}
            received_first = threading.Event()

            def sections():
                yield first
                if not received_first.wait(timeout=3):
                    raise RuntimeError('first section was not streamed')
                yield second

            async def consume():
                response = await extract_stream([UploadFile(BytesIO(b'pdf'), filename='source.pdf')], 'textbook', False)
                iterator = response.body_iterator
                self.assertEqual(response.media_type, 'text/event-stream')
                self.assertEqual(await anext(iterator), ': connected\n\n')
                event, partial = self._sse_event(await anext(iterator))
                self.assertEqual(event, 'section')
                self.assertEqual(partial['section']['title'], first['title'])
                asset = partial['section']['content']['original'].split('src="', 1)[1].split('"', 1)[0]
                self.assertEqual(TestClient(app).get(asset).content, b'png-data')
                result_url = partial['image_base_url'].rstrip('/')
                self.assertEqual(TestClient(app).get(f'{result_url}/download').status_code, 404)
                self.assertEqual(TestClient(app).put(result_url, json={'revision': 'pending', 'sections': []}).status_code, 404)
                received_first.set()
                event, partial = self._sse_event(await anext(iterator))
                self.assertEqual((event, partial['section']['title']), ('section', second['title']))
                event, complete = self._sse_event(await anext(iterator))
                self.assertEqual(event, 'complete')
                self.assertEqual([section['title'] for section in complete['sections']], [first['title'], second['title']])
                self.assertEqual(complete, TestClient(app).get(result_url).json())
                self.assertEqual([frame async for frame in iterator], [])

            with patch.dict(os.environ, {'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': str(results)}), patch(
                    'exercise_extractor.web_app._iter_extraction', return_value=(sections(), cache_root)):
                asyncio.run(consume())

    def test_stream_reports_failure_without_publishing_partial_results(self):
        def sections():
            yield self._section()[0]
            raise RuntimeError('private OCR service failure')

        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, {'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': directory}), patch(
                'exercise_extractor.web_app._iter_extraction', return_value=(sections(), Path(directory))):
            response = TestClient(app).post('/api/extract/stream', files={'files': ('source.pdf', b'pdf', 'application/pdf')})
            self.assertEqual(response.status_code, 200)
            events = [self._sse_event(frame) for frame in response.text.split('\n\n') if frame.startswith('event:')]
            self.assertEqual([event for event, _ in events], ['section', 'error'])
            self.assertIn('识别文档与切分习题失败', events[-1][1]['detail'])
            self.assertNotIn('private OCR service failure', response.text)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_stream_disconnect_stops_the_worker_and_removes_partial_results(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / 'results'
            cache_root, image = self._ready_cache(Path(directory) / 'cache' / 'markdown')
            staged_paths = []
            processing_next = threading.Event()
            worker_stopped = threading.Event()

            def fake_extraction(paths, *args, check_cancelled):
                staged_paths.extend(map(Path, paths))

                def sections():
                    try:
                        yield self._section(str(image))[0]
                        processing_next.set()
                        for _ in range(300):
                            check_cancelled()
                            worker_stopped.wait(0.01)
                        raise RuntimeError('worker did not receive cancellation')
                    finally:
                        worker_stopped.set()

                return sections(), cache_root

            async def disconnect():
                preview_sent = asyncio.Event()
                frames = []
                response = await extract_stream(
                    [UploadFile(BytesIO(b'pdf'), filename='source.pdf')], 'textbook', False,
                )

                async def receive():
                    await preview_sent.wait()
                    self.assertTrue(await asyncio.to_thread(processing_next.wait, 3))
                    return {'type': 'http.disconnect'}

                async def send(message):
                    body = message.get('body', b'').decode()
                    if body:
                        frames.append(body)
                    if body.startswith('event: section'):
                        preview_sent.set()

                await asyncio.wait_for(
                    response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send),
                    timeout=3,
                )
                self.assertTrue(await asyncio.to_thread(worker_stopped.wait, 3))

                async def wait_for_cleanup():
                    while any(results.iterdir()):
                        await asyncio.sleep(0.01)

                await asyncio.wait_for(wait_for_cleanup(), timeout=3)
                self.assertTrue(staged_paths)
                self.assertTrue(all(not path.exists() for path in staged_paths))
                self.assertEqual(len(frames), 2)
                self.assertTrue(image.is_file())

            with patch.dict(os.environ, {'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': str(results)}), patch(
                'exercise_extractor.web_app._iter_extraction', side_effect=fake_extraction,
            ):
                asyncio.run(disconnect())

    def test_stream_explains_wrapped_ocr_timeout(self):
        def sections():
            yield self._section()[0]
            raise RuntimeError('private OCR configuration') from httpx.ReadTimeout('private endpoint')

        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, {'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': directory}), patch(
                'exercise_extractor.web_app._iter_extraction', return_value=(sections(), Path(directory))):
            response = TestClient(app).post(
                '/api/extract/stream', data={'doc_type': 'exampaper'},
                files={'files': ('source.pdf', b'pdf', 'application/pdf')},
            )
        self.assertIn('OCR 服务请求超时', response.text)
        self.assertIn('正文 OCR', response.text)
        self.assertNotIn('目录 OCR', response.text)
        self.assertNotIn('private', response.text)

    def test_stream_explains_oss_failure_without_publishing_archive(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, {'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': directory}), patch(
                'exercise_extractor.web_app._oss_available', return_value=True), patch(
                'exercise_extractor.web_app._iter_extraction',
                return_value=(iter(self._section()), Path(directory))), patch(
                'exercise_extractor.web_app._upload_oss', side_effect=RuntimeError('private storage error')):
            response = TestClient(app).post(
                '/api/extract/stream', data={'use_oss': 'true'},
                files={'files': ('source.pdf', b'pdf', 'application/pdf')},
            )
            self.assertIn('习题配图上传 OSS 失败', response.text)
            self.assertNotIn('private storage error', response.text)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_extract_stream_rejects_empty_file_before_starting(self):
        response = TestClient(app).post(
            '/api/extract/stream', files=[
                ('files', ('page-1.png', b'png', 'image/png')),
                ('files', ('page-2.png', b'', 'image/png')),
            ],
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn('第 2 个文件为空', response.json()['detail'])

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
            def public_urls(images, result_dir, run_id, settings, check_cancelled):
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

    def test_save_correction_reparses_sections_and_regenerates_portable_zip(self):
        scenario = Path(__file__).with_name('test_scenarios') / 'web_manual_correction.txt'
        client = TestClient(app)
        for doc_type in ('textbook', 'exercise_book', 'exampaper'):
            for use_oss in (False, True):
                with self.subTest(doc_type=doc_type, use_oss=use_oss), tempfile.TemporaryDirectory() as directory:
                    cache_root, image = self._ready_cache(Path(directory) / 'cache' / 'markdown')
                    first = self._section(str(image))[0]
                    first['title'] = '一、选择题' if doc_type == 'exampaper' else '习题一'
                    first['content']['original'] = first['content']['original'].replace('*1.*', '*10.*') + '\n\n*12.* 后一题'
                    first['exercises'][0].update(original_number='10', pages=[3], question_type='single_choice')
                    bbox = [{'page': 5, 'bbox': [1, 2, 3, 4]}]
                    first['exercises'].append({'number': '2', 'original_number': '12', 'pages': [5], 'bbox': bbox, 'content': '后一题', 'question_type': 'single_choice'})
                    untouched = self._section()[0]
                    env = {'EXERCISE_EXTRACTOR_WEB_RESULTS_DIR': str(Path(directory) / 'results')}
                    with patch.dict(os.environ, env), patch('exercise_extractor.web_app._oss_available', return_value=True), patch(
                            'exercise_extractor.web_app._run_extraction', return_value=([first, untouched], cache_root)), patch(
                            'exercise_extractor.web_app._upload_oss', side_effect=lambda images, *args: {
                                name: f'https://images.example/{name}' for name in images.values()
                            }) as upload:
                        response = client.post('/api/extract', data={'doc_type': doc_type, 'use_oss': str(use_oss)}, files={'files': ('source.pdf', b'pdf', 'application/pdf')})
                        self.assertEqual(response.status_code, 200, response.text)
                        initial = response.json()
                        result_url = initial['image_base_url'].rstrip('/')
                        img = initial['sections'][0]['content']['original'].split('src="', 1)[1].split('"', 1)[0]
                        markdown = scenario.read_text(encoding='utf-8').replace('{{image}}', img)
                        edited = {'revision': initial['revision'], 'sections': [{'index': 0, 'markdown': markdown}]}
                        saved = client.put(result_url, json=edited)
                        self.assertEqual(saved.status_code, 200, saved.text)
                        result = saved.json()
                        self.assertEqual(result, client.get(result_url).json())
                        self.assertNotEqual(initial['revision'], result['revision'])
                        self.assertEqual(result['sections'][1], initial['sections'][1])
                        self.assertEqual(result['sections'][0]['content']['original'], markdown)
                        questions = result['sections'][0]['exercises']
                        self.assertEqual([q['original_number'] or q['number'] for q in questions], ['10', '11', '12'])
                        self.assertIn('$x^2=4$', questions[0]['content'])
                        self.assertEqual(questions[1]['solution_steps'], '两边同时除以二。')
                        self.assertEqual(questions[1]['answer'], 'B。')
                        self.assertEqual(questions[1]['bbox'], [])
                        self.assertEqual(questions[2]['pages'], [5])
                        self.assertEqual(questions[2]['bbox'], bbox)
                        if doc_type == 'exampaper':
                            self.assertEqual(questions[1]['question_type'], 'single_choice')
                        self.assertEqual(upload.call_count, int(use_oss))

                        archive_data = client.get(result['download_url']).content
                        with zipfile.ZipFile(BytesIO(archive_data)) as archive:
                            portable_image = next(name for name in archive.namelist() if name.endswith('.png'))
                            self.assertEqual(archive.read(portable_image), b'png-data')
                            self.assertIn(markdown.replace(img, portable_image).strip(), archive.read('collection.md').decode())
                            self.assertEqual(json.loads(archive.read('collection.json'))[0]['exercises'][1]['answer'], 'B。')

                        self.assertEqual(client.put(result_url, json=edited).status_code, 409)
                        invalid = {'revision': result['revision'], 'sections': [
                            {'index': 0, 'markdown': markdown},
                            {'index': 1, 'markdown': '*1.* ![不存在的图片](images/page_1/missing.png)'},
                        ]}
                        self.assertEqual(client.put(result_url, json=invalid).status_code, 422)
                        self.assertEqual(client.get(result['download_url']).content, archive_data)
