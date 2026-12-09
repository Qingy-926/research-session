"""Inspect a conversation startup card locally; never authorize or execute it."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


RESOURCES = ("seconds", "model_calls", "gpu_seconds", "disk_bytes", "cost_minor")
ACTION_KINDS = {"inspect", "recompute", "candidate_patch", "test", "draft", "approved_task"}


def file_sha256(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key: " + key)
        result[key] = value
    return result


def load_json(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("startup file exceeds 64 KiB")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError("nonfinite JSON number")))
    return raw, data


def fields(value, names, label):
    if not isinstance(value, dict) or set(value) != set(names.split()):
        raise ValueError(label + " has missing or unknown fields")


def text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + " must be nonempty text")
    return value


def texts(value, label, *, empty=False):
    if not isinstance(value, list) or (not value and not empty):
        raise ValueError(label + " must be a text list")
    for item in value:
        text(item, label)
    if len(set(value)) != len(value):
        raise ValueError(label + " contains duplicates")
    return value


def integer(value, label, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(label + " must be an integer >= " + str(minimum))
    return value


def deadline(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value):
        raise ValueError("deadline must be an absolute UTC timestamp")
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def inspect_card_v1(card, now):
    fields(card, "schema project_root goal expires_at_utc context budgets prohibited stop_conditions recommended_option options", "card")
    if card["schema"] != "research-session/start-card/v1":
        raise ValueError("unknown startup card schema")
    text(card["goal"], "goal")
    expires = deadline(card["expires_at_utc"])
    if expires <= now:
        raise ValueError("startup card expired")
    root = Path(text(card["project_root"], "project_root"))
    if not root.is_absolute() or str(root).startswith(("\\\\", "//")) or not root.is_dir():
        raise ValueError("project_root must be an existing absolute local directory")
    root = root.resolve()
    if not isinstance(card["context"], list) or not card["context"]:
        raise ValueError("context must bind the current project README and relevant evidence")
    bound = set()
    for item in card["context"]:
        fields(item, "path sha256", "context item")
        path = Path(text(item["path"], "context path"))
        if not path.is_absolute() or not path.resolve().is_relative_to(root):
            raise ValueError("context path is outside project")
        path = local_path(path, root, regular=True)
        if path in bound or not re.fullmatch("[0-9a-f]{64}", str(item["sha256"])):
            raise ValueError("duplicate context or invalid context SHA")
        with path.open("rb") as stream:
            actual_sha = file_sha256(stream)
        if actual_sha != item["sha256"]:
            raise ValueError("context drift: " + str(path))
        bound.add(path)
    if (root / "README.md").resolve() not in bound:
        raise ValueError("current project README is not bound")
    budgets = card["budgets"]
    fields(budgets, "runtime_seconds closeout_seconds max_action_seconds model_calls gpu_seconds disk_bytes cost_minor currency cost_metered", "budgets")
    for key in ("runtime_seconds", "closeout_seconds", "max_action_seconds", "model_calls", "gpu_seconds", "disk_bytes", "cost_minor"):
        integer(budgets[key], key, minimum=1 if key.endswith("seconds") and key != "gpu_seconds" else 0)
    if not re.fullmatch(r"[A-Z]{3}", str(budgets["currency"])):
        raise ValueError("currency must be an explicit three-letter code")
    if budgets["closeout_seconds"] >= budgets["runtime_seconds"] or type(budgets["cost_metered"]) is not bool:
        raise ValueError("invalid closeout reserve or cost metering declaration")
    texts(card["prohibited"], "prohibited")
    texts(card["stop_conditions"], "stop_conditions")
    options = card["options"]
    if not isinstance(options, list) or not 1 <= len(options) <= 3:
        raise ValueError("provide one to three concrete options, not filler")
    checked, option_ids = [], set()
    for option in options:
        fields(option, "id deliverables reason write_scope new_permissions actions", "option")
        option_id = text(option["id"], "option id")
        if option_id in option_ids or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", option_id):
            raise ValueError("duplicate or invalid option id")
        option_ids.add(option_id)
        texts(option["deliverables"], "deliverables")
        text(option["reason"], "recommendation reason")
        texts(option["write_scope"], "write_scope", empty=True)
        texts(option["new_permissions"], "new_permissions", empty=True)
        if not isinstance(option["actions"], list) or not option["actions"]:
            raise ValueError("option has no fixed actions")
        totals = dict.fromkeys(RESOURCES, 0)
        blockers, action_ids, required_ids = [], [], set()
        for action in option["actions"]:
            fields(action, "id kind description context_paths phase requires condition estimate", "action")
            action_id = text(action["id"], "action id")
            if action_id in action_ids or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", action_id) or action["kind"] not in ACTION_KINDS:
                raise ValueError("duplicate/invalid action or unsupported action kind")
            text(action["description"], "concrete action description")
            for context_path in texts(action["context_paths"], "action context_paths"):
                if not Path(context_path).is_absolute() or Path(context_path).resolve() not in bound:
                    raise ValueError("action references an unbound context path")
            dependencies = texts(action["requires"], "requires", empty=True)
            if not set(dependencies) <= set(action_ids):
                raise ValueError("dependencies must name earlier fixed actions")
            if action["phase"] == "required":
                if action["condition"] is not None or not set(dependencies) <= required_ids:
                    raise ValueError("required actions cannot depend on optional branches")
                required_ids.add(action_id)
            elif action["phase"] == "extension":
                if not dependencies:
                    raise ValueError("extension requires a completed predecessor")
                text(action["condition"], "extension evidence condition")
            else:
                raise ValueError("unknown action phase")
            fields(action["estimate"], " ".join(RESOURCES), "estimate")
            action_seconds = action["estimate"]["seconds"]
            if action_seconds is not None and integer(action_seconds, "action seconds") > budgets["max_action_seconds"]:
                blockers.append("max_action_seconds")
            for resource in RESOURCES:
                value = action["estimate"][resource]
                if value is None:
                    blockers.append("unknown_" + resource)
                else:
                    totals[resource] += integer(value, resource)
            action_ids.append(action_id)
        if not required_ids:
            raise ValueError("option must include a required action")
        total_seconds = totals["seconds"] + budgets["closeout_seconds"]
        if total_seconds > min(budgets["runtime_seconds"], int((expires - now).total_seconds())):
            blockers.append("runtime_seconds")
        for resource in RESOURCES[1:]:
            if totals[resource] > budgets[resource]:
                blockers.append(resource)
        if totals["cost_minor"] and not budgets["cost_metered"]:
            blockers.append("unmetered_cost")
        checked.append({"id": option_id, "deliverables": option["deliverables"], "reason": option["reason"],
                        "write_scope": option["write_scope"], "new_permissions": option["new_permissions"],
                        "action_ids": action_ids, "estimate_totals": totals,
                        "estimated_seconds_including_closeout": total_seconds,
                        "fits_budget": not blockers, "blockers": sorted(set(blockers))})
    if card["recommended_option"] not in option_ids:
        raise ValueError("recommendation is not a declared option")
    return checked, expires


def local_path(path, root, *, must_exist=True, regular=False):
    path, root = Path(path), Path(root)
    if not path.is_absolute():
        path = root / path
    if ".." in path.parts or not path.is_relative_to(root):
        raise ValueError("path leaves the project root")
    for part in (path, *path.parents):
        if part == root:
            break
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ValueError("project path cannot contain a link or junction")
        if ":" in part.name:
            raise ValueError("project path cannot contain an alternate stream")
    if (must_exist or path.exists()) and (not path.is_file() if regular else not path.exists()):
        raise ValueError("project path is missing or of the wrong type")
    if regular and path.exists() and path.stat().st_nlink != 1:
        raise ValueError("project file cannot have multiple hard links")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card", required=True)
    parser.add_argument("--choice")
    parser.add_argument("--confirmation")
    args = parser.parse_args(argv)
    result = {"schema": "research-session/start-preview/v1", "state": "invalid_card",
              "selected_option": None, "confirmation_binding_matches": False,
              "authorization_verified": False, "execution_enabled": False, "gate_passed": False,
              "limitations": ["Card consistency, estimates and a matching local record do not authenticate human approval.",
                              "Cost metering is declared, not verified; no resource cap is enforced by this checker.",
                              "This command only checks a card; it does not execute actions."]}
    try:
        raw, card = load_json(args.card)
        now = datetime.now(timezone.utc)
        options, expires = inspect_card_v1(card, now)
        result.update(card_sha256=hashlib.sha256(raw).hexdigest(), options=options,
                      recommended_option=card["recommended_option"], state="awaiting_choice")
        if args.choice:
            selected = next((option for option in options if option["id"] == args.choice), None)
            if selected is None or not selected["fits_budget"]:
                raise ValueError("selected option is unknown or exceeds available budget")
            result.update(selected_option=args.choice, state="awaiting_confirmation")
        if args.confirmation:
            _, record = load_json(args.confirmation)
            fields(record, "schema card_sha256 option_id expires_at_utc revoked", "confirmation")
            if (not args.choice or record["schema"] != "research-session/start-selection/v1"
                    or record["card_sha256"] != result["card_sha256"] or record["option_id"] != args.choice
                    or type(record["revoked"]) is not bool or record["revoked"]
                    or not now < deadline(record["expires_at_utc"]) <= expires):
                raise ValueError("confirmation is stale, revoked, unselected or bound to another card/option")
            result.update(confirmation_binding_matches=True, state="preparation_complete")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        result.update(state="invalid_card", error=str(exc))
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["state"] == "preparation_complete" else 2


if __name__ == "__main__":
    sys.exit(main())
