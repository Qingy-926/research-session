"""JSON helpers with one encoding and one publication rule."""

from __future__ import annotations

import json
import os
from typing import Any

from .fs import long_path, publish_bytes


def emit_json(value: Any, *, file=None, **options) -> None:
    """Write one CLI payload without changing that command's wire contract."""
    print(json.dumps(value, **options), file=file, flush=True)


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(long_path(path), encoding="utf-8") as stream:
        return json.load(stream)


def read_json_snapshot(path: str | os.PathLike[str]) -> tuple[bytes, Any]:
    with open(long_path(path), "rb") as stream:
        raw = stream.read()
    return raw, json.loads(raw.decode("utf-8"))


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def json_bytes(
    value: Any,
    *,
    ensure_ascii: bool = True,
    indent: int | None = 2,
    sort_keys: bool = False,
    trailing_newline: bool = True,
) -> bytes:
    text = json.dumps(value, ensure_ascii=ensure_ascii, indent=indent, sort_keys=sort_keys)
    if trailing_newline:
        text += "\n"
    return text.encode("utf-8")


def write_json(
    path: str | os.PathLike[str],
    value: Any,
    *,
    ensure_ascii: bool = True,
    indent: int | None = 2,
    sort_keys: bool = False,
    trailing_newline: bool = True,
    prefix: str = ".pending-",
    suffix: str = ".part",
) -> bytes:
    raw = json_bytes(
        value,
        ensure_ascii=ensure_ascii,
        indent=indent,
        sort_keys=sort_keys,
        trailing_newline=trailing_newline,
    )
    publish_bytes(path, raw, prefix=prefix, suffix=suffix)
    return raw
