"""Markdown workbook parsing and answer matching helpers without OCR imports."""

from __future__ import annotations

import re
from collections.abc import Iterator

from . import answers, exampaper
from .exercise_book import _normalize_exercise_prefixes
from .extraction import attach_figures, convert_exercise_tables, extract_figures
from .parse_md_exercises import HEADING_RE, split_exercises, split_solutions_for_section
from .public_schema import public_answer_section_from_node, public_section_from_node
from .toc_detect import is_answers_title

def _renumber_markdown_exercises(exercises: list[dict]) -> None:
    """公共 Markdown 入口与 PDF 流程一样：按 section 内顺序重编号。"""
    sequence = 0
    for item in exercises:
        if item.get("number") == "__preamble__":
            continue
        sequence += 1
        if item.get("number") != str(sequence):
            item["original_number"] = item.get("number")
            item["number"] = str(sequence)
            item["separator"] = "."
def _markdown_page_range(exercises: list[dict]) -> list[int]:
    """由 Markdown 的可选 ``<!-- page: N -->`` 标记推导 section 页范围。"""
    pages = [
        page
        for item in exercises
        for page in item.get("pages") or []
        if isinstance(page, int) and page >= 1
    ]
    return [min(pages), max(pages) + 1] if pages else []


def _is_markdown_answers_title(title: str) -> bool:
    """识别 Markdown 答案总标题，额外接受简短的“答案：”。"""
    if is_answers_title(title):
        return True
    normalized = re.sub(r"[\s:：]+", "", title).lower()
    return normalized in {
        "答案",
        "参考答案",
        "答案及解析",
        "答案与解析",
        "习题答案",
        "习题解答",
    }


def _split_markdown_answer_tail(markdown: str) -> tuple[str, str | None, str | None]:
    """从首个答案标题处分离正文与答案尾部，并保留标题供答案切块使用。"""
    lines = markdown.splitlines()
    for index, line in enumerate(lines):
        if not HEADING_RE.match(line):
            continue
        heading = re.sub(r"^\s*#+\s*", "", line).strip()
        if _is_markdown_answers_title(heading):
            return "\n".join(lines[:index]), heading, "\n".join(lines[index:])
    return markdown, None, None


def extract_exercise_from_markdown(
    markdown: str,
    *,
    doc_type: str = "textbook",
    document_name: str = "",
    title: str = "习题",
    path: str | None = None,
) -> Iterator[dict]:
    """从 Markdown 切分习题，流式返回固定公共 section JSON。

    ``markdown`` 可以包含多个 Markdown 标题；普通课本和习题集会按解析出的
    标题自动分成独立 section。若遇到“答案 / 参考答案 / 习题解答”等答案总标题，
    其后内容会作为 ``is_answers: true`` 的答案 section 单独返回。没有标题时，
    全部内容归入 ``title``。试卷模式
    则沿用 PDF 试卷流程，按“一、选择题 / 二、填空题 / 三、解答题”等题型标题
    或英文 ``Section A/B`` 返回独立 section；无分节的英文卷返回 Questions section。
    Markdown 内若包含 ``<!-- page: N -->``，会保留习题页码；
    纯 Markdown 没有 OCR 原始 JSON，因此每题 ``bbox`` 固定为空数组。

    此接口与 ``extract_exercise`` 一样返回迭代器，但不需要模型、OCR 服务或
    缓存目录。返回内容始终是可 JSON 序列化的公共 section schema。
    """
    if not isinstance(markdown, str):
        raise TypeError("markdown 必须是字符串")
    if doc_type not in ("textbook", "exercise_book", "exampaper"):
        raise ValueError("doc_type 必须是 textbook、exercise_book 或 exampaper")
    if not isinstance(document_name, str) or not isinstance(title, str):
        raise TypeError("document_name 和 title 必须是字符串")
    if path is not None and not isinstance(path, str):
        raise TypeError("path 必须是字符串或 None")

    default_title = title.strip() or "习题"
    base_path = path.strip() if path else ""

    if doc_type == "exampaper":
        root = {
            "title": default_title,
            "has_exercise": True,
            "exampaper": True,
            "children": [],
            "exercise_page_range": [],
            "tail_search_used": False,
            "exercise_content": markdown,
        }
        exampaper.extract_exercises([root])

        def exampaper_sections() -> Iterator[dict]:
            for node in root.get("children", []):
                node_path = "/".join(
                    part for part in (base_path or default_title, node["title"]) if part
                )
                public = public_section_from_node(
                    node, path=node_path, document_name=document_name
                )
                if public is not None:
                    yield public

        return exampaper_sections()

    # 先统一抽取图片/表格，再一次性切题。split_exercises 会把真正的 Markdown
    # 标题记录到 item.section，并能识别被 OCR 错标为标题的题号行；因此不能在
    # 这里简单按 '#' 行预切，避免把 "### 3. 题目" 误拆成一个 section。
    question_markdown, answer_title, answer_markdown = _split_markdown_answer_tail(markdown)
    source = (
        _normalize_exercise_prefixes(question_markdown)
        if doc_type == "exercise_book"
        else question_markdown
    )
    source, figures = extract_figures(source)
    parsed = split_exercises(
        source,
        check_section_end=False,
        split_solutions=False,
    )
    grouped: dict[str, list[dict]] = {}
    order: list[str] = []
    for item in parsed:
        if item.get("number") == "__preamble__":
            continue
        section_title = str(item.get("section") or default_title).strip() or default_title
        if section_title not in grouped:
            grouped[section_title] = []
            order.append(section_title)
        grouped[section_title].append(item)

    def markdown_sections() -> Iterator[dict]:
        for section_title in order:
            exercises = grouped[section_title]
            split_solutions_for_section(
                exercises, section_title, doc_type=doc_type
            )
            attach_figures(exercises, figures)
            convert_exercise_tables(exercises)
            for item in exercises:
                if item.get("question_type") != "proof":
                    item["question_type"] = "short_answer"
                item.setdefault("answer", "")
                item.setdefault("solution_steps", "")
            _renumber_markdown_exercises(exercises)
            section_path = "/".join(
                part for part in (base_path, section_title) if part
            ) or section_title
            node = {
                "title": section_title,
                "has_exercise": True,
                "children": [],
                "exercise_page_range": _markdown_page_range(exercises),
                "tail_search_used": False,
                "exercises": exercises,
            }
            public = public_section_from_node(
                node, path=section_path, document_name=document_name
            )
            if public is not None:
                yield public

        if answer_title is not None and answer_markdown is not None:
            answer_path = "/".join(
                part for part in (base_path, answer_title) if part
            ) or answer_title
            yield public_answer_section_from_node(
                {
                    "title": answer_title,
                    "is_answers": True,
                    "exercise_page_range": [],
                    "answer_sections": answers.split_answer_sections(answer_markdown),
                },
                path=answer_path,
                document_name=document_name,
            )

    return markdown_sections()
