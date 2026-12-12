"""Reconcile recorded history and determine blocking conditions."""
from __future__ import annotations
import hashlib
import os
import re
from typing import Any
from review_paths import _ordinary_unlinked_file, _read_json_snapshot, norm_path, project_root_for_path
from review_receipt import inspect_receipt
from review_recovery_evidence import RELEASED_RESOLUTIONS, _normal_release_valid, _send_recovery_valid
from review_resolutions import _deadlock_resolution_valid, _fixture_correction_valid
from review_rules import REFERENCE_MD, load_checklist
from review_scan import (
    _active_resolutions, _coverage_unreadables, _lock_receipt_matches, _receipt_dir, _receipt_exists,
    _receipt_key, latest_coverage,
)
from review_store import OWN_SEND_FILES, _owns_send_guard


def _coordinates(row):
    return row.get("cycle", 1), row.get("revision", 1), row["round"]


def _latest_receipts(records):
    latest = max(map(_coordinates, records))
    return latest, [row for row in records if _coordinates(row) == latest]


def _cancelled_intents(entries):
    return {row.get("resolves") for row in entries if row.get("resolution_type") in {
        "claim_cancelled_before_transport", "intent_confirmed_not_sent"}}


def _transport_cancelled(rows):
    """Claims cancelled before any transport; budget and lock state use only this subset."""
    return {row.get("resolves") for row in rows
            if row.get("resolution_type") == "claim_cancelled_before_transport"}


def verified_cycle_aliases(entries, project_id, point):
    parents = {}
    receipts = [row for row in entries if row["kind"] == "receipt"
                and row["project_id"] == project_id and row["point"] == point
                and row.get("classification") == "canonical_receipt"]
    candidates = [row for row in receipts if re.fullmatch(r".+__c\d+", row["review_id"], re.IGNORECASE)]
    if not candidates:
        return parents
    _, checks = load_checklist(point, REFERENCE_MD)
    by_hash = {(row["receipt_sha256"], norm_path(row["receipt"])): row for row in receipts}
    links = {}
    for row in sorted(candidates, key=lambda r: int(r["review_id"].rsplit("__", 1)[1][1:])):
        derived = re.fullmatch(r"(.+)__c(\d+)", row["review_id"], re.IGNORECASE)
        try:
            raw, data = _read_json_snapshot(row["receipt"])
            if hashlib.sha256(raw).hexdigest() != row["receipt_sha256"]:
                continue
            link = data.get("new_cycle") or {}
            prior = by_hash[(link["source_receipt_sha256"], norm_path(link["source_receipt"]))]
            parent_cycle = int(derived[2]) - 1
            parent_id = derived[1] if parent_cycle == 1 else f"{derived[1]}__c{parent_cycle}"
            if (parent_cycle >= 1 and row.get("cycle") == int(derived[2])
                    and link.get("previous_cycle") == parent_cycle and link.get("cycle") == row["cycle"]
                    and prior["review_id"].casefold() == parent_id.casefold()
                    and (parent_cycle == 1 or prior["receipt_sha256"] in links)
                    and prior.get("cycle", 1) == parent_cycle
                    and norm_path(prior["project_root"]) == norm_path(row["project_root"])):
                prior_raw, _ = _read_json_snapshot(prior["receipt"])
                if hashlib.sha256(prior_raw).hexdigest() != prior["receipt_sha256"]:
                    continue
                source = inspect_receipt(prior["receipt"], len(checks), raw=prior_raw)["receipt"]
                child = inspect_receipt(row["receipt"], len(checks), raw=raw)["receipt"]
                if (source["report"] is not None and source["binding"]["review_id"] == prior["review_id"]
                        and child["binding"]["review_id"] == row["review_id"]
                        and source["binding"]["point"] == child["binding"]["point"] == point):
                    links[row["receipt_sha256"]] = prior["receipt_sha256"]
                    parents[row["review_id"]] = derived[1]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return parents


def history_for(entries: list[dict[str, Any]], project_id: str, review_id: str,
                point: int) -> list[dict[str, Any]]:
    aliases = verified_cycle_aliases(entries, project_id, point)
    canonical_id = aliases.get(review_id, review_id)
    return [entry for entry in entries if entry.get("kind") != "coverage"
            and entry.get("project_id") == project_id
            and aliases.get(entry.get("review_id"), entry.get("review_id")) == canonical_id
            and entry.get("point") == point]


def _coverage_settled(coverage: dict[str, Any] | None, cleared_paths: set[str], isolated=()) -> bool:
    """不可解析路径已逐条解除后，该次扫描不再算“待修复的不完整扫描”。"""
    if coverage is None or coverage.get("failed_paths") or coverage.get("skipped_paths"):
        return False
    items = coverage.get("unreadable_paths") or []
    return bool(items) and all(isinstance(item, dict) and isinstance(item.get("path"), str)
        and (norm_path(item["path"]) in cleared_paths
             or (norm_path(item["path"]), item.get("fault_sha256")) in isolated) for item in items)


def _fault_owner(fault, entries):
    path, expected = fault.get("path"), fault.get("fault_sha256")
    if not path or not expected or not _ordinary_unlinked_file(path):
        return None
    try:
        raw, data = _read_json_snapshot(path)
        if hashlib.sha256(raw).hexdigest() != expected or data.get("unattended"):
            return None
        pack = data["pack"]["path"]
        binding = data["binding"]
        if norm_path(pack + ".review.json") != norm_path(path):
            return None
        owners = {(row["review_id"], row["point"]) for row in entries
                  if row["kind"] == "send_intent" and not row.get("request_type")
                  and row.get("intent_id") == data["intent_id"]
                  and row["project_id"] == fault["project_id"]
                  and norm_path(row["project_root"]) == norm_path(fault["project_root"])
                  and row["review_id"] == binding["review_id"] and row["point"] == binding["point"]
                  and row["pack_sha256"] == binding["pack_sha256"]
                  and norm_path(row["pack"]) == norm_path(pack)}
        return next(iter(owners)) if len(owners) == 1 else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _send_state(entries, group, receipts, deadlock_cleared):
    valid_recovered, invalid_recovered = [], []
    for row in group:
        if row.get("resolution_type") == "send_lock_recovered":
            (valid_recovered if _send_recovery_valid(row, entries) else invalid_recovered).append(row)
    resolutions = {entry.get("resolves") for entry in entries if entry.get("kind") == "resolution"
                   and entry.get("resolution_type") not in RELEASED_RESOLUTIONS}
    recovered_ids = {row["resolves"] for row in valid_recovered}
    resolutions.update(recovered_ids)
    intents = [entry for entry in group if entry.get("kind") == "send_intent"]
    resolved_intents = [row["intent_id"] for row in receipts if row.get("intent_id")]
    unresolved_intents = [row for row in intents if row.get("entry_id") not in resolutions
                          and row.get("intent_id") not in resolved_intents]
    unknown_locks = []
    for lock in group:
        if lock.get("kind") != "lock" or lock.get("entry_id") in deadlock_cleared:
            continue
        if (_owns_send_guard(lock.get("lock", ""), lock.get("guard_id"))
                and lock.get("lock_sha256") == OWN_SEND_FILES[norm_path(lock["lock"])][0]):
            continue
        if _normal_release_valid(lock, group) or lock.get("entry_id") in recovered_ids:
            continue
        if not any(_lock_receipt_matches(lock, receipt) for receipt in receipts):
            unknown_locks.append(lock)
    cancelled_before_send = _transport_cancelled(group)
    replaced = {row.get("replaces_unknown_intent") for row in intents if row["entry_id"] not in cancelled_before_send}
    pending_ids = {row["entry_id"] for row in intents if row["entry_id"] not in replaced}
    pending_replacements = [row for row in valid_recovered
                            if row.get("prior_outcome") == "unknown"
                            and row["resolves"] in pending_ids]
    return {"pending_replacements": pending_replacements, "unresolved_intents": unresolved_intents,
            "unknown_locks": unknown_locks, "invalid_lock_recoveries": invalid_recovered}, resolutions


def summarize(entries: list[dict[str, Any]], project_id: str, review_id: str,
              point: int, canonical: str) -> dict[str, Any]:
    group = history_for(entries, project_id, review_id, point)
    canonical_real = norm_path(canonical)
    # 每次汇总都重新校验审核记录，证据被删或改写即恢复阻塞。
    clearances = _active_resolutions(entries, "deadlock_cleared", "revoke_deadlock")
    valid_clearances = [row for row in clearances if _deadlock_resolution_valid(row, entries)]
    deadlock_cleared = {row.get("resolves") for row in valid_clearances}
    cleared_coverage_roots = {
        norm_path(row["coverage_root"]) for row in valid_clearances
        if isinstance(row.get("coverage_root"), str)}
    # 历史 coverage 会把同一路径派生为另一条记录；按路径判定解除，避免逐条重复审核。
    entries_with_unreadables = entries + _coverage_unreadables(entries)
    cleared_unreadable_paths = {
        norm_path(entry["path"]) for entry in entries_with_unreadables
        if entry.get("entry_id") in deadlock_cleared and isinstance(entry.get("path"), str)}
    isolated = {(norm_path(row["path"]), row["fault_sha256"])
                for row in entries_with_unreadables
                if row.get("kind") == "unreadable" and row.get("project_id") == project_id
                and row.get("fault_sha256")
                and (owner := _fault_owner(row, entries)) is not None and owner != (review_id, point)}
    invalid_corrections = []
    corrected = set()
    for correction in _active_resolutions(group, "false_fixture", "revoke_fixture"):
        target = next((row for row in group if row.get("entry_id") == correction.get("resolves") and row.get("kind") == "receipt"), None)
        if target is not None and _fixture_correction_valid(target, correction, canonical_real, entries):
            corrected.add(target["entry_id"])
        else:
            invalid_corrections.append(correction)
    receipts = [entry for entry in group if entry.get("kind") == "receipt"
                and entry.get("entry_id") not in corrected]
    canonical_receipts = [entry for entry in receipts if _receipt_dir(entry) == canonical_real]
    existing_canonical_keys = {
        _receipt_key(entry) for entry in canonical_receipts if _receipt_exists(entry)
    }
    missing_receipts = [
        entry for entry in receipts
        if entry["entry_id"] not in deadlock_cleared
        and not _receipt_exists(entry) and _receipt_key(entry) not in existing_canonical_keys
    ]
    canonical_keys = {_receipt_key(entry) for entry in canonical_receipts}
    duplicate_copies, outside_receipts = [], []
    for entry in receipts:
        if entry["entry_id"] in deadlock_cleared or _receipt_dir(entry) == canonical_real:
            continue
        duplicate = entry.get("classification") == "duplicate_copy" or _receipt_key(entry) in canonical_keys
        (duplicate_copies if duplicate else outside_receipts).append(entry)
    locks, resolutions = _send_state(entries, group, receipts, deadlock_cleared)
    scope_root = project_root_for_path(canonical_real) or os.path.dirname(os.path.dirname(canonical_real))
    normalized_scope_root = norm_path(scope_root)
    coverage = latest_coverage(entries, project_id, scope_root)
    review_complete = False
    if coverage is not None:
        value = coverage.get("review_complete")
        # 只剩已逐条解除的不可解析项，或该根已显式解除，就按可复核处理。
        forced = (_coverage_settled(coverage, cleared_unreadable_paths, isolated)
                  or normalized_scope_root in cleared_coverage_roots)
        review_complete = (
            coverage.get("scan_version") == 2
            and (coverage.get("complete") is True or forced)
            and (value is True or value is None or forced))
    roots = {norm_path(entry["project_root"]) for entry in entries
             if entry.get("project_id") == project_id and isinstance(entry.get("project_root"), str)}
    roots.add(normalized_scope_root)
    incomplete_roots = []
    for root in sorted(roots - cleared_coverage_roots):
        root_coverage = coverage if root == normalized_scope_root else latest_coverage(entries, project_id, root)
        if not _coverage_settled(root_coverage, cleared_unreadable_paths, isolated) and (
                root_coverage is None or root_coverage.get("complete") is not True
                or root_coverage.get("scan_version") != 2):
            incomplete_roots.append(root)
    project_unreadable = [
        entry for entry in entries_with_unreadables
        if entry.get("kind") == "unreadable" and entry.get("project_id") == project_id
        and entry.get("entry_id") not in resolutions
        and entry.get("entry_id") not in deadlock_cleared
        and (norm_path(entry["path"]), entry.get("fault_sha256")) not in isolated
        and not (isinstance(entry.get("path"), str)
                 and norm_path(entry["path"]) in cleared_unreadable_paths)
    ]
    return {
        "group": [entry for entry in group if entry.get("entry_id") not in corrected], "canonical_receipts": canonical_receipts,
        **locks,
        "outside_receipts": outside_receipts, "duplicate_copies": duplicate_copies,
        "missing_receipts": missing_receipts,
        "invalid_fixture_corrections": invalid_corrections,
        "attempts": [entry for entry in group if entry.get("kind") == "attempt"],
        "unreadable": project_unreadable,
        "coverage": coverage,
        "coverage_complete": bool(coverage is not None and coverage.get("complete") is True),
        "coverage_review_complete": review_complete and not incomplete_roots,
        "incomplete_roots": incomplete_roots,
    }


def blocking_reason(summary: dict[str, Any], *, replaces_unknown=None) -> tuple[str, str, dict[str, Any]] | None:
    if summary.get("invalid_lock_recoveries"):
        return ("review_history", "发送锁恢复证据已失效或被撤销；核对原恢复记录，不得自动重发",
                {"ledger_entries": summary["invalid_lock_recoveries"]})
    if summary.get("invalid_fixture_corrections"):
        return ("review_history", "测试夹具纠错绑定已失效；重新核查原文件和证据", {"ledger_entries": summary["invalid_fixture_corrections"]})
    if summary["unreadable"]:
        paths = [entry.get("path") or entry.get("receipt") for entry in summary["unreadable"]]
        return ("ledger", "复核历史中有无法解析的记录，不能当作没有历史: %s" % ", ".join(str(p) for p in paths),
                {"ledger_entries": summary["unreadable"]})
    for key, field, message in (
        ("missing_receipts", "receipt", "台账记录的回执已不在原路径: %s；先人工核对是否搬迁，不得直接重发"),
        ("outside_receipts", "receipt", "该对象已有复核回执在权威目录之外: %s；不得直接重发，先人工核对并归位"),
        ("unresolved_intents", "entry_id", "该对象有未完成的发送意图，可能已请求上游: %s；先核查回执或 --ledger-backfill，确认未送出后用 --resolve-ledger <entry_id> --ledger-note <依据> 解除"),
        ("unknown_locks", "lock", "该对象有来源不明的历史发送锁: %s；核查后归位，不得盲删重送"),
    ):
        if rows := summary[key]:
            details = ", ".join(str(row.get(field)) for row in rows)
            return "review_history", message % details, {"ledger_entries": rows}
    if not summary["coverage_review_complete"]:
        return ("review_scope",
                "项目复核历史扫描不完整，不能当作没有历史记录；修复访问后重跑 --ledger-backfill",
                {"coverage": summary["coverage"], "incomplete_roots": summary["incomplete_roots"]})
    pending = summary.get("pending_replacements", [])
    if pending and (len(pending) != 1 or pending[0]["resolves"] != replaces_unknown):
        return ("replacement_pending", "旧发送终态未知；仅可按原授权补做绑定的一次请求",
                {"ledger_entries": pending})
    return None
