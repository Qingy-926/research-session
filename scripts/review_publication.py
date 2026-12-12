"""Persist response evidence, finish saved responses and publish receipts."""
import datetime
import json
import os
import uuid
import review_continuity
import review_evidence
import review_ledger
import review_receipt
import review_version
import run_manifest
from review_plan import REVIEW_REASONING_EFFORT
from review_paths import guard_path as _guard_path, _publish_bytes
from review_baseline import _read_predecessor, cycle_of
from review_receipt import load_receipt, open_bytes, parse_review, receipt_context, review_contract, sha256_hex
from review_rules import same_review_binding
from review_transport import extract_text, has_failed_response, upstream_diagnostic

POINT_TIER = {
    1: "协议审计 / 关键裁决",
    2: "出数后复核",
    3: "对外措辞 / 关键裁决",
}
# A transport error or 5xx does not prove that the upstream did not process the request.
RETRY_ATTEMPTS = 1


def _receipt_diagnostics(sent, round_number, report, baseline):
    diagnostics = dict(sent, round=round_number)
    if report is None:
        return diagnostics
    findings = report["findings"]
    ids = {row["id"] for row in findings}
    old_ids = {row["id"] for row in baseline["report"]["findings"]} if baseline else set()
    return {
        **diagnostics,
        "decision": report["decision"],
        "finding_count": len(findings),
        "blocking_count": sum(row["kind"] == "blocking" for row in findings),
        "closed_count": sum(row.get("status") == "已解决" for row in report["closed_findings"]),
        "new_finding_ids": sorted(ids - old_ids),
        "repeated_finding_ids": sorted(ids & old_ids),
    }


def draft_receipt(args, binding, pack, prior, entry, guard_id, sent_at, saved_body, pack_lint):
    previous, baseline, recovered_previous, rules_transition = prior
    original, body_sha, checklist_count = pack.original, pack.digest, len(pack.items)
    route = binding["route"]
    model, provider = binding["model"], route.get("provider", "responses")
    claimed_intent_id, revision_value = entry["intent_id"], entry.get("revision", 1)
    cycle_value = cycle_of(previous) if previous else 1
    first_review = binding.get("first_review") if not baseline else None
    text = extract_text(saved_body)
    validation_error = None
    try:
        report = parse_review(text, checklist_count, baseline, binding.get("disputes"), first_review=first_review)
    except (ValueError, KeyError, TypeError) as exc:
        report = None
        validation_error = "裁决合同未通过: %s" % exc

    now = datetime.datetime.now().astimezone()
    ts = now.strftime("%Y-%m-%d %H:%M:%S%z")
    block = (
        "\n\n---\n\n"
        f"## 5. 复核结论（{model} 于 {ts} 自动填写）\n\n"
        "- 包内原有「## 5. 复核结论（Codex 填写）」占位段按纪律原样保留，实际结论见本节。\n"
        f"- 请求的审计模型：`{model}`；复核用途：{POINT_TIER[args.point]}\n"
        f"- 请求的推理强度：`{REVIEW_REASONING_EFFORT}`（上游实际采用情况未由本脚本核验）\n"
        f"- 发送时本地通道/provider：`{provider}`\n"
        f"- 复核点：{args.point}；包正文 sha256（本节追加前）：`{body_sha}`\n"
        f"- 通道：`{route.get('url', 'offline-fixture')}`；路由模型：`{route.get('wire_model', model)}`（请求值，不代表已核验上游实际身份）\n"
        "- 本次为**自动送审**：结论属审查意见，不是证据，不改变证据层级。\n\n"
        f"{text.rstrip()}\n"
    )
    expected_after = original + block.encode("utf-8")
    receipt = {
        "schema": review_version.V2_SCHEMA if "version" in binding else "research-session/review/v1",
        "intent_id": claimed_intent_id,
        "guard_id": guard_id,
        "cycle": cycle_value,
        "round": (baseline["round"] if baseline else 0) + int(report is not None),
        "review_counted": report is not None,
        "raw_report": text,
        "pack_lint": pack_lint, "attempt_receipts": [],
        "output_budget": {"first_cap": args.max_output_tokens, "truncation_retry_cap": None,
                          "effective_cap": args.max_output_tokens, "http_attempt_limit_per_send": RETRY_ATTEMPTS},
        "binding": binding, "report": report, "error": validation_error,
        "sent_at": sent_at.isoformat(),
        "created_at": now.isoformat() if args.task_approval else ts,
        "previous": os.path.abspath(args.previous) if args.previous else None,
        "new_cycle": previous.get("new_cycle") if previous else None,
        "recovered_previous": recovered_previous or (
            previous.get("recovered_previous") if previous else None),
        "rules_transition": rules_transition,
        "pack": {"path": os.path.abspath(args.pack), "before_bytes": len(original),
                 "after_sha256": sha256_hex(expected_after), "appendix": block},
    }
    receipt["context"] = {
        "scope": "isolated_candidate" if binding.get("first_review") else "formal",
        "stage": "version_initial" if args.version_review else "remediation" if baseline else "initial",
        "report_contract": review_contract(checklist_count, baseline, first_review=first_review)["version"],
        "plugin_version": run_manifest.component_versions().get("plugin", "unknown"),
        "revision": revision_value, "interpretation": "declared",
        **({"review_policy": "unified"} if not binding.get("first_review") else {}),
    }
    if "version" in binding:
        receipt.update(revision=revision_value, version_parent=binding["version"]["parent"])
    if "diagnostics" in entry:
        receipt["diagnostics"] = _receipt_diagnostics(entry["diagnostics"], receipt["round"], report, baseline)
    return receipt, expected_after


def review_result(receipt, path, reused=False):
    decision = (receipt.get("report") or {}).get("decision", "未完成")
    passed = decision == "通过"
    completed = receipt.get("report") is not None and receipt.get("error") is None
    fixture = "unattended" in receipt
    action = review_continuity.receipt_action(receipt)
    repairs = [f["id"] for f in (receipt.get("report") or {}).get("findings", [])
               if isinstance(f.get("repair"), dict) and f["repair"].get("status") == "patch_proposed"]
    context = receipt_context(receipt)
    candidate = context["scope"] == "isolated_candidate"
    return {"ok": passed, "review_completed": completed, "gate_passed": passed and not fixture and not candidate,
            **({"candidate_gate_passed": passed} if candidate else {}),
            **({"offline_fixture": True, "fixture_gate_passed": passed} if fixture else {}),
            "decision": decision, "stage": "done", "round": receipt["round"],
            "cycle": cycle_of(receipt),
            "revision": receipt.get("revision", 1), "context": context,
            **action,
            "proposed_repair_ids": repairs,
            "review_counted": receipt.get("review_counted", receipt.get("report") is not None),
            "receipt": os.path.abspath(path), "reused": reused, "binding": receipt["binding"],
            **({"receipt_sha256": sha256_hex(open_bytes(path))}
               if "local_verification_ids" in action and os.path.isfile(path) else {}),
            "error": receipt.get("error")}, (0 if passed else 2 if decision == "未完成" else 3)


def save_terminal_response(pack, binding, raw, saved, receipt):
    """Persist receipt of a full response before checking mutable current inputs."""
    intent_id, guard_id = receipt["intent_id"], receipt["guard_id"]
    if not isinstance(intent_id, str) or not intent_id:
        raise ValueError("terminal response requires the original send intent")
    path = review_continuity.response_record_path(pack, guard_id)
    lock = _guard_path(os.path.dirname(os.path.abspath(pack)), binding["review_id"], binding["point"])
    guard = review_ledger._read_json(lock)
    if (guard.get("guard_id") != guard_id or guard.get("pack_sha256") != binding["pack_sha256"]
            or guard.get("review_id") != binding["review_id"] or guard.get("point") != binding["point"]
            or review_ledger.norm_path(guard["pack"]) != review_ledger.norm_path(pack)):
        raise ValueError("send guard changed before saving the terminal response")
    raw_bytes, saved_bytes = raw.encode("utf-8"), saved.encode("utf-8")
    diagnostic = upstream_diagnostic(saved)
    value = dict(schema="research-session/review-response/v2", binding=binding,
                 intent_id=intent_id, guard_id=guard_id, guard=review_ledger._bound_file(lock),
                 cycle=receipt["cycle"], revision=receipt["context"]["revision"], response_received=True,
                 response_sha256=sha256_hex(raw_bytes), response_bytes=len(raw_bytes),
                 response_hash_scope="transport_normalized_utf8",
                 response_body={"text": saved, "sha256": sha256_hex(saved_bytes), "bytes": len(saved_bytes),
                                "encoding": "utf-8",
                                "redaction": "configured_credential_and_bearer_sk_patterns"},
                 upstream={key: diagnostic[key] for key in ("response_id", "response_status")
                           if key in diagnostic},
                 receipt_draft=receipt,
                 gate_passed=False, review_completed=False, review_counted=False,
                 created_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    _publish_evidence(path, value, ".review-response-")
    return review_ledger._bound_file(path)


def save_failed_attempt(pack, binding, details, cap):
    """Persist diagnostics without a substantive round or an immutable review receipt."""
    value = dict(details, schema="research-session/review-attempt/v1", binding=binding,
                 max_output_tokens=cap, review_counted=False, review_completed=False, gate_passed=False,
                 created_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    path = os.path.abspath(pack) + ".attempt-" + uuid.uuid4().hex + ".json"
    _publish_evidence(path, value, ".review-attempt-")
    return path


def _publish_evidence(path, value, prefix):
    text = json.dumps(value, ensure_ascii=True, indent=2) + "\n"
    _publish_bytes(path, text.replace("\n", os.linesep).encode("utf-8"), prefix, ".pending")


def _append_verified(pack, before, suffix, error):
    with open(pack, "r+b") as stream:
        info = os.fstat(stream.fileno())
        if (not review_ledger._ordinary_unlinked_file(pack) or info.st_nlink != 1
                or not os.path.samestat(info, os.stat(pack)) or stream.read() != before):
            raise ValueError(error)
        stream.write(suffix)
        stream.flush()
        os.fsync(stream.fileno())


def _saved_response(pack, pack_bytes, source, binding, guard, guard_raw):
    ledger = review_ledger
    if os.path.isfile(source):
        raw = open_bytes(source)
        receipt = json.loads(raw)
    else:
        state = review_continuity.inspect_send_state(pack, binding["review_id"], binding["point"])
        if not state.get("local_closeout_available") or not state.get("current_inputs_match"):
            raise ValueError("no complete response matches the original package and current inputs")
        proof = state["terminal_response"]
        response_raw = open_bytes(proof["path"])
        if sha256_hex(response_raw) != proof["sha256"]:
            raise ValueError("saved terminal response changed during closeout")
        receipt = json.loads(response_raw)["receipt_draft"]
        receipt["terminal_response"] = proof
        raw = receipt_bytes(receipt)
    if (receipt["binding"] != binding or receipt["guard_id"] != guard["guard_id"]
            or open_bytes(pack) != pack_bytes or ledger.norm_path(receipt["pack"]["path"]) != ledger.norm_path(pack)):
        raise ValueError("saved receipt or package no longer matches the original request")
    proof = receipt["terminal_response"]
    response_raw = open_bytes(proof["path"])
    response = json.loads(response_raw)
    if (sha256_hex(response_raw) != proof["sha256"]
            or response.get("guard", {}).get("sha256") != sha256_hex(guard_raw)
            or response.get("binding") != binding or response.get("intent_id") != receipt["intent_id"]
            or response.get("guard_id") != guard["guard_id"]):
        raise ValueError("saved terminal response belongs to another guard generation")
    return raw, receipt, response


def _validate_draft(args, binding, receipt, response, checklist_count):
    draft = response.get("receipt_draft")
    if draft is not None:
        if ({key: value for key, value in receipt.items() if key != "terminal_response"} != draft
                or receipt.get("previous") != (os.path.abspath(args.previous) if args.previous else None)
                or has_failed_response(response["response_body"]["text"])
                or receipt["raw_report"] != extract_text(response["response_body"]["text"])):
            raise ValueError("saved receipt, terminal response or predecessor differs from the original request")
        if receipt["report"] is not None:
            baseline = None
            if args.previous and not args.version_review:
                baseline, _ = _read_predecessor(args, binding, checklist_count)
            report = parse_review(receipt["raw_report"], checklist_count, baseline, binding.get("disputes"),
                                  first_review=binding.get("first_review") if baseline is None else None)
            if (report != receipt["report"] or receipt["review_counted"] is not True
                    or receipt["round"] != (baseline["round"] + 1 if baseline else 1)):
                raise ValueError("saved receipt draft does not match the parsed response")


def finish_review(args, scope, binding, pack_bytes, checklist_count, make_binding, stage_receipt):
    """Complete an already-written package from its original response, locally."""
    ledger = review_ledger
    pack = os.path.abspath(args.pack)
    receipt_path = pack + ".review.json"
    guard_path = _guard_path(scope["canonical"], binding["review_id"], binding["point"])
    with ledger.refreshed_history(args.ledger_dir, scope) as entries:
        if not os.path.isfile(guard_path):
            receipt = load_receipt(receipt_path, checklist_count)
            registered = ledger.receipt_entry(scope, binding, receipt_path, receipt, cycle_of(receipt))
            if receipt["binding"] != binding or not any(
                    entry["kind"] == "receipt" and entry["receipt_sha256"] == registered["receipt_sha256"]
                    and entry["project_id"] == scope["project_id"] for entry in entries):
                raise ValueError("no matching completed review to reconcile")
            current = make_binding(args, binding["model"], binding["pack_sha256"], for_send=False,
                                   sent_at=review_evidence.receipt_send_time(receipt))
            if not same_review_binding(current, binding, action="finish_review"):
                raise ValueError("current review inputs changed during local closeout")
            return receipt_path
        guard_raw, guard = ledger._read_json_snapshot(guard_path)
        if ledger.norm_path(guard["pack"]) != ledger.norm_path(pack):
            raise ValueError("original send guard belongs to another package")
        pending = review_continuity.pending_receipt_path(scope["canonical"], guard["guard_id"])
        published = os.path.isfile(receipt_path)
        source = receipt_path if published else pending
        owner = ledger._pid_started_at(guard["pid"])
        if owner is not None and owner == guard["owner_started_at"]:
            raise ValueError("original review owner is still running")
        raw, receipt, response = _saved_response(pack, pack_bytes, source, binding, guard, guard_raw)
        intents = [entry for entry in entries if entry["kind"] == "send_intent"
                   and entry.get("intent_id") == receipt["intent_id"]]
        if (len(intents) != 1 or intents[0]["project_id"] != scope["project_id"]
                or ledger._object_key(intents[0]) != (binding["review_id"], binding["point"])
                or ledger.norm_path(intents[0]["pack"]) != ledger.norm_path(pack)
                or intents[0]["pack_sha256"] != binding["pack_sha256"]
                or intents[0].get("review_binding_sha256") != ledger.review_binding_sha256(binding)):
            raise ValueError("original send intent is missing or inconsistent")
        sent_at = review_evidence.receipt_send_time(receipt)
        if not review_evidence.timestamp(guard["created_at"]) <= sent_at + datetime.timedelta(seconds=1):
            raise ValueError("saved receipt predates the original send guard")
        current = make_binding(args, binding["model"], binding["pack_sha256"], for_send=False, sent_at=sent_at)
        if not same_review_binding(current, binding, action="finish_review"):
            raise ValueError("current review inputs changed during local closeout")
        checklist_count = review_receipt.bound_checklist_count(binding, None)
        pack_record = receipt["pack"]
        before = pack_bytes[:pack_record["before_bytes"]]
        if sha256_hex(before) != binding["pack_sha256"]:
            raise ValueError("original package bytes changed before local closeout")
        appendix = pack_record.get("appendix")
        _validate_draft(args, binding, receipt, response, checklist_count)
        if not os.path.isfile(source):
            if sha256_hex(pack_bytes) != binding["pack_sha256"]:
                raise ValueError("original package bytes changed before staging local closeout")
            stage_receipt(pending, raw)
        if not published and isinstance(appendix, str):
            expected = before + appendix.encode("utf-8")
            if (sha256_hex(expected) != pack_record["after_sha256"] or not expected.startswith(pack_bytes)
                    or receipt["raw_report"].rstrip() not in appendix):
                raise ValueError("saved package appendix is not an exact continuation of the current bytes")
            if expected != pack_bytes:
                _append_verified(ledger._long_path(pack), pack_bytes, expected[len(pack_bytes):],
                                 "package changed during closeout")
        receipt = load_receipt(source, checklist_count, raw=raw)
        if not published:
            os.link(ledger._long_path(pending), ledger._long_path(receipt_path))
        registration = ledger.receipt_entry(scope, binding, receipt_path, receipt, cycle_of(receipt))
        ledger_file = ledger.ledger_path(args.ledger_dir)
        ledger._append_locked(args.ledger_dir, ledger_file, [registration])
        if os.path.isfile(pending) and os.path.samefile(pending, receipt_path):
            os.unlink(ledger._long_path(pending))
        receipt_lock = receipt_path + ".lock"
        if os.path.isfile(receipt_lock) and os.stat(receipt_lock).st_size == 0:
            os.unlink(ledger._long_path(receipt_lock))
        ledger._release_guard_locked(args.ledger_dir, ledger_file, guard_path, guard["guard_id"], sha256_hex(guard_raw))
    return receipt_path


def receipt_bytes(receipt):
    return (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def stage_receipt(path, raw):
    _publish_bytes(path, raw, ".review-receipt-", ".writing")
