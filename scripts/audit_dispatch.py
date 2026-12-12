# -*- coding: utf-8 -*-
"""audit_dispatch.py -- 把 research-session 复核包送审到独立模型，去掉人工搬运。

通道：显式配置的 Responses provider（CLI、环境变量或 JSON 文件）。
      URL 与模型无隐式默认；凭据只从指定环境变量读入进程内存，不写入回执或日志。

纪律：
  - 包正文一经生成不改：只**追加**结论段，写回后复验前缀字节逐位一致；
  - fail-closed：通道失败 / 包不可读 / 必查项取不到 / 无明确总体裁决 -> exit 2
    （「复核未完成」），绝不当作通过；
  - **不做直连兜底**：不得因本地不可用自动改走外部直连 API。
    代理不可用时停下并如实报告，不擅自改道。

本脚本只产出**审查意见**，不是证据、不改变证据层级；拿到「放行」也**不**构成
自动推进登记或对外定稿的授权（见 autonomy-bounds.md「必须停下」表）。

用法（Git Bash）：
  python audit_dispatch.py --pack <包绝对路径> --point 1 --inputs <清单JSON> [--previous <回执>]
  python audit_dispatch.py --probe

退出码：0 = 当前绑定版本通过；3 = 待整改/不通过；2 = 未完成。
实际送审须 --inputs；整改复核须 --previous <上一轮 .review.json>。
stdout 只输出一行 ASCII 转义 JSON；过程信息走 stderr。
"""
import argparse
import datetime
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from typing import Any, NoReturn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import review_continuity
import review_evidence
import review_evidence_context
import review_ledger
import review_local
import review_maintenance
import review_plan
from review_plan import POINT_MODEL, REVIEW_REASONING_EFFORT, ReviewPack as _ReviewPack
import review_publication
import review_receipt
import review_rules
import review_transport
import review_version
import run_manifest
from review_baseline import (
    _cycle_suffix, _read_predecessor, cycle_of, derived_cycle_root, normalized_format_report,
    recover_corrected_baseline, recover_format_baseline, related_receipts, validate_format_correction,
)
from review_inputs import _parse_inputs, _verify_inputs, dispatch_inputs, load_inputs
from review_continuity import first_review_routes
from review_local import read_saved_report, verify_local_edits
from review_publication import (
    RETRY_ATTEMPTS, POINT_TIER, _append_verified, _guard_path, _publish_bytes, receipt_bytes, review_result, save_failed_attempt,
    save_terminal_response, stage_receipt,
)
from review_receipt import (
    decode_report, inspect_receipt, load_receipt, normalize_report_wrappers, open_bytes, parse_review, receipt_context,
    review_contract, sha256_hex, validate_first_review_scope,
)
from review_rules import (
    LEGACY_FORMAT_RULES_SHA256, REFERENCE_MD, _COMPATIBILITY, _REFERENCES, build_prompt,
    load_checklist, same_review_binding,
)
from review_transport import (
    ProviderNotConfigured, _configured_route, _request_with_deadline, extract_text, has_failed_response,
    http_get_models, log, provider_api_key, redact_response_body, responses_route, upstream_diagnostic,
)

__all__ = (
    'CLOSURE_STATES', 'DECISIONS', 'DEFAULT_MAX_OUTPUT_TOKENS', 'DEFAULT_PORT', 'DEFAULT_TIMEOUT',
    'FINDING_FIELDS', 'FINDING_KINDS', 'GUARD_INSTANCE', 'LAST_EMITTED', 'LEGACY_FORMAT_RULES_SHA256',
    'NoRedirect', 'POINT_MODEL', 'POINT_TIER', 'RECEIPT_PUBLISHED', 'REFERENCE_MD', 'REQUEST_STARTED',
    'RETRY_ATTEMPTS', 'REVIEW_REASONING_EFFORT', 'ResponseDeadlineError', 'ResponseReadError', 'VERDICTS',
    '_COMPATIBILITY', '_REFERENCES', '_cycle_suffix', '_parse_inputs', '_publish_bytes', 'review_version',
    '_read_predecessor', 'review_contract', 'load_receipt', 'parse_review', 'sha256_hex', 'open_bytes',
    '_request_with_deadline', '_verify_inputs', 'build_prompt', 'compatible_rules_transition', 'cycle_of',
    'decode_report', 'inspect_receipt', 'derived_cycle_root', 'dispatch_inputs', 'emit', 'finish_review', 'first_review_routes',
    'http_post_responses', 'load_checklist', 'load_inputs', 'main', 'make_binding',
    'normalize_report_wrappers', 'normalized_format_report', 'optional_responses_route', 'parse_command',
    'parse_verdict', 'post_with_retry', 'read_current_provider', 'read_saved_report', 'receipt_bytes',
    'receipt_context', 'recover_corrected_baseline', 'recover_format_baseline', 'related_receipts',
    'responses_post', 'retrieve_interrupted_response', 'review_evidence_context', 'review_result',
    'rules_binding', 'same_review_binding', 'save_failed_attempt', 'save_terminal_response', 'socket',
    'stage_receipt', 'urllib', 'validate_first_review', 'validate_first_review_scope',
    'validate_format_correction', 'verify_local_edits',
)


DEFAULT_PORT = None
DEFAULT_TIMEOUT = 1200
DEFAULT_MAX_OUTPUT_TOKENS = 32768
VERDICTS = ("不放行", "修改后放行", "放行")
# Legacy callers import these symbols directly from audit_dispatch.
DECISIONS = review_receipt.DECISIONS
FINDING_FIELDS = review_receipt.FINDING_FIELDS
FINDING_KINDS = review_receipt.FINDING_KINDS
CLOSURE_STATES = review_receipt.CLOSURE_STATES
validate_first_review = review_receipt.validate_first_review
_provider_config = review_transport._provider_config
socket = review_transport.socket
urllib = review_transport.urllib
NoRedirect = review_transport.NoRedirect
ResponseReadError = review_transport.ResponseReadError
ResponseDeadlineError = review_transport.ResponseDeadlineError

LAST_EMITTED: dict[str, Any] = {}
_INPUT_ERRORS = (ValueError, OSError, KeyError, TypeError)


def emit(obj, code) -> NoReturn:
    obj.setdefault("review_completed", False)
    obj.setdefault("gate_passed", False)
    obj.setdefault("decision", "未完成")
    obj.setdefault("review_counted", False)
    obj.setdefault("request_started", REQUEST_STARTED)
    obj.setdefault("disposition", "local_validation_only" if obj.get("local_only") or obj.get("dry_run") else "incomplete_stop")
    LAST_EMITTED.clear()
    LAST_EMITTED.update(obj)
    sys.stdout.write(json.dumps(obj, ensure_ascii=True, sort_keys=True) + "\n")
    sys.stdout.flush()
    sys.exit(code)


def _fail(stage, error, **details) -> NoReturn:
    emit({"ok": False, "stage": stage, "error": str(error), **details}, 2)


@contextmanager
def _validation(stage, **details):
    try:
        yield
    except _INPUT_ERRORS as exc:
        _fail(stage, exc, **details)


def read_current_provider():
    """兼容本地预检的探测点；公开版不读取任何隐式宿主 provider 配置。"""
    return "explicit-responses"


def optional_responses_route(args, model):
    return review_transport.optional_responses_route(args, model, resolve_route=responses_route)


def responses_post(route, token, timeout, prompt, max_output_tokens, stream, reasoning_effort=None):
    return review_transport.responses_post(route, token, timeout, prompt, max_output_tokens, stream,
                                           reasoning_effort, request=_request_with_deadline)


def retrieve_interrupted_response(route, token, timeout, raw):
    return review_transport.retrieve_interrupted_response(route, token, timeout, raw,
                                                          request=_request_with_deadline)


def http_post_responses(port, timeout, model, prompt, max_output_tokens, stream=True, reasoning_effort=None):
    """Compatibility entry for explicit loopback fixtures."""
    route = {"url": f"http://127.0.0.1:{port}/v1/responses", "wire_model": model}
    return responses_post(route, None, timeout, prompt, max_output_tokens, stream, reasoning_effort)


REQUEST_STARTED = False
RECEIPT_PUBLISHED = False
GUARD_INSTANCE = None


post_with_retry = http_post_responses


def parse_verdict(text):
    """旧调用方兼容入口；不再用关键词子串推断通过。主流程另验 JSON 合同。"""
    lines = re.findall(r"^\s*总体裁决\s*[:：]\s*(\S+)\s*$", text, re.MULTILINE)
    if len(lines) == 1 and lines[0] in VERDICTS:
        return lines[0], True
    return "未识别", False


def rules_binding(reference: str):
    return review_rules.rules_binding(reference, load_checklist, build_prompt)


def compatible_rules_transition(previous_hash, current_binding, *, action=None):
    return review_rules.compatible_rules_transition(previous_hash, current_binding, action=action, read=open_bytes)


def finish_review(args, scope, binding, pack_bytes, checklist_count):
    return review_publication.finish_review(args, scope, binding, pack_bytes, checklist_count,
                                            make_binding, stage_receipt)


def make_binding(args: argparse.Namespace, model: str, body_sha: str, *, for_send: bool = True, sent_at=None):
    return review_plan.make_binding(args, model, body_sha, for_send=for_send, sent_at=sent_at,
                                    rules=rules_binding, optional_route=optional_responses_route)


def parse_command():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--pack", help="复核包绝对路径")
    ap.add_argument("--point", type=int, choices=(1, 2, 3), help="复核点 1/2/3")
    ap.add_argument("--model", help="显式审计模型；实际发送无默认")
    ap.add_argument("--transport", choices=("responses",), default="responses", help="唯一在线传输契约；不自动切换")
    ap.add_argument("--provider-config", help="Responses provider JSON；凭据只允许环境变量")
    ap.add_argument("--responses-url", help="显式 Responses 端点，例如 https://provider.example/v1/responses")
    ap.add_argument("--api-key-env", help="凭据环境变量名；默认 RESEARCH_SESSION_API_KEY")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="显式本地测试端口；无默认")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="单次发送的整体截止时间（秒，默认1200）；超时不自动重发")
    ap.add_argument("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    ap.add_argument("--retry-truncated-tokens", type=int, help=argparse.SUPPRESS)
    for retired in ("--unattended-state", "--unattended-action"):
        ap.add_argument(retired, help=argparse.SUPPRESS)
    ap.add_argument("--reference", default=REFERENCE_MD, help="必查项真源 md")
    ap.add_argument("--inputs", help="受控文件 JSON 清单：review_id 与 files[{path,sha256}]")
    ap.add_argument("--review-id", help="调用方预期的 inputs.review_id")
    ap.add_argument("--expected-inputs-sha256", help="调用方预检时锁定的输入清单 SHA-256")
    ap.add_argument("--previous", help="上一轮 .review.json；整改复核必填")
    ap.add_argument("--new-cycle", help="已移除；使用 --previous 沿原复核记录继续")
    ap.add_argument("--task-approval", help="自主/无人值守任务批准记录；同一ID累计整改，不开新周期")
    ap.add_argument("--version-review", action="store_true", help="同一对象通过后的新版首审；不继承旧通过")
    ap.add_argument("--version-approval", help="绑定上一通过回执的追加版本复核授权")
    ap.add_argument("--consumer-check", help="本地消费兼容证据；版本链发送须验证目标合同、版本与轮次")
    ap.add_argument("--recover-previous-format", action="store_true",
                    help="仅内存恢复已登记的旧首审对象包装格式失败；不修改原回执、不授予发送权限")
    ap.add_argument("--corrected-previous", help="独立格式纠正侧件；显式绑定原始失败回执，不改旧判词或轮次")
    ap.add_argument("--dry-run", action="store_true", help="组装 prompt 但不发送")
    ap.add_argument("--finish-review", action="store_true", help="finish local publication from a saved response")
    ap.add_argument("--register-task-stop", metavar="TERMINAL_RECORD",
                    help="record a host-verified task stop against its final review receipt")
    ap.add_argument("--lint-pack", action="store_true", help="只离线核对包内源码字节与验证记录；不送审、不放行")
    ap.add_argument("--validate-report", help="仅离线校验原始裁决 JSON 或历史 .review.json；不送审、不放行")
    ap.add_argument("--verify-local-edits", metavar="RECEIPT", help="候选：离线核对首审预定修改；不触碰台账或正式门")
    ap.add_argument("--expected-receipt-sha256", help="首次送审结果中已独立留存的回执摘要")
    ap.add_argument("--show-contract", action="store_true", help="显示当前合同/必需字段/完整模板；不送审")
    ap.add_argument("--no-stream", action="store_true", help="关闭流式（默认流式）")
    ap.add_argument("--probe", action="store_true", help="只探活 GET /v1/models")
    ap.add_argument("--ledger-dir", help="复核台账目录；默认 ~/.agents/state/research-review")
    ap.add_argument("--ledger-backfill", metavar="ROOT", help="扫描项目并回填复核台账；加 --dry-run 只预览，不送审")
    ap.add_argument("--resolve-ledger", metavar="ENTRY_ID", help="解除已核查的发送意图；须配 --ledger-note")
    ap.add_argument("--ledger-note", help="解除发送意图的依据")
    ap.add_argument("--ledger-receipt", help="人工核对历史已发送意图对应的回执")
    ap.add_argument("--review-recovery", metavar="ENTRY_ID", help="统一复核恢复入口，默认仅诊断")
    ap.add_argument("--recovery-type", choices=tuple(review_maintenance._RECOVERY_COMMANDS))
    ap.add_argument("--recovery-action", choices=("diagnose", "template", "apply", "revoke"))
    ap.add_argument("--recovery-template", metavar="LOCK_ENTRY_ID", help="输出孤锁恢复核查草稿；不改状态")
    ap.add_argument("--replace-unknown", metavar="OLD_INTENT_ENTRY", help="使用原任务授权和新包路径补做一次已核查的未知发送")
    ap.add_argument("--recover-send-lock", metavar="LOCK_ENTRY_ID", help="按独立核查证据恢复失败发送锁")
    ap.add_argument("--recovery-evidence", help="逐发送独立核查记录")
    ap.add_argument("--recovery-sha256", help="已核对的恢复核查记录 SHA256")
    ap.add_argument("--confirm-recovery-review", action="store_true", help="确认已核查所引用的证据与授权范围")
    ap.add_argument("--revoke-send-recovery", metavar="RECOVERY_ID", help="追加撤销恢复，不重建物理锁")
    ap.add_argument("--fixture-template", metavar="ENTRY_ID", help="输出逐条审核草稿；不写台账、不送审")
    ap.add_argument("--resolve-fixture", metavar="ENTRY_ID", help="追加已独立审核的夹具误登记纠错")
    ap.add_argument("--fixture-attestation", help="独立逐条审核记录的绝对路径")
    ap.add_argument("--fixture-sha256", help="预检时核对的审核记录 SHA256")
    ap.add_argument("--confirm-independent-review", action="store_true", help="确认已核实独立审核原件和职责分离；不认证身份")
    ap.add_argument("--revoke-fixture", metavar="ENTRY_ID", help="追加撤销夹具纠错；须配 --ledger-note")
    ap.add_argument("--deadlock-template", metavar="ENTRY_ID", help="输出文件缺失型卡死解除的审核草稿；不写台账、不送审")
    ap.add_argument("--resolve-deadlock", metavar="ENTRY_ID", help="追加已独立审核的卡死解除；不改写原台账记录")
    ap.add_argument("--deadlock-attestation", help="卡死解除的独立审核记录绝对路径")
    ap.add_argument("--deadlock-sha256", help="预检时核对的审核记录 SHA256")
    ap.add_argument("--revoke-deadlock", metavar="ENTRY_ID", help="追加撤销卡死解除；须配 --ledger-note")
    return ap.parse_args()


def _dispatch_main():
    global REQUEST_STARTED, RECEIPT_PUBLISHED, GUARD_INSTANCE
    REQUEST_STARTED = RECEIPT_PUBLISHED = False
    GUARD_INSTANCE = None
    args = parse_command()
    if args.retry_truncated_tokens is not None:
        _fail("args", "--retry-truncated-tokens 已停用；首发用 --max-output-tokens。截断后先核查原请求，确认故障解除并核验补发授权。", local_only=True)
    if args.unattended_state is not None or args.unattended_action is not None:
        _fail("unattended", "offline controller retired", request_started=False)
    if args.new_cycle is not None:
        _fail("migration", "--new-cycle 已移除；使用 --previous、原 review_id 和经本地核验的整改证据继续", local_only=True)
    review_maintenance.dispatch_recovery(args, sys.argv[1:], emit)
    if args.probe and (args.dry_run or args.finish_review):
        _fail("args", "provider probe cannot be combined with a local operation")
    if args.register_task_stop:
        allowed = {"--register-task-stop", "--task-approval", "--ledger-dir"}
        if (not args.task_approval or any(value.split("=", 1)[0] not in allowed
                                          for value in sys.argv[1:] if value.startswith("--"))):
            _fail("args", "task stop requires only terminal evidence and task approval")
        with _validation("binding"):
            task_id = review_ledger.register_stop(args.register_task_stop, args.task_approval, args.ledger_dir)
            emit({"ok": False, "stage": "task_stop_registered", "local_only": True, "task_id": task_id}, 0)
    if args.finish_review and (not args.pack or not args.point or not args.inputs or args.dry_run
            or args.ledger_backfill or args.probe or args.lint_pack
            or args.validate_report or args.show_contract
            or args.verify_local_edits or args.expected_receipt_sha256):
        _fail("args", "--finish-review requires original send arguments")
    if args.version_review and (not args.previous or args.recover_previous_format or args.corrected_previous):
        _fail("args", "version review needs --previous and cannot mix recovery or retry")
    if args.version_approval and not args.version_review:
        _fail("args", "--version-approval is only for --version-review")
    if args.task_approval and args.ledger_backfill:
        _fail("args", "task continuation cannot mix maintenance or retry operations")
    if args.verify_local_edits is not None or args.expected_receipt_sha256 is not None:
        try:
            emit(review_local.local_edits_result(args), 0)
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
            _fail("verify_local_edits", exc, local_only=True, local_release_ready=False)
    no_baseline = not args.previous or args.validate_report or args.show_contract or args.lint_pack
    if args.corrected_previous and (no_baseline or args.recover_previous_format or args.probe or args.ledger_backfill):
        _fail("args", "格式纠正侧件仅用于原回执的有界增量复核")
    if args.recover_previous_format and no_baseline:
        _fail("args", "格式恢复仅用于带--previous的增量包/预检")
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

    if args.replace_unknown and not args.task_approval:
        _fail("args", "replacement needs the original task and permits one request")
    if not args.pack or not args.point:
        _fail("args", "--pack 与 --point 均为必填")

    if args.dry_run or args.finish_review:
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
        resolve = _configured_route if args.finish_review else responses_route
        return resolve(args, args.model)["wire_model"]
    except Exception as exc:
        if not args.dry_run and not isinstance(exc, ProviderNotConfigured):
            raise
        _fail("provider", exc if args.dry_run else "provider_not_configured", request_started=False)


def _read_review_pack(args):
    try:
        original = open_bytes(args.pack)
        pack_text = original.decode("utf-8")
    except Exception as exc:
        _fail("read_pack", f"{type(exc).__name__}: {exc}")
    try:
        title, items = load_checklist(args.point, args.reference)
    except Exception as exc:
        _fail("checklist", exc)

    return _ReviewPack(original, pack_text, sha256_hex(original), title, items)


def _review_scope(args, *, bind_inputs=None):
    if not args.inputs:
        return None
    with _validation("review_scope"):
        scope = review_ledger.validate_scope(args.pack, bind_inputs if bind_inputs is not None else dispatch_inputs(args))
        if review_ledger.is_offline_fixture_path(args.pack):
            raise ValueError("v4 合成项目不得使用正式发送入口" if bind_inputs is not None else "v4 合成项目不得使用普通预检或发送入口")
        review_ledger.verify_ledger_scope(args.ledger_dir, scope["project_root"])
        if bind_inputs is not None:
            review_ledger.bind_authoritative_ledger(args.ledger_dir, scope)
        return scope


def _finish_saved(args, scope, model, pack, receipt_path) -> NoReturn:
    inputs = dispatch_inputs(args)
    guard_path = _guard_path(scope["canonical"], inputs["review_id"], args.point)
    if os.path.isfile(guard_path):
        guard = review_ledger._read_json(guard_path)
        response_path = review_continuity.response_record_path(args.pack, guard["guard_id"])
        binding = review_ledger._read_json(response_path)["binding"]
        if guard["pack_sha256"] != binding["pack_sha256"]:
            raise ValueError("saved response does not match the original object, point, model or package")
    else:
        binding = review_ledger._read_json(receipt_path)["binding"]
    if (model, inputs["review_id"], args.point) != (binding["model"], binding["review_id"], binding["point"]):
        raise ValueError("saved response does not match the original object, point, model or package")
    review_ledger.bind_authoritative_ledger(args.ledger_dir, scope)
    path = finish_review(args, scope, binding, pack.original, len(pack.items))
    emit({"ok": False, "stage": "review_closeout", "local_only": True,
          "receipt": path, "closeout_complete": True}, 0)


def _reuse_receipt(args, scope, binding, pack, receipt, path, *, same_pack=False):
    try:
        matches = same_review_binding(binding, receipt["binding"], action="reuse_receipt")
    except ValueError:
        if same_pack:
            raise
        return
    if not matches:
        if same_pack:
            raise ValueError("审查对象/依赖/规则已变化；须出增量包，不得复用旧裁决")
        return
    body = pack.original[:receipt["pack"]["before_bytes"]] if same_pack else pack.original
    review_evidence.lint_pack(body, binding, pack_path=args.pack)
    if args.replace_unknown:
        if binding.get("task_approval", {}).get("mode") == "authorized":
            _fail("replacement", "replacement needs a new authorization event for an unresolved request")
        _fail("replacement", "a review receipt already exists; use the receipt directly")
    if args.dry_run:
        emit({"ok": False, "dry_run": True, "stage": "dry_run",
              "receipt": os.path.abspath(path), "reused": False}, 0)
    summary = review_ledger.preflight(args.ledger_dir, scope, binding["review_id"], binding["point"])
    _stop_if_blocked(review_ledger.blocking_reason(summary))
    receipt_raw = open_bytes(path)
    current_receipt = json.loads(receipt_raw)
    if current_receipt != receipt:
        raise ValueError("review receipt changed before reuse")
    digest = sha256_hex(receipt_raw)
    if not any(row.get("receipt_sha256") == digest for row in summary["canonical_receipts"]):
        raise ValueError("review receipt is not registered as canonical")
    review_receipt._validate_receipt_data(current_receipt, len(pack.items))
    current = make_binding(args, binding["model"], binding["pack_sha256"], for_send=False,
                           sent_at=review_evidence.receipt_send_time(receipt))
    if (not same_review_binding(current, receipt["binding"], action="reuse_receipt")
            or review_ledger.validate_scope(args.pack, binding) != scope):
        raise ValueError("current review binding changed during receipt reuse")
    emit(*review_result(receipt, path, reused=True))


def _stop_if_blocked(reason):
    if reason is not None:
        stage, message, details = reason
        _fail(stage, message, **details)


def _preview_history(args, scope, binding):
    try:
        entries = review_ledger.preview_history(args.ledger_dir, scope)
        summary = review_ledger.summarize(
            entries, scope["project_id"], binding["review_id"], binding["point"], scope["canonical"])
    except review_ledger.HistoryReconciliationError as exc:
        _fail("review_history", exc)
    if args.replace_unknown:
        review_ledger.check_replacement(summary, args.replace_unknown, binding, args.pack,
                                        args.task_approval, args.max_output_tokens)
    _stop_if_blocked(review_ledger.blocking_reason(summary, replaces_unknown=args.replace_unknown))
    return entries, summary


def _run_review(args):
    import review_task

    model = _review_model(args)
    pack = _read_review_pack(args)
    scope = _review_scope(args)
    receipt_path = os.path.abspath(args.pack) + ".review.json"
    count = len(pack.items)
    task_history = ledger_summary = None
    try:
        if not pack.original.strip():
            raise ValueError("复核包为空")
        if args.finish_review:
            return _finish_saved(args, scope, model, pack, receipt_path)
        if os.path.exists(receipt_path):
            cached = load_receipt(receipt_path, count)
            if cached.get("unattended"):
                raise ValueError("离线夹具回执不复用为普通或本轮复核结果")
            current = make_binding(args, model, cached["binding"]["pack_sha256"], for_send=False,
                                   sent_at=review_evidence.receipt_send_time(cached))
            return _reuse_receipt(args, scope, current, pack, cached, receipt_path, same_pack=True)
        binding = make_binding(args, model, pack.digest)
        if scope is None:
            raise ValueError("实际送审须 --inputs")
        # A dry run has no later claim. A send refreshes history at its atomic claim.
        if args.dry_run:
            task_history, ledger_summary = _preview_history(args, scope, binding)
        prior = review_plan.select_predecessor(args, scope, binding, pack, _reuse_receipt)
        review_plan.validate_before_prompt(args, scope, binding, prior, task_history, ledger_summary)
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
    previous, baseline, recovered_previous, rules_transition = prior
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
        "recovered_previous": recovered_previous or (previous or {}).get("recovered_previous"),
        "rules_transition": rules_transition,
        "ledger": {"path": review_ledger.ledger_path(args.ledger_dir),
                   "project_id": scope["project_id"], "project_root": scope["project_root"],
                   "history_count": len(ledger_summary["group"]),
                   "canonical_receipts": len(ledger_summary["canonical_receipts"]),
                   "coverage_complete": ledger_summary["coverage_complete"],
                   "coverage_review_complete": ledger_summary["coverage_review_complete"]},
    }
    if binding.get("task_approval"):
        result["authorization_state"] = "active"
        if baseline and not recovered_previous and not args.replace_unknown:
            result["continuation_inputs"] = {
                "pack": os.path.abspath(args.pack), "previous": os.path.abspath(args.previous),
                "inputs": os.path.abspath(args.inputs), "inputs_sha256": args.expected_inputs_sha256,
                "timeout": args.timeout}
    emit(result, 0)


def _response_failure(status, raw, diagnostic, transport_info):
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


def _record_failure(args, scope, binding, failure, raw, credential) -> NoReturn:
    """Preserve the redacted attempt before recording its identity in the ledger."""
    try:
        attempt_details = dict(failure)
        if raw:
            saved = redact_response_body(raw, credential)
            attempt_details["response_body"] = {"text": saved,
                "sha256": sha256_hex(saved.encode("utf-8")), "encoding": "utf-8"}
        path = save_failed_attempt(args.pack, binding, attempt_details, args.max_output_tokens)
    except OSError as exc:
        failure["attempt_save_error"] = str(exc)
        emit(failure, 2)
    try:
        review_ledger.append_entries(args.ledger_dir, [review_ledger.attempt_entry(
            scope, binding, path, failure["failure_kind"], failure["cycle"])])
    except _INPUT_ERRORS as exc:
        failure["ledger_error"] = str(exc)
    emit(dict(failure, attempt_receipts=[path]), 2)


def _claim_review(args, scope, binding, pack, prior, cycle):
    model = binding["model"]
    with _validation("verify_binding", attempt_receipts=[]):
        if make_binding(args, model, pack.digest) != binding:
            raise ValueError("发送前输入/规则发生变化")
        if open_bytes(args.pack) != pack.original:
            raise ValueError("发送前复核包发生变化")
        review_evidence.lint_pack(pack.original, binding, pack_path=args.pack)
    try:
        claim = review_ledger.claim_send(
            args.ledger_dir, scope, binding, args.pack, cycle, allow_existing_receipt=bool(args.previous),
            previous_path=args.previous, replaces_unknown=args.replace_unknown, output_cap=args.max_output_tokens,
            recovered_previous=prior.recovery is not None, effective_baseline=prior.baseline,
            recovery_proof=prior.recovery, version_review=args.version_review, task_timeout=args.timeout,
            task_approval=args.task_approval, task_round=prior.baseline["round"] + 1 if prior.baseline else 1)
    except _INPUT_ERRORS as exc:
        _fail("ledger", "复核台账认领失败，未发送: %s" % exc)
    if not claim["claimed"]:
        _stop_if_blocked(claim["reason"])
    entry = claim["entry"]
    try:
        sent_at = datetime.datetime.now(datetime.timezone.utc)
        if make_binding(args, model, pack.digest, sent_at=sent_at) != binding or open_bytes(args.pack) != pack.original:
            raise ValueError("review inputs changed after claim")
    except _INPUT_ERRORS as exc:
        try:
            review_ledger.append_entries(args.ledger_dir, [review_ledger._base(
                "resolution", scope, binding["review_id"], binding["point"], resolves=entry["entry_id"],
                resolution_type="claim_cancelled_before_transport", note="claim cancelled before transport")])
        except (ValueError, OSError) as ledger_exc:
            _fail("ledger", ledger_exc)
        _fail("verify_binding", exc)
    return entry, sent_at


def _send_review(args, scope, binding, pack, prompt, pack_lint, prior):
    global REQUEST_STARTED
    previous, original = prior.previous, pack.original
    route = binding["route"]
    model, provider = binding["model"], route.get("provider", "responses")
    log("point=%d model=%s provider=%s stream=%s" % (args.point, model, provider, not args.no_stream))
    cycle_value = cycle_of(previous) if previous else 1
    entry, sent_at = _claim_review(args, scope, binding, pack, prior, cycle_value)
    claimed_intent_id, revision_value = entry["intent_id"], entry.get("revision", 1)
    transport_info = {}
    response_credential = None
    try:
        REQUEST_STARTED = True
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
                        "intent_id": claimed_intent_id, "guard_id": GUARD_INSTANCE, "cycle": cycle_value,
                        "disposition": "response_incomplete" if failure["failure_kind"] == "response_truncated" else "incomplete_stop"})
        if "version" in binding:
            failure["revision"] = revision_value
        _record_failure(args, scope, binding, failure, raw, response_credential)

    saved_body = redact_response_body(raw, response_credential)
    receipt, expected_after = review_publication.draft_receipt(
        args, binding, pack, prior, entry, GUARD_INSTANCE, sent_at, saved_body, pack_lint)
    return _publish_review(args, scope, receipt, original, expected_after, raw, saved_body, sent_at)


def _publish_review(args, scope, receipt, original, expected_after, raw, saved_body, sent_at):
    """Save the terminal response first, then append and publish under the receipt lock."""
    global RECEIPT_PUBLISHED
    binding = receipt["binding"]
    body_sha, model = binding["pack_sha256"], binding["model"]
    block = receipt["pack"]["appendix"]
    receipt_path = receipt["pack"]["path"] + ".review.json"
    ledger_error = None
    with _validation("response_evidence", response_received=True, response_saved=False,
                     next_action="preserve_send_guard_reconcile_existing_request_no_automatic_resubmit"):
        receipt["terminal_response"] = save_terminal_response(args.pack, binding, raw, saved_body, receipt)

    with _validation("verify_binding", response_received=True, response_applies_to_current_inputs=False,
                     terminal_response=receipt["terminal_response"]["path"],
                     next_action="reconcile_received_response_no_automatic_resubmit"):
        if open_bytes(args.pack) != original:
            raise ValueError("送审期间复核包发生并行变化")
        review_evidence.lint_pack(original, binding, pack_path=args.pack)
        if make_binding(args, model, body_sha, for_send=False, sent_at=sent_at) != binding:
            raise ValueError("送审期间输入/规则发生变化")

    lock_path = receipt_path + ".lock"
    lock_owned, pending_path = False, None
    try:
        # Stage the complete receipt before appending to the package.
        with open(lock_path, "x", encoding="utf-8"):
            lock_owned = True
            if os.path.exists(receipt_path):
                raise FileExistsError("回执已存在，不覆盖")
            pending_path = os.path.join(os.path.dirname(receipt_path), ".audit-receipt-" + GUARD_INSTANCE + ".pending")
            stage_receipt(pending_path, receipt_bytes(receipt))
            _append_verified(args.pack, original, block.encode("utf-8"), "写回前复核包发生并行变化")
            if open_bytes(args.pack) != expected_after:
                raise ValueError("写回后复核包与预期不一致")
            if make_binding(args, model, body_sha, for_send=False, sent_at=sent_at) != binding:
                raise ValueError("current review inputs changed before receipt publication")
            # link 的目标已存在即失败，不会像 POSIX rename 那样覆盖旧证据。
            os.link(review_ledger._long_path(pending_path), review_ledger._long_path(receipt_path))
            RECEIPT_PUBLISHED = True
            try:
                review_ledger.append_entries(args.ledger_dir, [review_ledger.receipt_entry(
                    scope, binding, receipt_path, receipt, receipt["cycle"])])
            except _INPUT_ERRORS as exc:
                ledger_error = str(exc)
            os.unlink(pending_path)
            pending_path = None
    except _INPUT_ERRORS as exc:
        _fail("append", f"{type(exc).__name__}: {exc}", pending_receipt=pending_path,
              hint="临时回执如存在已保留供核对；仅当包/输入与绑定相符时恢复，不重发掩盖写回故障")
    finally:
        if lock_owned:
            os.unlink(lock_path)

    prefix = open_bytes(args.pack)[:len(original)]
    if prefix != original or sha256_hex(prefix) != body_sha:
        _fail("verify_prefix", "写回后包正文前缀与原文不一致（正文可能被改动）", pack_sha256_before=body_sha)

    if ledger_error:
        pending = review_continuity.resolve_review_action(send_state={"state": "received_unreconciled"})
        emit({"ok": False, "stage": "ledger", "response_received": True,
              "receipt": receipt_path, "ledger_error": ledger_error,
              "next_action": pending["next_action"]}, 2)
    with _validation("verify_binding", receipt=receipt_path, response_applies_to_current_inputs=False):
        if (make_binding(args, model, body_sha, for_send=False, sent_at=sent_at) != binding
                or open_bytes(args.pack) != expected_after):
            raise ValueError("review binding changed during receipt publication")
    result, code = review_result(receipt, receipt_path)
    result.update({"reasoning_effort_requested": REVIEW_REASONING_EFFORT, "model": model,
                   "provider": binding.get("route", {}).get("provider", "responses"),
                   "point": args.point, "pack": args.pack,
                   "pack_sha256": body_sha, "appended_chars": len(block)})
    emit(result, code)


def _guarded_send(args):
    global GUARD_INSTANCE
    _review_model(args)
    try:
        inputs = dispatch_inputs(args)
    except _INPUT_ERRORS as exc:
        send_state = {"state": "not_checked"}
        try:
            review_id = args.review_id
            if review_id is None:
                raw = open_bytes(args.inputs)
                if sha256_hex(raw) == (args.expected_inputs_sha256 or "").lower():
                    review_id = json.loads(raw).get("review_id")
            if isinstance(review_id, str):
                send_state = review_continuity.inspect_send_state(args.pack, review_id, args.point)
        except (ValueError, OSError, KeyError, TypeError, AttributeError):
            pass
        _fail("send_guard", exc, send_state=send_state)
    scope = _review_scope(args, bind_inputs=inputs)
    review_id = inputs["review_id"]
    lock_path = _guard_path(os.path.dirname(os.path.realpath(args.pack)), review_id, args.point)
    guard_home = args.ledger_dir
    try:
        guard = review_ledger.create_send_guard(
            guard_home, scope, lock_path,
            {"pid": os.getpid(), "pack": os.path.abspath(args.pack),
             "review_id": review_id, "point": args.point})
        GUARD_INSTANCE = guard["guard_id"]
    except FileExistsError:
        _fail("send_guard", "同一对象复核正在进行或上次发送状态未知；核查锁和回执，不得自动重发",
              guard=lock_path, send_state=review_continuity.inspect_send_state(args.pack, review_id, args.point))
    except (OSError, ValueError) as exc:
        _fail("send_guard", exc, guard=lock_path)
    args.review_id = review_id
    try:
        return _run_review(args)
    finally:
        if not REQUEST_STARTED or RECEIPT_PUBLISHED:
            review_ledger.release_send_guard(guard_home, lock_path, GUARD_INSTANCE)


def main():
    started = run_manifest.started_at()
    LAST_EMITTED.clear()
    try:
        return _dispatch_main()
    except SystemExit as stopped:
        code = stopped.code if isinstance(stopped.code, int) else 2
        if (LAST_EMITTED.get("stage") not in {"verify_local_edits", "recovery_diagnosis"}
                and "--dry-run" not in sys.argv):
            run_manifest.record_run(LAST_EMITTED, code, started)
        raise


if __name__ == "__main__":
    main()
