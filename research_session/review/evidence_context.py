"""Validate optional adjudication and lineage evidence for formal review.

This module owns the review sidecar contract (``review-evidence-context/v1``).
Do not confuse it with ``research_session.governance.evidence_context``, which
assembles citation excerpts for drafts.
"""

import json
import re
from pathlib import Path

from . import evidence as review_evidence
from . import history as review_history
from . import paths as review_paths
from . import reader as review_receipt

SCHEMA = "research-session/review-evidence-context/v1"
SUFFIX = ".review-evidence-context.json"
RETIRED_SCHEMAS = {"research-session/" + name + "/v1" for name in ("review-plan", "adjudication", "review-lineage")}
DECISIONS = {"uphold_objection", "objection_rebutted", "need_evidence", "narrow_or_withdraw", "recuse"}
SIDECAR_STARTS = (b"{", b" ", b"\n", b"\r", b"\t", b"\xef", b"\xff", b"\xfe", b"\0")


def could_be_json_object(head: bytes) -> bool:
    """Keep possible object prefixes in each encoding that json.loads accepts."""
    if head[:1] not in SIDECAR_STARTS:
        return False
    if head.startswith((b"\xff\xfe\0\0", b"\0\0\xfe\xff")):
        encoding = "utf-32"
    elif head.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif head.startswith(b"\0\0\0"):
        encoding = "utf-32-be"
    elif head.startswith(b"\0"):
        encoding = "utf-16-be"
    elif head[1:2] == b"\0":
        encoding = "utf-32-le" if head[2:4] == b"\0\0" else "utf-16-le"
    else:
        significant = head.removeprefix(b"\xef\xbb\xbf").lstrip(b" \t\r\n")
        return not significant or significant.startswith(b"{")
    significant = head.decode(encoding, errors="replace").lstrip(" \t\r\n")
    return not significant or significant.startswith("{")


def fields(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError("invalid review evidence context fields: " + ", ".join(required))


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("review evidence context requires nonempty text")
    return value


def file_ref(value, base):
    fields(value, ("path", "sha256"))
    digest = text(value["sha256"]).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("review evidence reference requires SHA-256")
    return {"path": str((Path(base) / text(value["path"])).resolve()), "sha256": digest}


def check_declaration(path, raw, declared, *, supplied=None):
    if path.lower().endswith(SUFFIX) or (supplied and supplied.lower().endswith(SUFFIX)):
        if declared is None or review_receipt.identity(path) != review_receipt.identity(declared["path"]):
            raise ValueError("declare the bound review evidence context in inputs.review_evidence_context")
    # A renamed JSON object is still a sidecar. Include BOM and UTF-16/32 JSON.
    if raw[:1] in SIDECAR_STARTS:
        try:
            data = json.loads(raw)
        except ValueError:
            return
        schema = data.get("schema") if isinstance(data, dict) else None
        if isinstance(schema, str) and schema.strip().casefold() in RETIRED_SCHEMAS:
            raise ValueError("migrate candidate review sidecars to review-evidence-context/v1")
        if (isinstance(schema, str) and schema.strip().casefold().startswith(SCHEMA.rsplit("/", 1)[0] + "/")
                and not path.lower().endswith(SUFFIX)):
            raise ValueError("review evidence context filename must end in " + SUFFIX)


def load(binding, scope, *, previous_path=None, entries=None):
    """Return verified prompt evidence; use supplied history inside the send claim."""
    pin = binding.get("review_evidence_context")
    if pin is None:
        return None
    files = review_evidence.file_index(binding["files"])
    root = Path(scope["project_root"])
    base = Path(pin["path"]).parent

    def read(ref):
        path = Path(ref["path"])
        if not path.is_relative_to(root) or not review_paths.same_project_file(ref, str(root)):
            raise ValueError("review evidence references must belong to the authoritative project")
        return review_evidence.bound_file(path, files, ref["sha256"])

    def receipt(ref, review_id):
        path = ref["path"]
        if Path(path).parent != Path(scope["canonical"]) or not path.endswith(".review.json"):
            raise ValueError("review evidence requires a receipt from the authoritative reviews directory")
        try:
            inspected = review_receipt.inspect_receipt(path, binding["review_checklist_count"], raw=read(ref))
        except AttributeError as exc:
            raise ValueError("invalid native review receipt") from exc
        old = inspected["receipt"]
        old_binding = old["binding"]
        if (old_binding["review_id"] != review_id or type(old_binding["point"]) is not int
                or old_binding["point"] != binding["point"] or inspected["context"]["scope"] != "formal"
                or old.get("unattended") or not old.get("report")
                or review_paths.validate_scope(old["pack"]["path"], old_binding) != scope):
            raise ValueError("review evidence requires a formal report for the bound project, object and point")
        return old

    if not pin["path"].lower().endswith(SUFFIX):
        raise ValueError("review evidence context filename must end in " + SUFFIX)
    data = json.loads(read(pin))
    fields(data, ("schema", "review_id", "point"), ("adjudication", "lineage"))
    if (data["schema"] != SCHEMA or data["review_id"] != binding["review_id"]
            or type(data["point"]) is not int or data["point"] != binding["point"]
            or not {"adjudication", "lineage"} & data.keys() or "first_review" in binding):
        raise ValueError("review evidence context must identify this formal object and point and contain evidence")

    material = dict(data)
    if (binding.get("task_approval") or {}).get("mode") != "authorized":
        raise ValueError("review evidence context requires v2 user authorization")
    if "lineage" in data:
        lineage = data["lineage"]
        fields(lineage, ("previous_review_id", "previous_receipt", "design_change", "findings"))
        prior_id = text(lineage["previous_review_id"])
        if prior_id == binding["review_id"] or previous_path:
            raise ValueError("lineage is for the distinct successor's initial review")
        predecessor = file_ref(lineage["previous_receipt"], base)
        old = receipt(predecessor, prior_id)
        subject = binding.get("review_subject")
        previous_subject = old["binding"].get("review_subject")
        if (not subject or not previous_subject or subject == previous_subject
                or not review_paths.same_project_file(files[subject], str(root))
                or not any(review_receipt.identity(row["path"]) == previous_subject and
                           row["sha256"] != files[subject]["sha256"] for row in old["binding"]["files"])):
            raise ValueError("lineage requires distinct, changed controlled review subjects")
        text(lineage["design_change"])
        findings = lineage["findings"]
        active = {row["id"] for row in old["report"]["findings"] if row["kind"] == "blocking"}
        if not isinstance(findings, dict) or findings.keys() != active:
            raise ValueError("lineage must carry or explain every open predecessor blocking finding")
        for item in findings.values():
            fields(item, ("status", "basis"))
            if item["status"] not in ("inherited", "not_applicable"):
                raise ValueError("invalid inherited finding status")
            text(item["basis"])
        if entries is not None:
            summary = review_history.summarize(entries, scope["project_id"], prior_id, binding["point"], scope["canonical"])
            validate_latest_predecessor(summary, prior_id, predecessor, old)
        material["predecessor_findings"] = [row for row in old["report"]["findings"] if row["id"] in active]

    if "adjudication" in data:
        decision = data["adjudication"]
        fields(decision, ("receipt", "findings", "decision", "rationale", "expert", "competence", "conflicts",
                          "signed_at", "evidence"))
        ref = file_ref(decision["receipt"], base)
        if "lineage" in data and review_evidence.same_file_proof(ref, predecessor):
            reviewed = old
        else:
            if not previous_path or review_receipt.identity(previous_path) != review_receipt.identity(ref["path"]):
                raise ValueError("adjudication receipt must be the current review baseline or lineage predecessor")
            reviewed = receipt(ref, binding["review_id"])
        valid = {row["id"] for row in reviewed["report"]["findings"]}
        ids = decision["findings"]
        if not isinstance(ids, list) or not ids or len({text(item) for item in ids}) != len(ids) or not set(ids) <= valid:
            raise ValueError("adjudication must identify distinct findings in the bound report")
        if text(decision["decision"]) not in DECISIONS:
            raise ValueError("invalid adjudication decision")
        for key in ("rationale", "expert", "competence", "conflicts"):
            text(decision[key])
        if review_evidence.timestamp(decision["signed_at"]) < review_evidence.timestamp(reviewed["created_at"]):
            raise ValueError("expert decision predates its review")
        if not isinstance(decision["evidence"], list) or not decision["evidence"]:
            raise ValueError("adjudication requires bound supporting evidence")
        for ref in decision["evidence"]:
            read(file_ref(ref, base))

    return material


def validate_latest_predecessor(summary, prior_id, pin, old):
    records = summary["canonical_receipts"]
    if not records or any(type(row.get("round")) is not int for row in records):
        raise ValueError("lineage requires an indexed predecessor review")

    latest, rows = review_history.latest_receipts(records)
    latest_pins = {(review_receipt.identity(row["receipt"]), row["receipt_sha256"]) for row in rows
                   if row["review_id"] == prior_id}
    if (latest != review_history.coordinates(old) or latest_pins != {(review_receipt.identity(pin["path"]), pin["sha256"])}
            or any(row["review_id"] != prior_id for row in rows)):
        raise ValueError("lineage requires the unique latest authoritative predecessor receipt")
