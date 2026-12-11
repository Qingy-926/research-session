# pyright: basic
"""Validate an optional human adjudication record bound as review material."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import review_sidecar

SCHEMA = "research-session/adjudication/v1"
DECISIONS = (
    "uphold_objection",
    "objection_rebutted",
    "need_evidence",
    "narrow_or_withdraw",
    "recuse",
)
REQUIRED = (
    "schema", "event_id", "subject_id", "review_id", "point", "finding_ids",
    "receipt_sha256", "evidence_refs", "question", "alternatives", "decision",
    "rationale", "conditions", "residual_risk", "requires_rereview",
    "authority_ref", "signer", "competence_basis", "conflict_statement", "signed_at",
)


def validate(data: dict[str, Any]) -> None:
    review_sidecar.require_keys(data, REQUIRED)
    if data["schema"] != SCHEMA:
        raise ValueError("schema must be %s" % SCHEMA)
    review_sidecar.require_text(data, "event_id")
    review_sidecar.require_text(data, "subject_id")
    review_sidecar.require_text(data, "review_id")
    if data.get("point") not in (1, 2, 3):
        raise ValueError("point must be 1, 2 or 3")
    review_sidecar.require_text_list(data, "finding_ids")
    review_sidecar.require_sha256(data, "receipt_sha256")
    review_sidecar.require_file_refs(data, "evidence_refs")
    review_sidecar.require_text(data, "question")
    review_sidecar.require_text_list(data, "alternatives")
    review_sidecar.require_enum(data, "decision", DECISIONS)
    review_sidecar.require_text(data, "rationale")
    review_sidecar.require_text_list(data, "conditions", allow_empty=True)
    review_sidecar.require_text(data, "residual_risk")
    review_sidecar.require_bool(data, "requires_rereview")
    review_sidecar.require_file_ref(data, "authority_ref")
    review_sidecar.require_text(data, "signer")
    review_sidecar.require_text(data, "competence_basis")
    review_sidecar.require_text(data, "conflict_statement")
    signed_at = review_sidecar.require_text(data, "signed_at")
    try:
        datetime.fromisoformat(signed_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("signed_at must be an ISO-8601 timestamp") from exc


def load(path: Path) -> tuple[dict[str, Any], str]:
    data, digest = review_sidecar.load(path)
    validate(data)
    return data, digest
