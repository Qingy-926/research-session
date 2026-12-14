"""Build and validate a review plan without sending requests or writing history."""
import argparse
import json
import os
import re
from typing import Any, NamedTuple, cast

from . import evidence as review_evidence
from . import evidence_context as review_evidence_context
from . import ledger as review_ledger
from . import reader as review_receipt
from . import task as review_task
from . import version as review_version
from .baseline import cycle_of, read_predecessor, related_receipts
from .inputs import dispatch_inputs
from .reader import load_receipt, review_contract
from .rules import build_prompt, load_checklist, rules_binding
from .transport import configured_route, optional_responses_route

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


def make_binding(args: argparse.Namespace, model: str, body_sha: str, *, for_send: bool = True, sent_at=None,
                 rules=rules_binding, optional_route=optional_responses_route) -> dict[str, Any]:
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
    result: dict[str, Any] = dict(inputs, point=point, model=model,
                                  reasoning_effort_requested=REVIEW_REASONING_EFFORT,
                                  review_checklist_count=len(checks),
                                  pack_sha256=body_sha, **rules(reference))
    route = None
    if getattr(args, "finish_review", False):
        route = configured_route(args, model)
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
        if getattr(args, "version_review", False):
            scope = review_ledger.validate_scope(pack_path, result)
            result["version"] = review_version.prepare(
                previous_path, previous, result, scope, getattr(args, "version_approval", None))
        elif previous.get("schema") == review_receipt.V2_SCHEMA:
            result["version"] = previous["binding"]["version"]
            review_evidence.bound_file(previous_path, review_version.file_map(result))
    return result


def select_predecessor(args, scope, binding, pack, reuse=None):
    count = len(pack.items)
    if not args.previous:
        if re.search(r"(?m)^## 5\. 复核结论（[^\r\n]*自动填写）", pack.text):
            raise ValueError("已有审查意见但缺少有效回执；不得把旧包全文重新送审")
        related = related_receipts(args.pack, binding, count)
        if reuse:
            for path, record in related:
                reuse(args, scope, binding, pack, record, path)
        if related:
            raise ValueError("该 review_id/复核点已有审查记录；修改后须 --previous，不得改名重开主审")
        return Predecessor()

    previous = read_predecessor(args, count)
    baseline = None if args.version_review else previous
    review_contract(count, baseline)
    if "unattended" in previous:
        raise ValueError("不得从无人值守回执切换到普通整改以重置轮次")
    old = previous["binding"]
    for key in ("review_id", "point"):
        if binding[key] != old[key]:
            raise ValueError("整改复核与基线的 %s 不一致" % key)
    if baseline is not None and binding["pack_sha256"] == old["pack_sha256"]:
        raise ValueError("现有回执已覆盖同一包字节；整改须给出实质变化")
    if baseline and (baseline.get("report") or {}).get("decision") == "通过":
        raise ValueError("changed material after a pass requires an authorized --version-review")
    return Predecessor(previous, baseline)


def validate_before_prompt(args, binding, prior, summary):
    if not args.dry_run or not prior.previous:
        return
    if prior.baseline:
        review_ledger.validate_continuation(summary, binding, args.previous, prior.baseline,
                                            cycle_of(prior.previous))
    elif args.version_review:
        review_ledger.validate_version_predecessor(summary, binding, args.previous, prior.previous,
                                                   cycle_of(prior.previous))


def prepare_prompt(args, scope, binding, pack, baseline, task_history, render=build_prompt):
    pack_lint = review_evidence.lint_pack(pack.original, binding, pack_path=args.pack)
    if binding.get("disputes"):
        if not baseline:
            raise ValueError("disputes只用于带有效--previous的整改复核")
        active = set(review_contract(len(pack.items), baseline)["active_blocker_ids"])
        if any(d["finding_id"] not in active for d in binding["disputes"]):
            raise ValueError("disputes须定位上一轮当前blocking ID")
    context = review_evidence_context.load(binding, scope, previous_path=args.previous, entries=task_history)
    pack_text = pack.text
    metadata = {key: binding[key] for key in ("timeline", "closures", "disputes", "task_approval") if key in binding}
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
