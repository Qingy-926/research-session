"""Local inspection without a provider or writes. Only recheck_progress reads ledger history."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_evidence
import review_evidence_context
import review_ledger
import review_plan as plan
import review_continuity
import review_rules
import review_receipt
import review_version
from review_continuity import (
    compare_file_bindings, derive_next_action, inspect_authorization, inspect_consumer,
    inspect_send_state,
)

def runtime_context() -> dict:
    root = Path(__file__).resolve().parents[1]
    for module in (plan, review_evidence, review_ledger, review_rules, review_receipt):
        if Path(module.__file__).resolve().parent != root / "scripts":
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
    if manifests and package_version != version.group(1):
        raise ValueError("loaded plugin package and skill versions do not match")
    rules = review_rules.rules_binding(review_rules.REFERENCE_MD)
    script = root / "scripts/audit_dispatch.py"
    return {"skill_root": str(root / "skills/research-session"), "skill_version": version.group(1),
            "package_version": package_version,
            "dispatch_path": str(script), "dispatch_sha256": hashlib.sha256(script.read_bytes()).hexdigest(),
            "preflight_path": str(Path(__file__).resolve()),
            "preflight_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), **rules}


def recheck_progress(project: Path, baseline: dict, receipt: dict, preview: dict) -> bool:
    """Revalidate a saved remediation preview locally. Never dispatch or publish a prompt."""
    ledger = review_ledger
    saved, paths, history = preview["binding"], preview["continuation_inputs"], preview["ledger"]
    if (preview.get("dry_run") is not True or preview.get("stage") != "dry_run"
            or preview.get("schema_validated") is not True or not saved.get("remediation_progress")
            or not baseline.get("task_approval") or preview.get("authorization_state") != "active"
            or history["coverage_complete"] is not True or history["coverage_review_complete"] is not True
            or type(paths["timeout"]) is not int or paths["timeout"] <= 0):
        return False
    canonical = Path(ledger.canonical_reviews(str(project)))
    pack, previous, inputs = (Path(paths[key]) for key in ("pack", "previous", "inputs"))
    if (any(not p.is_absolute() or ledger.norm_path(str(p.resolve(strict=True).parent)) != ledger.norm_path(canonical)
            or p.is_symlink() for p in (pack, previous))
            or not inputs.is_absolute()
            or not Path(inputs.resolve(strict=True)).is_relative_to(Path(project).resolve())
            or ledger.norm_path(str(pack)) == ledger.norm_path(str(previous))
            or Path(str(pack) + ".review.json").exists()
            or ledger.is_offline_fixture_path(str(pack))):
        return False
    raw = previous.read_bytes()
    old = review_receipt.inspect_receipt(str(previous), raw=raw)["receipt"]
    if (not old.get("report") or old.get("review_counted") is not True or old.get("error")
            or hashlib.sha256(raw).hexdigest() != receipt["sha256"]
            or ledger.norm_path(str(previous)) != ledger.norm_path(old["pack"]["path"] + ".review.json")
            or not review_rules.same_review_binding(baseline, old["binding"], action="local_preflight")
            or receipt.get("review_policy") != review_receipt.receipt_context(old).get("review_policy")
            or receipt["decision"] != old["report"]["decision"] or "unattended" in old):
        return False
    action = review_continuity.receipt_action(old)["disposition"]
    if (action != receipt["continuation"]["disposition"] or action not in {"task_revise", "incomplete_stop"}
            or action == "incomplete_stop" and receipt.get("review_policy") != "unified"):
        return False
    args = argparse.Namespace(
        pack=str(pack), previous=str(previous), inputs=str(inputs), expected_inputs_sha256=paths["inputs_sha256"],
        point=baseline["point"], review_id=baseline["review_id"], task_approval=saved["task_approval"]["path"],
        consumer_check=saved.get("consumer_check", {}).get("path"), timeout=paths["timeout"],
        reference=review_rules.REFERENCE_MD, local_only=True, dry_run=True, version_review=False,
        corrected_previous=None, recover_previous_format=False, replace_unknown=None, ledger_dir=None)
    if not args.expected_inputs_sha256 or inspect_send_state(args.pack, args.review_id, args.point)["state"] != "not_observed":
        return False
    original = pack.read_bytes()
    title, items = review_rules.load_checklist(args.point, args.reference)
    material = plan.ReviewPack(original, original.decode("utf-8"), review_receipt.sha256_hex(original), title, items)
    current = plan.make_binding(args, baseline["model"], material.digest)
    # Offline inspection can retain a previously established recipient, never select a new route.
    if "route" in old["binding"]:
        current["route"] = old["binding"]["route"]
    pin = {"path": args.previous, "sha256": receipt["sha256"]}
    if current != saved or not any(review_evidence.same_file_proof(pin, row) for row in current["files"]):
        return False
    scope = ledger.validate_scope(args.pack, current)
    if (ledger.norm_path(scope["project_root"]) != ledger.norm_path(str(project))
            or history["project_id"] != scope["project_id"]
            or ledger.norm_path(history["project_root"]) != ledger.norm_path(str(project))
            or ledger.norm_path(history["path"]) != ledger.norm_path(ledger.ledger_path())):
        return False
    entries, summary = ledger._preview_summary(None, scope, args.review_id, args.point)
    if not summary["coverage_complete"] or ledger.pack_reserved(entries, args.pack):
        return False
    review_evidence_context.validate_latest_predecessor(summary, args.review_id, pin, old)
    prior = plan.select_predecessor(args, scope, current, material)
    if prior.baseline != old:
        return False
    plan.validate_before_prompt(args, scope, current, prior, entries, summary)
    plan.validate_material(args, scope, current, material, old, entries)
    return True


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
    parser.add_argument("--consumer-check")
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args(argv)
    historical_path = args.previous or args.receipt
    result = {"schema": "research-session/local-preflight/v1", "local_only": True,
              "ready": False, "review_completed": False, "gate_passed": False,
              "receipt_current": False, "compatible_for_continuation": False, "inspection_complete": False,
              "current_route_verified": False, "route_validation": "not_checked",
              "blocked_steps": ["register", "finalize", "automatic_rerun"],
              "available_work": ["inspect_evidence_with_existing_authorization",
                                 "recompute_metrics_with_existing_authorization",
                                 "draft_with_explicit_uncertainty"],
              "limitations": ["No provider, current route, ledger coverage, authorization or review gate is established.",
                              "This inspection does not grant send, registration, finalization or rerun permission."]}
    dimensions = {"rules": {"state": "not_checked"}, "files": {"state": "not_checked"},
                  "receipt": {"state": "absent"}, "authorization": {"state": "not_checked"},
                  "consumer": inspect_consumer(args.consumer_check), "preparation": {"state": "not_checked"}}
    receipt = None
    try:
        result["runtime"] = runtime_context()
        dimensions["rules"] = {"state": "current", "current_sha256": result["runtime"]["rules_sha256"]}
    except (ValueError, OSError, KeyError, TypeError) as exc:
        result["error"] = str(exc)
        dimensions["rules"] = {"state": "unknown", "reason": str(exc)}
    try:
        if historical_path:
            receipt_raw = Path(historical_path).read_bytes()
            receipt = review_receipt.inspect_receipt(historical_path, raw=receipt_raw)["receipt"]
            context = review_receipt.receipt_context(receipt)
            dimensions["receipt"] = {
                "state": "valid", "decision": (receipt.get("report") or {}).get("decision", "未完成"),
                "round": receipt["round"], "revision": receipt.get("revision", 1),
                "point": receipt["binding"]["point"],
                "sha256": hashlib.sha256(receipt_raw).hexdigest(),
                "report_contract": context["report_contract"],
                "plugin_version": context["plugin_version"], "stage": context["stage"],
                "schema": receipt["schema"],
                **({"review_policy": "unified"} if context.get("review_policy") == "unified" else {}),
                "actionable_blockers": len(review_continuity.actionable_blockers(receipt.get("report") or {})),
            }
            if "runtime" in result:
                old_rules = receipt["binding"]["rules_sha256"]
                if old_rules != result["runtime"]["rules_sha256"]:
                    try:
                        action = "version_review" if args.previous else "local_preflight"
                        transition = review_rules.compatible_rules_transition(old_rules, result["runtime"], action=action)
                        dimensions["rules"] = {"state": "compatible", **transition}
                    except (ValueError, KeyError, TypeError) as exc:
                        dimensions["rules"] = {"state": "unknown", "previous_rules_sha256": old_rules,
                                               "reason": str(exc)}
    except (ValueError, OSError, KeyError, TypeError) as exc:
        dimensions["receipt"] = {"state": "invalid", "error": str(exc)}
    try:
        candidate = json.loads(Path(args.inputs).read_bytes())
        rows = [{**row, "path": str((Path(args.inputs).parent / row["path"]).resolve())}
                for row in candidate["files"]]
        dimensions["files"] = compare_file_bindings(rows, (receipt or {}).get("binding", {}).get("files", []),
                                                    renames=candidate.get("renames", []))
        if receipt:
            mismatches = [key for key, value in (("review_id", candidate["review_id"]), ("point", args.point))
                          if value != receipt["binding"].get(key)]
            if args.receipt and Path(args.pack).resolve() != Path(receipt["pack"]["path"]).resolve():
                mismatches.append("pack")
            if mismatches:
                dimensions["receipt"].update(state="foreign", identity_mismatches=mismatches,
                    reason="Receipt belongs to another identity: " + ", ".join(mismatches))
        if args.consumer_check and receipt:
            decision = (receipt.get("report") or {}).get("decision")
            next_version = bool(args.previous or (decision == "通过"
                                and dimensions["files"]["state"] == "changed"))
            # Remediation consumes the next round; a saved pass keeps its own target.
            target = {"receipt_schema": "research-session/review/v2" if next_version else receipt["schema"],
                      "revision": receipt.get("revision", 1) + int(next_version),
                       "round": 1 if next_version else receipt["round"] + int(decision != "通过")}
            dimensions["consumer"] = inspect_consumer(args.consumer_check, expected_target=target)
        root = review_ledger.project_root_for_path(args.pack)
        canonical = review_ledger.canonical_reviews(root) if root else None
        if canonical and review_ledger.norm_path(Path(args.pack).parent) != canonical:
            dimensions["preparation"] = {"state": "wrong_directory", "canonical": canonical,
                                        "reason": "Prepare the review package in " + canonical}
        scope = review_ledger.validate_scope(args.pack, {"files": rows})
        dimensions["preparation"] = {"state": "ready", "canonical": scope["canonical"]}
        dimensions["authorization"] = inspect_authorization(
            args.task_approval, {"files": rows, "review_id": candidate["review_id"], "point": args.point},
            scope, version_approval=args.version_approval, previous=receipt, previous_path=historical_path)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        dimensions["files"].update(error=str(exc))
        if dimensions["files"]["state"] == "not_checked":
            dimensions["files"]["state"] = "invalid"
        elif "scope" not in locals() and dimensions["preparation"]["state"] != "wrong_directory":
            dimensions["files"]["scope_error"] = str(exc)
    try:
        if "runtime" not in result:
            raise ValueError("loaded runtime integrity is unknown")
        args.reference = review_rules.REFERENCE_MD
        args.transport = "responses"
        args.local_only = True
        model = args.model or (receipt or {}).get("binding", {}).get("model") or plan.POINT_MODEL[args.point]
        _, items = review_rules.load_checklist(args.point, args.reference)
        if args.previous:
            if receipt is None or dimensions["receipt"]["state"] != "valid":
                raise ValueError(dimensions["receipt"].get("reason", "version predecessor could not be inspected"))
            if dimensions["rules"]["state"] not in {"current", "compatible"}:
                raise ValueError(dimensions["rules"]["reason"])
            authorization = dimensions["authorization"]
            if authorization["state"] in {"revoked", "superseded"}:
                raise ValueError(authorization["reason"])
            if Path(args.pack).resolve() == Path(receipt["pack"]["path"]).resolve():
                raise ValueError("version review requires a separate candidate pack")
            args.version_review = True
            original = Path(args.pack).read_bytes()
            binding = plan.make_binding(args, model, hashlib.sha256(original).hexdigest(), for_send=False)
            review_evidence.lint_pack(original, binding, pack_path=args.pack)
            result["binding"] = binding
            result["version_candidate"] = {"state": "valid", **binding["version"]}
        elif args.receipt:
            if receipt is None or dimensions["receipt"]["state"] == "foreign":
                raise ValueError(dimensions["receipt"].get("reason", "receipt could not be inspected"))
            if receipt.get("unattended"):
                raise ValueError("offline fixture receipts are not eligible for ordinary review continuity")
            if receipt["schema"] == review_version.V2_SCHEMA:
                args.previous = receipt["previous"]
                args.version_review = receipt["round"] == 1
                args.version_approval = receipt["binding"]["version"]["authorization"].get("path")
                args.consumer_check = args.consumer_check or receipt["binding"]["consumer_check"]["path"]
            sent_at = None
            if args.task_approval or args.version_approval:
                sent_at = review_evidence.receipt_send_time(receipt)
            binding = plan.make_binding(args, model, receipt["binding"]["pack_sha256"],
                                            for_send=False, sent_at=sent_at)
            if "route" in receipt["binding"]:
                route = receipt["binding"]["route"]
                legacy = (isinstance(route, dict)
                          and set(route) == {"transport", "url", "wire_model"}
                          and route["transport"] == "codex-plus")
                responses = (isinstance(route, dict)
                             and set(route) == {"transport", "url", "wire_model", "provider", "api_key_env"}
                             and route["transport"] == "responses"
                             and isinstance(route["provider"], str) and bool(route["provider"].strip())
                             and (route["api_key_env"] is None or
                                  isinstance(route["api_key_env"], str) and bool(route["api_key_env"])))
                if (not (legacy or responses)
                        or any(not isinstance(route[key], str) or not route[key].strip()
                               for key in ("url", "wire_model"))):
                    raise ValueError("invalid historical route binding")
                binding["route"] = dict(route)
                result["route_validation"] = "historical_binding_only"
            if Path(args.pack).resolve() != Path(receipt["pack"]["path"]).resolve():
                raise ValueError("local receipt check requires its original bound pack")
            result["receipt_decision"] = (receipt.get("report") or {}).get("decision", "未完成")
            result["binding"] = binding
            result["receipt_current"] = review_rules.same_review_binding(binding, receipt["binding"])
            if result["receipt_current"]:
                result["ready"] = True
            elif binding["rules_sha256"] != receipt["binding"]["rules_sha256"]:
                transition = review_rules.compatible_rules_transition(
                    receipt["binding"]["rules_sha256"], binding, action="local_preflight")
                result["rules_transition"] = transition
                result["compatible_for_continuation"] = review_rules.same_review_binding(
                    binding, receipt["binding"], action="local_preflight")
            if not result["receipt_current"]:
                result["error"] = "receipt is historical for this binding; no inherited approval or automatic resend"
        else:
            data = Path(args.pack).read_bytes()
            if not data.strip():
                raise ValueError("review pack is empty")
            result["binding"] = plan.make_binding(args, model, hashlib.sha256(data).hexdigest(), for_send=False)
            result["ready"] = True
    except (ValueError, OSError, KeyError, TypeError) as exc:
        result["error"] = str(exc)
        if args.previous:
            result["version_candidate"] = {"state": "invalid", "error": str(exc)}
    result["send_state"] = (inspect_send_state(args.pack, candidate["review_id"], args.point)
                            if "candidate" in locals() and isinstance(candidate, dict)
                            and isinstance(candidate.get("review_id"), str) else {"state": "not_checked"})
    diagnostic = derive_next_action(
        **dimensions, send_state=result["send_state"], validated_receipt=receipt,
        binding_verified=result["receipt_current"] or result["compatible_for_continuation"])
    result.update({key: value for key, value in diagnostic.items()
                   if key not in {"ready", "blocked_steps"}})
    result["blocked_conditions"] = diagnostic["blocked_steps"]
    if result.get("version_candidate", {}).get("state") == "invalid":
        result["blocked_conditions"].append("version_candidate")
        result["requirements"].append({"condition": "version_candidate", "reason": result["error"],
                                       "affected_actions": ["send"]})
    if "unreconciled_send" in result["blocked_conditions"]:
        result["ready"] = False
    result["inspection_complete"] = "runtime" in result and dimensions["files"]["state"] != "not_checked"
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ready"] else 2


if __name__ == "__main__":
    sys.exit(main())
