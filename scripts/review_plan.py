"""Build and validate a review plan without sending requests or writing history."""
import argparse
import json
import os
import re
from typing import NamedTuple, cast

import review_ledger
import review_evidence
import review_evidence_context
import review_receipt
import review_task
import review_version
from review_baseline import _read_predecessor, cycle_of, derived_cycle_root, related_receipts
from review_inputs import dispatch_inputs
from review_receipt import load_receipt, open_bytes, review_contract, sha256_hex
from review_rules import build_prompt, compatible_rules_transition, load_checklist, rules_binding, same_review_binding
from review_transport import _configured_route, optional_responses_route


# 离线 dry-run/夹具占位；实际发送必须由显式 provider 配置给出模型。
POINT_MODEL = dict.fromkeys((1, 2, 3), "offline-unconfigured")


REVIEW_REASONING_EFFORT = "xhigh"


class ReviewPack(NamedTuple):
    original: bytes
    text: str
    digest: str
    title: str
    items: list


class Predecessor(NamedTuple):
    previous: dict | None = None
    baseline: dict | None = None
    recovery: dict | None = None
    transition: dict | None = None


def make_binding(args: argparse.Namespace, model: str, body_sha: str, *, for_send: bool = True, sent_at=None,
                 rules=rules_binding, optional_route=optional_responses_route):
    options = cast(dict[str, object], vars(args))
    inputs_path, pack_path, reference, point = (options[name] for name in ("inputs", "pack", "reference", "point"))
    if (not isinstance(inputs_path, str) or not isinstance(pack_path, str)
            or not isinstance(reference, str) or type(point) is not int):
        raise ValueError("复核绑定需要文本路径与整数复核点")
    inputs = dispatch_inputs(args)
    if point != 3 and inputs.get("first_review", {}).get("editable_reports"):
        raise ValueError("只有复核点3可以声明本地更正报告")
    if os.path.normcase(os.path.realpath(pack_path)) in {os.path.normcase(f["path"]) for f in inputs["files"]}:
        raise ValueError("输入清单不得包含将被追加意见的复核包自身")
    _, checks = load_checklist(point, reference)
    result = dict(inputs, point=point, model=model, reasoning_effort_requested=REVIEW_REASONING_EFFORT,
                  review_checklist_count=len(checks),
                  pack_sha256=body_sha, **rules(reference))
    project_root = review_ledger.project_root_for_path(pack_path)
    if project_root:
        marker = os.path.join(project_root, ".review-project.json")
        if os.path.isfile(marker):
            config = open_bytes(marker)
            if "reviews_dir" in json.loads(config):
                result["project_config"] = {"path": marker, "sha256": sha256_hex(config)}
    route = None
    if getattr(args, "finish_review", False):
        route = _configured_route(args, model)
    elif not getattr(args, "local_only", False):
        route = optional_route(args, model)
    if route is not None:
        result["route"] = route
    if getattr(args, "task_approval", None):
        scope = review_ledger.validate_scope(pack_path, result)
        result["task_approval"] = review_task.validate(
            args.task_approval, result, scope, args.timeout, for_send=for_send, sent_at=sent_at)
    previous_path = getattr(args, "previous", None)
    if previous_path:
        previous = load_receipt(previous_path, len(checks))
        if getattr(args, "version_review", False) or previous.get("schema") == review_version.V2_SCHEMA:
            target = {"receipt_schema": review_version.V2_SCHEMA,
                      "revision": review_version.revision(previous) + int(getattr(args, "version_review", False)),
                      "round": 1 if getattr(args, "version_review", False) else previous["round"] + 1}
            result["consumer_check"] = review_version.validate_consumer(
                getattr(args, "consumer_check", None), result, target)
        if getattr(args, "version_review", False):
            scope = review_ledger.validate_scope(pack_path, result)
            result["version"] = review_version.prepare(previous_path, previous, result, scope,
                getattr(args, "version_approval", None), args.timeout, for_send=for_send, sent_at=sent_at)
        elif previous.get("schema") == review_version.V2_SCHEMA:
            result["version"] = previous["binding"]["version"]
            review_evidence.bound_file(previous_path, review_version.file_map(result))
            parent_path = result["version"]["parent"]["path"]
            parent = load_receipt(parent_path, len(checks))
            review_version.validate_authorization(result["version"]["authorization"].get("path"),
                parent_path, parent, result, review_ledger.validate_scope(pack_path, result),
                args.timeout, for_send=for_send, historical_receipt=previous, sent_at=sent_at)
    if result.get("remediation_progress"):
        result["progress_source_digests"] = review_task.progress_source_digests(result)
    return result


def select_predecessor(args, scope, binding, pack, reuse=None):
    count = len(pack.items)
    related = related_receipts(args.pack, binding, count)
    if not args.previous:
        if re.search(r"(?m)^## 5\. 复核结论（[^\r\n]*自动填写）", pack.text):
            raise ValueError("已有审查意见但缺少有效回执；不得把旧包全文重新送审")
        if derived_cycle_root(binding["review_id"]):
            raise ValueError("不得再创建派生 review_id；使用历史回执作为原链的基线")
        if reuse:
            for path, record in related:
                reuse(args, scope, binding, pack, record, path)
        if related:
            raise ValueError("该 review_id/复核点已有审查记录；修改后须 --previous，不得改名重开主审")
        return Predecessor()

    previous, recovery = _read_predecessor(args, binding, count)
    baseline = None if args.version_review else previous
    if previous["schema"] == review_version.V2_SCHEMA and baseline:
        related = [(p, r) for p, r in related
                   if r.get("revision", 1) == previous["revision"] and cycle_of(r) == cycle_of(previous)]
    review_contract(count, baseline)
    if "unattended" in previous:
        raise ValueError("不得从无人值守回执切换到普通整改以重置轮次")
    old = previous["binding"]
    for key in ("review_id", "point", "model", "reasoning_effort_requested"):
        if binding[key] != old[key]:
            raise ValueError("整改复核与基线的 %s 不一致" % key)
    if old.get("review_subject") and binding.get("review_subject") != old["review_subject"]:
        raise ValueError("continuation must retain the original review_subject")
    transition = None
    changed = binding["rules_sha256"] != old["rules_sha256"]
    if changed and (recovery is None or args.corrected_previous):
        transition = compatible_rules_transition(old["rules_sha256"], binding,
            action="version_review" if args.version_review else "remediation")
    if recovery is not None:
        recovery.update(rules_changed=changed, previous_rules_sha256=old["rules_sha256"],
                        current_rules_sha256=binding["rules_sha256"])
    if reuse is None:
        if same_review_binding(binding, old, action="reuse_receipt"):
            raise ValueError("existing receipt is not incremental progress")
    else:
        reuse(args, scope, binding, pack, previous, args.previous)
    consumed = previous.get("recovered_previous") or {}
    if consumed and sha256_hex(open_bytes(consumed["source_receipt"])) != consumed["source_sha256"]:
        raise ValueError("已消费的格式恢复原回执发生变化")
    if baseline and any(record.get("report") is None and review_receipt.identity(path) != review_receipt.identity(args.previous)
                        and sha256_hex(open_bytes(path)) != consumed.get("source_sha256")
                        for path, record in related):
        raise ValueError("已有未完成的审查响应；先离线诊断，不得更换包重复送审")
    if baseline and (baseline.get("report") or {}).get("decision") == "通过":
        raise ValueError("changed material after a pass requires an authorized --version-review")
    return Predecessor(previous, baseline, recovery, transition)


def validate_before_prompt(args, scope, binding, prior, entries, summary):
    if args.task_approval and args.dry_run:
        review_ledger.validate_task_authority(entries, scope, binding, args.task_approval, args.timeout,
                                              args.version_review, args.replace_unknown)
    # 带批准的真发在锁内先检查累计预算，再核对是否有整改基线。
    if args.dry_run or not args.task_approval:
        review_ledger.validate_progress_baseline(binding, has_baseline=prior.baseline is not None)
    if not args.dry_run:
        return
    if not prior.previous:
        review_ledger.validate_first_send(entries, scope, binding)
    elif prior.baseline:
        review_ledger.validate_continuation(summary, binding, args.previous, prior.baseline,
                                            cycle_of(prior.previous), recovered_previous=prior.recovery)
    elif args.version_review:
        review_ledger.validate_version_predecessor(summary, binding, args.previous, prior.previous,
                                                   cycle_of(prior.previous))


def validate_material(args, scope, binding, pack, baseline, task_history, expanded=None):
    pack_lint = review_evidence.lint_pack(pack.original, binding, pack_path=args.pack, expanded=expanded)
    if binding.get("disputes"):
        if not baseline:
            raise ValueError("disputes只用于带有效--previous的整改复核")
        active = set(review_contract(len(pack.items), baseline)["active_blocker_ids"])
        if any(d["finding_id"] not in active for d in binding["disputes"]):
            raise ValueError("disputes须定位上一轮当前blocking ID")
    context = review_evidence_context.load(binding, scope, previous_path=args.previous, entries=task_history)
    return pack_lint, context


def prepare_prompt(args, scope, binding, pack, baseline, task_history, render=build_prompt):
    expanded = []
    pack_lint, context = validate_material(args, scope, binding, pack, baseline, task_history, expanded)
    pack_text = pack.text
    if expanded:
        pack_text += "\n\n## Verified source material from prior packs\n\n" + "\n".join(expanded)
    metadata = {key: binding[key] for key in ("timeline", "closures", "disputes", "task_approval", "remediation_progress") if key in binding}
    if context is not None:
        metadata["review_evidence_context"] = context
        pack_text += ("\n\nReview evidence context: assess the design changes and expert reasoning against the controlled evidence. "
                      "Check each predecessor finding against its original acceptance condition and the stated disposition. "
                      "Apply the same formal checklist and verdict contract.")
    first_review = binding.get("first_review") if not baseline else None
    if first_review is not None:
        metadata["first_review"] = first_review
    metadata["pack_lint"] = pack_lint
    if args.version_review:
        metadata["version"] = binding["version"]
        pack_text = (
            "This is the first review of a changed material revision. Recheck the full current point checklist. "
            "The previous pass applies only to its exact old bytes. Compare every declared change and affected "
            "dependency. If the research question or protocol goal materially changed, require a new object "
            "instead of approving continuity. No prior closed blocker needs artificial reopening.\n"
            + json.dumps({"version": binding["version"], "version_changes": binding["version_changes"]},
                         ensure_ascii=False) + "\n\n" + pack_text)
    return render(args.point, pack.title, pack.items, pack_text, baseline, metadata), pack_lint
