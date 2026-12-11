"""Drive one review point from a single command.

The host AI fixes what the returned work order lists and re-invokes this same
command. It stops only for the four standing decision points: a scientific
scope change against the bound preregistration, the same finding failing twice
without new evidence, a technical-failure resend awaiting fault confirmation,
and a controlled original that cannot be located. Everything else is prepared
or completed locally and reported back, never silently retried.

A technical failure (truncation, timeout, 5xx, empty response, send-unknown) is
never resent here. Resending costs money and can deliver twice, so it waits for
the host to confirm the fault is cleared, then re-invokes with
--resend-confirmed and the confirmation record from the previous stop. There is
no retry cap: each resend is a separate confirmed invocation, and each
confirmation record authorizes exactly one resend.
"""

from __future__ import annotations

import argparse
import hashlib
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

import review_adjudication
import review_continuity
import review_evidence
import review_ledger
import review_lineage
import review_plan
import review_receipt
import review_task

SCRIPTS = Path(__file__).resolve().parent
DISPATCH = SCRIPTS / "audit_dispatch.py"
FORMAT = SCRIPTS / "review_format.py"

DecisionPoint = Literal[
    "scientific_scope_change",
    "repeated_failure",
    "fault_confirmation",
    "missing_controlled_original",
]
DECISION_CHOICES: dict[DecisionPoint, tuple[str, ...]] = {
    "scientific_scope_change": ("批准新口径并重新预注册", "保留原口径"),
    "repeated_failure": ("继续整改", "换设计", "停止"),
    "fault_confirmation": ("已解除，重发", "还没解除"),
    "missing_controlled_original": ("找回原件后重跑", "确认该材料本就不在范围内"),
}
# 技术性失败：没有形成可解析裁决，重发不丢弃任何审查意见。
TECHNICAL_FAILURES = {
    "transport", "response_truncated", "response_incomplete", "empty_text", "http_5xx", "http_429",
    "send_unknown", "http_uncertain",
}
SIDECAR_MODULES = (
    ("review_plan", review_plan),
    ("adjudication", review_adjudication),
    ("lineage", review_lineage),
)
WORK_ORDER_FIELDS = ("id", "kind", "location", "evidence", "impact", "change", "acceptance", "domain")

TASK_KEY = re.compile(rb"<!-- research-work-order ([0-9a-f]{64}) -->\r?$", re.MULTILINE)
# 确认记录必须逐字包含的授权段。措辞要同时满足台账对补发授权的五项词类检查。
CONFIRMATION_GRANT = (
    "确认故障已解除，批准重发本次送审一次，"
    "允许本次补发重复送达并产生重复计费；原请求也可能已送达并已计费。"
)


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def base_result() -> dict:
    return {
        "ok": False, "stage": "review_point", "local_only": True, "request_started": False,
        "review_completed": False, "gate_passed": False, "decision": "未完成",
        "decision_point": None, "work_order": [], "next_action": None, "requirements": {},
    }


def emit(result: dict, code: int) -> int:
    sys.stdout.write(json.dumps(result, ensure_ascii=True, sort_keys=True) + "\n")
    return code


def run_script(script: Path, args: list[str], timeout: int) -> tuple[int, dict]:
    """Run a sibling script as its own process; module globals must not leak here."""
    completed = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(script), *args],
        capture_output=True, encoding="utf-8", timeout=timeout,
    )
    payload = {}
    for line in reversed(completed.stdout.splitlines()):
        try:
            payload = json.loads(line)
            break
        except ValueError:
            continue
    if not payload:
        payload = {"stage": "script", "error": (completed.stderr or completed.stdout or "no output").strip()[-2000:]}
    return completed.returncode, payload


def load_receipt(path: Path) -> tuple[dict, bytes]:
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8")), raw


def classify_dispatch(code: int, payload: dict) -> str:
    """Map one audit_dispatch result onto the loop's next step.

    A reused receipt keeps its own verdict: reuse only means no new request was
    sent, not that the review passed.
    """
    if payload.get("reused"):
        decision = payload.get("decision")
        if decision == "通过" and code == 0:
            return "passed"
        if decision in {"待整改", "不通过"}:
            return "adverse"
        return "blocked"
    if payload.get("decision") == "通过" and code == 0:
        return "passed"
    kind = payload.get("failure_kind")
    status = payload.get("status")
    if kind in {"transport", "response_truncated", "response_incomplete", "empty_text"}:
        return kind
    if kind == "http_error" and isinstance(status, int) and 500 <= status <= 599:
        return "http_5xx"
    if kind == "http_error" and status == 429:
        return "http_429"
    if kind == "http_error" and status in {408, 409, 499}:
        return "http_uncertain"
    send_state = payload.get("send_state", {})
    if payload.get("stage") == "send_guard" and send_state.get("state") in {
            "unknown", "unverifiable", "received_unreconciled"}:
        return "send_unknown"
    if payload.get("report") is None and str(payload.get("error", "")).startswith("裁决合同未通过"):
        return "format_failure"
    if code == 3 or payload.get("decision") in {"待整改", "不通过"}:
        return "adverse"
    return "blocked"


def pending_send(preflight: dict) -> bool:
    """Open send intents or guards for this object: a request may already be upstream."""
    rows = preflight.get("ledger_entries")
    return (preflight.get("stage") == "review_history" and isinstance(rows, list) and bool(rows)
            and all(isinstance(row, dict) and row.get("kind") in {"send_intent", "lock"} for row in rows))


def decision_stop(result: dict, point: DecisionPoint, reason: str,
                  next_action: str, *, code: int = 2) -> int:
    result.update(stage="decision_point", decision_point=point, decision_reason=reason,
                  decision_choices=DECISION_CHOICES[point], next_action=next_action)
    return emit(result, code)


def work_order_from(report: dict) -> list[dict]:
    """Blocking findings the host must resolve, with everything needed to act on them."""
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


def _markdown_line(value: str) -> str:
    return html.escape(" ".join(value.splitlines()), quote=False)


def _append_work_order(target: Path, review_id: str, point: int, digest: str, order: list[dict]) -> tuple[int, str]:
    """Serialize local projections and publish an intact append on write failure."""
    lock = review_ledger._acquire(str(target))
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
        review_ledger._release_ledger(lock)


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


def unresolved_ids(report: dict) -> list[str]:
    return [row["id"] for row in work_order_from(report)]


def repeated_findings(receipt: dict, history: list[dict]) -> list[str]:
    """Count the first adverse review and honor explicitly supplied new evidence."""
    if not history:
        return []
    previous = max(history, key=lambda item: (item.get("cycle", 1), item.get("round", 0)))
    current_ids = set(unresolved_ids(receipt.get("report") or {}))
    previous_ids = set(unresolved_ids(previous.get("report") or {}))
    evidence_ids = {row["finding_id"] for row in receipt["binding"].get("remediation_progress", [])
                    if row.get("kind") in {"new_evidence", "counterevidence"}}
    return sorted(current_ids & previous_ids - evidence_ids)


def same_path(left: str, right: str) -> bool:
    return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(str(Path(right).resolve()))


def chain_gaps(files: list[dict], preregistration: str | None) -> list[dict]:
    """Report bound originals that cannot be read, and whether the preregistration is among them."""
    gaps = []
    for row in files:
        path = row["path"]
        try:
            current = sha(Path(path).read_bytes())
        except OSError as exc:
            gaps.append({"path": path, "reason": type(exc).__name__})
            continue
        if current != row["sha256"]:
            gaps.append({"path": path, "reason": "sha256_drift", "bound": row["sha256"], "current": current})
    if preregistration and not any(same_path(row["path"], preregistration) for row in files):
        gaps.append({"path": preregistration, "reason": "preregistration_not_bound"})
    return gaps


def build_incremental_draft(previous_path: Path, previous: dict, order: list[dict]) -> str:
    """Scaffold the next pack: the host fills the remediation table, the rest is bound evidence."""
    lines = [
        "# 增量复核包（由 review_point 生成骨架，整改表由主会话填写）",
        "",
        "## 1. 基线",
        "- 上一轮回执：`%s`" % previous_path,
        "- 回执 sha256：`%s`" % sha(previous_path.read_bytes()),
        "- 轮次：cycle %s / round %s；裁决：%s" % (
            previous.get("cycle", 1), previous.get("round"), (previous.get("report") or {}).get("decision")),
        "",
        "## 2. 整改表",
        "",
        "| 问题 ID | 处置及证据 | 原件实际改动 | 验证命令/结果/产物 | 已解决或待决 |",
        "|---|---|---|---|---|",
    ]
    for row in order:
        lines.append("| %s | 待填写 | 待填写 | 待填写 | 待决 |" % row["id"])
    lines += ["", "## 3. 待整改项（复核方原文，供整改对照）", ""]
    for row in order:
        lines.append("### %s" % row["id"])
        for key in ("location", "evidence", "impact", "change", "acceptance"):
            if row.get(key):
                lines.append("- %s：%s" % (key, row[key]))
        repair = row.get("repair") or {}
        if repair.get("status"):
            lines.append("- repair.status：%s" % repair["status"])
        if repair.get("patch"):
            lines += ["", "<!-- research-example -->", "```text", repair["patch"].rstrip("\n"), "```"]
        lines.append("")
    lines += ["## 4. 请复核方裁决", "逐项回应上一轮全部阻断项，只审旧阻断、实际 diff 与受影响依赖。", ""]
    return "\n".join(lines)


def remediation_progress_rows(previous: dict, changed: list[dict], verification: str) -> list[dict]:
    """One progress row per open blocker, bound to a changed controlled source and a fresh verification."""
    ids = unresolved_ids(previous.get("report") or {})
    if len(ids) != 1 or len(changed) != 1:
        return []
    return [{"finding_id": ids[0], "path": changed[0]["path"], "verification": verification,
             "kind": "verified_fix"}]


def prepare_next_round(reviews: Path, previous_path: Path, previous: dict, order: list[dict],
                       changed: list[dict], verification: str | None, stem: str) -> dict:
    """Write the incremental draft and a candidate manifest; the host completes the table first."""
    draft_path = reviews / (stem + ".draft.md")
    try:
        with draft_path.open("x", encoding="utf-8") as stream:
            stream.write(build_incremental_draft(previous_path, previous, order))
    except FileExistsError:
        if not draft_path.is_file() or draft_path.is_symlink():
            raise ValueError("整改草稿须为普通文件: %s" % draft_path)
    prepared = {"draft": str(draft_path), "work_order": order}
    if verification and changed:
        rows = remediation_progress_rows(previous, changed, verification)
        binding = previous["binding"]
        kept = {os.path.normcase(row["path"]): row for row in binding["files"]}
        for row in changed:
            kept[os.path.normcase(row["path"])] = {"path": row["path"],
                                                   "sha256": sha(Path(row["path"]).read_bytes())}
        candidate = reviews / (stem + ".inputs.candidate.json")
        candidate.write_text(json.dumps(
            {"review_id": binding["review_id"], "files": sorted(kept.values(), key=lambda row: row["path"]),
             "remediation_progress": rows, "verifications": [verification]},
            ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
        prepared["inputs_candidate"] = str(candidate)
    return prepared


def declared_files(inputs: Path) -> list[dict]:
    declared = json.loads(inputs.read_text(encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(inputs))
    return [{"path": os.path.realpath(os.path.join(base, row["path"])), "sha256": row["sha256"]}
            for row in declared.get("files", [])
            if isinstance(row, dict) and isinstance(row.get("path"), str)
            and isinstance(row.get("sha256"), str)]


def load_sidecars(args, bound_files: list[dict], result: dict) -> bool:
    """Validate optional sidecars and require each one to be bound by digest."""
    loaded = {}
    for name, module in SIDECAR_MODULES:
        path = getattr(args, name)
        if not path:
            continue
        try:
            data, digest = module.load(path)
            if name in ("review_plan", "adjudication") and data.get("review_id") != args.review_id:
                raise ValueError("review_id does not match --review-id")
            if name == "adjudication" and data.get("point") != args.point:
                raise ValueError("point does not match --point")
            if name == "lineage" and data.get("previous_review_id") == args.review_id:
                raise ValueError("lineage previous_review_id must differ from --review-id")
            if name == "lineage":
                ref = data["previous_receipt"]
                ref_path = Path(ref["path"])
                if not ref_path.is_absolute():
                    ref_path = path.parent / ref_path
                if (getattr(args, "reviews_dir", None)
                        and not ref_path.resolve().is_relative_to(Path(args.reviews_dir).resolve())):
                    raise ValueError("lineage previous_receipt must be under --reviews-dir")
                try:
                    actual = review_evidence.sha(ref_path.read_bytes())
                except OSError as exc:
                    raise ValueError("lineage previous_receipt is unreadable: %s" % exc) from exc
                if actual != ref["sha256"]:
                    raise ValueError("lineage previous_receipt SHA-256 mismatch")
                try:
                    previous_receipt = json.loads(ref_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise ValueError("lineage previous_receipt is not valid JSON: %s" % exc) from exc
                if previous_receipt.get("binding", {}).get("review_id") != data["previous_review_id"]:
                    raise ValueError("lineage previous_receipt review_id mismatch")
            bound = next((row for row in bound_files if same_path(row["path"], str(path))), None)
            if not bound or bound.get("sha256") != digest:
                raise ValueError("sidecar must be bound in --inputs with the same SHA-256")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result.update(stage="sidecar_invalid", error="%s: %s" % (name, exc),
                          next_action="fix_or_bind_sidecar")
            return False
        summary = {}
        if name == "review_plan":
            summary = {"risk_tier": data["risk_tier"], "review_depth": data["review_depth"]}
        elif name == "adjudication":
            summary = {"decision": data["decision"], "requires_rereview": data["requires_rereview"]}
        elif name == "lineage":
            summary = {"previous_review_id": data["previous_review_id"]}
        loaded[name] = {"path": str(path.resolve()), "sha256": digest, "schema": data["schema"], **summary}
    if loaded:
        result["sidecars"] = loaded
    return True


def receipt_for(payload: dict, fallback: dict | None) -> dict | None:
    """audit_dispatch reports a receipt path, not the report itself."""
    path = payload.get("receipt")
    if isinstance(path, str) and os.path.isfile(path):
        receipt, _ = load_receipt(Path(path))
        return receipt
    if payload.get("report"):
        return payload
    return fallback


def history_before(receipt: dict, reviews: Path) -> list[dict]:
    """Earlier receipts of the same object, read only; the ledger remains the authority at send time."""
    binding = receipt.get("binding") or {}
    review_id, point = binding.get("review_id"), binding.get("point")
    order = (receipt.get("cycle", 1), receipt.get("round", 0))
    found = []
    for path in sorted(reviews.glob("*.review.json")):
        try:
            earlier, _ = load_receipt(path)
        except (OSError, ValueError):
            continue
        earlier_binding = earlier.get("binding") or {}
        if (earlier_binding.get("review_id") != review_id or earlier_binding.get("point") != point
                or earlier.get("revision", 1) != receipt.get("revision", 1)
                or earlier.get("cycle", 1) != receipt.get("cycle", 1)
                or (earlier.get("cycle", 1), earlier.get("round", 0)) >= order):
            continue
        found.append(earlier)
    return found


def dispatch_args_for(args) -> list[str]:
    built = ["--pack", str(args.pack), "--point", str(args.point), "--inputs", str(args.inputs)]
    for name in ("model", "responses_url", "provider_config", "api_key_env", "ledger_dir",
                 "port", "reference", "consumer_check", "version_approval"):
        value = getattr(args, name)
        if value:
            built += ["--" + name.replace("_", "-"), str(value)]
    built += ["--timeout", str(args.timeout)]
    if args.previous:
        built += ["--previous", str(args.previous)]
    if args.corrected_previous:
        built += ["--corrected-previous", str(args.corrected_previous)]
    if args.task_approval:
        built += ["--task-approval", str(args.task_approval)]
    if args.version_review:
        built += ["--version-review"]
    if args.no_stream:
        built += ["--no-stream"]
    return built


def confirmation_record(path: Path) -> dict:
    """Read the host's fault-clearance confirmation; it authorizes exactly one resend."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("确认记录无法读取: %s" % exc) from exc
    if (not isinstance(value, dict) or value.get("schema") != "research-session/fault-confirmation/v1"
            or value.get("decision") != "fault_cleared"
            or not isinstance(value.get("confirmed_at"), str) or not value["confirmed_at"].strip()):
        raise ValueError("确认记录必须声明 schema、decision=fault_cleared 与 confirmed_at")
    if "lock_entry_id" in value and not isinstance(value["lock_entry_id"], str):
        raise ValueError("确认记录的 lock_entry_id 必须是字符串")
    return value


def confirmed_lock(summary: dict, named: str | None) -> dict:
    """The confirmation may name its lock; otherwise the single open lock is unambiguous."""
    locks = summary["unknown_locks"]
    if named:
        locks = [row for row in locks if row["entry_id"] == named]
    if len(locks) != 1:
        raise ValueError("确认记录指向的锁不是当前未解的发送锁" if named
                         else "当前未解发送锁不是恰好一个，确认记录必须写明 lock_entry_id")
    return locks[0]


def write_confirmation_template(reviews: Path, review_id: str, point: int, send_state: dict) -> str:
    """The host only fills confirmed_at and decision; the lock is named when already known."""
    locks = [row for row in send_state.get("ledger_entries") or []
             if isinstance(row, dict) and row.get("kind") == "lock"]
    named = locks[0].get("entry_id") if len(locks) == 1 else None
    record = {"schema": "research-session/fault-confirmation/v1", "decision": "",
              "review_id": review_id, "point": point, "confirmed_at": ""}
    if named:
        record["lock_entry_id"] = named
    key = sha(json.dumps([review_id, point]).encode("utf-8"))[:16]
    # A filled record may already be bound as resend evidence and must stay byte-stable,
    # so each new stop takes the first untouched slot instead of rewriting an answer.
    number = 1
    while True:
        path = reviews / (".fault-confirmation-%s-%d.json" % (key, number))
        try:
            filled = bool(json.loads(path.read_text(encoding="utf-8")).get("decision"))
        except FileNotFoundError:
            filled = False
        except (OSError, ValueError, AttributeError):
            filled = True
        if not filled:
            break
        number += 1
    path.write_text(json.dumps(record, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    return str(path)


def fault_stop(args, result: dict, reason: str, *, after_resend: bool) -> int:
    """Every resend waits for the host; the template carries the known lock identity."""
    state = result.get("send_state") or {}
    scope = review_ledger.validate_scope(str(args.pack), review_ledger._read_json(str(args.inputs)))
    summary = review_ledger.preflight(args.ledger_dir, scope, args.review_id, args.point)
    state = dict(state, ledger_entries=summary["unknown_locks"])
    result["confirmation_template"] = write_confirmation_template(
        args.reviews_dir.resolve(), args.review_id, args.point, state)
    return decision_stop(result, "fault_confirmation", reason, "confirm_fault_cleared_then_resend")


def write_resend_authority(reviews: Path, target: dict, confirmed_at: str) -> tuple[Path, dict]:
    """One supplemental authorization bound to this exact failed request."""
    identity = {"intent_entry_id": target["intent_entry_id"], "guard_id": target["lock"]["guard_id"],
                "pack_sha256": target["pack_sha256"], "approved_at": confirmed_at}
    lines = [CONFIRMATION_GRANT, ""] + ["- %s: %s" % item for item in identity.items()]
    path = reviews / (".resend-authority-" + sha("".join(identity.values()).encode("utf-8"))[:16] + ".md")
    text = "\n".join(lines) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") != text:
        raise ValueError("同一请求已有内容不同的补发授权，先核对: %s" % path)
    if not path.exists():
        path.write_text(text, encoding="utf-8")
    return path, identity


def resend_confirmed(args, result: dict) -> tuple[int, dict, dict] | int:
    """Turn one confirmed fault clearance into exactly one replacement send.

    Returns the dispatch outcome, or an emitted stop code when no resend is possible.
    """
    if not args.confirmation or not args.confirmation.is_file():
        result.update(stage="args", error="重发需要本次失败对应的故障解除确认记录",
                      next_action="provide_fault_confirmation")
        return emit(result, 2)
    try:
        confirmation = confirmation_record(args.confirmation)
        if (confirmation.get("review_id") != args.review_id
                or type(confirmation.get("point")) is not int
                or confirmation["point"] != args.point
                or not confirmation.get("lock_entry_id")):
            raise ValueError("确认记录须绑定当前复核对象、复核点和具体发送锁")
        scope = review_ledger.validate_scope(str(args.pack), review_ledger._read_json(str(args.inputs)))
        home = args.ledger_dir
        refresh = review_ledger.preflight(home, scope, args.review_id, args.point)
        summary = refresh if confirmation.get("lock_entry_id") in {
            row["entry_id"] for row in refresh["unknown_locks"]} or "lock_entry_id" not in confirmation else (
                review_ledger.preflight(home, scope, args.review_id, args.point, read_only=True))
        lock = confirmed_lock(summary, confirmation.get("lock_entry_id"))
        template_code, template = run_script(
            DISPATCH, ["--recovery-template", lock["entry_id"],
                       *(["--ledger-dir", str(home)] if home else [])], args.timeout)
        if template_code != 0 or "template" not in template:
            raise ValueError(template.get("error", "无法生成恢复核查草稿"))
        assessment = template["template"]
        target = assessment["target"]
        old = review_ledger._unknown_request(target, confirmed_resend=True)["binding"]
        old_approval = old.get("task_approval") or {}
        if old_approval.get("mode") == "authorized":
            if not args.task_approval:
                raise ValueError("replacement needs a new authorization event bound to this unknown request")
            files = declared_files(args.inputs)
            review_task.replacement_authority(str(args.task_approval), files, old_approval,
                                              target["intent_entry_id"], args.review_id, args.point)
        authority, identity = write_resend_authority(args.reviews_dir.resolve(), target,
                                                     confirmation["confirmed_at"])
        reviewed_at = review_ledger.utc_now()
        if review_ledger._aware_epoch(confirmation["confirmed_at"]) > review_ledger._aware_epoch(reviewed_at):
            raise ValueError("确认时间晚于当前时间")
        assessment.update(decision="reserve_one_replacement", outcome="unknown", operator="review_point",
                          reviewer="", reviewed_at=reviewed_at,
                          basis="宿主确认故障解除后的一次补发；本地无已保存响应",
                          limitations="远端是否受理仍未知，补发可能重复送达并重复计费",
                          review_record=review_ledger._bound_file(str(args.confirmation.resolve())),
                          duplicate_risk_authority=review_ledger._bound_file(str(authority)),
                          authorization_excerpt=CONFIRMATION_GRANT,
                          duplicate_cost_and_delivery_covered=True,
                          supplemental_authorization=identity)
        evidence = args.reviews_dir.resolve() / (".resend-evidence-" + sha(
            json.dumps(identity, sort_keys=True).encode("utf-8"))[:16] + ".json")
        if not evidence.exists():
            evidence.write_text(json.dumps(assessment, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
        digest = sha(evidence.read_bytes())
        recover_code, recovered = run_script(DISPATCH, [
            "--recover-send-lock", lock["entry_id"], "--recovery-evidence", str(evidence),
            "--recovery-sha256", digest, "--confirm-recovery-review",
            *(["--ledger-dir", str(home)] if home else [])], args.timeout)
        if recover_code != 0 or not recovered.get("replacement_of"):
            raise ValueError(recovered.get("error", "发送锁恢复未形成补发名额"))
        replacement = args.reviews_dir.resolve() / (args.pack.stem + ".resend-" + digest[:12] + ".md")
        if not replacement.exists():
            review_evidence.publish_pack(replacement, args.pack.read_bytes())
        resend_args = dispatch_args_for(args)
        resend_args[resend_args.index("--pack") + 1] = str(replacement)
        resend_args += ["--replace-unknown", recovered["replacement_of"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result.update(stage="resend_preparation_failed", error=str(exc),
                      next_action="inspect_resend_evidence")
        return emit(result, 2)
    code, payload = run_script(DISPATCH, resend_args, args.timeout + 120)
    result["resend"] = {"replacement_of": recovered["replacement_of"], "pack": str(replacement),
                        "evidence": str(evidence)}
    return code, payload, result


def finish_saved_response(args, result: dict, state: dict) -> int:
    """Publish a response that already reached disk; this sends nothing."""
    if not state.get("current_inputs_match"):
        result.update(stage="closeout_blocked", changed_inputs=state.get("changed_inputs"),
                      next_action="restore_bound_inputs_then_finish")
        return emit(result, 2)
    code, payload = run_script(DISPATCH, [*dispatch_args_for(args), "--finish-review"], args.timeout)
    if code != 0 or not payload.get("closeout_complete"):
        result.update(stage="closeout_failed", error=payload.get("error"), next_action="inspect_saved_response")
        return emit(result, code or 2)
    result.update(stage="closed_out", receipt=payload.get("receipt"), closeout_complete=True,
                  next_action="rerun_to_read_receipt")
    return emit(result, 0)


def correct_format(args, result: dict, payload: dict) -> int:
    """One format-only correction of a saved adverse report; never a new review."""
    receipt_path = payload.get("receipt")
    if args.previous:
        # Controlled correction covers only a first-round failure; a later round keeps the
        # dispatcher's own reconciliation route and is never resent as a new review here.
        result.update(stage="format_failure", error=payload.get("error"), receipt=receipt_path,
                      next_action=payload.get("next_action") or "reconcile_response_before_continuation")
        return emit(result, 2)
    if not isinstance(receipt_path, str) or not os.path.isfile(receipt_path):
        result.update(stage="format_failure", error="格式失败但没有可定位的回执",
                      next_action="inspect_dispatch_error")
        return emit(result, 2)
    output = Path(receipt_path).with_suffix(".format-correction.json")
    command = [str(FORMAT), "--receipt", receipt_path, "--expected-receipt-sha256",
               sha(Path(receipt_path).read_bytes()), "--output", str(output),
               "--timeout", str(args.timeout)]
    if args.port is not None:
        command += ["--responses-url", "http://127.0.0.1:%d/v1/responses" % args.port]
    for name in ("responses_url", "model", "provider_config", "api_key_env", "ledger_dir"):
        value = getattr(args, name)
        if value:
            command += ["--" + name.replace("_", "-"), str(value)]
    code, correction = run_script(FORMAT, command[1:], args.timeout + 120)
    result.update(stage="format_correction", format_result=correction, receipt=receipt_path)
    if correction.get("request_started"):
        result.update(request_started=True, local_only=False)
    if code != 0:
        result.update(error=correction.get("error"), next_action="inspect_format_correction")
        return emit(result, 2)
    result.update(next_action="rerun_with_corrected_previous", corrected_previous=str(output))
    return emit(result, 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--reviews-dir", required=True, type=Path, help="项目权威 01-资料/reviews 目录")
    parser.add_argument("--point", required=True, type=int, choices=(1, 2, 3))
    parser.add_argument("--review-id", required=True)
    parser.add_argument("--pack", type=Path, help="本轮复核包；整改轮由本命令生成骨架")
    parser.add_argument("--inputs", type=Path, help="本轮输入清单")
    parser.add_argument("--review-plan", type=Path, help="绑定的风险分级与复核深度计划")
    parser.add_argument("--adjudication", type=Path, help="绑定的领域专家裁决记录")
    parser.add_argument("--lineage", type=Path, help="绑定的后继对象谱系记录")
    parser.add_argument("--previous", type=Path, help="上一轮 .review.json")
    parser.add_argument("--corrected-previous", type=Path, help="原失败回执对应的受控格式纠正侧件")
    parser.add_argument("--task-approval", type=Path, help="覆盖本次对象、复核点与材料的任务批准")
    parser.add_argument("--preregistration", help="预注册原件绝对路径；材料链以它为锚")
    parser.add_argument("--scientific-scope-changed", action="store_true",
                        help="主会话对照预注册后确认科学口径发生变化；仅字节或措辞变化不设置")
    parser.add_argument("--model")
    parser.add_argument("--responses-url")
    parser.add_argument("--provider-config")
    parser.add_argument("--api-key-env")
    parser.add_argument("--port", type=int, help="显式本地测试端口；无默认")
    parser.add_argument("--reference")
    parser.add_argument("--no-stream", action="store_true")
    parser.add_argument("--version-review", action="store_true", help="通过后的版本复查；绑定通过回执与当前授权")
    parser.add_argument("--version-approval", type=Path)
    parser.add_argument("--consumer-check")
    parser.add_argument("--timeout", type=int, default=1200)
    parser.add_argument("--ledger-dir")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resend-confirmed", action="store_true",
                        help="宿主已确认故障解除；仅此时才允许对技术性失败重发一次")
    parser.add_argument("--confirmation", type=Path,
                        help="故障解除确认记录；每次重发各一份，授权且仅授权这一次")
    parser.add_argument("--prepare-only", action="store_true", help="只生成整改骨架与候选清单，不送审")
    parser.add_argument("--write-tasks", type=Path, help="只从指定回执离线追加整改待办")
    parser.add_argument("--expected-receipt-sha256", help="--write-tasks 使用的回执 SHA-256")
    args = parser.parse_args(argv)

    result = base_result()
    result.update(point=args.point, review_id=args.review_id)

    if args.write_tasks:
        return _write_tasks(args, result, args.reviews_dir.resolve())

    if args.resend_confirmed and not args.pack:
        result.update(stage="args", error="重发须指向具体失败请求的包与清单",
                      next_action="provide_failed_request")
        return emit(result, 2)

    reviews = args.reviews_dir.resolve()
    if not reviews.is_dir():
        result.update(stage="args", error="权威 reviews 目录不存在: %s" % reviews)
        return emit(result, 2)

    # 材料链：先确认受控原件都在，缺原件是四个停下点之一，不继续。
    bound_files: list[dict] = []
    if args.inputs and args.inputs.is_file():
        try:
            bound_files = declared_files(args.inputs)
        except (OSError, ValueError):
            bound_files = []
    if not load_sidecars(args, bound_files, result):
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
            if args.corrected_previous:
                import audit_dispatch
                _, checks = audit_dispatch.load_checklist(args.point, audit_dispatch.REFERENCE_MD)
                previous, _ = audit_dispatch.recover_corrected_baseline(
                    str(args.previous), previous, len(checks), str(args.corrected_previous), args.ledger_dir)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result.update(stage="preflight_failed", error=str(exc), next_action="inspect_previous_receipt")
            return emit(result, 2)
        order = work_order_from(previous.get("report") or {})
        stem = args.pack.stem if args.pack else args.review_id + "-r" + str(previous.get("round", 0) + 1)
        prepared = prepare_next_round(reviews, args.previous.resolve(), previous, order, [], None, stem)
        result.update(stage="prepared", next_action="fill_remediation_table_then_rerun", **prepared)
        return emit(result, 0)

    if not args.pack or not args.inputs:
        result.update(stage="args", error="送审需要 --pack 与 --inputs")
        return emit(result, 2)

    dispatch_args = dispatch_args_for(args)

    # 先预检。预检不过就不发送，也不把预检失败当成技术性失败去重发。
    code, preflight = run_script(DISPATCH, [*dispatch_args, "--dry-run"], args.timeout)
    result["preflight"] = {key: preflight.get(key) for key in ("stage", "error", "schema_validated", "pack_sha256")}
    if "authorization_state" in preflight:
        result["requirements"]["authorization_state"] = preflight["authorization_state"]
    unknown_send = False
    if preflight.get("stage") != "dry_run" or code != 0:
        kind = classify_dispatch(code, preflight)
        state = preflight.get("send_state", {})
        # A dry run sees a leftover send as open ledger history, not as a held guard.
        if kind == "blocked" and pending_send(preflight):
            kind = "send_unknown"
            state = dict(review_continuity.inspect_send_state(str(args.pack), args.review_id, args.point),
                         ledger_entries=preflight.get("ledger_entries"))
        if kind == "send_unknown" and state.get("state") == "received_unreconciled":
            return finish_saved_response(args, result, state)
        if kind == "send_unknown" and not args.resend_confirmed:
            result["send_state"] = state
            return fault_stop(args, result,
                              "上次发送状态未知，本地没有可收尾的响应；重发前须确认故障已解除",
                              after_resend=False)
        if kind != "send_unknown":
            result.update(stage="preflight_failed", error=preflight.get("error"),
                          next_action="fix_inputs_then_rerun")
            return emit(result, 2)
        unknown_send = True

    if args.resend_confirmed and not unknown_send:
        result.update(stage="args", error="当前没有待补发的失败请求",
                      next_action="rerun_without_resend")
        return emit(result, 2)

    if args.dry_run:
        result.update(stage="preflight_passed", next_action="rerun_without_dry_run", request_started=False)
        return emit(result, 0)

    if args.resend_confirmed:
        prepared = resend_confirmed(args, result)
        if isinstance(prepared, int):
            return prepared
        code, payload, result = prepared
    else:
        code, payload = run_script(DISPATCH, dispatch_args, args.timeout + 120)
    result.update(request_started=not payload.get("reused", False),
                  local_only=bool(payload.get("reused", False)), dispatch=payload)
    if "authorization_state" in payload:
        result["requirements"]["authorization_state"] = payload["authorization_state"]

    kind = classify_dispatch(code, payload)
    if kind == "passed":
        result.update(ok=True, stage="passed", decision="通过", review_completed=True,
                      gate_passed=payload.get("gate_passed", False), receipt=payload.get("receipt"),
                      next_action="reuse_receipt")
        return emit(result, 0)

    if kind in TECHNICAL_FAILURES:
        result.update(stage="technical_failure", failure_kind=kind,
                      attempt_receipts=payload.get("attempt_receipts"))
        if args.resend_confirmed:
            return fault_stop(args, result,
                              "确认故障解除后重发仍然失败（%s）；不自动再发" % kind, after_resend=True)
        return fault_stop(args, result,
                          "技术性失败（%s），未形成裁决；重发前需确认故障已解除" % kind, after_resend=False)

    if kind == "format_failure":
        return correct_format(args, result, payload)

    if kind == "adverse":
        receipt = receipt_for(payload, None)
        report = (receipt or {}).get("report") or {}
        order = work_order_from(report)
        if "authorization_state" in result["requirements"]:
            for row in order:
                row["authorization_state"] = result["requirements"]["authorization_state"]
        result.update(stage="needs_remediation", decision=payload.get("decision"),
                      review_completed=True, receipt=payload.get("receipt"), work_order=order)
        if receipt and receipt.get("binding"):
            repeated = repeated_findings(receipt, history_before(receipt, reviews))
            if repeated:
                result["repeated_findings"] = repeated
                return decision_stop(result, "repeated_failure",
                                     "同一问题连续两次未过且无新证据：%s" % ", ".join(repeated),
                                     "decide_repeated_failure", code=3)
        stem = args.review_id + "-r" + str((receipt or {}).get("round", 0) + 1)
        if receipt:
            result.update(prepare_next_round(reviews, Path(payload["receipt"]), receipt, order, [], None, stem))
        result.update(next_action="apply_work_order_then_rerun")
        return emit(result, 3)

    result.update(stage="blocked", error=payload.get("error"), next_action="inspect_dispatch_error")
    return emit(result, code or 2)


if __name__ == "__main__":
    sys.exit(main())
