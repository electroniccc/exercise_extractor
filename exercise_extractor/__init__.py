"""PDF/image exercise recognition and standard Markdown collection utilities."""

from __future__ import annotations

from importlib import import_module

__version__ = "0.1.0"

_API_EXPORTS = {
    "extract_exercise": (".api", "extract_exercise"),
    "extract_exercise_from_image": (".api", "extract_exercise_from_image"),
    "extract_pdf": (".api", "extract_pdf"),
    "reparse_exercises": (".api", "reparse_exercises"),
    "extract_exercise_from_markdown": (".markdown_api", "extract_exercise_from_markdown"),
    "match_answers": (".answers", "match_answers"),
    "LlmUsage": (".llm_usage", "LlmUsage"),
    "review_basic": (".review", "review_basic"),
}
__all__ = [*_API_EXPORTS, "__version__"]


def __getattr__(name: str):
    target = _API_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute = target
    value = getattr(import_module(module_name, __name__), attribute)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
