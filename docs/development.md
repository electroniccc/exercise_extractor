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

前端源码位于 `frontend/`。运行 `npm install && npm run build` 后，Vite 将产物
写入 `exercise_extractor/web/dist/`；FastAPI 在 `/` 提供页面并托管 `/assets/`。
未构建时访问首页会返回构建提示。启动命令、OCR 环境变量、OSS 配置与持久结果
目录见[主 README 的独立 Web UI 说明](../README.md#独立-web-ui)。

阅读视图会把 OCR 生成的单图居中 `<div>` 转为独立的 Markdown 图片段落，由预览样式居中显示。转换仅用于阅读视图。
右侧工具栏可切换阅读、源码和上下分栏视图。编辑器按源码换行显示行号，自动折行沿用同一个行号。上下分栏在上方编辑 Markdown，下方实时预览，两侧按滚动进度双向联动。草稿按节保存在当前页面，下载 ZIP 使用提取时生成的文件。
同一章节切换视图时保留阅读位置。进入上下分栏时，编辑器跟随预览的当前滚动进度。
左侧工具栏汇总 OCR 服务状态，全部可用显示绿色，部分可用显示黄色，均不可用显示红色。悬停可查看各项服务详情。

`GET /api/config` 返回 `{ "oss_available": boolean }`。`POST /api/extract`
使用 multipart 字段 `files`（可重复）、`doc_type` 和 `use_oss`，返回公共
`sections`、`image_base_url`、`download_url` 与 `storage`。ZIP 包含
`collection.md`、`collection.json` 和 `images/`；图片只从本次输入 hash 对应的
READY OCR 页缓存复制。`POST /api/export-markdown` 保留为旧客户端兼容接口。

Web OCR/OSS 配置使用 `GET /api/settings` 和 `PUT /api/settings`。GET 返回
非秘钥 `values`、`has_secret` 布尔映射和 `oss_available`；PUT 接收扁平 JSON
局部更新，省略字段保留现值，秘钥字段传空字符串可清除。默认值读取已有环境变量，
设置不写入进程环境。设置文件默认为 `.exercise_extractor_web_settings.json`，
可用 `EXERCISE_EXTRACTOR_WEB_SETTINGS_FILE` 更改位置；文件以服务用户拥有的
`0600` 权限原子写入。服务 URL 不接受 userinfo、query 或无效端口；修改正文 OCR、
目录 OCR 或 OSS endpoint 会清空未在同一次请求重新提供的关联秘钥。

`GET /api/ocr-status` 会分别检查目录识别和正文 OCR 服务的模型列表，返回
`online`、`offline`、`unconfigured` 或 `unknown`。检查只向已配置的服务地址发送
对应 API key，不使用 URL query 传递秘钥。
