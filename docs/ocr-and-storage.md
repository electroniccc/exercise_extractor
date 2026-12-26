# OCR、缓存与图片存储

[文档索引](README.md) · [开发约定](../AGENTS.md)

- **缓存体系**：PDF 使用 SHA-256 的前 32 位十六进制字符作为 hash，OCR 结果存放于 `.ocr_cache/exercise_extractor/{hash}/markdown/page_N/`。相同 hash 的并发请求通过 `{hash}/.ocr.lock` 串行生产，并在拿到锁后重新检查缺页；每页先把 `page.md`、`page.json` 和随页图片写到同文件系统临时目录，确认 Markdown 非空且 JSON 可解析后写入 `READY`，再原子发布整个 `page_N`。读取端只接受同时包含非空 `page.md`、`page.json` 和 `READY` 的页面；不兼容缺少 `READY` 的旧缓存，这类页面会重新 OCR。失败信息单独记录在 `markdown/.failures/page_N.txt`，不会创建可被误读的半成品页面目录。`--hash` 参数只打印 hash 不跑流程。

- **OCR 批大小**：PaddleOCR-VL genai 客户端默认 batch_size=8192（整批页面合成一批，`_doc_vlm_genai_collect_responses` 等整批完成才输出，导致结果到最后才一次性落盘）；`create_ocr_pipeline` 会把 `vl_rec_model.batch_sampler.batch_size` 强制改为 8，配合并发 8 实现按 8 个一批实时输出。

- **批量 OCR 缺页兜底**：批量 `predict_iter` 正常返回但结果数少于请求页数时（静默截断，不抛异常），批量循环结束后按页面是否带完整 `READY` 缓存逐个补齐缺失页；仍失败的单页记录到 `.failures`，不静默丢失。

- **OCR 后端**：默认且推荐 `vllm-server`（`vl_rec_backend="vllm-server"`，引擎模型 `PaddleOCR-VL-1.6-0.9B`）。llama.cpp + GGUF（`PaddleOCR-VL-1.6-GGUF`）曾因 GGUF 参数/并行数与客户端不匹配出现偶发 FAILED 页，已弃用；`start_llamacpp.sh` 仅作历史参考。FAILED 重试与批量缺页兜底仍保留，防任何后端偶发失败。

- **OSS/MinIO 图片上传**：`extract_exercise` 传 `oss_endpoint/oss_access_key/oss_secret_key/oss_bucket`（四个必填）即启用：提取完成前把 `<img src="本地路径">` 的图片上传到 OSS，src 替换为公开 URL（优先 `oss_public_base_url`，否则 `http(s)://endpoint/bucket/对象键`）；对象键 = `oss_prefix` + 相对 markdown 缓存根路径（`page_N/imgs/x.jpg`，避免跨页同名覆盖）。同一图片只上传一次（按本地路径缓存 URL）。流式与整树两条管线都生效；缺任一项必填配置则完全不碰网络。**桶必须公开读**（默认 URL 直接拼 endpoint/bucket），否则匿名 GET 403、图片无法加载——`start_minio.sh` 建桶后自动设 `anonymous download`；私有桶/真实 OSS 请用 `oss_public_base_url` 指向公开网关或 CDN。

## OSS 联调（本地 MinIO）

```bash
bash start_minio.sh   # 起 MinIO：http://127.0.0.1:9000，minioadmin/minioadmin，桶 exercises

python -m exercise_extractor --input xxx.pdf --output output --doc_type exampaper \
  --oss-endpoint 127.0.0.1:9000 \
  --oss-access-key minioadmin --oss-secret-key minioadmin \
  --oss-bucket exercises --oss-prefix papers
```

API 等价写法：`extract_exercise(..., oss_endpoint="127.0.0.1:9000",
oss_access_key=..., oss_secret_key=..., oss_bucket="exercises",
oss_prefix="papers")`。
