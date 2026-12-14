"""Canonical receipt interpretation for producers and byte-pinned consumers.

Standard library only. This module never sends requests, writes review state,
or grants project execution authority.
"""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any

from research_session.core.fs import (
    read_bytes as open_bytes,
)
from research_session.core.fs import (
    sha256_bytes as sha256_hex,
)
from research_session.core.fs import (
    sha256_file,
    sha256_file_prefix,
)
from research_session.review import (
    SCHEMA as UNIFIED_SCHEMA,
)
from research_session.review import (
    Receipt as UnifiedReceipt,
)

DECISIONS = ("通过", "待整改", "不通过", "未完成")
FINDING_FIELDS = ("id", "kind", "location", "evidence", "impact", "change", "acceptance")
FINDING_KINDS = ("blocking", "advice", "execution_gate")
CLOSURE_STATES = ("已解决", "未解决")
STATUSES = ("verified_local", "verified_external", "unverified", "absent")
V2_SCHEMA = "research-session/review/v2"
# The three formal counts were fixed before receipts started storing their own count.
LEGACY_CHECKLIST_COUNTS = {1: 7, 2: 5, 3: 5}
# Verified producer snapshots with the original lossy repair downgrade.
LEGACY_REPAIR_RULES_SHA256 = (
    "adaaf0144dcb5d31f3c6859377cf2161828f0a8576012783ab24863412e013cb",  # 74941ff
    "4f0ae274838c83dddeb204e875023779e069d7a0b47b834af0e37df368b49cc5",  # 527eae2
    "2390be9ccc78cfdd080f6f5efc1ce64c651a60366492ab5767f341479053ab44",  # 8bb20ee
    "b03a3b1b270bdfd3728d1a8d2e255e7f0ebef8e5992f90487961831c22bd39ac",  # d90c0b8
    "8ced4685c341a9139d43eb11d4f5eeaf394d8628c81c8c2b8b60d15ad570539d",  # 33cf418
    "b0240b2a68c9de38bdb04b8fb420649ad7579ea9b8ed70e5678296681fad0f9a",  # 45330d6
    "c570606d5b363b764ef2449ac8894ae134de099917b189d72b70e10c935c3f71",  # 027a71f
)


def _reject_constant(value):
    raise ValueError("non-finite JSON number is not allowed: " + value)


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number is not allowed: " + value)
    return number


def decode_report(text):
    """Decode one report, accepting only lossless JSON-fence formatting."""
    if not isinstance(text, str):
        raise ValueError("review report must be text")
    text = text.strip()
    fenced = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n?```", text, re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    return json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float)


def normalize_report_wrappers(report):
    """Losslessly unwrap known locator/argv representations before validation."""
    if not isinstance(report, dict):
        return report
    for finding in report.get("findings", []):
        claim = finding.get("quantitative_claim") if isinstance(finding, dict) else None
        if not isinstance(claim, dict):
            continue
        pointers = claim.get("json_pointer")
        if (isinstance(pointers, list) and pointers
                and all(isinstance(item, str) and (not item or item.startswith("/")) for item in pointers)
                and "json_pointer_context" not in claim):
            claim["json_pointer_context"] = pointers
            claim["json_pointer"] = pointers[0]
        command = claim.get("command")
        if isinstance(command, dict):
            argv = command.get("argv")
            if (isinstance(argv, list) and argv
                    and all(isinstance(item, str) and item.strip() for item in argv)
                    and "command_context" not in claim):
                claim["command_context"] = command
                claim["command"] = argv
    return report


def identity(path):
    return os.path.normcase(os.path.realpath(path))


def path_keys(rows):
    """Identity keys of bound path rows, without building a manifest index."""
    return {identity(row["path"]) for row in rows}


def check_status(row):
    if row.get("verification_status") not in STATUSES:
        raise ValueError("verification_status must be one of %s" % (STATUSES,))


def check_reproduction(value, files=None):
    if not isinstance(value, dict) or not isinstance(value.get("artifact"), str) or not value["artifact"]:
        raise ValueError("reproduction.artifact is required")
    command, pointer = value.get("command"), value.get("json_pointer")
    command_ok = isinstance(command, list) and bool(command) and all(isinstance(v, str) and v for v in command)
    pointer_ok = isinstance(pointer, str) and (pointer == "" or pointer.startswith("/"))
    if not command_ok and not pointer_ok:
        raise ValueError("reproduction requires an argv command or JSON pointer (not executed by lint)")
    if "observed" not in value or "expected" not in value:
        raise ValueError("reproduction requires observed and expected")
    if files is not None and identity(value["artifact"]) not in path_keys(files):
        raise ValueError("reproduction artifact is not bound in files")



def revision(receipt):
    if receipt.get("schema") == UNIFIED_SCHEMA:
        receipt = UnifiedReceipt.from_dict(receipt).to_legacy_dict()
    value = receipt.get("revision", 1)
    if type(value) is not int or value < 1:
        raise ValueError("invalid material revision")
    if receipt.get("schema") == V2_SCHEMA:
        if value < 2:
            raise ValueError("v2 version receipt requires revision >= 2")
    elif value != 1:
        raise ValueError("v1 historical receipts always have revision 1")
    return value



def review_contract(checklist_count, previous=None, disputes=None, *, first_review=None) -> dict[str, Any]:
    """生产提示与离线预检共用；模板仅是格式样例，不是审查结论。"""
    if previous is not None and not isinstance(previous.get("report"), dict):
        raise ValueError("上一轮 report=null，不能作为实质复核基线；先 --validate-report 离线回放原意见")
    active = sorted(f["id"] for f in (previous or {}).get("report", {}).get("findings", [])
                    if f.get("kind") == "blocking")
    contract = {
        "version": "research-session/response-contract/v1.2",
        "required": ["decision", "summary", "checklist", "findings", "closed_findings"] + (["dispute_resolutions"] if disputes else []),
        "decision_enum": list(DECISIONS),
        "checklist": {"count": checklist_count, "item": "1..count, exact ordered integers",
                      "status": ["通过", "不适用", "存疑"], "reason": "nonempty unless status=通过"},
        "findings": {"required": list(FINDING_FIELDS), "kind_enum": list(FINDING_KINDS),
                     "evidence": "nonempty string OR object with nonempty actual_evidence; all other fields nonempty strings",
                     "optional": ["domain", "test_case", "patch", "repair", "verification_status", "quantitative_claim"],
                     "domain_enum": ["implementation", "scientific", "evidence", "wording"]},
        "repair": {"required_for": "blocking implementation findings", "required": ["status", "reason"],
                   "status_enum": ["patch_proposed", "needs_context", "needs_decision", "not_safely_patchable"],
                   "patch_proposed_requires": ["patch", "test_case", "targets[{path,sha256}]"],
                   "patch": "nonempty string containing an applicable patch; do not return a JSON object",
                   "test_case": "nonempty string OR nonempty JSON object, losslessly serialized",
                   "rule": "minimal implementation/test patch in the same response; patch authoring is not independent approval"},
        "closed_findings": {"required": ["id", "status", "evidence"], "status_enum": list(CLOSURE_STATES),
                            "evidence": "nonempty string OR object with nonempty actual_evidence, losslessly serialized",
                            "verification_status": list(STATUSES),
                            "rule": "cover every active_blocker_id exactly once; omitted verification_status is unverified, not verified"},
        "verification_status_enum": list(STATUSES),
        "quantitative_claim": {"required": ["artifact", "observed", "expected"],
                               "reproduction": "command argv OR json_pointer; a locator only, never executed by harness"},
        "disputes": disputes or [],
        "dispute_resolutions": {"ids": [d["id"] for d in disputes or []],
                                "required": ["id", "status", "evidence", "verification_status", "reproduction"],
                                "status_enum": ["accepted", "rejected", "unresolved"]},
        "active_blocker_ids": active,
        "response_template": {
            "decision": "通过", "summary": "格式示例，实际裁决须由证据支持。",
            "checklist": [{"item": i, "status": "通过", "reason": ""} for i in range(1, checklist_count + 1)],
            "findings": [],
            "closed_findings": [{"id": item, "status": "已解决", "evidence": "替换为本轮真实验证证据",
                                 "verification_status": "unverified"} for item in active],
            "dispute_resolutions": [{"id": d["id"], "status": "accepted", "evidence": "替换为对异议的实际核对证据",
                                     "verification_status": "unverified", "reproduction": d["reproduction"]} for d in disputes or []],
        },
    }
    if first_review is not None:
        contract["version"] = "research-session/response-contract/v1.3-candidate"
        contract["required"].append("claim_checks")
        contract["checklist"]["reason"] = "nonempty evidence locator or reason for every status"
        contract["checklist"]["finding_ids"] = "explicit array; each cited finding must exist"
        contract["checklist"]["missing_evidence"] = "optional nonempty string or list of nonempty strings; only for unresolved required evidence"
        contract["claim_checks"] = dict(contract["checklist"], count=len(first_review["claims"]))
        contract["findings"]["blocking_closure"] = {
            "local": {"mode": "local", "edits": [{"path": "exact allowlisted path", "before": "unique original text",
                                                 "after": "exact replacement text"}]},
            "recheck": {"mode": "recheck", "reason": "specific judgment still required"},
        }
        for row in contract["response_template"]["checklist"]:
            row.update(reason="替换为实际核对依据", finding_ids=[])
        contract["response_template"]["claim_checks"] = [
            {"item": i, "status": "通过", "reason": "替换为实际原件位置与对账结果", "finding_ids": []}
            for i in range(1, len(first_review["claims"]) + 1)
        ]
    return contract



def receipt_context(receipt):
    """Explain the applied report contract without treating project extensions as core."""
    declared = receipt.get("context")
    if declared is not None:
        if (not isinstance(declared, dict) or declared.get("scope") not in {"formal", "isolated_candidate"}
                or declared.get("stage") not in {"initial", "remediation", "version_initial"}
                or declared.get("report_contract") not in {
                    "research-session/response-contract/v1.2", "research-session/response-contract/v1.3-candidate"}):
            raise ValueError("unsupported receipt context or report contract")
        return dict(declared, plugin_version=declared.get("plugin_version", "not_recorded"))
    candidate = bool(receipt.get("binding", {}).get("first_review"))
    contract = ("research-session/response-contract/v1.3-candidate"
                if candidate and receipt["round"] == 1 else "research-session/response-contract/v1.2")
    extensions = (["claim_checks"] if not candidate and
                  "claim_checks" in (receipt.get("report") or {}) else [])
    return {"scope": "isolated_candidate" if candidate else "formal",
            "stage": "initial" if receipt["round"] <= 1 else "remediation",
            "report_contract": contract, "revision": receipt.get("revision", 1),
            "plugin_version": "not_recorded",
            "interpretation": "historical_inferred", "project_extensions": extensions}



def parse_review(text, checklist_count, previous=None, disputes=None, *, first_review=None):
    contract = review_contract(checklist_count, previous, disputes, first_review=first_review)
    data = normalize_report_wrappers(decode_report(text))
    if not isinstance(data, dict) or data.get("decision") not in contract["decision_enum"]:
        raise ValueError("裁决必须是结构化的 通过/待整改/不通过/未完成")
    if not isinstance(data.get("summary"), str) or not data["summary"].strip():
        raise ValueError("缺少 summary")
    checks = data.get("checklist")
    if not isinstance(checks, list) or len(checks) != checklist_count:
        raise ValueError("必查项缺失或数量不符")
    for index, check in enumerate(checks, 1):
        if not isinstance(check, dict) or type(check.get("item")) is not int or check["item"] != index:
            raise ValueError("必查项编号不完整")
        if check.get("status") not in ("通过", "不适用", "存疑"):
            raise ValueError("必查项状态无效")
        if check["status"] != "通过" and not str(check.get("reason") or "").strip():
            raise ValueError("不适用/存疑必须给出理由")
    findings = data.get("findings")
    if not isinstance(findings, list):
        raise ValueError("缺少 findings 数组")
    ids, blockers = set(), set()
    for index, finding in enumerate(findings):
        if not isinstance(finding, dict):
            raise ValueError("问题必须是对象")
        evidence = finding.get("evidence")
        if isinstance(evidence, dict) and isinstance(evidence.get("actual_evidence"), str) and evidence["actual_evidence"].strip():
            # 无损归一，不从 change/impact 臆造 evidence，也不改变模型裁决。
            finding["evidence"] = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        for key in contract["findings"]["required"]:
            if not isinstance(finding.get(key), str) or not finding[key].strip():
                raise ValueError("findings[%d].%s: 缺少非空字段或有效 evidence 对象" % (index, key))
        if finding["id"] in ids or finding["kind"] not in contract["findings"]["kind_enum"]:
            raise ValueError("问题编号重复或分类无效")
        ids.add(finding["id"])
        finding.setdefault("verification_status", "unverified")
        check_status(finding)
        if "domain" in finding and finding["domain"] not in contract["findings"]["domain_enum"]:
            raise ValueError("finding.domain无效")
        repair = finding.get("repair")
        if repair is not None or (finding.get("domain") == "implementation" and finding["kind"] == "blocking"):
            if not isinstance(repair, dict) or repair.get("status") not in contract["repair"]["status_enum"] or not isinstance(repair.get("reason"), str) or not repair["reason"].strip():
                raise ValueError("实现阻断须同次给repair补丁或不能安全修改的具体原因")
            if repair["status"] == "patch_proposed":
                if isinstance(repair.get("test_case"), dict) and repair["test_case"]:
                    repair["test_case"] = json.dumps(repair["test_case"], ensure_ascii=False, sort_keys=True)
                missing = [key for key in ("patch", "test_case")
                           if not isinstance(repair.get(key), str) or not repair[key].strip()]
                targets = repair.get("targets")
                if (not isinstance(targets, list) or not targets or any(
                        not isinstance(t, dict) or not isinstance(t.get("path"), str) or not t["path"].strip()
                        or not isinstance(t.get("sha256"), str) or not re.fullmatch(r"[a-fA-F0-9]{64}", t["sha256"])
                        for t in targets)):
                    missing.append("targets")
                if missing:
                    if (data["decision"] == "通过" or finding.get("domain") != "implementation"
                            or finding["kind"] != "blocking"):
                        raise ValueError("repair lacks usable " + ", ".join(missing))
                    finding["repair"] = {**repair, "status": "needs_context", "missing_fields": missing}
        if "quantitative_claim" in finding:
            check_reproduction(finding["quantitative_claim"])
        if finding["kind"] == "blocking":
            blockers.add(finding["id"])
    decision = data["decision"]
    if decision == "通过" and (blockers or any(c["status"] == "存疑" for c in checks)):
        raise ValueError("通过与未关闭阻断/必查项存疑矛盾")
    if decision in ("待整改", "不通过") and not blockers:
        raise ValueError("整改/否决须列具体阻断项")
    closed = data.get("closed_findings")
    if not isinstance(closed, list):
        raise ValueError("缺少 closed_findings 数组")
    for item in closed:
        if not isinstance(item, dict):
            raise ValueError("销项必须是对象")
        evidence = item.get("evidence")
        if isinstance(evidence, dict) and isinstance(evidence.get("actual_evidence"), str) and evidence["actual_evidence"].strip():
            item["evidence"] = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        item.setdefault("verification_status", "unverified")
        check_status(item)
    if previous:
        old = set(contract["active_blocker_ids"])
        seen, active_closed, historical = set(), [], []
        for item in closed:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip() or item["id"] in seen:
                raise ValueError("旧问题销项编号无效或重复；当前必销项: %s" % sorted(old))
            if item.get("status") not in CLOSURE_STATES or not isinstance(item.get("evidence"), str) or not item["evidence"].strip():
                raise ValueError("旧问题销项缺少状态/验证证据")
            seen.add(item["id"])
            if item["id"] not in old:
                if item["status"] != "已解决" or item["id"] in blockers:
                    raise ValueError("非当前销项只能保留为已解决的历史注记；当前必销项: %s" % sorted(old))
                historical.append(dict(item, verified_in_current_round=False))
                continue
            active_closed.append(item)
            if item["status"] == "未解决" and item["id"] not in blockers:
                raise ValueError("未解决的旧问题仍须列为阻断")
            if item["status"] == "已解决" and item["id"] in blockers:
                raise ValueError("旧问题销项与阻断清单矛盾")
        if not old.issubset(seen):
            raise ValueError("未逐项回应旧阻断项，缺少: %s；不允许模糊映射 ID" % sorted(old - seen))
        data["closed_findings"] = active_closed
        if historical:
            data["historical_closed_findings"] = historical
    if disputes:
        responses = data.get("dispute_resolutions")
        if not isinstance(responses, list):
            raise ValueError("缺少 dispute_resolutions")
        seen = set()
        expected = {d["id"] for d in disputes}
        for row in responses:
            if not isinstance(row, dict) or row.get("id") not in expected or row["id"] in seen:
                raise ValueError("异议回应ID缺失/重复/无效")
            seen.add(row["id"])
            if row.get("status") not in ("accepted", "rejected", "unresolved") or not isinstance(row.get("evidence"), str) or not row["evidence"].strip():
                raise ValueError("异议回应缺少有效状态/证据")
            check_status(row)
            check_reproduction(row.get("reproduction"))
            if row["status"] == "unresolved" and decision == "通过":
                raise ValueError("异议未决不能自动通过")
        if seen != expected:
            raise ValueError("未逐项回应全部disputes")
    if first_review is not None:
        validate_first_review(data, first_review, ids, blockers)
    return data



def validate_first_review(report, scope, ids, blockers):
    def nonempty(value):
        return isinstance(value, str) and bool(value.strip())

    claims = report.get("claim_checks")
    if not isinstance(claims, list) or len(claims) != len(scope["claims"]):
        raise ValueError("首审关键主张核对项不全")
    linked = set()
    for rows in (report["checklist"], claims):
        for index, row in enumerate(rows, 1):
            if (not isinstance(row, dict) or type(row.get("item")) is not int or row["item"] != index
                    or row.get("status") not in ("通过", "不适用", "存疑") or not nonempty(row.get("reason"))):
                raise ValueError("首审每条覆盖记录须有正确编号、状态、原件定位/理由")
            refs = row.get("finding_ids")
            if (not isinstance(refs, list) or any(not isinstance(key, str) or key not in ids for key in refs)
                    or len(set(refs)) != len(refs)):
                raise ValueError("覆盖记录 finding_ids 缺失、重复或未定义")
            gap = "missing_evidence" in row
            has_blocker = bool(blockers.intersection(refs))
            if gap:
                missing = row["missing_evidence"]
                if (report["decision"] != "未完成"
                        or not (nonempty(missing) or isinstance(missing, list) and missing and all(map(nonempty, missing)))):
                    raise ValueError("必要缺证须说明具体原件/字段且保持未完成")
            if (row["status"] == "存疑") != (gap or has_blocker):
                raise ValueError("存疑与缺证/阻断引用不一致")
            linked.update(refs)
    if not blockers.issubset(linked) or report["closed_findings"]:
        raise ValueError("首审阻断必须可回溯到覆盖项，不能提前销项")
    if report["decision"] == "未完成" and not any(
            "missing_evidence" in row for row in report["checklist"] + claims):
        raise ValueError("有效首审报告的未完成须定位必要缺证；传输及格式错误另行记录")
    for finding in report["findings"]:
        if finding["id"] not in blockers:
            continue
        closure = finding.get("closure")
        if not isinstance(closure, dict):
            raise ValueError("首审阻断必须明确 closure")
        if closure.get("mode") == "recheck" and set(closure) == {"mode", "reason"} and nonempty(closure["reason"]):
            continue
        edits = closure.get("edits")
        if (closure.get("mode") != "local" or set(closure) != {"mode", "edits"}
                or finding.get("domain") != "wording" or "repair" in finding
                or not isinstance(edits, list) or not edits):
            raise ValueError("本地销项只支持明确的展示层逐字更正")
        for edit in edits:
            if (not isinstance(edit, dict) or set(edit) != {"path", "before", "after"}
                    or edit["path"] not in scope["editable_reports"]
                    or not all(nonempty(edit[k]) for k in edit)
                    or edit["before"] == edit["after"]):
                raise ValueError("本地更正必须有允许的报告路径和精确、非空的替换文本")



def validate_first_review_scope(scope, files):
    if not isinstance(scope, dict) or set(scope) != {"claims", "editable_reports"}:
        raise ValueError("first_review 须包含 claims 和 editable_reports")
    claims, reports = scope["claims"], scope["editable_reports"]
    bound = {row["path"] for row in files}
    if (not isinstance(claims, list) or not claims
            or any(not isinstance(claim, str) or not claim.strip() for claim in claims)
            or len(set(claim.strip() for claim in claims)) != len(claims)
            or not isinstance(reports, list)
            or any(not isinstance(path, str) or path not in bound
                   or Path(path).suffix.lower() not in (".md", ".txt") for path in reports)
            or len(set(reports)) != len(reports)):
        raise ValueError("first_review 要求非空、无重复的关键主张以及已绑定的绝对报告路径（.md/.txt）")



def bound_checklist_count(binding, legacy_count):
    if legacy_count is None:
        legacy_count = LEGACY_CHECKLIST_COUNTS.get(binding.get("point"))
    count = binding.get("review_checklist_count", legacy_count)
    if type(count) is not int or count < 1:
        raise ValueError("invalid bound review checklist count")
    return count


def load_receipt(path, checklist_count, *, raw=None) -> dict[str, Any]:
    return _validated_receipt(path, checklist_count, raw)[0]


def _validated_receipt(path, checklist_count, raw, *, capture_pack=False):
    data = json.loads(open_bytes(path) if raw is None else raw)
    return _validate_receipt_data(data, checklist_count, capture_pack=capture_pack)


def comparable_receipt(value):
    """Compare exactly, except for the checked representation change."""
    from research_session.core.jsonio import canonical_json
    return canonical_json(legacy_receipt(value))


def legacy_receipt(value):
    """Return the historical v1/v2 view for existing consumers."""
    if isinstance(value, dict) and value.get("schema") == UNIFIED_SCHEMA:
        return UnifiedReceipt.from_dict(value).to_legacy_dict()
    return value


def validate_receipt_data(data, checklist_count):
    return _validate_receipt_data(data, checklist_count)[:3]


def _validate_receipt_data(data, checklist_count, *, capture_pack=False):
    data = legacy_receipt(data)
    if not isinstance(data, dict) or data.get("schema") not in {
            "research-session/review/v1", V2_SCHEMA} or type(data.get("round")) is not int or data["round"] < 0:
        raise ValueError("复核回执格式/轮次无效")
    material_revision = revision(data)
    context = receipt_context(data)
    if "revision" in context and (type(context["revision"]) is not int or context["revision"] != material_revision):
        raise ValueError("receipt context revision disagrees with material revision")
    if data["schema"] != V2_SCHEMA and ("version_parent" in data or "version" in data.get("binding", {})):
        raise ValueError("v1 receipt cannot have a version parent")
    if data["schema"] == V2_SCHEMA:
        parent = data.get("version_parent")
        if (context.get("revision") != data["revision"] or not isinstance(parent, dict)
                or parent != data["binding"].get("version", {}).get("parent")
                or type(parent.get("revision")) is not int or parent["revision"] != data["revision"] - 1):
            raise ValueError("v2 receipt lacks a consistent version chain")
        if sha256_file(parent["path"]) != parent["sha256"]:
            raise ValueError("v2 parent receipt bytes changed")
    unattended = data.get("unattended")
    task = data.get("binding", {}).get("task_approval")
    if context.get("review_policy") not in {None, "unified"}:
        raise ValueError("unsupported review policy")
    if data["round"] > 2 and not unattended and context.get("review_policy") != "unified" and (
            not isinstance(task, dict) or task.get("mode") not in ("autonomous", "unattended")
            or not all(isinstance(task.get(k), str) and task[k] for k in ("path", "sha256", "task_id"))):
        raise ValueError("后续整改回执缺少任务批准绑定")
    if ("unattended" in data and
        (not isinstance(unattended, dict) or set(unattended) != {"run_id", "action_id", "round"} or
         any(not isinstance(unattended[key], str) or not unattended[key] for key in ("run_id", "action_id")) or
         type(unattended["round"]) is not int or unattended["round"] not in (1, 2, 3) or
         (data.get("report") is not None and data["round"] != unattended["round"]))):
        raise ValueError("无人值守复核回执缺少运行与轮次绑定")
    if "cycle" in data and (type(data["cycle"]) is not int or data["cycle"] < 1):
        raise ValueError("复核回执 cycle 无效")
    pack = data["pack"]
    if not isinstance(pack, dict) or type(pack.get("before_bytes")) is not int or pack["before_bytes"] <= 0:
        raise ValueError("复核包前缀绑定无效")
    raw_report = data.get("raw_report")
    needle = (raw_report.rstrip().encode("utf-8")
              if capture_pack and data.get("report") is not None and isinstance(raw_report, str) else None)
    after_sha256, prefix_sha256, matched, size = sha256_file_prefix(
        pack["path"], pack["before_bytes"], tail_contains=needle)
    if after_sha256 != pack["after_sha256"] or prefix_sha256 != data["binding"]["pack_sha256"]:
        raise ValueError("旧复核包或回执绑定已漂移")
    pack_snapshot = {"size": size, "report_found": matched} if capture_pack else None
    proof = data.get("terminal_response")
    if proof is not None:
        saved = open_bytes(proof["path"])
        if sha256_hex(saved) != proof["sha256"]:
            raise ValueError("bound terminal response bytes changed")
        response = json.loads(saved)
        if (response.get("binding") != data["binding"]
                or response.get("intent_id") != data.get("intent_id")
                or response.get("guard_id") != data.get("guard_id")):
            raise ValueError("terminal response does not match the review receipt")
    normalized = None
    if data.get("report") is not None:
        if data["round"] == 0:
            raise ValueError("有效审查回执的 round 不能为0")
        binding = data["binding"]
        first_review = binding.get("first_review") if data["round"] == 1 else None
        if first_review is not None:
            validate_first_review_scope(first_review, binding["files"])
        normalized = parse_review(json.dumps(data["report"], ensure_ascii=False),
                                  bound_checklist_count(binding, checklist_count),
                                  disputes=binding.get("disputes"), first_review=first_review)
    return data, context, normalized, pack_snapshot


def inspect_receipt(path, checklist_count=None, *, raw=None) -> dict[str, Any]:
    """Read native evidence and its applied contract, without project approval.

    Reads the receipt, package, and any bound version parent or terminal response.
    Controlled inputs are declarations here; project gates verify them separately.
    """
    data, context, normalized, pack_snapshot = _validated_receipt(
        path, checklist_count, raw, capture_pack=True)
    checklist_count = bound_checklist_count(data["binding"], checklist_count)
    diagnostics = []
    saved = data.get("report")
    if saved is None:
        diagnostics.append(dict(code="report_absent", path=str(path),
                                reason="No completed native report; history only."))
        return dict(receipt=data, context=context, diagnostics=diagnostics)
    text = data.get("raw_report")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("receipt raw_report is missing")
    size = data["pack"]["before_bytes"]
    if not 0 < size <= pack_snapshot["size"]:
        raise ValueError("receipt package bytes changed during inspection")
    if not pack_snapshot["report_found"]:
        raise ValueError("receipt raw_report is absent from the frozen package appendix")
    first = data["binding"].get("first_review") if data["round"] == 1 else None
    previous = None
    if "historical_closed_findings" in saved:
        previous = {"report": {"findings": [dict(id=row["id"], kind="blocking")
                                             for row in saved["closed_findings"]]}}
    parsed = parse_review(text, checklist_count, previous,
                          data["binding"].get("disputes"), first_review=first)
    if parsed != normalized and data["binding"].get("rules_sha256") in LEGACY_REPAIR_RULES_SHA256:
        original = decode_report(text)
        for raw_finding, finding, saved_finding in zip(
                original["findings"], parsed["findings"], normalized["findings"], strict=False):
            raw_repair = raw_finding.get("repair")
            repair = finding.get("repair")
            if (isinstance(raw_repair, dict) and raw_repair.get("status") == "patch_proposed"
                    and repair["status"] == "needs_context"):
                legacy = {key: repair[key] for key in ("status", "reason", "missing_fields")}
                if saved_finding.get("repair") == legacy:
                    finding["repair"] = legacy
    if parsed != normalized:
        raise ValueError("receipt raw_report and stored report disagree")
    data["report"] = normalized
    if (normalized["decision"] != "通过" or data.get("review_counted") is not True
            or data.get("error") is not None):
        diagnostics.append(dict(code="history_only", path=str(path),
                                reason="A readable report is not project execution approval."))
    return dict(receipt=data, context=context, diagnostics=diagnostics)
