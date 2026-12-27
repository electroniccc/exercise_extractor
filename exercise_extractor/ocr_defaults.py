"""Shared defaults for the PaddleOCR-VL document parsing pipeline."""

import os
from pathlib import Path

OCR_PIPELINE_VERSION = "v1.8"
OCR_LAYOUT_MODEL_NAME = "PP-DocLayoutV4"
DEFAULT_VL_SERVER_URL = "http://127.0.0.1:8081/v1"
DEFAULT_VL_REC_BACKEND = "vllm-server"
DEFAULT_VL_REC_MAX_CONCURRENCY = 4
DEFAULT_VL_REC_API_MODEL_NAME = "PaddleOCR-VL-1.8-0.9B"


def default_model_dir() -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME")
    cache_root = Path(cache_home).expanduser() if cache_home else Path.home() / ".cache"
    return cache_root / "exercise_extractor" / "models"
