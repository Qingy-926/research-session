"""Validate predecessor receipts and replay bound format corrections."""
import json
import os
import re
from pathlib import Path
from typing import Any
import review_paths
import review_receipt
from review_receipt import (
    decode_report, load_receipt, normalize_report_wrappers, open_bytes, parse_review, sha256_hex,
)
from review_rules import LEGACY_FORMAT_RULES_SHA256, REFERENCE_MD, compatible_rules_transition, rules_binding
from review_transport import extract_text, has_failed_response, upstream_diagnostic


def cycle_of(receipt):
    """Cycle number; old receipts default to 1, and a __cN suffix is honored."""
    value = receipt.get("cycle", 1)
    if type(value) is not int or value < 1:
        raise ValueError("复核回执 cycle 无效")
    review_id = receipt.get("binding", {}).get("review_id", "")
    match = _cycle_suffix(review_id)
    return max(value, int(match[2])) if match else value


def _cycle_suffix(review_id):
    return re.match(r"^(.+)__c(\d+)$", review_id.strip(), re.IGNORECASE) if isinstance(review_id, str) else None


def derived_cycle_root(review_id):
    match = _cycle_suffix(review_id)
    return match.group(1) if match else None


def normalized_format_report(report):
    """Only unwrap existing locator/argv wrappers, retaining every original value."""
    result = json.loads(json.dumps(report, ensure_ascii=False, allow_nan=False))
    if not isinstance(result, dict) or result.get("decision") not in ("待整改", "不通过", "未完成"):
        raise ValueError("format correction cannot create or recover a pass")
    return normalize_report_wrappers(result)


def validate_format_correction(original, candidate, checklist_count, first_review):
    """A reviewer may correct coverage links/statuses, never scientific content."""
    expected = normalized_format_report(original)
    if not isinstance(candidate, dict):
        raise ValueError("corrected report must be an object")
    projection = json.loads(json.dumps(candidate, ensure_ascii=False, allow_nan=False))
    for field in ("checklist", "claim_checks"):
        if field not in expected:
            if field in projection:
                raise ValueError("format correction cannot introduce new claims")
            continue
        old_rows, new_rows = expected[field], projection.get(field)
        if not isinstance(old_rows, list) or not isinstance(new_rows, list) or len(old_rows) != len(new_rows):
            raise ValueError("format correction cannot add or drop coverage rows")
        for old, new in zip(old_rows, new_rows):
            if not isinstance(old, dict) or not isinstance(new, dict):
                raise ValueError("invalid coverage row")
            for key in ("status", "finding_ids"):
                if key in old and key in new:
                    new[key] = old[key]
    if json.dumps(projection, sort_keys=True, allow_nan=False) != json.dumps(
            expected, sort_keys=True, allow_nan=False):
        raise ValueError("format correction changed immutable decision, findings or evidence")
    return parse_review(json.dumps(candidate, ensure_ascii=False, allow_nan=False), checklist_count,
                        first_review=first_review)


def recover_corrected_baseline(path, receipt, checklist_count, correction_path, ledger_dir=None):
    return recover(path, receipt, checklist_count, correction_path, home=ledger_dir)


def recover_format_baseline(path: str, receipt: dict[str, Any], checklist_count: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """仅在内存恢复旧版首审的已知格式缺陷；不改历史回执、不产生通过。"""
    repairs = {
        "bc3bc3a47b5de01aa2e459b85076cffbf15cdb3de8e6023cc9d14aa80852e901": (
            "patch_object_wrapper", "repair.patch须为非空字符串，test_case须为非空字符串或对象"),
        "449a487edeb6fb6f68d2ad046f9e2c0774b1659b7b9fe6bf63d0f7b9b577ed28": (
            "command_argv_wrapper", "reproduction requires an argv command or JSON pointer (not executed by lint)"),
        LEGACY_FORMAT_RULES_SHA256: ("test_case", "repair补丁缺少patch/test_case"),
    }
    variant = repairs.get(receipt.get("binding", {}).get("rules_sha256"))
    snapshot = open_bytes(path)
    if (variant is None or receipt.get("error") != "裁决合同未通过: " + variant[1]
            or receipt != load_receipt(path, checklist_count, raw=snapshot)
            or receipt.get("report") is not None or receipt["round"] != 0
            or receipt.get("review_counted") is not False or receipt.get("previous") is not None
            or receipt.get("gate_passed") is True or receipt.get("review_completed") is True):
        raise ValueError("format recovery requires the exact known first-round failure")
    raw = receipt.get("raw_report")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("缺少原始意见")
    pack = receipt["pack"]
    content = open_bytes(pack["path"])
    if (sha256_hex(content) != pack["after_sha256"]
            or raw.rstrip().encode("utf-8") not in content[pack["before_bytes"]:]):
        raise ValueError("原始意见与绑定的包尾不一致")
    data = decode_report(raw)
    if not isinstance(data, dict) or data.get("decision") == "通过":
        raise ValueError("格式恢复不能恢复或继承通过裁决")
    kind, changed = variant[0], 0
    for finding in data.get("findings", []):
        if not isinstance(finding, dict):
            raise ValueError("finding must be an object")
        if kind == "command_argv_wrapper":
            claim = finding.get("quantitative_claim", {})
            command = claim.get("command") if isinstance(claim, dict) else None
            if isinstance(command, dict):
                argv = command.get("argv")
                if (not isinstance(argv, list) or not argv or "command_context" in claim
                        or not all(isinstance(arg, str) and arg.strip() for arg in argv)):
                    raise ValueError("command wrapper has no lossless nonempty argv")
                claim.update(command=argv, command_context=command)
                changed += 1
        else:
            repair = finding.get("repair")
            field = "patch" if kind == "patch_object_wrapper" else "test_case"
            value = repair.get(field) if isinstance(repair, dict) else None
            if isinstance(value, dict) and value:
                if field == "patch":
                    repair[field] = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
                changed += 1
    if not changed:
        raise ValueError("no recoverable nonempty wrapper")
    report = parse_review(json.dumps(data, ensure_ascii=False),
                          review_receipt.bound_checklist_count(receipt["binding"], checklist_count))
    if report["decision"] != data["decision"] or (kind == "patch_object_wrapper" and any(
            (finding.get("repair") or {}).get("missing_fields") for finding in report["findings"])):
        raise ValueError("historical format recovery requires a complete lossless report")
    recovered = dict(receipt, report=report, round=1, review_counted=True)
    info = {"source_receipt": os.path.abspath(path), "source_sha256": sha256_hex(snapshot),
            "original_round": 0, "effective_round": 1, "decision": report["decision"]}
    if kind != "test_case":
        info.update(recovery_kind=kind, lossless_wrappers=changed, original_raw_report_preserved=True)
    return recovered, info


def related_receipts(pack_path, binding, checklist_count):
    """同目录同对象的证据链；改包名不能重置主审次数。"""
    found = []
    with os.scandir(os.path.dirname(os.path.abspath(pack_path))) as entries:
        for entry in entries:
            if not entry.is_file() or not entry.name.endswith(".review.json"):
                continue
            try:
                raw = open_bytes(entry.path)
                candidate = json.loads(raw)
            except (ValueError, OSError):
                # 当前包/显式基线另有严格校验，不让别的对象的残缺回执阻塞整目录。
                continue
            scope = candidate.get("binding", {}) if isinstance(candidate, dict) else {}
            if (isinstance(candidate, dict) and "unattended" not in candidate and
                    scope.get("review_id") == binding["review_id"] and scope.get("point") == binding["point"]):
                review_receipt._validate_receipt_data(candidate, checklist_count)
                found.append((entry.path, candidate))
    return found


def _read_predecessor(args, binding, count):
    identity = review_receipt.identity
    if identity(os.path.dirname(args.pack)) != identity(os.path.dirname(args.previous)):
        raise ValueError("复核包与上一轮回执须在同一目录")
    previous = load_receipt(args.previous, count)
    if args.corrected_previous:
        corrected_path = os.path.abspath(args.corrected_previous)
        bound_paths = {os.path.normcase(f["path"]) for f in binding["files"]}
        if not {identity(args.previous), identity(corrected_path)} <= bound_paths:
            raise ValueError("原回执和格式纠正侧件必须列入本轮绑定")
        previous, proof = recover_corrected_baseline(
            args.previous, previous, count, corrected_path, args.ledger_dir)
        if not {identity(row["path"]) for row in proof["artifact_files"]} <= bound_paths:
            raise ValueError("格式纠正请求、原始返回和共享认领必须列入本轮绑定")
        return previous, proof
    if args.recover_previous_format:
        return recover_format_baseline(args.previous, previous, count)
    return previous, None


sha = sha256_hex


def json_value(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False)


def complete_response(raw, audit=None):
    return (not has_failed_response(raw)
            and upstream_diagnostic(raw).get("response_status") == "completed")


def shared_path(receipt, audit=None, home=None):
    scope = review_paths.validate_scope(receipt["pack"]["path"], receipt["binding"])
    key = sha(json_value([scope["project_id"], receipt["binding"]["review_id"],
                          receipt["binding"]["point"], receipt["intent_id"], receipt["guard_id"]]).encode())
    return Path(review_paths.ledger_path(home)).parent / "format-requests" / (key + ".json")


def source(path, expected, count, audit=None):
    raw = Path(path).read_bytes()
    if sha(raw) != expected:
        raise ValueError("original receipt digest changed")
    receipt = load_receipt(str(path), count, raw=raw)
    if Path(path).resolve() != Path(receipt["pack"]["path"] + ".review.json").resolve():
        raise ValueError("only the original published receipt path may request format correction")
    if (receipt.get("report") is not None or receipt.get("round") != 0
            or receipt.get("review_counted") is not False or receipt.get("previous") is not None
            or "unattended" in receipt
            or not str(receipt.get("error", "")).startswith("裁决合同未通过:")
            or not receipt.get("intent_id") or not receipt.get("guard_id")):
        raise ValueError("only a published first-round format failure can be corrected")
    current = rules_binding(REFERENCE_MD)
    if receipt["binding"]["rules_sha256"] != current["rules_sha256"]:
        compatible_rules_transition(receipt["binding"]["rules_sha256"], current)
    text = receipt["raw_report"]
    suffix = Path(receipt["pack"]["path"]).read_bytes()[receipt["pack"]["before_bytes"]:]
    if not isinstance(text, str) or text.rstrip().encode("utf-8") not in suffix:
        raise ValueError("original report is not bound to the package suffix")
    original = decode_report(text)
    normalized_format_report(original)
    return receipt, original


def recover(path, receipt, count, correction_path, audit=None, home=None):
    correction_raw = Path(correction_path).read_bytes()
    correction = json.loads(correction_raw)
    original_sha = sha(Path(path).read_bytes())
    checked, original = source(path, original_sha, count)
    if checked != receipt:
        raise ValueError("source receipt differs from bound original")
    guard_path = Path(str(Path(path).resolve()) + ".format-request.json")
    guard_raw = guard_path.read_bytes()
    guard = json.loads(guard_raw)
    central = shared_path(receipt, home=home)
    response_path = Path(str(guard_path) + ".response.json")
    response_raw = response_path.read_bytes()
    response = json.loads(response_raw)
    if (correction.get("schema") != "research-session/review-format-correction/v1"
            or Path(correction["source_receipt"]).resolve() != Path(path).resolve()
            or correction["source_sha256"] != original_sha
            or correction["request_sha256"] != sha(guard_raw)
            or guard["source_sha256"] != original_sha
            or guard.get("schema") != "research-session/format-request/v1"
            or Path(guard["source_receipt"]).resolve() != Path(path).resolve()
            or guard["source_intent_id"] != receipt["intent_id"]
            or guard["source_guard_id"] != receipt["guard_id"]
            or guard["route"] != receipt["binding"]["route"]
            or guard["reasoning_effort_requested"] != "xhigh"
            or Path(guard["shared_request_path"]).resolve() != central.resolve()
            or central.read_bytes() != guard_raw
            or Path(guard["output"]).resolve() != Path(correction_path).resolve()
            or Path(correction["response_path"]).resolve() != response_path.resolve()
            or correction["response_sha256"] != sha(response_raw)
            or response.get("schema") != "research-session/format-response/v1"
            or response["request_sha256"] != sha(guard_raw)
            or type(response["http_status"]) is not int or response["http_status"] != 200
            or not complete_response(response["raw_response"])
            or correction["route"] != receipt["binding"]["route"]
            or correction["reasoning_effort_requested"] != "xhigh"
            or correction.get("gate_passed") is not False
            or correction.get("review_completed") is not False
            or correction.get("review_counted") is not False):
        raise ValueError("format correction provenance or request binding mismatch")
    report = validate_format_correction(original, correction["corrected_report"], count,
                                            receipt["binding"].get("first_review"))
    text = extract_text(response["raw_response"])
    if correction["raw_response_text"] != text:
        raise ValueError("correction differs from the saved terminal provider response")
    if json_value(correction["raw_response_report"]) != json_value(decode_report(text)):
        raise ValueError("corrected response text differs from saved report")
    if json_value(correction["raw_response_report"]) != json_value(correction["corrected_report"]):
        raise ValueError("corrected response was modified locally")
    recovered = dict(receipt, report=report, round=1, review_counted=True, error=None)
    info = dict(recovery_kind="reviewer_format_correction",
        source_receipt=str(Path(path).resolve()), source_sha256=original_sha,
        correction_path=str(Path(correction_path).resolve()),
        correction_sha256=sha(correction_raw),
        request_path=str(guard_path), request_sha256=sha(guard_raw),
        artifact_files=[dict(path=str(p), sha256=sha(raw)) for p, raw in (
            (guard_path, guard_raw), (central, guard_raw), (response_path, response_raw))],
        report_sha256=sha(json_value(report).encode("utf-8")),
        original_round=0, effective_round=1, decision=report["decision"],
        original_raw_report_preserved=True, gate_passed=False)
    return recovered, info
