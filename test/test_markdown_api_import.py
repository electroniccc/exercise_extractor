import subprocess
import sys
import unittest


class MarkdownImportBoundaryTests(unittest.TestCase):
    def test_markdown_api_and_matcher_do_not_load_extraction_dependencies(self):
        code = (
            "import sys; "
            "from exercise_extractor import extract_exercise_from_markdown, match_answers; "
            "sections = list(extract_exercise_from_markdown('*1.* Solve $x=2$.')); "
            "assert len(sections) == 1; "
            "assert sections[0]['exercises'][0]['content'] == 'Solve $x=2$.'; "
            "assert callable(match_answers); "
            "assert not any(name in sys.modules for name in "
            "('pymupdf', 'cv2', 'numpy', 'PIL', 'paddleocr', 'minio', 'openai', 'sympy'))"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
