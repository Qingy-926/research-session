"""Offline report and local edit validation."""
import json
import os
import re
import sys
from pathlib import Path

from research_session import run_manifest as run_manifest

from . import reader as review_receipt
from . import version as review_version
from .continuity import first_review_routes
from .inputs import dispatch_inputs
from .reader import (
    inspect_receipt,
    load_receipt,
    open_bytes,
    parse_review,
    receipt_context,
    review_contract,
    sha256_hex,
)
from .rules import REFERENCE_MD, load_checklist, rules_binding


def read_saved_report(path, checklist_count):
    """离线回放原报告/回执；不改旧包、绑定或裁决，不发布通过回执。"""
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if (not isinstance(data, dict)
            or data.get("schema") not in {"research-session/review/v1", review_receipt.V2_SCHEMA,
                                          review_receipt.UNIFIED_SCHEMA}):
        return text
    saved = load_receipt(path, checklist_count)
    if isinstance(saved.get("raw_report"), str):
        return saved["raw_report"]
    if saved.get("report") is not None:
        return json.dumps(saved["report"], ensure_ascii=False)
    appended = open_bytes(saved["pack"]["path"])[saved["pack"]["before_bytes"]:].decode("utf-8")
    start = appended.find("\n{")
    if start < 0:
        raise ValueError("旧包未找到结构化原始意见，不得从叙述补造裁决")
    return appended[start + 1:].strip()


def verify_local_edits(receipt):
    """Reconstruct exact reviewed bytes from the current files, without executing review text."""
    report, binding = receipt["report"], receipt["binding"]
    if (receipt["round"] != 1 or "unattended" in receipt or binding["point"] != 3
            or not binding.get("first_review") or report["decision"] != "待整改"):
        raise ValueError("仅新合同汇报前首审的可验收整改适用")
    routes = first_review_routes(report)
    if not routes["local"] or routes["recheck"]:
        raise ValueError("不是全部阻断均可本地验收")
    edits = {}
    for item in report["findings"]:
        if item["kind"] == "blocking":
            for edit in item["closure"]["edits"]:
                edits.setdefault(edit["path"], []).append(edit)
    verified = []
    for entry in binding["files"]:
        path = entry["path"]
        if os.path.realpath(path) != path:
            raise ValueError("受控路径已重定向: " + path)
        current = Path(path).read_bytes()
        original = current
        for edit in reversed(edits.get(path, [])):
            before, after = (edit[key].encode("utf-8") for key in ("before", "after"))
            if original.count(after) != 1:
                raise ValueError("替换结果缺失或不唯一: " + path)
            original = original.replace(after, before, 1)
            if original.count(before) != 1:
                raise ValueError("首审原文不唯一: " + path)
        if sha256_hex(original) != entry["sha256"]:
            raise ValueError("存在未验收整改或绑定文件漂移: " + path)
        if path in edits:
            spans = []
            for edit in edits[path]:
                before, after = (edit[key].encode("utf-8") for key in ("before", "after"))
                start = original.find(before)
                if start < 0 or original.find(before, start + 1) >= 0:
                    raise ValueError("每项更正必须独立定位到首审原文: " + path)
                spans.append((start, start + len(before), after))
            rebuilt, end = [], 0
            for start, stop, after in sorted(spans):
                if start < end:
                    raise ValueError("首审更正相互覆盖: " + path)
                rebuilt.extend((original[end:start], after))
                end = stop
            if b"".join([*rebuilt, original[end:]]) != current:
                raise ValueError("当前正文不是首审批准的独立替换结果: " + path)
            verified.append({"path": path, "sha256": sha256_hex(current)})
    return verified




def local_edits_result(args):
    if (len(sys.argv) != 5 or not args.verify_local_edits
            or not re.fullmatch(r"[a-fA-F0-9]{64}", args.expected_receipt_sha256 or "")):
        raise ValueError("只接受 --verify-local-edits 及首次送审时留存的 --expected-receipt-sha256")
    path = os.path.abspath(args.verify_local_edits)
    raw = open_bytes(path)
    if sha256_hex(raw) != args.expected_receipt_sha256.lower():
        raise ValueError("回执与首次送审时留存的摘要不符")
    _, items = load_checklist(3, REFERENCE_MD)
    receipt = load_receipt(path, len(items), raw=raw)
    binding = rules_binding(REFERENCE_MD)
    previous_rules = receipt["binding"]["rules_sha256"]
    transition = None if previous_rules == binding["rules_sha256"] else {"previous_rules_sha256": previous_rules,
                                                                        "current_rules_sha256": binding["rules_sha256"]}
    verified = verify_local_edits(receipt)
    if raw != open_bytes(path):
        raise ValueError("核对过程中复核回执变化")
    return {"ok": False, "local_only": True, "local_release_ready": True,
          "disposition": "locally_verified", "decision": receipt["report"]["decision"],
          "review_completed": True, "receipt": path, "receipt_sha256": sha256_hex(raw),
          "verified_files": verified, "rules_transition": transition,
          "stage": "verify_local_edits"}


def local_validation_result(args):
    if not args.point:
        raise ValueError("离线校验/合同输出须指定 --point")
    _, items = load_checklist(args.point, args.reference)
    previous = None
    previous_revision = 1
    saved = None
    if args.validate_report:
        try:
            container = json.loads(open_bytes(args.validate_report))
        except ValueError:
            container = None
        if isinstance(container, dict) and container.get("schema", "").startswith("research-session/review"):
            saved = inspect_receipt(args.validate_report)["receipt"]
            if saved["binding"]["point"] != args.point:
                raise ValueError("saved receipt belongs to another review point")
    applied_count = review_receipt.bound_checklist_count(saved["binding"], None) if saved else len(items)
    if args.previous:
        if args.version_review:
            previous_revision = review_version.revision(load_receipt(args.previous, len(items)))
        elif not saved or receipt_context(saved)["stage"] != "version_initial":
            previous = load_receipt(args.previous, len(items))
    elif saved and saved.get("report") and receipt_context(saved)["stage"] == "remediation":
        previous = {"report": {"findings": [dict(id=row["id"], kind="blocking")
            for row in saved["report"]["closed_findings"]]}}
    first_review = (saved["binding"].get("first_review") if saved and saved["round"] == 1
                    else dispatch_inputs(args).get("first_review") if args.inputs and not previous else None)
    disputes = saved["binding"].get("disputes") if saved else None
    contract = review_contract(applied_count, previous, disputes, first_review=first_review)
    value = {"ok": False, "stage": "local_validation", "schema_validated": True,
             "local_only": True, "contract": contract}
    value["context"] = receipt_context(saved) if saved else {
        "scope": "isolated_candidate" if first_review else "formal",
        "stage": "version_initial" if args.version_review else "remediation" if previous else "initial",
        "report_contract": contract["version"],
        "plugin_version": run_manifest.component_versions().get("plugin", "unknown"),
        "revision": previous_revision + 1 if args.version_review else 1,
        "interpretation": "current_contract"}
    if args.validate_report:
        if saved and saved.get("report") is not None:
            value["report"] = saved["report"]
        else:
            value["report"] = parse_review(read_saved_report(args.validate_report, applied_count),
                                           applied_count, previous, disputes, first_review=first_review)
    return value
