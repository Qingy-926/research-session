"""Validate task-bounded review continuation; records do not authenticate approval."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

import review_evidence

RECIPIENT_FIELDS = ("url", "provider", "api_key_env")


def recipient(route):
    return {key: route.get(key) for key in RECIPIENT_FIELDS}


def identity(path):
    return os.path.normcase(os.path.realpath(path))


def timestamp(value):
    value = value.replace("Z", "+00:00")
    result = dt.datetime.fromisoformat(re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", value))
    if result.tzinfo is None:
        raise ValueError("task timestamps require a timezone")
    return result


def within_window(when, effective, deadline):
    return (effective is None or effective <= when) and (deadline is None or when < deadline)


def request_count(entries, scope, start, *, separate_intents=()):
    import review_ledger

    project_rows = [row for row in entries if row.get("project_id") == scope["project_id"]]
    # A row already registered before task start cannot represent a new request.
    window = [row for row in project_rows if row.get("kind") in ("send_intent", "attempt", "receipt")
              and row.get("intent_id") not in separate_intents and timestamp(row["created_at"]) >= start]
    histories = {}

    def checked_history(row):
        key = (row["review_id"], row["point"])
        if key not in histories:
            summary = review_ledger.summarize(entries, scope["project_id"], *key, scope["canonical"])
            blocked = review_ledger.blocking_reason(summary)
            ordinary_pending = (blocked is not None and blocked[2].get("ledger_entries") == summary["unresolved_intents"]
                                and all(item.get("request_type") != "format_correction"
                                        for item in summary["unresolved_intents"]))
            if blocked is not None and not ordinary_pending and blocked[0] != "replacement_pending":
                raise ValueError("task has unresolved send history: " + blocked[1])
            histories[key] = {entry["entry_id"] for entry in summary["group"]}
        return histories[key]

    cancelled = {row.get("resolves") for row in project_rows
                 if row.get("resolution_type") == "claim_cancelled_before_transport"}
    intents = {row["intent_id"]: row for row in window
               if row["kind"] == "send_intent" and row["entry_id"] not in cancelled}
    for row in window:
        if row["kind"] == "send_intent":
            continue
        if row["entry_id"] not in checked_history(row):
            continue
        key = row.get("intent_id") or row.get("receipt_sha256") or row["attempt_sha256"]
        if key in intents:
            continue
        record_path = row.get("receipt") or row.get("attempt")
        # The actual request may predate a scan that registered it during the task.
        try:
            with open(record_path, "rb") as handle:
                raw = handle.read()
            if review_evidence.sha(raw) != (row.get("receipt_sha256") or row.get("attempt_sha256")):
                raise ValueError("history payload no longer matches the ledger")
            when = timestamp(json.loads(raw)["created_at"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError("cannot determine request time for ledger entry " + row["entry_id"]) from exc
        if when >= start:
            intents[key] = row
    used = 0
    for intent_id, intent in intents.items():
        group = checked_history(intent)
        attempts = {row["attempt_sha256"] for row in project_rows
                    if row.get("kind") == "attempt" and row["entry_id"] in group
                    and (row.get("intent_id") or row.get("attempt_sha256")) == intent_id
                    and row.get("attempt_sha256")}
        has_receipt = any(row["kind"] == "receipt" and row["entry_id"] in group
                          and (row.get("intent_id") or row.get("receipt_sha256")) == intent_id
                          for row in project_rows)
        # A valid-response receipt is one HTTP in addition to preceding failed
        # attempts. Explicit legacy truncation retries share their original intent.
        used += max(1, len(attempts) + has_receipt)
    return used


def approval_record(path, files, expected=None):
    raw = review_evidence.bound_file(path, files, expected)
    data = json.loads(raw)
    if isinstance(data, dict) and data.get("schema") == V2_SCHEMA:
        normalized, digest = approval_record_v2(path, files, expected)
        return normalized, digest, None, None
    if (not isinstance(data, dict) or data.get("schema") != "research-session/review-task/v1"
            or data.get("mode") not in ("autonomous", "unattended")
            or not isinstance(data.get("task_id"), str) or not data["task_id"].strip()
            or data.get("revoked") is not False):
        raise ValueError("task approval is invalid or revoked")
    source = data["approval_source"]
    if "recipient" in data:
        recipient_scope = data["recipient"]
        if (not isinstance(recipient_scope, dict) or set(recipient_scope) != set(RECIPIENT_FIELDS)
                or any(not isinstance(recipient_scope[key], str) or not recipient_scope[key]
                       for key in ("url", "provider"))
                or recipient_scope["api_key_env"] is not None
                and (not isinstance(recipient_scope["api_key_env"], str) or not recipient_scope["api_key_env"])):
            raise ValueError("task recipient must bind URL, provider and credential environment variable name")
    if "allow_version_rechecks" in data and type(data["allow_version_rechecks"]) is not bool:
        raise ValueError("allow_version_rechecks must be a boolean in the initial task approval")
    if identity(source["path"]) == identity(path):
        raise ValueError("task approval source must be a separate user decision record")
    if not review_evidence.bound_file(source["path"], files, source["sha256"]).strip():
        raise ValueError("task approval source is empty")
    legacy_counts = {"max_requests", "reserved_requests"} & data.keys()
    if legacy_counts and legacy_counts != {"max_requests", "reserved_requests"}:
        raise ValueError("legacy request budget requires both count fields")
    for key in ({"closeout_seconds"} & data.keys()) | legacy_counts:
        if type(data.get(key)) is not int or data[key] < 0:
            raise ValueError("task budget requires nonnegative integers")
    start = timestamp(data["started_at"])
    deadline = timestamp(data["deadline"]) if "deadline" in data else None
    if "continuation" in data:
        link = data["continuation"]
        effective = timestamp(link["effective_at"]) if "effective_at" in link else None
        if deadline is not None and effective is None:
            raise ValueError("dated task continuation requires an effective time")
    else:
        effective = start
    if (effective is not None and effective < start
            or deadline is not None and effective >= deadline):
        raise ValueError("task time budget is invalid")
    if legacy_counts and data["max_requests"] <= data["reserved_requests"]:
        raise ValueError("legacy task request budget is invalid")
    if "resumption" in data and ("continuation" in data or data["mode"] != "autonomous"):
        raise ValueError("resumption requires a new autonomous task, never a continuation")
    if "version_continuation" in data and (
            {"continuation", "resumption", "max_requests", "reserved_requests"} & data.keys()
            or data["mode"] != "autonomous"):
        raise ValueError("version_continuation requires a new autonomous task without legacy request limits")
    return data, review_evidence.sha(raw), effective, deadline


V2_SCHEMA = "research-session/task-approval/v2"
REVOCATION_SCHEMA = "research-session/authorization-revocation/v1"
EVENTS_DIR = "authorization-events"
V2_KEYS = {"schema", "task_id", "approver", "scope", "revoked", "supersedes", "replacement_of"}
V2_SCOPE_KEYS = {"project_id", "review_ids", "points", "materials", "recipient"}


class InactiveAuthorization(ValueError):
    def __init__(self, state):
        self.state = state
        super().__init__("task authorization is " + state)


def approval_version(data):
    if not isinstance(data, dict):
        raise ValueError("task approval must be a JSON object")
    if data.get("schema") == V2_SCHEMA:
        return 2
    if data.get("schema") == "research-session/review-task/v1":
        return 1
    raise ValueError("unknown task approval schema")


def _file_index(files):
    if isinstance(files, dict):
        return files
    return {identity(row["path"]): row for row in files}


def _bound_record(value, index, label, *, allow_empty=False, historical=False):
    if (not isinstance(value, dict) or set(value) != {"path", "sha256"}
            or not isinstance(value["path"], str) or not value["path"]
            or not isinstance(value["sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", value["sha256"])):
        raise ValueError(label + " must bind a path and lowercase SHA256")
    if (not historical and not review_evidence.bound_file(value["path"], index, value["sha256"]).strip()
            and not allow_empty):
        raise ValueError(label + " is empty")
    return value


def approval_record_v2(path, files, expected=None, *, historical=False):
    index = _file_index(files)
    raw = review_evidence.bound_file(path, index, expected)
    data = _validate_v2_data(json.loads(raw), path, index, historical=historical)
    return data, review_evidence.sha(raw)


def _validate_v2_data(data, path, index, *, historical=False):
    if (not isinstance(data, dict) or set(data) - V2_KEYS
            or not {"schema", "task_id", "approver", "scope", "revoked"} <= set(data)
            or data.get("schema") != V2_SCHEMA):
        raise ValueError("task approval v2 has unsupported or missing fields")
    if not isinstance(data["task_id"], str) or not data["task_id"].strip():
        raise ValueError("task approval v2 needs a task_id")
    _bound_record(data["approver"], index, "approver")
    if identity(data["approver"]["path"]) == identity(path):
        raise ValueError("approver must be a separate user decision record")
    scope = data["scope"]
    if (not isinstance(scope, dict) or set(scope) - V2_SCOPE_KEYS
            or not {"project_id", "review_ids", "points", "materials"} <= set(scope)):
        raise ValueError("task approval v2 scope is invalid")
    if not isinstance(scope["project_id"], str) or not scope["project_id"].strip():
        raise ValueError("task approval v2 needs a project_id")
    if (not isinstance(scope["review_ids"], list) or not scope["review_ids"]
            or any(not isinstance(item, str) or not item for item in scope["review_ids"])):
        raise ValueError("task approval v2 needs review_ids")
    if (not isinstance(scope["points"], list) or not scope["points"]
            or any(type(item) is not int or item not in (1, 2, 3) for item in scope["points"])):
        raise ValueError("task approval v2 points are invalid")
    if not isinstance(scope["materials"], list) or not scope["materials"]:
        raise ValueError("task approval v2 needs materials")
    for row in scope["materials"]:
        _bound_record(row, index, "material", allow_empty=True, historical=historical)
    if "recipient" in scope:
        route = scope["recipient"]
        if (not isinstance(route, dict) or set(route) != set(RECIPIENT_FIELDS)
                or not isinstance(route["url"], str) or not route["url"].startswith(("http://", "https://"))
                or not isinstance(route["provider"], str) or not route["provider"]
                or route["api_key_env"] is not None
                and (not isinstance(route["api_key_env"], str) or not route["api_key_env"])):
            raise ValueError("task approval v2 recipient is invalid")
    if data["revoked"] is not False:
        raise ValueError("task approval v2 is revoked")
    if data.get("supersedes") is not None:
        prior = _event_pin(data["supersedes"], "supersedes")
        if identity(prior["path"]) == identity(path):
            raise ValueError("approval cannot supersede itself")
        _bound_record(prior, index, "supersedes")
    replacement = data.get("replacement_of")
    if replacement is not None:
        if (not isinstance(replacement, dict)
                or set(replacement) != {"intent_id", "review_id", "point"}
                or not isinstance(replacement["intent_id"], str) or not replacement["intent_id"]
                or not isinstance(replacement["review_id"], str) or not replacement["review_id"]
                or type(replacement["point"]) is not int or replacement["point"] not in (1, 2, 3)):
            raise ValueError("task approval v2 replacement_of is invalid")
    normalized = dict(data)
    normalized.update(mode="authorized", project_id=scope["project_id"],
                      review_ids=list(scope["review_ids"]), points=list(scope["points"]),
                      approval_source=data["approver"], started_at="1970-01-01T00:00:00+00:00")
    if "recipient" in scope:
        normalized["recipient"] = scope["recipient"]
    return normalized


def _event_pin(record, label):
    return _bound_record(record, {}, label, historical=True)


def _read_event_pin(record, label):
    pin = _event_pin(record, label)
    raw = review_evidence.bound_file(pin["path"], _file_index([pin]))
    if not raw.strip():
        raise ValueError(label + " is empty")
    return raw


def _approval_source(data):
    source = data["approver" if approval_version(data) == 2 else "approval_source"]
    return _event_pin(source, "approval decision")


def _validate_event_chain(path, data, project_id):
    seen = set()
    while approval_version(data) == 2:
        key = identity(path)
        seen.add(key)
        source = _approval_source(data)
        prior = data.get("supersedes")
        records = [source]
        if prior is not None:
            records.append(_event_pin(prior, "supersedes"))
            prior_key = identity(prior["path"])
            if prior_key != key and prior_key in seen:
                raise ValueError("cyclic task authorization")
        checked = _validate_v2_data(data, path, _file_index(records), historical=True)
        if checked["project_id"] != project_id:
            raise ValueError("superseding authorization belongs to another project")
        if prior is None:
            return
        path = prior["path"]
        data = json.loads(_read_event_pin(prior, "supersedes"))
    legacy, *_ = approval_record(path, _file_index([prior, _approval_source(data)]))
    if legacy["project_id"] != project_id:
        raise ValueError("superseded authorization belongs to another project")


def _validate_revocation(data, path):
    required = {"schema", "approval", "approver", "revoked_at"}
    if (not required <= data.keys() or data.keys() - required - {"reason"}
            or not isinstance(data.get("reason", ""), str)):
        raise ValueError("invalid revocation record")
    approval, decision = data["approval"], data["approver"]
    original = json.loads(_read_event_pin(approval, "revocation approval"))
    _read_event_pin(decision, "revocation approver")
    source = _approval_source(original)
    if (any(identity(decision["path"]) == identity(other) for other in (path, approval["path"], source["path"]))
            or decision["sha256"] == source["sha256"]):
        raise ValueError("revocation needs a separate, nonempty user decision")
    value = data["revoked_at"]
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d(?:\.\d+)?(?:[Zz]|[+-]\d\d:\d\d)", value):
        raise ValueError("revoked_at must be a date-time with a timezone")
    timestamp(value.upper())
    return original


def _published_events(directory):
    try:
        candidates = sorted(directory.iterdir())
    except FileNotFoundError:
        if directory.is_symlink():
            raise
        return
    for candidate in candidates:
        # The publisher atomically exposes the JSON after writing its temporary file.
        if candidate.name.startswith(".review-pack-") and candidate.suffix == ".pending":
            continue
        try:
            raw = candidate.read_bytes()
        except OSError as exc:
            raise ValueError("unreadable authorization event: " + str(candidate)) from exc
        if candidate.suffix.lower() != ".json":
            raise ValueError("invalid authorization event: " + str(candidate))
        yield identity(candidate), raw


def authorization_state(path, files, *, project_root=None, historical=False):
    index = _file_index(files)
    target = identity(path)
    raw = review_evidence.bound_file(path, index)
    current = json.loads(raw)
    version = approval_version(current)
    if historical:
        return "historical"
    revoked = version == 1 and current.get("revoked") is True
    proof = {"path": target, "sha256": review_evidence.sha(raw)}
    current_project = current["scope"]["project_id"] if version == 2 else current["project_id"]
    if version == 2:
        _validate_event_chain(target, current, current_project)
    parent = Path(target).parent
    # Append events outside the input manifest so an old manifest cannot hide them.
    directory = (Path(project_root) / EVENTS_DIR if project_root is not None else
                 parent if parent.name == EVENTS_DIR else parent / EVENTS_DIR)
    published = dict(_published_events(directory))
    records = published.copy()
    for row in index.values():
        key = identity(row["path"])
        if key == target or key in records or Path(key).suffix.lower() != ".json":
            continue
        try:
            records[key] = review_evidence.bound_file(row["path"], index)
        except (ValueError, FileNotFoundError):
            continue
    superseded = False
    for key, raw in records.items():
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeError):
            if key in published:
                raise ValueError("unreadable authorization event: " + key)
            continue
        schema = data.get("schema") if isinstance(data, dict) else None
        try:
            if schema == REVOCATION_SCHEMA:
                original = _validate_revocation(data, key)
                if key in published:
                    project = original["scope"]["project_id"] if approval_version(original) == 2 else original["project_id"]
                    if project != current_project:
                        raise ValueError("revoked authorization belongs to another project")
                revoked |= review_evidence.same_file_proof(data["approval"], proof)
            elif schema == V2_SCHEMA:
                matches = review_evidence.same_file_proof(data.get("supersedes"), proof)
                if key in published or matches:
                    _validate_event_chain(key, data, current_project)
                superseded |= matches
            elif key in published:
                raise ValueError("unknown authorization event schema")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise ValueError(f"invalid authorization event {key}: {exc}") from exc
    if revoked:
        return "revoked"
    return "superseded" if superseded else "active"


def migrate_v1_approval(path, files):
    index = _file_index(files)
    raw = review_evidence.bound_file(path, index)
    data = json.loads(raw)
    if approval_version(data) != 1:
        raise ValueError("migration needs a v1 task approval")
    data, *_ = approval_record(path, index)
    excluded = {identity(path), identity(data["approval_source"]["path"])}
    materials = {identity(row["path"]): row for row in index.values()
                 if identity(row["path"]) not in excluded}
    scope = {"project_id": data["project_id"], "review_ids": list(data["review_ids"]),
             "points": list(data["points"]), "materials": list(materials.values())}
    if "recipient" in data:
        scope["recipient"] = data["recipient"]
    return {"schema": V2_SCHEMA, "task_id": data["task_id"], "approver": data["approval_source"],
            "scope": scope, "revoked": False,
            "supersedes": {"path": os.path.abspath(path), "sha256": review_evidence.sha(raw)},
            "replacement_of": None}


def resumption_previous(data, files, effective):
    link = data["resumption"]
    if not isinstance(link, dict) or set(link) != {"previous", "receipt", "terminal", "ended_at"}:
        raise ValueError("resumption needs the previous task, final receipt and terminal evidence")
    previous = link["previous"]
    old, _, _, _ = approval_record(previous["path"], files, previous["sha256"])
    receipt = json.loads(review_evidence.bound_file(
        link["receipt"]["path"], files, link["receipt"]["sha256"]))
    terminal = json.loads(review_evidence.bound_file(
        link["terminal"]["path"], files, link["terminal"]["sha256"]))
    info = receipt["binding"].get("task_approval")
    ended = timestamp(link["ended_at"])
    if (data["task_id"] == old["task_id"]
            or any(data.get(key) != old.get(key) for key in ("project_id", "review_ids", "points"))
            or not isinstance(info, dict)
            or not review_evidence.same_file_proof(info, previous)
            or info.get("task_id") != old["task_id"] or info.get("mode") != old["mode"]
            or receipt.get("review_counted") is not True or receipt.get("error") is not None
            or (receipt.get("report") or {}).get("decision") not in ("待整改", "不通过", "未完成")
            or receipt["binding"].get("review_id") not in data["review_ids"]
            or receipt["binding"].get("point") not in data["points"]
            or terminal.get("task_id") != old["task_id"]
            or terminal.get("terminal_for_current_user_authorization") is not True
            or not isinstance(terminal.get("status"), str) or not terminal["status"].strip()
            or not review_evidence.same_file_proof((terminal.get("review") or {}).get("receipt"), link["receipt"])
            or timestamp(terminal["observed_at"]) != ended
            or not timestamp(receipt["created_at"]) <= ended < effective
            or not timestamp(old["started_at"]) < effective):
        raise ValueError("resumption task, final adverse receipt or terminal binding is invalid")
    return previous


def version_task_previous(data, files, effective):
    link = data["version_continuation"]
    if not isinstance(link, dict) or set(link) != {"previous", "receipt"}:
        raise ValueError("version_continuation must bind the previous task and passed receipt")
    previous = link["previous"]
    old, _, _, _ = approval_record(previous["path"], files, previous["sha256"])
    receipt = json.loads(review_evidence.bound_file(link["receipt"]["path"], files, link["receipt"]["sha256"]))
    binding = receipt["binding"]
    task = binding.get("task_approval")
    if (data["task_id"] == old["task_id"] or data["project_id"] != old["project_id"]
            or data["review_ids"] != [binding["review_id"]] or data["points"] != [binding["point"]]
            or binding["review_id"] not in old["review_ids"] or binding["point"] not in old["points"]
            or not isinstance(task, dict) or not review_evidence.same_file_proof(task, previous)
            or task["task_id"] != old["task_id"] or task["mode"] != old["mode"]
            or receipt.get("review_counted") is not True or receipt.get("error") is not None
            or (receipt.get("report") or {}).get("decision") != "通过" or "unattended" in receipt
            or not timestamp(old["started_at"]) <= timestamp(receipt["created_at"]) < effective):
        raise ValueError("version_continuation must use the latest passed receipt's bound task and a new decision")
    return previous


def task_segment(chain):
    """Count legacy requests only inside the task that carries that limit."""
    for row in chain.values():
        yield row
        if "version_continuation" in row[0]:
            break


def approval_chain(path, file_rows, *, historical=False):
    files = {identity(row["path"]): row for row in file_rows}
    if historical and approval_version(json.loads(review_evidence.bound_file(path, files))) == 2:
        data, sha = approval_record_v2(path, files, historical=True)
        first = data, sha, None, None
    else:
        first = approval_record(path, files)
    if approval_version(first[0]) == 2:
        chain, current, record = {}, path, first
        while True:
            key = identity(current)
            if key in chain:
                raise ValueError("cyclic task authorization")
            chain[key] = record
            data = record[0]
            prior = data.get("supersedes")
            if prior is None:
                return chain
            current = prior["path"]
            raw = review_evidence.bound_file(current, files, prior["sha256"])
            if approval_version(json.loads(raw)) == 1:
                legacy = approval_chain(current, file_rows)
                if legacy[identity(current)][0]["project_id"] != first[0]["project_id"]:
                    raise ValueError("superseded authorization belongs to another project")
                return {**chain, **legacy}
            data, sha = approval_record_v2(current, files, prior["sha256"], historical=True)
            if data["project_id"] != first[0]["project_id"]:
                raise ValueError("superseded authorization belongs to another project")
            record = (data, sha, None, None)
    chain, sources, source_hashes = {}, set(), set()
    expected, successor, segment = None, None, {}
    while True:
        key = identity(path)
        if key in chain or key in sources:
            raise ValueError("cyclic task approval or reused approval artifact")
        data, sha, effective, deadline = approval_record(path, files, expected)
        source = identity(data["approval_source"]["path"])
        source_sha = data["approval_source"]["sha256"]
        if source in chain or source in sources or source_sha in source_hashes:
            raise ValueError("continuation needs a distinct user approval source")
        sources.add(source)
        source_hashes.add(source_sha)
        if successor is not None:
            newer, cutoff, new_deadline = successor
            resumed = "resumption" in newer
            version_continued = "version_continuation" in newer
            mutable = {"approval_source", "deadline", "continuation", "resumption", "recipient",
                       "version_continuation"}
            if new_deadline is None:
                mutable.add("closeout_seconds")
            if resumed:
                mutable |= {"resumption", "task_id", "started_at", "mode", "closeout_seconds",
                            "allow_version_rechecks"}
            relaxable = {"max_requests", "reserved_requests"}
            core = {k: v for k, v in data.items() if k not in mutable | relaxable}
            newer_core = {k: v for k, v in newer.items() if k not in mutable | relaxable}
            if (not version_continued and (core != newer_core
                    or (effective is not None and cutoff is not None and effective >= cutoff)
                    or (not resumed and deadline is not None and new_deadline is not None
                        and deadline >= new_deadline))):
                raise ValueError("continuation must preserve task scope and start")
            if "recipient" in data and "recipient" not in newer:
                raise ValueError("continuation cannot drop the approved recipient")
            for field in relaxable:
                if field in newer and field in data and newer[field] != data[field]:
                    raise ValueError("continuation cannot change the request budget")
            window_end = min((end for end in (deadline, cutoff) if end is not None), default=None)
        else:
            window_end = deadline
        chain[key] = (data, sha, effective, window_end)
        segment[key] = data
        if "version_continuation" in data:
            if any("max_requests" in item for item in segment.values()):
                raise ValueError("version tasks cannot introduce legacy request limits")
            previous = version_task_previous(data, files, effective)
            segment = {}
        elif "resumption" in data:
            previous = resumption_previous(data, files, effective)
        elif "continuation" in data:
            previous = data["continuation"]["previous"]
        else:
            budgets = {(item["max_requests"], item["reserved_requests"])
                       for item in segment.values() if "max_requests" in item}
            if len(budgets) > 1 or (budgets and "max_requests" not in data):
                raise ValueError("continuation cannot change the request budget")
            return chain
        successor = data, effective, deadline
        path, expected = previous["path"], previous["sha256"]


def validate_receipt(receipt, chain):
    info = receipt["binding"].get("task_approval")
    if info is None:
        return
    match = chain.get(identity(info["path"]))
    if match is None:
        raise ValueError("task approval changed without a bound continuation")
    data, sha, _, _ = match
    if (info["sha256"] != sha or info["task_id"] != data["task_id"]
            or info["mode"] != data["mode"]):
        raise ValueError("historical receipt differs from its bound task approval")


def replacement_authority(path, files, old_approval, intent, review_id, point):
    chain = approval_chain(path, files)
    current = chain[identity(path)][0]
    original = chain.get(identity(old_approval["path"]))
    replacement = {"intent_id": intent, "review_id": review_id, "point": point}
    if (current.get("replacement_of") != replacement or original is None
            or not review_evidence.same_file_proof(current.get("supersedes"), old_approval)
            or old_approval["sha256"] != original[1]
            or identity(current["approval_source"]["path"]) == identity(original[0]["approval_source"]["path"])
            or current["approval_source"]["sha256"] == original[0]["approval_source"]["sha256"]):
        raise ValueError("replacement needs a new authorization event bound to this unknown request")
    return current


def version_task_link(chain, task_id):
    return next((task["version_continuation"] for task, *_ in task_segment(chain)
                 if task["task_id"] == task_id and "version_continuation" in task), None)


def validate_version_task_parent(link, parent):
    if not review_evidence.same_file_proof(parent, link["receipt"]):
        raise ValueError("first request in a version task must use its authorized passed predecessor")


def claim_authority(path, binding, scope, entries, *, version_review=False, replaces_unknown=None):
    import review_ledger

    chain = approval_chain(path, binding["files"])
    data, current, _, _ = chain[identity(path)]
    v2 = approval_version(data) == 2
    if v2 and data.get("replacement_of") is not None:
        if data["replacement_of"]["intent_id"] != replaces_unknown:
            raise ValueError("replacement authorization requires --replace-unknown for its bound request")
    task_start = timestamp(data["started_at"])
    ancestors = {row[1] for row in chain.values()} - {current}
    cancelled = {row.get("resolves") for row in entries
                 if row.get("resolution_type") in {"claim_cancelled_before_transport", "intent_confirmed_not_sent"}}
    version_link = None if v2 else version_task_link(chain, data["task_id"])
    version_branch = any("version_continuation" in row[0] for row in chain.values())
    started_version = False
    for row in entries:
        if row.get("project_id") != scope["project_id"]:
            continue
        same_task = row.get("task_id") == data["task_id"] and timestamp(row["task_started_at"]) == task_start
        if not v2 and row.get("resolution_type") == "task_authorization_ended" and same_task:
            raise ValueError("task authorization has a registered terminal record")
        prior = row.get("task_approval_sha256")
        if row["kind"] == "send_intent" and same_task and prior in ancestors | {current} and row["entry_id"] not in cancelled:
            started_version = True
        if (row["kind"] != "send_intent" or not prior or prior == current or row["entry_id"] in cancelled
                or (v2 and row["entry_id"] == replaces_unknown)):
            continue
        prior_ancestors = set(row.get("task_ancestors", ()))
        same_object = row["review_id"] == binding["review_id"] and row["point"] == binding["point"]
        if ((same_object or same_task or not (version_branch or row.get("task_version_branch"))) and
                (current in prior_ancestors
                 or prior not in ancestors and (same_task or prior_ancestors.intersection(ancestors)))):
            raise ValueError("task approval is stale or conflicts with a claimed continuation")
        if prior in ancestors:
            summary = review_ledger.summarize(
                entries, scope["project_id"], row["review_id"], row["point"], scope["canonical"])
            if any(pending["entry_id"] == row["entry_id"] for pending in summary["unresolved_intents"]):
                raise ValueError("previous task approval still has an unreconciled request")
    if version_link and not started_version:
        validate_version_task_parent(version_link, binding["version"]["parent"] if version_review else None)
    authority = {"task_approval_sha256": current, "task_ancestors": sorted(ancestors),
                 "task_id": data["task_id"], "task_started_at": data["started_at"]}
    if version_branch:
        authority["task_version_branch"] = True
    return authority


def register_stop(terminal_path, approval_path, home, audit):
    import review_ledger as ledger

    terminal_raw = audit.open_bytes(terminal_path)
    terminal = json.loads(terminal_raw)
    link = terminal["review"]["receipt"]
    receipt_raw = audit.open_bytes(link["path"])
    bound = json.loads(receipt_raw)
    binding = bound["binding"]
    files = {identity(row["path"]): row for row in binding["files"]}
    approval = binding["task_approval"]
    if identity(approval["path"]) != identity(approval_path):
        raise ValueError("task stop requires the approval of the final receipt")
    task, approval_sha, _, _ = approval_record(approval_path, files, approval["sha256"])
    if approval_version(task) == 2:
        raise ValueError("end v2 authorization with review_task.py revoke or a superseding event")
    _, items = audit.load_checklist(binding["point"], audit.REFERENCE_MD)
    receipt = audit.load_receipt(link["path"], len(items), raw=receipt_raw)
    observed = timestamp(terminal["observed_at"])
    received = timestamp(receipt["created_at"])
    if (review_evidence.sha(receipt_raw) != link["sha256"] or receipt["review_counted"] is not True
            or approval["task_id"] != task["task_id"] or approval["mode"] != task["mode"]
            or terminal["task_id"] != task["task_id"]
            or terminal.get("terminal_for_current_user_authorization") is not True
            or not isinstance(terminal["status"], str) or not terminal["status"].strip()
            or not received <= observed <= dt.datetime.now(dt.timezone.utc)):
        raise ValueError("task terminal record does not match the final counted receipt and approval")
    scope = ledger.validate_scope(receipt["pack"]["path"], binding)
    if scope["project_id"] != task["project_id"]:
        raise ValueError("task terminal record belongs to another project")
    ledger.check_authoritative_ledger(home, scope)
    with ledger.refreshed_history(home, scope) as entries:
        group = ledger.summarize(entries, scope["project_id"], binding["review_id"], binding["point"],
                                 scope["canonical"])["canonical_receipts"]
        latest = max(group, key=lambda row: (row.get("revision", 1), row["round"], row["created_at"]), default=None)
        if (latest is None or latest["receipt_sha256"] != link["sha256"]
                or audit.open_bytes(link["path"]) != receipt_raw or audit.open_bytes(terminal_path) != terminal_raw):
            raise ValueError("task terminal record needs the latest canonical receipt and stable evidence")
        value = ledger._base("resolution", scope, binding["review_id"], binding["point"],
            resolution_type="task_authorization_ended", task_id=task["task_id"], task_started_at=task["started_at"],
            task_approval_sha256=approval_sha, receipt_sha256=link["sha256"],
            evidence_source=os.path.abspath(terminal_path), evidence_sha256=review_evidence.sha(terminal_raw))
        ledger._append_locked(home, ledger.ledger_path(home), [value])
    return task["task_id"]


def validate(path, binding, scope, timeout, entries=None, *, for_send=True, sent_at=None):
    chain = approval_chain(path, binding["files"])
    data, sha, effective, deadline = chain[identity(path)]
    if (data.get("project_id") != scope["project_id"]
            or not isinstance(data.get("review_ids"), list)
            or binding["review_id"] not in data["review_ids"]
            or not isinstance(data.get("points"), list)
            or any(type(p) is not int or p not in (1, 2, 3) for p in data["points"])
            or binding["point"] not in data["points"]):
        raise ValueError("task approval does not cover this project/object/point")
    route = binding.get("route", {})
    if "recipient" in data and route.get("url") and recipient(route) != data["recipient"]:
        raise ValueError("review recipient is outside the current task approval")
    if for_send:
        state = authorization_state(path, binding["files"], project_root=scope.get("project_root"))
        if state != "active":
            raise InactiveAuthorization(state)
    if approval_version(data) == 2:
        approved = {identity(row["path"]): row["sha256"] for row in data["scope"]["materials"]}
        authority = set(chain)
        authority.update(identity(event["approval_source"]["path"]) for event, *_ in chain.values())
        for row in binding["files"]:
            if identity(row["path"]) not in authority and approved.get(identity(row["path"])) != row["sha256"]:
                raise ValueError("unapproved input: " + row["path"])
        if entries is not None:
            import review_ledger

            for review_id in data["review_ids"]:
                for point in data["points"]:
                    summary = review_ledger.summarize(entries, scope["project_id"], review_id,
                                                      point, scope["canonical"])
                    if any(row.get("request_type") == "format_correction"
                           for row in summary["unresolved_intents"]):
                        raise ValueError("task has an unreconciled format correction")
        return {"path": os.path.realpath(path), "sha256": sha,
                "task_id": data["task_id"], "mode": data["mode"]}
    now = sent_at if sent_at is not None else dt.datetime.now(dt.timezone.utc)
    if (not within_window(now, effective, deadline)
            or (for_send and deadline is not None
                and (deadline - now).total_seconds() < timeout + data.get("closeout_seconds", 0))):
        raise ValueError("task time budget exhausted or insufficient closeout time")
    if entries is not None:
        segment = list(task_segment(chain))
        start = min(timestamp(item["started_at"]) for item, *_ in segment)
        segment_hashes = {row[1] for row in segment}
        # A separately approved version consumes only the authorization for its object.
        separate_intents = {row["intent_id"] for row in entries if row["kind"] == "send_intent"
                            and row.get("project_id") == scope["project_id"]
                            and (row["review_id"], row["point"]) != (binding["review_id"], binding["point"])
                            and row.get("task_version_branch") and row["task_approval_sha256"] not in segment_hashes
                            and segment_hashes.intersection(row.get("task_ancestors", ()))}
        capped = next((item for item, *_ in segment if "max_requests" in item), None)
        if capped is not None:
            used = request_count(entries, scope, start, separate_intents=separate_intents)
            if used + capped["reserved_requests"] >= capped["max_requests"]:
                raise ValueError("task request budget exhausted")
        import review_ledger

        for review_id in data["review_ids"]:
            for point in data["points"]:
                summary = review_ledger.summarize(entries, scope["project_id"], review_id,
                                                  point, scope["canonical"])
                if any(row.get("request_type") == "format_correction" and row.get("intent_id") not in separate_intents
                       for row in summary["unresolved_intents"]):
                    raise ValueError("task has an unreconciled format correction")
                for row in summary["canonical_receipts"]:
                    if row.get("intent_id") in separate_intents or timestamp(row["created_at"]) < start:
                        continue
                    with open(row["receipt"], "rb") as handle:
                        receipt_raw = handle.read()
                    if review_evidence.sha(receipt_raw) != row["receipt_sha256"]:
                        raise ValueError("task receipt no longer matches the ledger")
                    receipt = json.loads(receipt_raw)
                    if timestamp(receipt["created_at"]) >= start:
                        validate_receipt(receipt, chain)
    return {"path": os.path.realpath(path), "sha256": sha,
            "task_id": data["task_id"], "mode": data["mode"]}


def progress_history(summary, cycle, revision):
    history = []
    for row in summary["canonical_receipts"]:
        if ((row.get("cycle", 1), row.get("revision", 1)) > (cycle, revision)
                or row.get("cycle", 1) == cycle and row.get("revision", 1) != revision
                or row["round"] == 0):
            continue
        with open(row["receipt"], "rb") as handle:
            raw = handle.read()
        if review_evidence.sha(raw) != row["receipt_sha256"]:
            raise ValueError("remediation history no longer matches the ledger")
        history.append(json.loads(raw))
    return history


def _progress_verifications(binding, files):
    """Index all declared runs first: no later output may masquerade as an earlier source."""
    records = {}
    outputs = {identity(path) for path in binding.get("verifications", [])}
    for path in sorted(outputs):
        record, log = review_evidence.verification_record(path, files)
        outputs.update(identity(row["path"]) for row in record["artifacts"])
        records[path] = (record, {identity(row["path"]) for row in record["inputs"]},
                         {line.strip() for line in log.splitlines()})
    return records, outputs


def _check_progress_log(row, log_id, lines, owners, *, require_quote):
    # A legacy row without a quote claims the whole log, not one particular line.
    claims = owners.setdefault(log_id, {})
    finding = row["finding_id"]
    result = None
    if require_quote or "assertion" in row or "result" in row:
        assertion, result = row.get("assertion"), row.get("result")
        if not all(isinstance(value, str) and value.strip() for value in (assertion, result)):
            raise ValueError("task progress requires both assertion and result")
        result = result.strip()
        if result not in lines:
            raise ValueError("task progress result must quote an actual verification log line")
    if ((result is None and any(owner != finding for owner in claims.values()))
            or claims.get(None, finding) != finding):
        raise ValueError("verification shared by findings needs distinct assertion and log results for each")
    if claims.setdefault(result, finding) != finding:
        raise ValueError("one verification log line cannot be used as progress for different findings")


def validate_progress(binding, previous, history=()):
    report = previous.get("report")
    if not isinstance(report, dict) or report.get("decision") == "通过":
        raise ValueError("task progress requires a valid adverse baseline, never an unknown response")
    approval = binding.get("task_approval")
    chain = approval_chain(approval["path"], binding["files"]) if approval else {}
    if approval:
        validate_receipt(previous, chain)
    elif previous["binding"].get("task_approval"):
        raise ValueError("continuation requires the original task approval or its successor")
    files = {identity(row["path"]): row for row in binding["files"]}
    previous_task = previous["binding"].get("task_approval")
    for task, *_ in chain.values():
        link = task.get("resumption")
        if link and previous_task and identity(link["previous"]["path"]) == identity(previous_task["path"]):
            original = json.loads(review_evidence.bound_file(
                link["receipt"]["path"], files, link["receipt"]["sha256"]))
            if any(previous.get(key) != value for key, value in original.items()):
                raise ValueError("resumption must use the terminal record's exact final receipt")
    blockers = {row["id"] for row in report["findings"] if row["kind"] == "blocking"}
    active = blockers.copy()
    if report["decision"] == "未完成":
        active.update(f"checklist:{row['item']}" for row in report["checklist"]
                      if row["status"] == "存疑" and
                      (row.get("missing_evidence") or not row.get("finding_ids")))
    progress = binding.get("remediation_progress")
    if not isinstance(progress, list) or not progress:
        raise ValueError("task progress evidence is required before another review")
    prior_hashes = set()
    prior_progress = {}
    for receipt in (*history, previous):
        prior = receipt["binding"]
        prior_hashes.update(row["sha256"] for row in prior["files"])
        for finding, digests in prior.get("progress_source_digests", {}).items():
            prior_progress.setdefault(finding, set()).update(digests)
    excluded = set(chain)
    excluded.update(identity(data["approval_source"]["path"]) for data, *_ in chain.values())
    for task, *_ in chain.values():
        if "resumption" in task:
            excluded.update(identity(task["resumption"][key]["path"]) for key in ("receipt", "terminal"))
    findings = set()
    verification_records, outputs = _progress_verifications(binding, files)
    excluded.update(outputs)
    if "review_evidence_context" in binding:
        excluded.add(identity(binding["review_evidence_context"]["path"]))
    evidence_owners = {}
    for row in progress:
        if not isinstance(row, dict) or row.get("finding_id") not in active:
            raise ValueError("task progress must address an active blocking ID")
        findings.add(row["finding_id"])
        path, verification = identity(row["path"]), identity(row["verification"])
        if verification not in verification_records:
            raise ValueError("task progress verification must be declared in verifications")
        record, sources, lines = verification_records[verification]
        _check_progress_log(row, identity(record["log"]), lines, evidence_owners,
                            require_quote="review_evidence_context" in binding)
        if (path in excluded or path.lower().endswith(".review.json") or path not in files
                or path not in sources
                or record["exit_code"] != 0
                or timestamp(record["started_at"]) < timestamp(previous["created_at"])):
            raise ValueError("task progress needs a changed controlled source and fresh successful verification")
        repeated = repeated_failure(history, previous, row["finding_id"])
        digest = files[path]["sha256"]
        if digest in prior_hashes:
            raise ValueError("task progress repeats previously reviewed source bytes")
        if progress_source_digest(path) in prior_progress.get(row["finding_id"], ()):
            raise ValueError("task progress repeats previously reviewed material after normalization")
        if repeated and row.get("kind") not in {"new_evidence", "verified_fix", "counterevidence"}:
            raise ValueError("repeated remediation is paused; provide new_evidence, verified_fix or counterevidence")
    missing = blockers - findings
    if missing:
        raise ValueError("finish local verification before another review; missing progress for: "
                         + ", ".join(sorted(missing)))
    return findings


def progress_source_digest(path):
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return review_evidence.sha(raw)
    try:
        value = json.loads(text)
    except ValueError:
        canonical = "".join(text.split())
    else:
        canonical = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return review_evidence.sha(canonical.encode("utf-8"))


def progress_source_digests(binding):
    result = {}
    if not isinstance(binding.get("remediation_progress"), list):
        return result
    files = {identity(row["path"]) for row in binding["files"]}
    for row in binding["remediation_progress"]:
        if not isinstance(row, dict) or not all(isinstance(row.get(key), str) and row[key]
                                               for key in ("path", "verification", "finding_id")):
            raise ValueError("remediation progress requires finding_id, path and verification")
        if identity(row["path"]) not in files:
            raise ValueError("remediation progress source is not bound")
        result.setdefault(row["finding_id"], []).append(progress_source_digest(row["path"]))
    return result


def repeated_failure(history, previous, finding):
    def outcome(item):
        report = item.get("report") or {}
        addressed = item["binding"].get("remediation_progress", [])
        if not any(row["finding_id"] == finding for row in addressed):
            return None
        if finding.startswith("checklist:"):
            return any(f"checklist:{row['item']}" == finding and row["status"] == "存疑"
                       for row in report.get("checklist", []))
        return any(row["id"] == finding and row["status"] == "未解决"
                   for row in report.get("closed_findings", []))

    order = lambda item: (item.get("cycle", 1), item["round"])
    recent = sorted((item for item in history if order(item) < order(previous)), key=order, reverse=True)
    outcomes = [state for item in (previous, *recent) if (state := outcome(item)) is not None]
    return outcomes[:2] == [True, True]


def main(argv=None):
    import argparse
    from audit_dispatch import load_inputs
    from review_ledger import project_identity, project_root_for_path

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
    issue.add_argument("--supersedes", type=Path)
    issue.add_argument("--replace-unknown", metavar="INTENT_ENTRY_ID")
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
        return {"path": str(path.resolve()), "sha256": review_evidence.sha(path.read_bytes())}

    def event_output(path):
        if os.path.lexists(path):
            raise FileExistsError("authorization event output already exists: " + str(path))
        output = path.resolve()
        if output.parent.name != EVENTS_DIR or output.suffix != ".json":
            raise ValueError("write the authorization JSON under the project's authorization-events directory")
        root = project_root_for_path(str(output))
        if root is None or output.parent.parent != Path(root):
            raise ValueError("the output directory must sit inside one project root")
        return output, root

    def publish(output, data):
        raw = (json.dumps(data, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = review_evidence.publish_pack(output, raw)
        print(json.dumps({"ok": True, "path": str(output), "sha256": review_evidence.sha(raw),
                          **({"temporary_alias": temporary} if temporary else {})}))

    try:
        if args.command == "issue":
            output, root = event_output(args.output)
            if project_identity(root) != args.project_id:
                raise ValueError("the output directory and project_id must bind the same project")
            approver = pin(args.approver)
            if not args.approver.read_bytes().strip() or output == args.approver.resolve():
                raise ValueError("a separate, nonempty user decision record is required")
            inputs = load_inputs(str(args.inputs))
            prior = pin(args.supersedes) if args.supersedes else None
            excluded = {identity(approver["path"])}
            if prior:
                index = _file_index(inputs["files"])
                index[identity(prior["path"])] = prior
                chain = approval_chain(prior["path"], list(index.values()), historical=True)
                predecessor = chain[identity(prior["path"])][0]
                if predecessor["project_id"] != args.project_id:
                    raise ValueError("superseded authorization belongs to another project")
                source = predecessor["approval_source"]
                if identity(approver["path"]) == identity(source["path"]) or approver["sha256"] == source["sha256"]:
                    raise ValueError("supersession needs a distinct user decision")
                excluded.update(chain)
                excluded.update(identity(record[0]["approval_source"]["path"]) for record in chain.values())
            scope = {"project_id": args.project_id, "review_ids": [inputs["review_id"]],
                     "points": sorted(set(args.point)),
                     "materials": [row for row in inputs["files"] if identity(row["path"]) not in excluded]}
            if args.recipient:
                scope["recipient"] = json.loads(args.recipient.read_bytes())
            elif args.provider_config:
                from review_transport import responses_route

                scope["recipient"] = recipient(responses_route(args, None))
            replacement = None
            if args.replace_unknown:
                if not prior or len(scope["points"]) != 1:
                    raise ValueError("a replacement needs --supersedes and exactly one point")
                replacement = {"intent_id": args.replace_unknown, "review_id": inputs["review_id"],
                               "point": scope["points"][0]}
            data = {"schema": V2_SCHEMA, "task_id": args.task_id, "approver": approver,
                    "scope": scope, "revoked": False, "supersedes": prior, "replacement_of": replacement}
            index = _file_index([*inputs["files"], approver, *([prior] if prior else [])])
            _validate_v2_data(data, str(output), index)
            publish(output, data)
        elif args.command == "migrate":
            output, root = event_output(args.output)
            inputs = load_inputs(str(args.inputs))
            index = _file_index(inputs["files"])
            approval = pin(args.approval)
            legacy = json.loads(review_evidence.bound_file(approval["path"], index, approval["sha256"]))
            if approval_version(legacy) != 1:
                raise ValueError("migration needs a v1 task approval")
            data = migrate_v1_approval(str(args.approval), index)
            if inputs["review_id"] not in data["scope"]["review_ids"]:
                raise ValueError("migration inputs must cover an approved review_id")
            if project_identity(root) != data["scope"]["project_id"]:
                raise ValueError("the output directory and project_id must bind the same project")
            approval_chain(approval["path"], list(index.values()), historical=True)
            state = authorization_state(approval["path"], index, project_root=root)
            if state != "active":
                raise InactiveAuthorization(state)
            _validate_v2_data(data, str(output), index)
            publish(output, data)
        else:
            output, root = event_output(args.output)
            approved_root = project_root_for_path(str(args.approval))
            if approved_root is None or Path(approved_root) != Path(root):
                raise ValueError("revocation must sit in the approved project's authorization-events directory")
            data = {"schema": REVOCATION_SCHEMA, "approval": pin(args.approval),
                    "approver": pin(args.approver),
                    "revoked_at": dt.datetime.now(dt.timezone.utc).isoformat()}
            if args.reason:
                data["reason"] = args.reason
            original = _validate_revocation(data, str(output))
            project = original["scope"]["project_id"] if approval_version(original) == 2 else original["project_id"]
            if project_identity(root) != project:
                raise ValueError("revocation must bind the approved project's identity")
            publish(output, data)
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
