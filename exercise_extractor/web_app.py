"""Local FastAPI workspace for extracting and downloading exercise collections."""

from __future__ import annotations

import asyncio
import copy
import errno
import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
import zipfile
from concurrent.futures import CancelledError
from pathlib import Path, PurePosixPath
from threading import Event
from typing import Annotated, Any, AsyncGenerator, Callable, Iterator
from urllib.parse import unquote, urlsplit

import anyio
import httpx
import pymupdf
from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from filelock import FileLock, Timeout
from pydantic import BaseModel, StrictInt, StrictStr
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from .api import _extraction_cancel_check, _prepare_source, extract_exercise, reparse_exercises
from .ocr_cache import page_cache_is_ready
from .ocr_defaults import default_model_dir
from .utils import compute_file_hash
from .web_settings import (
    DEFAULT_LOCAL_OCR_DEVICE,
    DEFAULT_LOCAL_OCR_ENGINE,
    SettingsError,
    get_settings,
    public_settings,
    update_settings,
    valid_http_url,
    valid_oss_endpoint,
)
from .web_export import _validate_durable_images, build_collection_markdown, match_collection_answers

app = FastAPI(title="Exercise Extractor", docs_url=None, redoc_url=None)
_DIST_ASSETS = Path(__file__).with_name("web") / "dist" / "assets"
if _DIST_ASSETS.is_dir():
    app.mount("/assets", StaticFiles(directory=_DIST_ASSETS), name="web-assets")
_ALLOWED_IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
_MAX_FILES = 20
_MAX_TOTAL_BYTES = 256 * 1024 * 1024
_MAX_EDIT_BYTES = 16 * 1024 * 1024
_NO_EXERCISES = (
    "未识别到带题号的习题。请确认页面包含清晰可读的题号，"
    "所选资料类型与原文一致，并检查正文 OCR 服务状态。"
)
_IMG_TAG_RE = re.compile(r'''(<img\b[^>]*?\s+src\s*=\s*)(["'])(.*?)\2''', re.I)
_MD_IMAGE_RE = re.compile(r'(!\[[^]\r\n]*\]\()(<?)([^\s)>]+)(>?)(?=\s|\))')


class SectionEdit(BaseModel):
    index: StrictInt
    markdown: StrictStr


class ResultEdits(BaseModel):
    revision: StrictStr
    sections: list[SectionEdit]


def _oss_options(settings: dict[str, Any] | None = None) -> dict[str, object]:
    values = settings if settings is not None else get_settings()
    required = {key: values.get(key) for key in (
        "oss_endpoint", "oss_access_key", "oss_secret_key", "oss_bucket",
    )}
    if not valid_oss_endpoint(required["oss_endpoint"]) or not all(required.values()):
        return {}
    return {
        "oss_endpoint": required["oss_endpoint"],
        "oss_access_key": required["oss_access_key"],
        "oss_secret_key": required["oss_secret_key"],
        "oss_bucket": required["oss_bucket"],
        "oss_region": values.get("oss_region"),
        "oss_prefix": values.get("oss_prefix", ""),
        "oss_use_ssl": bool(values.get("oss_use_ssl")),
        "oss_public_base_url": (
            values.get("oss_public_base_url")
            if valid_http_url(values.get("oss_public_base_url"))
            else None
        ),
    }


def _oss_available(settings: dict[str, Any] | None = None) -> bool:
    return bool(_oss_options(settings))


def _results_root() -> Path:
    return Path(os.environ.get("EXERCISE_EXTRACTOR_WEB_RESULTS_DIR", ".exercise_extractor_web_results")).expanduser().resolve()


def _cache_root(cache_dir: str, file_hash: str) -> Path:
    return (Path(cache_dir).resolve() / "exercise_extractor" / file_hash / "markdown").resolve()


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(value).stem).strip("._-")
    return cleaned or "exercise-collection"


def _iter_extraction(
    paths: list[str], name: str, doc_type: str,
    settings: dict[str, Any] | None = None,
    *,
    check_cancelled: Callable[[], None] | None = None,
) -> tuple[Iterator[dict], Path]:
    """Extract from original PDF/image paths using one frozen settings snapshot."""
    values = settings if settings is not None else get_settings()
    cache_dir = os.environ.get("EXERCISE_EXTRACTOR_OCR_CACHE", ".ocr_cache")
    prepared_source, _, _ = _prepare_source(paths, cache_dir)
    file_hash = compute_file_hash(prepared_source)
    model_dir = Path(values.get("model_dir") or default_model_dir()).expanduser()
    ocr_url = values.get("vl_rec_server_url", "")
    toc_url = values.get("toc_api_base_url", "")
    ocr_url_valid = valid_http_url(ocr_url)
    toc_url_valid = valid_http_url(toc_url)
    options = {
        "model_dir": str(model_dir),
        "ocr_engine": values.get("ocr_engine") or DEFAULT_LOCAL_OCR_ENGINE,
        "ocr_device": values.get("ocr_device") or DEFAULT_LOCAL_OCR_DEVICE,
        "vl_rec_server_url": ocr_url if ocr_url_valid else "",
        "vl_rec_api_model_name": values.get("vl_rec_api_model_name") or "",
        "vl_rec_max_concurrency": values.get("vl_rec_max_concurrency", 4),
        # Blank endpoint/key values are explicit: adapters must not fall back to
        # credentials from process environment for this request.
        "vl_rec_api_key": values.get("vl_rec_api_key", "") if ocr_url_valid else "",
        "toc_api_base_url": toc_url if toc_url_valid else "",
        "toc_vllm_name": values.get("toc_vllm_name") or "",
        "toc_api_key": values.get("toc_api_key", "") if toc_url_valid else "",
        "toc_ocr_engine": values.get("toc_ocr_engine") or DEFAULT_LOCAL_OCR_ENGINE,
        "toc_ocr_device": values.get("toc_ocr_device") or DEFAULT_LOCAL_OCR_DEVICE,
    }
    # Keep original image paths so extract_exercise can preserve image input
    # semantics; prepared_source is used only for the exact OCR cache hash.
    if check_cancelled is not None:
        check_cancelled()
    token = _extraction_cancel_check.set(check_cancelled)
    try:
        sections = extract_exercise(
            paths,
            doc_type=doc_type,
            document_name=name,
            ocr_cache=cache_dir,
            **options,
        )
    finally:
        _extraction_cancel_check.reset(token)
    return sections, _cache_root(cache_dir, file_hash)


def _run_extraction(
    paths: list[str], name: str, doc_type: str, settings: dict[str, Any] | None = None,
) -> tuple[list[dict], Path]:
    sections, cache_root = _iter_extraction(paths, name, doc_type, settings)
    return list(sections), cache_root


def _local_image(src: str, cache_root: Path) -> Path | None:
    parsed = urlsplit(src)
    if parsed.scheme or parsed.netloc:
        return None
    raw_candidate = Path(unquote(src))
    candidate = raw_candidate.resolve()
    try:
        relative = candidate.relative_to(cache_root)
    except ValueError:
        return None
    if len(relative.parts) != 3 or not relative.parts[0].startswith("page_") or relative.parts[1] != "imgs":
        return None
    if candidate.suffix.lower() not in _ALLOWED_IMAGES:
        return None
    page_dir = cache_root / relative.parts[0]
    page_num = relative.parts[0].removeprefix("page_")
    if (not page_num.isdigit() or raw_candidate.is_symlink() or page_dir.is_symlink() or
            not page_cache_is_ready(str(cache_root), int(page_num)) or not candidate.is_file()):
        return None
    try:
        json.loads((page_dir / "page.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if candidate.stat().st_size <= 0:
        return None
    return candidate


def _prepare_images(
    sections: list[dict[str, Any]], cache_root: Path, result_dir: Path,
    copied: dict[str, str] | None = None,
    *,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, str]:
    """Copy only current-input READY cache assets and rewrite refs to ZIP-safe paths."""
    image_dir = result_dir / "images"
    copied = {} if copied is None else copied

    def rewrite(src: str) -> str:
        if src in copied:
            return copied[src]
        if urlsplit(src).scheme in {"http", "https"}:
            return src
        if check_cancelled is not None:
            check_cancelled()
        local = _local_image(src, cache_root)
        if local is None:
            raise ValueError("An extracted local image was outside this request's ready OCR cache.")
        digest = hashlib.sha256(str(local).encode("utf-8")).hexdigest()[:16]
        suffix = local.suffix.lower() or ".img"
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", local.name).strip("._-") or f"figure{suffix}"
        filename = f"{digest}_{safe_name}"
        page_relative = local.parent.parent.name
        destination = image_dir / page_relative / filename
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, destination)
        relative = f"images/{page_relative}/{filename}"
        copied[src] = relative
        return relative

    _visit_image_refs(sections, rewrite)
    return copied


def _upload_oss(
    images: dict[str, str], result_dir: Path, run_id: str, settings: dict[str, Any] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, str]:
    options = _oss_options(settings)
    if not options:
        raise ValueError("OSS storage is not configured.")
    from .oss import OssConfig, _minio_client, _public_url

    cfg = OssConfig(
        endpoint=str(options["oss_endpoint"]), access_key=str(options["oss_access_key"]),
        secret_key=str(options["oss_secret_key"]), bucket=str(options["oss_bucket"]),
        region=options.get("oss_region"), prefix=str(options.get("oss_prefix") or ""),
        use_ssl=bool(options.get("oss_use_ssl")), public_base_url=options.get("oss_public_base_url"),
    )
    client = _minio_client(cfg)
    if not client.bucket_exists(cfg.bucket):
        if check_cancelled is not None:
            check_cancelled()
        client.make_bucket(cfg.bucket, location=cfg.region)
    urls: dict[str, str] = {}
    for relative in images.values():
        if check_cancelled is not None:
            check_cancelled()
        path = result_dir / relative
        key = "/".join(part for part in (cfg.prefix.strip("/"), "web-results", run_id, relative) if part)
        content_type = "image/jpeg" if path.suffix in {".jpg", ".jpeg"} else "image/png"
        client.fput_object(cfg.bucket, key, str(path), content_type=content_type)
        urls[relative] = _public_url(cfg, key)
    return urls


def _rewrite_image_refs(text: str, rewrite: Callable[[str], str]) -> str:
    text = _IMG_TAG_RE.sub(lambda m: f"{m[1]}{m[2]}{rewrite(m[3])}{m[2]}", text)
    return _MD_IMAGE_RE.sub(lambda m: f"{m[1]}{m[2]}{rewrite(m[3])}{m[4]}", text)


def _visit_image_refs(value: Any, rewrite: Callable[[str], str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str):
                value[key] = _rewrite_image_refs(item, rewrite)
            else:
                _visit_image_refs(item, rewrite)
    elif isinstance(value, list):
        for item in value:
            _visit_image_refs(item, rewrite)


def _write_collection(archive: zipfile.ZipFile, sections: list[dict], document_name: str) -> bytes:
    markdown = build_collection_markdown(sections, document_name, match_answers_enabled=False)
    section_data = (json.dumps(sections, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    archive.writestr("collection.md", markdown)
    archive.writestr("collection.json", section_data)
    return section_data


def _result_payload(run_id: str, section_data: bytes, metadata: dict) -> dict[str, Any]:
    base = f"/api/results/{run_id}/"
    sections = json.loads(section_data)
    urls = metadata.get("image_urls", {})
    _preview_image_refs(sections, base, urls)
    return {
        "sections": sections,
        "revision": hashlib.sha256(section_data).hexdigest(),
        "image_base_url": base,
        "download_url": base + "download",
        "storage": "oss" if metadata.get("use_oss") else "local",
    }


def _preview_image_refs(sections: list[dict], base: str, urls: dict[str, str]) -> None:
    _visit_image_refs(sections, lambda src: urls.get(src, base + src) if src.startswith("images/") else src)


def _finalize_extraction(
    result_dir: Path, sections: list[dict], copied: dict[str, str],
    document_name: str, doc_type: str, use_oss: bool, settings: dict[str, Any],
    *,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    check = check_cancelled or (lambda: None)
    check()
    if not any(section.get("exercises") for section in sections):
        raise HTTPException(status_code=422, detail=_NO_EXERCISES)
    run_id = result_dir.name
    with tempfile.TemporaryDirectory(dir=result_dir) as staged:
        archive_path = Path(staged) / "collection.zip"
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            section_data = _write_collection(archive, sections, document_name)
            archive.writestr("images/", "")
            for relative in sorted(set(copied.values())):
                check()
                archive.write(result_dir / relative, relative)
        check()
        try:
            urls = _upload_oss(copied, result_dir, run_id, settings, check_cancelled) if use_oss else {}
        except CancelledError:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail="习题配图上传 OSS 失败。请检查 OSS 地址、桶名、密钥和写入权限，或关闭「上传图片到 OSS」后重试。",
            ) from exc
        metadata = {"doc_type": doc_type, "document_name": document_name, "use_oss": use_oss, "image_urls": urls}
        (result_dir / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        payload = _result_payload(run_id, section_data, metadata)
        check()
        os.replace(archive_path, result_dir / "collection.zip")
    return payload


def _collection_path(run_id: str) -> Path:
    path = _results_root() / run_id / "collection.zip"
    if not re.fullmatch(r"[0-9a-f]{32}", run_id) or not path.is_file():
        raise HTTPException(status_code=404, detail="服务器上找不到这次提取结果，请重新提取。")
    return path


def _collection_metadata(path: Path) -> dict:
    sidecar = path.with_name("metadata.json")
    return json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.is_file() else {}


@app.get("/")
async def home() -> Response:
    dist_index = Path(__file__).with_name("web") / "dist" / "index.html"
    if dist_index.is_file():
        return FileResponse(dist_index, media_type="text/html")
    return Response(
        "Web UI is not built. Run npm install and npm run build in frontend/.",
        status_code=503, media_type="text/plain; charset=utf-8",
    )


@app.get("/api/config")
def get_config() -> dict[str, bool]:
    try:
        return {"oss_available": _oss_available(get_settings())}
    except SettingsError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/settings")
def read_web_settings() -> dict[str, Any]:
    try:
        return public_settings(get_settings())
    except SettingsError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.put("/api/settings")
def write_web_settings(payload: Any = Body(...)) -> dict[str, Any]:
    try:
        values = update_settings(payload)
    except SettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return public_settings(values)


@app.get("/api/ocr-status")
async def ocr_status() -> dict[str, Any]:
    try:
        values = get_settings()
    except SettingsError:
        unknown = {"state": "unknown", "detail": "无法读取 OCR 服务设置。"}
        return {"toc": unknown, "page": unknown}
    from .web_health import check_ocr_status

    try:
        status = await check_ocr_status(values)
    except Exception:  # noqa: BLE001
        unknown = {"state": "unknown", "detail": "无法检查 OCR 服务状态。"}
        return {"toc": unknown, "page": unknown}
    allowed = {"online", "offline", "unconfigured", "unknown"}
    result: dict[str, Any] = {}
    for key in ("toc", "page"):
        entry = status.get(key) if isinstance(status, dict) else None
        state = entry.get("state") if isinstance(entry, dict) else None
        detail = entry.get("detail") if isinstance(entry, dict) else None
        if state not in allowed:
            state = "unknown"
        safe_detail = detail if isinstance(detail, str) else "无法检查 OCR 服务状态。"
        for secret in (values.get("toc_api_key"), values.get("vl_rec_api_key")):
            if isinstance(secret, str) and secret:
                safe_detail = safe_detail.replace(secret, "[hidden]")
        result[key] = {"state": state, "detail": safe_detail}
    return result


async def _stage_upload(
    files: list[UploadFile], doc_type: str, use_oss: bool,
) -> tuple[tempfile.TemporaryDirectory, list[str], str, dict[str, Any]]:
    try:
        settings = get_settings()
    except SettingsError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if doc_type not in {"textbook", "exercise_book", "exampaper"}:
        raise HTTPException(status_code=422, detail="资料类型无效。请选择教材习题、习题集或试卷。")
    if use_oss and not _oss_available(settings):
        raise HTTPException(status_code=422, detail="OSS 配置不完整。请填写服务地址、访问密钥和桶名，或关闭「上传图片到 OSS」。")
    if not files or len(files) > _MAX_FILES:
        raise HTTPException(status_code=413, detail=f"收到 {len(files)} 个文件。请上传 1 个 PDF 或 1 至 {_MAX_FILES} 张图片。")
    suffixes = [Path(upload.filename or "").suffix.lower() for upload in files]
    has_pdf = ".pdf" in suffixes
    if has_pdf and (len(files) != 1 or suffixes[0] != ".pdf"):
        raise HTTPException(status_code=415, detail="每次只支持一个 PDF 或一组图片。请将多个 PDF 或混合文件分开上传。")
    if not has_pdf and any(suffix not in _ALLOWED_IMAGES for suffix in suffixes):
        raise HTTPException(status_code=415, detail="文件格式不支持。请上传 PDF、PNG、JPG、WebP、BMP 或 TIFF。")

    directory = tempfile.TemporaryDirectory(prefix="exercise-extractor-web-")
    paths: list[str] = []
    total_bytes = 0
    try:
        for index, upload in enumerate(files):
            path = Path(directory.name) / f"source-{index}{suffixes[index]}"
            bytes_before_file = total_bytes
            with path.open("wb") as target:
                while data := await upload.read(min(1024 * 1024, _MAX_TOTAL_BYTES - total_bytes + 1)):
                    total_bytes += len(data)
                    if total_bytes > _MAX_TOTAL_BYTES:
                        raise HTTPException(status_code=413, detail="上传文件总大小超过 256 MiB。请压缩文件或分批上传。")
                    target.write(data)
            if total_bytes == bytes_before_file:
                raise HTTPException(status_code=422, detail=f"第 {index + 1} 个文件为空。请重新选择该文件。")
            paths.append(str(path))
            await upload.close()
    except OSError as exc:
        directory.cleanup()
        raise HTTPException(status_code=500, detail="服务器无法暂存上传文件。请检查磁盘空间和临时目录写入权限。") from exc
    except BaseException:
        directory.cleanup()
        raise
    return directory, paths, Path(files[0].filename or "Exercise collection").stem, settings


@app.post("/api/extract")
async def extract(
    files: Annotated[list[UploadFile], File()],
    doc_type: Annotated[str, Form()] = "textbook",
    use_oss: Annotated[bool, Form()] = False,
) -> dict[str, Any]:
    directory, paths, document_name, settings = await _stage_upload(files, doc_type, use_oss)
    result_dir = _results_root() / uuid.uuid4().hex
    try:
        with directory:
            sections, cache_root = await run_in_threadpool(_run_extraction, paths, document_name, doc_type, settings)
        if not any(section.get("exercises") for section in sections):
            raise HTTPException(status_code=422, detail="No exercises found. Check the document type and uploaded content.")
        result_dir.mkdir(parents=True, exist_ok=False)
        local_sections = match_collection_answers(copy.deepcopy(sections))
        copied = _prepare_images(local_sections, cache_root, result_dir)
        return await run_in_threadpool(
            _finalize_extraction, result_dir, local_sections, copied, document_name, doc_type, use_oss, settings,
        )
    except HTTPException:
        shutil.rmtree(result_dir, ignore_errors=True)
        raise
    except (TypeError, ValueError):
        shutil.rmtree(result_dir, ignore_errors=True)
        raise HTTPException(status_code=422, detail="Extraction settings or source data are invalid.") from None
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(result_dir, ignore_errors=True)
        raise HTTPException(status_code=502, detail="Document extraction failed.") from exc


def _stream_error_detail(exc: Exception, stage: str, hint: str, *, reading_document: bool) -> str:
    """Describe known failures using fixed text, without forwarding exception bodies."""
    if reading_document and isinstance(exc, pymupdf.FileDataError):
        return f"{stage}失败：无法读取 PDF 或图片。请确认文件可以打开，并尝试重新导出后再上传。"
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return f"{stage}失败：服务器磁盘空间不足。请释放空间后重试。"
    if isinstance(exc, PermissionError):
        return f"{stage}失败：服务器没有文件访问权限。请检查服务运行用户的目录权限。"
    if reading_document:
        # The OCR SDK may wrap HTTPX errors in a higher-level connection error.
        cause: BaseException | None = exc
        seen: set[int] = set()
        while cause is not None and id(cause) not in seen:
            seen.add(id(cause))
            if isinstance(cause, Timeout):
                return f"{stage}失败：等待 OCR 缓存锁超时。请等同一文档的其他提取任务结束后重试。"
            if isinstance(cause, (httpx.TimeoutException, TimeoutError)):
                return f"{stage}失败：OCR 服务请求超时。{hint}"
            if isinstance(cause, (httpx.NetworkError, ConnectionError)):
                return f"{stage}失败：无法连接 OCR 服务。{hint}"
            if isinstance(cause, httpx.HTTPStatusError):
                status = cause.response.status_code
                reason = "OCR 服务鉴权失败" if status in {401, 403} else "OCR 服务返回错误"
                return f"{stage}失败：{reason}（HTTP {status}）。{hint}"
            if isinstance(cause, ImportError):
                return f"{stage}失败：服务器缺少 OCR 依赖。请在项目环境中检查 [extraction] 依赖和目录识别组件是否已安装。"
            cause = cause.__cause__
    return f"{stage}失败。{hint}"


class _ExtractionStream(StreamingResponse):
    def __init__(self, events: AsyncGenerator[str, None], on_close: Callable[[], None]) -> None:
        super().__init__(
            events, media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self.events = events
        self.on_close = on_close

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Watch for disconnects even while OCR is busy and no frames are being sent.
        try:
            async with anyio.create_task_group() as tasks:
                async def watch_disconnect() -> None:
                    await self.listen_for_disconnect(receive)
                    tasks.cancel_scope.cancel()

                tasks.start_soon(watch_disconnect)
                try:
                    await self.stream_response(send)
                except OSError:
                    pass  # Sending to a closed ASGI connection.
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            self.on_close()
            with anyio.CancelScope(shield=True):
                await self.events.aclose()


@app.post("/api/extract/stream")
async def extract_stream(
    files: Annotated[list[UploadFile], File()],
    doc_type: Annotated[str, Form()] = "textbook",
    use_oss: Annotated[bool, Form()] = False,
) -> StreamingResponse:
    directory, paths, document_name, settings = await _stage_upload(files, doc_type, use_oss)
    result_dir = _results_root() / uuid.uuid4().hex
    image_base = f"/api/results/{result_dir.name}/"
    sender, receiver = anyio.create_memory_object_stream()
    cancelled = Event()
    worker: asyncio.Task | None = None

    def check_cancelled() -> None:
        if cancelled.is_set():
            raise CancelledError()

    def close_stream() -> None:
        cancelled.set()
        receiver.close()
        if worker is None:
            directory.cleanup()

    def send_event(event: str, payload: dict) -> None:
        check_cancelled()
        frame = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        anyio.from_thread.run(sender.send, frame)

    def produce() -> None:
        completed = False
        stage = "准备提取目录"
        hint = "请检查服务器结果目录的写入权限和磁盘空间。"
        ocr_hint = (
            "请在「OCR 与 OSS 设置」中检查正文 OCR 的服务地址、模型名称和密钥。"
            if doc_type == "exampaper" else
            "请在「OCR 与 OSS 设置」中检查目录 OCR 和正文 OCR 的服务地址、模型名称和密钥。"
        )
        try:
            try:
                with directory:
                    check_cancelled()
                    result_dir.mkdir(parents=True, exist_ok=False)
                    stage, hint = "读取上传文件", "请确认 PDF 或图片可以正常打开。"
                    sections, cache_root = _iter_extraction(
                        paths, document_name, doc_type, settings, check_cancelled=check_cancelled,
                    )
                    stage, hint = "识别文档与切分习题", ocr_hint
                    local_sections = []
                    copied: dict[str, str] = {}
                    try:
                        for section in sections:
                            check_cancelled()
                            stage, hint = "整理习题配图", "请检查 OCR 缓存中的配图是否齐全，或重新提取。"
                            local = copy.deepcopy(section)
                            _prepare_images(
                                [local], cache_root, result_dir, copied, check_cancelled=check_cancelled,
                            )
                            local_sections.append(local)
                            preview = copy.deepcopy(local)
                            _preview_image_refs([preview], image_base, {})
                            send_event("section", {"section": preview, "image_base_url": image_base})
                            check_cancelled()
                            stage, hint = "识别文档与切分习题", ocr_hint
                    finally:
                        close = getattr(sections, "close", None)
                        if close is not None:
                            close()
                stage, hint = "匹配答案", "请检查原文题号和答案编号是否对应。"
                check_cancelled()
                local_sections = match_collection_answers(local_sections)
                stage, hint = "生成 ZIP", "请检查服务器结果目录的写入权限和磁盘空间。"
                result = _finalize_extraction(
                    result_dir, local_sections, copied, document_name, doc_type, use_oss, settings,
                    check_cancelled=check_cancelled,
                )
                send_event("complete", result)
                completed = True
            except HTTPException as exc:
                send_event("error", {"detail": exc.detail})
            except (CancelledError, anyio.BrokenResourceError, anyio.ClosedResourceError):
                raise
            except Exception as exc:  # noqa: BLE001
                reading_document = stage in {"读取上传文件", "识别文档与切分习题"}
                detail = _stream_error_detail(exc, stage, hint, reading_document=reading_document)
                send_event("error", {"detail": detail})
        except (CancelledError, anyio.BrokenResourceError, anyio.ClosedResourceError):
            pass  # The client disconnected.
        finally:
            if not completed:
                shutil.rmtree(result_dir, ignore_errors=True)
            anyio.from_thread.run_sync(sender.close)

    async def events():
        nonlocal worker
        worker = asyncio.create_task(run_in_threadpool(produce))
        try:
            yield ": connected\n\n"
            while True:
                with anyio.move_on_after(15) as heartbeat:
                    try:
                        frame = await receiver.receive()
                    except anyio.EndOfStream:
                        break
                yield ": keep-alive\n\n" if heartbeat.cancel_called else frame
        finally:
            close_stream()
        await worker

    return _ExtractionStream(events(), close_stream)


@app.get("/api/results/{run_id}")
def read_result(run_id: str) -> Response:
    path = _collection_path(run_id)
    with zipfile.ZipFile(path) as archive:
        section_data = archive.read("collection.json")
    return JSONResponse(_result_payload(run_id, section_data, _collection_metadata(path)), headers={"Cache-Control": "no-store"})


@app.put("/api/results/{run_id}")
def save_result(run_id: str, edits: ResultEdits) -> dict[str, Any]:
    path = _collection_path(run_id)
    if not edits.sections or sum(len(edit.markdown.encode("utf-8")) for edit in edits.sections) > _MAX_EDIT_BYTES:
        raise HTTPException(status_code=422, detail="请提交至少一个章节，Markdown 合计不能超过 16 MiB。")

    metadata = _collection_metadata(path)
    base = f"/api/results/{run_id}/"
    relative_urls = {url: relative for relative, url in metadata.get("image_urls", {}).items()}
    try:
        with FileLock(str(path.with_suffix(".lock")), timeout=10), tempfile.TemporaryDirectory(dir=path.parent) as staged:
            with zipfile.ZipFile(path) as previous:
                section_data = previous.read("collection.json")
                if hashlib.sha256(section_data).hexdigest() != edits.revision:
                    raise HTTPException(status_code=409, detail="提取结果已被其他操作更新，当前草稿尚未保存。")
                sections = json.loads(section_data)
                if (len({edit.index for edit in edits.sections}) != len(edits.sections)
                        or any(not 0 <= edit.index < len(sections) for edit in edits.sections)):
                    raise HTTPException(status_code=422, detail="提交的章节索引无效或重复。")

                images = {info.filename: info for info in previous.infolist() if info.filename.startswith("images/")}

                def portable_image(src: str) -> str:
                    relative = relative_urls.get(src, src.removeprefix(base)).removeprefix("./")
                    if relative.startswith("images/") and (relative not in images or images[relative].is_dir()):
                        raise ValueError("图片未包含在本次提取结果中")
                    _validate_durable_images(f"![]({relative})")
                    return relative

                for edit in edits.sections:
                    try:
                        markdown = _rewrite_image_refs(edit.markdown, portable_image)
                    except ValueError as exc:
                        raise HTTPException(
                            status_code=422,
                            detail=f"第 {edit.index + 1} 节的图片链接无效。请使用本次提取的图片或公开可长期访问的 HTTP(S) 图片链接。",
                        ) from exc
                    section = sections[edit.index]
                    doc_type = metadata.get("doc_type", "textbook")
                    updated = reparse_exercises(section, markdown, doc_type=doc_type)
                    if not updated.get("answer_sections" if section.get("is_answers") else "exercises"):
                        raise HTTPException(status_code=422, detail=f"第 {edit.index + 1} 节没有可识别的题号或答案。")
                    sections[edit.index] = updated

                document_name = metadata.get("document_name")
                if not document_name:
                    document_name = previous.read("collection.md").decode("utf-8").partition("\n")[0].removeprefix("# ")
                temporary_path = Path(staged) / path.name
                with zipfile.ZipFile(temporary_path, "w", compression=zipfile.ZIP_DEFLATED) as updated_archive:
                    section_data = _write_collection(updated_archive, sections, document_name)
                    for info in images.values():
                        with previous.open(info) as source, updated_archive.open(copy.copy(info), "w") as target:
                            shutil.copyfileobj(source, target)
            os.replace(temporary_path, path)
    except Timeout as exc:
        raise HTTPException(status_code=409, detail="另一项校对正在保存，请稍后重试。") from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="无法重新切分校对稿。请检查 Markdown 的题号和章节结构。") from exc
    return _result_payload(run_id, section_data, metadata)


@app.get("/api/results/{run_id}/download")
def download_result(run_id: str) -> StreamingResponse:
    # Pin a single archive generation even when a save replaces the path.
    stream = _collection_path(run_id).open("rb")
    return StreamingResponse(
        iter(lambda: stream.read(1024 * 1024), b""),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="exercise-collection.zip"',
            "Content-Length": str(os.fstat(stream.fileno()).st_size),
            "Cache-Control": "no-store",
        },
        background=BackgroundTask(stream.close),
    )


@app.get("/api/results/{run_id}/{asset_path:path}")
async def result_asset(run_id: str, asset_path: str) -> FileResponse:
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise HTTPException(status_code=404, detail="Result not found.")
    relative = PurePosixPath(unquote(asset_path))
    root = (_results_root() / run_id).resolve()
    target = (root / Path(*relative.parts)).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Asset not found.") from exc
    if not target.is_file() or target.suffix.lower() not in _ALLOWED_IMAGES:
        raise HTTPException(status_code=404, detail="Asset not found.")
    return FileResponse(target)


@app.post("/api/export-markdown")
async def export_markdown(
    files: Annotated[list[UploadFile], File()],
    doc_type: Annotated[str, Form()] = "textbook",
) -> Response:
    """Compatibility endpoint retained for clients of the original Markdown API."""
    result = await extract(files, doc_type, _oss_available())
    result_dir = _results_root() / Path(result["download_url"]).parts[-2]
    try:
        markdown = build_collection_markdown(
            result["sections"], Path(files[0].filename or "collection").stem,
            match_answers_enabled=False,
        )
        _validate_durable_images(markdown)
    except ValueError as exc:
        shutil.rmtree(result_dir, ignore_errors=True)
        raise HTTPException(
            status_code=422,
            detail="Markdown export with images requires configured public OSS image storage.",
        ) from exc
    return Response(content=markdown, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{_safe_name(Path(files[0].filename or "collection").stem)}.md"'})


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("EXERCISE_EXTRACTOR_WEB_PORT", "8765")))


if __name__ == "__main__":
    main()
