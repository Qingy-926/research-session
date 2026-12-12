"""Reviewed fixture and deadlock resolutions and revocations."""
from __future__ import annotations
import os
import re
import uuid
from typing import Any
from review_paths import (
    _aware_time, _file_sha256, _ordinary_unlinked_file, _read_json, canonical_reviews, ledger_path, norm_path,
)
from review_scan import _active_resolutions, _coverage_unreadables, _object_key
from review_store import _append_locked, _base, _fingerprint, _locked, _writable_ledger, read_entries


# 文件缺失型卡死的解除范围。receipt 类仍优先使用 --resolve-fixture；
# 只有回执已丢失/落在权威目录之外时才由本入口解除。
DEADLOCK_KINDS = {"unreadable", "receipt", "lock", "coverage"}
DEADLOCK_CATEGORIES = {"misregistered_fixture", "artifact_removed", "receipt_recovered", "lock_foreign"}
DEADLOCK_SCHEMA = "research-session/deadlock-attestation/v1"
def _valid_file(item):
    return (isinstance(item, dict) and isinstance(item.get("path"), str)
            and os.path.isabs(item["path"]) and _ordinary_unlinked_file(item["path"])
            and _file_sha256(item["path"]) == item.get("sha256"))


def _independent_review(review, *excluded_paths):
    fields = ("reviewer", "operator", "reviewed_at", "basis", "limitations")
    if not all(isinstance(review.get(key), str) and review[key].strip() for key in fields):
        return False
    if review["reviewer"].strip().casefold() == review["operator"].strip().casefold():
        return False
    try:
        _aware_time(review["reviewed_at"])
    except ValueError:
        return False
    evidence, record = review.get("evidence"), review.get("review_record")
    return (isinstance(evidence, list) and bool(evidence)
            and isinstance(record, dict) and isinstance(record.get("path"), str)
            and norm_path(record["path"]) not in map(norm_path, excluded_paths)
            and _valid_file(record) and all(map(_valid_file, evidence)))


def _native_fixture_valid(target: dict[str, Any], review: dict[str, Any],
                          data: dict[str, Any], entries: list[dict[str, Any]]) -> bool:
    """Provenance is independently reviewed; hashes only validate retained bytes."""
    proof = review.get("native_provenance")

    if not _valid_file(proof) or proof not in review["evidence"]:
        return False
    manifest = _read_json(proof["path"])
    if not isinstance(manifest, dict) or manifest.get("schema") != "research-session/native-fixture-provenance/v1":
        return False
    producer, verification = manifest.get("producer"), manifest.get("verification")
    if not _valid_file(producer) or not _valid_file(verification):
        return False
    run = _read_json(verification["path"])
    if (not isinstance(run, dict) or run.get("schema") != "research-session/verification/v1"
            or type(run.get("exit_code")) is not int or run["exit_code"] != 0
            or not isinstance(run.get("inputs"), list) or not isinstance(run.get("artifacts"), list)):
        return False
    producer_input = manifest.get("producer_input_path", producer["path"])
    if not isinstance(producer_input, str) or not os.path.isabs(producer_input):
        return False
    if not any(isinstance(item, dict) and norm_path(item.get("path", "")) == norm_path(producer_input)
               and item.get("sha256") == producer["sha256"]
               and item.get("after_sha256") == producer["sha256"] for item in run["inputs"]):
        return False
    if not any(_valid_file(item) and norm_path(item["path"]) == norm_path(run.get("log", ""))
               for item in run["artifacts"]):
        return False
    rows = manifest.get("rows")
    if not isinstance(rows, list):
        return False
    matched = [row for row in rows if isinstance(row, dict) and row.get("entry_id") == target["entry_id"]]
    if len(matched) != 1 or matched[0].get("target") != target:
        return False
    artifacts = matched[0].get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        return False
    originals = {}
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            return False
        original, preserved = artifact.get("original"), artifact.get("preserved")
        if (not _valid_file(original) or not _valid_file(preserved)
                or original["sha256"] != preserved["sha256"]
                or norm_path(original["path"]) == norm_path(preserved["path"])):
            return False
        key = norm_path(original["path"])
        if key in originals:
            return False
        originals[key] = original["sha256"]
    binding = data.get("binding")
    if (not isinstance(binding, dict) or data.get("schema") != "research-session/review/v1"
            or data.get("intent_id") != "fixture-intent" or data.get("guard_id") != "fixture-guard"
            or binding.get("model") != "fixture" or binding.get("route") != {"wire_model": "fixture"}
            or not isinstance(data.get("pack"), dict)
            or originals.get(norm_path(target["receipt"])) != target["receipt_sha256"]
            or norm_path(data["pack"].get("path", "")) not in originals
            or binding.get("review_id") != target["review_id"]
            or type(binding.get("point")) is not int or binding["point"] != target["point"]):
        return False
    # A local fixture never erases a real request or an unresolved send boundary.
    return not any(row.get("project_id") == target["project_id"]
                   and row.get("kind") in {"send_intent", "attempt", "lock"}
                   and (row.get("intent_id") == data["intent_id"]
                        or row.get("guard_id") == data["guard_id"]
                        or (row.get("review_id") == target["review_id"]
                            and row.get("point") == target["point"]
                            and row.get("pack_sha256") == binding.get("pack_sha256")))
                   for row in entries)


def _fixture_correction_valid(target: dict[str, Any], correction: dict[str, Any], canonical: str,
                              entries: list[dict[str, Any]] | None = None) -> bool:
    try:
        receipt = target["receipt"]
        attestation = correction["attestation"]
        if (("entry_id" in correction and correction["entry_id"] != _fingerprint(correction))
                or os.path.commonpath([norm_path(receipt), canonical]) == canonical
                or not _ordinary_unlinked_file(receipt)
                or not _ordinary_unlinked_file(attestation)
                or correction.get("project_root") != target.get("project_root")
                or correction.get("project_id") != target.get("project_id")
                or correction.get("receipt_sha256") != target.get("receipt_sha256")
                or correction.get("receipt") != receipt
                or _file_sha256(receipt) != target.get("receipt_sha256")
                or _file_sha256(attestation) != correction.get("attestation_sha256")):
            return False
        review = _read_json(attestation)
        keys = ("entry_id", "project_id", "project_root", "review_id", "point", "receipt", "receipt_sha256")
        if (not isinstance(review, dict) or review.get("schema") != "research-session/fixture-attestation/v1"
                or review.get("target") != {key: target[key] for key in keys}
                or type(review["target"].get("point")) is not int
                or review.get("decision") != "fixture"):
            return False
        if not _independent_review(review, receipt, attestation):
            return False
        data = _read_json(receipt)
        if not isinstance(data, dict):
            return False
        if review.get("native_provenance") is not None:
            return entries is not None and _native_fixture_valid(target, review, data, entries)
        binding = data.get("binding")
        return (isinstance(binding, dict)
                and data.get("schema") is None and data.get("pack") is None
                and data.get("intent_id") is None and binding.get("model") is None
                and binding.get("pack_sha256") is None
                and _object_key(binding) == _object_key(target))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, SyntaxError):
        return False


def resolve_false_receipt(home: str | None, entry_id: str, evidence_source: str,
                          evidence_sha256: str, note: str) -> dict[str, Any]:
    raise ValueError("源码匹配不能证明来源；须提供独立逐条复核记录")


def fixture_attestation_template(home: str | None, entry_id: str) -> dict[str, Any]:
    target = next((e for e in read_entries(home) if e.get("entry_id") == entry_id), None)
    if target is None or target.get("kind") != "receipt":
        raise ValueError("未找到回执")
    keys = ("entry_id", "project_id", "project_root", "review_id", "point", "receipt", "receipt_sha256")
    return {"schema": "research-session/fixture-attestation/v1",
            "target": {key: target[key] for key in keys}, "decision": None,
            "reviewer": "", "operator": "", "reviewed_at": "", "basis": "", "limitations": "",
            "evidence": [], "review_record": {"path": "", "sha256": ""}}


def _prepare_fixture_correction(entries: list[dict[str, Any]], entry_id: str,
                                attestation: str, attestation_sha256: str) -> dict[str, Any]:
    target = next((e for e in entries if e.get("entry_id") == entry_id), None)
    if target is None or target.get("kind") != "receipt":
        raise ValueError("未找到回执")
    correction = _base("resolution", target, target.get("review_id"), target.get("point"),
                       resolution_type="false_fixture", resolves=entry_id,
                       receipt=target.get("receipt"), receipt_sha256=target.get("receipt_sha256"),
                       attestation=os.path.abspath(attestation), attestation_sha256=attestation_sha256)
    canonical = canonical_reviews(target["project_root"])
    if not _fixture_correction_valid(target, correction, canonical, entries):
        raise ValueError("夹具回执或证据绑定无效，停止纠错")
    active = [row for row in _active_resolutions(entries, "false_fixture", "revoke_fixture")
              if row.get("resolves") == entry_id]
    if len(active) > 1:
        raise ValueError("存在冲突纠错，停止")
    if active:
        existing = active[0]
        if (not _fixture_correction_valid(target, existing, canonical, entries)
                or existing.get("attestation") != correction["attestation"]
                or existing.get("attestation_sha256") != attestation_sha256):
            raise ValueError("现有纠错失效或证明不同；先显式撤销再复核")
        return existing
    return correction


def _record_reviewed_resolution(home, entry_id, attestation, attestation_sha256, dry_run, prepare):
    if (not isinstance(attestation_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", attestation_sha256)
            or not isinstance(attestation, str) or not os.path.isabs(attestation)):
        raise ValueError("需要复核记录绝对路径和 SHA256")
    if dry_run:
        return prepare(read_entries(home), entry_id, attestation, attestation_sha256)
    path = _writable_ledger(home)
    with _locked(path, missing_ok=True):
        value = prepare(read_entries(home), entry_id, attestation, attestation_sha256)
        if "entry_id" in value:
            return value
        value["occurrence_id"] = uuid.uuid4().hex
        return _append_locked(home, path, [value])[0]


def resolve_reviewed_fixture(home: str | None, entry_id: str, attestation: str,
                             attestation_sha256: str, *, dry_run: bool = False) -> dict[str, Any]:
    """Bind a separately reviewed attestation; identity and judgment remain external trust."""
    return _record_reviewed_resolution(home, entry_id, attestation, attestation_sha256,
                                       dry_run, _prepare_fixture_correction)


def _revoke_reviewed_resolution(home, entry_id, note, resolution_type, revocation_type, missing):
    if not isinstance(note, str) or not note.strip():
        raise ValueError("撤销须提供核查说明")
    path = ledger_path(home)
    with _locked(path, missing_ok=True):
        entries = read_entries(home)
        target = next((row for row in reversed(entries) if row.get("kind") == "resolution"
                       and row.get("resolution_type") == resolution_type
                       and row.get("resolves") == entry_id), None)
        if target is None:
            raise ValueError(missing)
        prior = next((row for row in entries if row.get("kind") == "resolution"
                      and row.get("resolution_type") == revocation_type
                      and row.get("resolves") == target["entry_id"]), None)
        if prior is not None:
            return prior
        return _append_locked(home, path, [_base(
            "resolution", target, target.get("review_id"), target.get("point"),
            resolution_type=revocation_type, resolves=target["entry_id"], note=note.strip())])[0]


def revoke_false_receipt_resolution(home: str | None, entry_id: str, note: str) -> dict[str, Any]:
    return _revoke_reviewed_resolution(home, entry_id, note, "false_fixture", "revoke_fixture",
                                       "没有可撤销纠错")


def _deadlock_target_keys(target: dict[str, Any]) -> dict[str, Any]:
    return {key: target.get(key) for key in
            ("entry_id", "kind", "project_id", "project_root", "path", "receipt",
             "receipt_sha256", "review_id", "point", "lock", "lock_sha256", "scan_id")
            if key in target}


def _find_recovery_target(entries: list[dict[str, Any]], entry_id: Any) -> dict[str, Any] | None:
    """历史汇总条目不在台账里，需连同覆盖率派生的不可解析记录一起查找。"""
    if not isinstance(entry_id, str):
        return None
    target = next((entry for entry in entries if entry.get("entry_id") == entry_id), None)
    if target is None:
        target = next((entry for entry in _coverage_unreadables(entries)
                       if entry.get("entry_id") == entry_id), None)
    return target


def _find_deadlock_target(entries: list[dict[str, Any]], entry_id: Any) -> dict[str, Any] | None:
    target = _find_recovery_target(entries, entry_id)
    if target is None or target.get("kind") not in DEADLOCK_KINDS:
        return None
    return target


def _deadlock_document_valid(review: Any, target: dict[str, Any], category: Any,
                             attestation: str) -> bool:
    if (not isinstance(review, dict) or review.get("schema") != DEADLOCK_SCHEMA
            or review.get("target") != _deadlock_target_keys(target)
            or category not in DEADLOCK_CATEGORIES or review.get("category") != category):
        return False
    if not _independent_review(review, attestation):
        return False
    # 回执解除须在已校验的证据中保留与台账摘要一致的原件；审核记录本身不算原件证据。
    if (target.get("kind") == "receipt") != (category == "receipt_recovered"):
        return False
    if category == "receipt_recovered" and not any(
            item["sha256"] == target.get("receipt_sha256") for item in review["evidence"]):
        return False
    if target.get("kind") == "coverage":
        if not isinstance(review.get("coverage_root"), str) or not review["coverage_root"].strip():
            return False
        if norm_path(review["coverage_root"]) != norm_path(target.get("project_root", "")):
            return False
    return True


def _deadlock_resolution_valid(row: dict[str, Any], entries: list[dict[str, Any]]) -> bool:
    try:
        target = _find_deadlock_target(entries, row.get("resolves"))
        attestation = row["attestation"]
        if (target is None or row.get("project_id") != target.get("project_id")
                or row.get("project_root") != target.get("project_root")
                or row.get("target_snapshot") != _deadlock_target_keys(target)
                or not _ordinary_unlinked_file(attestation)
                or _file_sha256(attestation) != row.get("attestation_sha256")):
            return False
        review = _read_json(attestation)
        return _deadlock_document_valid(review, target, row.get("category"), attestation)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def deadlock_attestation_template(home: str | None, entry_id: str) -> dict[str, Any]:
    entries = read_entries(home)
    target = _find_deadlock_target(entries, entry_id)
    if target is None:
        raise ValueError("未找到可解除的卡死记录")
    return {"schema": DEADLOCK_SCHEMA, "target": _deadlock_target_keys(target),
            "category": None, "reviewer": "", "operator": "", "reviewed_at": "",
            "basis": "", "limitations": "", "coverage_root": "",
            "evidence": [], "review_record": {"path": "", "sha256": ""}}


def _prepare_deadlock_clearance(entries: list[dict[str, Any]], entry_id: str,
                                attestation: str, attestation_sha256: str) -> dict[str, Any]:
    target = _find_deadlock_target(entries, entry_id)
    if target is None:
        raise ValueError("未找到可解除的卡死记录")
    review = _read_json(attestation)
    category = review.get("category") if isinstance(review, dict) else None
    value = _base("resolution", target, target.get("review_id"), target.get("point"),
                  resolution_type="deadlock_cleared", resolves=entry_id,
                  target_snapshot=_deadlock_target_keys(target), category=category,
                  attestation=os.path.abspath(attestation), attestation_sha256=attestation_sha256)
    if target.get("kind") == "coverage":
        value["coverage_root"] = norm_path(review.get("coverage_root") or target.get("project_root", ""))
    if not _deadlock_resolution_valid(value, entries):
        raise ValueError("卡死解除证据绑定无效，停止解除")
    active = [row for row in _active_resolutions(entries, "deadlock_cleared", "revoke_deadlock")
              if row.get("resolves") == entry_id]
    if len(active) > 1:
        raise ValueError("存在冲突解除记录，停止")
    if active:
        existing = active[0]
        if (existing.get("attestation_sha256") != attestation_sha256
                or existing.get("category") != category):
            raise ValueError("现有解除证据不同；先显式撤销再重新审核")
        return existing
    return value


def resolve_deadlock(home: str | None, entry_id: str, attestation: str,
                     attestation_sha256: str, *, dry_run: bool = False) -> dict[str, Any]:
    """按独立审核记录解除文件缺失型卡死；不改写原记录，只追加可撤销的解除。"""
    return _record_reviewed_resolution(home, entry_id, attestation, attestation_sha256,
                                       dry_run, _prepare_deadlock_clearance)


def revoke_deadlock_resolution(home: str | None, entry_id: str, note: str) -> dict[str, Any]:
    return _revoke_reviewed_resolution(home, entry_id, note, "deadlock_cleared", "revoke_deadlock",
                                       "没有可撤销的卡死解除")


def recovery_target(home: str | None, entry_id: str) -> dict[str, Any]:
    """Read the recorded target, including unreadable records derived from coverage."""
    target = _find_recovery_target(read_entries(home), entry_id)
    if target is None or target.get("kind") not in DEADLOCK_KINDS | {"send_intent"}:
        raise ValueError("未找到对应台账记录")
    return _deadlock_target_keys(target)
