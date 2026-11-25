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


def derive_next_action(*, rules, files, receipt, authorization, consumer):
    dimensions = dict(rules=rules, files=files, receipt=receipt,
                      authorization=authorization, consumer=consumer)
    requirements = []

    def require(key, reason, actions=("send", "execute", "register", "finalize")):
        requirements.append({"condition": key, "reason": reason, "affected_actions": list(actions)})

    missing = (files.get("missing_inputs") or files.get("scope_error")
               or files.get("state") in {"incomplete", "invalid", "not_checked"})
    if missing or receipt.get("state") in {"invalid", "not_checked"}:
        require("evidence", files.get("error") or receipt.get("error") or "Recover specified original evidence.")
    if rules.get("state") not in {"current", "compatible"}:
        require("rules_sha256", rules.get("reason", "No exact verified rules transition."))
    expired = authorization.get("state") in {"expired", "revoked", "invalid"}
    if expired:
        require("task_authorization", authorization.get("reason", "Current task approval is not effective."))
    changed_pass = receipt.get("decision") == "通过" and files.get("state") == "changed"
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
    if any(r["condition"] == "evidence" for r in requirements):
        action = "recover_evidence"
    elif rules.get("state") not in {"current", "compatible"}:
        action = "establish_rules_compatibility"
    elif expired:
        action = "renew_task_authorization"
    elif receipt.get("state") == "absent":
        action = "prepare_initial_review"
    elif changed_pass:
        action = "prepare_version_review"
    elif receipt.get("decision") in {"待整改", "不通过"}:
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
    return {**dimensions, "next_action": action, "requirements": requirements,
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
        if not effective <= now < deadline:
            return {"state": "expired", "deadline": deadline.isoformat(),
                    "reason": "Current approval is outside its effective time window."}
        review_task.validate(path, binding, scope, 0, for_send=False)
        enabled = data.get("allow_version_rechecks") is True
        result = {"state": "valid", "version_rechecks": enabled, "mode": data["mode"],
                "deadline": deadline.isoformat(), "budget": "not_checked",
                "version_approval": "not_checked" if version_approval else "absent",
                "reason": "Only scope, evidence and time checked; ledger and request balance not inspected."}
        if version_approval and previous is not None:
            import review_version
            try:
                checked = dict(binding, task_approval=review_task.validate(
                    path, binding, scope, 0, for_send=False))
                result["version_permission"] = review_version.validate_authorization(
                    version_approval, previous_path, previous, checked, scope, 0, for_send=False)
                result["version_rechecks"] = True
            except (ValueError, KeyError, TypeError, OSError) as exc:
                result["version_permission_error"] = str(exc)
        return result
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
            if evidence[0]["path"] not in {row["path"] for row in inputs}:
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
