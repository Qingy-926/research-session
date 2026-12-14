"""Authorization and change evidence for a post-pass version review."""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import evidence
from .reader import revision


def file_map(binding):
    return evidence.file_index(binding["files"])


def validate_authorization(path, parent, binding, scope, files):
    if binding.get("task_approval"):
        return {"kind": "authorization_event"}
    if not path:
        raise ValueError("version review authorization is required")
    raw = evidence.bound_file(path, files)
    data = json.loads(raw)
    if (not isinstance(data, dict) or data.get("schema") != "research-session/version-approval/v1"
            or data.get("revoked") is not False or data.get("project_id") != scope["project_id"]
            or data.get("review_id") != binding["review_id"] or type(data.get("point")) is not int
            or data["point"] != binding["point"]):
        raise ValueError("version authorization is revoked or covers another project/object/point")
    if not evidence.same_file_proof(data.get("previous"), parent):
        raise ValueError("version authorization binds another previous receipt")
    source = data.get("approval_source")
    if not isinstance(source, dict):
        raise ValueError("version authorization lacks a user decision")
    if evidence.identity(source.get("path", "")) in {evidence.identity(path), evidence.identity(parent["path"])}:
        raise ValueError("version approval source must be a separate user decision")
    if not source.get("sha256") or not evidence.bound_file(source["path"], files, source["sha256"]).strip():
        raise ValueError("empty version approval source")
    return {"kind": "explicit_version_permission", "path": os.path.realpath(path),
            "sha256": evidence.sha(raw), "approval_source": source}


def validate_changes(binding, previous, previous_path, authorization):
    """List what changed; the previous pass only covers its exact old bytes."""
    files, old = file_map(binding), file_map(previous["binding"])
    rows = binding.get("version_changes")
    if not isinstance(rows, list) or not rows:
        raise ValueError("version review requires substantive version_changes")
    support = {evidence.identity(previous_path), evidence.identity(previous["pack"]["path"])}
    for pin in (authorization, authorization.get("approval_source"), binding.get("task_approval"),
                previous["binding"].get("task_approval")):
        if pin and pin.get("path"):
            support.add(evidence.identity(pin["path"]))
    changed_old, changed_new = set(), set()
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") not in {"modified", "added", "deleted", "renamed"}:
            raise ValueError("invalid version change kind")
        before, after = row.get("old"), row.get("new")
        before_key = evidence.identity(before["path"]) if isinstance(before, dict) else None
        after_key = evidence.identity(after["path"]) if isinstance(after, dict) else None
        kind = row["kind"]
        if ((kind == "added" and (before is not None or after is None or after_key in old))
                or (kind == "deleted" and (before is None or after is not None))
                or (kind in {"modified", "renamed"} and (before is None or after is None))
                or (kind == "modified" and before_key != after_key)
                or (kind == "renamed" and after_key in old)
                or before_key in changed_old or after_key in changed_new):
            raise ValueError("invalid or duplicated old/new file mapping")
        if before is not None:
            if before_key not in old or old[before_key]["sha256"] != before.get("sha256"):
                raise ValueError("old file SHA is not in the previous receipt")
            if before_key in support:
                raise ValueError("approval or receipt artifacts are not substantive progress")
            if kind in {"deleted", "renamed"} and before_key in files:
                raise ValueError("removed or renamed old path remains a controlled current input")
            changed_old.add(before_key)
        if after is not None:
            if after_key not in files or files[after_key]["sha256"] != after.get("sha256"):
                raise ValueError("new changed file is not a current input")
            if after_key in support:
                raise ValueError("approval or receipt artifacts are not substantive progress")
            if str(after.get("path", "")).endswith(".review.json"):
                raise ValueError("receipt changes are not substantive version content")
            changed_new.add(after_key)
        if kind == "modified" and files[after_key]["sha256"] == old[before_key]["sha256"]:
            raise ValueError("same source bytes cannot open a new version")
    return {"changed_old": len(changed_old), "changed_new": len(changed_new)}


def prepare(previous_path, previous, binding, scope, approval_path):
    from . import paths as review_paths
    if binding.get("disputes"):
        raise ValueError("disputes only apply to a remediation review with --previous")
    prior_scope = review_paths.validate_scope(previous["pack"]["path"], previous["binding"])
    if prior_scope != scope:
        raise ValueError("version predecessor belongs to another project root, identity or authority directory")
    if review_paths.norm_path(Path(previous_path).parent) != scope["canonical"]:
        raise ValueError("version predecessor receipt must be in the authoritative reviews directory")
    if ((previous.get("report") or {}).get("decision") != "通过"
            or previous.get("review_counted") is not True or previous.get("error") is not None):
        raise ValueError("version review requires a valid passed previous receipt")
    for key in ("review_id", "point"):
        if binding.get(key) != previous["binding"].get(key):
            raise ValueError("version review changes the object or point")
    files = file_map(binding)
    old_raw = evidence.bound_file(previous_path, files)
    parent = {"path": os.path.realpath(previous_path), "sha256": evidence.sha(old_raw),
              "revision": revision(previous), "cycle": previous.get("cycle", 1)}
    approval = validate_authorization(approval_path, parent, binding, scope, files)
    changes = validate_changes(binding, previous, previous_path, approval)
    return {"parent": parent, "authorization": approval, "changes": changes}
