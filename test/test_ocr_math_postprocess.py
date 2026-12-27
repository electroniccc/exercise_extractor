from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from exercise_extractor import pipeline
from exercise_extractor.latex_text import normalize_ocr_math
from exercise_extractor.ocr import _save_ocr_result
from exercise_extractor.postprocess import normalize_ocr_exercise_math, render_exercise_markdown
from exercise_extractor.public_schema import flatten_public_sections
from exercise_extractor.utils import compute_file_hash


class TestOcrMathPostprocess(TestCase):
    def test_math_spacing_preserves_code_and_formula_contents(self):
        source = (
            r"已知 $ a_i + b_i $，保留 \$ 和 `$$ literal $$`。" + "\n"
            r"$$ a_1+a_2+\cdots+a_n, \tag*{(1)} $$" + "\n\n\n"
            "$$\n" r"\begin{aligned}x&=1\\ y&=2\end{aligned}" "\n$$\n"
            "~~~text\n$ untouched $\n$$ untouched $$\n~~~\n"
            r"正文 \( z \)。"
        )
        expected = (
            r"已知 $a_i + b_i$，保留 \$ 和 `$$ literal $$`。" + "\n\n"
            "$$\n" r"a_1+a_2+\cdots+a_n, \tag*{(1)}" "\n$$\n\n"
            "$$\n" r"\begin{aligned}x&=1\\ y&=2\end{aligned}" "\n$$\n\n"
            "~~~text\n$ untouched $\n$$ untouched $$\n~~~\n"
            "正文 $z$。"
        )
        self.assertEqual(normalize_ocr_math(source), expected)
        self.assertEqual(normalize_ocr_math(expected), expected)

    def test_answer_sections_use_the_same_rules(self):
        answer = {"content": "$ x $", "solution_steps": r"\[ y \]", "answer": "$$ z $$"}
        normalize_ocr_exercise_math({"answer_sections": [{"answers": [answer]}]})
        self.assertEqual(answer, {"content": "$x$", "solution_steps": "$$\ny\n$$", "answer": "$$\nz\n$$"})

    def test_render_keeps_labels_outside_display_math(self):
        node = {
            "has_exercise": True, "title": "习题",
            "exercises": [{
                "number": "1", "content": "$$ x $$",
                "solution_steps": "$$ y $$", "answer": "$$ z $$",
            }],
        }
        normalize_ocr_exercise_math(node)
        self.assertEqual(
            render_exercise_markdown(node),
            "*1.*\n\n$$\nx\n$$\n\n**解**:\n\n$$\ny\n$$\n\n**答**:\n\n$$\nz\n$$\n\n",
        )

    def test_batch_and_stream_normalize_results_from_unmodified_cache(self):
        raw = "## 习题\n\n1. 已知 $ x $，求和。\n $$ x+y \\tag*{(1)} $$ \n继续计算。\n"
        source_sections = [{
            "title": "习题", "has_exercise": True, "exercise_page_range": [1, 2], "children": [],
        }]
        with TemporaryDirectory() as directory:
            source = Path(directory, "source.pdf")
            source.write_bytes(b"cached PDF")
            cache_root = Path(directory, "exercise_extractor", compute_file_hash(source), "markdown")
            result = SimpleNamespace(
                save_to_markdown=lambda save_path, **_: Path(save_path).write_text(raw, encoding="utf-8"),
                save_to_json=lambda save_path, **_: Path(save_path).write_text('{"parsing_res_list": []}', encoding="utf-8"),
            )
            _save_ocr_result(result, 1, str(cache_root))
            cached_markdown = cache_root / "page_1" / "page.md"
            self.assertEqual(cached_markdown.read_text(encoding="utf-8"), raw)
            args = SimpleNamespace(
                input=str(source), output=None, ocr_cache=directory, doc_type="exercise_book",
            )
            with patch.object(pipeline, "build_sections", side_effect=lambda *_, **__: deepcopy(source_sections)), \
                    patch.object(pipeline, "create_ocr_pipeline"), patch.object(pipeline, "ocr_pages"):
                batch = flatten_public_sections(pipeline.run_pipeline(args, write_outputs_enabled=False))
                streamed = flatten_public_sections(list(pipeline.iter_sections(args)))
            expected = "已知 $x$，求和。\n\n$$\nx+y \\tag*{(1)}\n$$\n\n继续计算。"
            for sections in (batch, streamed):
                self.assertEqual(sections[0]["exercises"][0]["content"], expected)
                self.assertIn(expected, sections[0]["content"]["original"])
            self.assertEqual(cached_markdown.read_text(encoding="utf-8"), raw)
