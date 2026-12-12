"""Read-only facts about review inputs; never constructs a sendable binding."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import review_evidence


def compare_file_bindings(current, previous=(), *, renames=()):
    def indexed(rows):
        result = {}
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("path"), str)
                    or not re.fullmatch(r"[a-fA-F0-9]{64}", str(row.get("sha256", "")))):
                raise ValueError("file comparison needs paths and complete SHA256 values")
            key = review_evidence.identity(row["path"])
            if key in result:
                raise ValueError("duplicate path in comparison")
            result[key] = dict(row, path=str(Path(row["path"]).resolve()))
        return result

    now, old = indexed(current), indexed(previous)
    rename_map, renamed_old = {}, set()
    for row in renames:
        origin, destination = (review_evidence.identity(row[key]) for key in ("from", "to"))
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
        path = (declared or baseline)["path"]
        row = {"path": path, "declared_sha256": (declared or {}).get("sha256"),
               "previous_sha256": (baseline or {}).get("sha256"), "actual_sha256": None}
        try:
            raw = Path(path).read_bytes()
            row.update(availability="present", actual_sha256=hashlib.sha256(raw).hexdigest())
        except FileNotFoundError:
            row.update(availability="missing", reason="declared input is not available")
        except OSError as exc:
            row.update(availability="not_checked", reason=str(exc))
        row["declared_hash_matches"] = (
            row["actual_sha256"] == row["declared_sha256"].lower()
            if declared and row["actual_sha256"] else False)
        if key in rename_map:
            row.update(status="renamed" if row["availability"] == "present" else row["availability"],
                       previous_path=baseline["path"])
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
    routes = None
    if decision == "通过":
        disposition, action = (("fixture_passed", "use_fixture_result_in_offline_run_only")
                               if "unattended" in receipt else
                               ("candidate_passed", "use_candidate_result_in_isolation_only")
                               if receipt.get("binding", {}).get("first_review") else
                               ("approved", "use_current_binding_with_existing_authorization"))
    elif receipt.get("unattended") and receipt.get("report") is not None:
        disposition, action = (
            ("unattended_limit", "apply_bounded_repairs_validate_then_continue_independent_work_only")
            if receipt["round"] >= 3 else
            ("unattended_revise", "verify_bounded_repairs_before_next_preapproved_round"))
    elif receipt.get("report") is None and (receipt.get("context") or {}).get("review_policy") == "unified":
        disposition, action = "incomplete_stop", "reconcile_response_before_continuation"
    elif (receipt.get("report") is not None
          and (receipt.get("context") or {}).get("review_policy") == "unified"
          and decision == "未完成"
          and not actionable_blockers(receipt.get("report") or {})
          and not receipt.get("binding", {}).get("remediation_progress")):
        disposition, action = "incomplete_stop", "diagnose_missing_evidence_or_contract_no_automatic_resubmit"
    elif receipt.get("report") is not None and (
            (receipt.get("context") or {}).get("review_policy") == "unified"
            or receipt.get("binding", {}).get("task_approval")):
        disposition, action = "task_revise", "repair_verify_progress_then_continue_within_task_budget"
    elif receipt["round"] >= 2 and receipt.get("report") is not None:
        disposition, action = "needs_user_decision", "stop_dependent_steps_record_disagreement_no_third_round"
    elif decision == "未完成" and (
            receipt.get("binding", {}).get("first_review")
            or not actionable_blockers(receipt.get("report") or {})):
        disposition, action = "incomplete_stop", "diagnose_missing_evidence_or_contract_no_automatic_resubmit"
    elif decision == "不通过":
        disposition, action = "rejected_stop", "record_rejection_and_decide_scope_no_automatic_resubmit"
    elif receipt.get("binding", {}).get("first_review") and receipt["round"] == 1:
        routes = first_review_routes(receipt["report"])
        disposition, action = (
            ("recheck_required", "verify_repairs_then_review_remaining_judgments_and_account_for_every_old_blocker")
            if routes["recheck"] else
            ("local_verification_required", "apply_exact_edits_then_verify_locally_no_resubmit"))
    else:
        disposition, action = "revise_once", "apply_bounded_reviewer_patch_verify_then_at_most_one_incremental_review"
    return {"disposition": disposition, "next_action": action,
            **({"local_verification_ids": routes["local"], "recheck_ids": routes["recheck"]}
               if routes is not None else {})}


_UNRECONCILED_REASON = "Preserve this request and guard; reconcile its local evidence before another send."
_SEND_ACTIONS = {
    "received_unreconciled": "reconcile_received_response_no_automatic_resubmit",
    "unknown": "reconcile_unknown_send_no_automatic_resubmit",
    "unverifiable": "reconcile_unknown_send_no_automatic_resubmit",
}


def receipt_action(receipt):
    """Project the recorded verdict, without claiming anything about current authority."""
    result = resolve_review_action(receipt)
    result.pop("requirements")
    return result


def response_record_path(pack, guard_id):
    if not isinstance(guard_id, str) or not guard_id:
        raise ValueError("terminal response requires a send guard identity")
    return str(Path(pack).absolute().parent /
               (".review.response-" + hashlib.sha256(guard_id.encode()).hexdigest() + ".json"))


def inspect_send_state(pack, review_id, point):
    """Read local send evidence; never reconcile history or release a guard."""
    import review_ledger
    key = hashlib.sha256(json.dumps([review_id, point], ensure_ascii=False).encode()).hexdigest()
    lock = Path(pack).resolve().parent / (".review-send-" + key + ".lock")
    state = {"state": "not_observed", "gate_passed": False,
             "limitations": "Local evidence only; ledger reconciliation and authorization remain unchecked."}
    try:
        if not lock.exists():
            return state
        state.update(state="unknown", guard=str(lock),
                     next_action=_SEND_ACTIONS["unknown"])
        guard_proof = review_ledger._bound_file(str(lock))
        guard = review_ledger._read_json(str(lock))
        original_pack = Path(guard["pack"])
        if (guard["review_id"] != review_id or guard["point"] != point
                or original_pack.resolve().parent != lock.parent):
            raise ValueError("send guard belongs to a different package or object")
        path = response_record_path(original_pack, guard.get("guard_id"))
        if not os.path.lexists(review_ledger._long_path(path)):
            return state
        proof = review_ledger._bound_file(path)
        record = review_ledger._read_json(path)
        binding = record["binding"]
        if (record.get("schema") not in {"research-session/review-response/v1", "research-session/review-response/v2"}
                or not review_evidence.same_file_proof(record.get("guard"), guard_proof)
                or record.get("guard_id") != guard["guard_id"]
                or binding.get("review_id") != review_id or binding.get("point") != point
                or binding.get("pack_sha256") != guard["pack_sha256"]
                or record.get("response_received") is not True
                or any(record.get(field) is not False
                       for field in ("gate_passed", "review_completed", "review_counted"))
                or not isinstance(record.get("intent_id"), str) or not record["intent_id"]
                or not re.fullmatch(r"[a-f0-9]{64}", str(record.get("response_sha256")))
                or type(record.get("response_bytes")) is not int or record["response_bytes"] <= 0):
            raise ValueError("terminal response is not bound to this send guard and original inputs")
        if review_evidence.timestamp(record["created_at"]) < review_evidence.timestamp(guard["created_at"]):
            raise ValueError("terminal response predates its send guard")
        content = {"state": "unavailable", "reason": "legacy_metadata_only"}
        if record["schema"] == "research-session/review-response/v2":
            body = record.get("response_body")
            if (not isinstance(body, dict) or not isinstance(body.get("text"), str)
                    or not body["text"] or body.get("encoding") != "utf-8"
                    or type(body.get("bytes")) is not int
                    or body["bytes"] != len(body["text"].encode("utf-8"))
                    or body.get("sha256") != hashlib.sha256(body["text"].encode("utf-8")).hexdigest()
                    or record.get("response_hash_scope") != "transport_normalized_utf8"):
                raise ValueError("saved response body is missing or its bytes/SHA256 do not match")
            content = {"state": "available", "path": path, "json_pointer": "/response_body/text",
                       "sha256": body["sha256"], "bytes": body["bytes"], "encoding": body["encoding"],
                       "redaction": body.get("redaction")}
        changed = []
        pack_proof = dict(path=str(original_pack), sha256=binding["pack_sha256"])
        pending = lock.parent / (".audit-receipt-" + guard["guard_id"] + ".pending")
        published = Path(str(original_pack) + ".review.json")
        closeout_source = published if published.is_file() else pending
        if closeout_source.is_file():
            _, closeout = review_ledger._read_json_snapshot(closeout_source)
            if (review_evidence.same_file_proof(closeout.get("terminal_response"), proof)
                    and closeout.get("intent_id") == record["intent_id"]
                    and closeout.get("guard_id") == guard["guard_id"]
                    and closeout.get("binding") == binding
                    and review_evidence.identity(closeout["pack"]["path"]) == review_evidence.identity(original_pack)):
                pack_raw = original_pack.read_bytes()
                before = closeout["pack"]["before_bytes"]
                digest = closeout["pack"]["after_sha256"]
                appendix = closeout["pack"].get("appendix")
                expected = pack_raw[:before] + appendix.encode("utf-8") if isinstance(appendix, str) else pack_raw
                if (hashlib.sha256(pack_raw[:before]).hexdigest() == binding["pack_sha256"]
                        and hashlib.sha256(expected).hexdigest() == digest and expected.startswith(pack_raw)):
                    pack_proof["sha256"] = hashlib.sha256(pack_raw).hexdigest()
                    state["local_closeout_available"] = True
        elif content["state"] == "available":
            draft = record.get("receipt_draft")
            if (isinstance(draft, dict) and "unattended" not in draft
                    and draft.get("binding") == binding
                    and draft.get("intent_id") == record["intent_id"]
                    and draft.get("guard_id") == guard["guard_id"]
                    and review_evidence.identity(draft["pack"]["path"]) == review_evidence.identity(original_pack)):
                state["local_closeout_available"] = True
        for row in [pack_proof, *binding["files"]]:
            try:
                if hashlib.sha256(Path(row["path"]).read_bytes()).hexdigest() == row["sha256"]:
                    continue
                reason = "bytes_changed"
            except OSError as exc:
                reason = type(exc).__name__
            changed.append({"path": row["path"], "reason": reason})
        state.update(state="received_unreconciled", terminal_response=proof, response_received=True,
                     response_content=content,
                     upstream=record["upstream"], intent_id=record["intent_id"],
                     current_inputs_match=not changed, changed_inputs=changed,
                     next_action=_SEND_ACTIONS["received_unreconciled"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        state.update(state="unverifiable", error=str(exc),
                     next_action=_SEND_ACTIONS["unverifiable"])
    return state


def derive_next_action(*, rules, files, receipt, authorization, consumer, preparation=None, send_state=None,
                       validated_receipt=None, binding_verified=False):
    result = resolve_review_action(
        validated_receipt, dimensions=dict(rules=rules, files=files, receipt=receipt,
                                           authorization=authorization, consumer=consumer),
        preparation=preparation, send_state=send_state, binding_verified=binding_verified)
    result.pop("disposition")
    return result


def resolve_review_action(validated_receipt=None, *, dimensions=None, preparation=None,
                          send_state=None, binding_verified=False):
    """Resolve a recorded verdict and, when supplied, today's local action facts."""
    send_action = _SEND_ACTIONS.get((send_state or {}).get("state"))
    if dimensions is None:
        if send_action:
            return {"disposition": "incomplete_stop", "next_action": send_action, "requirements": [
                {"condition": "unreconciled_send", "reason": _UNRECONCILED_REASON, "affected_actions": ["send"]}]}
        return {**_receipt_verdict(validated_receipt), "requirements": []}

    rules, files, receipt, authorization, consumer = (
        dimensions[key] for key in ("rules", "files", "receipt", "authorization", "consumer"))
    if validated_receipt is not None and receipt.get("state") == "valid":
        verdict = _receipt_verdict(validated_receipt)
        disposition = verdict["disposition"]
        historical_stop = (disposition in {"needs_user_decision", "rejected_stop", "incomplete_stop"}
                           or receipt.get("review_policy") == "unified")
        if (binding_verified or disposition in {"candidate_passed", "fixture_passed"}
                or (files.get("state") == "changed" and historical_stop)):
            receipt = dict(receipt, continuation=verdict)
            dimensions = dict(dimensions, receipt=receipt)

    requirements = []

    def require(key, reason, actions=("send", "execute", "register", "finalize")):
        requirements.append({"condition": key, "reason": reason, "affected_actions": list(actions)})

    if receipt.get("state") == "foreign":
        require("receipt_identity", receipt["reason"])
    if preparation and preparation.get("state") == "wrong_directory":
        require("review_directory", preparation["reason"], ("prepare_review", "send"))
        requirements[-1].update(canonical=preparation["canonical"], owner="pack_author")
    continuation = receipt.get("continuation", {})
    disposition = continuation.get("disposition")
    isolated_pass = disposition in {"candidate_passed", "fixture_passed"}
    if send_action:
        require("unreconciled_send", "Preserve this request and guard; reconcile its local evidence before another send.",
                ("send",))
    if disposition in {"needs_user_decision", "rejected_stop"}:
        require("user_decision", "Preserve the verdict; only independent authorized work can continue.")
    missing = (files.get("missing_inputs") or files.get("scope_error")
               or files.get("state") in {"incomplete", "invalid", "not_checked"})
    if missing or receipt.get("state") in {"invalid", "not_checked"}:
        require("evidence", files.get("error") or receipt.get("error") or "Recover specified original evidence.")
    if rules.get("state") not in {"current", "compatible"}:
        require("rules_sha256", rules.get("reason", "No exact verified rules transition."))
    inactive = authorization.get("state") in {"expired", "revoked", "superseded", "invalid"}
    if inactive:
        require("task_authorization", authorization.get("reason", "Current task approval is not effective."),
                ("send",))
    changed_pass = not isolated_pass and receipt.get("decision") == "通过" and files.get("state") == "changed"
    if changed_pass and authorization.get("version_rechecks") is not True:
        require("version_authorization", "Explicit authorization for this version review is missing.", ("send",))
    if consumer.get("state") == "incompatible":
        require("consumer_compatibility", consumer.get("reason", "Project consumer needs adaptation."),
                ("send", "execute", "register", "finalize"))
    elif changed_pass and consumer.get("state") != "compatible":
        require("consumer_compatibility", "Version send requires verified project consumer evidence.", ("send",))
    if files.get("state") == "changed":
        require("current_review_binding", "Historical pass does not cover changed material.",
                ("execute", "register", "finalize"))
    if receipt.get("state") == "foreign":
        action = "select_matching_receipt"
    elif preparation and preparation.get("state") == "wrong_directory":
        action = "prepare_review_in_authoritative_directory"
    elif any(r["condition"] == "evidence" for r in requirements):
        action = "recover_evidence"
    elif rules.get("state") not in {"current", "compatible"}:
        action = "establish_rules_compatibility"
    elif send_action:
        action = send_action
    elif isolated_pass:
        action = continuation["next_action"]
    elif inactive and (receipt.get("decision") != "通过" or files.get("state") != "unchanged"):
        action = "renew_task_authorization"
    elif receipt.get("state") == "absent":
        action = "prepare_initial_review"
    elif changed_pass:
        action = "prepare_version_review"
    elif continuation:
        action = continuation["next_action"]
    elif receipt.get("decision") in {"待整改", "不通过"} or (
            receipt.get("decision") == "未完成" and receipt.get("actionable_blockers")):
        action = "prepare_remediation"
    elif receipt.get("decision") == "未完成":
        action = "recover_evidence"
    else:
        action = "follow_previous_verdict"
    unverified = ["ledger_balance", "send_history", "current_service_route", "project_execution_gates"]
    unverified += [key for key, value in dimensions.items() if value.get("state") == "not_checked"]
    explanation = ""
    if action == "prepare_version_review":
        explanation = "第 %s 轮通过适用于修改前的文件。当前可准备新版点 %s 的差异和验证材料" % (
            receipt.get("round", "?"), receipt.get("point", "?"))
        if consumer.get("state") == "incompatible":
            explanation += "，并处理项目端的新版回执读取"
        if authorization.get("version_rechecks") is not True:
            explanation += "；正式送审还缺本次版本复核授权"
        explanation += "。"
    return {**dimensions, "disposition": "incomplete_stop" if send_action else disposition,
            "next_action": action, "requirements": requirements,
            "summary": explanation,
            "blocked_steps": list(dict.fromkeys(r["condition"] for r in requirements)),
            "unverified": unverified, "ready": False, "gate_passed": False, "review_completed": False}


def inspect_authorization(path, binding, scope, *, changed_pass=False, version_approval=None,
                          previous=None, previous_path=None):
    if not path:
        result = {"state": "not_required_for_controlled", "version_rechecks": False,
                  "reason": "Controlled review still requires its explicit version decision."}
        if version_approval and previous is not None:
            import review_version
            try:
                result["version_permission"] = review_version.validate_authorization(
                    version_approval, previous_path, previous, binding, scope, 0, for_send=False)
                result["version_rechecks"] = True
            except (ValueError, KeyError, TypeError, OSError) as exc:
                result["version_permission_error"] = str(exc)
        return result
    import review_task
    try:
        chain = review_task.approval_chain(path, binding["files"])
        data, _, effective, deadline = chain[review_task.identity(path)]
        now = review_task.dt.datetime.now(review_task.dt.timezone.utc)
        time_limit = {"deadline": deadline.isoformat()} if deadline is not None else {}
        if not review_task.within_window(now, effective, deadline):
            return {"state": "expired", **time_limit,
                    "reason": "Current approval is outside its effective time window."}
        event = review_task.approval_version(data) == 2
        checked = review_task.validate(path, binding, scope, 0, for_send=event)
        enabled = data.get("allow_version_rechecks") is True
        result = {"state": "valid", "version_rechecks": enabled, "mode": data["mode"],
                **time_limit, "budget": "not_checked",
                "version_approval": "not_checked" if version_approval else "absent",
                "reason": "Checked scope, evidence and any recorded time limits. Ledger and usage not inspected."}
        if (event or version_approval) and previous is not None:
            import review_version
            try:
                result["version_permission"] = review_version.validate_authorization(
                    version_approval, previous_path, previous, dict(binding, task_approval=checked),
                    scope, 0, for_send=False)
                result["version_rechecks"] = True
            except (ValueError, KeyError, TypeError, OSError) as exc:
                result["version_permission_error"] = str(exc)
        return result
    except review_task.InactiveAuthorization as exc:
        return {"state": exc.state, "reason": str(exc), "version_rechecks": False}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return {"state": "invalid", "reason": str(exc), "version_rechecks": False}


def inspect_consumer(path, *, expected_target=None):
    if not path:
        return {"state": "not_checked", "reason": "No project consumer compatibility evidence supplied."}
    try:
        record = json.loads(Path(path).read_bytes())
        if record.get("schema") != "research-session/consumer-check/v1":
            raise ValueError("unknown consumer check schema")
        target = record.get("target")
        if (not isinstance(target, dict) or target.get("receipt_schema") not in
                {"research-session/review/v1", "research-session/review/v2"}
                or type(target.get("revision")) is not int or target["revision"] < 1
                or type(target.get("round")) is not int or target["round"] < 1):
            raise ValueError("consumer check needs a specific target receipt contract/revision/round")
        if expected_target is not None and any(target.get(k) != v for k, v in expected_target.items()):
            raise ValueError("consumer compatibility evidence targets a different receipt revision or round")
        evidence = record.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise ValueError("consumer check needs bound source evidence")
        files = {}
        for row in evidence:
            raw = review_evidence.bound_file(row["path"],
                {review_evidence.identity(row["path"]): row}, row["sha256"])
            files[review_evidence.identity(row["path"])] = row
        reason = record.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("consumer check needs an evidence explanation")
        if record.get("compatible") is True:
            verification = record["verification"]
            review_evidence.bound_file(verification["path"],
                {review_evidence.identity(verification["path"]): verification}, verification["sha256"])
            files[review_evidence.identity(verification["path"])] = verification
            checked = review_evidence.validate_verification(verification["path"], files)
            if checked["exit_code"] != 0:
                raise ValueError("consumer compatibility verification failed")
            inputs = json.loads(Path(verification["path"]).read_bytes())["inputs"]
            bound = {review_evidence.identity(row["path"]) for row in inputs}
            if review_evidence.identity(evidence[0]["path"]) not in bound:
                raise ValueError("consumer verification does not bind the declared consumer source")
            state = "compatible"
        elif record.get("compatible") is False and record.get("basis") == "static_counterexample":
            state = "incompatible"
        else:
            raise ValueError("consumer compatibility lacks verification or a static counterexample")
        return {"state": state, "reason": reason, "target": target, "evidence": evidence,
                "record_sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                "limitations": "This is bound local evidence, not reviewer identity or execution authorization."}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"state": "not_checked", "error": str(exc), "reason": "Consumer evidence could not be verified."}
