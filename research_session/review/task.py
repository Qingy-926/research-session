"""Review authorization records: scope, revocation and remediation evidence.

One record type is enough: a JSON event that names the project, review ids,
points and a separate user-decision file. Records declare a decision; they do
not authenticate identity and they carry no hidden budget or chain state.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
from pathlib import Path

from research_session.core.fs import sha256_file
from research_session.core.jsonio import emit_json

from . import evidence as review_evidence
from .evidence import TASK_V2_SCHEMA as V2_SCHEMA
from .evidence import approval_version
from .reader import identity

RECIPIENT_FIELDS = ("url", "provider", "api_key_env")
REVOCATION_SCHEMA = "research-session/authorization-revocation/v1"
EVENTS_DIR = "authorization-events"
V2_KEYS = {"schema", "task_id", "approver", "scope", "revoked", "supersedes", "replacement_of"}
V2_SCOPE_KEYS = {"project_id", "review_ids", "points", "materials", "recipient"}


class InactiveAuthorization(ValueError):
    def __init__(self, state):
        self.state = state
        super().__init__("task authorization is " + state)


def recipient(route):
    return {key: route.get(key) for key in RECIPIENT_FIELDS}


def _pin(value, label):
    if (not isinstance(value, dict) or set(value) != {"path", "sha256"}
            or not isinstance(value["path"], str) or not value["path"]
            or not isinstance(value["sha256"], str)
            or not re.fullmatch(r"[a-f0-9]{64}", value["sha256"])):
        raise ValueError(label + " must bind a path and lowercase SHA256")
    return value


def _read_pin(pin, index, label):
    raw = review_evidence.bound_file(pin["path"], index, pin["sha256"])
    if not raw.strip():
        raise ValueError(label + " is empty")
    return raw


def migrate_v1_approval(path, files):
    index = review_evidence.file_index(files)
    data = json.loads(review_evidence.bound_file(path, index))
    if (approval_version(data) != 1 or data.get("mode") not in ("autonomous", "unattended")
            or not isinstance(data.get("task_id"), str) or not data["task_id"].strip()
            or data.get("revoked") is not False
            or not isinstance(data.get("project_id"), str) or not data["project_id"].strip()
            or not isinstance(data.get("review_ids"), list) or not data["review_ids"]
            or not isinstance(data.get("points"), list) or not data["points"]):
        raise ValueError("task approval is invalid or revoked")
    source = _pin(data.get("approval_source"), "approval source")
    if identity(source["path"]) == identity(path):
        raise ValueError("task approval source must be a separate user decision record")
    _read_pin(source, index, "task approval source")
    scope = {key: data[key] for key in ("project_id", "review_ids", "points", "recipient") if key in data}
    return {"schema": V2_SCHEMA, "task_id": data["task_id"], "approver": source,
            "scope": scope, "revoked": False}


def approval_record_v2(path, files, expected=None, *, historical=False):
    index = review_evidence.file_index(files)
    raw = review_evidence.bound_file(path, index, expected)
    data = _validate_v2_data(json.loads(raw), path, index)
    return data, review_evidence.sha(raw)


def _validate_v2_data(data, path, index):
    if (not isinstance(data, dict) or set(data) - V2_KEYS
            or not {"schema", "task_id", "approver", "scope", "revoked"} <= set(data)
            or data.get("schema") != V2_SCHEMA):
        raise ValueError("task approval v2 has unsupported or missing fields")
    if not isinstance(data["task_id"], str) or not data["task_id"].strip():
        raise ValueError("task approval v2 needs a task_id")
    approver = _pin(data["approver"], "approver")
    if identity(approver["path"]) == identity(path):
        raise ValueError("approver must be a separate user decision record")
    _read_pin(approver, index, "approver")
    scope = data["scope"]
    if (not isinstance(scope, dict) or set(scope) - V2_SCOPE_KEYS
            or not {"project_id", "review_ids", "points"} <= set(scope)):
        raise ValueError("task approval v2 scope is invalid")
    if not isinstance(scope["project_id"], str) or not scope["project_id"].strip():
        raise ValueError("task approval v2 needs a project_id")
    if (not isinstance(scope["review_ids"], list) or not scope["review_ids"]
            or any(not isinstance(item, str) or not item for item in scope["review_ids"])):
        raise ValueError("task approval v2 needs review_ids")
    if (not isinstance(scope["points"], list) or not scope["points"]
            or any(type(item) is not int or item not in (1, 2, 3) for item in scope["points"])):
        raise ValueError("task approval v2 points are invalid")
    if "materials" in scope and (not isinstance(scope["materials"], list) or not scope["materials"]):
        raise ValueError("task approval materials must be a nonempty array")
    for row in scope.get("materials", []):
        _pin(row, "material")
    if "recipient" in scope and not isinstance(scope["recipient"], dict):
        raise ValueError("task approval v2 recipient is invalid")
    if data["revoked"] is not False:
        raise ValueError("task approval v2 is revoked")
    return data


def _published_events(directory):
    try:
        candidates = sorted(directory.iterdir())
    except FileNotFoundError:
        if directory.is_symlink():
            raise
        return
    for candidate in candidates:
        if candidate.name.startswith(".") or candidate.suffix.lower() != ".json":
            continue
        try:
            yield candidate, candidate.read_bytes()
        except OSError as exc:
            raise ValueError("unreadable authorization event: " + str(candidate)) from exc


def authorization_state(path, files, *, project_root=None, historical=False):
    index = review_evidence.file_index(files)
    target = identity(path)
    raw = review_evidence.bound_file(path, index)
    current = json.loads(raw)
    version = approval_version(current)
    if historical:
        return "historical"
    if version == 1 and current.get("revoked") is True:
        return "revoked"
    proof = {"path": target, "sha256": review_evidence.sha(raw)}
    parent = Path(target).parent
    directory = (Path(project_root) / EVENTS_DIR if project_root is not None else
                 parent if parent.name == EVENTS_DIR else parent / EVENTS_DIR)
    revoked = superseded = False
    for key, event_raw in _published_events(directory):
        try:
            data = json.loads(event_raw)
        except (ValueError, UnicodeError) as exc:
            raise ValueError("unreadable authorization event: " + str(key)) from exc
        if not isinstance(data, dict):
            raise ValueError("invalid authorization event: " + str(key))
        schema = data.get("schema")
        if schema == REVOCATION_SCHEMA:
            _pin(data.get("approval"), "revoked approval")
            decision = _pin(data.get("approver"), "revocation approver")
            if not Path(decision["path"]).read_bytes().strip():
                raise ValueError("revocation needs a nonempty user decision")
            revoked |= review_evidence.same_file_proof(data["approval"], proof)
        elif schema == V2_SCHEMA:
            superseded |= review_evidence.same_file_proof(data.get("supersedes"), proof)
        else:
            raise ValueError("unknown authorization event schema: " + str(key))
    if revoked:
        return "revoked"
    return "superseded" if superseded else "active"


def validate(path, binding, scope, timeout, entries=None, *, for_send=True, sent_at=None):
    data, sha = approval_record_v2(path, binding["files"])
    approved = data["scope"]
    if (approved["project_id"] != scope["project_id"]
            or binding["review_id"] not in approved["review_ids"]
            or type(binding["point"]) is not int
            or binding["point"] not in approved["points"]):
        raise ValueError("task approval does not cover this project/object/point")
    if for_send:
        if "recipient" in approved and approved["recipient"] != recipient(binding.get("route", {})):
            raise ValueError("task approval does not cover this recipient")
        state = authorization_state(path, binding["files"], project_root=scope.get("project_root"))
        if state != "active":
            raise InactiveAuthorization(state)
    return {"path": os.path.realpath(path), "sha256": sha,
            "task_id": data["task_id"], "mode": "authorized"}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Issue, migrate or revoke a review authorization.")
    sub = parser.add_subparsers(dest="command", required=True)
    issue = sub.add_parser("issue")
    issue.add_argument("--output", type=Path, required=True)
    issue.add_argument("--approver", type=Path, required=True)
    issue.add_argument("--inputs", type=Path, required=True)
    issue.add_argument("--project-id", required=True)
    issue.add_argument("--task-id", required=True)
    issue.add_argument("--point", type=int, choices=(1, 2, 3), action="append", required=True)
    route = issue.add_mutually_exclusive_group()
    route.add_argument("--recipient", type=Path, help="JSON recipient with url, provider and api_key_env")
    route.add_argument("--provider-config", help="reuse the dispatch provider configuration to bind the recipient")
    migrate = sub.add_parser("migrate")
    migrate.add_argument("--output", type=Path, required=True)
    migrate.add_argument("--approval", type=Path, required=True)
    migrate.add_argument("--inputs", type=Path, required=True)
    revoke = sub.add_parser("revoke")
    revoke.add_argument("--output", type=Path, required=True)
    revoke.add_argument("--approval", type=Path, required=True)
    revoke.add_argument("--approver", type=Path, required=True)
    revoke.add_argument("--reason")
    args = parser.parse_args(argv)

    def pin(path):
        return {"path": str(path.resolve()), "sha256": sha256_file(path)}

    def event_output(path):
        output = path.resolve()
        if os.path.lexists(output):
            raise FileExistsError("authorization event output already exists: " + str(output))
        if output.parent.name != EVENTS_DIR or output.suffix != ".json":
            raise ValueError("write the authorization JSON under the project's authorization-events directory")
        from .paths import project_root_for_path
        root = project_root_for_path(str(output))
        if root is None or output.parent.parent != Path(root):
            raise ValueError("the output directory must sit inside one project root")
        return output, root

    def publish(output, data):
        raw = (json.dumps(data, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = review_evidence.publish_pack(output, raw)
        emit_json({"ok": True, "path": str(output), "sha256": review_evidence.sha(raw),
                   **({"temporary_alias": temporary} if temporary else {})})

    try:
        from .inputs import load_inputs
        from .paths import project_identity
        output, root = event_output(args.output)
        if args.command == "revoke":
            from .paths import project_root_for_path
            approved = project_root_for_path(str(args.approval.resolve()))
            if approved is None or Path(approved) != Path(root):
                raise ValueError("revocation must sit in the approved project's authorization-events directory")
            data = {"schema": REVOCATION_SCHEMA, "approval": pin(args.approval),
                    "approver": pin(args.approver),
                    "revoked_at": dt.datetime.now(dt.timezone.utc).isoformat()}
            if args.reason:
                data["reason"] = args.reason
            publish(output, data)
            return 0
        inputs = load_inputs(str(args.inputs))
        index = review_evidence.file_index(inputs["files"])
        if args.command == "migrate":
            data = migrate_v1_approval(str(args.approval), index)
            scope = data["scope"]
        else:
            scope = {"project_id": args.project_id, "review_ids": [inputs["review_id"]], "points": sorted(set(args.point))}
            if args.recipient:
                scope["recipient"] = json.loads(args.recipient.read_bytes())
            elif args.provider_config:
                from .transport import responses_route
                scope["recipient"] = recipient(responses_route(args, None))
            approver = pin(args.approver)
            index.setdefault(identity(approver["path"]), approver)
            data = {"schema": V2_SCHEMA, "task_id": args.task_id, "approver": approver,
                    "scope": scope, "revoked": False}
        if project_identity(root) != scope["project_id"]:
            raise ValueError("the output directory and project_id must bind the same project")
        for row in inputs["files"]:
            try:
                value = json.loads(review_evidence.bound_file(row["path"], index))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if isinstance(value, dict) and value.get("schema") == "research-session/autonomous-plan/v2":
                scope.setdefault("materials", []).append(row)
        _validate_v2_data(data, str(output), index)
        publish(output, data)
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit_json({"ok": False, "error": str(exc)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
