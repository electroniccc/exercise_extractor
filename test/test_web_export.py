import unittest

from exercise_extractor.web_export import build_collection_markdown


class TestWebExport(unittest.TestCase):
    def test_exports_ordered_sections_as_one_markdown_document(self):
        markdown = build_collection_markdown(
            [
                {"title": "Chapter 1", "content": {"original": "*1.* First question"}},
                {"title": "Answers", "is_answers": True, "answer_sections": [], "content": {"original": "1. First answer"}},
                {"title": "Chapter 2", "content": {"original": "*2.* Second question"}},
            ],
            "Course Book",
        )
        self.assertEqual(
            markdown,
            "# Course Book\n\n## Chapter 1\n\n*1.* First question\n\n"
            "## Answers\n\n1. First answer\n\n## Chapter 2\n\n*2.* Second question\n",
        )

    def test_rejects_local_or_expiring_image_references(self):
        for target in ("../cache/page.png", "https://images.example/page.png?X-Amz-Signature=temporary"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                build_collection_markdown(
                    [{"title": "Exercises", "content": {"original": f"*1.* ![figure]({target})"}}],
                    "Course Book",
                )


if __name__ == "__main__":
    unittest.main()
