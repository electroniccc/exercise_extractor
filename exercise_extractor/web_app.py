"""Optional local web workspace for exporting extracted documents as Markdown.

Run with ``python -m exercise_extractor.web_app``. The server binds to loopback.
"""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool

from .api import extract_exercise
from .web_export import build_collection_markdown

app = FastAPI(title="Exercise Extractor", docs_url=None, redoc_url=None)
_ALLOWED_IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
_MAX_FILES = 20
_MAX_TOTAL_BYTES = 256 * 1024 * 1024


def _oss_options() -> dict[str, object]:
    endpoint = os.environ.get("EXERCISE_EXTRACTOR_OSS_ENDPOINT")
    access_key = os.environ.get("EXERCISE_EXTRACTOR_OSS_ACCESS_KEY")
    secret_key = os.environ.get("EXERCISE_EXTRACTOR_OSS_SECRET_KEY")
    bucket = os.environ.get("EXERCISE_EXTRACTOR_OSS_BUCKET")
    if not all((endpoint, access_key, secret_key, bucket)):
        return {}
    return {
        "oss_endpoint": endpoint,
        "oss_access_key": access_key,
        "oss_secret_key": secret_key,
        "oss_bucket": bucket,
        "oss_region": os.environ.get("EXERCISE_EXTRACTOR_OSS_REGION"),
        "oss_prefix": os.environ.get("EXERCISE_EXTRACTOR_OSS_PREFIX", ""),
        "oss_use_ssl": os.environ.get("EXERCISE_EXTRACTOR_OSS_USE_SSL", "false").lower() == "true",
        "oss_public_base_url": os.environ.get("EXERCISE_EXTRACTOR_OSS_PUBLIC_BASE_URL"),
    }


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(value).stem).strip("._-")
    return cleaned or "exercise-collection"


def _run_extraction(paths: list[str], name: str, doc_type: str) -> list[dict]:
    ocr_options = {
        key: os.environ[env]
        for key, env in {
            "vl_rec_server_url": "EXERCISE_EXTRACTOR_VL_REC_SERVER_URL",
            "vl_rec_api_model_name": "EXERCISE_EXTRACTOR_VL_REC_API_MODEL_NAME",
            "ocr_engine": "EXERCISE_EXTRACTOR_OCR_ENGINE",
            "ocr_device": "EXERCISE_EXTRACTOR_OCR_DEVICE",
        }.items()
        if os.environ.get(env)
    }
    return list(extract_exercise(
        paths,
        doc_type=doc_type,
        document_name=name,
        ocr_cache=os.environ.get("EXERCISE_EXTRACTOR_OCR_CACHE", ".ocr_cache"),
        **ocr_options,
        **_oss_options(),
    ))


@app.get("/")
async def home() -> FileResponse:
    return FileResponse(Path(__file__).with_name("web") / "index.html", media_type="text/html")


@app.post("/api/export-markdown")
async def export_markdown(
    files: Annotated[list[UploadFile], File()],
    doc_type: Annotated[str, Form()] = "textbook",
) -> Response:
    if doc_type not in {"textbook", "exercise_book", "exampaper"}:
        raise HTTPException(status_code=422, detail="Choose a supported document type.")
    if not files or len(files) > _MAX_FILES:
        raise HTTPException(status_code=413, detail=f"Upload between 1 and {_MAX_FILES} files.")
    suffixes = [Path(upload.filename or "").suffix.lower() for upload in files]
    has_pdf = ".pdf" in suffixes
    if has_pdf and (len(files) != 1 or suffixes[0] != ".pdf"):
        raise HTTPException(status_code=415, detail="Upload one PDF or a group of images, not both.")
    if not has_pdf and any(suffix not in _ALLOWED_IMAGES for suffix in suffixes):
        raise HTTPException(status_code=415, detail="Upload a PDF or supported image files.")

    document_name = Path(files[0].filename or "Exercise collection").stem
    try:
        with tempfile.TemporaryDirectory(prefix="exercise-extractor-web-") as directory:
            paths: list[str] = []
            total_bytes = 0
            for index, upload in enumerate(files):
                data = await upload.read(_MAX_TOTAL_BYTES - total_bytes + 1)
                total_bytes += len(data)
                if total_bytes > _MAX_TOTAL_BYTES:
                    raise HTTPException(status_code=413, detail="The total upload size exceeds 256 MiB.")
                path = Path(directory) / f"source-{index}{suffixes[index]}"
                path.write_bytes(data)
                paths.append(str(path))
                await upload.close()
            sections = await run_in_threadpool(_run_extraction, paths, document_name, doc_type)
        if not any(section.get("exercises") for section in sections):
            raise HTTPException(
                status_code=422,
                detail="No exercises found. Check the document type and uploaded content.",
            )
        markdown = await run_in_threadpool(build_collection_markdown, sections, document_name)
    except HTTPException:
        raise
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail="Document extraction failed.") from exc

    filename = _safe_name(document_name) + ".md"
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("EXERCISE_EXTRACTOR_WEB_PORT", "8765")))


if __name__ == "__main__":
    main()
