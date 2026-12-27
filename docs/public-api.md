# 公共接口与数据结构

[文档索引](README.md) · [开发约定](../AGENTS.md)

## 数据结构

### Exercise（parse_md_exercises.py）

- `number` / `content` 必有；`separator`、`section`、`pages`、`original_number` 视情况存在。PDF 管线有页标记时，课本、习题集和试卷习题都会记录 `pages: [起始页, 结束页]`。
- `bbox`：每个公共 Exercise JSON 固定带此字段，格式为 `[{"page": N, "bbox": [x1, y1, x2, y2]}]`；坐标来自对应页 PaddleOCR-VL `parsing_res_list` 的题目级解析块。跨页/多块题目可有多项；匹配置信度不足时为空数组。
- `number` 可能是 `"__preamble__"`（区间内无编号题时的整段内容占位）。
- 支持区间题号（`"4-6"`）与多级题号（`"1.1.7"`）。
- `answer` / `solution_steps`：每个习题都带这两个属性（无内容时为空字符串）。`answer` 来自题干后面的答案段（行首 `答：`/`答:`/`[答]`/`（答）` 起到题目结束）；`solution_steps` 来自行首 `解：`/`解:`/`[解]`/`（解）` 起的解答过程段（裸"解"必须有冒号，避免误判"解析/解决/解释"；带括号的写法无歧义）。两者都从 `content` 中切出单独存放，markdown 输出时以加粗的 `**解**：`/`**答**：` 单独成段写回。
- `question_type`：三类流程都会提供的标准英文题型枚举。课本/习题集统一默认为 `short_answer`；试卷按题型小节填写：`single_choice`（单选题，普通“选择题”默认单选）/ `multiple_choice`（多选题）/ `fill_in_blank`（填空题）/ `short_answer`（简答题，含解答/计算/应用题及无题型词的旧式小节兜底）/ `proof`（证明题）。`section_key` 仍仅试卷习题带：它是归一化题型小节键（保留中文，如 `一、选择题`/`二`），用于答案区回填。

### SectionNode（内部）与公共 Section JSON

- `title`、`has_exercise`、`children`；习题节点含 `exercise_page_range: [start, end)`；隐式节尾习题节点带 `implicit: True`；切分后写入 `exercise_content` 与 `exercises`。CLI 开启 `--review` 后，习题节点额外写入 `content: {original, basic_review, tool_review}`，且 `exercises` 与 Markdown 输出使用最终审校版本；答案节点不单独审校。
- 对外不暴露这棵树。`extract_exercise` 流式返回扁平公共 section JSON：每个有编号习题的节点单独返回，带 `document_name`、`title`、`path`、页码、`exercises`、审校版本和答案匹配信息，不带 `children`、`exercise_content` 等内部字段。

### Report（main.py）

- 总习题数 + 每节摘要（页码范围、缓存页数、习题数、题号列表），用于验证与排查缺页/range 问题。

## 安装与对外接口

```bash
# 可编辑安装（仓库根目录；依赖已装好的情况下可用 --no-deps）
.venv/bin/python3 -m pip install -e . --no-deps

# CLI：安装后两种写法等价
python -m exercise_extractor --input xxx.pdf --output output --doc_type textbook
exercise-extractor --input xxx.pdf --output output --doc_type exampaper

# 公共 API：输入 PDF 或图片，按节流式返回习题（每完成一个 section 即 yield）
from exercise_extractor import extract_exercise, extract_exercise_from_markdown
for section in extract_exercise(
    "xxx.pdf",
    doc_type="exercise_book",
    output_dir=None,
    model_dir="/path/to/paddle/official_models",
    vl_rec_backend="vllm-server",
    vl_rec_server_url="http://127.0.0.1:8081/v1",
    vl_rec_max_concurrency=4,
    vl_rec_api_model_name="PaddleOCR-VL-1.8-0.9B",
    toc_ocr_engine="onnxruntime",  # 可选：目录页 OCR 单独使用的引擎
    toc_ocr_device="cpu",          # 可选：None 时沿用正文 OCR 设备
):
    print(section["title"], len(section["exercises"]), "题")

# 直接切分已获得的 Markdown；无需 OCR 服务或模型目录
sections = list(extract_exercise_from_markdown(
    "## 习题 1-1\n\n1. 求极限。\n\n2. 证明结论。",
    document_name="示例教材",
    doc_type="textbook",
))
```

`extract_exercise` 与 `extract_exercise_from_markdown` 都返回可提前中断的迭代器。
前者默认只返回数据不落盘；普通 section
只 yield 包含至少一道有编号习题的公共 section；答案节点作为供
`match_answers` 使用的固定 JSON section 保留返回，其他最终没有习题的节点过滤掉。
`write_outputs=True` 且给 `output_dir`
时会额外写出每节 md / section JSON / report.json，不写总的 exercises.json。OCR 需要本地 vllm-server
（默认 `http://127.0.0.1:8081/v1`；llama.cpp+GGUF 已弃用，见“OCR 后端”），`toc_forge` 为本地依赖，
安装时若 pip 找不到可先 `--no-deps` 再用已有环境。`model_dir` 不内置机器
路径：显式传入，或设置环境变量 `EXERCISE_EXTRACTOR_MODEL_DIR`。旧接口名
`extract_pdf` 保留为别名（后续移除）；`vl_server_url`/`vl_model` 为 OCR
参数的旧别名（后续移除）。`extract_exercise` 根据扩展名接受 PDF 或一张/多张
图片；Markdown 通过 `extract_exercise_from_markdown(markdown, doc_type=..., document_name=...,
title=..., path=...)` 直接切分，不需要 OCR、模型或缓存。

目录 OCR 默认沿用正文的 `ocr_engine` / `ocr_device`，也可通过
`toc_ocr_engine` / `toc_ocr_device` 单独覆盖；值为 `None` 或空字符串时沿用
正文配置。两个参数追加在 `extract_exercise`
参数末尾，保留既有位置参数顺序。`toc_api_base_url` 和 `toc_api_key` 为 `None`
时读取环境变量；显式传空字符串可关闭相应回退。空 key 会使用无敏感信息的
占位值，避免 `toc_forge` 内部再读取环境变量。

Web 服务可以调用 `exercise_extractor.web_health.check_ocr_status(values)` 并发检查
目录 OCR 与正文 OCR 的 OpenAI-compatible 服务。检查只 GET 各服务的 `/models`，
并确认返回列表包含配置的模型，不会调用推理接口。结果分别包含 `online`、
`offline`、`unconfigured` 或 `unknown` 状态与中文详情。传入的服务端配置映射
可以包含 API key，但详情不会包含密钥、URL 或原始响应正文。

公共接口的数据边界是严格固定的 JSON 结构：调用方只能向
`extract_exercise`、`match_answers`、`review_basic` 传入 Python 中可直接
JSON 序列化的 `dict`/`list`（或 PDF/图片路径这一明确的源文件参数）；
`extract_exercise_from_markdown` 是唯一接受 Markdown 字符串的公共切分接口。
调用方不能传入内部 `SectionNode` 或其它临时对象；接口返回值也只能是固定
schema 的 Python `dict`/`list`（两个提取接口均为逐节 yield 的 dict，
`match_answers` 为 section dict 列表，`review_basic` 为单个 section dict）。
公共 section JSON 不含 `children`、`exercise_content` 等内部字段；新增字段必须
同步更新公共 schema 与测试，不能把内部临时字段直接泄漏给调用方。

`reparse_exercises(section, markdown, doc_type=...)` 根据人工校对后的 Markdown 重建单个公共章节。
传入原文档类型时，试卷使用题型小节规则，课本和习题集使用节内题号规则，已知题目的定位信息按原显示题号继承。传入的 Markdown 作为该节的新 `content.original`。

### 公共 JSON LLM 审校接口

```python
from exercise_extractor import extract_exercise, match_answers, review_basic, review_basic_exercise

sections = list(extract_exercise("xxx.pdf", doc_type="textbook"))
sections = match_answers(sections, answer_section_json)
fixed = review_basic(
    sections[0],
    base_url="https://api.openai.com/v1", api_key="...", model="...",
)
# 少量题目需要复核时，可只提交一个 Exercise JSON
fixed_exercise = review_basic_exercise(
    sections[0], [0]
)
```

WebUI 的待导入草稿审校使用 `review_basic(section, reference_markdown=...)` 与
`review_basic_exercise(section, indices, reference_markdown=...)`。此时
`section.content.original` 是用户当前稿，作为模型主输入；`reference_markdown`
是私有原始 OCR，只能补充当前稿漏掉的已有解答/答案，发生冲突时不得覆盖当前稿。
旧 `source_markdown` 保留原有 CLI/调用语义。`reparse_exercises` 按题号优先恢复
已提取习题的页码、题型、题目归属、原题号和 bbox；新题使用默认元数据。

`match_answers` 接受公共 section JSON 列表和完整答案 section JSON，返回新的填充后列表；`review_basic` 接受一个公共 section JSON，返回新的审校后 section JSON；`review_basic_exercise` 接受公共 section JSON 和其中题目的下标数组，在一次请求中审校这些题目并返回对应的 Exercise JSON 列表，便于只复核少量问题题目。两个审校接口默认使用 DeepSeek 的 OpenAI 兼容地址 `https://api.deepseek.com` 和模型 `deepseek-flash`，也可以在调用时
传 `base_url`、`api_key`、`model` 覆盖。内部仍以整节 Markdown 调用 LLM，但 Markdown 不再是公共接口格式；basic review 按模板校对 OCR 文字、标点与 KaTeX/LaTeX 格式。数学审校模块暂时只保留、不继续开发；CLI 的 `--review` 默认暂时只执行第一轮基础审校，
加 `--review-with-tools` 才启用第二轮数学审校；`--review-max-rounds` 仅在启用工具审校时生效。也可通过
`OPENAI_BASE_URL`、`OPENAI_API_KEY`（或 `ALIYUN_API_KEY`）提供默认地址和密钥；
接口异常、空响应或无法切回有效 section 时直接抛出错误。CLI 使用 `--review` 开启审校，并可用
`--review-base-url`、`--review-api-key`、`--review-model`、`--review-max-rounds` 覆盖配置。
小节审校默认以 5 个线程并发执行，可用 `--review-concurrency` 调整（例如 3）；结果仍按
目录树原顺序写回，服务端有并发/限流上限时应调低该值。
并发任务每完成一个小节就立即写出对应 Markdown 和 section JSON 文件；全部审校结束后再完整写出
`report.json`。
CLI 只审校习题节点；答案章节不再单独调用 LLM，因为习题 Markdown 已经包含对应的解/答。
审校失败直接抛出错误，不 fallback；题数变化、低相似度等质量问题记录到 section 的 `review_warnings`，仍保留模型结果。没有解答的题目不得补写解答；即使模型仍然给无答案题补写了解答，也会依据原始答案掩码自动删除补出的解答，保留其他可用的格式修复。
开启 `--review` 时 CLI 默认输出 INFO 日志，可看到每个小节的开始/完成、模型轮次、
SymPy 工具调用和质量警告；日志不会输出题目正文或 API key。

依赖：`pymupdf`、`toc_forge`、`paddleocr`（PaddleOCRVL）、`filelock`、`pylatexenc`、`cv2`、`numpy`、`Pillow`。目录识别可通过显式参数或 `TOC_FORGE_API_BASE_URL` / `TOC_FORGE_API_KEY`（兼容 Aliyun/OpenAI 环境变量）配置 OpenAI-compatible 服务；正文 OCR 默认连接本地 vllm-server（8081）。Web 状态探测使用 `[web]` extra 中的 `httpx`。
