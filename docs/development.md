# 运行与测试

[文档索引](README.md) · [开发约定](../AGENTS.md)

## 运行方式

使用 [README 的 uv 安装命令](../README.md#安装)创建项目的 `.venv`。以下命令在 `source .venv/bin/activate` 后运行。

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
`--vl_model` 作为兼容参数保留。公式排版由提取后处理统一规范。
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
阅读视图和分栏预览会隐藏 HTML 注释，包括 OCR 页码标记。源码和导出保留原有注释。
右侧工具栏可切换阅读、源码和上下分栏视图。编辑器按源码换行显示行号，自动折行沿用同一个行号。上下分栏在上方编辑 Markdown，下方实时预览，两侧按滚动进度双向联动。点击「保存校对」会提交本页有改动的章节，服务端按文档类型重新切分，刷新阅读视图的题目列表和题数，并更新 ZIP。草稿在保存失败时留在当前页面，保存成功后即可下载。
同一章节切换视图时保留阅读位置。进入上下分栏时，编辑器跟随预览的当前滚动进度。
左侧工具栏汇总 OCR 服务状态，全部可用显示绿色，部分可用显示黄色，均不可用显示红色。悬停可查看各项服务详情。
「目录 OCR」只填写 LLM API 地址、模型名和密钥。Web 本地模型默认通过 ONNX Runtime 在 CPU 上运行。首次使用时，缺少的目录模型由 `toc_forge` 下载，缺少的正文版面模型由 PaddleX 下载。已有完整的本地模型会复用。

`GET /api/config` 返回 `{ "oss_available": boolean }`。`POST /api/extract`
使用 multipart 字段 `files`（可重复）、`doc_type` 和 `use_oss`，返回公共
`sections`、`revision`、`image_base_url`、`download_url` 与 `storage`。ZIP 包含
`collection.md`、`collection.json` 和 `images/`；图片只从本次输入 hash 对应的
READY OCR 页缓存复制。`POST /api/export-markdown` 保留为旧客户端兼容接口。

Web UI 使用 `POST /api/extract/stream` 上传同样的 multipart 字段，并读取 SSE。
`section` 事件携带 `section` 和 `image_base_url`，收到后即可在阅读视图中切换章节和查看配图。
`complete` 事件携带与 `/api/extract` 相同的最终结果，届时才开放编辑和下载。
流开始后的提取错误通过 `error` 事件返回 `detail`，未完成的结果不会生成可保存、可下载的归档。
Web UI 会提示失败环节和对应的检查项。上传校验会指出空文件、格式和大小限制。
请求失败会显示 HTTP 状态及可用的错误详情，流式提取会提示文档识别、配图、OSS 上传或打包等环节的失败。
这些提示使用预设文案，不直接展示 OCR 服务响应正文、异常消息或密钥。
两次事件之间长时间无输出时会发送 SSE 心跳。预览出现的时机由各文档类型的提取迭代器决定，试卷仍先整卷 OCR。
上传和流式预览期间可点击左侧工具栏的「终止提取」。浏览器关闭当前请求并保留所选文件。
服务器收到断开信号后停止后续 OCR 和归档。正在执行的目录识别或 OCR 批次会等待同步调用返回。
本次未完成的预览和归档会清理，已发布的 OCR 页可以在重新提取时复用。

`GET /api/results/{run_id}` 返回服务器当前保存的结果。`PUT /api/results/{run_id}`
接收 `revision` 和 `sections`，每项包含从零开始的章节 `index` 及校对后的 `markdown`。
保存不调用 OCR 或模型，沿用题号对应的页码和 bbox，补出的题没有可靠定位时留空。
现有图片及 OSS 映射会沿用，ZIP 中的本地图片使用相对路径。整批改动和 ZIP 一同原子发布。
旧版本提交返回 HTTP 409，无法切分或图片路径无效返回 HTTP 422，原有结果保留。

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
