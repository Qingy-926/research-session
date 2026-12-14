"""One exception hierarchy for library code.

Entry points translate these errors into the existing JSON envelope. Library
code must not call ``sys.exit`` or print JSON; that stays in the CLI layer.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class ResearchSessionError(Exception):
    """Base error carrying a stable code, stage and optional details."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "error",
        stage: str = "unknown",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.details = dict(details or {})

    def to_result(self):
        from .result import Result

        payload = {"error": str(self), "code": self.code, **self.details}
        return Result.failure(self.stage, str(self), payload=payload)
