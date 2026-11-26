"""Regressions for scanned textbooks with section-level exercise sets."""
import unittest
from exercise_extractor.extraction import build_section_tree, extract_exercises
from exercise_extractor.public_schema import flatten_public_sections


def toc():
    return [{'title': '第一章 基础', 'page_num': 1, 'children': [
        {'title': '§1 实数', 'page_num': 1, 'children': [
            {'title': '一、性质', 'page_num': 1},
            {'title': '二、不等式', 'page_num': 3}]},
        {'title': '§2 数集', 'page_num': 4}]}]


class SectionSymbolTailTests(unittest.TestCase):
    def test_subtopics_do_not_own_section_exercises(self):
        tree = build_section_tree(toc(), doc_page_count=8)
        children = tree[0]['children'][0]['children']
        self.assertEqual([n['title'] for n in children], ['§1 实数'])
        self.assertEqual(children[0]['exercise_page_range'], [1, 5])

    def test_explicit_exercises_under_subtopics_are_preserved(self):
        source = toc()
        source[0]['children'][0]['children'][0]['children'] = [
            {'title': '习题1.1', 'page_num': 2}]
        tree = build_section_tree(source, doc_page_count=8)
        def titles(nodes):
            return [n['title'] for n in nodes if n.get('has_exercise')] + [
                t for n in nodes for t in titles(n.get('children', []))]
        self.assertIn('习题1.1', titles(tree))

    def test_matching_boundary_keeps_exercise_heading_on_same_page(self):
        tree = build_section_tree(toc(), doc_page_count=8)
        def populate(nodes):
            for n in nodes:
                if n.get('has_exercise'):
                    n['exercise_content'] = (
                        '<!-- page: 4 -->\n### 习题1.1\n\n'
                        '1. Prove the first claim.\n\n2. Prove the second claim.\n\n'
                        '## §2 数集\n\n1. Unrelated definition.\n')
                populate(n.get('children', []))
        populate(tree)
        extract_exercises(tree)
        result = flatten_public_sections(tree, document_name='Synthetic textbook')
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['title'], '1 实数')
        self.assertEqual(len(result[0]['exercises']), 2)
        self.assertNotIn('Unrelated', result[0]['content']['original'])

    def test_numbered_exposition_is_not_mixed_with_exercise_sequence(self):
        node = {'title': '§1 实数', 'implicit': True, 'has_exercise': True,
                'children': [], 'exercise_content': (
                    '## 一、性质\n\n1. Property A.\n\n2. Property B.\n\n'
                    '### 习题1.1\n\n1. First question.\n\n2. Second question.\n')}
        extract_exercises([node])
        self.assertEqual([e['content'] for e in node.get('exercises', [])],
                         ['First question.', 'Second question.'])

    def test_unnumbered_question_with_parenthesized_subparts_is_retained(self):
        node = {'title': '§6 函数图像', 'implicit': True, 'has_exercise': True,
                'children': [], 'exercise_content': (
                    '### 习题6.6\n\nSketch the following functions:\n\n'
                    '(1) y=x\n\n(2) y=x²\n')}
        tree = [node]
        extract_exercises(tree)
        result = flatten_public_sections(tree, document_name='Synthetic textbook')
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['exercises'][0]['number'], '1')
        self.assertIn('Sketch', result[0]['exercises'][0]['content'])
        self.assertIn('(2)', result[0]['exercises'][0]['content'])

    def test_cached_pages_to_public_sections_preserves_boundary_questions(self):
        import json
        import tempfile
        from pathlib import Path
        from exercise_extractor.extraction import combine_section_pages
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / 'page_4'
            page.mkdir()
            (page / 'page.md').write_text(
                '### 习题1.1\n\n1. First question.\n\n2. Second question.\n\n'
                '## §2 数集\n\n1. Not a question.\n', encoding='utf-8')
            (page / 'page.json').write_text(json.dumps({'parsing_res_list': []}))
            (page / 'READY').write_text('ready')
            tree = build_section_tree(toc(), doc_page_count=8)
            combine_section_pages(tree, directory)
            extract_exercises(tree)
            result = flatten_public_sections(tree, document_name='Synthetic textbook')
        self.assertEqual([s['title'] for s in result], ['1 实数'])
        self.assertEqual([e['pages'] for e in result[0]['exercises']], [[4, 4], [4, 4]])
        self.assertEqual([e['content'] for e in result[0]['exercises']],
                         ['First question.', 'Second question.'])

    def test_section_heading_and_exercises_on_one_page_keep_provenance(self):
        tree = [{'title': '§1 实数', 'children': [
            {'title': '§1 实数', 'implicit': True, 'has_exercise': True,
             'children': [], 'exercise_content': (
                 '<!-- page: 4 -->\n## §1 实数\n\nExposition.\n\n'
                 '### 习题1.1\n\n1. First question.\n\n2. Second question.\n')}]}]
        extract_exercises(tree)
        result = flatten_public_sections(tree, document_name='Synthetic textbook')
        self.assertEqual([e['pages'] for e in result[0]['exercises']], [[4, 4], [4, 4]])
