"""Build a Praxfect-ready Markdown collection from extracted section JSON."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, unquote, urlsplit
from typing import Any

from .answers import match_answers

_IMAGE_LINK = re.compile(r"!\[[^]]*\]\(([^)]+)\)")
_EXPIRING_QUERY_KEYS = {"expires", "signature", "ossaccesskeyid", "x-amz-signature", "x-amz-credential", "x-amz-expires"}


def _validate_durable_images(markdown: str) -> None:
    for match in _IMAGE_LINK.finditer(markdown):
        target = match.group(1).strip().split(maxsplit=1)[0].strip("<>")
        parsed = urlsplit(target)
        if not parsed.scheme and not parsed.netloc:
            # ZIP exports deliberately use portable paths into their images/
            # directory; reject traversal and other local filesystem paths.
            path_parts = unquote(target).replace("\\", "/").split("/")
            if len(path_parts) > 1 and path_parts[0] == "images" and all(part not in {"", ".", ".."} for part in path_parts):
                continue
            raise ValueError("Extracted images need a safe images/ path or configured permanent HTTP(S) storage.")
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Extracted images need configured permanent HTTP(S) storage before Markdown export.")
        query_keys = {key.lower() for key, _ in parse_qsl(parsed.query, keep_blank_values=True)}
        if query_keys & _EXPIRING_QUERY_KEYS or any(key.startswith("x-amz-") for key in query_keys):
            raise ValueError("An extracted image URL expires; configure permanent public image storage before export.")


def match_collection_answers(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply the document answer section once for every collection consumer."""
    if not isinstance(sections, list):
        raise TypeError("sections must be a list")
    exercises = [section for section in sections if not section.get("is_answers")]
    answer_sections = [section for section in sections if section.get("is_answers")]
    if not answer_sections or not answer_sections[0].get("answer_sections") or not exercises:
        return sections
    matched = match_answers(exercises, answer_sections[0])
    replacements = {id(original): result for original, result in zip(exercises, matched)}
    return [replacements.get(id(section), section) for section in sections]


def build_collection_markdown(
    sections: list[dict[str, Any]], document_name: str, *, match_answers_enabled: bool = True
) -> str:
    """Render ordered extracted sections as one complete, writer-compatible file."""
    if not isinstance(sections, list):
        raise TypeError("sections must be a list")
    title = re.sub(r"[\r\n]+", " ", str(document_name or "Exercise collection")).strip()
    if match_answers_enabled:
        sections = match_collection_answers(sections)

    chunks = [f"# {title}"]
    for section in sections:
        section_title = str(section.get("title") or "Exercises").strip() or "Exercises"
        content = section.get("content")
        markdown = content.get("original") if isinstance(content, dict) else ""
        markdown = str(markdown or "").strip()
        chunks.append(f"## {section_title}\n\n{markdown}".rstrip())
    result = "\n\n".join(chunks).rstrip() + "\n"
    _validate_durable_images(result)
    return result
