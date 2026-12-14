"""Drive one review point from a single command.

The host AI fixes what the returned work order lists and re-invokes this same
command. It stops only for real decisions: a scientific scope change against the
bound preregistration, the same finding failing twice without new evidence, a
failed send that may already have reached the upstream, and a controlled
original that cannot be located. Everything else is prepared locally and
reported back, never silently retried.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Literal

from research_session.core.fs import sha256_bytes, sha256_file
from research_session.core.jsonio import emit_json

from . import ledger as review_ledger
from . import reader as review_receipt
from .claim import material_hashes

ROOT = Path(__file__).resolve().parents[2]
DISPATCH = "dispatch"

DecisionPoint = Literal[
    "scientific_scope_change",
    "repeated_failure",
    "send_unknown",
    "missing_controlled_original",
]
DECISION_CHOICES: dict[DecisionPoint, tuple[str, ...]] = {
    "scientific_scope_change": ("批准新口径并重新预注册", "保留原口径"),
    "repeated_failure": ("继续整改", "换设计", "停止"),
    "send_unknown": ("已解除，重发", "还没解除"),
    "missing_controlled_original": ("找回原件后重跑", "确认该材料本就不在范围内"),
}
TECHNICAL_FAILURES = {
    "transport", "response_truncated", "response_incomplete", "empty_text", "http_5xx", "http_429",
    "send_unknown", "http_uncertain", "format_failure",
}
WORK_ORDER_FIELDS = ("id", "kind", "location", "evidence", "impact", "change", "acceptance", "domain")

TASK_KEY = re.compile(rb"<!-- research-work-order ([0-9a-f]{64}) -->\r?$", re.MULTILINE)


def sha(raw: bytes) -> str:
    return sha256_bytes(raw)


def base_result() -> dict:
    return {
        "ok": False, "stage": "review_point", "local_only": True, "request_started": False,
        "review_completed": False, "gate_passed": False, "decision": "未完成",
        "decision_point": None, "work_order": [], "next_action": None, "requirements": {},
    }


def emit(result: dict, code: int) -> int:
    emit_json(result, ensure_ascii=True, sort_keys=True)
    return code


def run_script(script: str, args: list[str], timeout: int) -> tuple[int, dict]:
    try:
        completed = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", "-m", "research_session", "review", script, *args],
            env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, (str(ROOT), os.getenv("PYTHONPATH"))))},
            capture_output=True, encoding="utf-8", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 2, {"stage": "script_timeout", "error": "%s 超时，须先核对本地记录" % script}
    for line in reversed(completed.stdout.splitlines()):
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict) and payload:
            return completed.returncode, payload
    return completed.returncode or 2, {"stage": "script", "error": (
        completed.stderr or completed.stdout or "no output").strip()[-2000:]}


def load_receipt(path: Path) -> tuple[dict, bytes]:
    raw = path.read_bytes()
    return review_receipt.legacy_receipt(json.loads(raw)), raw


def classify_dispatch(code: int, payload: dict) -> str:
    if payload.get("review_completed") and payload.get("decision") == "未完成":
        return "incomplete"
    if payload.get("decision") == "通过" and code == 0:
        return "passed"
    if payload.get("reused"):
        return "adverse" if payload.get("decision") in {"待整改", "不通过"} else "blocked"
    kind = payload.get("failure_kind")
    status = payload.get("status")
    if kind in {"transport", "response_truncated", "response_incomplete", "empty_text", "format_failure"}:
        return kind
    if kind == "http_error" and isinstance(status, int) and 500 <= status <= 599:
        return "http_5xx"
    if kind == "http_error" and status == 429:
        return "http_429"
    if kind == "http_error" and status in {408, 409, 499}:
        return "http_uncertain"
    if payload.get("report") is None and str(payload.get("error", "")).startswith("裁决合同未通过"):
        return "format_failure"
    if code == 3 or payload.get("decision") in {"待整改", "不通过"}:
        return "adverse"
    return "blocked"


def decision_stop(result: dict, point: DecisionPoint, reason: str,
                  next_action: str, *, code: int = 2) -> int:
    result.update(stage="decision_point", decision_point=point, decision_reason=reason,
                  decision_choices=DECISION_CHOICES[point], next_action=next_action)
    return emit(result, code)


def work_order_from(report: dict) -> list[dict]:
    rows = []
    for finding in (report or {}).get("findings", []):
        if finding.get("kind") != "blocking":
            continue
        row = {key: finding.get(key) for key in WORK_ORDER_FIELDS if key in finding}
        repair = finding.get("repair")
        if isinstance(repair, dict):
            row["repair"] = {key: repair[key] for key in ("status", "reason", "patch", "test_case", "targets")
                             if key in repair}
        rows.append(row)
    return rows


def repeated_blockers(receipt: dict) -> set[str]:
    previous_path = receipt.get("previous")
    if not previous_path or receipt["round"] < 2:
        return set()
    previous = review_receipt.load_receipt(previous_path, None)
    current, prior = material_hashes(receipt["binding"], previous, previous_path)
    if current - prior:
        return set()
    old = {row["id"] for row in work_order_from(previous["report"])}
    return old & {row["id"] for row in work_order_from(receipt["report"])}


def _markdown_line(value: str) -> str:
    return html.escape(" ".join(value.splitlines()), quote=False)


def _append_work_order(target: Path, review_id: str, point: int, digest: str, order: list[dict]) -> tuple[int, str]:
    """Serialize local projections and publish an intact append on write failure."""
    lock = review_ledger.acquire_ledger(str(target))
    try:
        original = target.read_bytes() if target.exists() else None
        existing = original or b""
        existing.decode("utf-8-sig")
        keys = set(TASK_KEY.findall(existing))
        items = []
        for row in order:
            key = sha(json.dumps([row["id"], row["change"], row["acceptance"]]).encode("ascii")).encode("ascii")
            if key in keys:
                continue
            keys.add(key)
            finding_id = _markdown_line(row["id"]).replace("[", "&#91;").replace("]", "&#93;")
            items.append([
                f'- [ ] [{finding_id}] {_markdown_line(row["change"])} <!-- research-work-order {key.decode("ascii")} -->',
                f'  - 验收：{_markdown_line(row["acceptance"])}',
                f'  - 位置：{_markdown_line(row["location"])}',
                "",
            ])
        if not items:
            return 0, sha(existing)
        lines = [f"## 复核工单 {_markdown_line(review_id)} / 点{point} / 回执 {digest[:8]}", ""]
        for item in items:
            lines.extend(item)
        newline = b"\r\n" if existing.partition(b"\n")[0].endswith(b"\r") else b"\n"
        separator = b"" if not existing else newline if existing.endswith(newline) else newline * 2
        content = existing + separator + newline.join(line.encode("utf-8") for line in lines)
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".review-tasks-", delete=False) as stream:
            pending = Path(stream.name)
            try:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
                stream.close()
                current = target.read_bytes() if target.exists() else None
                if original != current:
                    raise ValueError("待办文件已变化，请重新核对后重试")
                if current is not None:
                    shutil.copymode(target, pending)
                os.replace(pending, target)
            finally:
                stream.close()
                pending.unlink(missing_ok=True)
        return len(items), sha(content)
    finally:
        review_ledger.release_ledger(lock)


def _write_tasks(args, result: dict, reviews: Path) -> int:
    result["stage"] = "write_tasks"
    try:
        if not args.previous or not args.expected_receipt_sha256:
            raise ValueError("--write-tasks 需要 --previous 与 --expected-receipt-sha256")
        path = args.previous.resolve(strict=True)
        if path.parent != reviews or not path.name.endswith(".review.json"):
            raise ValueError("回执须来自当前权威 reviews 目录")
        raw = path.read_bytes()
        digest = sha(raw)
        if args.expected_receipt_sha256.lower() != digest:
            raise ValueError("回执 SHA-256 与预期不符")
        receipt = review_receipt.inspect_receipt(path, raw=raw)["receipt"]
        binding = receipt["binding"]
        if (binding["review_id"] != args.review_id or type(binding["point"]) is not int
                or binding["point"] != args.point):
            raise ValueError("回执与指定的复核对象或复核点不符")
        pack = Path(receipt["pack"]["path"]).resolve(strict=True)
        scope = review_ledger.validate_scope(str(pack), binding)
        if pack.parent != reviews:
            raise ValueError("回执绑定的复核包不在当前权威 reviews 目录")
        order = work_order_from(receipt.get("report") or {})
        result.update(ok=True, work_order=order, receipt=str(path), receipt_sha256=digest, appended=0)
        if order:
            target = args.write_tasks.resolve()
            bound = {Path(row["path"]).resolve() for row in binding["files"]}
            if (target.suffix.lower() != ".md" or not target.is_relative_to(scope["project_root"])
                    or target.is_relative_to(reviews) or target in bound or args.write_tasks.is_symlink()):
                raise ValueError("待办路径须为项目内的 Markdown 文件，避开复核证据和受控原件")
            appended, tasks_sha = _append_work_order(target, args.review_id, args.point, digest, order)
            result.update(appended=appended, tasks=str(target), tasks_sha256=tasks_sha)
        return emit(result, 0)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        result.update(ok=False, error=str(exc))
        return emit(result, 2)


def same_path(left: str, right: str) -> bool:
    return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(str(Path(right).resolve()))


def chain_gaps(files: list[dict], preregistration: str | None) -> list[dict]:
    gaps = []
    for row in files:
        path = row["path"]
        try:
            current = sha256_file(path)
        except OSError as exc:
            gaps.append({"path": path, "reason": type(exc).__name__})
            continue
        if current != row["sha256"]:
            gaps.append({"path": path, "reason": "sha256_drift", "bound": row["sha256"], "current": current})
    if preregistration and not any(same_path(row["path"], preregistration) for row in files):
        gaps.append({"path": preregistration, "reason": "preregistration_not_bound"})
    return gaps


def build_incremental_draft(previous_path: Path, previous: dict, order: list[dict]) -> str:
    lines = [
        "# 增量复核包（由 review_point 生成骨架，整改表由主会话填写）",
        "",
        "## 1. 基线",
        "- 上一轮回执：`%s`" % previous_path,
        "- 回执 sha256：`%s`" % sha256_file(previous_path),
        "- 轮次：cycle %s / round %s；裁决：%s" % (
            previous.get("cycle", 1), previous.get("round"), (previous.get("report") or {}).get("decision")),
        "",
        "## 2. 整改表",
        "",
        "| 问题 ID | 受控原件及实际改动 | 验证记录 | verification_status | 验收断言 | 已解决或待决 |",
        "|---|---|---|---|---|---|",
    ]
    for row in order:
        lines.append("| %s | 待填写 | 待填写 | unverified | 待填写 | 待决 |" % row["id"])
    lines += ["", "在本轮复核包中按阻断 ID 写明改了什么、证据在哪；清单绑定原件。"
              "原验收条件要求实验或测试时，直接引用实际结果。只改措辞、重排材料或换文件名不算进展。", "",
              "## 3. 实际 diff 与受影响依赖", ""]
    return "\n".join(lines)


def prepare_next_round(reviews: Path, previous_path: Path, previous: dict, order: list[dict],
                       stem: str) -> dict:
    from .evidence import publish_pack
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', stem):
        stem = "review-" + sha(stem.encode("utf-8"))[:24]
    draft_path = reviews / (stem + ".draft.md")
    try:
        publish_pack(draft_path, build_incremental_draft(previous_path, previous, order).encode("utf-8"))
    except FileExistsError:
        if not draft_path.is_file() or draft_path.is_symlink():
            raise ValueError("整改草稿须为普通文件: %s" % draft_path) from None
    return {"draft": str(draft_path), "work_order": order}


def declared_files(inputs: Path, declared: dict) -> list[dict]:
    base = os.path.dirname(os.path.abspath(inputs))
    return [{"path": os.path.realpath(os.path.join(base, row["path"])), "sha256": row["sha256"].lower()}
            for row in declared.get("files", [])
            if isinstance(row, dict) and isinstance(row.get("path"), str)
            and isinstance(row.get("sha256"), str)]


def remediation_outcome(reviews: Path, result: dict, payload: dict, *, incomplete: bool) -> int:
    code = 2 if incomplete else 3
    path = payload.get("receipt")
    result.update(review_completed=True, receipt=path, decision=payload.get("decision"))
    if incomplete:
        result.update(stage="incomplete_review", disposition=payload.get("disposition"),
                      next_action=payload.get("next_action")
                      or "diagnose_missing_evidence_or_contract_no_automatic_resubmit")
        return emit(result, code)
    result.update(stage="needs_remediation", next_action="apply_work_order_then_rerun")
    try:
        if not isinstance(path, str):
            raise ValueError("missing receipt path")
        receipt, _ = load_receipt(Path(path))
        binding = receipt["binding"]
        if (binding["review_id"] != result["review_id"] or binding["point"] != result["point"]
                or receipt["report"]["decision"] != result["decision"]
                or ("binding" in payload and payload["binding"] != binding)):
            raise ValueError("回执与本次复核结果不一致")
        order = work_order_from(receipt["report"])
        if "authorization_state" in result["requirements"]:
            for row in order:
                row["authorization_state"] = result["requirements"]["authorization_state"]
        result["work_order"] = order
        stem = result["review_id"] + "-r" + str(receipt["round"] + 1)
        result.update(prepare_next_round(reviews, Path(path), receipt, order, stem))
        repeated = sorted(repeated_blockers(receipt))
        if repeated:
            return decision_stop(result, "repeated_failure",
                                 "同一阻断连续两次未过且无新证据：" + ", ".join(repeated),
                                 "decide_repeated_failure", code=code)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result.update(stage="remediation_preparation_failed", error=str(exc), next_action="inspect_saved_response")
        return emit(result, 2)
    return emit(result, code)


def _options(args, *names) -> list[str]:
    options = []
    for name in names:
        value = getattr(args, name)
        if value:
            options.extend(("--" + name.replace("_", "-"), str(value)))
    return options


def dispatch_args_for(args) -> list[str]:
    if not getattr(args, "inputs_sha256", None):
        raise ValueError("缺少预检输入清单 SHA-256")
    built = ["--pack", str(args.pack), "--point", str(args.point), "--inputs", str(args.inputs),
             "--review-id", args.review_id, "--expected-inputs-sha256", args.inputs_sha256]
    built += _options(args, "model", "responses_url", "provider_config", "api_key_env", "ledger_dir",
                      "port", "reference")
    built += ["--timeout", str(args.timeout)]
    built += _options(args, "previous", "task_approval", "version_approval")
    if args.version_review:
        built += ["--version-review"]
    if args.no_stream:
        built += ["--no-stream"]
    return built


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--reviews-dir", required=True, type=Path, help="项目权威 01-资料/reviews 目录")
    parser.add_argument("--point", required=True, type=int, choices=(1, 2, 3))
    parser.add_argument("--review-id", required=True)
    parser.add_argument("--pack", type=Path, help="本轮复核包；整改轮由本命令生成骨架")
    parser.add_argument("--inputs", type=Path, help="本轮输入清单")
    parser.add_argument("--previous", type=Path, help="上一轮 .review.json")
    parser.add_argument("--task-approval", type=Path, help="覆盖本次项目、对象和复核点的授权")
    parser.add_argument("--preregistration", help="预注册原件绝对路径；材料链以它为锚")
    parser.add_argument("--scientific-scope-changed", action="store_true",
                        help="主会话对照预注册后确认科学口径发生变化")
    parser.add_argument("--model")
    parser.add_argument("--responses-url")
    parser.add_argument("--provider-config")
    parser.add_argument("--api-key-env")
    parser.add_argument("--port", type=int, help="显式本地测试端口；无默认")
    parser.add_argument("--reference")
    parser.add_argument("--no-stream", action="store_true")
    parser.add_argument("--version-review", action="store_true", help="通过后的版本复查")
    parser.add_argument("--version-approval", type=Path)
    parser.add_argument("--timeout", type=int, default=1200)
    parser.add_argument("--ledger-dir")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--prepare-only", action="store_true", help="只生成整改骨架，不送审")
    parser.add_argument("--write-tasks", type=Path, help="只从指定回执离线追加整改待办")
    parser.add_argument("--expected-receipt-sha256", help="--write-tasks 使用的回执 SHA-256")
    args = parser.parse_args(argv)

    result = base_result()
    result.update(point=args.point, review_id=args.review_id)

    if args.dry_run and (args.write_tasks or args.prepare_only):
        result.update(stage="args", error="--dry-run 不能与写入操作合用")
        return emit(result, 2)

    if args.write_tasks:
        return _write_tasks(args, result, args.reviews_dir.resolve())

    reviews = args.reviews_dir.resolve()
    if not reviews.is_dir():
        result.update(stage="args", error="权威 reviews 目录不存在: %s" % reviews)
        return emit(result, 2)

    bound_files = []
    args.inputs_sha256 = None
    if args.inputs:
        try:
            raw = args.inputs.read_bytes()
            declared = json.loads(raw.decode("utf-8"))
            if not isinstance(declared, dict) or declared.get("review_id") != args.review_id:
                raise ValueError("输入清单 review_id 与预期复核对象不符")
            bound_files = declared_files(args.inputs, declared)
            args.inputs_sha256 = sha(raw)
        except (OSError, ValueError, TypeError) as exc:
            result.update(stage="preflight_failed", error=str(exc), next_action="fix_inputs_then_rerun")
            return emit(result, 2)
    gaps = chain_gaps(bound_files, args.preregistration)
    missing = [gap for gap in gaps if gap["reason"] != "sha256_drift"]
    if missing:
        result["missing_originals"] = missing
        return decision_stop(result, "missing_controlled_original",
                             "材料链缺受控原件，不能当作没有这些材料继续",
                             "recover_controlled_originals")
    drifted = [gap for gap in gaps if gap["reason"] == "sha256_drift"]
    if drifted and args.preregistration and any(
            same_path(gap["path"], args.preregistration) for gap in drifted):
        result["drifted_originals"] = drifted
        if not args.scientific_scope_changed:
            result.update(stage="preregistration_drift",
                          next_action="compare_scientific_scope_then_rebind_or_declare_change")
            return emit(result, 2)

    if args.scientific_scope_changed:
        return decision_stop(result, "scientific_scope_change",
                             "主会话对照预注册后确认科学口径发生变化",
                             "judge_preregistration_change")

    if args.prepare_only:
        if not args.previous or not args.previous.is_file():
            result.update(stage="args", error="--prepare-only 需要上一轮回执")
            return emit(result, 2)
        try:
            previous, _ = load_receipt(args.previous)
            if (previous["binding"]["review_id"], previous["binding"]["point"]) != (args.review_id, args.point):
                raise ValueError("上一轮回执与指定的复核对象或复核点不符")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result.update(stage="preflight_failed", error=str(exc), next_action="inspect_previous_receipt")
            return emit(result, 2)
        order = work_order_from(previous.get("report") or {})
        stem = args.pack.stem if args.pack else args.review_id + "-r" + str(previous.get("round", 0) + 1)
        prepared = prepare_next_round(reviews, args.previous.resolve(), previous, order, stem)
        result.update(stage="prepared", next_action="fill_remediation_table_then_rerun", **prepared)
        return emit(result, 0)

    if not args.pack or not args.inputs:
        result.update(stage="args", error="送审需要 --pack 与 --inputs")
        return emit(result, 2)

    dispatch_args = dispatch_args_for(args)
    code, preflight = run_script(DISPATCH, [*dispatch_args, "--dry-run"], args.timeout)
    result["preflight"] = {key: preflight.get(key) for key in ("stage", "error", "schema_validated", "pack_sha256")}
    if "authorization_state" in preflight:
        result["requirements"]["authorization_state"] = preflight["authorization_state"]
    if preflight.get("stage") != "dry_run" or code != 0:
        if args.dry_run:
            result.update(stage="preflight_failed", error=preflight.get("error"),
                          ledger_entries=preflight.get("ledger_entries"), next_action="inspect_preflight")
            return emit(result, 2)
        result.update(stage="preflight_failed", error=preflight.get("error"),
                      ledger_entries=preflight.get("ledger_entries"), next_action="fix_inputs_then_rerun")
        return emit(result, 2)

    if args.dry_run:
        result.update(stage="preflight_passed", next_action="rerun_without_dry_run", request_started=False)
        return emit(result, 0)

    code, payload = run_script(DISPATCH, dispatch_args, args.timeout + 120)
    if payload.get("stage") in {"script_timeout", "script"}:
        result.update(dispatch=payload, error=payload.get("error"), local_only=False, delivery_unknown=True)
        return decision_stop(result, "send_unknown", "送达状态未知。先核对本地响应，再确认故障是否已解除。",
                             "check_saved_response_then_confirm_retry")
    request_started = payload.get("request_started", False)
    result.update(request_started=request_started, local_only=not request_started, dispatch=payload)
    if "authorization_state" in payload:
        result["requirements"]["authorization_state"] = payload["authorization_state"]

    kind = classify_dispatch(code, payload)
    if kind == "passed":
        result.update(ok=True, stage="passed", decision="通过", review_completed=True,
                      gate_passed=payload.get("gate_passed", False), receipt=payload.get("receipt"),
                      next_action="reuse_receipt")
        return emit(result, 0)
    if kind in TECHNICAL_FAILURES:
        result.update(failure_kind=kind, error=payload.get("error"))
        return decision_stop(result, "send_unknown", "复核请求未形成有效回执。重发前确认故障已解除。",
                             "confirm_fault_cleared_before_retry")
    if kind in {"adverse", "incomplete"}:
        return remediation_outcome(reviews, result, payload, incomplete=kind == "incomplete")

    result.update(stage="blocked", error=payload.get("error"), next_action="inspect_dispatch_error")
    return emit(result, code or 2)


if __name__ == "__main__":
    sys.exit(main())
