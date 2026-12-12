# -*- coding: utf-8 -*-
"""跨目录复核台账：按项目身份、review_id 与复核点记录发送历史。

只追加，不修改回执、复核包或项目原件。
台账默认位于用户目录，避免整项目复制或搬迁后看不到历史。
"""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import os
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from review_claim import (
    _check_no_saved_response, _claim_revision, _round_conflict, _validate_claim_baseline,
    _validate_version_claim, check_replacement, pack_reserved, validate_continuation, validate_first_send,
    validate_progress_baseline, validate_task_authority, validate_version_predecessor,
)
import review_evidence
from review_task import validate_recipient
from review_history import blocking_reason, history_for, summarize, verified_cycle_aliases
from review_paths import (
    HistoryReconciliationError, LEDGER_ENV, LEDGER_NAME, PRUNE_DIRS, TEST_PRUNE_DIRS, _aware_epoch, _bound_file,
    _bound_snapshot, _file_sha256, _long_path, _ordinary_unlinked_file, _pid_started_at, _publish_json_link, _read_json,
    _read_json_snapshot, _same_project_file, _strip_long_prefix, canonical_reviews, default_ledger_home, guard_path,
    is_offline_fixture_path, is_project_dir, ledger_path, norm_path, project_identity, project_root_for_path,
    pruned_dir, test_artifact_dir, utc_now, validate_scope, verify_ledger_scope,
)
from review_recovery_evidence import (
    RELEASED_RESOLUTIONS, _read_recovery_evidence, _recovery_ids, _send_recovery_valid, _unknown_request,
)
from review_resolutions import (
    DEADLOCK_CATEGORIES, DEADLOCK_KINDS, DEADLOCK_SCHEMA, _deadlock_target_keys, deadlock_attestation_template,
    fixture_attestation_template, recovery_target, resolve_deadlock, resolve_false_receipt,
    resolve_reviewed_fixture, revoke_deadlock_resolution, revoke_false_receipt_resolution,
)
from review_recovery_evidence import recovery_artifacts
from review_scan import (
    _current_scan_rows, _known_roots, _lock_record, _object_key, _result_record, _scan_summary, _scan_updates,
    coverage_summary, find_project_roots, latest_coverage, scan_project,
)
from review_store import (
    KINDS, LEDGER_LEASES, LOCK_WAIT_SECONDS, OWN_SEND_FILES, OWN_SEND_GUARDS, SCHEMA, _acquire, _append_locked,
    _base, _fingerprint, _locked, _new_rows, _owns_send_guard, _release_ledger, _send_diagnostics, _writable_ledger,
    append_entries, append_snapshot, attempt_entry, bind_authoritative_ledger, check_authoritative_ledger, coverage_entry,
    read_entries, receipt_entry, review_binding_sha256, send_intent, subject_key,
)

__all__ = (
    'DEADLOCK_CATEGORIES', 'DEADLOCK_KINDS', 'DEADLOCK_SCHEMA', 'HistoryReconciliationError', 'KINDS',
    'LEDGER_ENV', 'LEDGER_LEASES', 'LEDGER_NAME', 'LOCK_WAIT_SECONDS', 'OWN_SEND_FILES', 'OWN_SEND_GUARDS',
    'PRUNE_DIRS', 'RELEASED_RESOLUTIONS', 'SCHEMA', 'TEST_PRUNE_DIRS', '_acquire', '_append_locked',
    '_aware_epoch', '_base', '_bound_file', '_bound_snapshot', '_deadlock_target_keys', '_file_sha256',
    '_lock_record', '_long_path', '_object_key', '_ordinary_unlinked_file', '_pid_started_at', '_read_json',
    '_read_json_snapshot', '_release_ledger', '_same_project_file', '_strip_long_prefix', '_unknown_request',
    'append_entries', 'attempt_entry', 'backfill', 'bind_authoritative_ledger', 'blocking_reason',
    'canonical_reviews', 'check_authoritative_ledger', 'check_replacement', 'claim_send', 'coverage_entry',
    'coverage_summary', 'create_send_guard', 'deadlock_attestation_template', 'default_ledger_home',
    'find_project_roots', 'fixture_attestation_template', 'history_for', 'is_offline_fixture_path',
    'is_project_dir', 'latest_coverage', 'ledger_path', 'norm_path', 'pack_reserved', 'preflight',
    'preview_history', 'project_identity', 'project_root_for_path', 'pruned_dir', 'read_entries',
    'receipt_entry', 'recover_send_lock', 'recovery_target', 'refreshed_history', 'release_send_guard',
    'resolve_deadlock', 'resolve_false_receipt', 'resolve_intent', 'resolve_reviewed_fixture',
    'review_binding_sha256', 'revoke_deadlock_resolution', 'revoke_false_receipt_resolution',
    'revoke_send_recovery', 'scan_and_register', 'scan_project', 'send_intent',
    'send_lock_recovery_template', 'subject_key', 'summarize', 'test_artifact_dir', 'utc_now',
    'validate_continuation', 'validate_first_send', 'validate_progress_baseline', 'validate_recipient',
    'validate_scope', 'validate_task_authority', 'validate_version_predecessor', 'verified_cycle_aliases',
    'verify_ledger_scope',
)


def claim_send(home: str | None, scope: dict[str, str], binding: dict[str, Any],
               pack: str, cycle: int, allow_existing_receipt: bool = False,
               previous_path: str | None = None,
               recovered_previous: bool = False, *, unattended_round: int | None = None,
               task_approval: str | None = None, task_timeout: int = 1200,
               task_round: int | None = None, version_review: bool = False,
               replaces_unknown: str | None = None,
               output_cap: int | None = None, effective_baseline=None, recovery_proof=None) -> dict[str, Any]:
    """Atomically check history and claim the object before any model request."""
    verify_ledger_scope(home, scope["project_root"])
    path = ledger_path(home)
    with refreshed_history(home, scope, claim=True) as entries:
        if isinstance(entries, str):
            return {"claimed": False, "reason": ("review_history", entries, {}), "summary": {}}
        summary = summarize(entries, scope["project_id"], binding["review_id"],
                            binding["point"], scope["canonical"])
        if pack_reserved(entries, pack):
            reason = "review_history", "review package path is already reserved by review history", {}
            return {"claimed": False, "reason": reason, "summary": summary}
        if replaces_unknown:
            check_replacement(summary, replaces_unknown, binding, pack, task_approval, output_cap)
        blocked = blocking_reason(summary, replaces_unknown=replaces_unknown)
        if blocked is not None:
            return {"claimed": False, "reason": blocked, "summary": summary}
        authority = {}
        if task_approval:
            if unattended_round is not None or type(task_round) is not int or task_round < 1:
                raise ValueError("invalid task review round")
            authority = validate_task_authority(entries, scope, binding, task_approval, task_timeout,
                                                version_review, replaces_unknown)
        if "review_evidence_context" in binding:
            import review_evidence_context
            if not task_approval:
                raise ValueError("review evidence context requires an active task approval at claim")
            review_evidence_context.load(binding, scope, previous_path=previous_path, entries=entries)
        validate_progress_baseline(binding, has_baseline=bool(previous_path) and not version_review)
        previous = _read_json(previous_path) if previous_path else None
        revision_value = _claim_revision(binding, previous, version_review)
        if version_review:
            _validate_version_claim(summary, binding, scope, pack, previous_path, cycle, task_timeout)
        else:
            blocked = _round_conflict(
                entries, summary, scope, binding, cycle, revision_value, previous_path, previous,
                allow_existing_receipt=allow_existing_receipt, recovered_previous=recovered_previous,
                unattended_round=unattended_round)
            if blocked is not None:
                return {"claimed": False, "reason": blocked, "summary": summary}
            if allow_existing_receipt and unattended_round is None:
                _validate_claim_baseline(home, summary, binding, previous_path, cycle, effective_baseline, recovery_proof)
            if (allow_existing_receipt and not recovered_previous and not task_approval
                    and previous.get("binding", {}).get("task_approval")):
                raise ValueError("an approved task cannot continue through the manual remediation entry")
        entry = send_intent(scope, binding, pack, cycle,
                            revision=revision_value if "version" in binding else None)
        entry.update(authority)
        if task_approval and output_cap is not None:
            entry["recovery_request"] = {"binding": binding, "max_output_tokens": output_cap}
        if replaces_unknown:
            entry["replaces_unknown_intent"] = replaces_unknown
        baseline = effective_baseline if effective_baseline is not None else previous
        round_number = 1
        if unattended_round is not None:
            round_number = unattended_round
        elif baseline and not version_review:
            round_number = baseline["round"] + 1
        entry["diagnostics"] = _send_diagnostics(pack, binding, round_number)
        added = _append_locked(home, path, [entry])
        if not added:
            raise ValueError("version send intent was not recorded" if version_review else "发送意图未写入台账；不发送")
        return {"claimed": True, "entry": added[0], "summary": summary}


def scan_and_register(project_root: str, project_id: str, canonical: str,
                      home: str | None, skip_pid: int | None = None) -> dict[str, Any]:
    verify_ledger_scope(home, project_root)
    path = ledger_path(home)
    records, coverage = scan_project(project_root, project_id, canonical, skip_pid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _locked(path, missing_ok=True):
        return _register_scan_locked(project_root, project_id, read_entries(home), path, records, coverage)


def _register_scan_locked(project_root, project_id, entries, path, records, coverage):
    records = _scan_updates(project_root, project_id, entries, _current_scan_rows(records), coverage)
    added = append_snapshot(path, entries, records)
    entries.extend(added)
    return _scan_summary(project_root, project_id, added, coverage)


def preflight(home: str | None, scope: dict[str, str], review_id: str, point: int, *, read_only=False) -> dict[str, Any]:
    if read_only:
        return _preview_summary(home, scope, review_id, point)[1]
    with refreshed_history(home, scope) as entries:
        return summarize(entries, scope["project_id"], review_id, point, scope["canonical"])


def _preview_summary(home, scope, review_id, point):
    entries = preview_history(home, scope)
    return entries, summarize(entries, scope["project_id"], review_id, point, scope["canonical"])


def preview_history(home, scope):
    check_authoritative_ledger(home, scope)
    entries = read_entries(home)
    for root in _known_roots(entries, scope):
        records, coverage = scan_project(root, scope["project_id"], canonical_reviews(root), os.getpid())
        updates = _scan_updates(root, scope["project_id"], entries, records, coverage)
        for row in _new_rows(entries, updates):
            entries.append(dict(row, created_at=utc_now(), schema=SCHEMA))
    return entries


@contextmanager
def refreshed_history(home, scope, *, claim=False):
    check_authoritative_ledger(home, scope)
    path = _writable_ledger(home)
    for _ in range(3):
        try:
            with _locked(path):
                roots = _known_roots(read_entries(home), scope)
        except HistoryReconciliationError as exc:
            if not claim:
                raise
            yield str(exc)
            return
        snapshots = [(root, *scan_project(root, scope["project_id"], canonical_reviews(root), os.getpid()))
                     for root in roots]
        with _locked(path):
            try:
                entries = read_entries(home)
                current = _known_roots(entries, scope)
            except HistoryReconciliationError as exc:
                if not claim:
                    raise
                yield str(exc)
                return
            if current != roots:
                continue
            check_authoritative_ledger(home, scope)
            for root, records, coverage in snapshots:
                _register_scan_locked(root, scope["project_id"], entries, path, records, coverage)
            yield read_entries(home)
            return
    raise HistoryReconciliationError("review history roots changed repeatedly during scan")


def backfill(root: str, home: str | None, *, read_only=False) -> dict[str, Any]:
    projects = find_project_roots(root)
    if not projects:
        raise ValueError("未找到项目目录；请给出 project-<编号>-* 项目或包含项目的上级目录")
    results = []
    for project in projects:
        project_id, canonical = project_identity(project), canonical_reviews(project)
        if not read_only:
            results.append(scan_and_register(project, project_id, canonical, home))
            continue
        verify_ledger_scope(home, project)
        records, coverage = scan_project(project, project_id, canonical)
        existing = read_entries(home)
        updates = _scan_updates(project, project_id, existing, _current_scan_rows(records), coverage)
        added = list(_new_rows(existing, updates))
        results.append(_scan_summary(project, project_id, added, coverage, read_only=True))
    return {"root": norm_path(root), "ledger": ledger_path(home), "projects": results,
            **({"read_only": True} if read_only else {})}


def register_stop(terminal_path, approval_path, home):
    from review_receipt import _validate_receipt_data, open_bytes
    from review_rules import REFERENCE_MD, load_checklist
    from review_task import approval_record, approval_version, identity, timestamp

    terminal_raw = open_bytes(terminal_path)
    terminal = json.loads(terminal_raw)
    link = terminal["review"]["receipt"]
    receipt_raw = open_bytes(link["path"])
    receipt = json.loads(receipt_raw)
    binding = receipt["binding"]
    files = review_evidence._file_index(binding["files"])
    approval = binding["task_approval"]
    if identity(approval["path"]) != identity(approval_path):
        raise ValueError("task stop requires the approval of the final receipt")
    task, approval_sha, _, _ = approval_record(approval_path, files, approval["sha256"])
    if approval_version(task) == 2:
        raise ValueError("end v2 authorization with review_task.py revoke or a superseding event")
    _, items = load_checklist(binding["point"], REFERENCE_MD)
    _validate_receipt_data(receipt, len(items))
    observed = timestamp(terminal["observed_at"])
    received = timestamp(receipt["created_at"])
    if (review_evidence.sha(receipt_raw) != link["sha256"] or receipt["review_counted"] is not True
            or approval["task_id"] != task["task_id"] or approval["mode"] != task["mode"]
            or terminal["task_id"] != task["task_id"]
            or terminal.get("terminal_for_current_user_authorization") is not True
            or not isinstance(terminal["status"], str) or not terminal["status"].strip()
            or not received <= observed <= dt.datetime.now(dt.timezone.utc)):
        raise ValueError("task terminal record does not match the final counted receipt and approval")
    scope = validate_scope(receipt["pack"]["path"], binding)
    if scope["project_id"] != task["project_id"]:
        raise ValueError("task terminal record belongs to another project")
    check_authoritative_ledger(home, scope)
    with refreshed_history(home, scope) as entries:
        group = summarize(entries, scope["project_id"], binding["review_id"], binding["point"],
                                 scope["canonical"])["canonical_receipts"]
        latest = max(group, key=lambda row: (row.get("revision", 1), row["round"], row["created_at"]), default=None)
        if (latest is None or latest["receipt_sha256"] != link["sha256"]
                or open_bytes(link["path"]) != receipt_raw or open_bytes(terminal_path) != terminal_raw):
            raise ValueError("task terminal record needs the latest canonical receipt and stable evidence")
        value = _base("resolution", scope, binding["review_id"], binding["point"],
            resolution_type="task_authorization_ended", task_id=task["task_id"], task_started_at=task["started_at"],
            task_approval_sha256=approval_sha, receipt_sha256=link["sha256"],
            evidence_source=os.path.abspath(terminal_path), evidence_sha256=review_evidence.sha(terminal_raw))
        _append_locked(home, ledger_path(home), [value])
    return task["task_id"]


def resolve_intent(home: str | None, entry_id: str, note: str,
                   receipt_path: str | None = None) -> dict[str, Any]:
    path = _writable_ledger(home)
    with _locked(path, missing_ok=True):
        entries = read_entries(home)
        target = next((entry for entry in entries if entry.get("entry_id") == entry_id), None)
        if target is None or target.get("kind") != "send_intent":
            raise ValueError("未找到发送意图")
        if not receipt_path and (target.get("task_approval_sha256") or target.get("request_type")
                or any(row.get("intent_id") == target["intent_id"] and row["kind"] in {"attempt", "receipt"}
                       or row.get("replaces_unknown_intent") == entry_id
                       or row.get("resolution_type") == "send_lock_recovered" and row.get("resolves") == entry_id
                       for row in entries)):
            raise ValueError("a native request cannot be marked unsent by a note; inspect the bound send evidence")
        extra = {}
        if receipt_path:
            snapshot = _read_json_snapshot(receipt_path)
            _, data = snapshot
            pack = data.get("pack") if isinstance(data, dict) else None
            report = data.get("report") if isinstance(data, dict) else None
            round_number = data.get("round") if isinstance(data, dict) else None
            if (not isinstance(data, dict) or data.get("schema") != "research-session/review/v1"
                    or data.get("intent_id") is not None or "report" not in data
                    or type(round_number) is not int or round_number not in (0, 1, 2)
                    or data.get("unattended") is not None
                    or (report is not None and (not isinstance(report, dict) or round_number == 0))
                    or not isinstance(pack, dict) or not isinstance(pack.get("path"), str)
                    or type(pack.get("before_bytes")) is not int or pack["before_bytes"] <= 0
                    or not isinstance(pack.get("after_sha256"), str)):
                raise ValueError("历史回执结构无效或已绑定其他发送意图")
            content = Path(pack["path"]).read_bytes()
            if (hashlib.sha256(content).hexdigest() != pack["after_sha256"]
                    or hashlib.sha256(content[:pack["before_bytes"]]).hexdigest() != target.get("pack_sha256")):
                raise ValueError("历史回执绑定的包内容或摘要已改变")
            actual = _result_record("receipt", receipt_path, target["project_id"], target["project_root"], snapshot)
            same = (_object_key(actual) == _object_key(target)
                    and actual.get("pack_sha256") == target.get("pack_sha256")
                    and actual.get("cycle", 1) == target.get("cycle", 1))
            recorded = any(row.get("kind") == "receipt" and row.get("project_id") == target["project_id"]
                           and row.get("receipt_sha256") == actual["receipt_sha256"] for row in entries)
            if not same or not recorded or _file_sha256(receipt_path) != actual["receipt_sha256"]:
                raise ValueError("回执未登记或与发送意图不匹配")
            extra = {"receipt": os.path.abspath(receipt_path), "receipt_sha256": actual["receipt_sha256"]}
        resolution = _base("resolution", target, target.get("review_id"), target.get("point"),
                           resolves=entry_id, note=note,
                           resolution_type=None if receipt_path else "intent_confirmed_not_sent", **extra)
        _append_locked(home, path, [resolution])
    return {"resolves": entry_id, "note": note, "ledger": path, **extra}


def create_send_guard(home: str | None, scope: dict[str, str], lock_path: str,
                      payload: dict[str, Any]) -> dict[str, Any]:
    """Guard creation and recovery share the ledger mutex, including the unlink window."""
    path = _writable_ledger(home)
    with _locked(path):
        verify_ledger_scope(home, scope["project_root"])
        value = dict(payload, guard_id=uuid.uuid4().hex, created_at=utc_now(),
                     project_id=scope["project_id"], project_root=scope["project_root"],
                     owner_started_at=_pid_started_at(os.getpid()),
                     pack_sha256=_file_sha256(payload["pack"]),
                     implementation_sha256={
                         role: _file_sha256(os.path.join(os.path.dirname(__file__), name))
                         for role, name in (("dispatcher", "audit_dispatch.py"), ("ledger", "review_ledger.py"))})
        pending = os.path.join(os.path.dirname(lock_path), ".review-guard-" + value["guard_id"] + ".pending")
        _publish_json_link(_long_path(lock_path), _long_path(pending), value, ensure_ascii=False)
        OWN_SEND_GUARDS[norm_path(lock_path)] = value["guard_id"]
        OWN_SEND_FILES[norm_path(lock_path)] = (_file_sha256(lock_path), os.stat(lock_path).st_mtime_ns)
        return value


def release_send_guard(home: str | None, lock_path: str, guard_id: str) -> None:
    path = ledger_path(home)
    with _locked(path):
        data = _read_json(lock_path)
        if (data.get("guard_id") != guard_id or data.get("pid") != os.getpid()
                or not _owns_send_guard(lock_path, guard_id)):
            raise ValueError("send guard generation changed; refusing cleanup")
        _release_guard_locked(home, path, lock_path, guard_id, _file_sha256(lock_path))
        OWN_SEND_GUARDS.pop(norm_path(lock_path), None)
        OWN_SEND_FILES.pop(norm_path(lock_path), None)


def _release_guard_locked(home, path, lock_path, guard_id, lock_sha):
    if _file_sha256(lock_path) != lock_sha:
        raise ValueError("send guard changed before release")
    registered = [row for row in read_entries(home) if row["kind"] == "lock"
                  and row.get("guard_id") == guard_id and row.get("lock_sha256") == lock_sha
                  and norm_path(row["lock"]) == norm_path(lock_path)]
    archive = os.path.join(os.path.dirname(lock_path), ".released-send-" + lock_sha + ".json")
    if registered:
        _publish_recovery_snapshot(lock_path, archive, lock_sha)
        _append_locked(home, path, [
            _base("resolution", row, row["review_id"], row["point"],
                  resolution_type="send_guard_release_prepared", resolves=row["entry_id"],
                  guard_id=guard_id, lock_sha256=lock_sha,
                  lock_mtime_ns=row["lock_mtime_ns"], lock_size=row["lock_size"], archive=archive)
            for row in registered])
    os.unlink(_long_path(lock_path))
    _append_locked(home, path, [
        _base("resolution", row, row["review_id"], row["point"],
              resolution_type="send_guard_released", resolves=row["entry_id"],
              guard_id=guard_id, lock_sha256=lock_sha) for row in registered])


def _recovery_snapshot(home: str | None, entry_id: str, *, archived_lock: str | None = None,
                       expected_lock: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    entries = read_entries(home)
    target = next((row for row in entries if row["entry_id"] == entry_id and row["kind"] == "lock"), None)
    if target is None:
        raise ValueError("registered send lock not found")
    root = target["project_root"]
    verify_ledger_scope(home, root)
    if is_offline_fixture_path(root):
        raise ValueError("ordinary send recovery cannot operate on unattended fixtures")
    pack, lock_path = target["pack"], target["lock"]
    canonical = canonical_reviews(root)
    if (project_identity(root) != target["project_id"]
            or norm_path(project_root_for_path(pack) or "") != norm_path(root)
            or norm_path(os.path.dirname(pack)) != canonical
            or norm_path(lock_path) != norm_path(guard_path(canonical, target["review_id"], target["point"]))):
        raise ValueError("lock is outside its authoritative project/object")
    source = archived_lock or lock_path
    snapshot = _bound_file(source)
    info, data = os.stat(_long_path(source)), _read_json(source)
    mtime_ns = expected_lock["mtime_ns"] if archived_lock and expected_lock else info.st_mtime_ns
    snapshot["path"] = lock_path
    if (not isinstance(data, dict) or data.get("review_id") != target["review_id"]
            or type(data.get("point")) is not int or data["point"] != target["point"]
            or norm_path(data.get("pack", "")) != norm_path(pack) or data.get("unattended") is not None):
        raise ValueError("lock payload does not match its registered object")
    snapshot.update(mtime_ns=mtime_ns, size=info.st_size, guard_id=data.get("guard_id"),
                    implementation_sha256=data.get("implementation_sha256"))
    if expected_lock is not None and snapshot != expected_lock:
        raise ValueError("archived lock no longer matches the prepared snapshot")
    for key_name, actual in (("lock_sha256", snapshot["sha256"]), ("lock_mtime_ns", mtime_ns)):
        if target.get(key_name) is not None and target[key_name] != actual:
            raise ValueError("registered lock generation has changed")
    observed = []
    roots = {row["project_root"] for row in entries if row["project_id"] == target["project_id"]}
    for known_root in sorted(roots):
        records, coverage = scan_project(known_root, target["project_id"], canonical_reviews(known_root))
        if coverage["complete"] is not True or any(row["kind"] == "unreadable" for row in records):
            raise ValueError("recovery requires complete readable history at every registered root")
        observed.extend(records)
    combined = {row["entry_id"]: row for row in entries}
    for row in observed:
        row = dict(row, entry_id=_fingerprint(row))
        combined.setdefault(row["entry_id"], row)
    group = history_for(list(combined.values()), target["project_id"], target["review_id"], target["point"])
    locks = [row for row in group if row["kind"] == "lock" and
             norm_path(row.get("lock", "")) == norm_path(lock_path) and
             (row.get("lock_sha256") is None or row["lock_sha256"] == snapshot["sha256"]) and
             (row.get("lock_mtime_ns") is None or row["lock_mtime_ns"] == mtime_ns)]
    pack_snapshot_sha = _bound_file(pack)["sha256"]
    intents = [row for row in group if row["kind"] == "send_intent"
               and norm_path(row.get("pack", "")) == norm_path(pack)
               and (not data.get("pack_sha256") or row.get("pack_sha256") == data["pack_sha256"])
               and _aware_epoch(row["created_at"]) >= mtime_ns / 1e9 - 1]
    if len(intents) > 1 or not intents and not data.get("guard_id"):
        raise ValueError("send intent is absent or ambiguous for this lock generation")
    intent = intents[0] if intents else {
        "entry_id": None, "intent_id": None, "created_at": data["created_at"],
        "pack_sha256": data["pack_sha256"], "cycle": 1}
    pack_sha = intent["pack_sha256"]
    if any(row["kind"] == "send_intent" and _aware_epoch(row["created_at"]) >
           _aware_epoch(intent["created_at"]) for row in group):
        raise ValueError("a later send intent requires separate investigation")
    attempts, receipts = recovery_artifacts(group, target, intent, data)
    if not receipts and pack_snapshot_sha != pack_sha:
        raise ValueError("failed-send package changed")
    for row in observed:
        if (row["kind"] == "lock" and _object_key(row) == _object_key(target)
                and norm_path(row["lock"]) != norm_path(lock_path)):
            raise ValueError("another observed lock exists for this object")
    started = _pid_started_at(data.get("pid"))
    latest = max([_aware_epoch(intent["created_at"]),
                  *[_aware_epoch(item["created_at"]) for item in attempts]])
    if started is None:
        owner_state = "exited"
    elif started > max(mtime_ns / 1e9, latest):
        owner_state = "pid_reused"
    else:
        raise ValueError("the original owner is still alive or its identity is uncertain")
    bound = {key_name: target[key_name] for key_name in
             ("project_id", "project_root", "review_id", "point")}
    bound.update(lock_entry_ids=sorted(row["entry_id"] for row in locks),
                 intent_entry_id=intent["entry_id"], intent_id=intent["intent_id"],
                 intent_created_at=intent["created_at"],
                 cycle=intent.get("cycle", 1), pack=pack, pack_sha256=pack_sha,
                 pack_snapshot_sha256=pack_snapshot_sha,
                 lock=snapshot, attempts=sorted(attempts, key=lambda item: item["path"]),
                 receipts=sorted(receipts, key=lambda item: item["path"]))
    if not attempts and intent.get("recovery_request") and intent.get("entry_id") == _fingerprint(intent):
        bound["recovery_request"] = intent["recovery_request"]
    return dict(schema="research-session/send-lock-recovery/v1", target=bound,
                owner_state=owner_state, decision=None, outcome=None, operator="", reviewer="",
                reviewed_at=None, basis="", limitations="", review_record=None,
                upstream_confirmation=None), observed


def send_lock_recovery_template(home: str | None, entry_id: str) -> dict[str, Any]:
    with _locked(ledger_path(home)):
        return _recovery_snapshot(home, entry_id)[0]


def recover_send_lock(home: str | None, entry_id: str, evidence: str, evidence_sha256: str,
                      *, dry_run: bool = False) -> dict[str, Any]:
    with _locked(ledger_path(home)):
        value = _read_recovery_evidence(evidence, evidence_sha256)
        target = value["target"]
        if entry_id not in target["lock_entry_ids"]:
            raise ValueError("recovery assessment targets another lock entry")
        entries = read_entries(home)
        prepared = next((row for row in entries if row.get("resolution_type") == "send_lock_prepared"
                         and row.get("evidence_source") == evidence
                         and row.get("evidence_sha256") == evidence_sha256), None)
        lock_path = target["lock"]["path"]
        directory = os.path.dirname(lock_path)
        archive = os.path.join(directory, ".recovered-send-" + target["lock"]["sha256"] + ".json")
        pack_archive = os.path.join(directory, ".recovered-pack-" + target["pack_snapshot_sha256"] + ".md")
        result = dict(local_only=True, gate_passed=False, review_completed=False, archive=archive,
                      pack_archive=pack_archive,
                      owner_state=value["owner_state"], applied=not dry_run, already_completed=False)
        if prepared and any(row.get("resolution_type") == "send_lock_recovery_revoked"
                            and row.get("resolves") == prepared["recovery_id"] for row in entries):
            raise ValueError("prepared recovery was revoked")
        if prepared:
            completed = [row for row in entries if row.get("prepared_id") == prepared["entry_id"]
                         and row.get("resolution_type") == "send_lock_recovered"]
            if not all(_send_recovery_valid(row, entries, require_complete=False) for row in completed):
                raise ValueError("completed recovery has invalid or revoked evidence")
            if {row["resolves"] for row in completed} == set(_recovery_ids(target)):
                return dict(result, already_completed=True, applied=False, **(
                    {"prior_outcome": "unknown", "replacement_of": target["intent_entry_id"]}
                    if value["outcome"] == "unknown" else {}))
        lock_io = _long_path(lock_path)
        archived = os.path.isfile(_long_path(archive)) and _bound_file(archive)["sha256"] == target["lock"]["sha256"]
        if os.path.lexists(lock_io):
            fresh, observed = _recovery_snapshot(home, entry_id)
        elif prepared and archived:
            fresh, observed = _recovery_snapshot(
                home, entry_id, archived_lock=archive, expected_lock=target["lock"])
        else:
            raise ValueError("missing lock without a bound prepared recovery/archive")
        if fresh["target"] != target:
            raise ValueError("recovery snapshot changed; obtain a fresh independent assessment")
        if value["outcome"] == "unknown":
            _check_no_saved_response(target)
            intent = next(row for row in entries if row["entry_id"] == target["intent_entry_id"])
            if intent.get("request_type"):
                raise ValueError("a format request cannot itself be replaced")
            # A standing authority covers one duplicate delivery. Replacing a replacement
            # needs a supplemental authorization bound to that exact failed request, so
            # every further resend carries its own recorded confirmation.
            if intent.get("replaces_unknown_intent") and "supplemental_authorization" not in value:
                raise ValueError("a replacement can only be replaced under its own supplemental authorization")
            import review_task
            old = _unknown_request(target, confirmed_resend="supplemental_authorization" in value)["binding"]
            approval = old["task_approval"]["path"]
            scope = dict(target, canonical=canonical_reviews(target["project_root"]))
            # Finish a previously prepared local reservation even if its authority
            # has since expired. The dispatcher rechecks live authority before sending.
            if not prepared and old["task_approval"]["mode"] != "authorized":
                review_task.validate(approval, old, scope, 1, entries)
                review_task.claim_authority(approval, old, scope, entries)
            result.update(prior_outcome="unknown", replacement_of=target["intent_entry_id"])
        if dry_run:
            return result
        if prepared is None:
            _append_locked(home, ledger_path(home), observed)
            prepared = _append_locked(home, ledger_path(home), [
                _base("resolution", target, target["review_id"], target["point"],
                      resolution_type="send_lock_prepared", recovery_id=uuid.uuid4().hex,
                      evidence_source=evidence, evidence_sha256=evidence_sha256,
                      archive=archive, pack_archive=pack_archive)])[0]
        _publish_recovery_snapshot(target["pack"], pack_archive, target["pack_snapshot_sha256"])
        if not archived:
            _publish_recovery_snapshot(lock_path, archive, target["lock"]["sha256"])
        if os.path.lexists(lock_io):
            if (_bound_file(lock_path)["sha256"] != target["lock"]["sha256"]
                    or os.stat(lock_io).st_mtime_ns != target["lock"]["mtime_ns"]):
                raise ValueError("new send lock found; refusing removal")
            os.unlink(lock_io)
        resolutions = [_base("resolution", target, target["review_id"], target["point"],
                             resolution_type="send_lock_recovered", resolves=resolved,
                             prior_outcome="unknown" if value["outcome"] == "unknown" else None,
                             recovery_id=prepared["recovery_id"], prepared_id=prepared["entry_id"],
                             evidence_source=evidence, evidence_sha256=evidence_sha256,
                             archive=archive, pack_archive=pack_archive)
                       for resolved in _recovery_ids(target)]
        _append_locked(home, ledger_path(home), resolutions)
        return result


def _publish_recovery_snapshot(source: str, archive: str, expected_sha256: str) -> None:
    if os.path.lexists(_long_path(archive)):
        if _bound_file(archive)["sha256"] != expected_sha256:
            raise ValueError("existing recovery archive is invalid; preserve it for investigation")
        return
    content = Path(_long_path(source)).read_bytes()
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        raise ValueError("recovery source changed before archival")
    pending = archive + ".pending-" + uuid.uuid4().hex
    with open(_long_path(pending), "xb") as fh:
        fh.write(content)
        fh.flush()
        os.fsync(fh.fileno())
    if os.name == "nt":
        os.rename(_long_path(pending), _long_path(archive))
    else:
        os.link(pending, archive)
        os.unlink(pending)


def revoke_send_recovery(home: str | None, recovery_id: str, note: str) -> dict[str, Any]:
    if not isinstance(note, str) or not note.strip():
        raise ValueError("revocation requires its reason")
    with _locked(ledger_path(home)):
        target = next((row for row in read_entries(home) if row.get("recovery_id") == recovery_id
                       and row.get("resolution_type") == "send_lock_prepared"), None)
        if target is None:
            raise ValueError("prepared recovery not found")
        _append_locked(home, ledger_path(home), [
            _base("resolution", target, target["review_id"], target["point"],
                  resolution_type="send_lock_recovery_revoked", resolves=recovery_id, note=note)])
        return {"revoked": recovery_id, "gate_passed": False, "local_only": True}
