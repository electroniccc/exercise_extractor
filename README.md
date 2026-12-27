# Exercise Extractor

[English documentation](docs/README_en.md) · [开发文档](docs/README.md)

从数学教材、习题集和试卷中提取结构化习题。PDF 和图片通过 OCR 转成 Markdown，再按题号切分；已有 Markdown 可直接处理，无需启动 OCR 服务。

## 功能

- **教材**：根据目录的物理 PDF 页码定位习题章节。对没有独立习题目录项的编号小节，优先从 PDF 文字层定位匹配节号的 Exercises 标题；无编号的 Exercises 标题也可依据后续题号归属父级小节。对章末独立的 Problems/Exercises 标题也可向前定位，覆盖整个习题区。没有可靠文字层或标题时保留末尾搜索。正文标题中提及 Problems 不直接当作习题集合。
- **习题集**：按目录或 Markdown 小标题分段提取。
- **试卷**：按题型和题号切分，识别内嵌答案及文末答案区。
- **答案回填**：把答案章节或答案区按题号匹配到习题。
- **结构化输出**：导出每节 Markdown、JSON 和汇总报告；公共 API 返回固定结构的 section JSON。
- **可选审校与图片上传**：可用兼容 OpenAI API 的模型校对 OCR 结果，也可把提取结果中的图片上传到 OSS/MinIO。

## 安装

基础安装只包含 Markdown 解析与答案匹配依赖，支持 Python 3.10 以上。使用 uv 在项目目录创建独立环境：

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e .
source .venv/bin/activate
```

运行 PDF/图片 OCR 和 Web UI 时使用 Python 3.12，目录识别所用的 `toc_forge` 需要 Python 3.12 或更高版本。在同级目录准备好 `toc_forge` 后，将依赖安装到项目自己的环境：

```bash
# 尚未检出时运行
git clone https://github.com/electroniccc/toc_forge ../toc_forge
uv pip install --python .venv/bin/python -e '.[extraction,web]' '../toc_forge[onnx-cpu]' 'paddlepaddle>=3.2.1'
```

仅使用 CLI 时可省略 `web` extra。PaddleOCR 3.8 的 `doc-parser` extra 用于 1.8 管线，PaddlePaddle 和 ONNX Runtime 用于本地推理。VLM 识别由已有的 vLLM 服务执行。[PaddleOCR-VL 安装与使用](https://www.paddleocr.ai/latest/version3.x/pipeline_usage/PaddleOCR-VL.html)

`[extraction]` 将 OpenAI Python SDK 限制为 `>=1.63,<3`，以兼容 `toc_forge`。如果目录识别出现 `Invalid timeout` 或 `SyncHttpxClientWrapper` 的 `_state` 异常，按排查步骤更新项目环境并重启 Web UI。[目录识别 SDK 兼容性](docs/ocr-and-storage.md#目录识别-sdk-兼容性)

PDF/图片 OCR 还需要可用的 PaddleOCR-VL 模型与本地 vLLM 服务，默认服务地址为 `http://127.0.0.1:8081/v1`。目录识别需要 `toc_forge` 及一个兼容 OpenAI API 的模型服务。模型目录可通过 `--model_dir` 或 `EXERCISE_EXTRACTOR_MODEL_DIR` 指定；目录识别服务可通过 `--toc-api-base-url`、`--toc-api-key` 配置，也可使用 `TOC_FORGE_API_BASE_URL`、`TOC_FORGE_API_KEY` 环境变量。

试卷中的成组点状答题线若使 PaddleOCR-VL 输出大量重复字符或重复公式块，OCR 管线会从页面图像定位这些线，遮盖后只重试异常页一次；扫描件不需要文字层。旧缓存中符合该异常特征的页面也会在再次提取时修复。孤立横线、表格线和正常 OCR 页面不触发重试。文字层明确标出的空白页和纯版权尾页不送入 OCR；英文试卷中连续编号的题目表格会还原为普通题号行。1.8 管线使用 PP-DocLayoutV4 进行本地版面分析。可在 `model_dir` 下复用 `PP-DocLayoutV4`（Paddle）或 `PP-DocLayoutV4_onnx`（ONNX），缺少模型时由 PaddleX 下载。CLI 默认使用 `${XDG_CACHE_HOME:-$HOME/.cache}/exercise_extractor/models` 作为模型目录。

## 命令行用法

提取教材：

```bash
python -m exercise_extractor \
  --input textbook.pdf \
  --output output \
  --doc_type textbook
```

提取习题集或试卷时，将 `--doc_type` 改为 `exercise_book` 或 `exampaper`：

```bash
python -m exercise_extractor \
  --input exam.pdf \
  --output output \
  --doc_type exampaper
```

处理已有 Markdown 不需要 OCR、模型目录或目录识别服务：

```bash
python -m exercise_extractor \
  --input exercises.md \
  --output output \
  --doc_type exercise_book
```

CLI 也可以通过 `exercise-extractor` 命令调用。程序不会自动清空输出目录；如果输出目录已存在且非空，请使用新的目录。

## Python API

PDF 或图片通过 `extract_exercise` 逐节产出结果：

```python
from exercise_extractor import extract_exercise

for section in extract_exercise("textbook.pdf", doc_type="textbook"):
    print(section["title"], len(section["exercises"]))
```

Markdown 可直接切分：

```python
from exercise_extractor import extract_exercise_from_markdown

sections = list(extract_exercise_from_markdown(
    "## 习题 1-1\n\n1. 求极限。\n\n2. 证明结论。",
    document_name="示例教材",
    doc_type="textbook",
))
```

两个提取接口都按节返回扁平的公共 section JSON，不暴露内部目录树。PDF/图片提取默认只返回数据；设置 `write_outputs=True` 并提供 `output_dir` 后，还会写出各节 Markdown、JSON 和 `report.json`。

## 提取结果

每道习题包含题号、题目内容、答案和解答过程；有 OCR 页码时还会包含页码信息，公共 JSON 中始终包含 `bbox` 字段。输出目录包括：

- 每节一个 Markdown 文件
- 每节一个 section JSON 文件
- 整次运行的 `report.json`

题干中的答案和解答过程会分别写入 `answer` 与 `solution_steps`。区间题号（如 `4-6`）和多级题号（如 `1.1.7`）均受支持。

## Agent 提取与校对

[exercise-extractor-review Skill](skills/exercise-extractor-review/SKILL.md) 将 PDF 提取交给 `exercise_extractor` 和自托管 PaddleOCR-VL，当前 Agent 根据提取结果局部回查 PDF，并交付校对后的 Markdown 和 JSON。把 `skills/exercise-extractor-review` 放入 Agent 的 Skills 目录后，可在 Codex 中用 `$exercise-extractor-review` 指定 PDF 和交付要求。Skill 沿用项目已配置的 OCR 和目录服务，也可以从已有提取结果开始校对。

## CLI 参数

运行 `python -m exercise_extractor --help` 可查看参数。主要选项如下：

| 参数 | 用途 |
|---|---|
| `--input` | 输入 PDF、图片、Markdown；多张图片以逗号分隔。必填。 |
| `--output` | 输出目录，默认 `output`。目录必须为空或尚不存在。 |
| `--ocr_cache` | OCR 缓存目录，默认 `.ocr_cache`。 |
| `--doc_type` | 文档类型：`textbook`（默认）、`exercise_book`、`exampaper`。 |
| `--model_dir` | PaddleOCR/toc_forge 模型目录；也可设置 `EXERCISE_EXTRACTOR_MODEL_DIR`。 |
| `--hash` | 只打印输入文件 hash 后退出。 |
| `--vl_server_url` | OCR 推理服务地址，默认 `http://127.0.0.1:8081/v1`；旧参数名，当前 CLI 使用它配置 `vl_rec_server_url`。 |
| `--vl_rec_backend` | PaddleOCR-VL 识别后端，默认 `vllm-server`。 |
| `--vl_rec_max_concurrency` | OCR 服务最大并发数，默认 `4`。 |
| `--analysis-multiprocessing` | 显式启用习题分析多进程，默认关闭。 |
| `--analysis-workers` | 多进程启用后的最大进程数；默认最多 `4`。 |
| `--analysis-threshold-mb` | 启用多进程的最小估算文档大小，默认 `8 MiB`。 |
| `--vl_rec_api_model_name` | OCR 服务上的模型名，默认 `PaddleOCR-VL-1.8-0.9B`。 |
| `--vl_rec_api_key`（别名 `--vl-rec-api-key`） | PaddleOCR-VL 推理服务 API key；本地服务通常不需要。 |
| `--vl_model` | 兼容参数。OCR 推理服务的模型名使用 `--vl_rec_api_model_name`。 |
| `--ocr-device`、`--ocr-engine` | PaddleOCR-VL 与目录 OCR 的设备/推理引擎，例如 `gpu`、`cpu`、`paddle`、`onnxruntime`。 |
| `--toc-vllm-name` | 目录识别模型名，默认 `qwen3.7-flash`。 |
| `--toc-api-base-url`、`--toc-api-key` | 目录识别 OpenAI-compatible 服务地址与密钥；可分别由 `TOC_FORGE_API_BASE_URL` / `ALIYUN_BASE_URL` / `OPENAI_BASE_URL` 和 `TOC_FORGE_API_KEY` / `ALIYUN_API_KEY` / `OPENAI_API_KEY` 提供。 |
| `--review` | 开启基础 LLM 审校。 |
| `--review-base-url`、`--review-api-key`、`--review-model` | 审校服务地址、密钥和模型。密钥默认读取 `OPENAI_API_KEY` 或 `DEEPSEEK_API_KEY`；基础审校默认模型为 `deepseek-flash`，地址默认 `https://api.deepseek.com`。 |
| `--review-with-tools`、`--review-max-rounds` | 额外启用实验性的 SymPy 数学审校；轮数默认 `5`。 |
| `--review-concurrency` | 并发审校小节数，默认 `5`。 |
| `--oss-endpoint`、`--oss-access-key`、`--oss-secret-key`、`--oss-bucket` | 配齐四项后启用 OSS/MinIO 图片上传。 |
| `--oss-region`、`--oss-prefix`、`--oss-use-ssl`、`--oss-public-base-url` | OSS 区域、对象前缀、HTTPS 和公开访问基础 URL。 |

### PaddleOCR 云端推理服务

PaddleOCR-VL 支持使用兼容的托管推理服务，并通过 `vl_rec_api_key` 提供服务 API key。 [PaddleOCR-VL 接入文档](https://www.paddleocr.ai/main/en/version3.x/pipeline_usage/PaddleOCR-VL.html) 本项目已支持 CLI 参数 `--vl_rec_api_key`（或 `--vl-rec-api-key`）和 Python API 参数 `vl_rec_api_key`：

```bash
python -m exercise_extractor \
  --input textbook.pdf \
  --output output \
  --doc_type textbook \
  --vl_rec_backend vllm-server \
  --vl_server_url https://your-vlm-provider.example/v1 \
  --vl_rec_api_model_name your-model-name \
  --vl_rec_api_key "$PADDLEOCR_VL_REC_API_KEY"
```

Python API 也可传入 `vl_rec_api_key="..."`。实际可用的服务地址、模型名和支持的 PaddleOCR-VL 版本以服务商文档为准。PaddleOCR 官方托管 API 使用的 `PADDLEOCR_ACCESS_TOKEN` 属于另一套异步 API；本项目没有直接调用那套 API。[PaddleOCR 官方 API 说明](https://www.paddleocr.ai/main/en/version3.x/inference_deployment/serving/paddleocr_official_api/overview.html)

不要把真实 API key、OSS 密钥或个人服务地址提交到仓库。

## 测试

运行不依赖 OCR 服务的冒烟测试：

```bash
python -m test.smoke_test
```

可通过 `SMOKE_TEST_FULL_PIPELINE_PDF` 和 `SMOKE_TEST_FULL_PIPELINE_DOC_TYPE` 启用使用已有完整缓存的管线测试。


### Scanned textbooks with section-symbol headings

For textbook TOCs with `§1` sections containing leaf topics numbered `一、`,
`二、`, etc., implicit exercise discovery operates at the section level.
Explicit exercise descendants remain authoritative. A matching numbered exercise
heading excludes preceding numbered exposition; a confirmed set containing only
one shared question with parenthesized subparts is retained as one exercise.
When the next section heading is matched on a boundary page, earlier exercise
headings and questions on that same page are preserved. The first-heading
fallback applies only when the actual boundary heading could not be matched.

Regression coverage: `python -m unittest test.test_section_symbol_tails` includes
TOC grouping, explicit descendants, boundary-page questions, numbered exposition,
shared subparts, and cached-page-to-public-section integration. Section tail
windows remain bounded; this does not guarantee recovery of OCR mistakes or
exercise sets beginning before the searched tail window.

Public section titles omit the section symbol (`§`) and trim surrounding
whitespace. Internal TOC titles and source paths retain their original text for
heading and answer matching. This also applies to answer-section titles.

### 独立 Web UI

使用上面安装了 `.[web,extraction]` 的项目环境运行。页面默认位于
<http://127.0.0.1:8765>。前端源码在 `frontend/`，在该目录运行
`npm install && npm run build` 生成由 FastAPI 托管的 `exercise_extractor/web/dist/`。
未生成前端构建产物时，首页会提示构建命令。

页面支持左右分栏预览、选择本地存储或 OSS，并下载包含 Markdown、JSON 和图片
目录的 ZIP。默认存放在 `.exercise_extractor_web_results/`；用
`EXERCISE_EXTRACTOR_WEB_RESULTS_DIR` 可配置持久目录。OSS 需配置下列四项后，
页面才会开放 OSS 选项。左侧工具栏的设置可填写目录识别 API 地址、模型名和密钥，以及正文 OCR 服务和 OSS
连接；也会定时检查目录/正文模型的可用状态。设置默认从现有环境变量读取，可在
界面中覆盖。秘钥只保存在本机设置文件，不会出现在读取设置的响应中；默认文件为
`.exercise_extractor_web_settings.json`，可用 `EXERCISE_EXTRACTOR_WEB_SETTINGS_FILE`
指定位置，文件以当前服务用户权限 `0600` 原子写入。修改服务地址时，旧服务的
秘钥会清空；若要用于新地址，请重新输入秘钥。服务地址不接受带凭据的 URL 或
query 参数。

REST 设置接口：`GET /api/settings` 返回非秘钥值、各秘钥是否已设置及 OSS 可用
状态；`PUT /api/settings` 接收扁平 JSON 局部更新，省略字段保留旧值，秘钥传空串
清除。`GET /api/ocr-status` 返回目录和正文 OCR 的 `online`、`offline`、
`unconfigured` 或 `unknown` 状态。旧 `GET /api/config` 继续返回 OSS 可用状态。

OSS 四项环境配置仍可用：

```bash
EXERCISE_EXTRACTOR_OSS_ENDPOINT=127.0.0.1:9000
EXERCISE_EXTRACTOR_OSS_ACCESS_KEY=minioadmin
EXERCISE_EXTRACTOR_OSS_SECRET_KEY=minioadmin
EXERCISE_EXTRACTOR_OSS_BUCKET=exercises
```

本地预览图片来自本次输入 hash 对应的 READY OCR 缓存页，并保存在结果目录；
ZIP 内图片使用 `images/` 相对路径。OSS 预览使用配置的公开图片 URL，ZIP 仍使用
本地图片副本和相对路径。
本地模型默认使用 CPU ONNX Runtime，缺失时在首次使用时自动下载。可以通过服务端环境变量指定已有模型目录。本地 PaddleOCR-VL 1.8 服务可这样配置：

```bash
EXERCISE_EXTRACTOR_MODEL_DIR=/path/to/models \
EXERCISE_EXTRACTOR_VL_REC_SERVER_URL=http://127.0.0.1:8081/v1 \
EXERCISE_EXTRACTOR_VL_REC_API_MODEL_NAME=PaddleOCR-VL-1.8-0.9B \
python -m exercise_extractor.web_app
```

不设置 OCR 地址和模型名时沿用公共 API 默认值。教材 PDF 的目录识别仍需
配置目录模型服务。旧版 `/api/export-markdown` 接口继续提供，但带图 Markdown
仍要求图片已有公开可访问的 OSS URL。


## 许可证

本项目采用 [Apache License 2.0](LICENSE)。
