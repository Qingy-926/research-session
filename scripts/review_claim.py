"""Admission checks shared by preview and locked claims."""
from __future__ import annotations
import os
from review_baseline import recover_corrected_baseline, recover_format_baseline
from review_history import verified_cycle_aliases
from review_paths import (
    _file_sha256, _long_path, _ordinary_unlinked_file, canonical_reviews, norm_path, validate_scope,
)
from review_receipt import load_receipt
from review_recovery_evidence import _read_recovery_evidence, _unknown_request
from review_rules import (
    REFERENCE_MD, compatible_rules_transition, load_checklist, rules_binding, same_review_binding,
)
from review_store import subject_key


def validate_continuation(summary, binding, previous_path, previous, cycle, *, recovered_previous=None):
    import review_task

    revision = previous.get("revision", 1)
    previous_sha = _file_sha256(previous_path)
    rows = summary["canonical_receipts"]
    expected_round = recovered_previous["original_round"] if recovered_previous else previous["round"]
    if recovered_previous and recovered_previous["source_sha256"] != previous_sha:
        raise ValueError("format recovery source changed before continuation")
    if not any(row["receipt_sha256"] == previous_sha and row["round"] == expected_round
               and row.get("cycle", 1) == cycle and row.get("revision", 1) == revision for row in rows):
        raise ValueError("previous receipt missing or stale")
    if any((row.get("cycle", 1), row.get("revision", 1), row["round"]) >
           (cycle, revision, expected_round) for row in rows):
        raise ValueError("a newer review exists; previous receipt is stale")
    if previous.get("report") is None or previous["report"]["decision"] == "通过":
        raise ValueError("continuation requires a valid unresolved review")
    review_task.validate_recipient(binding, previous["binding"])
    if previous["binding"].get("task_approval") and not binding.get("task_approval"):
        raise ValueError("an approved task must retain its approval and cumulative budget")
    review_task.validate_progress(binding, previous, review_task.progress_history(summary, cycle, revision))


def _cancelled_intents(entries):
    return {row.get("resolves") for row in entries if row.get("resolution_type") in {
        "claim_cancelled_before_transport", "intent_confirmed_not_sent"}}


def validate_first_send(entries, scope, binding):
    aliases = verified_cycle_aliases(entries, scope["project_id"], binding["point"])
    current = aliases.get(binding["review_id"], binding["review_id"])
    cancelled = _cancelled_intents(entries)
    if any(row["kind"] in {"receipt", "send_intent"} and row.get("entry_id") not in cancelled
           and row.get("project_id") == scope["project_id"] and row.get("point") == binding["point"]
           and (row.get("pack_sha256") == binding["pack_sha256"]
                or row.get("review_subject") and row["review_subject"] == subject_key(scope, binding))
           and aliases.get(row.get("review_id"), row.get("review_id")) != current for row in entries):
        raise ValueError("the same review package or subject is already associated with another review_id")


def validate_version_predecessor(summary, binding, previous_path, previous, cycle):
    parent = binding["version"]["parent"]
    records = summary["canonical_receipts"]
    if not records:
        raise ValueError("previous passed receipt is not registered for this cycle")
    def coordinates(row):
        return row.get("cycle", 1), row.get("revision", 1), row["round"]

    latest_coordinates = max(map(coordinates, records))
    latest = [row for row in records if coordinates(row) == latest_coordinates]
    if len({row["receipt_sha256"] for row in latest}) != 1:
        raise ValueError("version review has conflicting receipts at the latest coordinates")
    if (_file_sha256(previous_path) != parent["sha256"]
            or latest_coordinates != (cycle, previous.get("revision", 1), previous["round"])
            or not any(row["receipt_sha256"] == parent["sha256"] and row.get("decision") == "通过"
                       and norm_path(row["receipt"]) == norm_path(previous_path) for row in latest)):
        raise ValueError("version review requires the latest passed predecessor, never an earlier pass")


def pack_reserved(entries, pack):
    cancelled = _cancelled_intents(entries)
    target = norm_path(pack)
    return any(row.get("kind") in {"send_intent", "receipt"} and row["entry_id"] not in cancelled
               and row.get("pack") and norm_path(row["pack"]) == target for row in entries)


def validate_progress_baseline(binding, *, has_baseline):
    if binding.get("remediation_progress") and not has_baseline:
        raise ValueError("remediation_progress requires an unresolved predecessor")


def validate_task_authority(entries, scope, binding, task_approval, task_timeout, version_review, replaces_unknown):
    import review_task

    if review_task.validate(task_approval, binding, scope, task_timeout, entries) != binding.get("task_approval"):
        raise ValueError("task approval changed before claim")
    return review_task.claim_authority(task_approval, binding, scope, entries,
                                       version_review=version_review, replaces_unknown=replaces_unknown)


def _claim_revision(binding, previous, version_review):
    if previous is None:
        if version_review or "version" in binding:
            raise ValueError("previous receipt required")
        return 1
    import review_version
    revision = review_version.revision(previous) + int(version_review)
    if "version" in binding:
        consumer = binding.get("consumer_check", {})
        target = {"receipt_schema": review_version.V2_SCHEMA, "revision": revision,
                  "round": 1 if version_review else previous["round"] + 1}
        if review_version.validate_consumer(consumer.get("path"), binding, target) != consumer:
            raise ValueError("consumer evidence changed before atomic claim")
    return revision


def _validate_version_claim(summary, binding, scope, pack, previous_path, cycle, task_timeout):
    import review_version

    current_rules = rules_binding(REFERENCE_MD)
    if any(binding.get(key) != value for key, value in current_rules.items()):
        raise ValueError("review rules changed before atomic version claim")
    for row in review_version.file_map(binding).values():
        if _file_sha256(row["path"]) != row["sha256"]:
            raise ValueError("version input changed before atomic claim")
    _, checks = load_checklist(binding["point"], REFERENCE_MD)
    previous = load_receipt(previous_path, len(checks))
    validate_version_predecessor(summary, binding, previous_path, previous, cycle)
    old_rules = previous["binding"]["rules_sha256"]
    if old_rules != binding["rules_sha256"]:
        compatible_rules_transition(old_rules, binding, action="version_review")
    permission = binding["version"]["authorization"]
    if validate_scope(pack, binding) != scope:
        raise ValueError("project configuration changed before atomic version claim")
    marker = binding.get("project_config")
    if marker and _file_sha256(marker["path"]) != marker["sha256"]:
        raise ValueError("project marker bytes changed before atomic version claim")
    prepared = review_version.prepare(previous_path, previous, binding, scope, permission.get("path"), task_timeout)
    if prepared != binding["version"]:
        raise ValueError("version content or authorization changed before atomic claim")


def _round_conflict(entries, summary, scope, binding, cycle, revision, previous_path, previous, *,
                    allow_existing_receipt, recovered_previous, unattended_round):
    if not allow_existing_receipt:
        validate_first_send(entries, scope, binding)
        receipts = [row for row in summary["group"] if row["kind"] == "receipt"]
        if receipts:
            return ("review_history", "该对象已有审查回执；复用原回执或按 --previous 整改，不得重复首审",
                    {"ledger_entries": summary["canonical_receipts"] or receipts})
    if unattended_round is not None and (type(unattended_round) is not int or
            unattended_round not in (1, 2, 3) or cycle != 1 or recovered_previous or
            allow_existing_receipt != (unattended_round > 1)):
        return "review_limit", "invalid unattended round transition", {}
    if not allow_existing_receipt:
        return None
    if any(row.get("revision", 1) > revision for row in summary["canonical_receipts"]
           if row.get("cycle", 1) == cycle):
        raise ValueError("a newer material revision exists; previous receipt is stale")
    if previous_path is None:
        return "review_history", "previous receipt required", {}
    receipts = [row for row in summary["group"] if row.get("kind") == "receipt"
                and row.get("cycle", 1) == cycle and row.get("revision", 1) == revision]
    digest = _file_sha256(previous_path)
    expected = 0 if recovered_previous else (unattended_round - 1 if unattended_round else previous["round"])
    if not any(row.get("receipt_sha256") == digest and row.get("round") == expected for row in receipts):
        return "review_history", "previous receipt missing or stale", {}
    source = (previous.get("recovered_previous") or {}).get("source_sha256")
    for row in receipts:
        number = row.get("round")
        if type(number) is not int or number > expected:
            return "review_history", "previous receipt is stale or another review round is unknown", {}
        if number <= 0 and not (number == 0 and (
                recovered_previous and row.get("receipt_sha256") == digest
                or source and row.get("receipt_sha256") == source)):
            return "review_history", "unfinished receipt requires investigation", {}
    return None


def _validate_claim_baseline(home, summary, binding, previous_path, cycle, effective_baseline, recovery_proof):

    _, checks = load_checklist(binding["point"], REFERENCE_MD)
    checked = load_receipt(previous_path, len(checks))
    if recovery_proof:
        correction = recovery_proof.get("correction_path")
        checked, proof = (recover_corrected_baseline(
            previous_path, checked, len(checks), correction, home) if correction else
            recover_format_baseline(previous_path, checked, len(checks)))
        if any(recovery_proof.get(key) != value for key, value in proof.items()):
            raise ValueError("format recovery changed before atomic claim")
    if effective_baseline is not None and effective_baseline != checked:
        raise ValueError("previous receipt changed before atomic claim")
    validate_continuation(summary, binding, previous_path, checked, cycle, recovered_previous=recovery_proof)


def check_replacement(summary, original_entry, binding, pack, task_approval, output_cap):
    import review_task

    approval = binding.get("task_approval") or {}
    v2 = approval.get("mode") == "authorized"
    pending = summary.get("pending_replacements", [])
    if len(pending) != 1 or pending[0]["resolves"] != original_entry or not task_approval:
        if v2:
            raise ValueError("replacement needs a new authorization event for an unresolved request with an unused reservation")
        raise ValueError("replacement requires an unused reservation and the original task approval")
    value = _read_recovery_evidence(pending[0]["evidence_source"], pending[0]["evidence_sha256"])
    target = value["target"]
    request = _unknown_request(target, confirmed_resend="supplemental_authorization" in value)
    old = request["binding"]

    if v2:
        old_approval = old["task_approval"]
        current = review_task.replacement_authority(task_approval, binding["files"], old_approval,
                                                    original_entry, old["review_id"], old["point"])
        added_authority = {norm_path(task_approval), norm_path(current["approval_source"]["path"])}
        binding = {**binding, "task_approval": old_approval,
                   "files": [row for row in binding["files"] if norm_path(row["path"]) not in added_authority]}
        task_approval = old_approval["path"]
    if (not _ordinary_unlinked_file(pack) or norm_path(target["pack"]) == norm_path(pack)
            or norm_path(pending[0]["pack_archive"]) == norm_path(pack)
            or norm_path(os.path.dirname(pack)) != canonical_reviews(target["project_root"])
            or not same_review_binding(binding, old, action="replace_unknown")
            or type(output_cap) is not int or output_cap > request["max_output_tokens"]
            or norm_path(task_approval) != norm_path(old["task_approval"]["path"])):
        raise ValueError("replacement requires an independent package, identical inputs, rules, route and approval, and the original output limit")
    _check_no_saved_response(target)


def _check_no_saved_response(target):
    from review_continuity import response_record_path
    guard_id = target["lock"]["guard_id"]
    paths = [response_record_path(target["pack"], guard_id), target["pack"] + ".review.json",
             os.path.join(os.path.dirname(target["pack"]), ".audit-receipt-" + guard_id + ".pending")]
    if any(os.path.lexists(_long_path(path)) for path in paths):
        raise ValueError("a local response or receipt is available; reconcile that request first")
