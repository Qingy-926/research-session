"""Persist response evidence and publish review receipts."""
import datetime
import json
import os

from research_session import run_manifest as run_manifest
from research_session.core.fs import publish_bytes

from . import continuity as review_continuity
from . import evidence as review_evidence
from . import reader as review_receipt
from .baseline import cycle_of, related_receipts
from .history import coordinates
from .io import receipt_bytes
from .paths import long_path, norm_path, ordinary_unlinked_file, read_json_snapshot
from .plan import REVIEW_REASONING_EFFORT
from .reader import load_receipt, open_bytes, parse_review, receipt_context, review_contract, sha256_hex
from .transport import extract_text, has_failed_response, upstream_diagnostic

POINT_TIER = {
    1: "协议审计 / 关键裁决",
    2: "出数后复核",
    3: "对外措辞 / 关键裁决",
}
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


def draft_receipt(args, binding, pack, prior, entry, sent_at, saved_body, pack_lint):
    previous, baseline = prior
    original, body_sha, checklist_count = pack.original, pack.digest, len(pack.items)
    route = binding["route"]
    model, provider = binding["model"], route.get("provider", "responses")
    intent_id, revision_value = entry["intent_id"], entry.get("revision", 1)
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
        f"- 通道：`{route.get('url', 'offline-fixture')}`；路由模型：`{route.get('wire_model', model)}`"
        "（请求值，不代表已核验上游实际身份）\n"
        "- 本次为**自动送审**：结论属审查意见，不是证据，不改变证据层级。\n\n"
        f"{text.rstrip()}\n"
    )
    expected_after = original + block.encode("utf-8")
    receipt = {
        "schema": review_receipt.V2_SCHEMA if "version" in binding else "research-session/review/v1",
        "intent_id": intent_id,
        "guard_id": intent_id,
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
    return receipt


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
            "error": receipt.get("error")}, (0 if passed else 2 if decision == "未完成" else 3)


def save_terminal_response(pack, binding, raw, saved, receipt):
    """Persist a full response before checking mutable current inputs."""
    intent_id = receipt["intent_id"]
    path = review_continuity.response_record_path(pack, intent_id)
    raw_bytes, saved_bytes = raw.encode("utf-8"), saved.encode("utf-8")
    diagnostic = upstream_diagnostic(saved)
    value = dict(schema="research-session/review-response/v2", binding=binding,
                 intent_id=intent_id, guard_id=intent_id, response_received=True,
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
    return {"path": path, "sha256": sha256_hex(open_bytes(path))}


def _publish_evidence(path, value, prefix):
    text = json.dumps(value, ensure_ascii=True, indent=2) + "\n"
    publish_bytes(path, text.replace("\n", os.linesep).encode("utf-8"), prefix=prefix, suffix=".pending")


def append_verified(pack, before, suffix, error):
    with open(pack, "r+b") as stream:
        info = os.fstat(stream.fileno())
        if (not ordinary_unlinked_file(pack) or info.st_nlink != 1
                or not os.path.samestat(info, os.stat(pack)) or stream.read() != before):
            raise ValueError(error)
        stream.write(suffix)
        stream.flush()
        os.fsync(stream.fileno())


def saved_receipt(args, pack_bytes, make_binding):
    """Recover a valid saved response before a new request is sent."""
    pack = os.path.abspath(args.pack)
    directory = os.path.dirname(pack)
    mismatch = None
    for name in sorted(os.listdir(long_path(directory))):
        if not (name.startswith(".review.response-") and name.endswith(".json")):
            continue
        path = os.path.join(directory, name)
        try:
            response_raw, response = read_json_snapshot(path)
        except (OSError, ValueError):
            continue
        draft = response.get("receipt_draft") if isinstance(response, dict) else None
        if (not isinstance(draft, dict) or response.get("response_received") is not True
                or draft.get("review_counted") is not True
                or norm_path(draft.get("pack", {}).get("path", "")) != norm_path(pack)):
            continue
        try:
            previous_path = norm_path(draft["previous"]) if draft.get("previous") else None
            if previous_path != (norm_path(args.previous) if args.previous else None):
                raise ValueError("saved response binds another predecessor")
            body = response["response_body"]["text"]
            if (any(response.get(key) != draft.get(key) for key in ("binding", "intent_id", "guard_id"))
                    or norm_path(path) != norm_path(review_continuity.response_record_path(pack, draft["intent_id"]))
                    or has_failed_response(body) or extract_text(body) != draft["raw_report"]):
                raise ValueError("saved response does not match its receipt draft")
            publication_bytes(draft, pack_bytes, make_binding)
            binding = draft["binding"]
            previous = load_receipt(args.previous, None) if args.previous else None
            baseline = None if args.version_review else previous
            if (draft["round"] != (baseline["round"] + 1 if baseline else 1)
                    or cycle_of(draft) != (cycle_of(previous) if previous else 1)):
                raise ValueError("saved response has inconsistent review coordinates")
            parsed = parse_review(draft["raw_report"], binding["review_checklist_count"], baseline,
                                  binding.get("disputes"), first_review=binding.get("first_review"))
            if parsed != draft["report"]:
                raise ValueError("saved response does not support its receipt draft")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            mismatch = exc
            continue
        return dict(draft, terminal_response={"path": path, "sha256": sha256_hex(response_raw)})
    if mismatch is not None:
        raise ValueError(f"saved response could not be recovered: {mismatch}") from mismatch
    return None


def publication_bytes(receipt, pack_bytes, make_binding, *, partial=True):
    binding, record = receipt["binding"], receipt["pack"]
    before = pack_bytes[:record["before_bytes"]]
    appendix = record.get("appendix")
    if not isinstance(appendix, str):
        raise ValueError("saved response lacks its package appendix")
    expected = before + appendix.encode("utf-8")
    compatible = expected.startswith(pack_bytes) if partial else pack_bytes == before
    if (sha256_hex(before) != binding["pack_sha256"]
            or sha256_hex(expected) != record["after_sha256"] or not compatible):
        raise ValueError("saved package appendix is not an exact continuation of the current bytes")
    review_evidence.lint_pack(before, binding, pack_path=record["path"])
    if make_binding(receipt) != binding:
        raise ValueError("current review inputs changed during local closeout")
    return expected


class RegistrationError(ValueError):
    """The receipt exists but could not be registered."""


def publish_review(args, scope, receipt, make_binding, *, recovering):
    """Serialize normal publication and recovery in the authoritative reviews directory."""
    from . import ledger

    binding, pack = receipt["binding"], receipt["pack"]["path"]
    receipt_path = pack + ".review.json"
    canonical = scope["canonical"]
    pending = review_continuity.pending_receipt_path(canonical, receipt["intent_id"])
    raw = receipt_bytes(receipt)
    with ledger.ledger_lock(os.path.join(canonical, ".review-publication")):
        # Scan disk as a crash can occur after publishing but before registration.
        for path, row in related_receipts(pack, binding, None):
            if (norm_path(path) != norm_path(receipt_path) and row.get("report") is not None
                    and coordinates(row) == coordinates(receipt)):
                raise FileExistsError("该对象本轮已有正式回执: " + path)
        current = open_bytes(pack)
        expected = publication_bytes(receipt, current, make_binding, partial=recovering)
        if os.path.lexists(long_path(receipt_path)):
            _, published = read_json_snapshot(receipt_path)
            if current != expected or review_receipt.comparable_receipt(published) != review_receipt.comparable_receipt(receipt):
                raise FileExistsError("已有回执，且与保存响应不一致")
        else:
            if os.path.lexists(long_path(pending)):
                if not ordinary_unlinked_file(pending) or open_bytes(pending) != raw:
                    raise ValueError("pending receipt differs from the saved response")
            else:
                stage_receipt(pending, raw)
            if current != expected:
                append_verified(ledger.long_path(pack), current, expected[len(current):],
                                "package changed during publication")
            if open_bytes(pack) != expected or make_binding(receipt) != binding:
                raise ValueError("current review inputs changed during publication")
            os.link(ledger.long_path(pending), ledger.long_path(receipt_path))
        registration = ledger.receipt_entry(scope, binding, receipt_path, receipt, cycle_of(receipt))
        try:
            ledger.append_entries(args.ledger_dir, [registration])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise RegistrationError(str(exc)) from exc
        if os.path.lexists(long_path(pending)):
            os.unlink(ledger.long_path(pending))
    return receipt_path


def stage_receipt(path, raw):
    publish_bytes(path, raw, prefix=".review-receipt-", suffix=".writing")
