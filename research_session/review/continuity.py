"""Read-only projections of a recorded verdict; never constructs a sendable binding."""
from __future__ import annotations

import os
import re
from pathlib import Path

from research_session.core.fs import sha256_bytes, sha256_file


def compare_file_bindings(current, previous=(), *, renames=()):
    def indexed(rows):
        result = {}
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("path"), str)
                    or not re.fullmatch(r"[a-fA-F0-9]{64}", str(row.get("sha256", "")))):
                raise ValueError("file comparison needs paths and complete SHA256 values")
            key = os.path.normcase(os.path.realpath(row["path"]))
            if key in result:
                raise ValueError("duplicate path in comparison")
            result[key] = dict(row, path=str(Path(row["path"]).resolve()))
        return result

    now, old = indexed(current), indexed(previous)
    rename_map, renamed_old = {}, set()
    for row in renames:
        origin, destination = (os.path.normcase(os.path.realpath(row[key])) for key in ("from", "to"))
        if (origin not in old or destination not in now or origin in now or destination in old
                or destination in rename_map or origin in renamed_old):
            raise ValueError("rename must map one removed old path to one added current path")
        rename_map[destination] = origin
        renamed_old.add(origin)
    items = []
    for key in sorted(now.keys() | old.keys()):
        if key in renamed_old:
            continue
        declared = now.get(key)
        baseline = old.get(rename_map.get(key, key))
        path = (now[key] if key in now else old[key])["path"]
        row = {"path": path, "declared_sha256": (declared or {}).get("sha256"),
               "previous_sha256": (baseline or {}).get("sha256"), "actual_sha256": None}
        try:
            row.update(availability="present", actual_sha256=sha256_file(path))
        except FileNotFoundError:
            row.update(availability="missing", reason="declared input is not available")
        except OSError as exc:
            row.update(availability="not_checked", reason=str(exc))
        row["declared_hash_matches"] = (
            row["actual_sha256"] == row["declared_sha256"].lower()
            if declared and row["actual_sha256"] else False)
        if key in rename_map:
            row.update(status="renamed" if row["availability"] == "present" else row["availability"],
                       previous_path=old[rename_map[key]]["path"])
        elif not declared:
            row["status"] = "deleted" if row["availability"] == "missing" else "omitted"
        elif row["availability"] != "present":
            row["status"] = row["availability"]
        elif baseline is None and old:
            row["status"] = "added"
        elif baseline and row["actual_sha256"] != baseline["sha256"].lower():
            row["status"] = "modified"
        elif not row["declared_hash_matches"]:
            row["status"] = "modified"
        else:
            row["status"] = "unchanged"
        items.append(row)
    changed = any(r["status"] in {"modified", "added", "deleted", "omitted", "renamed"} for r in items)
    missing = any(r["availability"] != "present" and r["declared_sha256"] for r in items)
    return {"state": "changed" if changed else ("incomplete" if missing else "unchanged"),
            "items": items, "reason": "Declared hashes are never replaced by diagnostic hashes.",
            "missing_inputs": [r["path"] for r in items
                               if r["declared_sha256"] and r["availability"] != "present"]}


def first_review_routes(report):
    routes = {"local": [], "recheck": []}
    for item in report.get("findings", []):
        if item["kind"] == "blocking":
            routes[item["closure"]["mode"]].append(item["id"])
    return routes


def actionable_blockers(report):
    return [item for item in report.get("findings", [])
            if item.get("kind") == "blocking"
            and item.get("domain") in {"implementation", "scientific", "wording"}]


def _receipt_verdict(receipt):
    decision = (receipt.get("report") or {}).get("decision", "未完成")
    report = receipt.get("report") or {}
    task_bound = bool(receipt.get("binding", {}).get("task_approval"))
    unified = (receipt.get("context") or {}).get("review_policy") == "unified"
    routes = None
    if decision == "通过":
        disposition, action = (("fixture_passed", "use_fixture_result_in_offline_run_only")
                               if "unattended" in receipt else
                               ("candidate_passed", "use_candidate_result_in_isolation_only")
                               if receipt.get("binding", {}).get("first_review") else
                               ("approved", "use_current_binding_with_existing_authorization"))
    elif (task_bound or unified) and receipt.get("report") is not None:
        disposition, action = "task_revise", "apply_review_remediation_then_rerun"
    elif receipt.get("report") is None:
        disposition, action = "incomplete_stop", "reconcile_response_before_continuation"
    elif decision == "未完成" and (receipt.get("binding", {}).get("first_review")
                                  or not actionable_blockers(report)):
        disposition, action = "incomplete_stop", "diagnose_missing_evidence_or_contract_no_automatic_resubmit"
    elif receipt["round"] >= 2:
        disposition, action = "needs_user_decision", "stop_dependent_steps_record_disagreement_no_third_round"
    elif decision == "不通过":
        disposition, action = "rejected_stop", "record_rejection_and_decide_scope_no_automatic_resubmit"
    elif receipt.get("binding", {}).get("first_review") and receipt["round"] == 1:
        routes = first_review_routes(report)
        disposition, action = (
            ("recheck_required", "verify_repairs_then_review_remaining_judgments_and_account_for_every_old_blocker")
            if routes["recheck"] else
            ("local_verification_required", "apply_exact_edits_then_verify_locally_no_resubmit"))
    else:
        disposition, action = "task_revise", "apply_review_remediation_then_rerun"
    return {"disposition": disposition, "next_action": action,
            **({"local_verification_ids": routes["local"], "recheck_ids": routes["recheck"]}
               if routes is not None else {})}


def receipt_action(receipt):
    return resolve_review_action(receipt)


def response_record_path(pack, intent_id):
    if not isinstance(intent_id, str) or not intent_id:
        raise ValueError("terminal response requires the send intent")
    return str(Path(pack).absolute().parent /
               (".review.response-" + sha256_bytes(intent_id.encode()) + ".json"))


def pending_receipt_path(directory, intent_id):
    return os.path.join(directory, ".audit-receipt-" + intent_id + ".pending")


def resolve_review_action(validated_receipt=None, **_ignored):
    if validated_receipt is None:
        return {"disposition": "incomplete_stop", "next_action": "prepare_initial_review",
                "requirements": []}
    return {**_receipt_verdict(validated_receipt), "requirements": []}
