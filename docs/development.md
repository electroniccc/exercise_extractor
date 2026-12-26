# 运行与测试

[文档索引](README.md) · [开发约定](../AGENTS.md)

## 运行方式

```bash
python main.py --input temp/xxx.pdf --output output --doc_type textbook

# 已有 Markdown 不经过 OCR/目录识别，直接切分并导出
python main.py --input temp/xxx.md --output output --doc_type exercise_book
```

## 测试

```bash
# 冒烟测试（不依赖 OCR 服务，仅“超甜”管线需要本机缓存）
python -m test.smoke_test

# 可选：启用“全缓存管线”测试（不绑定机器路径，用环境变量指定 PDF）
SMOKE_TEST_FULL_PIPELINE_PDF=/path/to/fully-cached.pdf python -m test.smoke_test
# 可选指定文档类型（默认 exercise_book）
SMOKE_TEST_FULL_PIPELINE_DOC_TYPE=exampaper SMOKE_TEST_FULL_PIPELINE_PDF=... python -m test.smoke_test
```

测试拆分为 `test/smoke_test/` 下的模块：场景测试（`scenarios.py`）按
`test/test_scenarios/*.txt` 依次加载分发，单元断言在 `unit.py`，公共设施在
`common.py`，入口在 `runner.py`。测试不绑定当前机器：CLI 子进程用
`sys.executable`，全缓存管线默认跳过（环境变量启用），场景文本全部自包含。

CLI 的 OCR 引擎参数：`--vl_server_url`（旧名，兼容）、`--vl_rec_backend`、
`--vl_rec_max_concurrency`、`--vl_rec_api_model_name`；
`--vl_model` 只控制输出后处理（含 PaddleOCR 时启用块公式修复）。
推理设备/引擎：`--ocr-device`/`--ocr-engine`（PaddleOCR-VL）、
`--toc-device`/`--toc-engine`（toc_forge，如 engine="onnxruntime"
使用模型目录下的 inference.onnx），默认 None 交给各库自行决定。
OSS/MinIO：`--oss-endpoint`、`--oss-access-key`、`--oss-secret-key`、
`--oss-bucket`（四个必填才启用）、`--oss-region`、`--oss-prefix`、
`--oss-use-ssl`、`--oss-public-base-url`。

## 输出与分析进程

- **输出目录保护**：程序不自动删除输出目录；发现 `--output` 目录非空即提示用户并退出（需自行清空或换新目录）；`--output` 指向已存在文件时同样报错退出，不留给 `os.makedirs` 抛 traceback。

- **习题分析多进程**：默认关闭。CLI 用 `--analysis-multiprocessing` 显式开启；API 用 `analysis_multiprocessing=True`。开启后，仅估算文档大小达到 `--analysis-threshold-mb` / `analysis_threshold_mb`（默认 8 MiB）时才创建进程池；`--analysis-workers` / `analysis_workers` 设置最大进程数（默认最多 4，设为 1 则顺序执行）。

## 独立 UI

启动命令、OCR 环境变量与依赖见[主 README 的独立 Web UI 说明](../README.md#独立-web-ui)。
