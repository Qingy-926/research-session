"""Reconcile recorded review history and determine blocking conditions."""
from __future__ import annotations

from typing import Any

from .paths import norm_path
from .scan import receipt_dir, receipt_exists, receipt_key


def coordinates(row):
    return row.get("cycle", 1), row.get("revision", 1), row["round"]


def latest_receipts(records):
    latest = max(map(coordinates, records))
    return latest, [row for row in records if coordinates(row) == latest]


def history_for(entries: list[dict[str, Any]], project_id: str, review_id: str,
                point: int) -> list[dict[str, Any]]:
    return [entry for entry in entries
            if entry.get("kind") != "coverage"
            and entry.get("project_id") == project_id
            and entry.get("review_id") == review_id
            and entry.get("point") == point]


def summarize(entries: list[dict[str, Any]], project_id: str, review_id: str,
              point: int, canonical: str) -> dict[str, Any]:
    group = history_for(entries, project_id, review_id, point)
    receipts = [entry for entry in group if entry.get("kind") == "receipt"]
    canonical_real = norm_path(canonical)
    canonical_receipts = [entry for entry in receipts if receipt_dir(entry) == canonical_real]
    resolutions = {row.get("resolves") for row in group if row["kind"] == "resolution"
                   and row.get("resolution_type") in {"claim_cancelled_before_transport",
                                                      "intent_confirmed_not_sent", "intent_replaced"}}
    receipt_intents = {row.get("intent_id") for row in receipts if row.get("intent_id")}
    intents = [entry for entry in group if entry.get("kind") == "send_intent"]
    resolutions.update(row["replaces_intent"] for row in intents if row.get("replaces_intent"))
    unresolved = [entry for entry in intents
                  if entry.get("entry_id") not in resolutions
                  and entry.get("intent_id") not in receipt_intents]
    canonical_keys = {receipt_key(row) for row in canonical_receipts}
    return {
        "group": group,
        "receipts": receipts,
        "canonical_receipts": canonical_receipts,
        "unresolved_intents": unresolved,
        "attempts": [entry for entry in group if entry.get("kind") == "attempt"],
        "missing_receipts": [entry for entry in receipts if not receipt_exists(entry)],
        "duplicate_copies": [entry for entry in receipts
                             if receipt_dir(entry) != canonical_real
                             and receipt_key(entry) in canonical_keys],
        "coverage_complete": True,
        "coverage_review_complete": True,
    }
