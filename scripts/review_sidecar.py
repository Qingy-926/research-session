# pyright: basic
"""Shared loading and validation for bound review sidecars."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def load(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("sidecar is not valid UTF-8 JSON: %s" % exc) from exc
    if not isinstance(data, dict):
        raise ValueError("sidecar root must be an object")
    return data, sha256(raw)


def require_keys(data: dict[str, Any], keys: tuple[str, ...]) -> None:
    missing = [key for key in keys if key not in data]
    if missing:
        raise ValueError("sidecar missing required keys: %s" % ", ".join(missing))


def require_text(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("%s must be a non-empty string" % key)
    return value


def require_bool(data: dict[str, Any], key: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise ValueError("%s must be a boolean" % key)
    return value


def require_text_list(data: dict[str, Any], key: str, *, allow_empty: bool = False) -> list[str]:
    value = data.get(key)
    if not isinstance(value, list) or (not value and not allow_empty):
        raise ValueError("%s must be a non-empty array of strings" % key)
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError("%s must contain non-empty strings" % key)
    return value


def require_file_ref(data: dict[str, Any], key: str) -> dict[str, str]:
    value = data.get(key)
    if not isinstance(value, dict):
        raise ValueError("%s must be a file reference object" % key)
    path = value.get("path")
    digest = value.get("sha256")
    if not isinstance(path, str) or not path.strip():
        raise ValueError("%s.path must be a non-empty string" % key)
    if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        raise ValueError("%s.sha256 must be a lowercase SHA-256" % key)
    return {"path": path, "sha256": digest}


def require_file_refs(data: dict[str, Any], key: str) -> list[dict[str, str]]:
    value = data.get(key)
    if not isinstance(value, list) or not value:
        raise ValueError("%s must be a non-empty array of file references" % key)
    return [require_file_ref({key: item}, key) for item in value]


def require_enum(data: dict[str, Any], key: str, allowed: tuple[str, ...]) -> str:
    value = data.get(key)
    if value not in allowed:
        raise ValueError("%s must be one of: %s" % (key, ", ".join(allowed)))
    return value


def require_sha256(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
        raise ValueError("%s must be a lowercase SHA-256" % key)
    return value
