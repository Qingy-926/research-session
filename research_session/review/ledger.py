"""Cross-project review ledger: append-only send history and admission."""
from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from . import evidence_context
from .claim import claim_revision, validate_continuation, validate_version_predecessor
from .history import summarize
from .paths import (
    HistoryReconciliationError,
    canonical_reviews,
    is_offline_fixture_path,
    ledger_path,
    long_path,
    norm_path,
    ordinary_unlinked_file,
    pid_started_at,
    project_identity,
    project_root_for_path,
    read_json,
    read_json_snapshot,
    sha256_file,
    strip_long_prefix,
    utc_now,
    validate_scope,
)
from .reader import load_receipt
from .scan import find_project_roots, known_roots, scan_project, scan_summary
from .store import (
    LOCK_WAIT_SECONDS,
    SCHEMA,
    acquire_ledger,
    append_entries,
    append_locked,
    append_snapshot,
    ledger_lock,
    ledger_row,
    new_rows,
    read_entries,
    receipt_entry,
    release_ledger,
    review_lock,
    row_fingerprint,
    send_diagnostics,
    subject_key,
    writable_ledger,
)


@dataclass(frozen=True, kw_only=True)
class ClaimOptions:
    allow_existing_receipt: bool = False
    previous_path: str | None = None
    task_approval: str | None = None
    task_timeout: int = 1200
    task_round: int | None = None
    version_review: bool = False
    output_cap: int | None = None
    effective_baseline: dict | None = None


_DEFAULT_CLAIM = ClaimOptions()


def initial_review_block(summary):
    if summary["receipts"]:
        reason = ("review_history", "该对象已有审查回执；复用原回执或按 --previous 整改，不得重复首审",
                  {"ledger_entries": summary["canonical_receipts"] or summary["receipts"]})
        return {"claimed": False, "reason": reason, "summary": summary}
    return None


def claim_send(home: str | None, scope: dict[str, str], binding: dict[str, Any],
               pack: str, cycle: int, *, options: ClaimOptions = _DEFAULT_CLAIM) -> dict[str, Any]:
    """Check history and admission before any model request; write nothing."""
    path = writable_ledger(home)
    discovered = _discovered_history(read_entries(home), scope)
    with ledger_lock(path):
        entries = read_entries(home)
        entries.extend(_unregistered_entries(entries, discovered))
        summary = summarize(entries, scope["project_id"], binding["review_id"],
                            binding["point"], scope["canonical"])
        authority = _task_authority(scope, binding, options) if options.task_approval else {}
        evidence_context.load(binding, scope, previous_path=options.previous_path, entries=entries)
        previous = load_receipt(options.previous_path, _checklist_count(binding)) if options.previous_path else None
        revision_value = claim_revision(binding, previous, options.version_review)
        if options.allow_existing_receipt and previous is None:
            raise ValueError("previous receipt required")
        if not options.allow_existing_receipt and not options.version_review:
            blocked = initial_review_block(summary)
            if blocked:
                return blocked
        if options.version_review:
            validate_version_predecessor(summary, binding, options.previous_path, previous, cycle)
        elif previous is not None:
            try:
                validate_continuation(summary, binding, options.previous_path, previous, cycle)
            except ValueError as exc:
                return {"claimed": False, "reason": ("review_history", str(exc), {}), "summary": summary}
        entry = {"intent_id": uuid.uuid4().hex, "cycle": cycle,
                 "diagnostics": send_diagnostics(pack, binding, _round_number(previous, options)),
                 **authority}
        if "version" in binding:
            entry["revision"] = revision_value
        return {"claimed": True, "entry": entry, "summary": summary}

def _checklist_count(binding):
    count = binding.get("review_checklist_count")
    return count if isinstance(count, int) and count > 0 else 7


def _round_number(previous, options):
    if previous is None or options.version_review:
        return 1
    return previous.get("round", 0) + 1


def _task_authority(scope, binding, options):
    from . import task as review_task
    current = review_task.validate(options.task_approval, binding, scope, options.task_timeout)
    if current != binding.get("task_approval"):
        raise ValueError("task approval changed before claim")
    return {"task_approval_sha256": current["sha256"], "task_id": current["task_id"]}


def preflight(home: str | None, scope: dict[str, str], review_id: str, point: int, *,
              read_only=False) -> dict[str, Any]:
    if read_only:
        return preview_summary(home, scope, review_id, point)[1]
    with refreshed_history(home, scope) as entries:
        return summarize(entries, scope["project_id"], review_id, point, scope["canonical"])


def preview_summary(home, scope, review_id, point):
    entries = preview_history(home, scope)
    return entries, summarize(entries, scope["project_id"], review_id, point, scope["canonical"])


def preview_history(home, scope):
    entries = read_entries(home)
    entries.extend(_unregistered_entries(entries, _discovered_history(entries, scope)))
    return entries


def _discovered_history(entries, scope):
    return [row for root in known_roots(entries, scope)
            for row in scan_project(root, scope["project_id"], canonical_reviews(root))[0]]


def _unregistered_entries(entries, records):
    return [dict(row, created_at=utc_now(), schema=SCHEMA) for row in new_rows(entries, records)]


@contextmanager
def refreshed_history(home, scope):
    path = writable_ledger(home)
    records = _discovered_history(read_entries(home), scope)
    with ledger_lock(path):
        entries = read_entries(home)
        yield entries + append_snapshot(path, entries, records)


def scan_and_register(project_root: str, project_id: str, canonical: str,
                      home: str | None, skip_pid: int | None = None) -> dict[str, Any]:
    path = ledger_path(home)
    records, coverage = scan_project(project_root, project_id, canonical, skip_pid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with ledger_lock(path, missing_ok=True):
        added = append_locked(home, path, records)
    return scan_summary(project_root, project_id, added, coverage)


def backfill(root: str, home: str | None, *, read_only=False) -> dict[str, Any]:
    projects = find_project_roots(root)
    if not projects:
        raise ValueError("未找到项目目录；请给出含 .research-session.json 的项目、旧项目或其上级目录")
    results = []
    for project in projects:
        project_id, canonical = project_identity(project), canonical_reviews(project)
        if not read_only:
            results.append(scan_and_register(project, project_id, canonical, home))
            continue
        records, coverage = scan_project(project, project_id, canonical)
        existing = read_entries(home)
        added = list(new_rows(existing, records))
        results.append(scan_summary(project, project_id, added, coverage, read_only=True))
    return {"root": norm_path(root), "ledger": ledger_path(home), "projects": results,
            **({"read_only": True} if read_only else {})}


__all__ = (
    "ClaimOptions", "HistoryReconciliationError", "SCHEMA", "LOCK_WAIT_SECONDS", "acquire_ledger",
    "append_entries", "append_locked", "append_snapshot", "backfill",
    "canonical_reviews", "claim_send", "find_project_roots", "is_offline_fixture_path",
    "known_roots", "ledger_lock", "ledger_path", "ledger_row", "long_path", "norm_path",
    "ordinary_unlinked_file", "pid_started_at", "preflight", "preview_history", "preview_summary",
    "project_identity", "project_root_for_path", "read_entries", "read_json", "read_json_snapshot",
    "receipt_entry", "refreshed_history", "release_ledger", "review_lock", "row_fingerprint", "scan_and_register",
    "scan_project", "send_diagnostics", "sha256_file", "strip_long_prefix", "subject_key",
    "summarize", "utc_now", "validate_scope", "validate_continuation",
    "validate_version_predecessor", "writable_ledger",
)
