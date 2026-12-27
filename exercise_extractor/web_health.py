"""Async availability checks for OpenAI-compatible OCR services."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

_REQUEST_TIMEOUT_SECONDS = 3.0
_MAX_RESPONSE_BYTES = 1024 * 1024


def _string_value(values: Mapping[str, Any], key: str) -> str:
    value = values.get(key)
    return value.strip() if isinstance(value, str) else ""


def _models_url(base_url: str) -> str | None:
    """Build a safe models endpoint, refusing URLs that could carry secrets."""
    try:
        parsed = urlsplit(base_url.strip())
        if parsed.scheme not in {"http", "https"}:
            return None
        if not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return None
        if parsed.netloc.endswith(":"):
            return None
        if parsed.query or parsed.fragment:
            return None
        port = parsed.port
        if port is not None and not 1 <= port <= 65535:
            return None
        path = parsed.path.rstrip("/")
        return urlunsplit((parsed.scheme, parsed.netloc, f"{path}/models", "", ""))
    except ValueError:
        return None


def _model_ids(payload: Any) -> set[str] | None:
    if not isinstance(payload, dict):
        return None
    entries = payload.get("data")
    if entries is None:
        entries = payload.get("models")
    if not isinstance(entries, list):
        return None
    identifiers: set[str] = set()
    for entry in entries:
        if isinstance(entry, str):
            identifiers.add(entry)
        elif isinstance(entry, dict):
            identifier = entry.get("id") or entry.get("name") or entry.get("model")
            if isinstance(identifier, str):
                identifiers.add(identifier)
    return identifiers


async def _probe_service(base_url: str, model: str, api_key: str) -> tuple[str, str]:
    models_url = _models_url(base_url)
    if not models_url:
        return "offline", "服务地址格式无效；请使用不带凭据、查询参数或片段的 HTTP(S) API 地址。"
    if any(character in api_key for character in "\r\n"):
        return "offline", "API Key 格式无效。"

    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        async with httpx.AsyncClient(
            follow_redirects=False,
            timeout=httpx.Timeout(_REQUEST_TIMEOUT_SECONDS),
            trust_env=False,
        ) as client:
            async with client.stream("GET", models_url, headers=headers) as response:
                status = response.status_code
                if status in {401, 403}:
                    return "offline", "服务鉴权失败，请检查 API Key。"
                if status in {404, 405, 501}:
                    return "unknown", "服务未提供兼容的 /models 接口。"
                if 300 <= status < 400:
                    return "unknown", "服务返回了重定向，检查已停止以保护 API Key。"
                if status != 200:
                    return "offline", f"服务返回 HTTP {status}。"
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                        return "unknown", "服务返回的模型列表过大，无法安全检查。"
                    body.extend(chunk)
    except httpx.TimeoutException:
        return "offline", "连接服务超时。"
    except httpx.RequestError:
        return "offline", "无法连接到服务，请检查地址和网络。"

    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return "unknown", "服务响应不是有效的 JSON 模型列表。"
    model_ids = _model_ids(payload)
    if model_ids is None:
        return "unknown", "服务响应中没有可识别的模型列表。"
    if model not in model_ids:
        return "offline", "服务可连接，但未找到配置模型。"
    return "online", "服务可连接，且已找到配置的模型。"


async def _check_service(values: Mapping[str, Any], *, prefix: str) -> dict[str, str]:
    if prefix == "toc":
        base_url = _string_value(values, "toc_api_base_url")
        model = _string_value(values, "toc_vllm_name")
        key = _string_value(values, "toc_api_key")
        label = "目录 OCR"
    else:
        base_url = _string_value(values, "vl_rec_server_url")
        model = _string_value(values, "vl_rec_api_model_name")
        key = _string_value(values, "vl_rec_api_key")
        label = "正文 OCR"

    if not base_url:
        return {"state": "unconfigured", "detail": f"{label}服务地址未配置。"}
    if not model:
        return {"state": "unconfigured", "detail": f"{label}模型名称未配置。"}
    try:
        state, detail = await _probe_service(base_url, model, key)
    except Exception:
        state, detail = "unknown", f"{label}状态暂时无法判断。"
    return {"state": state, "detail": detail}


async def check_ocr_status(values: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """Probe TOC and page OCR model lists concurrently without inference.

    ``values`` is the server-side configuration snapshot and may contain API
    keys. Keys are sent only to their configured URL, redirects are rejected,
    and no response detail includes URLs, credentials, or raw server bodies.
    """
    if not isinstance(values, Mapping):
        raise TypeError("values 必须是服务端配置映射")
    toc, page = await asyncio.gather(
        _check_service(values, prefix="toc"),
        _check_service(values, prefix="page"),
    )
    return {"toc": toc, "page": page}
