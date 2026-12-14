"""Canonical infrastructure shared by every research-session entry point."""

from __future__ import annotations

from .errors import ResearchSessionError
from .fs import long_path, publish_bytes, read_bytes, sha256_bytes, sha256_file, sha256_stream
from .jsonio import canonical_json, read_json, read_json_snapshot, write_json
from .result import Result

__all__ = [
    "ResearchSessionError",
    "Result",
    "canonical_json",
    "long_path",
    "publish_bytes",
    "read_bytes",
    "read_json",
    "read_json_snapshot",
    "sha256_bytes",
    "sha256_file",
    "sha256_stream",
    "write_json",
]
