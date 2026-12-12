"""Validate archived send records and independent recovery evidence."""
from __future__ import annotations
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any
from review_paths import (
    _aware_epoch, _bound_file, _bound_snapshot, _file_sha256, _long_path, _read_json, _read_json_snapshot,
    norm_path,
)
from review_rules import load_checklist, REFERENCE_MD
from review_receipt import load_receipt
from review_scan import _object_key
from review_store import _fingerprint


RELEASED_RESOLUTIONS = {"send_lock_prepared", "send_lock_recovery_revoked", "send_lock_recovered"}


def _normal_release_valid(lock: dict[str, Any], group: list[dict[str, Any]]) -> bool:
    try:
        rows = [row for row in group if row.get("resolves") == lock["entry_id"] and lock.get("guard_id")
                and row.get("guard_id") == lock["guard_id"]
                and row.get("lock_sha256") == lock.get("lock_sha256")]
        prepared = [row for row in rows if row.get("resolution_type") == "send_guard_release_prepared"]
        if not prepared:
            return any(row.get("resolution_type") == "send_guard_released" for row in rows)
        valid = any(row["entry_id"] == _fingerprint(row)
                    and _object_key(row) == _object_key(lock)
                    and row.get("lock_mtime_ns") == lock.get("lock_mtime_ns")
                    and row.get("lock_size") == lock.get("lock_size")
                    and _bound_file(row["archive"])["sha256"] == lock["lock_sha256"]
                    for row in prepared)
        if not valid:
            return False
        path = lock["lock"]
        return (not os.path.lexists(path)
                or _file_sha256(path) != lock["lock_sha256"]
                or os.stat(path).st_mtime_ns != lock["lock_mtime_ns"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def recovery_artifacts(group, target, intent, data):
    pack, pack_sha = target["pack"], intent["pack_sha256"]
    attempts = []
    for row in group:
        if row["kind"] != "attempt" or row.get("pack_sha256") != pack_sha:
            continue
        proof = _bound_file(row["attempt"])
        attempt = _read_json(row["attempt"])
        if _aware_epoch(attempt["created_at"]) < _aware_epoch(intent["created_at"]):
            continue
        binding = attempt.get("binding") or {}
        if (attempt.get("schema") != "research-session/review-attempt/v1"
                or any(attempt.get(k) is not False for k in
                       ("ok", "review_counted", "review_completed", "gate_passed"))
                or attempt.get("unattended") is not None
                or binding.get("review_id") != target["review_id"]
                or type(binding.get("point")) is not int or binding["point"] != target["point"]
                or binding.get("pack_sha256") != pack_sha
                or attempt.get("cycle", 1) != intent.get("cycle", 1)
                or attempt.get("intent_id", intent["intent_id"]) != intent["intent_id"]
                or attempt.get("guard_id", data.get("guard_id")) != data.get("guard_id")
                or row.get("attempt_sha256", proof["sha256"]) != proof["sha256"]):
            raise ValueError("failed attempt is not bound to this intent/lock")
        proof.update(entry_id=row["entry_id"], failure_kind=attempt.get("failure_kind"),
                     created_at=attempt["created_at"])
        if all(norm_path(proof["path"]) != norm_path(item["path"]) for item in attempts):
            attempts.append(proof)
    # A receipt is reconciled as a distinct terminal state, never erased or recounted.
    receipts = []
    for row in group:
        if row["kind"] != "receipt":
            continue
        if row.get("intent_id") == intent["intent_id"] or (
                row.get("pack_sha256") == pack_sha and row.get("cycle", 1) == intent.get("cycle", 1)
                and not row.get("intent_id")):
            _, checklist = load_checklist(target["point"], REFERENCE_MD)
            receipt = load_receipt(row["receipt"], len(checklist))
            if (receipt.get("intent_id") != intent["intent_id"]
                    or receipt.get("cycle", 1) != intent.get("cycle", 1)
                    or receipt.get("binding", {}).get("pack_sha256") != pack_sha
                    or norm_path(receipt["pack"]["path"]) != norm_path(pack)
                    or data.get("guard_id") and receipt.get("guard_id") != data["guard_id"]):
                raise ValueError("receipt is not exactly bound to the send being reconciled")
            proof = _bound_file(row["receipt"])
            if proof["sha256"] != row["receipt_sha256"]:
                raise ValueError("registered receipt changed")
            if proof not in receipts:
                receipts.append(proof)
    return attempts, receipts


def _unknown_request(target, *, confirmed_resend=False):
    """The original request a replacement may stand in for.

    Without a request-specific confirmation only an unknown outcome qualifies. A
    confirmed resend also covers technical failures whose outcome is known but left
    no review: truncation, an empty response, or a retryable HTTP status. The
    replacement still carries the original material, route and output cap.
    """
    if not target["intent_id"] or not target["lock"]["guard_id"] or target["receipts"]:
        raise ValueError("replacement requires an identified ordinary send with no receipt")
    if not target["attempts"]:
        request = target.get("recovery_request") or {}
    elif len(target["attempts"]) == 1:
        item = target["attempts"][0]
        raw, request = _read_json_snapshot(item["path"])
        status = request.get("status") if type(request.get("status")) is int else 0
        uncertain_http = request.get("failure_kind") == "http_error" and (
            status in (408, 409, 499) or 500 <= status <= 599)
        unknown = ((uncertain_http or request.get("failure_kind") in {"transport", "response_incomplete"})
                   and (request.get("upstream") or {}).get("response_status") not in {
                       "completed", "failed", "incomplete", "cancelled"})
        technical = confirmed_resend and (
            request.get("failure_kind") in {"response_truncated", "empty_text", "transport", "response_incomplete"}
            or request.get("failure_kind") == "http_error" and (status == 429 or uncertain_http))
        if (hashlib.sha256(raw).hexdigest() != item["sha256"]
                or request.get("intent_id") != target["intent_id"]
                or request.get("guard_id") != target["lock"]["guard_id"]
                or not (unknown or technical)):
            raise ValueError("old request identity or unknown outcome cannot be verified")
    else:
        raise ValueError("multiple distinct attempts need individual accounting")
    if not isinstance(request.get("binding"), dict) or type(request.get("max_output_tokens")) is not int:
        raise ValueError("original send binding and output budget are missing")
    return request


def _read_recovery_evidence(path: str, sha256: str) -> dict[str, Any]:
    value = json.loads(_bound_snapshot(path, sha256).decode("utf-8"))
    if (value.get("schema") != "research-session/send-lock-recovery/v1"
            or (value.get("decision"), value.get("outcome")) not in {
                ("recover_failed_send", "not_accepted"),
                ("recover_failed_send", "terminated_without_valid_review"),
                ("reconcile_receipted_send", "receipt_preserved"),
                ("reserve_one_replacement", "unknown")}
            or any(not isinstance(value.get(key), str) or not value[key].strip()
                   for key in ("operator", "basis", "limitations"))):
        raise ValueError("per-send recovery assessment is incomplete")
    if value["outcome"] != "unknown" and (
            not isinstance(value.get("reviewer"), str) or not value["reviewer"].strip()
            or value["operator"].strip().casefold() == value["reviewer"].strip().casefold()):
        raise ValueError("independent per-send recovery assessment is incomplete")
    _aware_epoch(value["reviewed_at"])
    record = value.get("review_record")
    if (not isinstance(record, dict) or norm_path(record.get("path", "")) == norm_path(path)
            or _bound_file(record["path"]) != record):
        raise ValueError("independent review original is absent or changed")
    target = value["target"]
    if value["decision"] == "reserve_one_replacement":
        return _replacement_authority(value, target)
    if bool(target["receipts"]) != (value["decision"] == "reconcile_receipted_send"):
        raise ValueError("receipt state requires its distinct reconciliation decision")
    for receipt in target["receipts"]:
        if _bound_file(receipt["path"]) != receipt:
            raise ValueError("reconciled receipt is absent or changed")
    latest = _aware_epoch(target["intent_created_at"])
    uncertain = []
    if not target["attempts"] and not target["receipts"]:
        uncertain.append((None, latest, None))
    for item in target["attempts"]:
        if _bound_file(item["path"])["sha256"] != item["sha256"]:
            raise ValueError("bound failed attempt changed")
        attempt = _read_json(item["path"])
        latest = max(latest, _aware_epoch(item["created_at"]))
        # A client/gateway rejection is terminal for this call. Other failures require
        # separate request-specific upstream evidence, not inference from a dead PID.
        rejected = (attempt.get("failure_kind") == "http_error"
                    and type(attempt.get("status")) is int and 400 <= attempt["status"] < 500
                    and attempt["status"] not in (408, 409, 499)
                    and isinstance(attempt.get("upstream"), dict)
                    and bool(attempt["upstream"].get("code")))
        if not rejected and not target["receipts"]:
            uncertain.append(((attempt.get("upstream") or {}).get("response_id"),
                              _aware_epoch(item["created_at"]), item["sha256"]))
    _confirm_requests(value, target, uncertain, path, record)
    if _aware_epoch(value["reviewed_at"]) < latest:
        raise ValueError("independent review predates the request evidence")
    return value


def _confirm_requests(value, target, uncertain, path, record):
    confirmations = value.get("upstream_confirmations") or (
        [value["upstream_confirmation"]] if value.get("upstream_confirmation") else [])
    if not isinstance(confirmations, list):
        raise ValueError("terminal confirmations must be a list")
    for request_id, request_time, attempt_sha in uncertain:
        candidates = [item for item in confirmations if isinstance(item, dict)
                      and (not request_id or item.get("request_identity") == request_id)
                      and (len(uncertain) <= 1 or item.get("attempt_sha256") == attempt_sha)]
        if len(candidates) != 1:
            raise ValueError("each uncertain request requires one matching terminal confirmation identity")
        confirmation = candidates[0]
        local_not_sent = (
            confirmation.get("source_kind") == "local_pre_request"
            and confirmation.get("terminal_state") == "not_sent"
            and not target["intent_id"] and not target["attempts"] and not target["receipts"]
            and bool(target["lock"]["guard_id"]))
        if local_not_sent:
            implementation = confirmation.get("implementation")
            expected = target["lock"].get("implementation_sha256")
            if (not isinstance(implementation, list) or len(implementation) != 2
                    or not isinstance(expected, dict) or set(expected) != {"dispatcher", "ledger"}
                    or {item.get("role") for item in implementation} != set(expected)
                    or any(_bound_file(item["path"])["sha256"] != item["sha256"]
                           or item["sha256"] != expected[item["role"]] for item in implementation)):
                raise ValueError("local not-sent proof requires the exact pre-request implementation snapshots")
        excluded = {path, record["path"], target["pack"], target["lock"]["path"],
                    *[item["path"] for item in target["attempts"]]}
        if (not isinstance(confirmation, dict)
                or not local_not_sent and confirmation.get("terminal_state") not in {
                    "rejected", "failed", "cancelled", "incomplete", "completed"}
                or confirmation.get("intent_id") != target["intent_id"]
                or not target["intent_id"] and confirmation.get("guard_id") != target["lock"]["guard_id"]
                or confirmation.get("no_valid_review") is not True
                or not isinstance(confirmation.get("request_identity"), str)
                or not confirmation["request_identity"].strip()
                or not local_not_sent and confirmation.get("source_kind") not in {"gateway", "upstream"}
                or not isinstance(confirmation.get("record"), dict)
                or _bound_file(confirmation["record"]["path"]) != confirmation["record"]
                or confirmation["record"]["path"] in excluded):
            raise ValueError("ambiguous failure requires independent request-specific terminal confirmation")
        if confirmation["terminal_state"] in {"incomplete", "completed"}:
            from review_transport import extract_text, has_failed_response, upstream_diagnostic
            terminal_raw = Path(_long_path(confirmation["record"]["path"])).read_text(encoding="utf-8")
            terminal = upstream_diagnostic(terminal_raw)
            if (terminal.get("response_id") != confirmation["request_identity"]
                    or terminal.get("response_status") != confirmation["terminal_state"]):
                raise ValueError("terminal response original does not match this request and state")
            if confirmation["terminal_state"] == "completed" and (
                    has_failed_response(terminal_raw) or extract_text(terminal_raw)):
                raise ValueError("completed response text must be preserved and reconciled, not discarded")
        if _aware_epoch(confirmation["checked_at"]) < request_time:
            raise ValueError("upstream confirmation predates the failed attempt")


def _replacement_authority(value, target):
    approval = _unknown_request(target, confirmed_resend="supplemental_authorization" in value
                                )["binding"].get("task_approval")
    if not isinstance(approval, dict):
        raise ValueError("original task approval cannot be verified")
    approved = json.loads(_bound_snapshot(approval["path"], approval["sha256"]).decode("utf-8"))
    from review_evidence import approval_version
    source = approved["approver" if approval_version(approved) == 2 else "approval_source"]
    authority = value.get("duplicate_risk_authority")
    excerpt = value.get("authorization_excerpt")
    latest_attempt = max(_aware_epoch(item["created_at"]) for item in
                         target["attempts"] or [{"created_at": target["intent_created_at"]}])
    reviewed = _aware_epoch(value["reviewed_at"])
    if (approved.get("allow_unknown_replacement", True) is not True
            or _bound_file(source["path"]) != source
            or value.get("duplicate_cost_and_delivery_covered") is not True
            or not isinstance(excerpt, str) or not excerpt.strip()
            or reviewed < latest_attempt):
        raise ValueError("verify the original task authority for possible duplicate cost and delivery")
    supplemental = "supplemental_authorization" in value
    if supplemental:
        supplement = value["supplemental_authorization"]
        identity = {"intent_entry_id": target["intent_entry_id"],
                    "guard_id": target["lock"]["guard_id"], "pack_sha256": target["pack_sha256"]}
        if (not isinstance(supplement, dict) or not isinstance(authority, dict)
                or set(authority) != {"path", "sha256"}
                or not isinstance(authority.get("path"), str)
                or norm_path(authority["path"]) == norm_path(source["path"])
                or any(supplement.get(key) != expected for key, expected in identity.items())):
            raise ValueError("supplemental authorization must bind the original intent, guard and package")
        approved_at = supplement.get("approved_at")
        if not latest_attempt <= _aware_epoch(approved_at) <= reviewed <= time.time():
            raise ValueError("supplemental authorization time must follow the attempt and precede actual review")
        identity["approved_at"] = approved_at
    elif authority != source:
        raise ValueError("bind the original authority or a request-specific supplemental authorization")
    authority_text = _bound_snapshot(authority["path"], authority["sha256"]).decode("utf-8-sig")
    authority_text = authority_text.replace("\r\n", "\n").replace("\r", "\n")
    if supplemental:
        for key, expected in identity.items():
            fields = re.findall(rf"(?m)^-[ \t]+{key}:[ \t]*([^\n]*)$", authority_text)
            if [field.strip() for field in fields] != [expected]:
                raise ValueError("supplemental authorization must record each exact request field once")
        paragraphs = re.split(r"\n[ \t]*\n", authority_text.strip())
        if excerpt.strip() not in [paragraph.strip() for paragraph in paragraphs]:
            raise ValueError("supplemental authorization requires the complete decision paragraph")
    else:
        source_lines = {line.strip() for line in authority_text.splitlines()}
        if any(line.strip() not in source_lines for line in excerpt.splitlines() if line.strip()):
            raise ValueError("authority must cover a new delivery and a possible duplicate charge")
    if excerpt not in authority_text or not _explicit_replacement_terms(excerpt):
        raise ValueError("authority must cover a new delivery and a possible duplicate charge")
    return value


def _explicit_replacement_terms(excerpt):
    # The host verifies meaning, authorship and conditions against the original decisions.
    text = excerpt.casefold()
    if re.search(r"\b(?:not|never|forbid|prohibited|unauthorized)\b|未经|不允许|不得|不能|禁止|不授权|未授权|请勿", text):
        return False
    return all(re.search(pattern, text) for pattern in (
        r"\b(?:allow(?:ed)?|may|authoriz(?:e|ed)|approv(?:e|ed)|permit(?:ted)?)\b|允许|授权|批准|同意|可以",
        r"replac|re[- ]?send|re[- ]?submit|duplicat|补做|补发|重发|重送|重新送审|再发",
        r"deliver|send|submit|送达|外发|发送|送审|外审",
        r"bill|charg|cost|计费|收费|扣费|费用|开销",
        r"duplicat|twice|second|both|重复|二次|两次|两笔|双份|原请求也"))


def _recovery_ids(target):
    ids = list(target["lock_entry_ids"])
    if target["intent_entry_id"]:
        ids.append(target["intent_entry_id"])
    return ids


def _send_recovery_valid(row: dict[str, Any], entries: list[dict[str, Any]],
                         *, require_complete: bool = True) -> bool:
    try:
        if row["entry_id"] != _fingerprint(row) or any(
                item.get("resolution_type") == "send_lock_recovery_revoked"
                and item.get("resolves") == row["recovery_id"] for item in entries):
            return False
        value = _read_recovery_evidence(row["evidence_source"], row["evidence_sha256"])
        target = value["target"]
        ids = _recovery_ids(target)
        original = next(item for item in entries if item["entry_id"] == row["resolves"])
        prepared = next(item for item in entries if item["entry_id"] == row["prepared_id"])
        completed_ids = {item.get("resolves") for item in entries
                         if item.get("prepared_id") == prepared["entry_id"]
                         and item.get("resolution_type") == "send_lock_recovered"}
        return (row["resolves"] in ids
                and row.get("prior_outcome") == ("unknown" if value["outcome"] == "unknown" else None)
                and (not require_complete or completed_ids == set(ids))
                and all(row.get(key) == original.get(key) == target.get(key)
                        for key in ("project_id", "project_root", "review_id", "point"))
                and prepared.get("resolution_type") == "send_lock_prepared"
                and prepared.get("recovery_id") == row["recovery_id"]
                and prepared.get("evidence_sha256") == row["evidence_sha256"]
                and _bound_file(row["pack_archive"])["sha256"] == target["pack_snapshot_sha256"]
                and _bound_file(row["archive"])["sha256"] == target["lock"]["sha256"])
    except (ValueError, OSError, KeyError, TypeError, AttributeError, StopIteration):
        return False
