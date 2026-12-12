"""Evidence and authorization for explicitly requested post-pass version reviews."""

from __future__ import annotations

import datetime as dt
import difflib
import json
import os
from pathlib import Path

import review_evidence as evidence
import review_task
from review_receipt import V2_SCHEMA, revision

MATERIAL_SNAPSHOT = "research-session/material-snapshot/v1"


def reusable_sources(previous, current):
    """Reuse a source only when every current claim that needs it is unchanged."""
    if previous is None or previous.get("context") != current["context"]:
        return set()
    old_claims = previous["claims"]
    reusable, required = set(), set()
    for claim_id, claim in current["claims"].items():
        old = old_claims.get(claim_id)
        if old is None or old["text"] != claim["text"]:
            required.update(row["path"] for row in claim["sources"])
            continue
        prior = {(evidence.identity(row["path"]), row["sha256"]) for row in old["sources"]}
        for row in claim["sources"]:
            key = (evidence.identity(row["path"]), row["sha256"])
            (reusable if key in prior else required).add(row["path"])
    return reusable - required


def file_map(binding):
    return {evidence.identity(row["path"]): row for row in binding["files"]}


def inspect_consumer(path, *, expected_target=None):
    if not path:
        return {"state": "not_checked", "reason": "No project consumer compatibility evidence supplied."}
    try:
        return _consumer_snapshot(Path(path).read_bytes(), expected_target)
    except OSError as exc:
        return {"state": "not_checked", "error": str(exc), "reason": "Consumer evidence could not be verified."}


def _consumer_snapshot(raw, expected_target):
    try:
        record = json.loads(raw)
        if record.get("schema") != "research-session/consumer-check/v1":
            raise ValueError("unknown consumer check schema")
        target = record.get("target")
        if (not isinstance(target, dict) or target.get("receipt_schema") not in
                {"research-session/review/v1", V2_SCHEMA}
                or type(target.get("revision")) is not int or target["revision"] < 1
                or type(target.get("round")) is not int or target["round"] < 1):
            raise ValueError("consumer check needs a specific target receipt contract/revision/round")
        if expected_target is not None and any(target.get(k) != v for k, v in expected_target.items()):
            raise ValueError("consumer compatibility evidence targets a different receipt revision or round")
        sources = record.get("evidence")
        if not isinstance(sources, list) or not sources:
            raise ValueError("consumer check needs bound source evidence")
        files = {}
        for row in sources:
            key = evidence.identity(row["path"])
            evidence.bound_file(row["path"], {key: row}, row["sha256"])
            files[key] = row
        reason = record.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("consumer check needs an evidence explanation")
        if record.get("compatible") is True:
            verification = record["verification"]
            files[evidence.identity(verification["path"])] = verification
            checked, _ = evidence.verification_record(verification["path"], files)
            if checked["exit_code"] != 0:
                raise ValueError("consumer compatibility verification failed")
            inputs = checked["inputs"]
            bound = {evidence.identity(row["path"]) for row in inputs}
            if evidence.identity(sources[0]["path"]) not in bound:
                raise ValueError("consumer verification does not bind the declared consumer source")
            state = "compatible"
        elif record.get("compatible") is False and record.get("basis") == "static_counterexample":
            state = "incompatible"
        else:
            raise ValueError("consumer compatibility lacks verification or a static counterexample")
        return {"state": state, "reason": reason, "target": target, "evidence": sources,
                "record_sha256": evidence.sha(raw),
                "limitations": "This is bound local evidence, not reviewer identity or execution authorization."}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"state": "not_checked", "error": str(exc), "reason": "Consumer evidence could not be verified."}


def validate_consumer(path, binding, target):
    if not path:
        raise ValueError("version sends require verified consumer compatibility via --consumer-check")
    files = file_map(binding)
    raw = evidence.bound_file(path, files)
    checked = _consumer_snapshot(raw, target)
    if checked["state"] != "compatible":
        raise ValueError("consumer compatibility is not established: " +
                         checked.get("error", checked.get("reason", "unchecked")))
    record = json.loads(raw)
    for row in [*record["evidence"], record["verification"]]:
        evidence.bound_file(row["path"], files, row["sha256"])
    return {"path": os.path.realpath(path), "sha256": evidence.sha(raw), "target": target}


def validate_authorization(path, previous_path, previous, binding, scope, timeout, *, for_send=True,
                           historical_receipt=None, sent_at=None):
    files = file_map(binding)
    if previous["binding"].get("task_approval") and not binding.get("task_approval"):
        raise ValueError("task-bound version reviews require a current approval linked to the previous task")
    task_approval = binding.get("task_approval")
    chain = review_task.approval_chain(task_approval["path"], binding["files"]) if task_approval else {}
    if not chain:
        historical_receipt = None
    if chain:
        review_task.validate_receipt(previous, chain)
        if historical_receipt is not None:
            review_task.validate_receipt(historical_receipt, chain)
        current_task = chain[review_task.identity(task_approval["path"])][0]
        if review_task.approval_version(current_task) == 2:
            if historical_receipt is None:
                if path:
                    raise ValueError("the v2 authorization event covers the version review; omit --version-approval")
                return {"kind": "authorization_event", "task_approval": task_approval,
                        "previous_sha256": evidence.sha(evidence.bound_file(previous_path, files))}
            if not path:
                permission = historical_receipt["binding"]["version"]["authorization"]
                if permission.get("kind") not in {"authorization_event", "initial_task_permission"}:
                    raise ValueError("version receipt lacks bound task authorization")
                return permission
        if current_task.get("allow_version_rechecks") is True and not path:
            return {"kind": "initial_task_permission",
                    "task_approval": binding["task_approval"],
                    "previous_sha256": evidence.sha(Path(previous_path).read_bytes())}
    if not path:
        raise ValueError("version review authorization is required")
    raw = evidence.bound_file(path, files)
    data = json.loads(raw)
    if (not isinstance(data, dict) or data.get("schema") != "research-session/version-approval/v1"
            or data.get("revoked") is not False or data.get("project_id") != scope["project_id"]
            or data.get("review_id") != binding["review_id"] or type(data.get("point")) is not int
            or data["point"] != binding["point"]):
        raise ValueError("version authorization is revoked or covers another project/object/point")
    predecessor = data["previous"]
    if evidence.identity(predecessor["path"]) != evidence.identity(previous_path):
        raise ValueError("version authorization binds another previous receipt")
    old_raw = evidence.bound_file(previous_path, files, predecessor["sha256"])
    source = data["approval_source"]
    if evidence.identity(source["path"]) in {evidence.identity(path), evidence.identity(previous_path)}:
        raise ValueError("version approval source must be a separate user decision")
    if not evidence.bound_file(source["path"], files, source["sha256"]).strip():
        raise ValueError("empty version approval source")
    effective = evidence.timestamp(data["effective_at"]) if "effective_at" in data else None
    deadline = evidence.timestamp(data["deadline"]) if "deadline" in data else None
    now = sent_at if sent_at is not None else dt.datetime.now(dt.timezone.utc)
    if historical_receipt is not None:
        # Current task authority governs remediation. The frozen permission binds
        # the version decision, including versions originally approved per action.
        original = historical_receipt["binding"]["version"]["authorization"]
        if original.get("sha256") != evidence.sha(raw):
            raise ValueError("historical version permission differs from the receipt binding")
    elif (not review_task.within_window(now, effective, deadline)
            or (effective is not None and effective < evidence.timestamp(previous["created_at"]))
            or (for_send and deadline is not None
                and (deadline - now).total_seconds() < timeout)):
        raise ValueError("version authorization has expired or is outside its effective window")
    expected = data.get("task_approval")
    if chain and (historical_receipt is None or expected is not None):
        current_key = (evidence.identity(expected["path"])
                       if historical_receipt is not None and isinstance(expected, dict)
                       else evidence.identity(binding["task_approval"]["path"]))
        if current_key not in chain:
            raise ValueError("historical version permission is not linked to the current task")
        task, task_sha, start, task_deadline = chain[current_key]
        if (not isinstance(expected, dict) or evidence.identity(expected["path"]) != current_key
                or expected.get("sha256") != task_sha or expected.get("task_id") != task["task_id"]
                or (historical_receipt is None and (
                    (effective is not None and start is not None and effective < start)
                    or (deadline is not None and task_deadline is not None and deadline > task_deadline)))):
            raise ValueError("version authorization must bind the current task chain and remaining window")
    elif expected is not None:
        raise ValueError("task-bound version authorization cannot become a per-action approval")
    return {"kind": "explicit_version_permission", "path": os.path.realpath(path),
            "sha256": evidence.sha(raw), "approval_source": source,
            "previous_sha256": evidence.sha(old_raw),
            **({"deadline": deadline.isoformat()} if deadline is not None else {})}


def validate_changes(binding, previous, previous_path, authorization):
    files, old = file_map(binding), file_map(previous["binding"])
    rows = binding.get("version_changes")
    if not isinstance(rows, list) or not rows:
        raise ValueError("version review requires substantive version_changes")
    support = {evidence.identity(previous_path)}
    support.add(evidence.identity(previous["pack"]["path"]))
    for item in list(old.values()) + list(files.values()):
        if str(item["path"]).endswith(".review.json"):
            support.add(evidence.identity(item["path"]))
    for value in (authorization, (previous["binding"].get("version") or {}).get("authorization", {})):
        if value.get("path"):
            support.add(evidence.identity(value["path"]))
        if value.get("approval_source"):
            support.add(evidence.identity(value["approval_source"]["path"]))
    for owner in (binding, previous["binding"]):
        consumer = owner.get("consumer_check")
        if consumer:
            raw = Path(consumer["path"]).read_bytes()
            if evidence.sha(raw) != consumer["sha256"]:
                raise ValueError("consumer evidence changed; recover the original record")
            record = json.loads(raw)
            support.add(evidence.identity(consumer["path"]))
            verification = record["verification"]
            raw_verification = Path(verification["path"]).read_bytes()
            if evidence.sha(raw_verification) != verification["sha256"]:
                raise ValueError("consumer verification changed; recover the original record")
            support.add(evidence.identity(verification["path"]))
            support.update(evidence.identity(row["path"]) for row in
                           json.loads(raw_verification)["artifacts"])
    for prior_change in previous["binding"].get("version_changes", []):
        for artifact in ((prior_change.get("old") or {}).get("snapshot"), prior_change.get("diff")):
            if artifact:
                support.add(evidence.identity(artifact["path"]))
    for record_path in previous["binding"].get("verifications", []):
        support.add(evidence.identity(record_path))
        if evidence.identity(record_path) in old:
            raw = Path(record_path).read_bytes()
            if evidence.sha(raw) != old[evidence.identity(record_path)]["sha256"]:
                raise ValueError("historical verification changed; recover the prior evidence bytes")
            support.update(evidence.identity(row["path"]) for row in json.loads(raw).get("artifacts", []))
    if binding.get("task_approval"):
        for key, (task, *_rest) in review_task.approval_chain(
                binding["task_approval"]["path"], binding["files"]).items():
            support.update((key, evidence.identity(task["approval_source"]["path"])))
    verifications = {}
    for path in binding.get("verifications", []):
        checked = evidence.validate_verification(path, files)
        record = json.loads(evidence.bound_file(path, files))
        if checked["exit_code"] != 0 or evidence.timestamp(checked["started_at"]) <= evidence.timestamp(previous["created_at"]):
            raise ValueError("version verification must be successful and newer than the previous receipt")
        verifications[evidence.identity(path)] = record
        support.add(evidence.identity(path))
        support.update(evidence.identity(row["path"]) for row in record["artifacts"])
    affected_old, affected_new = set(), set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("version change must be an object")
        if row.get("old") and isinstance(row["old"].get("snapshot"), dict):
            support.add(evidence.identity(row["old"]["snapshot"]["path"]))
        if row.get("diff"):
            support.add(evidence.identity(row["diff"]["path"]))
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") not in {"modified", "added", "deleted", "renamed"}:
            raise ValueError("invalid version change kind")
        before, after = row.get("old"), row.get("new")
        before_key = evidence.identity(before["path"]) if before else None
        after_key = evidence.identity(after["path"]) if after else None
        kind = row["kind"]
        if ((kind == "added" and (before is not None or after is None))
                or (kind == "deleted" and (before is None or after is not None))
                or (kind in {"modified", "renamed"} and (before is None or after is None))
                or (kind == "modified" and before_key != after_key)
                or (kind == "renamed" and before_key == after_key)
                or before_key in affected_old or after_key in affected_new):
            raise ValueError("invalid or duplicated old/new file mapping")
        old_bytes, new_bytes = b"", b""
        if before:
            if before_key not in old or old[before_key]["sha256"] != before["sha256"]:
                raise ValueError("old file SHA is not in the previous receipt")
            snapshot = before["snapshot"]
            old_bytes = evidence.bound_file(snapshot["path"], files, before["sha256"])
            if snapshot.get("sha256") != before["sha256"]:
                raise ValueError("old snapshot SHA differs from the reviewed bytes")
            support.add(evidence.identity(snapshot["path"]))
            affected_old.add(before_key)
            if row["kind"] in {"deleted", "renamed"} and before_key in files:
                raise ValueError("removed or renamed old path remains a controlled current input")
        if after:
            if after_key not in files:
                raise ValueError("new changed file is not a current input")
            new_bytes = evidence.bound_file(after["path"], files, after["sha256"])
            affected_new.add(after_key)
        if kind == "modified" and old_bytes == new_bytes:
            raise ValueError("same source bytes cannot open a new version")
        if before_key in support or after_key in support:
            raise ValueError("approval, receipt, snapshot or verification artifacts are not substantive progress")
        if (after_key and str(after["path"]).endswith(".review.json")) or (before_key and str(before["path"]).endswith(".review.json")):
            raise ValueError("receipt changes are not substantive version content")
        patch = row.get("diff")
        if patch is not None:
            delta = json.loads(evidence.bound_file(patch["path"], files, patch["sha256"]))
            lines = delta.get("lines")
            if not isinstance(lines, list) or any(not isinstance(line, str) for line in lines):
                raise ValueError("text difference must contain ndiff lines")
            if ("".join(difflib.restore(lines, 1)).encode("utf-8") != old_bytes
                    or "".join(difflib.restore(lines, 2)).encode("utf-8") != new_bytes):
                raise ValueError("text difference does not reconstruct both byte-bound versions")
            support.add(evidence.identity(patch["path"]))
        elif row.get("format") != "binary":
            raise ValueError("text changes require byte-reconstructible difference evidence")
        verification = verifications.get(evidence.identity(row["verification"]))
        if verification is None:
            raise ValueError("version change lacks a declared successful verification")
        verified_inputs = {evidence.identity(item["path"]) for item in verification["inputs"]}
        if after_key and after_key not in verified_inputs:
            raise ValueError("fresh verification does not cover the submitted new file")
        if not after_key and not (verified_inputs & (files.keys() - support)):
            raise ValueError("deletion verification must bind affected current material")
    actual_old = {key for key in old if key not in files or old[key]["sha256"] != files[key]["sha256"]}
    actual_new = {key for key in files if key not in old or old[key]["sha256"] != files[key]["sha256"]}
    if (actual_old - support != affected_old or actual_new - support != affected_new):
        raise ValueError("version_changes must account for every added, removed, renamed or modified controlled file")
    if not affected_old and not affected_new:
        raise ValueError("no substantive reviewed material changed")
    return {"changed_old": len(affected_old), "changed_new": len(affected_new)}


def prepare(previous_path, previous, binding, scope, approval_path, timeout, *, for_send=True, sent_at=None):
    import review_paths
    if binding.get("disputes"):
        raise ValueError("disputes只用于带有效--previous的整改复核")
    prior_scope = review_paths.validate_scope(previous["pack"]["path"], previous["binding"])
    if prior_scope != scope:
        raise ValueError("version predecessor belongs to another project root, identity or authority directory")
    if review_paths.norm_path(Path(previous_path).parent) != scope["canonical"]:
        raise ValueError("version predecessor receipt must be in the authoritative reviews directory")
    if ((previous.get("report") or {}).get("decision") != "通过"
            or previous.get("review_counted") is not True or previous.get("error") is not None
            or "unattended" in previous):
        raise ValueError("version review requires a valid passed previous receipt")
    for key in ("review_id", "point", "model", "reasoning_effort_requested"):
        if binding.get(key) != previous["binding"].get(key):
            raise ValueError("version review changes the object, point or reviewer binding")
    if previous["binding"].get("review_subject") and binding.get("review_subject") != previous["binding"]["review_subject"]:
        raise ValueError("continuation must retain the original review_subject")
    review_task.validate_recipient(binding, previous["binding"])
    files = file_map(binding)
    old_raw = evidence.bound_file(previous_path, files)
    parent = {"path": os.path.realpath(previous_path), "sha256": evidence.sha(old_raw),
              "revision": revision(previous), "cycle": previous.get("cycle", 1)}
    approval = validate_authorization(approval_path, previous_path, previous, binding, scope,
                                      timeout, for_send=for_send, sent_at=sent_at)
    task = binding.get("task_approval")
    if task and approval["kind"] != "authorization_event":
        chain = review_task.approval_chain(task["path"], binding["files"])
        link = review_task.version_task_link(chain, task["task_id"])
        prior_task = previous["binding"].get("task_approval") or {}
        if link and prior_task.get("task_id") != task["task_id"]:
            review_task.validate_version_task_parent(link, parent)
    changes = validate_changes(binding, previous, previous_path, approval)
    return {"parent": parent, "authorization": approval, "changes": changes}
