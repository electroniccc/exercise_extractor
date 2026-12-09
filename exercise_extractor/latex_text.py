"""将 LaTeX 文本转换为 Unicode 纯文本，供内部比较使用。"""

from functools import lru_cache
import re

from pylatexenc.latex2text import LatexNodes2Text

_DISPLAY_MATH_RE = re.compile(r"(?<!\$)\$\$(.+?)\$\$(?!\$)", re.DOTALL)


def normalize_display_math(text: str) -> str:
    """去除 $$ 块级公式内部及前后的多余空格，并保证其独立成段以便 KaTeX 渲染。"""
    if not text or "$$" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        formula = match.group(1).strip()
        if not formula:
            return ""
        return f"\n\n$${formula}$$\n\n"

    normalized = _DISPLAY_MATH_RE.sub(_replace, text)
    normalized = re.sub(r"[ \t]+\n", "\n", normalized)
    normalized = re.sub(r"\n[ \t]+(?=\$\$)", "\n", normalized)
    normalized = re.sub(r"\$\$\n\n[ \t]+", "$$\n\n", normalized)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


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
