# pyright: basic
"""Validate an optional lineage record for a substantive successor review object."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import review_sidecar

SCHEMA = "research-session/review-lineage/v1"
INHERITED_STATUSES = ("inherited", "not_applicable")
REQUIRED = (
    "schema", "previous_review_id", "previous_receipt", "change_reason",
    "design_diff", "user_decision", "substantive_change", "inherited_findings",
)


def validate(data: dict[str, Any]) -> None:
    review_sidecar.require_keys(data, REQUIRED)
    if data["schema"] != SCHEMA:
        raise ValueError("schema must be %s" % SCHEMA)
    review_sidecar.require_text(data, "previous_review_id")
    review_sidecar.require_file_ref(data, "previous_receipt")
    review_sidecar.require_text(data, "change_reason")
    review_sidecar.require_file_ref(data, "design_diff")
    review_sidecar.require_file_ref(data, "user_decision")
    if review_sidecar.require_bool(data, "substantive_change") is not True:
        raise ValueError("substantive_change must be true for a successor review object")
    findings = data.get("inherited_findings")
    if not isinstance(findings, list) or not findings:
        raise ValueError("inherited_findings must be a non-empty array")
    for row in findings:
        if not isinstance(row, dict):
            raise ValueError("each inherited finding must be an object")
        review_sidecar.require_keys(row, ("finding_id", "status", "basis"))
        review_sidecar.require_text(row, "finding_id")
        review_sidecar.require_enum(row, "status", INHERITED_STATUSES)
        review_sidecar.require_text(row, "basis")


def load(path: Path) -> tuple[dict[str, Any], str]:
    data, digest = review_sidecar.load(path)
    validate(data)
    return data, digest
