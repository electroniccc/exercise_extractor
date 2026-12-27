# Exercise Extractor

[中文文档](../README.md)

Extract structured exercises from mathematics textbooks, exercise books, and exam papers. PDFs and images are converted to Markdown with OCR and split by question number. Existing Markdown can be processed directly without an OCR service.

## Features

- **Textbooks:** Find exercise sections from the table of contents and optionally search the end of regular sections for exercises without their own contents entry.
- **Exercise books:** Extract sections using the table of contents or Markdown headings.
- **Exam papers:** Split questions by type and number, and handle inline answers and answer sections at the end of a paper.
- **Answer matching:** Match answers from answer sections to exercises by question number.
- **Structured output:** Export Markdown and JSON for each section, plus a run report. The public API returns a fixed section JSON structure.
- **Optional review and image upload:** Review OCR text with an OpenAI-compatible model and upload extracted images to OSS/MinIO.

## Installation

Python 3.10 or newer is required. Install the lightweight Markdown parser and matcher with the base package:

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e .
source .venv/bin/activate
```

PDF and image extraction use PaddleOCR 3.8 with the `doc-parser` extra. Use Python 3.12 for the full setup because the local `toc_forge` dependency requires Python 3.12 or later. Clone it next to `exercise_extractor` if needed and install the dependencies into the project environment:

```bash
git clone https://github.com/electroniccc/toc_forge ../toc_forge
uv pip install --python .venv/bin/python -e '.[extraction,web]' '../toc_forge[onnx-cpu]' 'paddlepaddle>=3.2.1'
```

The `extraction` extra requires OpenAI Python SDK `>=1.63,<3` because `toc_forge` passes an `httpx.Timeout` object to the SDK. If table-of-contents recognition reports `Invalid timeout` or a missing `_state` attribute on `SyncHttpxClientWrapper`, reinstall the extra in the project’s `.venv` and restart the Web UI. [Troubleshooting commands](ocr-and-storage.md#目录识别-sdk-兼容性)

PaddleOCR-VL 1.8 runs PP-DocLayoutV4 locally and sends recognition requests to the vLLM service. The default service URL is `http://127.0.0.1:8081/v1`. Table-of-contents recognition requires `toc_forge` and an OpenAI-compatible model service. Set the model directory with `--model_dir` or `EXERCISE_EXTRACTOR_MODEL_DIR`. Configure the table-of-contents service with `--toc-api-base-url` and `--toc-api-key`, or with the `TOC_FORGE_API_BASE_URL` and `TOC_FORGE_API_KEY` environment variables. [PaddleOCR-VL setup and usage](https://www.paddleocr.ai/latest/version3.x/pipeline_usage/PaddleOCR-VL.html)

## Command-line usage

Extract a textbook:

```bash
python -m exercise_extractor \
  --input textbook.pdf \
  --output output \
  --doc_type textbook
```

For an exercise book or an exam paper, set `--doc_type` to `exercise_book` or `exampaper`:

```bash
python -m exercise_extractor \
  --input exam.pdf \
  --output output \
  --doc_type exampaper
```

Process existing Markdown without OCR, a model directory, or a table-of-contents service:

```bash
python -m exercise_extractor \
  --input exercises.md \
  --output output \
  --doc_type exercise_book
```

The installed `exercise-extractor` command can be used as well. The program does not clear output directories automatically. Choose a new directory if the target already exists and is non-empty.

## Python API

Use `extract_exercise` to yield results section by section from a PDF or image:

```python
from exercise_extractor import extract_exercise

for section in extract_exercise("textbook.pdf", doc_type="textbook"):
    print(section["title"], len(section["exercises"]))
```

Markdown can be split directly:

```python
from exercise_extractor import extract_exercise_from_markdown

sections = list(extract_exercise_from_markdown(
    "## Exercises 1-1\n\n1. Find the limit.\n\n2. Prove the claim.",
    document_name="Sample textbook",
    doc_type="textbook",
))
```

Both extraction APIs return flat public section JSON objects and do not expose the internal section tree. PDF and image extraction returns data only by default. Set `write_outputs=True` and provide `output_dir` to also write Markdown and JSON files for each section, plus `report.json`.

## Results

Each exercise contains its number, question content, answer, and solution steps. Page information is included when available, and the public JSON always contains a `bbox` field. The output directory contains:

- One Markdown file per section
- One section JSON file per section
- `report.json` for the run

Answers and solution steps found after a question are stored separately in `answer` and `solution_steps`. Number ranges (such as `4-6`) and multi-level numbers (such as `1.1.7`) are supported.

## CLI options

Run `python -m exercise_extractor --help` to see the options. The main options are:

| Option | Purpose |
|---|---|
| `--input` | Input PDF, image, or Markdown file. Separate multiple image paths with commas. Required. |
| `--output` | Output directory; defaults to `output`. It must not already contain files. |
| `--ocr_cache` | OCR cache directory; defaults to `.ocr_cache`. |
| `--doc_type` | Document type: `textbook` (default), `exercise_book`, or `exampaper`. |
| `--model_dir` | PaddleOCR/toc_forge model directory; can also be set with `EXERCISE_EXTRACTOR_MODEL_DIR`. |
| `--hash` | Print the input file hash and exit. |
| `--vl_server_url` | OCR inference service URL; defaults to `http://127.0.0.1:8081/v1`. This legacy option sets `vl_rec_server_url`. |
| `--vl_rec_backend` | PaddleOCR-VL recognition backend; defaults to `vllm-server`. |
| `--vl_rec_max_concurrency` | Maximum concurrent OCR requests; defaults to `4`. |
| `--vl_rec_api_model_name` | Model name on the OCR service; defaults to `PaddleOCR-VL-1.8-0.9B`. |
| `--vl_rec_api_key` (alias: `--vl-rec-api-key`) | API key for the PaddleOCR-VL inference service; usually unnecessary for a local server. |
| `--vl_model` | Compatibility option. Use `--vl_rec_api_model_name` for the inference service model. |
| `--ocr-device`, `--ocr-engine` | Device and inference engine for PaddleOCR-VL and table-of-contents OCR, such as `gpu`, `cpu`, `paddle`, or `onnxruntime`. |
| `--toc-vllm-name` | Table-of-contents recognition model; defaults to `qwen3.7-flash`. |
| `--toc-api-base-url`, `--toc-api-key` | OpenAI-compatible table-of-contents service URL and key. They can also be set with `TOC_FORGE_API_BASE_URL` / `ALIYUN_BASE_URL` / `OPENAI_BASE_URL` and `TOC_FORGE_API_KEY` / `ALIYUN_API_KEY` / `OPENAI_API_KEY`, respectively. |
| `--review` | Enable basic LLM review. |
| `--review-base-url`, `--review-api-key`, `--review-model` | Review service URL, key, and model. The key defaults to `OPENAI_API_KEY` or `DEEPSEEK_API_KEY`; the default basic-review model is `deepseek-flash` and the default URL is `https://api.deepseek.com`. |
| `--review-with-tools`, `--review-max-rounds` | Also enable experimental SymPy math review; the round limit defaults to `5`. |
| `--review-concurrency` | Maximum number of sections reviewed concurrently; defaults to `5`. |
| `--oss-endpoint`, `--oss-access-key`, `--oss-secret-key`, `--oss-bucket` | Configure all four to enable OSS/MinIO image uploads. |
| `--oss-region`, `--oss-prefix`, `--oss-use-ssl`, `--oss-public-base-url` | OSS region, object prefix, HTTPS, and public access base URL. |

### PaddleOCR hosted inference services

PaddleOCR-VL supports compatible managed inference services and accepts a service API key through `vl_rec_api_key`. [PaddleOCR-VL integration guide](https://www.paddleocr.ai/main/en/version3.x/pipeline_usage/PaddleOCR-VL.html) This project supports the `--vl_rec_api_key` (or `--vl-rec-api-key`) CLI option and the `vl_rec_api_key` Python API argument:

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

The Python API also accepts `vl_rec_api_key="..."`. Use the service URL, model name, and PaddleOCR-VL version supported by your provider. The PaddleOCR official hosted API's `PADDLEOCR_ACCESS_TOKEN` belongs to a separate asynchronous API, which this project does not call directly. [PaddleOCR official API overview](https://www.paddleocr.ai/main/en/version3.x/inference_deployment/serving/paddleocr_official_api/overview.html)

Do not commit real API keys, OSS credentials, or private service URLs to the repository.

## Tests

Run the smoke tests that do not require an OCR service:

```bash
python -m test.smoke_test
```

Set `SMOKE_TEST_FULL_PIPELINE_PDF` and `SMOKE_TEST_FULL_PIPELINE_DOC_TYPE` to enable a pipeline test that uses an existing complete cache.

## License

This project is licensed under the [Apache License 2.0](../LICENSE).


## Local web workspace

Install the optional web dependencies and run the local extractor workspace:

```bash
.venv/bin/python -m exercise_extractor.web_app
```

The app binds to `127.0.0.1:8765`. Upload one PDF or a group of page images, choose the document type, preview the extracted sections, and download an offline ZIP. OCR uses the model, PaddleOCR-VL, and table-of-contents settings documented above.

Build the frontend first from the repository's `frontend/` directory with
`npm install && npm run build`. FastAPI serves the resulting `exercise_extractor/web/dist/`
assets. If the build output is missing, the home page shows the build command.
The UI has side-by-side preview and local/OSS storage selection. Downloads are ZIP
files containing `collection.md`, `collection.json`, and an `images/` directory.
Local results persist under `.exercise_extractor_web_results/` by default; set
`EXERCISE_EXTRACTOR_WEB_RESULTS_DIR` to choose another directory.

OSS storage is available only when `EXERCISE_EXTRACTOR_OSS_ENDPOINT`, `EXERCISE_EXTRACTOR_OSS_ACCESS_KEY`, `EXERCISE_EXTRACTOR_OSS_SECRET_KEY`, and `EXERCISE_EXTRACTOR_OSS_BUCKET` are all configured. Optional settings are `EXERCISE_EXTRACTOR_OSS_REGION`, `EXERCISE_EXTRACTOR_OSS_PREFIX`, `EXERCISE_EXTRACTOR_OSS_USE_SSL`, and `EXERCISE_EXTRACTOR_OSS_PUBLIC_BASE_URL`. The `/api/extract` endpoint returns public sections, preview image base URL, ZIP URL, and storage mode; `/api/export-markdown` remains available for older clients.

The TOC OCR tab only asks for the LLM API address, model name, and key. Local OCR
models default to ONNX Runtime on CPU, and missing models download on first use.
The service can reuse an existing model directory configured through
`EXERCISE_EXTRACTOR_MODEL_DIR`. `GET /api/settings` returns non-secret
values and booleans showing whether each secret is set; `PUT /api/settings` accepts
flat partial updates, where an empty secret clears it. Settings are stored in
`.exercise_extractor_web_settings.json` with owner-only `0600` permissions using an
atomic write. Set `EXERCISE_EXTRACTOR_WEB_SETTINGS_FILE` to choose another path.
Changing a service endpoint clears its old key unless a new key is included in the
same update. `GET /api/ocr-status` reports `online`, `offline`, `unconfigured`, or
`unknown` for TOC and page OCR separately. Service URLs reject credentials and
query parameters.
