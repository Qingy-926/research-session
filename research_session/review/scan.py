"""Discover project review receipts without mutating the ledger."""
from __future__ import annotations

import os
from collections import Counter
from typing import Any

from research_session.core.fs import sha256_bytes

from . import reader as review_receipt
from .paths import (
    OFFLINE_FIXTURE_DIR,
    is_offline_fixture_path,
    is_project_dir,
    long_path,
    norm_path,
    pruned_dir,
    read_json_snapshot,
    strip_long_prefix,
)
from .store import subject_key


def receipt_dir(entry: dict[str, Any]) -> str | None:
    path = entry.get("receipt")
    if not isinstance(path, str) or not path:
        return None
    return norm_path(os.path.dirname(path))


def receipt_key(entry: dict[str, Any]) -> tuple[Any, ...]:
    return (entry.get("review_id"), entry.get("point"), entry.get("pack_sha256"),
            entry.get("round"), entry.get("cycle", 1), entry.get("decision"),
            entry.get("revision", 1))


def object_key(entry: dict[str, Any]) -> tuple[Any, ...]:
    return entry.get("review_id"), entry.get("point")


def receipt_exists(entry: dict[str, Any]) -> bool:
    path = entry.get("receipt")
    return isinstance(path, str) and bool(path) and os.path.isfile(path)


def _record(kind, path, project_id, project_root, raw, binding):
    review_id, point = object_key(binding) if isinstance(binding, dict) else (None, None)
    if not isinstance(review_id, str) or not review_id.strip() or type(point) is not int:
        raise ValueError("review record lacks binding.review_id/point")
    return {"kind": kind, "project_id": project_id, "project_root": project_root,
            "review_id": review_id, "point": point, "pack_sha256": binding.get("pack_sha256"),
            kind: os.path.abspath(strip_long_prefix(path)), kind + "_sha256": sha256_bytes(raw)}


def result_record(kind, path, project_id, project_root, snapshot):
    raw, data = snapshot
    if (isinstance(data, dict) and "unattended" in data) != is_offline_fixture_path(project_root):
        return None
    if kind == "receipt" and isinstance(data, dict) and data.get("schema") == "research-session/review":
        data = review_receipt.legacy_receipt(data)
    binding = data.get("binding") if isinstance(data, dict) else None
    if not isinstance(binding, dict):
        raise ValueError("review record lacks a binding object")
    row = _record(kind, path, project_id, project_root, raw, binding)
    row["cycle"] = data.get("cycle", 1)
    if kind == "attempt":
        row["failure_kind"] = data.get("failure_kind")
        row.update({key: data[key] for key in ("intent_id",) if data.get(key) is not None})
        if data.get("revision") is not None:
            parent = binding.get("version", {}).get("parent", {})
            row.update(revision=data["revision"], version_parent_sha256=parent.get("sha256"))
        return row
    report = data.get("report")
    row.update(pack=(data.get("pack") or {}).get("path"), round=data.get("round"),
               decision=report.get("decision") if isinstance(report, dict) else "未完成",
               review_counted=data.get("review_counted", report is not None),
               intent_id=data.get("intent_id"))
    if binding.get("review_subject"):
        row["review_subject"] = subject_key(row, binding)
    if data.get("schema") == "research-session/review/v2":
        row.update(revision=data["revision"], version_parent_sha256=data.get("version_parent", {}).get("sha256"))
    return row


def scan_project(project_root: str, project_id: str, canonical: str,
                 skip_pid: int | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(long_path(project_root)):
        dirnames[:] = sorted(name for name in dirnames
                             if not pruned_dir(name) and name.casefold() != OFFLINE_FIXTURE_DIR)
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            try:
                if name.endswith(".review.json"):
                    snapshot = read_json_snapshot(path)
                    entry = result_record("receipt", path, project_id, project_root, snapshot)
                elif ".attempt-" in name and name.endswith(".json"):
                    entry = result_record("attempt", path, project_id, project_root, read_json_snapshot(path))
                else:
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if entry is not None:
                records.append(entry)
    receipts = [record for record in records if record.get("kind") == "receipt"]
    canonical_keys = {receipt_key(row) for row in receipts if receipt_dir(row) == norm_path(canonical)}
    for record in receipts:
        record["classification"] = (
            "canonical_receipt" if receipt_dir(record) == norm_path(canonical)
            else "duplicate_copy" if receipt_key(record) in canonical_keys else "historical_receipt")
    return records, {"complete": True, "review_complete": True}


def scan_summary(project_root, project_id, added, coverage, *, read_only=False):
    return {"project_id": project_id, "project_root": project_root,
            ("would_append" if read_only else "appended"): len(added),
            "kinds": dict(Counter(entry["kind"] for entry in added)),
            "coverage": {"complete": True, "review_complete": True}}


def known_roots(entries, scope):
    roots: dict[str, str] = {}
    for row in entries:
        if row.get("project_id") == scope["project_id"] and not is_offline_fixture_path(row["project_root"]):
            roots.setdefault(norm_path(row["project_root"]), row["project_root"])
    roots.setdefault(norm_path(scope["project_root"]), scope["project_root"])
    return [root for _, root in sorted(roots.items())]


def find_project_roots(root: str) -> list[str]:
    if is_offline_fixture_path(root):
        return []
    root = norm_path(root)
    if is_project_dir(root):
        return [root]
    found: list[str] = []
    for dirpath, dirnames, _ in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if not pruned_dir(name)
                             and not is_offline_fixture_path(os.path.join(dirpath, name)))
        if is_project_dir(dirpath):
            found.append(dirpath)
            dirnames[:] = []
    return found
