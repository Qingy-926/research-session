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


def approval_chain(path, file_rows):
    files = {identity(row["path"]): row for row in file_rows}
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


def version_task_link(chain, task_id):
    return next((task["version_continuation"] for task, *_ in task_segment(chain)
                 if task["task_id"] == task_id and "version_continuation" in task), None)


def validate_version_task_parent(link, parent):
    if not review_evidence.same_file_proof(parent, link["receipt"]):
        raise ValueError("first request in a version task must use its authorized passed predecessor")


def claim_authority(path, binding, scope, entries, *, version_review=False):
    import review_ledger

    chain = approval_chain(path, binding["files"])
    data, current, _, _ = chain[identity(path)]
    task_start = timestamp(data["started_at"])
    ancestors = {row[1] for row in chain.values()} - {current}
    cancelled = {row.get("resolves") for row in entries
                 if row.get("resolution_type") in {"claim_cancelled_before_transport", "intent_confirmed_not_sent"}}
    version_link = version_task_link(chain, data["task_id"])
    version_branch = any("version_continuation" in row[0] for row in chain.values())
    started_version = False
    for row in entries:
        if row.get("project_id") != scope["project_id"]:
            continue
        same_task = row.get("task_id") == data["task_id"] and timestamp(row["task_started_at"]) == task_start
        if row.get("resolution_type") == "task_authorization_ended" and same_task:
            raise ValueError("task authorization has a registered terminal record")
        prior = row.get("task_approval_sha256")
        if row["kind"] == "send_intent" and same_task and prior in ancestors | {current} and row["entry_id"] not in cancelled:
            started_version = True
        if row["kind"] != "send_intent" or not prior or prior == current or row["entry_id"] in cancelled:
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
    active = {row["id"] for row in report["findings"] if row["kind"] == "blocking"}
    if report["decision"] == "未完成":
        active.update(f"checklist:{row['item']}" for row in report["checklist"]
                      if row["status"] == "存疑" and
                      (row.get("missing_evidence") or not row.get("finding_ids")))
    progress = binding.get("remediation_progress")
    if not isinstance(progress, list) or not progress:
        raise ValueError("task progress evidence is required before another review")
    old = {identity(row["path"]): row["sha256"] for row in previous["binding"]["files"]}
    excluded = set(chain)
    excluded.update(identity(data["approval_source"]["path"]) for data, *_ in chain.values())
    for task, *_ in chain.values():
        if "resumption" in task:
            excluded.update(identity(task["resumption"][key]["path"]) for key in ("receipt", "terminal"))
    findings = set()
    for row in progress:
        if not isinstance(row, dict) or row.get("finding_id") not in active:
            raise ValueError("task progress must address an active blocking ID")
        findings.add(row["finding_id"])
        path, verification = identity(row["path"]), identity(row["verification"])
        if verification not in {identity(p) for p in binding.get("verifications", [])}:
            raise ValueError("task progress verification must be declared in verifications")
        checked = review_evidence.validate_verification(verification, files)
        record = json.loads(review_evidence.bound_file(verification, files))
        excluded.update([verification, *[identity(r["path"]) for r in record["artifacts"]]])
        if (path in excluded or path.endswith(".review.json") or path not in files
                or old.get(path) == files[path]["sha256"]
                or path not in {identity(r["path"]) for r in record["inputs"]}
                or checked["exit_code"] != 0
                or timestamp(checked["started_at"]) < timestamp(previous["created_at"])):
            raise ValueError("task progress needs a changed controlled source and fresh successful verification")
        repeated = repeated_failure(history, previous, row["finding_id"])
        normalized = progress_source_digest(path)
        for prior in (*history, previous):
            prior_files = prior["binding"]["files"]
            if any(r["sha256"] == files[path]["sha256"] and (identity(r["path"]) == path or repeated)
                   for r in prior_files):
                raise ValueError("task progress repeats previously reviewed source bytes")
            if normalized in (prior["binding"].get("progress_source_digests") or {}).get(row["finding_id"], []):
                raise ValueError("task progress repeats previously reviewed material after normalization")
        if repeated and row.get("kind") not in {"new_evidence", "verified_fix", "counterevidence"}:
            raise ValueError("repeated remediation is paused; provide new_evidence, verified_fix or counterevidence")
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
