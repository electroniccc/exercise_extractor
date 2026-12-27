# Exercise Extractor

从教材、习题集和试卷 PDF/图片提取习题：目录定位 → PaddleOCR-VL 转 Markdown → 按题号切分 → 答案回填 → Markdown/JSON 导出。已有 Markdown 可直接切分。独立 Web UI 提供上传和 Markdown 下载。

## 按任务读取文档

详细说明放在 [docs/README.md](docs/README.md)，修改相关模块前按需读取：

| 任务 | 文档 |
|---|---|
| 查找模块、理解 CLI/流式管线 | [模块结构与流程](docs/architecture.md) |
| 题号切分、教材区域、试卷、答案、配图与表格 | [提取规则](docs/extraction-rules.md) |
| 公共 API、JSON schema、LLM 审校 | [接口与数据结构](docs/public-api.md) |
| OCR 重试、缓存并发、OSS/MinIO | [OCR 与存储](docs/ocr-and-storage.md) |
| 安装、命令、测试、UI 与多进程 | [运行与测试](docs/development.md)、[README](README.md) |

## 必须保持的约定

- 结构驱动，不针对特定教材写硬编码。题号连续性、标题上下文、公式边界和小节归属共同决定切分；修改规则时覆盖对应场景。
- `textbook` 按目录定位并可搜索节尾；`exercise_book` 按目录叶子或 Markdown 标题整节提取；`exampaper` 整卷 OCR、按题型切分，跳过目录识别与通用答案匹配。保持三种流程的边界。
- 公共提取接口逐节 yield 固定 schema 的 JSON dict；公共 section 不暴露 `children`、`exercise_content` 或内部临时对象。新增字段同步更新 `public_schema.py` 与测试。
- `extract_exercise_from_markdown` 是公共 Markdown 字符串切分入口；PDF/图片通过 `extract_exercise`。匹配与审校接口使用公共 JSON，不能传内部 `SectionNode`。
- 每道公共习题带 `answer`、`solution_steps`（无内容为空字符串）、`bbox`（无法可靠匹配为空数组）和标准 `question_type`。重编号时保留 `original_number`；保留已有页码与 bbox 等元数据。
- 题干、解答和答案分别存储。课本/习题集按整节证据决定解答分离，避免把题干中的“试证明”误切为解答。已有内联答案不被文末答案覆盖。
- LLM 审校不补写原题没有的解答。草稿审校以用户当前稿为主；私有 `reference_markdown` 只补漏掉的已有答案，冲突时不能覆盖当前稿。异常直接抛出，质量警告保留在结果中。
- OCR 缓存按内容 hash 加锁，持锁后复查缺页；临时目录完整校验后以 `READY` 原子发布。读取只接受非空 Markdown、合法 JSON 和 READY 齐全的页面；失败记录不能冒充完整缓存。批量静默缺页须逐页补齐。
- 不自动清空输出目录；已有文件或非空目录应明确报错。每节输出 Markdown/JSON，汇总为 `report.json`，不恢复总 `exercises.json`。
- 模型目录和服务地址通过参数或环境变量配置，不内置机器绝对路径。正文 OCR 默认使用 PaddleOCR-VL 1.8 和 `vllm-server`，llama.cpp/GGUF 已弃用。Web UI 配置见 README。
- 当前 `toc_forge` 的目录识别使用 `httpx.Timeout`。保持 `[extraction]` 中的 OpenAI SDK 约束 `openai>=1.63,<3`，升级前验证目录客户端兼容性。
- OSS 四项必填配置齐全才启用上传；缺配置不触网。图片对象键保留页路径防同名覆盖；导出图片 URL 需公开可读。
- 日志不输出题目正文或 API key。分析多进程默认关闭，按显式开关及大小阈值启用。

## 开发与验证

- 基础解析支持 Python >= 3.10；完整 OCR 环境用 `uv venv --python 3.12 .venv`。在项目自己的 `.venv` 安装依赖和运行命令。基础安装 `uv pip install --python .venv/bin/python -e .`，OCR/存储依赖使用 `.[extraction]`，Web UI 使用 `.[web]`。`toc_forge` 是同级本地依赖。
- CLI：`python -m exercise_extractor --input xxx.pdf --output output --doc_type textbook`；根目录 `main.py` 和 console script 为等价入口。
- UI：`python -m exercise_extractor.web_app`，默认 `http://127.0.0.1:8765`。
- 冒烟测试：`python -m test.smoke_test`；相关独立测试：`python -m unittest test.test_<模块>`。改动后运行适用测试；文档变更检查链接和差异即可。
- 场景文本统一放 `test/test_scenarios/*.txt`，每个场景一个文件；冒烟测试实现在 `test/smoke_test/`。测试不得绑定机器路径，CLI 子进程使用 `sys.executable`。
- 全缓存管线测试默认跳过，通过 `SMOKE_TEST_FULL_PIPELINE_PDF`（可配 `SMOKE_TEST_FULL_PIPELINE_DOC_TYPE`）启用；OCR/目录模型联调需要相应服务。
- 架构、接口或行为变更时同步更新相应 docs；AGENTS.md 只保留约束、常用入口和索引，详细设计继续放 docs。
