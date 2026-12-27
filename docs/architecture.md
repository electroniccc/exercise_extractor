# 模块结构与提取流程

[文档索引](README.md) · [开发约定](../AGENTS.md)

| 文件 | 职责 |
|---|---|
| `exercise_extractor/main.py` | 主入口与 CLI（argparse）：PDF/图片走 OCR pipeline，`.md` 直接走 Markdown 切分与答案回填，安装后可用 `python -m exercise_extractor` 调用 |
| `exercise_extractor/pipeline.py` | 可复用提取管线：`run_pipeline` 整树一次处理（CLI 用）、`iter_sections` 流式逐节处理（对外 API 用）：答案节点先 OCR 切块，再按树序逐节 OCR → 拼页 → 切分 → 回填答案 → yield |
| `exercise_extractor/api.py` | 对外公共 API：`extract_exercise(source, doc_type, ...)` 输入 PDF/图片并按节流式产出；`extract_exercise_from_markdown(markdown, ...)` 无 OCR 地按 Markdown 标题或试卷题型切分，并将“答案/参考答案/习题解答”标题后的内容返回为 `is_answers` section；二者都返回不含 `children` 的扁平公共 JSON section；OCR 引擎与 ocr/toc 的 engine/device 可配 |
| `exercise_extractor/__main__.py` | `python -m exercise_extractor` 调试入口（等价于仓库根 `python main.py`） |
| `exercise_extractor/oss.py` | OSS/MinIO 图片上传：传 oss_* 参数（endpoint/access_key/secret_key/bucket）时，把 markdown 里的本地图片上传并把 src 替换为 OSS 公开 URL；缺配置完全不生效 |
| `exercise_extractor/ocr.py` | 目录识别（build_sections，toc_forge + 阿里云 vLLM）与 OCR（ocr_pages，PaddleOCR-VL） |
| `exercise_extractor/answer_lines.py` | 从页面图像识别成组点状答题线，供 OCR 重复乱码页遮线重试；不依赖 PDF 文字层 |
| `exercise_extractor/ocr_cache.py` | OCR 页面缓存：按 PDF hash 文件锁串行生产，临时目录校验后原子发布 page.md/page.json/imgs，READY 标记完整缓存 |
| `exercise_extractor/extraction.py` | 提取链：目录树 → 习题区域（build_section_tree）、待 OCR 页码、拼页、规则切分（extract_exercises）；后续 LLM 检查/审核在此插入 |
| `exercise_extractor/exercise_book.py` | 习题集专用流程：有目录按目录层级整节提取，无目录整本 OCR 后按小标题层级切块；题号切分/图注/表格与 textbook 共用 |
| `exercise_extractor/exampaper.py` | 试卷专用流程：不走目录识别，整卷全量 OCR；按题型小节切分，英文卷能把连续编号的题目表格还原为题号行；处理内嵌【答案】/【解】与文末答案区回填 |
| `exercise_extractor/parse_md_exercises.py` | 核心切分器：把 markdown 文本按题号拆成结构化习题（与输入来源无关） |
| `exercise_extractor/latex_text.py` | Markdown 公式排版；基于 pylatexenc 将 LaTeX 转成 Unicode 纯文本，供标题归一和 bbox 文本匹配使用 |
| `exercise_extractor/exercise_bbox.py` | 题目坐标映射：读取 PaddleOCR-VL 的 `page.json`，按页码、题号和题目文本把结构化习题匹配到 `parsing_res_list`，生成题目级 bbox |
| `exercise_extractor/textbook_regions.py` | 教材编号小节从 PDF 文字层定位匹配节号的 Exercises 标题；无编号 Exercises 标题可依据题号归属父级小节，也定位章末独立的 Problems/Exercises 标题，修正隐式习题范围并保留 OCR 页标；扫描件保留节尾搜索 |
| `exercise_extractor/toc_detect.py` | 纯目录树判断：习题章节识别、前后置内容跳过、是否启用节尾搜索 |
| `exercise_extractor/answers.py` | 习题答案章节：按小标题切分答案、与习题节点匹配（含题数校验） |
| `exercise_extractor/html_tables.py` | HTML 表格工具：检测严格闭合的 HTML 表格（detect_html_table）、转 markdown 表格（html_table_to_markdown） |
| `exercise_extractor/postprocess.py` | 后处理：统计报告、导出每节 md/JSON 与 report.json（内部树用 `write_outputs`，公共 Markdown section 用 `write_public_outputs`）、控制台摘要 |
| `exercise_extractor/public_schema.py` | 内部目录树到扁平公共 section JSON 的适配层，固定 section/Exercise 字段并移除 `children` 与临时字段 |
| `exercise_extractor/review/` | Markdown 习题 LLM 审校包：`basic_review.py` 负责基础标点/KaTeX 修复，`math_review.py` 保留后续 SymPy 工具核验（OpenAI-compatible） |
| `exercise_extractor/utils.py` | 基础工具：页面转图像、文件 SHA256 哈希 |
| `main.py`（仓库根） | 兼容入口 shim：`python main.py ...` 等价于 `python -m exercise_extractor ...` |
| `pyproject.toml` | pip 打包配置（setuptools），console script `exercise-extractor` |
| `start_minio.sh` | 启动本地 MinIO docker（S3 兼容 OSS 后端）：默认 http://127.0.0.1:9000，minioadmin/minioadmin，桶 exercises 并设为公开读；环境变量可覆盖 |
| `test/smoke_test/` | 冒烟测试模块：`common.py` 公共设施（断言计数/CLI 子进程/场景加载）、`scenarios.py` 场景测试与注册表、`unit.py` 单元断言、`runner.py` 入口；运行 `python -m test.smoke_test`。场景化测试文本统一放 `test/test_scenarios/*.txt`，每个场景一个 txt |
| `test/test_scenarios/` | 场景化测试文本：每个场景一个 txt（近真题/旧真题/解析/文末答案/表格答案区/伪造缓存页/习题集等），smoke_test 依次扫描并按文件名分发 |
| `exercise_extractor/web_app.py` | 独立 FastAPI 上传 UI 与结果 API，入口 `python -m exercise_extractor.web_app`，默认监听 127.0.0.1:8765 |
| `exercise_extractor/web_export.py` | 匹配答案并将公共 section 汇总为 Markdown，校验图片引用 |
| `frontend/` | Web UI 源码；构建产物写入 `exercise_extractor/web/dist/` 并由 FastAPI 静态托管 |
| `/api/extract` | 上传 PDF/图片，返回公共 sections、预览图片 base URL、ZIP 下载 URL 和存储模式 |
| `/api/extract/stream` | Web UI 使用的 multipart 上传端点，按公共提取迭代器逐节推送 SSE 预览，归档发布后发送可编辑的完整结果 |

## 主流程

1. **build_sections**（ocr.py）：`toc_forge.bookmark_pdf` 做目录识别（阿里云 vLLM 视觉 API，模型 `qwen3.7-flash`，API key 取环境变量 `ALIYUN_API_KEY`），得到目录树后经 `build_section_tree` 筛出习题章节，每节带 `exercise_page_range: [start, end)`。
2. **ocr_pages**（ocr.py）：对未缓存的习题页转图像，交给 PaddleOCR-VL（vllm-server，默认 `http://127.0.0.1:8081/v1`）转 markdown；检测到长串或整块重复乱码且图像存在成组点状答题线时，遮盖这些线并重试一次，已有乱码缓存也会按需修复。文字层明确标出的空白页和纯版权尾页直接跳过。按 PDF 哈希加文件锁，页面写入临时目录并在 `page.md`/`page.json` 完整后以 `READY` 标记发布。
3. **combine_section_pages**（extraction.py）：把每节若干页 markdown 拼接，页间插入 `<!-- page: N -->` 标记供页码溯源。
4. **extract_exercises**（extraction.py）：切分、按小节过滤、处理隐式节尾习题、题号重排为 1,2,3…（原题号保留在 `original_number`）。
5. **answers.extract_and_match**：对 `is_answers` 节点拼页、按小标题切块、与习题节点匹配并校验题数，结果写入 `node["answer_sections"]`。
6. **write_outputs**（postprocess.py）：导出每节一个 markdown（题号用 `*N.*` 行内斜体）、同名 section JSON（不含 `children`）和 `report.json`（统计报告）；不再写总的 `exercises.json`。

PDF 和图片提取在章节输出前统一题干、解答和答案的公式排版。行内公式去掉分隔符内侧空白，块公式的两侧 `$$` 各自独占一行，与相邻正文间隔一个空行。OCR 页缓存直接保存模型结果，旧缓存继续复用。

exampaper 分支不经过第 1/5 步：`build_sections` 先返回整卷根节点（不跑 toc_forge），`ocr_pages` 全量 OCR，`exampaper.extract_exercises` 按题型小节切分并处理答案，最终将各题型作为根节点下的独立 section 子节点输出。
