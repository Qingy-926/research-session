# pyright: basic
"""Validate an optional risk-adjusted review plan bound as review material."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import review_sidecar

SCHEMA = "research-session/review-plan/v1"
RISK_TIERS = ("R0", "R1", "R2", "R3", "R4")
REVIEW_DEPTHS = ("light", "standard", "full", "ivv")
TIER_DEPTHS = {
    "R0": {"light"},
    "R1": {"light", "standard"},
    "R2": {"standard", "full"},
    "R3": {"full", "ivv"},
    "R4": {"ivv"},
}
REQUIRED = (
    "schema", "review_id", "risk_tier", "review_depth", "risk_basis",
    "claim_refs", "recompute_scope", "independence", "authorization_ref",
)


def validate(data: dict[str, Any]) -> None:
    review_sidecar.require_keys(data, REQUIRED)
    if data["schema"] != SCHEMA:
        raise ValueError("schema must be %s" % SCHEMA)
    review_sidecar.require_text(data, "review_id")
    tier = review_sidecar.require_enum(data, "risk_tier", RISK_TIERS)
    depth = review_sidecar.require_enum(data, "review_depth", REVIEW_DEPTHS)
    if depth not in TIER_DEPTHS[tier]:
        raise ValueError("review_depth %s is too light for %s" % (depth, tier))
    review_sidecar.require_text_list(data, "risk_basis")
    review_sidecar.require_file_refs(data, "claim_refs")
    review_sidecar.require_text_list(data, "recompute_scope")
    independence = data.get("independence")
    if not isinstance(independence, dict):
        raise ValueError("independence must be an object")
    review_sidecar.require_keys(independence, ("reviewer_roles", "executor_separated"))
    review_sidecar.require_text_list(independence, "reviewer_roles")
    review_sidecar.require_bool(independence, "executor_separated")
    if "adjudication_required" in independence:
        review_sidecar.require_bool(independence, "adjudication_required")
    review_sidecar.require_file_ref(data, "authorization_ref")


def load(path: Path) -> tuple[dict[str, Any], str]:
    data, digest = review_sidecar.load(path)
    validate(data)
    return data, digest
