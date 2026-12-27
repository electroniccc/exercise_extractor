"""LaTeX 的 Markdown 排版及内部文本比较。"""

from functools import lru_cache
import re

from pylatexenc.latex2text import LatexNodes2Text

_MARKDOWN_MATH_RE = re.compile(
    r"(?P<literal>^[ \t]{0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n"
    r"[\s\S]*?(?:^[ \t]{0,3}(?P=fence)[`~]*[ \t]*(?=\r?$)|\Z)"
    r"|(?P<ticks>`+)(?!`)[\s\S]*?(?<!`)(?P=ticks)(?!`)"
    r"|<!--[\s\S]*?(?:-->|\Z)|\\[\\$`])"
    r"|(?<!\$)\$\$(?!\$)(?P<display>(?:\\[\s\S]|(?!\$\$)[^\\])*?)\$\$(?!\$)"
    r"|\\\[(?P<bracket>(?:\\[\s\S]|[^\\])*?)\\\]"
    r"|(?<!\$)\$(?!\$)(?P<inline>(?:\\[^\r\n]|[^\\$\r\n])+?)\$(?![\d$])"
    r"|\\\((?P<paren>(?:\\[^\r\n]|[^\\\r\n])*?)\\\)",
    re.MULTILINE,
)


def normalize_display_math(text: str) -> str:
    """保留 Markdown 入口的显示公式处理，已标准化的块公式保持逐行格式。"""
    if not text or "$$" not in text:
        return text

    def replace(match: re.Match[str]) -> str:
        original = match["display"]
        if original is None:
            return match[0]
        formula = original.strip()
        if not formula:
            return ""
        if original.startswith("\n") and original.endswith("\n"):
            return match[0]
        return f"\n\n$${formula}$$\n\n"

    normalized = _MARKDOWN_MATH_RE.sub(replace, text)
    if normalized == text:
        return text
    normalized = re.sub(r"[ \t]+\n", "\n", normalized)
    normalized = re.sub(r"\n[ \t]+(?=\$\$)", "\n", normalized)
    normalized = re.sub(r"\$\$\n\n[ \t]+", "$$\n\n", normalized)
    return re.sub(r"\n{3,}", "\n\n", normalized).strip()


def normalize_ocr_math(text: str) -> str:
    """规范 OCR 文本中块公式的分隔符、段落空行和行内公式边界。"""
    if not text or not any(mark in text for mark in ("$", r"\[", r"\(")):
        return text

    blocks: list[str] = []
    prose: list[str] = []
    offset = 0
    for match in _MARKDOWN_MATH_RE.finditer(text):
        prose.append(text[offset:match.start()])
        offset = match.end()
        display = (match["display"] or match["bracket"] or "").strip()
        inline = (match["inline"] or match["paren"] or "").strip()
        if display:
            before = "".join(prose).strip()
            if before:
                blocks.append(before)
            blocks.append(f"$$\n{display}\n$$")
            prose.clear()
        elif inline:
            prose.append(f"${inline}$")
        else:
            prose.append(match[0])

    tail = "".join(prose) + text[offset:]
    if not blocks:
        return tail
    if tail.strip():
        blocks.append(tail.strip())
    return "\n\n".join(blocks)


@lru_cache(maxsize=1)
def _converter() -> LatexNodes2Text:
    # math_mode="text" 将公式内容转换为普通文本/Unicode，适合搜索与相似度比较。
    return LatexNodes2Text(math_mode="text")


def latex_to_unicode(text: str) -> str:
    """将 LaTeX 标记转成可比较的 Unicode 文本，不用于渲染或改写输出内容。"""
    if not text or not isinstance(text, str):
        return ""
    # 大多数题目文字不含 TeX 结构，跳过解析以降低 bbox 匹配阶段的开销。
    if "\\" not in text and "$" not in text:
        return text
    return _converter().latex_to_text(text)
