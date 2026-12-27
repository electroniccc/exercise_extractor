"""从 markdown 文本中按题号提取习题（与输入来源无关）。

设计目标：本模块只吃 markdown 字符串、吐出结构化的习题列表，不关心输入来自哪里
（PDF 分页 OCR 缓存 / 单个 markdown 文档 / 爬取的网页文本都可以）。将来新增
“直接输入 markdown 文档”的入口时，直接调用 split_exercises 即可。

习题项结构（dict）：
- number:    题号，"1"、"2"...；区间题号（如 "4—6."）为 "4-6"
- content:   题干（不含题号，行首的 "1. " 已被剥掉）
- separator: 题号后的分隔符（"."、"、"、"）"等），输出时还原用
- section:   所属小节名（来自 "# 开头的标题行"），如 "习题1-1（第16页）"
- pages:     [起始页, 结束页]，仅当文本里有 "<!-- page: N -->" 页标记时存在
"""

import re
from typing import TypedDict

from .latex_text import latex_to_unicode


class Exercise(TypedDict, total=False):
    """一道习题。number/content 必有；separator/section/pages 视情况存在；
    answer/solution_steps 每个习题都有（无内容时为空字符串）。

    question_type：题型标准英文枚举。课本/习题集由上层流程统一补为
    ``short_answer``；试卷流程按题型小节填写更具体的值。
    """

    number: str
    content: str
    separator: str
    section: str
    pages: list[int]
    bbox: list[dict[str, object]]
    question_type: str
    answer: str
    solution_steps: str

# 题号后常见分隔符：半角句点 / 全角句点 / 顿号 / 半角右括号 / 全角右括号（捕获组）
_NUMBER_SEPARATOR = r"\\?([.．、)）])"
_RIGHT_PAREN_SEPARATORS = (")", "）")
NAMED_EXERCISE_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?\*{0,2}(?:Exercise|Problem|Question)\s+"
    r"(\d+(?:\.\d+)*)(?:[.:])?\*{0,2}(?:\s+(.*)|\s*)$",
    re.IGNORECASE,
)
# 行首可能出现的 LaTeX/OCR 噪声前缀（星号、上下标标记、数学定界符等），
# 任何教材的 OCR 输出都可能带这类符号；只允许它们存在、不要求必须有。
_EXERCISE_JUNK = r"[*^{}\s$]*"
# 连字符型题号：既可能是区间（"4—6. ..."），也可能是章-题编号
# （"1-1. ..."）；后者要用两段题号参与递增判断，才能逐题切分。
EXERCISE_RANGE_RE = re.compile(
    r"^\s*"
    + _EXERCISE_JUNK
    + r"(\d{1,3})\s*"
    + _EXERCISE_JUNK
    + r"[—\-~～〜]\s*"
    + _EXERCISE_JUNK
    + r"(\d{1,3})\s*"
    + _EXERCISE_JUNK
    + _NUMBER_SEPARATOR
    + r"\*{0,2}(?!\d)\s*"
)
# 英文教材常把同一要求写在连续题号前，如 “35–38 Find the domain.”。
# 这行没有独立题号分隔符，只有后面确实紧跟起始题号时才作为共用要求。
SHARED_INSTRUCTION_RE = re.compile(
    r"^\s*(?:T\s+)?(\d{1,3})\s*[‐‑‒–—−－\-~～〜]\s*(\d{1,3})"
    r"(?:[.:：])?\s+(\S.*)$"
)
SHARED_RANGE_ONLY_RE = re.compile(
    r"^\s*(\d{1,3})\s*[‐‑‒–—−－\-~～〜]\s*(\d{1,3})\s*$"
)
SHARED_IN_EXERCISES_RE = re.compile(
    r"^\s*(?:In|For)\s+(?:Exercises?|Problems?|Questions?)\s+"
    r"(\d{1,3})\s*([‐‑‒–—−－\-~～〜]|and)\s*(\d{1,3})"
    r"\s*[,.:：]\s*(\S.*)$",
    re.IGNORECASE,
)
FOLLOWING_EXERCISES_RE = re.compile(
    r"^\s*For\s+the\s+following\s+(?:exercises?|problems?|questions?)\b",
    re.IGNORECASE,
)
_NUMBERED_HTML_DIV_RE = re.compile(
    r"^\s*<div\b[^>]*>\s*(\d{1,3}\s*[.．、)）])\s*</div>\s*$",
    re.IGNORECASE,
)
_IMAGE_TAG_RE = re.compile(r"<img\b", re.IGNORECASE)
_NUMBER_RANGE_LABEL_RE = re.compile(
    r"\s*(\d{1,3})\s*[—\-~～〜]\s*(\d{1,3})\s*"
)
# 普通题号："1. 求..."、"1．..."、"1、..."、"1）..."
# （(?!\d) 防止把 "2.5" 之类的小数误判为题号）
EXERCISE_NUM_RE = re.compile(
    r"^\s*"
    + _EXERCISE_JUNK
    + r"(\d{1,3})\s*"
    + _NUMBER_SEPARATOR
    + r"\*{0,2}(?!\d)\s*"
)
# 多级题号："1.1.1 证明..."、"1.1 证明..."、"1. 1.7 ..."、"1. 1. 10 ..."
# （OCR 常在点号后加空格）。允许 2 段及以上：不少教材按"章.题"编号
# （如周世勋《量子力学教程》的 "1.1 由黑体辐射公式导出…"）。
# 2 段数字在正文里也可能是节引用（如 "4.9 节的定理"），但不会单独成题：
# 会被后续的小节归属过滤 / 连续性校验 / 节尾匹配规则兜底。
EXERCISE_MULTI_RE = re.compile(
    r"^\s*"
    + _EXERCISE_JUNK
    + r"(\d{1,3}(?:\s*[.．]\s*\d{1,3})+)\s*[.．]?\*{0,2}\s*"
)
# 例题编号：教材中常见“例 1.2 …”或“例题1.2 …”，编号本身可能没有
# 额外分隔符。保留“例”前缀，供按节判断例题语境；后续公共输出重编号时
# 会把原始编号写入 original_number。
EXAMPLE_NUM_RE = re.compile(
    r"^\s*"
    + _EXERCISE_JUNK
    + r"(例(?:题)?\s*\d{1,3}(?:\s*[.．]\s*\d{1,3})*)"
    + r"\s*(?:[、)）]|[.．](?!\s*\d))?\*{0,2}\s*"
)
# markdown 标题行（# 开头）：作为小节边界，重置题号序列
HEADING_RE = re.compile(r"^\s*#")
# 页间标记：由 PDF 分页流程（combine_section_pages）插入，用于页码溯源；
# 纯 markdown 输入不含此标记，此时习题项不带 pages 字段
PAGE_MARKER_RE = re.compile(r"^\s*<!--\s*page:\s*(\d+)\s*-->\s*$")
# 块公式定界符。题号切分只应发生在正文行，不能把 ``$$ 74.000 ... $$``
# 这类显示公式中的数值误识别为多级题号。``\\[`` / ``\\]`` 同样按块公式处理。
DISPLAY_MATH_DELIMITER_RE = re.compile(r"(?<!\\)\$\$|\\\[|\\\]")
DISPLAY_MATH_START_RE = re.compile(r"^\s*(?:\$\$|\\\[)")
# 正文编号环境：定理/定义/引理/命题/推论（含英文）。数学教材正文里这类环境
# 独占一行（如“定理 5.1”“定义3.1”），而真实习题的题干/解答里几乎不会出现
# 这样的行。刻意不含“例”：例题在正文叙述里也常成行出现（如“例 1.24 证明…”），
# 用它做判定会误伤小节尾的真实习题。
BODY_ENV_RE = re.compile(
    r"^\s*(定理|定义|引理|命题|推论|"
    r"theorem|definition|lemma|proposition|corollary)"
    r"\s*[.．、:]?\s*\d",
    re.MULTILINE,
)
# OCR 偶尔把题号行渲染成 markdown 标题（如 "### 7.5 设氢原子的状态是"）。
# 只有"多级题号 + 习题动词开头"的标题行才还原为普通题号行，
# 避免误伤真正的章节标题（如 "### 4.5 狄拉克符号"、"### 2. 全同粒子体系"）。
EXERCISE_HEADING_RE = re.compile(
    r"^\s*[*^{}$\s]*\d{1,3}(?:\s*[.．]\s*\d{1,3})+\s*"
    r"(求(?![导])|设|证明|判断|计算|试|若|已知|利用|推导|导出|指出|写出|说明|确定|讨论|"
    r"解(?![析答应决释])|化简|展开|验证|应用|找出|建立|问|求解)"
)
# 当 OCR 损坏了显示公式定界符时，递增的普通题号仍可能出现在公式状态中。
# 只有题号后跟常见题目指令/动词时才允许恢复，避免把公式中的编号当成新题。
_EXERCISE_PROMPT_START_RE = re.compile(
    r"^(?:求|设|证明|试|若|已知|用|利用|判断|计算|讨论|确定|说明|写出|指出|"
    r"推导|导出|验证|应用|求出|求证|解释|比较|列出|find|prove|show|use|"
    r"let|assume|suppose|determine|evaluate|calculate|discuss|verify|explain|"
    r"compare|state|write|derive)",
    re.IGNORECASE,
)
_EXPLICIT_MARKDOWN_EXERCISE_RE = re.compile(r"^\s*\*{1,2}\d{1,3}(?:[.．、)）]|[—\-~～〜]\d{1,3}[.．、)）])\*{1,2}")
_ESCAPED_EXERCISE_NUMBER_RE = re.compile(r"^\s*\d{1,3}\\[.．、)）]")
# 题干后的答案段：行首“答”开头（答：/答:/答/[答]/（答）/(答)），该行起到题目
# 结束都是答案。裸“答”分支用负向断言排除“答案/答题/答 案”等非答案段字样。
ANSWER_START_RE = re.compile(
    r"^\s*(?:"
    r"\*\*\s*答\s*\*\*[：:]?"
    r"|"
    r"答案[：:]"
    r"|"
    r"[\[（(]\s*答\s*[\])）)][：:]?"
    r"|答(?!\s*[\u4e00-\u9fff])[：:]?"
    r")\s*"
)
# 解答过程段：行首“解：”/“解.”/“解（1）”/“[解]”等形式开头。
# 普通“解”后必须是冒号/句号/空白，或紧跟括号小题号，避免误判“解析/解决/解得”。
SOLUTION_START_RE = re.compile(
    r"^\s*(?:"
    r"\*\*\s*解法\s*[一二三四五六七八九十\d]*\s*\*\*[：:]?"
    r"|"
    r"\*\*\s*解\s*\*\*[：:]?"
    r"|"
    r"解\s*(?=[（(]\s*\d{1,3}\s*[）)])"
    r"|"
    r"[\[（(]\s*解\s*[\])）)][：:]?"
    r"|解答[：:.．]"
    r"|解法\s*[一二三四五六七八九十\d]*[：:.．\s]"
    r"|解[：:.．\s]"
    r")\s*"
)
# “证明/证”开头的解答段：“证明. / 证明： / 证. / 证：”以及“证法一”等。
# 证法标题常用于习题集的多种解法，必须和普通证明标记一样参与分离。
PROOF_START_RE = re.compile(
    r"^\s*(?:"
    r"\*\*\s*(?:证明|证)\s*\*\*[：:]?"
    r"|"
    r"证法\s*[一二三四五六七八九十\d]+\s*[.．：:]?"
    r"|证明(?!题)(?:[.．：:]|\s|(?=[\u4e00-\u9fff]))"
    r"|证(?!明)(?:[.．：:]|\s|(?=[\u4e00-\u9fff]))"
    r")\s*"
)

_SOLUTION_METHOD_LABEL_RE = re.compile(
    r"^([ \t]*)(?:\*\*\s*)?(?:解法|证法)\s*([一二三四五六七八九十\d]+)"
    r"\s*(?:\*\*)?\s*[：:、.．]?\s*"
)
_CHINESE_METHOD_NUMBERS = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    "十一": 11, "十二": 12, "十三": 13, "十四": 14,
    "十五": 15, "十六": 16, "十七": 17, "十八": 18,
    "十九": 19, "二十": 20,
}


def normalize_solution_method_labels(content: str) -> str:
    """把“解法1/证法一”等方法标题统一成同一道题内的斜体法号。"""
    def replace(match: re.Match[str]) -> str:
        raw_number = match.group(2)
        number = str(_CHINESE_METHOD_NUMBERS.get(raw_number, raw_number))
        return f"{match.group(1)}*法{number}* "

    return re.sub(r"(?m)^.*$", lambda line: _SOLUTION_METHOD_LABEL_RE.sub(replace, line.group(0)), content)


def split_solution_method_block(content: str) -> tuple[str, str | None]:
    """把题干后的多个解法标题整块切出，并保留规范化后的每个法号。"""
    lines = content.split("\n")
    first_nonblank = next((i for i, line in enumerate(lines) if line.strip()), None)
    for index, line in enumerate(lines):
        if index == first_nonblank or not _SOLUTION_METHOD_LABEL_RE.match(line):
            continue
        question = "\n".join(lines[:index]).strip()
        methods = normalize_solution_method_labels("\n".join(lines[index:])).strip()
        if question:
            return question, methods
    return content.strip(), None


def page_marker(page_num: int) -> str:
    """生成页间标记文本（与 PAGE_MARKER_RE 对应，单一事实来源）。"""
    return f"<!-- page: {page_num} -->"


def parse_number_key(num_str: str) -> tuple[int, ...] | None:
    """题号转整数元组："1.1.7" -> (1, 1, 7)，"1-2" -> (1, 2)。"""
    range_match = _NUMBER_RANGE_LABEL_RE.fullmatch(num_str)
    if range_match:
        return int(range_match.group(1)), int(range_match.group(2))
    try:
        return tuple(int(p) for p in num_str.split("."))
    except ValueError:
        return None


def _keys_continuous(a: tuple[int, ...], b: tuple[int, ...]) -> bool:
    """b 是否紧接 a：同前缀下末位递增 1~2，允许 OCR 漏号。"""
    return (
        len(a) == len(b)
        and a[:-1] == b[:-1]
        and 1 <= b[-1] - a[-1] <= 2
    )


def numbers_are_consecutive(numbers: list[str]) -> bool:
    """题号序列是否基本连续（用于判定某区域是否真是题目区域）。

    相邻两项要求：前缀相同且末位递增 1~2（允许 OCR 漏掉个别题号）；
    少于 2 道题或出现乱序/大跳号则判为不连续。
    """
    if len(numbers) < 2:
        return False
    keys = [parse_number_key(n) for n in numbers]
    if any(k is None for k in keys):
        return False
    ok = 0
    for index, (a, b) in enumerate(zip(keys, keys[1:])):
        if _keys_continuous(a, b):
            ok += 1
            continue
        if len(a) == len(b):
            continue
        previous_is_range = (
            _NUMBER_RANGE_LABEL_RE.fullmatch(numbers[index]) is not None
        )
        current_is_range = (
            _NUMBER_RANGE_LABEL_RE.fullmatch(numbers[index + 1]) is not None
        )
        if previous_is_range and len(a) == 2 and len(b) == 1:
            if 1 <= b[0] - a[-1] <= 2:
                ok += 1
        elif current_is_range and len(a) == 1 and len(b) == 2:
            if 1 <= b[0] - a[0] <= 2:
                ok += 1
    return ok / (len(numbers) - 1) >= 0.5


def normalize_section(text: str) -> str:
    """归一化小节名用于比较：忽略空白与 LaTeX/星号噪声。

    目录标题可能是 "*习题 7-10"，页内 OCR 标题可能是 "##  $ ^{*} $习题 7-10"，
    两者都应归一到 "习题7-10"。目录和 OCR 对区间题号使用的横线字符
    也可能不同（如 ``1–5`` 与 ``1-5``），统一为 ASCII 连字符。
    """
    normalized = latex_to_unicode(text or "")
    normalized = re.sub(r"[‐‑‒–—−－~～]", "-", normalized)
    return re.sub(r"[\s*^{}$]+", "", normalized)


def _section_heading_matches(heading: str | None, title: str) -> bool:
    """Match a TOC exercise title with an optional printed chapter prefix."""
    actual = normalize_section(heading or "").casefold()
    expected = normalize_section(title).casefold()
    if not expected:
        return False
    if actual == expected or bool(
        re.fullmatch(rf"chapter\d+{re.escape(expected)}", actual)
    ):
        return True
    # Project headings often carry a small badge (for example CAS) absent from
    # the contents page. The printed heading also omits the TOC bullet.
    expected_words = re.findall(r"[a-z0-9]+", title.casefold())
    actual_words = re.findall(r"[a-z0-9]+", (heading or "").casefold())
    if (len(expected_words) < 3 or expected_words[1] != "project"
            or actual_words[:2] != expected_words[:2]
            or len(actual_words) > len(expected_words) + 2):
        return False
    expected_rest = iter(expected_words[2:])
    wanted = next(expected_rest, None)
    for word in actual_words[2:]:
        if word == wanted:
            wanted = next(expected_rest, None)
    return wanted is None


# 泛化习题字样：只有 "习题/练习/作业" 之类，不带编号或知识点
_GENERIC_SECTION_RE = re.compile(
    r"^(练习题|习题|练习|作业|exercise|exercises|problem|problems|"
    r"question|questions|practice|homework)"
    r"(答案|参考答案|answers?|solutions?)?$",
    re.IGNORECASE,
)


def is_generic_section(section: str | None) -> bool:
    """section 是否只是泛化的习题字样（如 "练习题"），不体现具体知识点。"""
    if not section:
        return False
    return bool(_GENERIC_SECTION_RE.match(normalize_section(section)))


def truncate_to_section_heading(content: str, section_title: str) -> str:
    """截取从“与本小节标题匹配的标题行”开始的内容。

    用于节尾搜索的防御：小节较短时，节尾区间会前伸到上一节末尾，
    找到本小节标题（如 "### 1.6 曲线和域"）所在行，丢弃其前面的内容；
    找不到匹配标题时原样返回。
    """
    lines = content.split("\n")
    for i, line in enumerate(lines):
        if HEADING_RE.match(line):
            heading_text = re.sub(r"^#+\s*", "", line)
            if _section_heading_matches(heading_text, section_title):
                return "\n".join(lines[i:])
    return content


def truncate_before_heading(content: str, section_title: str) -> str:
    """截取到“与指定标题匹配的标题行”之前的内容（不含该行）。

    用于隐式节尾搜索：节尾区间可能伸入下一个目录节点的起始页，
    找到边界节点的标题行（如 "### §1.2 复变函数"）后丢弃其后的内容，
    避免把下一节的内容当成本小节的节尾习题；找不到匹配标题时原样返回。
    """
    lines = content.split("\n")
    for i, line in enumerate(lines):
        if HEADING_RE.match(line):
            heading_text = re.sub(r"^#+\s*", "", line)
            if _section_heading_matches(heading_text, section_title):
                return "\n".join(lines[:i])
    return content


def truncate_before_page_heading(content: str, page_num: int) -> str:
    """截取到指定页（<!-- page: N --> 标记定位）的第一个标题行之前。

    边界标题匹配的兜底：目录标题与页内标题写法可能不一致
    （如目录 "2 连续函数" vs 页内 "## 第2章 连续函数"），
    此时按边界页本身定位，把边界页上的第一个标题行（即下一节的标题）
    之前的内容保留、之后的内容丢弃；找不到该页或该页没有标题时原样返回。
    """
    lines = content.split("\n")
    on_page = False
    for i, line in enumerate(lines):
        m_page = PAGE_MARKER_RE.match(line.strip())
        if m_page is not None:
            on_page = int(m_page.group(1)) == page_num
            continue
        if on_page and HEADING_RE.match(line):
            return "\n".join(lines[:i])
    return content


def truncate_from_page_heading(content: str, page_num: int) -> str:
    """截取从指定页（<!-- page: N --> 标记定位）的第一个标题行开始的内容。

    起始页标题兜底：目录标题可能比页内标题多前缀（如目录 "习题 1-2 数列的极限"
    vs 页内 "## 数列的极限"），标题匹配失败时按起始页本身的第一个标题行
    （即本节的标题）截取，丢弃该页标题之前的上一节内容；找不到该页或该页
    没有标题时原样返回。
    """
    lines = content.split("\n")
    on_page = False
    for i, line in enumerate(lines):
        m_page = PAGE_MARKER_RE.match(line.strip())
        if m_page is not None:
            on_page = int(m_page.group(1)) == page_num
            continue
        if on_page and HEADING_RE.match(line):
            return "\n".join(lines[i:])
    return content


def demote_exercise_headings(content: str) -> str:
    """把被 OCR 渲染成标题的多级题号行还原为普通题号行。

    例："### 7.5 设氢原子的状态是" → "7.5 设氢原子的状态是"，
    "#### 4.1.1 证明数列" → "4.1.1 证明数列"。
    这样题号行能参与习题切分，而不是把后续题目都归到一个错误的小节名下。
    """
    lines = content.split("\n")
    changed = False
    for i, line in enumerate(lines):
        if HEADING_RE.match(line):
            text = re.sub(r"^#+\s*", "", line)
            if EXERCISE_HEADING_RE.match(text):
                lines[i] = text
                changed = True
    return "\n".join(lines) if changed else content


def split_at_line_marker(
    content: str,
    marker_re: re.Pattern[str],
    allow_first_line: bool = True,
) -> tuple[str, str | None]:
    """按行首标记（如“答：”“解：”）把内容切成 (标记前段, 标记段及之后)。

    返回 (前段, 标记段)；没有标记时返回 (原内容, None)。
    标记段从第一个匹配行开始直到内容末尾，可能跨多行/公式块；
    若标记是内容的第一行（没有前段），不切分，原样保留。
    allow_first_line=False 时，标记若出现在第一个非空行（如证明题题干
    开头的"证明：…"）则跳过继续找后面的标记行。
    """
    lines = content.split("\n")
    first_nonblank = next(
        (i for i, l in enumerate(lines) if l.strip()), None
    )
    for i, line in enumerate(lines):
        if marker_re.match(line) and (
            allow_first_line or i != first_nonblank
        ):
            head = "\n".join(lines[:i]).strip()
            rest = marker_re.sub("", "\n".join(lines[i:]), count=1).strip()
            if head:
                return head, rest
            if allow_first_line:
                break
    return content.strip(), None


def split_answer_from_content(content: str) -> tuple[str, str | None]:
    """把题干与行首“答”开头的答案段分开（见 split_at_line_marker）。"""
    return split_at_line_marker(content, ANSWER_START_RE)


def _split_solution(
    content: str, *, allow_single_proof: bool = True
) -> tuple[str, str | None]:
    """把解答过程从题干中切出（支持“解”标记与“证明/证”标记）。

    “证明/证”标记的特殊规则（证明题的题干里也常有“证明：…”）：
    - 内容里有多个行首“证明/证”标记时，题干中靠前的“证明：…”是要证的结论，
      解答通常以最后一个“证明/证”开头 → 从最后一个证明标记开始切；
    - 只有一个“证明/证”标记且是第一个非空行时（纯证明题题干），不切；
    - 只有一个“证明/证”标记但不是第一个非空行（超甜风格：题尾独立解答），切。
    其余情况交给“解”标记的通用切分。
    """
    lines = content.split("\n")
    first_nonblank = next((i for i, line in enumerate(lines) if line.strip()), None)

    # **解**/**证** 是规范化后的明确分隔符，优先处理，之后的法1/法2标题
    # 作为同一道题的一个 solution_steps 字段保留。
    for index, line in enumerate(lines):
        if index == first_nonblank:
            continue
        if SOLUTION_START_RE.match(line) and not _SOLUTION_METHOD_LABEL_RE.match(line):
            head = "\n".join(lines[:index]).strip()
            rest = normalize_solution_method_labels("\n".join(lines[index:]))
            return head, SOLUTION_START_RE.sub("", rest, count=1).strip()
        if re.match(r"^\s*\*\*\s*(?:证明|证)\s*\*\*", line):
            head = "\n".join(lines[:index]).strip()
            rest = PROOF_START_RE.sub("", "\n".join(lines[index:]), count=1)
            return head, normalize_solution_method_labels(rest).strip()

    method_question, method_solution = split_solution_method_block(content)
    if method_solution:
        return method_question, method_solution

    proof_idxs = [i for i, l in enumerate(lines) if PROOF_START_RE.match(l)]
    if len(proof_idxs) >= 2:
        i = proof_idxs[-1]
        head = "\n".join(lines[:i]).strip()
        if head:
            rest = PROOF_START_RE.sub("", "\n".join(lines[i:]), count=1).strip()
            return head, normalize_solution_method_labels(rest).strip()
    if len(proof_idxs) == 1 and allow_single_proof:
        if proof_idxs[0] != first_nonblank:
            i = proof_idxs[0]
            head = "\n".join(lines[:i]).strip()
            rest = PROOF_START_RE.sub("", "\n".join(lines[i:]), count=1).strip()
            return head, normalize_solution_method_labels(rest).strip()
    head, solution = split_at_line_marker(content, SOLUTION_START_RE, allow_first_line=False)
    return head, normalize_solution_method_labels(solution).strip() if solution else None


_EXAMPLE_SECTION_RE = re.compile(
    r"(?:例题|例子|worked\s+examples?|examples?)", re.IGNORECASE
)
_EXAMPLE_NUMBER_RE = re.compile(r"^\s*例(?:题)?\s*[^\s]*", re.IGNORECASE)


def _is_example_context(
    section_title: str | None, exercises: list[Exercise]
) -> bool:
    """判断一组习题是否属于例题语境。"""
    if _EXAMPLE_SECTION_RE.search(section_title or ""):
        return True
    if any(
        _EXAMPLE_SECTION_RE.search(str(e.get("section") or ""))
        for e in exercises
    ):
        return True
    return any(
        _EXAMPLE_NUMBER_RE.match(str(e.get("number") or ""))
        for e in exercises
    )


def _solution_evidence(content: str) -> tuple[bool, bool]:
    """返回 (强解答证据, 弱解答证据)。

    ``解：``/``解答：`` 是强证据；题干之后出现的“证明/证”或“证法一”等
    标记也是强证据。题干第一行的单个“证明：”只作为弱证据，因为它很可能
    只是题目要求的一部分（如“证明：……”。）。
    """
    lines = content.split("\n")
    first_nonblank = next(
        (i for i, line in enumerate(lines) if line.strip()), None
    )
    solution_idxs = [
        i
        for i, line in enumerate(lines)
        if SOLUTION_START_RE.match(line) and i != first_nonblank
    ]
    proof_idxs = [
        i for i, line in enumerate(lines) if PROOF_START_RE.match(line)
    ]
    # 题干后的单个证明/证法标记在习题集里通常就是解答起点；只有位于
    # 第一行的单个“证明：”才保持弱证据，避免误切题目要求。
    trailing_proof = any(i != first_nonblank for i in proof_idxs)
    strong = bool(solution_idxs) or trailing_proof or len(proof_idxs) >= 2
    weak = strong or bool(proof_idxs)
    return strong, weak


def solution_starts_with_proof(content: str) -> bool:
    """判断题干后是否紧跟以“证明/证/证法”开头的解答过程。

    题目第一行的“证明：……”是题干要求，不算解答；只有后续独立出现的
    证明标记才触发。该信息在 ``_split_solution`` 移除标记前读取，供习题集
    和试卷把此类题目标记为 ``proof``。
    """
    lines = content.split("\n")
    first_nonblank = next((i for i, line in enumerate(lines) if line.strip()), None)
    proof_idxs = [i for i, line in enumerate(lines) if PROOF_START_RE.match(line)]
    if any(i != first_nonblank for i in proof_idxs):
        return True
    # 试卷/解析文档也常写成“解答：证明……”或“解析：证明……”。
    # 只检查题干后的标记，避免把题目首行的“解答：证明……”误判。
    for i, line in enumerate(lines):
        if i == first_nonblank:
            continue
        marker = re.match(
            r"^\s*(?:解答|解析|详解|分析|点睛)\s*[：:]\s*(.*)$", line
        )
        if marker and PROOF_START_RE.match(marker.group(1)):
            return True
        solution_marker = SOLUTION_START_RE.match(line)
        if solution_marker and PROOF_START_RE.match(line[solution_marker.end() :]):
            return True
    return False


def split_solutions_for_section(
    exercises: list[Exercise],
    section_title: str | None = None,
    doc_type: str = "textbook",
    force: bool | None = None,
) -> bool:
    """按整节证据决定是否把解答过程从题干中分离。

    例题节（或题号本身为“例…”）直接启用解答分离。普通节只在带有强解答
    证据的题目多于其它题目时启用；习题集在解答证据与无解答证据平票时也
    启用。题目第一行的单个“证明：”不会被当作解答，但题干之后的“证明.”、
    “证法一”等标记视为强证据，避免漏掉习题集常见的题尾证明过程。
    ``force`` 供审校后的同一节复用原先的分离策略；未显式提供时按当前
    exercises 重新投票。
    """
    example_context = _is_example_context(section_title, exercises)
    if force is None:
        strong_count = sum(
            _solution_evidence(e.get("content") or "")[0] for e in exercises
        )
        # 只有“无解/证明标记且无内联答案”的题目才作为反证；单独的“答：”
        # 只是最终答案，无法说明该节是否存在完整解答过程，保持中立。
        no_solution_count = sum(
            not _solution_evidence(e.get("content") or "")[0]
            and not e.get("answer")
            for e in exercises
        )
        # 课本采用“有解答证据严格过半”的保守先验；习题集本身更可能
        # 含有过程，平票时允许启用。其它来源采用课本的严格规则。
        if doc_type == "exercise_book":
            enabled = strong_count > 0 and strong_count >= no_solution_count
        else:
            enabled = strong_count > no_solution_count
    else:
        enabled = force
    enabled = bool(enabled or example_context)

    for item in exercises:
        content = item.get("content") or ""
        proof_solution = solution_starts_with_proof(content)
        if enabled:
            # 题目第一行的“证明：”仍留在题干中；习题集允许切分题干后的
            # 单个证明/证法标记，因为这正是其常见的解答排版。
            content, solution = _split_solution(
                content,
                allow_single_proof=(example_context or doc_type == "exercise_book"),
            )
            item["content"] = content
            item["solution_steps"] = solution or ""
            if proof_solution and solution:
                item["question_type"] = "proof"
        else:
            item["content"] = content
            item["solution_steps"] = ""
    return enabled


def drop_runs_not_reaching_section_end(
    exercises: list[Exercise],
) -> list[Exercise]:
    """数字序号习题必须匹配到小节结尾：丢弃正文中间的分类叙述。

    若一个小节（两个标题行之间）最后一题的正文里还出现“定理/定义/引理/命题/
    推论”这类编号环境，说明 1. 2. 3. 只是小节正文里的分类叙述（如
    “1. 可去奇点、2. 极点、3. 本性奇点”），并不是习题。整组丢弃，防止把
    正文中间的内容当成习题提取出来。
    """
    kept: list[Exercise] = []
    i = 0
    while i < len(exercises):
        j = i + 1
        while (
            j < len(exercises)
            and exercises[j].get("section") == exercises[i].get("section")
        ):
            j += 1
        group = exercises[i:j]
        last = group[-1]
        if last.get("number") == "__preamble__" or not BODY_ENV_RE.search(
            last.get("content", "")
        ):
            kept.extend(group)
        i = j
    return kept


def _parse_number_label(text: str) -> tuple[str, tuple[int, ...]] | None:
    """解析行首题号（允许 OCR 噪声前缀）："3."→("3",(3,))，"3-5."→("3-5",(3,5))，
    "3.5"→("3.5",(3,5))。解析失败返回 None。"""
    m = EXERCISE_MULTI_RE.match(text)
    if m:
        label = m.group(1).replace("．", ".")
        return label, tuple(int(p) for p in label.split("."))
    m = EXERCISE_RANGE_RE.match(text)
    if m:
        return f"{m.group(1)}-{m.group(2)}", (int(m.group(1)), int(m.group(2)))
    m = EXERCISE_NUM_RE.match(text)
    if m:
        return m.group(1), (int(m.group(1)),)
    return None


def _advance_display_math_state(line: str, in_display_math: bool) -> bool:
    """按一行内的显示公式定界符更新状态。"""
    for match in DISPLAY_MATH_DELIMITER_RE.finditer(line):
        delimiter = match.group(0)
        if delimiter == "$$":
            in_display_math = not in_display_math
        elif delimiter == r"\[":
            in_display_math = True
        else:  # ``\]``
            in_display_math = False
    return in_display_math


def _starts_next_question_inside_display_math(
    line: str, previous_number: tuple[int, ...]
) -> bool:
    """识别被 OCR 多余公式定界符吞掉的、明显递增的普通题目行。"""
    if len(previous_number) != 1:
        return False
    match = EXERCISE_NUM_RE.match(line)
    if match is None or int(match.group(1)) <= previous_number[0]:
        return False
    remainder = line[match.end() :].lstrip("*$ \t")
    return line.lstrip().startswith("*") or bool(
        _EXERCISE_PROMPT_START_RE.match(remainder)
    )


def _heading_is_ocr_number(
    line: str,
    lines: list[str],
    idx: int,
    prev_key: tuple[int, ...],
) -> bool:
    """判断标题行是否是被 OCR 误转的题号行（如 "### 3. 回答下列问题："）。

    全部满足才认定：
    1. 标题文字行首能解析出题号（"3."、"3-5."、"3.5" 等）；
    2. 已出现过题号时，与当前题号序列同模式（段数相同）且连续；
    3. 标题之后（到下一个标题前）还有同模式且连续的题号。
    """
    text = re.sub(r"^#+\s*", "", line)
    parsed = _parse_number_label(text)
    if parsed is None:
        return False
    _, key = parsed
    if prev_key:
        if len(key) != len(prev_key) or not _keys_continuous(prev_key, key):
            return False
    # 向后找同模式且连续的题号，直到下一个标题。长题可能跨页，固定行数窗口会漏掉首题。
    for j in range(idx + 1, len(lines)):
        nxt = lines[j]
        if HEADING_RE.match(nxt):
            break
        nxt_parsed = _parse_number_label(nxt)
        if nxt_parsed is None:
            continue
        _, nxt_key = nxt_parsed
        if (
            len(nxt_key) == len(key)
            and nxt_key > key
            and _keys_continuous(key, nxt_key)
        ):
            return True
    return False


def _looks_like_restarted_sequence(
    lines: list[str], start_idx: int, prev_key: tuple[int, ...], sep: str | None
) -> bool:
    """判断 1. 是否开启了一组新的连续题号序列（例如 OCR 漏掉小节标题）。"""
    if len(prev_key) != 1 or prev_key[0] < 2 or sep in _RIGHT_PAREN_SEPARATORS:
        return False
    expected_next = 2
    max_seen = 1
    in_math = False
    for line in lines[start_idx + 1:]:
        stripped = line.strip()
        if stripped.startswith("$$") and (len(stripped) == 2 or not stripped.endswith("$$")):
            in_math = not in_math
            continue
        if in_math:
            continue
        if HEADING_RE.match(line):
            break
        match = EXERCISE_NUM_RE.match(line) or _ESCAPED_EXERCISE_NUMBER_RE.match(line)
        if not match:
            continue
        if match.lastindex and match.lastindex >= 2 and match.group(2) in _RIGHT_PAREN_SEPARATORS:
            continue
        key = parse_number_key(match.group(1))
        if key and len(key) == 1 and key[0] == expected_next:
            max_seen = key[0]
            expected_next += 1
            if max_seen >= max(3, prev_key[0] + 1):
                return True
    return False


def split_exercises(
    content: str,
    keep_leading: bool = True,
    check_section_end: bool = True,
    split_solutions: bool = True,
) -> list[Exercise]:
    """按题号把 markdown 文本分割成一道道习题。

    规则（结构驱动，不针对特定教材）：
    - 行首 "N + 分隔符" 且题号单调递增 → 新题
    - 其他题号格式下从 1) 开始的连续右括号编号 → 归入当前题
    - "N–M 共用要求" 紧接 N 号题时 → 原文复制到 N 至 M 号题的题干
    - "For the following exercises" 无编号要求 → 只放在下一道题的题干前
    - "# 开头的标题行" → 结束当前题、重置题号序列，标题记为小节名（section）
    - 子题 (1)（2）(a)、公式、表格等一律归到当前题
    - 没有任何编号时，整段内容存为 {"number": "__preamble__"}

    keep_leading=False 时（隐式节尾搜索用），第一道题前的正文内容直接丢弃：
    节尾区间刻意从上一节正文/上一题解答的中段开始，这些内容不是本小节的题。

    check_section_end=False 时（显式习题节点 / 习题集），不做“数字题必须匹配到
    小节结尾”的后置校验：该规则用于剔除节尾搜索区间里正文的编号列表，
    但已知是习题的区域里解答常引用“定理 N/定义 N”，会误伤整组题目。

    split_solutions=False 时只分离“答”段，暂不处理“解/证明”段，供课本和
    习题集先按整节统计解答证据后再统一决定。

    注意：有的章节会包含多组独立编号（如整章习题答案里每组答案都从 1 重新开始），
    所以用列表保存而不是 dict——dict 的键会因重复而互相覆盖。
    """
    exercises: list[Exercise] = []
    pending: list[str] = []  # 尚未归属任何习题的标题行
    current: list[str] = []  # 当前习题的文本行
    current_num: str | None = None
    current_sep: str | None = None
    previous_subquestion = 0
    current_section: str | None = None
    prev_key: tuple[int, ...] = ()  # 上一道题的题号（整数元组），用于单调性判断
    leading: list[str] = []  # 第一道题之前的内容（可能是上一题的尾巴，也可能是正文噪声）
    current_page: int | None = None  # 最近一次页码标记
    exercise_start_page: int | None = None
    exercise_end_page: int | None = None
    in_display_math = False
    chapter_prefix: int | None = None
    previous_was_range_number = False
    in_solution = False
    current_marker_explicit = False
    solution_numbered_steps_seen = False
    shared_instruction: tuple[int, int, str, int | None] | None = None
    following_instruction: tuple[str, int | None] | None = None
    skip_shared_until = 0

    def flush() -> None:
        nonlocal current, current_num, current_sep, current_section
        nonlocal exercise_start_page, exercise_end_page
        nonlocal previous_subquestion
        if current_num is not None:
            text = "\n".join(current).strip()
            if text:
                item: Exercise = {"number": current_num, "content": text}
                if current_sep is not None:
                    item["separator"] = current_sep
                if current_section:
                    item["section"] = current_section
                if (
                    exercise_start_page is not None
                    and exercise_end_page is not None
                ):
                    item["pages"] = [exercise_start_page, exercise_end_page]
                exercises.append(item)
            current = []
            current_num = None
            current_sep = None
            previous_subquestion = 0
            exercise_start_page = None
            exercise_end_page = None

    # 统一换行符，避免 \r\n / \r 影响行首匹配
    from .numbered_math_arrays import expand_numbered_math_arrays

    content = expand_numbered_math_arrays(
        content.replace("\r\n", "\n").replace("\r", "\n")
    )
    lines = content.split("\n")
    for idx, line in enumerate(lines):
        if idx < skip_shared_until:
            skipped_page = PAGE_MARKER_RE.match(line)
            if skipped_page:
                current_page = int(skipped_page.group(1))
            continue
        m_page = PAGE_MARKER_RE.match(line)
        if m_page:
            current_page = int(m_page.group(1))
            continue

        html_number = _NUMBERED_HTML_DIV_RE.match(line)
        if html_number:
            line = html_number.group(1)
        named_exercise = NAMED_EXERCISE_RE.match(line) if not in_display_math else None

        # 显示公式内的数字（尤其是 74.000、1.001 等）绝不是题号。公式可以
        # 单行闭合，也可以跨多行；在块内仅原样归入当前题目。
        recover_question_boundary = (
            in_display_math
            and not DISPLAY_MATH_START_RE.match(line)
            and _starts_next_question_inside_display_math(line, prev_key)
        )
        if recover_question_boundary:
            # OCR 偶尔在公式内部插入多余的 ``$$``，导致后续所有行都被当成
            # 公式。递增题号加题目指令是足够强的边界信号，重置状态后正常解析。
            in_display_math = False
        is_display_math_line = (
            (in_display_math and not recover_question_boundary)
            or bool(DISPLAY_MATH_START_RE.match(line))
        )
        if is_display_math_line:
            if not exercises and current_num is None:
                leading.append(line)
            else:
                current.append(line)
                exercise_end_page = current_page
            in_display_math = _advance_display_math_state(line, in_display_math)
            continue

        if HEADING_RE.match(line) and not named_exercise:
            if _heading_is_ocr_number(line, lines, idx, prev_key):
                # 题号行被 OCR 误转成标题（如 "### 3. 回答下列问题："）：
                # 去掉 # 还原为普通行，走下面的题号匹配逻辑
                line = re.sub(r"^#+\s*", "", line)
            else:
                # 新的章节标题：结束当前题，并把题号序列重置（每组独立编号都从 1 重新开始）
                flush()
                pending.append(line)
                prev_key = ()
                chapter_prefix = None
                previous_was_range_number = False
                in_solution = False
                current_marker_explicit = False
                solution_numbered_steps_seen = False
                shared_instruction = None
                following_instruction = None
                continue

        if FOLLOWING_EXERCISES_RE.match(line):
            # This prose belongs above the next numbered exercise, including
            # when the instruction is the first text in an implicit section.
            # Collect wrapped lines and page markers until the next question.
            next_index = None
            for candidate_index in range(idx + 1, min(idx + 40, len(lines))):
                candidate = lines[candidate_index]
                if HEADING_RE.match(candidate) or FOLLOWING_EXERCISES_RE.match(candidate):
                    break
                numbered_div = _NUMBERED_HTML_DIV_RE.match(candidate)
                numbered_line = numbered_div.group(1) if numbered_div else candidate
                next_number = EXERCISE_NUM_RE.match(numbered_line)
                if next_number:
                    if not prev_key or len(prev_key) != 1 or int(next_number.group(1)) > prev_key[0]:
                        next_index = candidate_index
                    break
            if next_index is not None:
                instruction = "\n".join(
                    candidate for candidate in lines[idx:next_index]
                    if not PAGE_MARKER_RE.match(candidate)
                ).strip()
                following_instruction = (instruction, current_page)
                skip_shared_until = next_index
                continue

        range_heading = SHARED_INSTRUCTION_RE.match(line)
        range_only_heading = SHARED_RANGE_ONLY_RE.match(line)
        prose_range_heading = SHARED_IN_EXERCISES_RE.match(line)
        if range_heading or range_only_heading or prose_range_heading:
            heading = range_heading or range_only_heading or prose_range_heading
            first = int(heading.group(1))
            last = int(heading.group(3 if prose_range_heading else 2))
            next_index = None
            found_number = None
            found_number_index = None
            for candidate_index in range(idx + 1, min(idx + 40, len(lines))):
                candidate = lines[candidate_index]
                if HEADING_RE.match(candidate):
                    break
                numbered_div = _NUMBERED_HTML_DIV_RE.match(candidate)
                next_number = EXERCISE_NUM_RE.match(
                    numbered_div.group(1) if numbered_div else candidate
                )
                if next_number:
                    found_number = int(next_number.group(1))
                    found_number_index = candidate_index
                    if found_number == first:
                        next_index = candidate_index
                    break
            synthesize_first_number = False
            if (
                next_index is None
                and last == first + 1
                and found_number == last
                and found_number_index is not None
            ):
                image_indexes = [
                    i for i in range(idx + 1, found_number_index)
                    if _IMAGE_TAG_RE.search(lines[i])
                ]
                if len(image_indexes) == 2:
                    shared_image, first_question_image = image_indexes
                    if (
                        all(not line.strip() for line in lines[shared_image + 1:first_question_image])
                        and all(not line.strip() for line in lines[first_question_image + 1:found_number_index])
                    ):
                        next_index = first_question_image
                        synthesize_first_number = True
            if (
                first < last <= first + 50
                and not (
                    prose_range_heading
                    and prose_range_heading.group(2).lower() == "and"
                    and last != first + 1
                )
                and next_index is not None
            ):
                instruction = "\n".join(lines[idx:next_index]).strip()
                shared_instruction = (first, last, instruction, current_page)
                if synthesize_first_number:
                    lines.insert(next_index, f"{first}.")
                skip_shared_until = next_index
                continue

        solution_marker = SOLUTION_START_RE.match(line)
        if current_num is not None and (
            solution_marker
            or PROOF_START_RE.match(line)
            or ANSWER_START_RE.match(line)
        ):
            in_solution = True
            if solution_marker and EXERCISE_NUM_RE.match(line[solution_marker.end():]):
                solution_numbered_steps_seen = True

        # 例题编号优先于普通数字编号（“例 1.2 …”）。
        m_example = EXAMPLE_NUM_RE.match(line)
        if named_exercise:
            label = named_exercise.group(1)
            num_key = tuple(int(n) for n in label.split('.'))
            sep = ''
            stripped = named_exercise.group(2) or ''
        elif m_example:
            label = re.sub(r"\s+", "", m_example.group(1))
            num_key: tuple[int, ...] | None = tuple(
                int(n) for n in re.findall(r"\d+", label)
            )
            sep = ""
            stripped = line[m_example.end():]
        else:
            # 多级题号（"1.1.1"、"1. 1.7"、"1. 1. 10"）优先匹配
            m_multi = EXERCISE_MULTI_RE.match(line)
        is_range_number = False
        if named_exercise or m_example:
            pass
        elif m_multi:
            parts = [
                p.strip() for p in m_multi.group(1).replace("．", ".").split(".")
            ]
            label = ".".join(parts)
            num_key: tuple[int, ...] | None = tuple(int(p) for p in parts)
            sep = ""  # 多级题号自带点号，输出时不需要额外分隔符
            stripped = line[m_multi.end():]
        else:
            m_range = EXERCISE_RANGE_RE.match(line)
            if m_range:
                label = f"{m_range.group(1)}-{m_range.group(2)}"
                num_key = (int(m_range.group(1)), int(m_range.group(2)))
                is_range_number = True
                sep = m_range.group(3)
                stripped = line[m_range.end():]
            else:
                m_num = EXERCISE_NUM_RE.match(line)
                if m_num:
                    label = m_num.group(1)
                    num_key = (int(m_num.group(1)),)
                    # OCR 偶尔只在某题漏掉章号（例如 1-11 后识别为 12.，
                    # 随后又恢复成 1~13）。在已确认章-题编号序列时补回前缀，
                    # 让它仍能成为下一道题，而不是阻断后续序列。
                    if (
                        chapter_prefix is not None
                        and len(prev_key) == 2
                        and prev_key[0] == chapter_prefix
                        and num_key[0] > prev_key[1]
                    ):
                        num_key = (chapter_prefix, num_key[0])
                        label = f"{chapter_prefix}-{m_num.group(1)}"
                    sep = m_num.group(2)
                    stripped = line[m_num.end():]
                else:
                    num_key = None
                    label = None
                    sep = None
                    stripped = None

        # 当前大题使用其他分隔符时，从 1) 开始的连续编号属于题内小问。
        # 另行跟踪这组编号，避免小问超过大题题号后影响下一道大题的判定。
        is_subquestion = (
            current_num is not None
            and current_sep not in _RIGHT_PAREN_SEPARATORS
            and sep in _RIGHT_PAREN_SEPARATORS
            and not is_range_number
            and num_key[-1] in (1, previous_subquestion + 1)
            and not _EXPLICIT_MARKDOWN_EXERCISE_RE.match(line)
        )
        if is_subquestion:
            previous_subquestion = num_key[-1]

        # 一个标题区间内，真正的题号序列不会从 ``1.`` 突然变成 ``74.000``
        # 或反过来。多级题号当然仍支持，但必须保持同一层级；这也是 OCR 漏掉
        # 显示公式定界符时，对公式小数误判的第二层防线。
        is_new_exercise = num_key is not None and not is_subquestion and (
            not prev_key
            or (
                len(num_key) == len(prev_key)
                and num_key > prev_key
            )
            or (
                len(num_key) != len(prev_key)
                and (is_range_number or previous_was_range_number)
                and num_key[0] > prev_key[0]
            )
        )
        if in_solution and num_key is not None and not is_new_exercise:
            solution_numbered_steps_seen = True
        restarted_sequence = (
            not is_new_exercise
            and not in_solution
            and not named_exercise
            and num_key == (1,)
            and _looks_like_restarted_sequence(lines, idx, prev_key, sep)
        )
        if restarted_sequence:
            is_new_exercise = True
        if is_new_exercise and in_solution and not (
            named_exercise
            or
            _EXPLICIT_MARKDOWN_EXERCISE_RE.match(line)
            or _ESCAPED_EXERCISE_NUMBER_RE.match(line)
            or recover_question_boundary
            or (not current_marker_explicit and not solution_numbered_steps_seen)
        ):
            # 已进入解/证/答后，行首裸数字通常是解题步骤。标准 Markdown
            # 题号或明确的题目指令仍可开启下一题。
            is_new_exercise = False
        if is_new_exercise:
            flush()
            if (
                is_range_number
                and previous_was_range_number
                and len(num_key) == 2
                and len(prev_key) == 2
                and num_key[0] == prev_key[0]
                and 1 <= num_key[1] - prev_key[1] <= 2
            ):
                # 两个连续的同前缀连字符题号表明这里是“章-题”编号，
                # 后续 OCR 漏掉章号时可按同一编号序列恢复。
                chapter_prefix = num_key[0]
            previous_was_range_number = is_range_number
            # pending 里的标题行作为“所属小节”记录，不再拼进题干；
            # 行首的 LaTeX/星号噪声（如 “##  $ ^{*} $习题 7-10”）一并清掉，
            # 便于与目录标题（“*习题 7-10”）做归一化匹配
            if pending:
                section_line = re.sub(r"^#+\s*", "", pending[-1])
                section_name = re.sub(r"^[*^{}\s$]+", "", section_line).strip()
                current_section = section_name or None
                pending = []
            elif restarted_sequence:
                current_section = None
            current = []
            if keep_leading and not exercises and leading and num_key[0] > 1:
                # 内容从上一题中间开始（如先是一堆 (1)(2)... 子项、再出现 2.）时，
                # leading 是上一题的尾巴，接到第一道题前面；若第一道题是 1. 则丢弃
                current = leading
            leading = []
            shared_page = None
            following_page = None
            if following_instruction is not None:
                instruction, following_page = following_instruction
                current.extend((instruction, ""))
                following_instruction = None
            if shared_instruction is not None:
                first, last, instruction, shared_page = shared_instruction
                if len(num_key) == 1 and first <= num_key[0] <= last:
                    current.extend((instruction, ""))
                else:
                    shared_instruction = None
                    shared_page = None
            current.append(stripped)
            current_num = label
            current_sep = sep
            in_solution = False
            current_marker_explicit = bool(
                named_exercise or _EXPLICIT_MARKDOWN_EXERCISE_RE.match(line)
                or _ESCAPED_EXERCISE_NUMBER_RE.match(line)
            )
            solution_numbered_steps_seen = False
            prev_key = num_key
            exercise_start_page = (
                following_page if following_page is not None
                else shared_page if shared_page is not None
                else current_page
            )
            exercise_end_page = current_page
        else:
            # 子题 (1)、公式、表格等，或题号未递增（OCR 重复）的情况，都归到当前题
            if not exercises and current_num is None:
                leading.append(line)
            else:
                current.append(line)
                exercise_end_page = current_page

    flush()
    exercises = _split_missing_numbered_image_question(exercises)
    # 末尾悬空的标题（后面没有题号）不属于任何习题，丢弃；
    # 若整个内容都没有编号，则原样存到 __preamble__，避免信息丢失
    if pending and not exercises:
        exercises.append(
            {"number": "__preamble__", "content": "\n".join(pending).strip()}
        )
    if check_section_end:
        exercises = drop_runs_not_reaching_section_end(exercises)
    # 题干/解答过程/答案分离：行首“解：”段 -> solution_steps，行首“答：”段 -> answer。
    # 每个习题都保证带这两个属性，没有相应内容的置空字符串。
    for item in exercises:
        if item.get("number") == "__preamble__":
            continue
        content, answer = split_at_line_marker(item["content"], ANSWER_START_RE)
        if split_solutions:
            content, solution = _split_solution(content)
        else:
            solution = None
        item["content"] = content
        item["answer"] = answer or ""
        item["solution_steps"] = solution or ""
    return exercises


def _split_missing_numbered_image_question(exercises: list[Exercise]) -> list[Exercise]:
    """双题共用要求后仅有两张独立图片时，恢复漏识别的第二个题号。"""
    result: list[Exercise] = []
    for index, item in enumerate(exercises):
        result.append(item)
        if index + 1 >= len(exercises):
            continue
        lines = item.get("content", "").splitlines()
        if not lines:
            continue
        heading = SHARED_INSTRUCTION_RE.match(lines[0])
        if not heading:
            continue
        first, last = int(heading.group(1)), int(heading.group(2))
        next_number = exercises[index + 1].get("number")
        if (
            last != first + 1
            or item.get("number") != str(first)
            or next_number != str(last + 1)
        ):
            continue
        image_indexes = [i for i, line in enumerate(lines) if _IMAGE_TAG_RE.search(line)]
        if len(image_indexes) != 2:
            continue
        first_image, second_image = image_indexes
        if any(line.strip() for line in lines[first_image + 1:second_image]):
            continue
        if any(line.strip() for line in lines[second_image + 1:]):
            continue
        prefix_lines = lines[:first_image]
        if any(
            line.strip() and not re.match(r"^\s*\([a-zA-Z]\)", line)
            for line in prefix_lines[1:]
        ):
            continue
        prefix = "\n".join(prefix_lines).strip()
        item["content"] = f"{prefix}\n\n{lines[first_image]}"
        result.append({
            **item,
            "number": str(last),
            "content": f"{prefix}\n\n{lines[second_image]}",
        })
    return result


def filter_exercises_by_section(
    exercises: list[Exercise], section_title: str
) -> list[Exercise]:
    """只保留属于指定小节的习题（相邻小节页码重叠时用于区分归属）。

    归一化比较（忽略空白与 LaTeX/星号噪声）；若没有任何习题带上该小节名
    （OCR 漏掉小节标题等），则保留全部，避免误删。
    """
    if any(_section_heading_matches(e.get("section"), section_title) for e in exercises):
        return [
            e
            for e in exercises
            if _section_heading_matches(e.get("section"), section_title)
        ]
    return exercises
