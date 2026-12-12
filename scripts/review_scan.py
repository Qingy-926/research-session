"""Discover and classify project artifacts without mutating the ledger."""
from __future__ import annotations
import hashlib
import json
import os
import uuid
from collections import Counter
from typing import Any
from review_paths import (
    HistoryReconciliationError, _file_sha256, _is_link, _lexists_long, _long_path, _read_json_snapshot,
    _review_related_failure, _strip_long_prefix, is_offline_fixture_path, is_project_dir, norm_path,
    pruned_dir, test_artifact_dir,
)
from review_store import _base, _fingerprint, _owns_send_guard, coverage_entry, subject_key


def latest_coverage(entries: list[dict[str, Any]], project_id: str, root: str | None = None) -> dict[str, Any] | None:
    rows = [entry for entry in entries
            if entry.get("kind") == "coverage" and entry.get("project_id") == project_id
            and (root is None or norm_path(entry.get("project_root", "")) == norm_path(root))]
    return rows[-1] if rows else None


def _receipt_dir(entry: dict[str, Any]) -> str | None:
    path = entry.get("receipt")
    if not isinstance(path, str) or not path:
        return None
    return norm_path(os.path.dirname(path))


def _receipt_key(entry: dict[str, Any]) -> tuple[Any, ...]:
    return (
        entry.get("review_id"), entry.get("point"), entry.get("pack_sha256"),
        entry.get("model"), entry.get("round"), entry.get("cycle", 1), entry.get("decision"),
        entry.get("revision", 1),
    )


def _object_key(entry: dict[str, Any]) -> tuple[Any, ...]:
    return entry.get("review_id"), entry.get("point")


def _receipt_exists(entry: dict[str, Any]) -> bool:
    path = entry.get("receipt")
    return isinstance(path, str) and bool(path) and os.path.isfile(path)


def _coverage_unreadables(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Older ledger versions deduplicated unreadable events without including the path.
    # Coverage retained the complete list; preserve every unresolved path as evidence.
    recovered = []
    for row in entries:
        if row.get("kind") != "coverage":
            continue
        for item in row.get("unreadable_paths") or []:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                continue
            key = hashlib.sha256((row["entry_id"] + "\0" + norm_path(item["path"])).encode("utf-8")).hexdigest()[:32]
            recovered.append({"kind": "unreadable", "entry_id": "coverage-" + key,
                              "project_id": row["project_id"], "project_root": row["project_root"],
                              **item})
    return recovered


def _active_resolutions(entries, kind, revocation):
    revoked = {row.get("resolves") for row in entries if row.get("kind") == "resolution"
               and row.get("resolution_type") == revocation}
    return [row for row in entries if row.get("kind") == "resolution"
            and row.get("resolution_type") == kind and row.get("entry_id") not in revoked]


def _scan_record(kind, path, project_id, project_root, raw, binding):
    review_id, point = _object_key(binding) if isinstance(binding, dict) else (None, None)
    if not isinstance(review_id, str) or not review_id.strip() or type(point) is not int:
        raise ValueError({"lock": "发送锁缺少 review_id/point", "receipt": "回执缺少 binding.review_id/point",
                          "attempt": "尝试记录缺少 binding.review_id/point"}[kind])
    return {"kind": kind, "project_id": project_id, "project_root": project_root,
            "review_id": review_id, "point": point, "pack_sha256": binding.get("pack_sha256"),
            kind: os.path.abspath(_strip_long_prefix(path)), kind + "_sha256": hashlib.sha256(raw).hexdigest()}


def _result_record(kind, path, project_id, project_root, snapshot):
    raw, data = snapshot
    if (isinstance(data, dict) and "unattended" in data) != is_offline_fixture_path(project_root):
        return None
    binding = data.get("binding") if isinstance(data, dict) else None
    row = _scan_record(kind, path, project_id, project_root, raw, binding)
    row["cycle"] = data.get("cycle", 1)
    if kind == "attempt":
        row["failure_kind"] = data.get("failure_kind")
        row.update({key: data[key] for key in ("intent_id", "guard_id") if data.get(key) is not None})
        if data.get("revision") is not None:
            parent = binding.get("version", {}).get("parent", {})
            row.update(revision=data["revision"], version_parent_sha256=parent.get("sha256"))
        return row
    report = data.get("report")
    row.update(pack=(data.get("pack") or {}).get("path"), round=data.get("round"), model=binding.get("model"),
               decision=report.get("decision") if isinstance(report, dict) else "未完成",
               intent_id=data.get("intent_id"), guard_id=data.get("guard_id"))
    if binding.get("review_subject"):
        row["review_subject"] = subject_key(row, binding)
    if data.get("schema") == "research-session/review/v2":
        row.update(revision=data["revision"], version_parent_sha256=data.get("version_parent", {}).get("sha256"))
    return row


def _lock_record(path: str, project_id: str, project_root: str,
                 skip_pid: int | None = None) -> dict[str, Any] | None:
    with open(_long_path(path), "rb") as stream:
        raw = stream.read()
        info = os.fstat(stream.fileno())
    data = json.loads(raw.decode("utf-8"))
    if (isinstance(data, dict) and "unattended" in data) != is_offline_fixture_path(project_root):
        return None
    if (skip_pid is not None and isinstance(data, dict) and data.get("pid") == skip_pid
            and _owns_send_guard(path, data.get("guard_id"))):
        return None
    row = _scan_record("lock", path, project_id, project_root, raw, data)
    return dict(row, pack=data.get("pack"), intent_id=data.get("intent_id"), guard_id=data.get("guard_id"),
                lock_mtime_ns=info.st_mtime_ns, lock_size=info.st_size)


def _lock_receipt_matches(lock: dict[str, Any], receipt: dict[str, Any]) -> bool:
    if (_object_key(lock) != _object_key(receipt) or not _receipt_exists(receipt)
            or not lock.get("pack") or not receipt.get("pack")
            or norm_path(lock["pack"]) != norm_path(receipt["pack"])
            or lock.get("pack_sha256") is not None and
            lock["pack_sha256"] != receipt.get("pack_sha256")):
        return False
    if lock.get("guard_id"):
        return lock["guard_id"] == receipt.get("guard_id")
    # Old records lacking a request identity remain unknown. Object equality
    # and an old classification cannot establish which request produced a receipt.
    return bool(lock.get("intent_id") and lock["intent_id"] == receipt.get("intent_id"))


def _classify(records: list[dict[str, Any]], canonical: str) -> None:
    canonical_real = norm_path(canonical)
    receipts = [record for record in records if record.get("kind") == "receipt"]
    canonical_keys = {_receipt_key(row) for row in receipts if _receipt_dir(row) == canonical_real}
    for record in records:
        if record.get("kind") == "receipt":
            if _receipt_dir(record) == canonical_real:
                record["classification"] = "canonical_receipt"
            elif _receipt_key(record) in canonical_keys:
                record["classification"] = "duplicate_copy"
            else:
                record["classification"] = "historical_receipt"
        elif record.get("kind") == "lock":
            matched = any(_lock_receipt_matches(record, receipt) for receipt in receipts)
            record["classification"] = "orphan_lock_with_receipt" if matched else "orphan_lock_unknown"
        elif record.get("kind") == "attempt":
            record["classification"] = "historical_attempt"
        elif record.get("kind") == "unreadable":
            record["classification"] = "unreadable"


def scan_project(project_root: str, project_id: str, canonical: str,
                 skip_pid: int | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    records: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    unreadable: list[dict[str, str]] = []
    link_exclusions: list[dict[str, str]] = []
    root_norm = norm_path(project_root)

    def onerror(exc: OSError) -> None:
        path = os.path.abspath(_strip_long_prefix(getattr(exc, "filename", "") or ""))
        failures = failed if _review_related_failure(path) else skipped
        failures.append({"path": path, "error": "%s: %s" % (type(exc).__name__, exc)})

    for dirpath, dirnames, filenames in os.walk(_long_path(project_root), onerror=onerror):
        descend = []
        for name in sorted(dirnames):
            if test_artifact_dir(name) or name.casefold() == "project-999-fixture":
                continue
            child = os.path.join(dirpath, name)
            try:
                if not _is_link(child):
                    descend.append(name)
                    continue
                display = os.path.abspath(_strip_long_prefix(child))
                target = os.path.realpath(_strip_long_prefix(child))
                target_norm = norm_path(target)
                if not _lexists_long(target):
                    reason = "broken_link"
                elif target_norm == root_norm or target_norm.startswith(root_norm + os.sep):
                    reason = "internal_link"
                elif "reviews" in os.path.normpath(target).casefold().split(os.sep):
                    failed.append({"path": display, "error": "external_link_to_reviews: %s" % _strip_long_prefix(target)})
                    continue
                else:
                    reason = "external_link"
                link_exclusions.append({"path": display, "target": _strip_long_prefix(target), "error": reason})
            except OSError as exc:
                onerror(exc)
        dirnames[:] = descend
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            snapshot = None
            is_guard = name.startswith(".review-send-") and name.endswith(".lock")
            try:
                if name.endswith(".review.json"):
                    snapshot = _read_json_snapshot(path)
                    entry = _result_record("receipt", path, project_id, project_root, snapshot)
                elif ".attempt-" in name and name.endswith(".json"):
                    entry = _result_record("attempt", path, project_id, project_root, _read_json_snapshot(path))
                elif is_guard:
                    entry = _lock_record(path, project_id, project_root, skip_pid)
                else:
                    continue
                if entry is not None:
                    records.append(entry)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                if isinstance(exc, FileNotFoundError) and is_guard:
                    continue
                item = {"path": os.path.abspath(_strip_long_prefix(path)), "error": f"{type(exc).__name__}: {exc}"}
                if snapshot is not None:
                    item["fault_sha256"] = hashlib.sha256(snapshot[0]).hexdigest()
                unreadable.append(item)
                records.append(dict(item, kind="unreadable", project_id=project_id, project_root=project_root))
    _classify(records, canonical)
    scope = {"project_id": project_id, "project_root": project_root, "canonical": canonical}
    coverage = coverage_entry(scope, failed, skipped, unreadable, link_exclusions)
    return records, coverage


def coverage_summary(coverage: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {key: coverage.get(key) is True for key in ("complete", "review_complete")}
    for name, key in (("failed", "failed_paths"), ("skipped", "skipped_paths"),
                      ("unreadable", "unreadable_paths"), ("link_exclusion", "link_exclusions")):
        rows = coverage.get(key) or []
        result[name + "_count"] = len(rows)
        result[name + "_sample"] = rows[:5]
    return result


def _scan_updates(project_root, project_id, existing, records, coverage):
    records = list(records)
    resolutions = {row.get("resolves") for row in existing if row.get("kind") == "resolution"}
    # A fresh parse of the same file is required; disappearance is never recovery.
    if coverage["complete"]:
        parsed = {norm_path(row[key]) for row in records
                  for key in ("receipt", "attempt", "lock") if isinstance(row.get(key), str)}
        for old in existing + _coverage_unreadables(existing):
            if (old.get("kind") != "unreadable" or old.get("project_id") != project_id
                    or norm_path(old.get("project_root", "")) != norm_path(project_root)
                    or old.get("entry_id") in resolutions or not isinstance(old.get("path"), str)
                    or norm_path(old["path"]) not in parsed):
                continue
            records.append(_base("resolution", old, resolves=old["entry_id"],
                                 note="same file parsed in a complete rescan"))
    for record in records:
        if record.get("kind") == "unreadable":
            record["occurrence_id"] = uuid.uuid4().hex
    prior = latest_coverage(existing, project_id, project_root)
    # Coverage is a state transition, not a set: A -> B -> A must retain the last A.
    if prior is None or _fingerprint({k: v for k, v in prior.items() if k != "scan_id"}) != _fingerprint(coverage):
        coverage["scan_id"] = uuid.uuid4().hex
        records.append(coverage)
    return records


def _current_scan_rows(records):
    # Owners can release or replace a guard between discovery and registration.
    return [row for row in records if row["kind"] != "lock" or _same_lock_generation(row)]


def _scan_summary(project_root, project_id, added, coverage, *, read_only=False):
    return {"project_id": project_id, "project_root": project_root,
            ("would_append" if read_only else "appended"): len(added),
            "kinds": dict(Counter(entry["kind"] for entry in added)), "coverage": coverage_summary(coverage)}


def _same_lock_generation(row):
    try:
        info = os.stat(_long_path(row["lock"]))
        return (info.st_mtime_ns == row["lock_mtime_ns"] and info.st_size == row["lock_size"]
                and _file_sha256(row["lock"]) == row["lock_sha256"])
    except FileNotFoundError:
        return False


def _known_roots(entries, scope):
    roots: dict[str, str] = {}
    for row in entries:
        if (row.get("project_id") == scope["project_id"]
                and norm_path(row["project_root"]) == norm_path(scope["project_root"])
                and row.get("kind") == "coverage"
                and norm_path(row.get("canonical") or os.path.join(
                    row["project_root"], "01-资料", "reviews")) != norm_path(scope["canonical"])):
            raise HistoryReconciliationError("authority directory changed after ledger history; explicit migration is required")
    prior_roots = {norm_path(row["project_root"]) for row in entries
                   if row.get("project_id") == scope["project_id"]
                   and row.get("kind") in {"receipt", "send_intent", "attempt"}}
    if prior_roots and norm_path(scope["project_root"]) not in prior_roots:
        raise HistoryReconciliationError("project copy or root migration requires explicit reconciliation with existing identity history")
    if not is_offline_fixture_path(scope["project_root"]):
        for row in entries:
            if (norm_path(row["project_root"]) == norm_path(scope["project_root"])
                    and row.get("project_id") != scope["project_id"]):
                raise HistoryReconciliationError("project identity changed after ledger history; explicit migration is required")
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
