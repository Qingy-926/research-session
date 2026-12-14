"""File primitives shared by every entry point.

``publish_bytes`` preserves the existing evidence rule: write a flushed
temporary file in the destination directory, then hard-link it into place.
The link fails when the destination already exists, so no caller can silently
overwrite a bound artifact.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path


def long_path(path: str | os.PathLike[str]) -> str:
    """Return a Windows extended-length path when the platform needs one."""
    value = os.fspath(path)
    if os.name != "nt" or value.startswith("\\\\?\\"):
        return value
    absolute = os.path.abspath(value)
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute


def read_bytes(path: str | os.PathLike[str]) -> bytes:
    with open(long_path(path), "rb") as stream:
        return stream.read()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str], *, chunk_size: int = 1024 * 1024) -> str:
    with open(long_path(path), "rb") as stream:
        return sha256_stream(stream, chunk_size=chunk_size)


def sha256_stream(stream, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(chunk_size), b""):
        digest.update(chunk)
    return digest.hexdigest()


def sha256_file_prefix(
    path: str | os.PathLike[str],
    split_at: int,
    *,
    tail_contains: bytes | None = None,
    chunk_size: int = 1024 * 1024,
) -> tuple[str, str, bool, int]:
    """Hash a file and its prefix, optionally matching bytes after the split."""
    if type(split_at) is not int or split_at < 0:
        raise ValueError("split offset must be a non-negative integer")
    if chunk_size <= 0:
        raise ValueError("chunk size must be positive")
    digest = hashlib.sha256()
    prefix = hashlib.sha256()
    matched = tail_contains == b""
    overlap = b""
    position = 0
    with open(long_path(path), "rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
            if position < split_at:
                prefix.update(chunk[: min(len(chunk), split_at - position)])
            if tail_contains and not matched and position + len(chunk) > split_at:
                window = overlap + chunk[max(0, split_at - position):]
                matched = tail_contains in window
                if not matched and len(tail_contains) > 1:
                    overlap = window[-(len(tail_contains) - 1):]
            position += len(chunk)
    return digest.hexdigest(), prefix.hexdigest(), matched, position


def publish_bytes(
    path: str | os.PathLike[str],
    raw: bytes,
    *,
    prefix: str = ".pending-",
    suffix: str = ".part",
    long_paths: bool = True,
) -> None:
    """Publish bytes without replacing an existing destination."""
    destination = os.fspath(path)
    directory = os.path.dirname(os.path.abspath(destination))
    if long_paths:
        directory = long_path(directory)
    handle, pending = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=directory)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if long_paths:
            os.link(long_path(pending), long_path(destination))
        else:
            os.link(pending, destination)
    finally:
        os.unlink(pending)


def file_size(path: str | os.PathLike[str]) -> int:
    return Path(long_path(path)).stat().st_size
