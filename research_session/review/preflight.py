"""Local inspection without a provider or writes."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from research_session import __version__
from research_session.core.fs import sha256_bytes
from research_session.core.jsonio import emit_json, read_json_snapshot

from . import continuity as review_continuity
from . import ledger as review_ledger
from . import plan
from . import reader as review_receipt
from . import rules as review_rules


def runtime_context() -> dict:
    root = Path(__file__).resolve().parents[2]
    for module in (plan, review_ledger, review_rules, review_receipt):
        if not module.__file__ or Path(module.__file__).resolve().parent != root / "research_session" / "review":
            raise ValueError("review modules are not from the loaded skill directory")
    text = (root / "references/entry/research-session.md").read_text(encoding="utf-8")
    version = re.search(r"版本 v([0-9]+(?:\.[0-9]+){1,2})", text)
    if version is None:
        raise ValueError("loaded skill version is missing")
    manifests = {}
    for host in (".codex-plugin", ".claude-plugin"):
        package_path = root / host / "plugin.json"
        if package_path.is_file():
            manifests[host] = json.loads(package_path.read_bytes()).get("version")
    if len(set(manifests.values())) > 1:
        raise ValueError("loaded plugin package manifests disagree on version")
    package_version = next(iter(manifests.values())) if manifests else None
    if version.group(1) != __version__ or (manifests and package_version != __version__):
        raise ValueError("loaded plugin package and skill versions do not match")
    rules = review_rules.rules_binding(review_rules.REFERENCE_MD)
    script = root / "research_session/audit_dispatch.py"
    entry = Path(__file__).resolve()
    return {"skill_root": str(root / "skills/research-session"), "skill_version": version.group(1),
            "package_version": package_version,
            "dispatch_path": str(script), "dispatch_sha256": sha256_bytes(script.read_bytes()),
            "preflight_path": str(entry), "preflight_sha256": sha256_bytes(entry.read_bytes()), **rules}


def _send_state(scope, review_id, point):
    entries = review_ledger.read_entries()
    summary = review_ledger.summarize(entries, scope["project_id"], review_id, point, scope["canonical"])
    pending = summary["unresolved_intents"]
    return {"state": "unresolved_send" if pending else "not_observed",
            "ledger_entries": pending,
            "limitations": "Ledger evidence only; no provider was contacted."}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", required=True)
    parser.add_argument("--point", required=True, type=int, choices=(1, 2, 3))
    parser.add_argument("--inputs", required=True)
    receipt_mode = parser.add_mutually_exclusive_group()
    receipt_mode.add_argument("--receipt", help="Inspect the receipt for its original pack")
    receipt_mode.add_argument("--previous", help="Inspect a new version pack against a passed predecessor")
    parser.add_argument("--model")
    parser.add_argument("--task-approval")
    parser.add_argument("--version-approval")
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args(argv)

    historical_path = args.previous or args.receipt
    result: dict = {"schema": "research-session/local-preflight/v1", "local_only": True,
                    "ready": False, "review_completed": False, "gate_passed": False,
                    "receipt_current": False, "inspection_complete": False,
                    "blocked_steps": ["register", "finalize", "automatic_rerun"],
                    "limitations": ["No provider or review gate is established.",
                                    "This inspection does not grant send, registration or finalization permission."]}
    receipt = None
    scope = None
    try:
        result["runtime"] = runtime_context()
    except (ValueError, OSError, KeyError, TypeError) as exc:
        result["error"] = str(exc)
    try:
        if historical_path:
            raw = Path(historical_path).read_bytes()
            receipt = review_receipt.inspect_receipt(historical_path, raw=raw)["receipt"]
            result["receipt_decision"] = (receipt.get("report") or {}).get("decision", "未完成")
        inputs_raw, candidate = read_json_snapshot(args.inputs)
        args.expected_inputs_sha256 = sha256_bytes(inputs_raw)
        rows = [{**row, "path": str((Path(args.inputs).parent / row["path"]).resolve())}
                for row in candidate["files"]]
        result["files"] = review_continuity.compare_file_bindings(
            rows, (receipt or {}).get("binding", {}).get("files", []),
            renames=candidate.get("renames", []))
        scope = review_ledger.validate_scope(args.pack, {"files": rows})
        args.reference = review_rules.REFERENCE_MD
        args.transport = "responses"
        args.local_only = True
        model = args.model or (receipt or {}).get("binding", {}).get("model") or plan.POINT_MODEL[args.point]
        args.version_review = bool(args.previous)
        if args.previous and receipt is not None and Path(args.pack).resolve() == Path(receipt["pack"]["path"]).resolve():
            raise ValueError("version review requires a separate candidate pack")
        raw = Path(args.pack).read_bytes()
        if args.receipt and receipt is not None:
            if sha256_bytes(raw) != receipt["pack"]["after_sha256"]:
                raise ValueError("receipt does not match this package")
            raw = raw[:receipt["pack"]["before_bytes"]]
        binding = plan.make_binding(args, model, sha256_bytes(raw), for_send=False)
        result["binding"] = binding
        if receipt is not None and not args.previous:
            result["receipt_current"] = review_rules.same_review_binding(binding, receipt["binding"])
        result["authorization"] = binding.get("task_approval", {"state": "not_supplied"})
        result["send_state"] = _send_state(scope, binding["review_id"], args.point)
        result["ready"] = ("runtime" in result and result["files"]["state"] != "not_checked")
        result["inspection_complete"] = "runtime" in result
    except (ValueError, OSError, KeyError, TypeError) as exc:
        result["error"] = str(exc)
        if args.previous:
            result["version_candidate"] = {"state": "invalid", "error": str(exc)}
    blocked = []
    if "runtime" not in result:
        blocked.append("runtime")
    if result.get("files", {}).get("state") in {"incomplete", "invalid", "not_checked"}:
        blocked.append("files")
    result["blocked_conditions"] = blocked
    try:
        from research_session import domains

        from . import paths as review_paths
        root = review_paths.project_root_for_path(args.pack)
        profile = review_paths.project_profile(root) if root else None
        if profile is not None:
            selected = domains.for_profile(profile, project_root=root)
            result["domain"] = {
                "name": profile.get("domain"),
                "state": "loaded" if selected is not None else "no_domain",
                "source": selected.source if selected is not None else None,
                "review": str(selected.review_path) if selected is not None else None,
            }
    except (ValueError, OSError) as exc:
        result["domain"] = {"state": "invalid", "error": str(exc)}
    emit_json(result, ensure_ascii=True, sort_keys=True)
    return 0 if result["ready"] else 2


if __name__ == "__main__":
    sys.exit(main())
