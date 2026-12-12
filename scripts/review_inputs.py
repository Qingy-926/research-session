"""Load and verify the locked input manifest."""
import json
import os
import re
import review_evidence
import review_evidence_context
from review_receipt import open_bytes, sha256_hex, validate_first_review_scope


def load_inputs(path, *, review_id=None, expected_sha256=None):
    if not path:
        raise ValueError("实际送审须 --inputs <含 review_id 和 files 的 JSON 清单>")
    return _parse_inputs(path, open_bytes(path), review_id, expected_sha256)


def _parse_inputs(path, raw, review_id, expected_sha256):
    if expected_sha256 is not None and sha256_hex(raw) != expected_sha256.lower():
        raise ValueError("输入清单已变化，请重新预检")
    data = json.loads(raw.decode("utf-8"))
    if review_id is not None and (not isinstance(data, dict) or data.get("review_id") != review_id):
        raise ValueError("输入清单 review_id 与预期复核对象不符")
    return _verify_inputs(path, data)


def dispatch_inputs(args):
    # Direct CLI callers may not have a wrapper pin. Keep their first read stable too.
    if not args.inputs:
        raise ValueError("实际送审须 --inputs <含 review_id 和 files 的 JSON 清单>")
    raw = open_bytes(args.inputs)
    if getattr(args, "expected_inputs_sha256", None) is None:
        args.expected_inputs_sha256 = sha256_hex(raw)
    return _parse_inputs(args.inputs, raw, getattr(args, "review_id", None), args.expected_inputs_sha256)


def _verify_inputs(path, data):
    if not isinstance(data, dict) or not isinstance(data.get("review_id"), str) or not data["review_id"].strip():
        raise ValueError("输入清单缺少稳定 review_id")
    if not isinstance(data.get("files"), list) or not data["files"]:
        raise ValueError("输入清单 files 不能为空")
    base = os.path.dirname(os.path.abspath(path))

    def resolve(value):
        return os.path.realpath(os.path.join(base, value))

    context = (review_evidence_context.file_ref(data["review_evidence_context"], base)
               if "review_evidence_context" in data else None)
    files, seen = [], set()
    for row in data["files"]:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str) or not row["path"].strip():
            raise ValueError("输入路径无效")
        target = resolve(row["path"])
        identity = os.path.normcase(target)
        if identity in seen:
            raise ValueError("输入清单含重复路径")
        seen.add(identity)
        expected = row.get("sha256")
        if not isinstance(expected, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
            raise ValueError("输入缺少完整 SHA256: %s" % target)
        raw = open_bytes(target)
        actual = sha256_hex(raw)
        if actual != expected.lower():
            raise ValueError("输入 SHA256 漂移: %s" % target)
        review_evidence_context.check_declaration(target, raw, context, supplied=row["path"])
        files.append({"path": target, "sha256": actual})
    result = {"review_id": data["review_id"], "files": sorted(files, key=lambda row: row["path"])}
    if "review_subject" in data:
        subject = data["review_subject"]
        if not isinstance(subject, str) or not subject.strip():
            raise ValueError("review_subject requires a primary input path")
        subject = os.path.normcase(resolve(subject))
        if subject not in seen:
            raise ValueError("review_subject must be a bound input")
        result["review_subject"] = subject
    if context is not None:
        if not any(review_evidence.same_file_proof(row, context) for row in files):
            raise ValueError("review evidence context must match a bound input path and SHA-256")
        result["review_evidence_context"] = context
    if "first_review" in data:
        validate_first_review_scope(data["first_review"], files)
        result["first_review"] = data["first_review"]
    for key in ("timeline", "closures", "disputes", "verifications", "remediation_progress",
                "version_changes", "renames"):
        if key in data:
            result[key] = data[key]
    if "verifications" in result:
        if not isinstance(result["verifications"], list) or not all(isinstance(p, str) and p for p in result["verifications"]):
            raise ValueError("verifications必须是路径数组")
        result["verifications"] = [resolve(p) for p in result["verifications"]]
    if "remediation_progress" in result:
        rows = result["remediation_progress"]
        if not isinstance(rows, list):
            raise ValueError("remediation_progress must be an array")
        for row in rows:
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                                                    for k in ("path", "verification", "finding_id")):
                raise ValueError("remediation progress requires finding_id, path and verification")
            for key in ("path", "verification"):
                if not os.path.isabs(row[key]):
                    row[key] = resolve(row[key])
    review_evidence.validate_metadata(result, files)
    return result
