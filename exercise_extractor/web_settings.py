"""Private, persistent settings for the local web workspace."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SETTINGS_FILE_ENV = "EXERCISE_EXTRACTOR_WEB_SETTINGS_FILE"
DEFAULT_SETTINGS_FILE = ".exercise_extractor_web_settings.json"
DEFAULT_LOCAL_OCR_ENGINE = "onnxruntime"
DEFAULT_LOCAL_OCR_DEVICE = "cpu"

SECRET_FIELDS = frozenset({
    "vl_rec_api_key",
    "toc_api_key",
    "oss_access_key",
    "oss_secret_key",
})

STRING_FIELDS = frozenset({
    "model_dir",
    "ocr_engine",
    "ocr_device",
    "vl_rec_server_url",
    "vl_rec_api_model_name",
    "vl_rec_api_key",
    "toc_api_base_url",
    "toc_vllm_name",
    "toc_api_key",
    "toc_ocr_engine",
    "toc_ocr_device",
    "oss_endpoint",
    "oss_access_key",
    "oss_secret_key",
    "oss_bucket",
    "oss_region",
    "oss_prefix",
    "oss_public_base_url",
})
ALL_FIELDS = STRING_FIELDS | {"vl_rec_max_concurrency", "oss_use_ssl"}
PUBLIC_FIELDS = ALL_FIELDS - SECRET_FIELDS

ENV_FIELDS = {
    "model_dir": ("EXERCISE_EXTRACTOR_MODEL_DIR",),
    "ocr_engine": ("EXERCISE_EXTRACTOR_OCR_ENGINE",),
    "ocr_device": ("EXERCISE_EXTRACTOR_OCR_DEVICE",),
    "vl_rec_server_url": ("EXERCISE_EXTRACTOR_VL_REC_SERVER_URL",),
    "vl_rec_api_model_name": ("EXERCISE_EXTRACTOR_VL_REC_API_MODEL_NAME",),
    "vl_rec_api_key": ("EXERCISE_EXTRACTOR_VL_REC_API_KEY",),
    "vl_rec_max_concurrency": ("EXERCISE_EXTRACTOR_VL_REC_MAX_CONCURRENCY",),
    "toc_api_base_url": (
        "EXERCISE_EXTRACTOR_TOC_API_BASE_URL", "TOC_FORGE_API_BASE_URL",
        "ALIYUN_BASE_URL", "OPENAI_BASE_URL",
    ),
    "toc_vllm_name": ("EXERCISE_EXTRACTOR_TOC_VLLM_NAME", "TOC_FORGE_MODEL_NAME"),
    "toc_api_key": (
        "EXERCISE_EXTRACTOR_TOC_API_KEY", "TOC_FORGE_API_KEY",
        "ALIYUN_API_KEY", "OPENAI_API_KEY",
    ),
    "toc_ocr_engine": ("EXERCISE_EXTRACTOR_TOC_OCR_ENGINE", "TOC_FORGE_OCR_ENGINE"),
    "toc_ocr_device": ("EXERCISE_EXTRACTOR_TOC_OCR_DEVICE", "TOC_FORGE_OCR_DEVICE"),
    "oss_endpoint": ("EXERCISE_EXTRACTOR_OSS_ENDPOINT",),
    "oss_access_key": ("EXERCISE_EXTRACTOR_OSS_ACCESS_KEY",),
    "oss_secret_key": ("EXERCISE_EXTRACTOR_OSS_SECRET_KEY",),
    "oss_bucket": ("EXERCISE_EXTRACTOR_OSS_BUCKET",),
    "oss_region": ("EXERCISE_EXTRACTOR_OSS_REGION",),
    "oss_prefix": ("EXERCISE_EXTRACTOR_OSS_PREFIX",),
    "oss_use_ssl": ("EXERCISE_EXTRACTOR_OSS_USE_SSL",),
    "oss_public_base_url": ("EXERCISE_EXTRACTOR_OSS_PUBLIC_BASE_URL",),
}

DEFAULTS: dict[str, Any] = {
    "model_dir": "",
    "ocr_engine": DEFAULT_LOCAL_OCR_ENGINE,
    "ocr_device": DEFAULT_LOCAL_OCR_DEVICE,
    "vl_rec_server_url": "http://localhost:8080/v1",
    "vl_rec_api_model_name": "PaddleOCR-VL-1.6-0.9B",
    "vl_rec_api_key": "",
    "vl_rec_max_concurrency": 4,
    "toc_api_base_url": "",
    "toc_vllm_name": "qwen3.7-flash",
    "toc_api_key": "",
    "toc_ocr_engine": DEFAULT_LOCAL_OCR_ENGINE,
    "toc_ocr_device": DEFAULT_LOCAL_OCR_DEVICE,
    "oss_endpoint": "",
    "oss_access_key": "",
    "oss_secret_key": "",
    "oss_bucket": "",
    "oss_region": "",
    "oss_prefix": "",
    "oss_use_ssl": False,
    "oss_public_base_url": "",
}

URL_FIELDS = frozenset({"vl_rec_server_url", "toc_api_base_url", "oss_public_base_url"})
SERVER_DEPENDENCIES = {
    "vl_rec_server_url": ("vl_rec_api_key",),
    "toc_api_base_url": ("toc_api_key",),
    "oss_endpoint": ("oss_access_key", "oss_secret_key"),
}
_LOCK = threading.RLock()


class SettingsError(ValueError):
    """Safe-to-return settings validation or persistence error."""


def settings_path() -> Path:
    raw = os.environ.get(SETTINGS_FILE_ENV, DEFAULT_SETTINGS_FILE)
    return Path(raw).expanduser().absolute()


def default_model_dir() -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME")
    cache_root = Path(cache_home).expanduser() if cache_home else Path.home() / ".cache"
    return cache_root / "exercise_extractor" / "models"


def _read_overrides(path: Path) -> dict[str, Any]:
    try:
        if path.is_symlink():
            raise SettingsError("Settings file must not be a symbolic link.")
        metadata = path.stat()
        if hasattr(os, "getuid") and metadata.st_uid != os.getuid():
            raise SettingsError("Settings file must belong to the local service user.")
        if stat.S_IMODE(metadata.st_mode) != 0o600:
            os.chmod(path, 0o600)
        with path.open("r", encoding="utf-8") as stream:
            payload = json.load(stream)
    except FileNotFoundError:
        return {}
    except SettingsError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SettingsError("Settings file could not be read.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("overrides", {}), dict):
        raise SettingsError("Settings file has an invalid format.")
    overrides = payload.get("overrides", {})
    result: dict[str, Any] = {}
    try:
        for key, value in overrides.items():
            if key in ALL_FIELDS:
                result[key] = _normalize(key, value)
    except SettingsError as exc:
        raise SettingsError("Settings file has invalid values.") from exc
    return result


def _env_defaults() -> dict[str, Any]:
    values = dict(DEFAULTS)
    for field, names in ENV_FIELDS.items():
        for name in names:
            value = os.environ.get(name)
            if value is not None and value != "":
                if field == "vl_rec_max_concurrency":
                    try:
                        values[field] = int(value)
                    except ValueError:
                        continue
                elif field == "oss_use_ssl":
                    values[field] = value.strip().lower() in {"1", "true", "yes", "on"}
                else:
                    values[field] = value
                break
    return values


def get_settings() -> dict[str, Any]:
    """Return one complete effective settings snapshot, including secrets."""
    with _LOCK:
        values = _env_defaults()
        values.update(_read_overrides(settings_path()))
        return values


def _validate_url(field: str, value: str) -> None:
    if not value:
        return
    try:
        parsed = urlsplit(value)
        port = parsed.port
        valid = (
            parsed.scheme.lower() in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not parsed.netloc.endswith(":")
            and not parsed.query
            and not parsed.fragment
            and (port is None or 1 <= port <= 65535)
        )
    except ValueError:
        valid = False
    if not valid:
        raise SettingsError(f"{field} must be an HTTP(S) URL without credentials, query, or fragment and with a valid port.")


def valid_http_url(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        parsed = urlsplit(value)
        port = parsed.port
        return (
            parsed.scheme.lower() in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not parsed.netloc.endswith(":")
            and not parsed.query
            and not parsed.fragment
            and (port is None or 1 <= port <= 65535)
        )
    except ValueError:
        return False


def valid_oss_endpoint(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        parsed = urlsplit(f"//{value}")
        port = parsed.port
        return (
            bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not parsed.netloc.endswith(":")
            and (port is None or 1 <= port <= 65535)
            and parsed.path == ""
            and not parsed.query
            and not parsed.fragment
            and not any(char.isspace() for char in value)
        )
    except ValueError:
        return False


def _normalize(field: str, value: Any) -> Any:
    if field == "oss_use_ssl":
        if not isinstance(value, bool):
            raise SettingsError("oss_use_ssl must be a boolean.")
        return value
    if field == "vl_rec_max_concurrency":
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 128:
            raise SettingsError("vl_rec_max_concurrency must be an integer from 1 to 128.")
        return value
    if field not in STRING_FIELDS or not isinstance(value, str):
        raise SettingsError(f"{field} must be a string.")
    if "\x00" in value or len(value) > 8192:
        raise SettingsError(f"{field} is invalid.")
    normalized = value.strip()
    if field in URL_FIELDS:
        _validate_url(field, normalized)
    if field == "oss_endpoint" and normalized:
        if len(normalized) > 255 or any(char.isspace() or char in "/?#@" for char in normalized):
            raise SettingsError("oss_endpoint must be a host name with an optional port.")
        if normalized.startswith(("http://", "https://")):
            raise SettingsError("oss_endpoint must not include a URL scheme.")
        if not valid_oss_endpoint(normalized):
            raise SettingsError("oss_endpoint must be a host name with an optional valid port.")
    return normalized


def _persist(path: Path, overrides: dict[str, Any]) -> None:
    if path.is_symlink():
        raise SettingsError("Settings file must not be a symbolic link.")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        temp_path = Path(temp_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"overrides": overrides}, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, path)
            os.chmod(path, 0o600)
        finally:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass
    except OSError as exc:
        raise SettingsError("Settings could not be saved with private file permissions.") from exc


def update_settings(updates: Any) -> dict[str, Any]:
    """Apply a partial update and return the resulting full private snapshot."""
    if not isinstance(updates, dict):
        raise SettingsError("Settings update must be a JSON object.")
    unknown = set(updates) - ALL_FIELDS
    if unknown:
        raise SettingsError("Settings update contains an unknown field.")
    normalized = {field: _normalize(field, value) for field, value in updates.items()}
    with _LOCK:
        path = settings_path()
        overrides = _read_overrides(path)
        current = _env_defaults()
        current.update(overrides)
        for endpoint, secret_fields in SERVER_DEPENDENCIES.items():
            if endpoint in normalized and normalized[endpoint] != current.get(endpoint):
                for secret in secret_fields:
                    # Explicitly supplied credentials are new credentials for the
                    # new endpoint; an omitted field clears any old/env secret.
                    if secret not in normalized:
                        overrides[secret] = ""
        overrides.update(normalized)
        _persist(path, overrides)
        current.update(overrides)
        return current


def public_settings(values: dict[str, Any]) -> dict[str, Any]:
    public_values = {field: values.get(field, DEFAULTS.get(field)) for field in sorted(PUBLIC_FIELDS)}
    for field in URL_FIELDS:
        if not valid_http_url(public_values.get(field)):
            public_values[field] = ""
    if not valid_oss_endpoint(public_values.get("oss_endpoint")):
        public_values["oss_endpoint"] = ""
    return {
        "values": public_values,
        "has_secret": {field: bool(values.get(field)) for field in sorted(SECRET_FIELDS)},
        "oss_available": valid_oss_endpoint(values.get("oss_endpoint")) and all(bool(values.get(field)) for field in (
            "oss_endpoint", "oss_access_key", "oss_secret_key", "oss_bucket",
        )),
    }
