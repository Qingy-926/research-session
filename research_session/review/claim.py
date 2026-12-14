"""Admission checks shared by preview and locked claims."""
from __future__ import annotations

import json
from pathlib import Path

from . import evidence as review_evidence
from .history import coordinates, latest_receipts
from .paths import sha256_file
from .reader import identity


def _authorization_paths(binding):
    paths = set()
    approval = binding.get("task_approval") or {}
    if isinstance(approval.get("path"), str):
        paths.add(identity(approval["path"]))
        try:
            data = json.loads(Path(approval["path"]).read_bytes())
        except (OSError, ValueError):
            pass
        else:
            for key in ("approver", "approval_source"):
                source = data.get(key) if isinstance(data, dict) else None
                if isinstance(source, dict) and isinstance(source.get("path"), str):
                    paths.add(identity(source["path"]))
    version = binding.get("version") or {}
    authorization = version.get("authorization") or {}
    for key in ("path", "approval_source"):
        source = authorization.get(key)
        if isinstance(source, dict) and isinstance(source.get("path"), str):
            paths.add(identity(source["path"]))
    context = binding.get("review_evidence_context") or {}
    if isinstance(context.get("path"), str):
        paths.add(identity(context["path"]))
    return paths


def material_hashes(binding, previous, previous_path):
    """Compare evidence without counting approvals, review packages or receipts."""
    excluded = {identity(previous_path), identity(previous["pack"]["path"]),
                *_authorization_paths(binding), *_authorization_paths(previous["binding"])}

    def hashes(index):
        return {row["sha256"] for key, row in index.items()
                if key not in excluded and not key.endswith(".review.json")}

    return hashes(review_evidence.file_index(binding["files"])), hashes(
        review_evidence.file_index(previous["binding"]["files"]))


def validate_substantive_change(binding, previous, previous_path):
    current, prior = material_hashes(binding, previous, previous_path)
    if current == prior:
        raise ValueError("整改须有受控材料实质变化；只改措辞、重排材料或换文件名不算进展")


def validate_continuation(summary, binding, previous_path, previous, cycle):
    revision = previous.get("revision", 1)
    digest = sha256_file(previous_path)
    expected = cycle, revision, previous["round"]
    at_round = [row for row in summary["canonical_receipts"]
                if coordinates(row) == expected and row.get("review_counted") is not False]
    if not at_round or any(row.get("receipt_sha256") != digest for row in at_round):
        raise ValueError("previous receipt missing or stale")
    if any(coordinates(row) > expected for row in summary["receipts"]):
        raise ValueError("a newer round exists; previous receipt is stale")
    if any(coordinates(row) == expected and row.get("review_counted") is False for row in summary["receipts"]):
        raise ValueError("an unfinished review response requires reconciliation")
    if previous.get("report") is None or previous["report"]["decision"] == "通过":
        raise ValueError("continuation requires a valid unresolved review")
    if (binding["review_id"] != previous["binding"]["review_id"]
            or binding["point"] != previous["binding"]["point"]):
        raise ValueError("continuation changes the review object or point")
    validate_substantive_change(binding, previous, previous_path)


def validate_version_predecessor(summary, binding, previous_path, previous, cycle):
    parent = binding["version"]["parent"]
    records = summary["canonical_receipts"]
    if not records:
        raise ValueError("previous passed receipt is not registered for this cycle")
    latest, rows = latest_receipts(records)
    if (latest != (cycle, parent["revision"], previous["round"]) or coordinates(previous) != latest
            or sha256_file(previous_path) != parent["sha256"]
            or any(row["receipt_sha256"] != parent["sha256"] or row.get("decision") != "通过" for row in rows)):
        raise ValueError("version review requires the latest passed predecessor")


def claim_revision(binding, previous, version_review):
    if previous is None:
        if version_review or "version" in binding:
            raise ValueError("previous receipt required")
        return 1
    from . import version as review_version
    return review_version.revision(previous) + int(version_review)
