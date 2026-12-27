from concurrent.futures import CancelledError
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import pymupdf

from exercise_extractor import ocr
from exercise_extractor.ocr_cache import page_cache_is_ready


class TestOcrCancellation(TestCase):
    def test_cancellation_stops_batches_without_invalidating_ready_pages(self):
        cancelled = Event()
        batch_count = 0

        def check_cancelled():
            if cancelled.is_set():
                raise CancelledError()

        result = SimpleNamespace(
            save_to_markdown=lambda save_path, **_: Path(save_path).write_text("1. 已识别。", encoding="utf-8"),
            save_to_json=lambda save_path, **_: Path(save_path).write_text("{}", encoding="utf-8"),
        )

        def predict_iter(images):
            nonlocal batch_count
            batch_count += 1
            if batch_count == 2:
                cancelled.set()
            return iter([result])

        with TemporaryDirectory() as directory:
            path = Path(directory) / "source.pdf"
            with pymupdf.open() as source:
                for _ in range(3):
                    source.new_page()
                source.save(path)
            markdown_path = str(Path(directory) / "markdown")
            args = SimpleNamespace(input=str(path), check_cancelled=check_cancelled)
            sections = [{"has_exercise": True, "exercise_page_range": [1, 4]}]
            pipeline = SimpleNamespace(predict_iter=predict_iter)
            with patch.object(ocr, "OCR_PAGE_BATCH_SIZE", 1), \
                    patch.object(ocr, "image_from_page"), \
                    patch.object(ocr, "_retry_answer_lines", return_value=result), \
                    patch.object(ocr, "create_ocr_pipeline") as retry:
                with self.assertRaises(CancelledError):
                    ocr.ocr_pages(args, sections, markdown_path, pipeline)
                retry.assert_not_called()
            self.assertEqual(batch_count, 2)
            self.assertTrue(page_cache_is_ready(markdown_path, 1))
            self.assertFalse(page_cache_is_ready(markdown_path, 2))
            self.assertFalse(page_cache_is_ready(markdown_path, 3))
