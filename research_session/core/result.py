"""One result shape for CLI and library callers.

``Result.envelope()`` keeps the existing public keys. Domain payloads are
merged in, then ``ok`` and ``stage`` are written last so a payload cannot
spoof them. ``next_action`` and ``diagnostics`` are additive and optional.

New code should return a ``Result``. Existing commands keep their own parsers
and JSON shapes so pinned CLI snapshots stay valid; they adopt this model only
when their output is revised deliberately.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Result:
    ok: bool
    stage: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    error: str | None = None
    next_action: str | None = None
    diagnostics: tuple[Mapping[str, Any], ...] = ()

    @classmethod
    def success(
        cls,
        stage: str,
        payload: Mapping[str, Any] | None = None,
        *,
        next_action: str | None = None,
        diagnostics: tuple[Mapping[str, Any], ...] = (),
    ) -> Result:
        return cls(True, stage, dict(payload or {}), None, next_action, diagnostics)

    @classmethod
    def failure(
        cls,
        stage: str,
        error: str,
        payload: Mapping[str, Any] | None = None,
        *,
        next_action: str | None = None,
        diagnostics: tuple[Mapping[str, Any], ...] = (),
    ) -> Result:
        return cls(False, stage, dict(payload or {}), error, next_action, diagnostics)

    def envelope(self) -> dict[str, Any]:
        data = dict(self.payload)
        data["ok"] = self.ok
        data["stage"] = self.stage
        if self.error is not None:
            data["error"] = self.error
        if self.next_action is not None:
            data["next_action"] = self.next_action
        if self.diagnostics:
            data["diagnostics"] = [dict(item) for item in self.diagnostics]
        return data

    def exit_code(self, failure_code: int = 2) -> int:
        return 0 if self.ok else failure_code
