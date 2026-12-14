"""audit_dispatch.py -- 把 research-session 复核包送审到独立模型，去掉人工搬运。

通道：显式配置的 Responses provider（CLI、环境变量或 JSON 文件）。
      URL 与模型无隐式默认；凭据只从指定环境变量读入进程内存，不写入回执或日志。

纪律：
  - 包正文一经生成不改：只**追加**结论段，写回后复验前缀字节逐位一致；
  - fail-closed：通道失败 / 包不可读 / 必查项取不到 / 无明确总体裁决 -> exit 2
    （「复核未完成」），绝不当作通过；
  - **不做直连兜底**：不得因本地不可用自动改走外部直连 API。

本脚本只产出**审查意见**，不是证据、不改变证据层级。

用法（Git Bash）：
  python audit_dispatch.py --pack <包绝对路径> --point 1 --inputs <清单JSON> [--previous <回执>]
  python audit_dispatch.py --probe

退出码：0 = 当前绑定版本通过；3 = 待整改/不通过；2 = 未完成。
"""
import argparse
import datetime
import json
import os
import re
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from typing import Any, NoReturn

from research_session import run_manifest as run_manifest
from research_session.core.jsonio import emit_json
from research_session.core.result import Result
from research_session.review import evidence as review_evidence
from research_session.review import ledger as review_ledger
from research_session.review import local as review_local
from research_session.review import maintenance as review_maintenance
from research_session.review import plan as review_plan
from research_session.review import publication as review_publication
from research_session.review import reader as review_receipt
from research_session.review import rules as review_rules
from research_session.review import transport as review_transport
from research_session.review.baseline import cycle_of
from research_session.review.inputs import dispatch_inputs
from research_session.review.plan import POINT_MODEL, REVIEW_REASONING_EFFORT
from research_session.review.plan import ReviewPack as _ReviewPack
from research_session.review.publication import (
    RETRY_ATTEMPTS,
    review_result,
    save_terminal_response,
)
from research_session.review.reader import (
    load_receipt,
    open_bytes,
    parse_review,
    review_contract,
    sha256_hex,
)
from research_session.review.rules import (
    REFERENCE_MD,
    build_prompt,
    load_checklist,
    same_review_binding,
)
from research_session.review.transport import (
    ProviderNotConfigured,
    configured_route,
    extract_text,
    has_failed_response,
    http_get_models,
    log,
    provider_api_key,
    redact_response_body,
    request_with_deadline,
    responses_route,
    upstream_diagnostic,
)

DEFAULT_TIMEOUT = 1200
DEFAULT_MAX_OUTPUT_TOKENS = 32768
VERDICTS = ("不放行", "修改后放行", "放行")
DECISIONS = review_receipt.DECISIONS
FINDING_FIELDS = review_receipt.FINDING_FIELDS
FINDING_KINDS = review_receipt.FINDING_KINDS
CLOSURE_STATES = review_receipt.CLOSURE_STATES
validate_first_review = review_receipt.validate_first_review
inspect_receipt = review_receipt.inspect_receipt
verify_local_edits = review_local.verify_local_edits
provider_config = review_transport.provider_config
NoRedirect = review_transport.NoRedirect
ResponseReadError = review_transport.ResponseReadError
ResponseDeadlineError = review_transport.ResponseDeadlineError

_INPUT_ERRORS = (ValueError, OSError, KeyError, TypeError)


class Emitted(SystemExit):
    """A completed JSON emission; carries the result without a global lookup."""

    def __init__(self, result, code):
        super().__init__(code)
        self.result = result


def emit(obj, code) -> NoReturn:
    obj.setdefault("review_completed", False)
    obj.setdefault("gate_passed", False)
    obj.setdefault("decision", "未完成")
    obj.setdefault("review_counted", False)
    obj.setdefault("request_started", False)
    obj.setdefault("disposition", "local_validation_only" if obj.get("local_only") or obj.get("dry_run") else "incomplete_stop")
    emit_json(obj, ensure_ascii=True, sort_keys=True)
    raise Emitted(dict(obj), code)


def _fail(stage, error, **details) -> NoReturn:
    failure = Result.failure(stage, str(error), details)
    emit(failure.envelope(), failure.exit_code())


@contextmanager
def _validation(stage, **details):
    try:
        yield
    except _INPUT_ERRORS as exc:
        _fail(stage, exc, **details)


def optional_responses_route(args, model):
    return review_transport.optional_responses_route(args, model, resolve_route=responses_route)


def responses_post(route, token, timeout, prompt, max_output_tokens, stream, reasoning_effort=None):
    return review_transport.responses_post(route, token, timeout, prompt, max_output_tokens, stream,
                                           reasoning_effort, request=request_with_deadline)


def retrieve_interrupted_response(route, token, timeout, raw):
    return review_transport.retrieve_interrupted_response(route, token, timeout, raw,
                                                          request=request_with_deadline)


def http_post_responses(port, timeout, model, prompt, max_output_tokens, stream=True, reasoning_effort=None):
    route = {"url": f"http://127.0.0.1:{port}/v1/responses", "wire_model": model}
    return responses_post(route, None, timeout, prompt, max_output_tokens, stream, reasoning_effort)


post_with_retry = http_post_responses


def parse_verdict(text):
    lines = re.findall(r"^\s*总体裁决\s*[:：]\s*(\S+)\s*$", text, re.MULTILINE)
    if len(lines) == 1 and lines[0] in VERDICTS:
        return lines[0], True
    return "未识别", False


def rules_binding(reference: str):
    return review_rules.rules_binding(reference, load_checklist, build_prompt)


def make_binding(args, model: str, body_sha: str, *, for_send: bool = True, sent_at=None):
    return review_plan.make_binding(args, model, body_sha, for_send=for_send, sent_at=sent_at,
                                    rules=rules_binding, optional_route=optional_responses_route)


def parse_command(argv=None):
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--pack", help="复核包绝对路径")
    ap.add_argument("--point", type=int, choices=(1, 2, 3), help="复核点 1/2/3")
    ap.add_argument("--model", help="显式审计模型；实际发送无默认")
    ap.add_argument("--transport", choices=("responses",), default="responses", help="唯一在线传输契约")
    ap.add_argument("--provider-config", help="Responses provider JSON；凭据只允许环境变量")
    ap.add_argument("--responses-url", help="显式 Responses 端点")
    ap.add_argument("--api-key-env", help="凭据环境变量名；默认 RESEARCH_SESSION_API_KEY")
    ap.add_argument("--port", type=int, default=None, help="显式本地测试端口；无默认")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="单次发送整体截止时间（秒）")
    ap.add_argument("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    ap.add_argument("--reference", default=REFERENCE_MD, help="必查项真源 md")
    ap.add_argument("--inputs", help="受控文件 JSON 清单：review_id 与 files[{path,sha256}]")
    ap.add_argument("--review-id", help="调用方预期的 inputs.review_id")
    ap.add_argument("--expected-inputs-sha256", help="调用方预检时锁定的输入清单 SHA-256")
    ap.add_argument("--previous", help="上一轮 .review.json；整改复核必填")
    ap.add_argument("--task-approval", help="覆盖本次项目、对象和复核点的授权记录")
    ap.add_argument("--version-review", action="store_true", help="同一对象通过后的新版首审")
    ap.add_argument("--version-approval", help="绑定上一通过回执的版本复核授权")
    ap.add_argument("--dry-run", action="store_true", help="组装 prompt 但不发送")
    ap.add_argument("--finish-review", action="store_true", help="从已保存响应完成本地发布")
    ap.add_argument("--lint-pack", action="store_true", help="只离线核对包内源码字节与验证记录")
    ap.add_argument("--validate-report", help="仅离线校验原始裁决 JSON 或历史 .review.json")
    ap.add_argument("--verify-local-edits", metavar="RECEIPT", help="离线核对首审预定修改")
    ap.add_argument("--expected-receipt-sha256", help="首次送审结果中已独立留存的回执摘要")
    ap.add_argument("--show-contract", action="store_true", help="显示当前合同/必需字段/完整模板")
    ap.add_argument("--no-stream", action="store_true", help="关闭流式（默认流式）")
    ap.add_argument("--probe", action="store_true", help="只探活 GET /v1/models")
    ap.add_argument("--ledger-dir", help="复核台账目录；默认 ~/.agents/state/research-review")
    ap.add_argument("--ledger-backfill", metavar="ROOT", help="扫描项目并回填复核台账")
    for retired in ("--unattended-state", "--unattended-action"):
        ap.add_argument(retired, help=argparse.SUPPRESS)
    return ap.parse_args(argv)


def _dispatch_main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = parse_command(argv)
    if args.unattended_state is not None or args.unattended_action is not None:
        _fail("unattended", "offline controller retired", request_started=False)
    if args.probe and (args.dry_run or args.finish_review):
        _fail("args", "provider probe cannot be combined with a local operation")
    if args.finish_review and (not args.pack or not args.point or not args.inputs or args.dry_run
                               or args.ledger_backfill or args.probe or args.lint_pack
                               or args.validate_report or args.show_contract
                               or args.verify_local_edits or args.expected_receipt_sha256):
        _fail("args", "--finish-review requires original send arguments")
    if args.version_review and not args.previous:
        _fail("args", "version review needs --previous")
    if args.version_approval and not args.version_review:
        _fail("args", "--version-approval is only for --version-review")
    if args.task_approval and args.ledger_backfill:
        _fail("args", "task continuation cannot mix maintenance or backfill")
    if args.verify_local_edits is not None or args.expected_receipt_sha256 is not None:
        try:
            emit(review_local.local_edits_result(args), 0)
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
            _fail("verify_local_edits", exc, local_only=True, local_release_ready=False)
    if args.timeout <= 0:
        _fail("args", "timeout须为正")
    if args.max_output_tokens <= 0:
        _fail("args", "输出cap须为正")

    review_maintenance.dispatch_backfill(args, emit)

    if args.lint_pack:
        with _validation("pack_lint", local_only=True):
            if not args.pack:
                raise ValueError("--lint-pack须提供--pack和--inputs")
            lint = review_evidence.lint_pack(open_bytes(args.pack), dispatch_inputs(args), pack_path=args.pack)
            emit({"ok": False, "stage": "pack_lint", "local_only": True, "pack_lint": lint}, 0)

    if args.validate_report or args.show_contract:
        with _validation("local_validation", local_only=True, schema_validated=False):
            emit(review_local.local_validation_result(args), 0)

    if args.probe:
        try:
            route = responses_route(args, args.model)
            models_url = route["url"][:-len("responses")] + "models"
            status, raw = http_get_models(models_url, min(args.timeout, 30), provider_api_key(route))
        except ProviderNotConfigured:
            _fail("probe", "provider_not_configured", request_started=False)
        except Exception as exc:
            _fail("probe", f"{type(exc).__name__}: {exc}")
        try:
            rows = json.loads(raw).get("data") or []
            ids = [row["id"] for row in rows if isinstance(row, dict) and row.get("id")]
        except Exception:
            ids = []
        emit({"ok": status == 200, "stage": "probe", "status": status, "models": ids},
             0 if status == 200 else 2)

    if not args.pack or not args.point:
        _fail("args", "--pack 与 --point 均为必填")

    if args.dry_run:
        return _run_review(args)
    if not args.inputs:
        _fail("args", "实际送审须 --inputs")
    return _guarded_send(args)


def _review_model(args):
    try:
        if args.dry_run:
            route = optional_responses_route(args, args.model)
            return route["wire_model"] if route else (
                args.model or os.environ.get("RESEARCH_SESSION_MODEL") or POINT_MODEL[args.point])
        resolve = configured_route if args.finish_review else responses_route
        return resolve(args, args.model)["wire_model"]
    except Exception as exc:
        if not args.dry_run and not isinstance(exc, ProviderNotConfigured):
            raise
        _fail("provider", exc if args.dry_run else "provider_not_configured", request_started=False)


def _read_review_pack(args):
    try:
        original = open_bytes(args.pack)
    except Exception as exc:
        _fail("read_pack", f"{type(exc).__name__}: {exc}")
    try:
        title, items = load_checklist(args.point, args.reference)
    except Exception as exc:
        _fail("checklist", exc)
    return _ReviewPack(original, "", sha256_hex(original), title, items)


def _review_scope(args, *, bind_inputs=None):
    if not args.inputs:
        return None
    with _validation("review_scope"):
        scope = review_ledger.validate_scope(args.pack, bind_inputs if bind_inputs is not None else dispatch_inputs(args))
        if review_ledger.is_offline_fixture_path(args.pack):
            raise ValueError("v4 合成项目不得使用正式发送入口" if bind_inputs is not None else "v4 合成项目不得使用普通预检或发送入口")
        return scope


def _receipt_binding(args, receipt):
    binding = receipt["binding"]
    return make_binding(args, binding["model"], binding["pack_sha256"], for_send=False,
                        sent_at=review_evidence.receipt_send_time(receipt))


def _publish_saved(args, scope, receipt, *, recovering=False) -> str:
    try:
        return review_publication.publish_review(
            args, scope, receipt, lambda saved: _receipt_binding(args, saved), recovering=recovering)
    except review_publication.RegistrationError as exc:
        _fail("ledger", exc, response_received=True, request_started=not recovering,
              receipt=receipt["pack"]["path"] + ".review.json")
    except _INPUT_ERRORS as exc:
        _fail("append", exc, response_received=True, request_started=not recovering,
              terminal_response=receipt["terminal_response"]["path"])


def _finish_saved(args, scope, receipt) -> NoReturn:
    path = _publish_saved(args, scope, receipt, recovering=True)
    if args.finish_review:
        emit({"ok": False, "stage": "review_closeout", "local_only": True,
              "receipt": path, "closeout_complete": True}, 0)
    emit(*review_result(receipt, path, reused=True))


def _receipt_registered(args, path):
    digest = review_ledger.sha256_file(path)
    return any(row.get("receipt") == path and row.get("receipt_sha256") == digest
               for row in review_ledger.read_entries(args.ledger_dir))


def _reuse_receipt(args, scope, binding, pack, receipt, path):
    if not same_review_binding(binding, receipt["binding"]):
        raise ValueError("审查对象、包字节或受控证据已变化；不得复用旧裁决")
    body = pack.original
    review_evidence.lint_pack(body, binding, pack_path=args.pack)
    if args.dry_run:
        emit({"ok": False, "dry_run": True, "stage": "dry_run",
              "receipt": os.path.abspath(path), "reused": False}, 0)
    receipt_raw = open_bytes(path)
    current_receipt = json.loads(receipt_raw)
    if review_receipt.comparable_receipt(current_receipt) != review_receipt.comparable_receipt(receipt):
        raise ValueError("review receipt changed before reuse")
    review_receipt.validate_receipt_data(current_receipt, len(pack.items))
    emit(*review_result(receipt, path, reused=True))


def _stop_if_blocked(reason):
    if reason is not None:
        stage, message, details = reason
        _fail(stage, message, **details)


def _preview_history(args, scope, binding):
    try:
        return review_ledger.preview_summary(args.ledger_dir, scope, binding["review_id"], binding["point"])
    except review_ledger.HistoryReconciliationError as exc:
        _fail("review_history", exc)


def _run_review(args):
    from research_session.review import task as review_task

    model = _review_model(args)
    pack = _read_review_pack(args)
    scope = _review_scope(args)
    receipt_path = os.path.abspath(args.pack) + ".review.json"
    count = len(pack.items)
    task_history = ledger_summary = None
    try:
        if not pack.original.strip():
            raise ValueError("复核包为空")
        if os.path.exists(receipt_path):
            cached = load_receipt(receipt_path, count)
            if cached.get("unattended"):
                raise ValueError("离线夹具回执不复用为普通或本轮复核结果")
            if pack.digest != cached["pack"]["after_sha256"]:
                raise ValueError("当前包与回执不符，不得复用旧裁决")
            current = make_binding(args, model, sha256_hex(pack.original[:cached["pack"]["before_bytes"]]), for_send=False,
                                   sent_at=review_evidence.receipt_send_time(cached))
            if review_ledger.norm_path(cached["pack"]["path"]) != review_ledger.norm_path(args.pack):
                raise ValueError("receipt belongs to a different package")
            if (not args.dry_run and cached.get("terminal_response")
                    and not _receipt_registered(args, receipt_path)):
                return _finish_saved(args, scope, cached)
            if args.finish_review:
                emit({"ok": False, "stage": "review_closeout", "local_only": True,
                      "receipt": receipt_path, "closeout_complete": True}, 0)
            return _reuse_receipt(args, scope, current, pack, cached, receipt_path)
        saved = review_publication.saved_receipt(args, pack.original, lambda draft: _receipt_binding(args, draft))
        if saved:
            if args.dry_run:
                emit({"ok": False, "dry_run": True, "stage": "dry_run", "schema_validated": True,
                      "pack_sha256": saved["binding"]["pack_sha256"], "saved_response": True}, 0)
            return _finish_saved(args, scope, saved)
        if args.finish_review:
            raise ValueError("no valid saved response for this package")
        with _validation("read_pack"):
            pack = pack._replace(text=pack.original.decode("utf-8"))
        binding = make_binding(args, model, pack.digest)
        if scope is None:
            raise ValueError("实际送审须 --inputs")
        if args.dry_run:
            task_history, ledger_summary = _preview_history(args, scope, binding)
        prior = review_plan.select_predecessor(args, scope, binding, pack, _reuse_receipt)
        if ledger_summary is not None and not args.previous:
            blocked = review_ledger.initial_review_block(ledger_summary)
            if blocked:
                _stop_if_blocked(blocked["reason"])
        review_plan.validate_before_prompt(args, binding, prior, ledger_summary)
    except review_task.InactiveAuthorization as exc:
        _fail("binding", exc, authorization_state=exc.state)
    except _INPUT_ERRORS as exc:
        _fail("binding", exc)

    with _validation("pack_lint", local_only=True):
        prompt, pack_lint = review_plan.prepare_prompt(args, scope, binding, pack, prior.baseline, task_history, build_prompt)
    if args.dry_run:
        return _emit_preview(args, scope, binding, prior, ledger_summary, count, prompt, pack_lint)
    return _send_review(args, scope, binding, pack, prompt, pack_lint, prior)


def _emit_preview(args, scope, binding, prior, ledger_summary, count, prompt, pack_lint):
    previous, baseline = prior
    first_review = binding.get("first_review") if not baseline else None
    contract = review_contract(count, baseline, binding.get("disputes"), first_review=first_review)
    parse_review(json.dumps(contract["response_template"], ensure_ascii=False), count, baseline,
                 binding.get("disputes"), first_review=first_review)
    fd, path = tempfile.mkstemp(prefix="audit-prompt-", suffix=".txt")
    with os.fdopen(fd, "wb") as fh:
        fh.write(prompt.encode("utf-8"))
    result = {
        "ok": False, "dry_run": True, "stage": "dry_run", "schema_validated": True,
        "reasoning_effort_requested": REVIEW_REASONING_EFFORT, "model": binding["model"],
        "provider": binding.get("route", {}).get("provider", "responses"),
        "point": args.point, "cycle": cycle_of(previous) if previous else 1, "checklist_count": count,
        "pack_sha256": binding["pack_sha256"], "prompt_chars": len(prompt), "prompt_path": path,
        "binding": binding, "pack_lint": pack_lint, "contract": contract,
        "output_budget": {"first_cap": args.max_output_tokens, "truncation_retry_cap": None,
                          "http_attempt_limit_per_send": RETRY_ATTEMPTS},
        "ledger": {"path": review_ledger.ledger_path(args.ledger_dir),
                   "project_id": scope["project_id"], "project_root": scope["project_root"],
                   "history_count": len((ledger_summary or {}).get("group", [])),
                   "canonical_receipts": len((ledger_summary or {}).get("canonical_receipts", [])),
                   "coverage_complete": True, "coverage_review_complete": True},
    }
    if binding.get("task_approval"):
        result["authorization_state"] = "active"
        if baseline:
            result["continuation_inputs"] = {
                "pack": os.path.abspath(args.pack), "previous": os.path.abspath(args.previous),
                "inputs": os.path.abspath(args.inputs), "inputs_sha256": args.expected_inputs_sha256,
                "timeout": args.timeout}
    emit(result, 0)


def _response_failure(status, raw, diagnostic, transport_info) -> dict[str, Any] | None:
    if status is None:
        return {"stage": "transport", "failure_kind": "transport",
                "error": "transport error: %s" % transport_info["error_type"], **transport_info}
    if status != 200:
        return {"stage": "upstream", "failure_kind": "http_error", "status": status, "error": "上游 HTTP 请求失败"}
    if has_failed_response(raw):
        truncated = diagnostic.get("reason") == "max_output_tokens"
        return {"stage": "upstream", "failure_kind": "response_truncated" if truncated else "response_incomplete",
                "error": "上游响应未形成完整裁决；不是科学否决"}
    if not extract_text(raw):
        return {"stage": "empty_text", "failure_kind": "empty_text",
                "error": "上游返回中没有可提取的文本", "raw_bytes": len(raw.encode("utf-8"))}
    return None


def _claim_review(args, scope, binding, pack, cycle):
    with _validation("verify_binding", attempt_receipts=[]):
        if make_binding(args, binding["model"], pack.digest) != binding:
            raise ValueError("发送前输入/规则发生变化")
        if open_bytes(args.pack) != pack.original:
            raise ValueError("发送前复核包发生变化")
        review_evidence.lint_pack(pack.original, binding, pack_path=args.pack)
    try:
        claim = review_ledger.claim_send(
            args.ledger_dir, scope, binding, args.pack, cycle,
            options=review_ledger.ClaimOptions(
                allow_existing_receipt=bool(args.previous),
                previous_path=args.previous,
                version_review=args.version_review,
                task_timeout=args.timeout,
                task_approval=args.task_approval,
            ))
    except _INPUT_ERRORS as exc:
        _fail("ledger", "复核台账认领失败，未发送: %s" % exc)
    if not claim["claimed"]:
        _stop_if_blocked(claim["reason"])
    entry = claim["entry"]
    try:
        sent_at = datetime.datetime.now(datetime.timezone.utc)
        if make_binding(args, binding["model"], pack.digest, sent_at=sent_at) != binding or open_bytes(args.pack) != pack.original:
            raise ValueError("review inputs changed after claim")
    except _INPUT_ERRORS as exc:
        _fail("verify_binding", exc)
    return entry, sent_at


def _send_review(args, scope, binding, pack, prompt, pack_lint, prior):
    previous = prior.previous
    route = binding["route"]
    model, provider = binding["model"], route.get("provider", "responses")
    log("point=%d model=%s provider=%s stream=%s" % (args.point, model, provider, not args.no_stream))
    cycle_value = cycle_of(previous) if previous else 1
    entry, sent_at = _claim_review(args, scope, binding, pack, cycle_value)
    claimed_intent_id, revision_value = entry["intent_id"], entry.get("revision", 1)
    transport_info = {}
    response_credential = None
    try:
        response_credential = provider_api_key(route)
        status, raw = responses_post(route, response_credential, args.timeout, prompt,
                                     args.max_output_tokens, not args.no_stream, REVIEW_REASONING_EFFORT)
    except Exception as exc:
        status, raw = None, getattr(exc, "partial_response", "")
        transport_info = {"error_type": getattr(exc, "error_type", type(exc).__name__),
                          "received_bytes": getattr(exc, "received_bytes", 0)}
    diagnostic = upstream_diagnostic(raw)
    failure = _response_failure(status, raw, diagnostic, transport_info)
    if failure and (failure["failure_kind"] in {"transport", "response_incomplete"}
                    or status in {408, 409, 499} or status is not None and 500 <= status <= 599):
        recovered, lookup = retrieve_interrupted_response(route, response_credential, args.timeout, raw)
        if recovered is not None:
            raw, failure = recovered, None
        else:
            failure["delivery_lookup"] = lookup
    if failure:
        failure.update({"ok": False, "upstream": diagnostic, "model": model, "provider": provider,
                        "intent_id": claimed_intent_id, "guard_id": claimed_intent_id, "cycle": cycle_value,
                        "disposition": "response_incomplete" if failure["failure_kind"] == "response_truncated" else "incomplete_stop"})
        if "version" in binding:
            failure["revision"] = revision_value
        emit(dict(failure, retryable=True, request_started=True), 2)

    saved_body = redact_response_body(raw, response_credential)
    receipt = review_publication.draft_receipt(
        args, binding, pack, prior, entry, sent_at, saved_body, pack_lint)
    if receipt["report"] is None:
        _fail("report", receipt["error"], failure_kind="format_failure", request_started=True, retryable=True)
    with _validation("response_evidence", response_received=True, response_saved=False,
                     next_action="preserve_send_evidence_reconcile_existing_request_no_automatic_resubmit"):
        receipt["terminal_response"] = save_terminal_response(args.pack, binding, raw, saved_body, receipt)

    receipt_path = _publish_saved(args, scope, receipt)
    result, code = review_result(receipt, receipt_path)
    result.update({"reasoning_effort_requested": REVIEW_REASONING_EFFORT, "model": model,
                   "provider": binding.get("route", {}).get("provider", "responses"),
                   "point": args.point, "pack": args.pack,
                   "pack_sha256": pack.digest, "appended_chars": len(receipt["pack"]["appendix"]),
                   "request_started": True})
    emit(result, code)


def _guarded_send(args):
    _review_model(args)
    try:
        inputs = dispatch_inputs(args)
    except _INPUT_ERRORS as exc:
        _fail("send_inputs", exc)
    scope = _review_scope(args, bind_inputs=inputs)
    if scope is None:
        _fail("review_scope", "missing review inputs")
    args.review_id = inputs["review_id"]
    with ExitStack() as stack:
        try:
            stack.enter_context(review_ledger.review_lock(args.ledger_dir, scope, args.review_id, args.point, args.pack))
        except (OSError, ValueError) as exc:
            _fail("ledger", "无法取得复核发送锁: %s" % exc, request_started=False)
        return _run_review(args)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    started = run_manifest.started_at()
    try:
        return _dispatch_main(argv)
    except Emitted as stopped:
        code = stopped.code if isinstance(stopped.code, int) else 2
        if (stopped.result.get("stage") != "verify_local_edits" and "--dry-run" not in argv
                and not stopped.result.get("retryable")):
            run_manifest.record_run(stopped.result, code, started)
        raise


if __name__ == "__main__":
    main()
