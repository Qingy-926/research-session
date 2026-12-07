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
import hashlib
import http.client
import importlib
import inspect
import json
import os
import queue
import re
import sys
import socket
import threading
import time
import tempfile
from pathlib import Path
from typing import Any, NoReturn, cast
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
review_evidence = importlib.import_module("review_evidence")
review_ledger = importlib.import_module("review_ledger")
rule_sources = importlib.import_module("rule_sources")
run_manifest = importlib.import_module("run_manifest")
review_version = importlib.import_module("review_version")
review_receipt = importlib.import_module("review_receipt")
review_continuity = importlib.import_module("review_continuity")

DEFAULT_PORT = None
DEFAULT_TIMEOUT = 1200
DEFAULT_MAX_OUTPUT_TOKENS = 32768
REVIEW_REASONING_EFFORT = "xhigh"
# 显式声明工具身份，不依赖 Python-urllib 的默认 UA。
DISPATCH_USER_AGENT = "research-session-dispatch/1.0"
# 已核实的旧合同版本；仅允许对该版本的特定格式失败进行显式迁移。
LEGACY_FORMAT_RULES_SHA256 = "8ae413ca0983351c65206f03c1c7b46e3b4db5b873132ca54ac14886016f62ac"

REFERENCE_MD = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "references", "codex-review-pack.md",
)

# 离线 dry-run/夹具占位；实际发送必须由显式 provider 配置给出模型。
POINT_MODEL = {1: "offline-unconfigured", 2: "offline-unconfigured", 3: "offline-unconfigured"}
POINT_TIER = {
    1: "协议审计 / 关键裁决",
    2: "出数后复核",
    3: "对外措辞 / 关键裁决",
}

VERDICTS = ("不放行", "修改后放行", "放行")
DECISIONS = review_receipt.DECISIONS
FINDING_FIELDS = review_receipt.FINDING_FIELDS
FINDING_KINDS = review_receipt.FINDING_KINDS
CLOSURE_STATES = review_receipt.CLOSURE_STATES


def decode_report(text):
    return review_receipt.decode_report(text)


def normalize_report_wrappers(report):
    return review_receipt.normalize_report_wrappers(report)


def review_contract(checklist_count, previous=None, disputes=None, *, first_review=None) -> dict[str, Any]:
    return review_receipt.review_contract(checklist_count, previous, disputes, first_review=first_review)


def receipt_context(receipt):
    return review_receipt.receipt_context(receipt)


def log(msg):
    # 控制台一律 ASCII：Windows PowerShell 5.1 按系统代码页读 UTF-8 会乱码。
    sys.stderr.write("[audit_dispatch] %s\n" % msg.encode("ascii", "backslashreplace").decode("ascii"))
    sys.stderr.flush()


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


LAST_EMITTED: dict[str, Any] = {}


def emit(obj, code) -> NoReturn:
    obj.setdefault("review_completed", False)
    obj.setdefault("gate_passed", False)
    obj.setdefault("decision", "未完成")
    obj.setdefault("review_counted", False)
    obj.setdefault("disposition", "local_validation_only" if obj.get("local_only") or obj.get("dry_run") else "incomplete_stop")
    LAST_EMITTED.clear()
    LAST_EMITTED.update(obj)
    sys.stdout.write(json.dumps(obj, ensure_ascii=True, sort_keys=True) + "\n")
    sys.stdout.flush()
    sys.exit(code)


def read_current_provider():
    """兼容本地预检的探测点；公开版不读取任何隐式宿主 provider 配置。"""
    return "explicit-responses"


def load_checklist(point, reference_path):
    """从 codex-review-pack.md §一 按复核点抽取必查项（单一真源，不内嵌副本）。"""
    try:
        with open(reference_path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except Exception as exc:
        raise RuntimeError("必查项真源不可读: %s (%s)" % (reference_path, exc))

    head = re.compile(r"^###\s*复核点\s*(\d+)\s*[·:：]?\s*(.*)$")
    title, items, inside = None, [], False
    for line in lines:
        m = head.match(line)
        if m:
            if inside:
                break
            if int(m.group(1)) == point:
                inside, title = True, m.group(2).strip() or ("复核点 %d" % point)
            continue
        if inside:
            if line.startswith("## "):
                break
            m2 = re.match(r"^\s*-\s*\[\s*\]\s*(.+?)\s*$", line)
            if m2:
                items.append(m2.group(1))
    if not items:
        raise RuntimeError("在 %s 中找不到复核点 %d 的必查项" % (reference_path, point))
    return title, items


def build_prompt(point, title, items, pack_text, previous=None, metadata=None):
    checklist = "\n".join("- %s" % it for it in items)
    metadata = metadata or {}
    first_review = metadata.get("first_review") if previous is None else None
    contract = json.dumps(review_contract(len(items), previous, metadata.get("disputes"), first_review=first_review), ensure_ascii=False)
    incremental = ""
    if first_review is not None:
        incremental = (
            "\n首审在同一请求中完成三步：\n"
            "1. 把固定必查项和输入清单 first_review.claims（按顺序从 1 编号）分别逐项查完。"
            "每项给原件位置和核对结果；不适用给范围依据，缺证给需要的原件/字段。"
            "发现一个阻断或缺证后继续查其他可审项。发现送审方未列出的关键主张时仍回溯并归到最相关的固定必查项。\n"
            "2. 从关键结论反查原始字段、适用版本、口径及分母；发现错误后横查同一根因的所有已知影响位置。"
            "同根因合并为一项并列全位置。覆盖行给非空 reason 和 finding_ids；存疑须关联阻断或填 missing_evidence。"
            "候选首审仍按原合同：必要缺证用未完成，同时保留所有已证实错误；已证实错与待核疑点分开。\n"
            "3. 每个阻断给原句/文件字段、实际与应有值、影响、最小改法和可检验验收。"
            "文字直接给替换句，代码上下文足够给补丁，不能确定就点名缺什么。每项给 closure："
            "只有展示层逐字更正、原证据与结论不变，且能对 first_review.editable_reports 内的文件"
            "给全部精确且唯一的 before/after 时才用 local；其余用 recheck 并指出仍需什么独立判断。"
            "待整改不等于已放行，任何 local 项不得替代科学硬门。提交前检查编号、引用和同根因遗漏。\n"
        )
    if previous:
        incremental = (
            "\n本次是整改复核：只检查旧阻断项、实际差异及受影响的依赖；"
            "旧问题沿用原 id。与修改无关的新问题只有在新证据使旧结论失效时才新增阻断；"
            "数据泄漏、协议矛盾或缺原始证据等科学硬门不受此限，原硬门仍须阻断。"
            "新增阻断须指出原判据、具体新证据和受影响的原主张。"
            "按原 checklist.item 编号核对上轮缺证项；仍缺证时填 missing_evidence，说明所缺原件或字段。"
            "不重审无变化的历史。closed_findings 必须逐项回应旧 blocking 项，"
            "状态只用 已解决/未解决，每项给具体验证证据；未解决项仍列入 findings。\n"
            "上一轮裁决与问题（不是整份旧包）：\n%s\n"
            % json.dumps(previous.get("report"), ensure_ascii=False)
        )
        if previous.get("binding", {}).get("first_review"):
            incremental += (
                "混合整改先逐项对照首审验收条件：local 项只核提交的精确变更及验收证据；"
                "recheck 项核查首审指出的待判断问题；所有旧编号仍须返回销项状态。\n"
            )
    return (
        "你是独立审计模型。任务：对下面这份「复核包」做复核点 {point}（{title}）的裁决。\n"
        "\n"
        "纪律（必须遵守）：\n"
        "- 你只能看到这个包；不得假设包外还有别的证据可查。\n"
        "- 包内数字若未注明「路径 + 字段」，视为未核实。\n"
        "- 不得补全包中未给出的信息；缺失就写「未在包中给出」。\n"
        "- 对关键断言标注来源类别：论文原文 / 图表公式证据 / 代码仿真 / 上下文推断 / 建议。\n"
        "  推断不得冒充已证实。\n"
        "- 宁可指出不确定，也不要为了给出结论而编造依据。\n"
        "\n"
        "本复核点必查项：\n{checklist}\n"
        "\n"
        "只返回一个 JSON 对象，不加 Markdown 或长篇复述。字段合同：\n"
        "decision: 通过/待整改/不通过/未完成；summary: 一句结论；\n"
        "checklist: 按必查项顺序列出 {{item:从1开始的编号,status:通过/不适用/存疑,reason:理由}}；"
        "reason 按下方当前合同填写。\n"
        "findings: 问题数组，每项含 id,kind,location,evidence,impact,change,acceptance；"
        "kind 只用 blocking/advice/execution_gate。location 定位具体文件和字段/行；"
        "evidence 含来源类别和实际证据，acceptance 是可检验的销项条件。\n"
        "首轮一次列全当前阶段可证实的阻断，逐项写清修改位置、具体改法及验收条件；"
        "无法安全给出补丁时说明缺少的具体上下文或取舍。\n"
        "blocking 只用于影响当前阶段有效性的真实缺陷；一般优化列 advice；"
        "未来执行门列 execution_gate，不因当前未获运行授权而否决文档，"
        "也不得将当前硬门改名推迟。不要为了挑错而编造问题，无问题则 findings=[]。\n"
        "通过须无 blocking 且所有必查项通过或有依据地不适用；"
        "待整改/不通过须列具体 blocking；关键材料不足则未完成。"
        "正式复核的 decision 优先级：只要存在已证实的 blocking 缺陷，就判不通过或待整改，"
        "不得因同时还有其他缺证而改成未完成；未完成仅用于没有已证实阻断、且必要材料不足到无法裁决。"
        "缺证类阻断用 domain=evidence；实现、科学和文字缺陷分别用 domain=implementation/scientific/wording。"
        "首轮一次列全当前阶段可证实的阻断和决定性缺证，后续只处理旧问题、实际差异及受影响依赖。\n"
        "不用“修改后放行”。\n"
        "实现层 blocking 须给本对象可达的具体反例、触发条件和验收断言；"
        "只是假设“可能还有绕过”而无证据则列 advice。"
        "数据/论文缺证、泄漏或科学协议矛盾可由原件检查证明，不强求伪造程序测试。"
        "协议审查与实现附件分开，未来运行门不当作设计缺陷。"
        "整改达到原验收条件就关闭该项；新阻断须指出具体反例/原件冲突及受影响主张，不能要求证明不存在一切漏洞。"
        "必要时在 test_case 给完整最小输入/调用/预期断言，在 patch 给仅限实现和测试的最小补丁建议；"
        "不得改阈值、seed、预算、科学判词或执行权限。\n"
        "修复优先：每项finding用domain区分implementation/scientific/evidence/wording。"
        "blocking implementation必须同次给repair，不得只写请修改后重审。"
        "有足够原文时给status=patch_proposed、reason、可应用patch、完整test_case及targets[{{path,sha256}}]；"
        "补丁只碰当前授权实现和测试，不改科学设定、配置或原始证据。缺上下文用needs_context并指出精确片段，"
        "涉及取舍用needs_decision，否则not_safely_patchable并说明具体原因，不伪造补丁。"
        "主会话核对SHA和范围后实际落盘/验证；写了补丁不等于已修改或独立验收通过。\n"
        "所有销项及时间线用 verification_status: verified_local/verified_external/unverified/absent；"
        "旧记录缺状态只表示unverified，不能推认为已验证。未采集的非必要过程记录标absent并限制相关主张，"
        "不无限索取或据此阻断；泄漏、协议矛盾、缺原始证据等科学硬门不因缺记录豁免，不能追认历史盲注册。\n"
        "你提出计数、比例等可复算主张时，须在对应finding的quantitative_claim给artifact、observed、expected和"
        "command(argv)或json_pointer，写清分母与口径；无复算依据不能作为blocking。包内命令只作证据定位，不执行。"
        "disputes须在同一轮dispute_resolutions逐项接受/反驳/保留未决并给复算依据；单一计数纠正不自动关闭该项其他缺陷。\n"
        "closed_findings: 首审为空数组，整改复核按下文要求填写；"
        "如包内有具体问题，可另列 answers 简答，不重复完整必查项。\n"
        "{incremental}\n"
        "以下合同与当前 active_blocker_ids 是本次生产/消费共用的精确格式，"
        "不要从历史叙述臆测当前销项集合；response_template 不是预设放行：\n{contract}\n"
        "本地核验的包证据及显式状态（不是科学通过，也不替代所需原文）：\n{metadata}\n"
        "\n"
        "以下是复核包全文：\n"
        "---\n"
        "{pack}\n"
        "---\n"
    ).format(point=point, title=title, checklist=checklist, pack=pack_text,
             incremental=incremental, contract=contract, metadata=json.dumps(metadata, ensure_ascii=False))


class ProviderNotConfigured(ValueError):
    """Online transport is disabled until an explicit Responses provider exists."""


def _provider_config(args):
    source = getattr(args, "provider_config", None) or os.environ.get("RESEARCH_SESSION_PROVIDER_CONFIG")
    if not source:
        return {}
    try:
        if source.lstrip().startswith("{"):
            config = json.loads(source)
        else:
            with open(source, "r", encoding="utf-8") as fh:
                config = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ProviderNotConfigured("provider config is unreadable or invalid JSON") from exc
    if not isinstance(config, dict) or set(config) - {"url", "model", "provider", "api_key_env"}:
        raise ProviderNotConfigured("provider config supports only url, model, provider and api_key_env")
    return config


def responses_route(args, model):
    """Build a secret-free route; both endpoint and model are mandatory for sending."""
    config = _provider_config(args)
    cli_url = getattr(args, "responses_url", None)
    port = getattr(args, "port", None)
    if cli_url and port is not None:
        raise ProviderNotConfigured("use either --responses-url or --port, not both")
    url = cli_url or os.environ.get("RESEARCH_SESSION_RESPONSES_URL") or config.get("url")
    if port is not None:
        url = "http://127.0.0.1:%d/v1/responses" % port
    wire_model = model or config.get("model") or os.environ.get("RESEARCH_SESSION_MODEL")
    if not url or not wire_model:
        raise ProviderNotConfigured("provider_not_configured: set Responses URL and model explicitly")
    if not isinstance(url, str) or not isinstance(wire_model, str) or not wire_model.strip():
        raise ProviderNotConfigured("provider URL and model must be nonempty strings")
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or
            parsed.password or parsed.query or parsed.fragment or not parsed.path.endswith("/responses")):
        raise ProviderNotConfigured("Responses URL must be an http(s) .../responses endpoint without credentials/query")
    key_env = getattr(args, "api_key_env", None)
    if key_env is None:
        key_env = config["api_key_env"] if "api_key_env" in config else os.environ.get(
            "RESEARCH_SESSION_API_KEY_ENV", "RESEARCH_SESSION_API_KEY")
    if key_env is not None and (not isinstance(key_env, str) or not key_env):
        raise ProviderNotConfigured("api_key_env must be null or a nonempty environment variable name")
    provider = config.get("provider", "responses")
    if not isinstance(provider, str) or not provider:
        raise ProviderNotConfigured("provider name must be a nonempty string")
    return {"transport": "responses", "url": url, "wire_model": wire_model,
            "provider": provider, "api_key_env": key_env}


def provider_api_key(route):
    name = route.get("api_key_env")
    return os.environ.get(name) if name else None


def optional_responses_route(args, model):
    try:
        return responses_route(args, model)
    except ProviderNotConfigured:
        # 只认端点/provider 配置；单给模型名不构成在线通道，dry-run 仍可离线组装绑定。
        configured = any((getattr(args, "provider_config", None), getattr(args, "responses_url", None),
                          getattr(args, "port", None), os.environ.get("RESEARCH_SESSION_PROVIDER_CONFIG"),
                          os.environ.get("RESEARCH_SESSION_RESPONSES_URL")))
        if configured:
            raise
        return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ResponseReadError(OSError):
    """Keep already received response bytes available to the redacting caller."""

    def __init__(self, error_type, partial_response, received_bytes):
        super().__init__("review response interrupted: %s; upstream status unknown" % error_type)
        self.error_type = error_type
        self.partial_response = partial_response
        self.received_bytes = received_bytes


class ResponseDeadlineError(ResponseReadError, TimeoutError):
    pass


_DNS_SLOTS = threading.BoundedSemaphore(8)


def _request_with_deadline(req, timeout, stream, no_redirect=False):
    """One local request with a wall-clock limit; timeout never authorizes a resend."""
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    deadline = time.monotonic() + timeout
    timers = []
    sockets = []
    chunks = []

    def arm_deadline(sock):
        sockets.append(sock)
        remaining = max(0, deadline - time.monotonic())
        def interrupt():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        timer = threading.Timer(remaining, interrupt)
        timer.daemon = True
        timers.append(timer)
        timer.start()

    def remaining_time():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("review request deadline exceeded; upstream status unknown")
        return remaining

    def limit_read_timeout():
        remaining = remaining_time()
        for sock in sockets:
            if sock.fileno() >= 0:
                sock.settimeout(remaining)

    def connect_before_deadline(address, timeout=None, source_address=None):
        result = queue.Queue(maxsize=1)
        if not _DNS_SLOTS.acquire(timeout=remaining_time()):
            raise TimeoutError("review DNS resolution exceeded deadline")

        def resolve():
            try:
                result.put((socket.getaddrinfo(*address, type=socket.SOCK_STREAM), None))
            except Exception as exc:
                result.put((None, exc))
            finally:
                _DNS_SLOTS.release()

        try:
            threading.Thread(target=resolve, daemon=True).start()
        except RuntimeError:
            _DNS_SLOTS.release()
            raise
        try:
            addresses, error = result.get(timeout=remaining_time())
        except queue.Empty as exc:
            raise TimeoutError("review DNS resolution exceeded deadline") from exc
        if error is not None:
            raise error
        last_error = OSError("review host resolved to no TCP addresses")
        for family, kind, protocol, _, target in addresses:
            sock = socket.socket(family, kind, protocol)
            try:
                sock.settimeout(remaining_time())
                if source_address:
                    sock.bind(source_address)
                sock.connect(target)
                sock.settimeout(remaining_time())
                return sock
            except OSError as exc:
                sock.close()
                last_error = exc
        raise last_error

    class DeadlineConnection(http.client.HTTPConnection):
        def connect(self):
            self._create_connection = connect_before_deadline
            super().connect()
            arm_deadline(self.sock)

    class DeadlineHTTPSConnection(http.client.HTTPSConnection):
        def connect(self):
            self._create_connection = connect_before_deadline
            super().connect()
            self.sock.settimeout(remaining_time())
            arm_deadline(self.sock)

    class DeadlineHandler(urllib.request.HTTPHandler):
        def http_open(self, request):
            return self.do_open(DeadlineConnection, request)

    class DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, request):
            return self.do_open(DeadlineHTTPSConnection, request, context=self._context)

    handlers = [urllib.request.ProxyHandler({}), DeadlineHandler(), DeadlineHTTPSHandler()]
    if no_redirect:
        handlers.append(NoRedirect())
    opener = urllib.request.build_opener(*handlers)
    try:
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            resp = exc
        with resp:
            status = resp.status if hasattr(resp, "status") else resp.code
            content_type = (resp.headers.get("Content-Type", "") if hasattr(resp, "headers") else "")
            sse = stream and "text/event-stream" in content_type.lower()

            def read_body(*, single=False):
                reader = resp.read1 if single else resp.read
                try:
                    return reader(65536) if single else reader()
                except http.client.IncompleteRead as exc:
                    # HTTPError delegates read1; classify its native owner, not the wrapper.
                    owner = getattr(inspect.unwrap(reader), "__self__", None)
                    framing = single and isinstance(owner, http.client.HTTPResponse) and owner.chunked
                    if not framing and isinstance(exc.partial, bytes):
                        chunks.append(exc.partial)
                    raise

            if not hasattr(resp, "read1"):
                limit_read_timeout()
                return status, read_body().decode("utf-8", "replace")
            pending = b""
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("review request deadline exceeded; upstream status unknown")
                limit_read_timeout()
                chunk = read_body(single=True)
                if not chunk:
                    break
                chunks.append(chunk)
                if sse:
                    pending = (pending + chunk).replace(b"\r\n", b"\n")
                    while b"\n\n" in pending:
                        frame, pending = pending.split(b"\n\n", 1)
                        event_type = None
                        for line in frame.split(b"\n"):
                            if line.startswith(b"event:"):
                                event_type = line[6:].strip().decode("utf-8", "replace")
                            elif line.startswith(b"data:"):
                                try:
                                    event = json.loads(line[5:].strip())
                                except (ValueError, TypeError):
                                    continue
                                if isinstance(event, dict) and event.get("type"):
                                    event_type = event["type"]
                        if event_type in {"response.completed", "response.failed", "response.incomplete", "response.cancelled", "error"}:
                            if time.monotonic() >= deadline:
                                raise TimeoutError("review request deadline exceeded; upstream status unknown")
                            log("received terminal event: %s" % event_type)
                            return status, b"".join(chunks).decode("utf-8", "replace")
            if time.monotonic() >= deadline:
                raise TimeoutError("review request deadline exceeded; upstream status unknown")
            return status, b"".join(chunks).decode("utf-8", "replace")
    except Exception as exc:
        expired = time.monotonic() >= deadline or isinstance(exc, TimeoutError)
        error_class = ResponseDeadlineError if expired else ResponseReadError
        error_type = "TimeoutError" if expired else type(exc).__name__
        received = b"".join(chunks)
        raise error_class(error_type, received.decode("utf-8", "replace"), len(received)) from exc
    finally:
        for timer in timers:
            timer.cancel()


def responses_post(route, token, timeout, prompt, max_output_tokens, stream, reasoning_effort=None):
    payload = {"model": route["wire_model"], "input": prompt, "stream": bool(stream),
               "max_output_tokens": max_output_tokens}
    if reasoning_effort is not None:
        payload["reasoning"] = {"effort": reasoning_effort}
    req = urllib.request.Request(route["url"], data=json.dumps(payload).encode("utf-8"), method="POST")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "text/event-stream" if stream else "application/json")
    req.add_header("User-Agent", DISPATCH_USER_AGENT)
    try:
        status, raw = _request_with_deadline(req, timeout, stream, no_redirect=True)
    except ResponseReadError as exc:
        if token:
            exc.partial_response = exc.partial_response.replace(token, "[redacted]")
        raise
    return status, raw.replace(token, "[redacted]") if token else raw


def http_get_models(url, timeout, token=None):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    req = urllib.request.Request(url, method="GET")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    req.add_header("User-Agent", DISPATCH_USER_AGENT)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
        return resp.status, raw.replace(token, "[redacted]") if token else raw


def retrieve_interrupted_response(route, token, timeout, raw):
    """Try the original response once, without resending any review material."""
    diagnostic = upstream_diagnostic(raw)
    response_id = diagnostic.get("response_id")
    if not isinstance(response_id, str) or not re.fullmatch(r"resp_[A-Za-z0-9_-]{1,200}", response_id):
        return None, "response_id_unavailable"
    if not has_failed_response(raw) and diagnostic.get("response_status") == "completed" and extract_text(raw):
        return raw, "complete_response_already_received"
    if diagnostic.get("response_status") in {"failed", "incomplete", "cancelled"}:
        return None, "terminal_failure_observed"
    req = urllib.request.Request(route["url"].rstrip("/") + "/" + response_id, method="GET",
                                 headers={"Accept": "application/json", "User-Agent": DISPATCH_USER_AGENT})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        status, recovered = _request_with_deadline(req, min(timeout, 10), False, no_redirect=True)
        payload = json.loads(recovered)
        if (status == 200 and isinstance(payload, dict) and payload.get("id") == response_id
                and payload.get("status") == "completed" and not has_failed_response(recovered)
                and extract_text(recovered)):
            return recovered.replace(token, "[redacted]") if token else recovered, "retrieved"
    except (OSError, ValueError, ResponseReadError, http.client.HTTPException):
        pass
    return None, "lookup_unresolved"


def http_post_responses(port, timeout, model, prompt, max_output_tokens, stream=True, reasoning_effort=None):
    """显式本地端口的低层测试入口；生产发送走 responses_route/responses_post。"""
    url = "http://127.0.0.1:%d/v1/responses" % port
    payload = {
        "model": model,
        "input": prompt,
        "stream": bool(stream),
        "max_output_tokens": max_output_tokens,
    }
    if reasoning_effort is not None:
        payload["reasoning"] = {"effort": reasoning_effort}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "text/event-stream" if stream else "application/json")
    req.add_header("User-Agent", DISPATCH_USER_AGENT)
    return _request_with_deadline(req, timeout, stream, no_redirect=True)


# A transport error or 5xx does not prove that the upstream did not process the request.
RETRY_ATTEMPTS = 1
REQUEST_STARTED = False
RECEIPT_PUBLISHED = False
GUARDED_ID = None
GUARD_INSTANCE = None


def post_with_retry(port, timeout, model, prompt, max_output_tokens, stream, reasoning_effort=None):
    return http_post_responses(port, timeout, model, prompt, max_output_tokens, stream, reasoning_effort)


def _successful_response_payload(response):
    if (not isinstance(response, dict) or response.get("error")
            or response.get("type") in {"error", "response.failed", "response.incomplete", "response.cancelled"}):
        return False
    if "choices" in response:
        choices = response["choices"]
        return (response.get("status") in (None, "completed")
                and isinstance(choices, list) and len(choices) == 1
                and isinstance(choices[0], dict) and choices[0].get("finish_reason") == "stop")
    return response.get("status") == "completed"


def has_failed_response(raw):
    """拒绝失败、未完成或缺终态的 SSE，即便已经收到完整裁决文字。"""
    failed_types = {"error", "response.failed", "response.incomplete", "response.cancelled"}
    saw_sse, completed, event_name = False, False, None
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            event_name = None
        elif line.startswith("event:"):
            event_name = line[6:].strip()
            if event_name in failed_types:
                return True
        elif line.startswith("data:"):
            saw_sse = True
            try:
                event = json.loads(line[5:].strip())
            except (ValueError, TypeError):
                continue
            if isinstance(event, dict):
                payload_type = event.get("type")
                if event_name and payload_type and event_name != payload_type:
                    return True
                kind = payload_type or event_name
                if kind in failed_types:
                    return True
                if kind == "response.completed":
                    response = event.get("response")
                    if (not _successful_response_payload(response)
                            or response.get("status") != "completed"):
                        return True
                    completed = True
    try:
        response = json.loads(raw)
    except (ValueError, TypeError):
        return saw_sse and not completed
    return not _successful_response_payload(response)


def _text_from_sse(raw):
    """只提取最终正文或正文增量，不取 reasoning / 工具参数。"""
    chunks = []
    final_text = ""
    event_name = None
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            event_name = None
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            evt = json.loads(payload)
        except Exception:
            continue
        if not isinstance(evt, dict):
            continue
        kind = evt.get("type") or event_name
        if kind == "response.completed" and isinstance(evt.get("response"), dict):
            final_text = _text_from_json_payload(evt["response"])
        if "output_text" not in str(kind or ""):
            continue
        delta = evt.get("delta")
        if isinstance(delta, str):
            chunks.append(delta)
    return final_text or "".join(chunks).strip()


def _text_from_json_payload(payload):
    out = payload.get("output")
    if isinstance(out, list):
        chunks = []
        for item in out:
            if not isinstance(item, dict):
                continue
            for part in item.get("content") or []:
                if (
                    isinstance(part, dict)
                    and part.get("type") in ("output_text", "text")
                    and isinstance(part.get("text"), str)
                ):
                    chunks.append(part["text"])
        if chunks:
            return "\n".join(chunks).strip()

    if isinstance(payload.get("output_text"), str) and payload["output_text"].strip():
        return payload["output_text"].strip()

    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        msg = (choices[0] or {}).get("message") or {}
        if isinstance(msg.get("content"), str) and msg["content"].strip():
            return msg["content"].strip()
    return ""


def extract_text(raw):
    """兼容 Responses / chat-completions / SSE 三种返回形状。

    注意顺序：SSE 流以 `event: response.created` 开头（**不是** `data:`），
    所以先试 JSON，失败再按 SSE 解析——不能只看开头是不是 `data:`。
    """
    try:
        payload = json.loads(raw.lstrip())
    except Exception:
        payload = None
    if isinstance(payload, dict):
        return _text_from_json_payload(payload)
    if "data:" in raw:
        return _text_from_sse(raw)
    return ""


def parse_verdict(text):
    """旧调用方兼容入口；不再用关键词子串推断通过。主流程另验 JSON 合同。"""
    lines = re.findall(r"^\s*总体裁决\s*[:：]\s*(\S+)\s*$", text, re.MULTILINE)
    if len(lines) == 1 and lines[0] in VERDICTS:
        return lines[0], True
    return "未识别", False


def parse_review(text, checklist_count, previous=None, disputes=None, *, first_review=None):
    return review_receipt.parse_review(text, checklist_count, previous, disputes, first_review=first_review)


def validate_first_review(report, scope, ids, blockers):
    return review_receipt.validate_first_review(report, scope, ids, blockers)


def validate_first_review_scope(scope, files):
    return review_receipt.validate_first_review_scope(scope, files)


def load_inputs(path):
    if not path:
        raise ValueError("实际送审须 --inputs <含 review_id 和 files 的 JSON 清单>")
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("review_id"), str) or not data["review_id"].strip():
        raise ValueError("输入清单缺少稳定 review_id")
    if not isinstance(data.get("files"), list) or not data["files"]:
        raise ValueError("输入清单 files 不能为空")
    files, seen = [], set()
    for row in data["files"]:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str) or not row["path"].strip():
            raise ValueError("输入路径无效")
        target = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(path)), row["path"]))
        identity = os.path.normcase(target)
        if identity in seen:
            raise ValueError("输入清单含重复路径")
        seen.add(identity)
        expected = row.get("sha256")
        if not isinstance(expected, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
            raise ValueError("输入缺少完整 SHA256: %s" % target)
        with open(target, "rb") as fh:
            actual = sha256_hex(fh.read())
        if actual != expected.lower():
            raise ValueError("输入 SHA256 漂移: %s" % target)
        files.append({"path": target, "sha256": actual})
    result = {"review_id": data["review_id"], "files": sorted(files, key=lambda row: row["path"])}
    if "review_subject" in data:
        subject = data["review_subject"]
        if not isinstance(subject, str) or not subject.strip():
            raise ValueError("review_subject requires a primary input path")
        subject = os.path.normcase(os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(path)), subject)))
        if subject not in seen:
            raise ValueError("review_subject must be a bound input")
        result["review_subject"] = subject
    if "first_review" in data:
        validate_first_review_scope(data["first_review"], files)
        result["first_review"] = data["first_review"]
    for key in ("timeline", "closures", "disputes", "verifications", "remediation_progress",
                "version_changes", "renames"):
        if key in data:
            result[key] = data[key]
    if "verifications" in result:
        if not isinstance(result["verifications"], list) or not all(isinstance(p, str) and p for p in result["verifications"]):
            raise ValueError("verifications必须是路径数组")
        result["verifications"] = [os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(path)), p)) for p in result["verifications"]]
    review_evidence.validate_metadata(result, files)
    return result


def rules_binding(reference: str):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    evidence_path = review_evidence.__file__
    if not isinstance(evidence_path, str):
        raise ValueError("review_evidence模块没有可绑定的源码路径")
    digest = rule_sources.digest(root, reference)
    manifest_path = os.path.join(root, "references", "review-rules-compatibility.json")
    return {"rules_sha256": digest,
            "compatibility_manifest_sha256": sha256_hex(open_bytes(manifest_path))}


def make_binding(args: argparse.Namespace, model: str, body_sha: str, *, for_send: bool = True, sent_at=None):
    options = cast(dict[str, object], vars(args))
    inputs_path, pack_path, reference, point = (options[name] for name in ("inputs", "pack", "reference", "point"))
    if (not isinstance(inputs_path, str) or not isinstance(pack_path, str)
            or not isinstance(reference, str) or type(point) is not int):
        raise ValueError("复核绑定需要文本路径与整数复核点")
    inputs = load_inputs(inputs_path)
    if point != 3 and inputs.get("first_review", {}).get("editable_reports"):
        raise ValueError("只有复核点3可以声明本地更正报告")
    if os.path.normcase(os.path.realpath(pack_path)) in {os.path.normcase(f["path"]) for f in inputs["files"]}:
        raise ValueError("输入清单不得包含将被追加意见的复核包自身")
    result = dict(inputs, point=point, model=model, reasoning_effort_requested=REVIEW_REASONING_EFFORT,
                  pack_sha256=body_sha, **rules_binding(reference))
    project_root = review_ledger.project_root_for_path(pack_path)
    if project_root:
        marker = os.path.join(project_root, ".review-project.json")
        if os.path.isfile(marker) and "reviews_dir" in json.loads(open_bytes(marker)):
            result["project_config"] = {"path": marker, "sha256": sha256_hex(open_bytes(marker))}
    route = None if (getattr(args, "unattended_state", None) or getattr(args, "local_only", False)) else optional_responses_route(args, model)
    if route is not None:
        result["route"] = route
    if getattr(args, "task_approval", None):
        import review_task
        scope = review_ledger.validate_scope(pack_path, result)
        result["task_approval"] = review_task.validate(
            args.task_approval, result, scope, args.timeout, for_send=for_send, sent_at=sent_at)
    previous_path = getattr(args, "previous", None)
    if previous_path:
        _, checks = load_checklist(point, reference)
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
        import review_task
        result["progress_source_digests"] = review_task.progress_source_digests(result)
    return result


def compatible_rules_transition(previous_hash, current_binding, *, action=None):
    """Only reviewed exact version pairs can continue; unknown changes fail closed."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "references", "review-rules-compatibility.json")
    raw = open_bytes(path)
    if sha256_hex(raw) != current_binding["compatibility_manifest_sha256"]:
        raise ValueError("规则兼容清单在预检中发生变化")
    manifest = json.loads(raw)
    if (not isinstance(manifest, dict) or manifest.get("current_rules_sha256") != current_binding["rules_sha256"]
            or previous_hash not in manifest.get("compatible_previous", {})):
        raise ValueError("整改复核与基线的 rules_sha256 不一致，且无已核实的兼容版本")
    reason = manifest["compatible_previous"][previous_hash]
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("规则兼容记录缺少说明")
    actions = manifest.get("verified_actions", {}).get(previous_hash)
    if action is not None:
        if actions is None:
            actions = ["historical_read", "local_preflight", "remediation"]
        if action not in actions:
            raise ValueError("exact rules transition has not been verified for action: " + action)
    return {"previous_rules_sha256": previous_hash, "current_rules_sha256": current_binding["rules_sha256"],
            "compatibility_manifest_sha256": sha256_hex(raw), "reason": reason,
            **({"verified_actions": actions, "action": action} if action is not None else {})}


def load_receipt(path, checklist_count, *, raw=None):
    return review_receipt.load_receipt(path, checklist_count, raw=raw)


def inspect_receipt(path, checklist_count, *, raw=None):
    """Supported read-only receipt interface for project consumers."""
    return review_receipt.inspect_receipt(path, checklist_count, raw=raw)


def cycle_of(receipt):
    """Cycle number; old receipts default to 1, and a __cN suffix is honored."""
    value = receipt.get("cycle", 1)
    if type(value) is not int or value < 1:
        raise ValueError("复核回执 cycle 无效")
    review_id = receipt.get("binding", {}).get("review_id", "")
    match = re.match(r"^.+__c(\d+)$", review_id.strip(), re.IGNORECASE) if isinstance(review_id, str) else None
    if match:
        value = max(value, int(match.group(1)))
    return value


def derived_cycle_root(review_id):
    if not isinstance(review_id, str):
        return None
    match = re.match(r"^(.+)__c\d+$", review_id.strip(), re.IGNORECASE)
    return match.group(1) if match else None


def read_saved_report(path, checklist_count):
    """离线回放原报告/回执；不改旧包、绑定或裁决，不发布通过回执。"""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not isinstance(data, dict) or data.get("schema") not in {"research-session/review/v1", review_version.V2_SCHEMA}:
        return text
    saved = load_receipt(path, checklist_count)
    if isinstance(saved.get("raw_report"), str):
        return saved["raw_report"]
    if saved.get("report") is not None:
        return json.dumps(saved["report"], ensure_ascii=False)
    with open(saved["pack"]["path"], "rb") as fh:
        appended = fh.read()[saved["pack"]["before_bytes"]:].decode("utf-8")
    start = appended.find("\n{")
    if start < 0:
        raise ValueError("旧包未找到结构化原始意见，不得从叙述补造裁决")
    return appended[start + 1:].strip()


def normalized_format_report(report):
    """Only unwrap existing locator/argv wrappers, retaining every original value."""
    result = json.loads(json.dumps(report, ensure_ascii=False, allow_nan=False))
    if not isinstance(result, dict) or result.get("decision") not in ("待整改", "不通过", "未完成"):
        raise ValueError("format correction cannot create or recover a pass")
    return normalize_report_wrappers(result)


def validate_format_correction(original, candidate, checklist_count, first_review):
    """A reviewer may correct coverage links/statuses, never scientific content."""
    expected = normalized_format_report(original)
    if not isinstance(candidate, dict):
        raise ValueError("corrected report must be an object")
    projection = json.loads(json.dumps(candidate, ensure_ascii=False, allow_nan=False))
    for field in ("checklist", "claim_checks"):
        if field not in expected:
            if field in projection:
                raise ValueError("format correction cannot introduce new claims")
            continue
        old_rows, new_rows = expected[field], projection.get(field)
        if not isinstance(old_rows, list) or not isinstance(new_rows, list) or len(old_rows) != len(new_rows):
            raise ValueError("format correction cannot add or drop coverage rows")
        for old, new in zip(old_rows, new_rows):
            if not isinstance(old, dict) or not isinstance(new, dict):
                raise ValueError("invalid coverage row")
            for key in ("status", "finding_ids"):
                if key in old and key in new:
                    new[key] = old[key]
    if json.dumps(projection, sort_keys=True, allow_nan=False) != json.dumps(
            expected, sort_keys=True, allow_nan=False):
        raise ValueError("format correction changed immutable decision, findings or evidence")
    return parse_review(json.dumps(candidate, ensure_ascii=False, allow_nan=False), checklist_count,
                        first_review=first_review)


def recover_corrected_baseline(path, receipt, checklist_count, correction_path, ledger_dir=None):
    import review_format
    from types import SimpleNamespace
    return review_format.recover(path, receipt, checklist_count, correction_path,
                                 SimpleNamespace(**globals()), ledger_dir)


def recover_format_baseline(path: str, receipt: dict[str, Any], checklist_count: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """仅在内存恢复旧版首审的已知格式缺陷；不改历史回执、不产生通过。"""
    patch_error = "裁决合同未通过: repair.patch须为非空字符串，test_case须为非空字符串或对象"
    if receipt.get("error") == patch_error:
        if (receipt != load_receipt(path, checklist_count)
                or receipt.get("report") is not None or type(receipt.get("round")) is not int
                or receipt["round"] != 0 or receipt.get("review_counted") is not False
                or receipt.get("previous") is not None
                or receipt.get("gate_passed") is True or receipt.get("review_completed") is True
                or receipt.get("binding", {}).get("rules_sha256") !=
                "bc3bc3a47b5de01aa2e459b85076cffbf15cdb3de8e6023cc9d14aa80852e901"):
            raise ValueError("patch-object recovery requires the exact known first-round failure")
        raw = receipt.get("raw_report")
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("missing original patch-object report")
        appended = open_bytes(receipt["pack"]["path"])[receipt["pack"]["before_bytes"]:]
        if raw.rstrip().encode("utf-8") not in appended:
            raise ValueError("original patch-object report differs from bound package suffix")
        normalized = json.loads(raw)
        if not isinstance(normalized, dict) or normalized.get("decision") == "通过":
            raise ValueError("patch-object recovery cannot create or recover a pass")
        changed = 0
        for finding in normalized.get("findings", []):
            repair = finding.get("repair") if isinstance(finding, dict) else None
            if isinstance(repair, dict) and isinstance(repair.get("patch"), dict) and repair["patch"]:
                repair["patch"] = json.dumps(repair["patch"], ensure_ascii=False, sort_keys=True, allow_nan=False)
                changed += 1
        if not changed:
            raise ValueError("no recoverable nonempty patch object")
        report = parse_review(json.dumps(normalized, ensure_ascii=False), checklist_count)
        if any((finding.get("repair") or {}).get("missing_fields") for finding in report["findings"]):
            raise ValueError("historical patch-object recovery requires a complete lossless patch")
        recovered = dict(receipt, report=report, round=1, review_counted=True)
        info = {"source_receipt": os.path.abspath(path), "source_sha256": sha256_hex(open_bytes(path)),
                "original_round": 0, "effective_round": 1, "decision": report["decision"],
                "recovery_kind": "patch_object_wrapper", "lossless_wrappers": changed,
                "original_raw_report_preserved": True}
        return recovered, info
    command_error = "裁决合同未通过: reproduction requires an argv command or JSON pointer (not executed by lint)"
    if receipt.get("error") == command_error:
        if (receipt.get("report") is not None or receipt.get("round") != 0
                or receipt.get("review_counted") is not False or receipt.get("previous") is not None
                or receipt.get("binding", {}).get("rules_sha256") !=
                "449a487edeb6fb6f68d2ad046f9e2c0774b1659b7b9fe6bf63d0f7b9b577ed28"):
            raise ValueError("command-wrapper recovery requires the exact known first-round failure")
        raw = receipt.get("raw_report")
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("missing original command-wrapper report")
        appended = open_bytes(receipt["pack"]["path"])[receipt["pack"]["before_bytes"]:]
        if raw.rstrip().encode("utf-8") not in appended:
            raise ValueError("original command-wrapper report differs from bound package suffix")
        original = json.loads(raw)
        normalized = json.loads(raw)
        if not isinstance(normalized, dict):
            raise ValueError("command-wrapper report must be an object")
        changed = 0
        for finding in normalized.get("findings", []):
            claim = finding.get("quantitative_claim", {})
            command = claim.get("command")
            if isinstance(command, dict):
                argv = command.get("argv")
                if (not isinstance(argv, list) or not argv
                        or not all(isinstance(arg, str) and arg.strip() for arg in argv)
                        or "command_context" in claim):
                    raise ValueError("command wrapper has no lossless nonempty argv")
                claim["command_context"] = command
                claim["command"] = argv
                changed += 1
        if not changed:
            raise ValueError("no recoverable command wrapper")
        report = parse_review(json.dumps(normalized, ensure_ascii=False), checklist_count)
        if report["decision"] == "通过" or report["decision"] != original.get("decision"):
            raise ValueError("format recovery cannot create or change a pass decision")
        recovered = dict(receipt, report=report, round=1, review_counted=True)
        info = {"source_receipt": os.path.abspath(path), "source_sha256": sha256_hex(open_bytes(path)),
                "original_round": 0, "effective_round": 1, "decision": report["decision"],
                "recovery_kind": "command_argv_wrapper", "lossless_wrappers": changed,
                "original_raw_report_preserved": True}
        return recovered, info
    if (receipt.get("report") is not None or receipt.get("round") != 0
            or receipt.get("review_counted") is not False or receipt.get("previous") is not None
            or receipt.get("error") != "裁决合同未通过: repair补丁缺少patch/test_case"
            or receipt.get("binding", {}).get("rules_sha256") != LEGACY_FORMAT_RULES_SHA256):
        raise ValueError("仅支持旧版首审repair.test_case格式失败的原始回执")
    raw = receipt.get("raw_report")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("缺少原始意见")
    with open(receipt["pack"]["path"], "rb") as fh:
        appended = fh.read()[receipt["pack"]["before_bytes"]:]
    if raw.rstrip().encode("utf-8") not in appended:
        raise ValueError("原始意见与绑定的包尾不一致")
    unnormalized = json.loads(raw)
    if not isinstance(unnormalized, dict) or not any(
        isinstance(item, dict) and isinstance(item.get("repair"), dict)
        and isinstance(item["repair"].get("test_case"), dict) and item["repair"]["test_case"]
        for item in unnormalized.get("findings", [])
    ):
        raise ValueError("原意见没有可无损恢复的test_case对象")
    report = parse_review(raw, checklist_count)
    if report["decision"] == "通过":
        raise ValueError("格式恢复不能恢复或继承通过裁决")
    recovered = dict(receipt, report=report, round=1, review_counted=True)
    info = {"source_receipt": os.path.abspath(path), "source_sha256": sha256_hex(open_bytes(path)),
            "original_round": 0, "effective_round": 1, "decision": report["decision"]}
    return recovered, info


def open_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def related_receipts(pack_path, binding, checklist_count, *, fixture=False):
    """同目录同对象的证据链；改包名不能重置主审次数。"""
    found = []
    with os.scandir(os.path.dirname(os.path.abspath(pack_path))) as entries:
        for entry in entries:
            if not entry.is_file() or not entry.name.endswith(".review.json"):
                continue
            try:
                with open(entry.path, encoding="utf-8") as fh:
                    candidate = json.load(fh)
            except (ValueError, OSError):
                # 当前包/显式基线另有严格校验，不让别的对象的残缺回执阻塞整目录。
                continue
            scope = candidate.get("binding", {}) if isinstance(candidate, dict) else {}
            if (isinstance(candidate, dict) and ("unattended" in candidate) == fixture and
                    scope.get("review_id") == binding["review_id"] and scope.get("point") == binding["point"]):
                found.append((entry.path, load_receipt(entry.path, checklist_count)))
    return found


def first_review_routes(report):
    return review_continuity.first_review_routes(report)


def verify_local_edits(receipt):
    """Reconstruct exact reviewed bytes from the current files, without executing review text."""
    report, binding = receipt["report"], receipt["binding"]
    if (receipt["round"] != 1 or "unattended" in receipt or binding["point"] != 3
            or not binding.get("first_review") or report["decision"] != "待整改"):
        raise ValueError("仅新合同汇报前首审的可验收整改适用")
    routes = first_review_routes(report)
    if not routes["local"] or routes["recheck"]:
        raise ValueError("不是全部阻断均可本地验收")
    edits = {}
    for item in report["findings"]:
        if item["kind"] == "blocking":
            for edit in item["closure"]["edits"]:
                edits.setdefault(edit["path"], []).append(edit)
    verified = []
    for entry in binding["files"]:
        path = entry["path"]
        if os.path.realpath(path) != path:
            raise ValueError("受控路径已重定向: " + path)
        current = Path(path).read_bytes()
        original = current
        for edit in reversed(edits.get(path, [])):
            before, after = (edit[key].encode("utf-8") for key in ("before", "after"))
            if original.count(after) != 1:
                raise ValueError("替换结果缺失或不唯一: " + path)
            original = original.replace(after, before, 1)
            if original.count(before) != 1:
                raise ValueError("首审原文不唯一: " + path)
        if sha256_hex(original) != entry["sha256"]:
            raise ValueError("存在未验收整改或绑定文件漂移: " + path)
        if path in edits:
            spans = []
            for edit in edits[path]:
                before, after = (edit[key].encode("utf-8") for key in ("before", "after"))
                start = original.find(before)
                if start < 0 or original.find(before, start + 1) >= 0:
                    raise ValueError("每项更正必须独立定位到首审原文: " + path)
                spans.append((start, start + len(before), after))
            rebuilt, end = [], 0
            for start, stop, after in sorted(spans):
                if start < end:
                    raise ValueError("首审更正相互覆盖: " + path)
                rebuilt.extend((original[end:start], after))
                end = stop
            if b"".join([*rebuilt, original[end:]]) != current:
                raise ValueError("当前正文不是首审批准的独立替换结果: " + path)
            verified.append({"path": path, "sha256": sha256_hex(current)})
    return verified


def review_result(receipt, path, reused=False):
    decision = (receipt.get("report") or {}).get("decision", "未完成")
    passed = decision == "通过"
    completed = receipt.get("report") is not None and receipt.get("error") is None
    fixture = "unattended" in receipt
    action = review_continuity.receipt_action(receipt)
    repairs = [f["id"] for f in (receipt.get("report") or {}).get("findings", [])
               if isinstance(f.get("repair"), dict) and f["repair"].get("status") == "patch_proposed"]
    candidate = receipt_context(receipt)["scope"] == "isolated_candidate"
    return {"ok": passed, "review_completed": completed, "gate_passed": passed and not fixture and not candidate,
            **({"candidate_gate_passed": passed} if candidate else {}),
            **({"offline_fixture": True, "fixture_gate_passed": passed} if fixture else {}),
            "decision": decision, "stage": "done", "round": receipt["round"],
            "cycle": cycle_of(receipt),
            "revision": receipt.get("revision", 1), "context": receipt_context(receipt),
            **action,
            "proposed_repair_ids": repairs,
            "review_counted": receipt.get("review_counted", receipt.get("report") is not None),
            "receipt": os.path.abspath(path), "reused": reused, "binding": receipt["binding"],
            **({"receipt_sha256": sha256_hex(open_bytes(path))}
               if "local_verification_ids" in action and os.path.isfile(path) else {}),
            "error": receipt.get("error")}, (0 if passed else 2 if decision == "未完成" else 3)


def redact_response_body(raw, credential=None):
    """Keep the full response envelope, removing credentials from decoded strings."""
    token_patterns = r"(?i:\bBearer[ \t]+[A-Za-z0-9._~+/=-]+|\bsk-[A-Za-z0-9_-]+)"
    secrets = re.compile(re.escape(credential) + "|" + token_patterns if credential else token_patterns)
    replacement = "[REDACTED]"

    def text(value):
        return secrets.sub(replacement, value)

    def clean(value):
        if isinstance(value, str):
            return text(value)
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, dict):
            return {text(key): clean(item) for key, item in value.items()}
        return value

    def payload(value):
        try:
            original = json.loads(value)
        except (ValueError, TypeError):
            return text(value)
        redacted = clean(original)
        return value if redacted == original else json.dumps(redacted, ensure_ascii=True)

    def redact_deltas(values):
        # Match across event boundaries and keep each unaffected character in its original event.
        joined = "".join(values)
        matches = iter(secrets.finditer(joined))
        match = next(matches, None)
        offset = 0
        for value in values:
            end = offset + len(value)
            pieces = []
            start = offset
            while match is not None and match.start() < end:
                if match.start() >= offset:
                    pieces.extend((joined[start:match.start()], replacement))
                start = match.end()
                if start > end:
                    break
                match = next(matches, None)
            pieces.append(joined[start:end])
            yield "".join(pieces)
            offset = end

    if any(line.startswith("data:") for line in raw.splitlines()):
        lines = raw.splitlines(keepends=True)
        deltas = []
        event_name = None
        for index, line in enumerate(lines):
            if not line.strip():
                event_name = None
            elif line.startswith("event:"):
                event_name = line[6:].strip()
            if not line.startswith("data:"):
                lines[index] = text(line)
                continue
            data = line[5:].rstrip("\r\n")
            try:
                frame = json.loads(data)
            except ValueError:
                frame = None
            if (isinstance(frame, dict) and "output_text" in str(frame.get("type") or event_name or "")
                    and isinstance(frame.get("delta"), str)):
                deltas.append((index, data, frame))
                continue
            redacted = clean(frame) if frame is not None else text(data)
            if frame is not None:
                redacted = data if redacted == frame else json.dumps(redacted, ensure_ascii=True)
            lines[index] = "data:" + redacted + line[5 + len(data):]
        values = [frame["delta"] for _, _, frame in deltas]
        for (index, data, frame), value in zip(deltas, redact_deltas(values)):
            redacted = {text(key): value if key == "delta" else clean(item) for key, item in frame.items()}
            if redacted != frame:
                lines[index] = "data:" + json.dumps(redacted, ensure_ascii=True) + lines[index][5 + len(data):]
        return "".join(lines)
    return payload(raw)


def save_terminal_response(pack, binding, raw, saved, receipt):
    """Persist receipt of a full response before checking mutable current inputs."""
    intent_id, guard_id = receipt["intent_id"], receipt["guard_id"]
    if not isinstance(intent_id, str) or not intent_id:
        raise ValueError("terminal response requires the original send intent")
    path = review_continuity.response_record_path(pack, guard_id)
    key = sha256_hex(json.dumps([binding["review_id"], binding["point"]], ensure_ascii=False).encode())
    lock = os.path.join(os.path.dirname(os.path.abspath(pack)), ".review-send-" + key + ".lock")
    guard = review_ledger._read_json(lock)
    if (guard.get("guard_id") != guard_id or guard.get("pack_sha256") != binding["pack_sha256"]
            or guard.get("review_id") != binding["review_id"] or guard.get("point") != binding["point"]
            or review_ledger.norm_path(guard["pack"]) != review_ledger.norm_path(pack)):
        raise ValueError("send guard changed before saving the terminal response")
    saved_bytes = saved.encode("utf-8")
    diagnostic = upstream_diagnostic(saved)
    value = dict(schema="research-session/review-response/v2", binding=binding,
                 intent_id=intent_id, guard_id=guard_id, guard=review_ledger._bound_file(lock),
                 cycle=receipt["cycle"], revision=receipt["context"]["revision"], response_received=True,
                 response_sha256=sha256_hex(raw.encode("utf-8")), response_bytes=len(raw.encode("utf-8")),
                 response_hash_scope="transport_normalized_utf8",
                 response_body={"text": saved, "sha256": sha256_hex(saved_bytes), "bytes": len(saved_bytes),
                                "encoding": "utf-8",
                                "redaction": "configured_credential_and_bearer_sk_patterns"},
                 upstream={key: diagnostic[key] for key in ("response_id", "response_status")
                           if key in diagnostic},
                 receipt_draft=receipt,
                 gate_passed=False, review_completed=False, review_counted=False,
                 created_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=".review-response-",
                                         suffix=".pending", dir=os.path.dirname(path), delete=False) as stream:
            pending = stream.name
            json.dump(value, stream, ensure_ascii=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(review_ledger._long_path(pending), review_ledger._long_path(path))
    finally:
        if pending is not None:
            os.unlink(pending)
    return review_ledger._bound_file(path)


def save_failed_attempt(pack, binding, details, cap):
    """Persist diagnostics without a substantive round or an immutable review receipt."""
    value = dict(details, schema="research-session/review-attempt/v1", binding=binding,
                 max_output_tokens=cap, review_counted=False, review_completed=False, gate_passed=False,
                 created_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    fd, pending = tempfile.mkstemp(prefix=".review-attempt-", suffix=".pending",
                                   dir=os.path.dirname(os.path.abspath(pack)))
    path = os.path.abspath(pack) + ".attempt-" + uuid.uuid4().hex + ".json"
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(value, fh, ensure_ascii=True, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.link(review_ledger._long_path(pending), review_ledger._long_path(path))
    finally:
        os.unlink(pending)
    return path


def upstream_diagnostic(raw):
    """只提取错误字段，不回显请求正文、凭据或整个响应。"""
    payloads = []
    try:
        payloads.append(json.loads(raw))
    except (ValueError, TypeError):
        for line in raw.splitlines():
            if line.strip().startswith("data:"):
                try:
                    payloads.append(json.loads(line.strip()[5:].strip()))
                except (ValueError, TypeError):
                    pass
    result = {}
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        response = payload.get("response") or payload
        if not isinstance(response, dict):
            continue
        if response.get("id"):
            result["response_id"] = response["id"]
        if response.get("status"):
            result["response_status"] = response["status"]
        details = response.get("incomplete_details")
        if isinstance(details, dict) and details.get("reason"):
            result["reason"] = details["reason"]
        error = response.get("error") or payload.get("error")
        if not error and payload.get("type") == "error":
            error = payload
        if isinstance(error, dict):
            for key in ("code", "type", "message"):
                if error.get(key):
                    value = str(error[key])[:1000]
                    value = re.sub(r"(?i)Bearer\s+\S+|\bsk-[A-Za-z0-9_-]+", "[REDACTED]", value)
                    result[key] = value
        elif isinstance(error, str):
            result["message"] = re.sub(r"(?i)Bearer\s+\S+|\bsk-[A-Za-z0-9_-]+", "[REDACTED]", error[:1000])
    if ("data:" in raw and has_failed_response(raw)
            and not result.get("reason") and not result.get("message")):
        result["reason"] = "stream_failed_or_ended_without_completion"
    return result


def review_usage(raw):
    for line in [raw, *(line.strip()[5:].strip() for line in reversed(raw.splitlines())
                        if line.strip().startswith("data:"))]:
        try:
            payload = json.loads(line)
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        response = payload.get("response") or payload
        usage = response.get("usage") if isinstance(response, dict) else None
        if not isinstance(usage, dict):
            continue
        result = {key: usage[key] for key in ("input_tokens", "output_tokens", "billed_cny_fen")
                  if type(usage.get(key)) is int and usage[key] >= 0}
        cached = usage.get("input_tokens_details")
        if isinstance(cached, dict) and type(cached.get("cached_tokens")) is int and cached["cached_tokens"] >= 0:
            result["cached_input_tokens"] = cached["cached_tokens"]
        return result
    return {}


def finish_review(args, scope, binding, pack_bytes, checklist_count):
    """Complete an already-written package from its original response, locally."""
    ledger = review_ledger
    pack = os.path.abspath(args.pack)
    receipt_path = pack + ".review.json"
    key = sha256_hex(json.dumps([binding["review_id"], binding["point"]], ensure_ascii=False).encode())
    guard_path = os.path.join(scope["canonical"], ".review-send-" + key + ".lock")
    with ledger.refreshed_history(args.ledger_dir, scope) as entries:
        if not os.path.isfile(guard_path):
            receipt = load_receipt(receipt_path, checklist_count)
            registered = ledger.receipt_entry(scope, binding, receipt_path, receipt, cycle_of(receipt))
            if receipt["binding"] != binding or not any(
                    entry["kind"] == "receipt" and entry["receipt_sha256"] == registered["receipt_sha256"]
                    and entry["project_id"] == scope["project_id"] for entry in entries):
                raise ValueError("no matching completed review to reconcile")
            if make_binding(args, binding["model"], binding["pack_sha256"], for_send=False,
                            sent_at=review_evidence.receipt_send_time(receipt)) != binding:
                raise ValueError("current review inputs changed during local closeout")
            return receipt_path
        guard_raw, guard = ledger._read_json_snapshot(guard_path)
        if ledger.norm_path(guard["pack"]) != ledger.norm_path(pack):
            raise ValueError("original send guard belongs to another package")
        pending = os.path.join(scope["canonical"], ".audit-receipt-" + guard["guard_id"] + ".pending")
        published = os.path.isfile(receipt_path)
        source = receipt_path if published else pending
        owner = ledger._pid_started_at(guard["pid"])
        if owner is not None and owner == guard["owner_started_at"]:
            raise ValueError("original review owner is still running")
        if os.path.isfile(source):
            raw = open_bytes(source)
            receipt = json.loads(raw)
        else:
            state = review_continuity.inspect_send_state(pack, binding["review_id"], binding["point"])
            if not state.get("local_closeout_available") or not state.get("current_inputs_match"):
                raise ValueError("no complete response matches the original package and current inputs")
            proof = state["terminal_response"]
            response_raw = open_bytes(proof["path"])
            if sha256_hex(response_raw) != proof["sha256"]:
                raise ValueError("saved terminal response changed during closeout")
            receipt = json.loads(response_raw)["receipt_draft"]
            receipt["terminal_response"] = proof
            raw = receipt_bytes(receipt)
        if (receipt["binding"] != binding or receipt["guard_id"] != guard["guard_id"]
                or open_bytes(pack) != pack_bytes or ledger.norm_path(receipt["pack"]["path"]) != ledger.norm_path(pack)):
            raise ValueError("saved receipt or package no longer matches the original request")
        proof = receipt["terminal_response"]
        response_raw = open_bytes(proof["path"])
        response = json.loads(response_raw)
        if (sha256_hex(response_raw) != proof["sha256"]
                or response.get("guard", {}).get("sha256") != sha256_hex(guard_raw)
                or response.get("binding") != binding or response.get("intent_id") != receipt["intent_id"]
                or response.get("guard_id") != guard["guard_id"]):
            raise ValueError("saved terminal response belongs to another guard generation")
        intents = [entry for entry in entries if entry["kind"] == "send_intent"
                   and entry.get("intent_id") == receipt["intent_id"]]
        if (len(intents) != 1 or intents[0]["project_id"] != scope["project_id"]
                or ledger._object_key(intents[0]) != (binding["review_id"], binding["point"])
                or ledger.norm_path(intents[0]["pack"]) != ledger.norm_path(pack)
                or intents[0]["pack_sha256"] != binding["pack_sha256"]):
            raise ValueError("original send intent is missing or inconsistent")
        sent_at = review_evidence.receipt_send_time(receipt)
        if not review_evidence.timestamp(guard["created_at"]) <= sent_at + datetime.timedelta(seconds=1):
            raise ValueError("saved receipt predates the original send guard")
        if make_binding(args, binding["model"], binding["pack_sha256"], for_send=False, sent_at=sent_at) != binding:
            raise ValueError("current review inputs changed during local closeout")
        pack_record = receipt["pack"]
        before = pack_bytes[:pack_record["before_bytes"]]
        if sha256_hex(before) != binding["pack_sha256"]:
            raise ValueError("original package bytes changed before local closeout")
        appendix = pack_record.get("appendix")
        if not os.path.isfile(source):
            if (sha256_hex(pack_bytes) != binding["pack_sha256"]
                    or receipt.get("previous") != (os.path.abspath(args.previous) if args.previous else None)
                    or has_failed_response(response["response_body"]["text"])
                    or receipt["raw_report"] != extract_text(response["response_body"]["text"])):
                raise ValueError("saved response or previous receipt does not match the original request")
            if receipt["report"] is not None:
                baseline = None
                if args.previous and not args.version_review:
                    baseline = load_receipt(args.previous, checklist_count)
                    if args.corrected_previous:
                        baseline, _ = recover_corrected_baseline(
                            args.previous, baseline, checklist_count, args.corrected_previous, args.ledger_dir)
                    elif args.recover_previous_format:
                        baseline, _ = recover_format_baseline(args.previous, baseline, checklist_count)
                report = parse_review(receipt["raw_report"], checklist_count, baseline, binding.get("disputes"),
                                      first_review=binding.get("first_review") if baseline is None else None)
                if (report != receipt["report"] or receipt["review_counted"] is not True
                        or receipt["round"] != (baseline["round"] + 1 if baseline else 1)):
                    raise ValueError("saved receipt draft does not match the parsed response")
            stage_receipt(pending, raw)
        if not published and isinstance(appendix, str):
            expected = before + appendix.encode("utf-8")
            if (sha256_hex(expected) != pack_record["after_sha256"] or not expected.startswith(pack_bytes)
                    or receipt["raw_report"].rstrip() not in appendix):
                raise ValueError("saved package appendix is not an exact continuation of the current bytes")
            if expected != pack_bytes:
                with open(ledger._long_path(pack), "r+b") as stream:
                    if (not ledger._ordinary_unlinked_file(pack) or os.fstat(stream.fileno()).st_nlink != 1
                            or not os.path.samestat(os.fstat(stream.fileno()), os.stat(pack)) or stream.read() != pack_bytes):
                        raise ValueError("package changed during closeout")
                    stream.write(expected[len(pack_bytes):])
                    stream.flush()
                    os.fsync(stream.fileno())
        receipt = load_receipt(source, checklist_count, raw=raw)
        if not published:
            os.link(ledger._long_path(pending), ledger._long_path(receipt_path))
        registration = ledger.receipt_entry(scope, binding, receipt_path, receipt, cycle_of(receipt))
        ledger_file = ledger.ledger_path(args.ledger_dir)
        ledger._append_locked(args.ledger_dir, ledger_file, [registration])
        if os.path.isfile(pending) and os.path.samefile(pending, receipt_path):
            os.unlink(ledger._long_path(pending))
        receipt_lock = receipt_path + ".lock"
        if os.path.isfile(receipt_lock) and os.stat(receipt_lock).st_size == 0:
            os.unlink(ledger._long_path(receipt_lock))
        ledger._release_guard_locked(args.ledger_dir, ledger_file, guard_path, guard["guard_id"], sha256_hex(guard_raw))
    return receipt_path


def receipt_bytes(receipt):
    return (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def stage_receipt(path, raw):
    with tempfile.NamedTemporaryFile(prefix=".review-receipt-", suffix=".writing",
            dir=review_ledger._long_path(os.path.dirname(path)), delete=False) as temporary:
        staged_path = temporary.name
        try:
            temporary.write(raw)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary.close()
            os.link(staged_path, review_ledger._long_path(path))
        finally:
            temporary.close()
            os.unlink(staged_path)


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
    ap.add_argument("--retry-truncated-tokens", type=int,
                    help="显式授权max_output_tokens截断后仅重试一次的更高cap；缺省不重试、不增预算")
    ap.add_argument("--unattended-state", help="已认领的 v2 运行台账")
    ap.add_argument("--unattended-action", help="台账内固定复核动作")
    ap.add_argument("--reference", default=REFERENCE_MD, help="必查项真源 md")
    ap.add_argument("--inputs", help="受控文件 JSON 清单：review_id 与 files[{path,sha256}]")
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
    ap.add_argument("--recovery-type", choices=tuple(_RECOVERY_COMMANDS))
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


_RECOVERY_EVIDENCE_FLAGS = ("--recovery-evidence", "--recovery-sha256", "--confirm-recovery-review")

# 动作登记项包含旧旗标（可为 None）、输出 stage 和处理函数。保留 stage 字面量供契约检查。
# 新操作在此登记，诊断对应关系只改 _recovery_options，不在 _dispatch_main 按族加分支。
_RECOVERY_COMMANDS = {
    "send-lock": (_RECOVERY_EVIDENCE_FLAGS, {
        "template": ("--recovery-template", {"stage": "recovery_template"},
                     review_ledger.send_lock_recovery_template),
        "apply": ("--recover-send-lock", {"stage": "send_lock_recovery"}, review_ledger.recover_send_lock),
        "revoke": ("--revoke-send-recovery", {"stage": "recovery_revocation"}, review_ledger.revoke_send_recovery),
    }),
    "fixture": (("--fixture-attestation", "--fixture-sha256", "--confirm-independent-review"), {
        "template": ("--fixture-template", {"stage": "fixture_template"}, review_ledger.fixture_attestation_template),
        "apply": ("--resolve-fixture", {"stage": "fixture_resolution"}, review_ledger.resolve_reviewed_fixture),
        "revoke": ("--revoke-fixture", {"stage": "fixture_revocation"}, review_ledger.revoke_false_receipt_resolution),
    }),
    "deadlock": (("--deadlock-attestation", "--deadlock-sha256", "--confirm-independent-review"), {
        "template": ("--deadlock-template", {"stage": "deadlock_template"}, review_ledger.deadlock_attestation_template),
        "apply": ("--resolve-deadlock", {"stage": "deadlock_resolution"}, review_ledger.resolve_deadlock),
        "revoke": ("--revoke-deadlock", {"stage": "deadlock_revocation"}, review_ledger.revoke_deadlock_resolution),
    }),
    "intent": ((), {
        "apply": ("--resolve-ledger", {"stage": "ledger_resolution"}, review_ledger.resolve_intent),
    }),
}


def _recovery_options(target):
    options = {
        "send_intent": {"intent": "核对原请求和已登记回执，缺少终态证据时保留未知"},
        "lock": {"send-lock": "核对锁实例、原进程、完整发送历史和独立核查记录",
                 "deadlock": "仅用于来源不明的历史残留，先独立核实并留存原件"},
        "receipt": {"fixture": "核对非权威夹具的原件、生成来源和独立审核记录",
                    "deadlock": "核查原回执的位置、来源及其与台账的绑定"},
        "unreadable": {"deadlock": "核对不可解析的条目及其独立审核证据"},
        "coverage": {"deadlock": "先恢复扫描可读性。历史残留须独立审核并绑定扫描根"},
    }
    return options.get(target["kind"], {})


def _run_recovery(args, family, action, entry_id, evidence_flags, evidence_values):
    home = args.ledger_dir
    _, actions = _RECOVERY_COMMANDS[family]
    _, stage, handle = actions[action]
    if family == "intent":
        if not args.ledger_note or not args.ledger_note.strip():
            emit({"ok": False, "stage": "args", "error": "--resolve-ledger 须同时给 --ledger-note 说明核查依据"}, 2)
        try:
            result = handle(home, entry_id, args.ledger_note.strip(), receipt_path=args.ledger_receipt)
            emit({"ok": True, **stage, "local_only": True, **result}, 0)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            emit({"ok": False, **stage, "error": str(exc)}, 2)

    base = {"ok": True, "local_only": True, "gate_passed": False}
    try:
        if action == "template":
            emit({**base, **stage, "template": handle(home, entry_id)}, 0)
        if action == "revoke":
            result = handle(home, entry_id, args.ledger_note)
            fields = result if family == "send-lock" else {"resolution": result}
            emit({**base, **stage, **fields}, 0)
        evidence, digest, confirmed = evidence_values
        if not evidence or not digest:
            raise ValueError(f"须提供 {evidence_flags[0]} 和 {evidence_flags[1]}")
        if not args.dry_run and not confirmed:
            raise ValueError(f"应用前须核对独立核查原件并给出 {evidence_flags[2]}")
        result = handle(home, entry_id, evidence, digest, dry_run=args.dry_run)
        fields = result if family == "send-lock" else {"resolution": result, "applied": not args.dry_run}
        emit({**base, **stage, **fields}, 0)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        # 旧命令的错误输出沿用该族的 apply stage。
        _, error_stage, _ = actions.get("apply", actions[action])
        emit({**base, **error_stage, "ok": False, "error": str(exc)}, 2)


def _dispatch_recovery(args):
    used = {arg.partition("=")[0] for arg in sys.argv[1:] if arg.startswith("--")}
    parsed = {"--" + name.replace("_", "-"): value for name, value in vars(args).items()}
    # Detect parsed aliases too: argparse abbreviations must not fall through to sending.
    unified = any(value is not None for value in (args.review_recovery, args.recovery_type, args.recovery_action))
    legacy = next(((family, action, flag, evidence_flags)
                   for family, (evidence_flags, actions) in _RECOVERY_COMMANDS.items()
                   for action, (flag, _, _) in actions.items() if flag and parsed[flag] is not None), None)
    allowed = {"--ledger-dir"}
    evidence_flags = ()
    if unified:
        action = args.recovery_action or "diagnose"
        family, entry_id = args.recovery_type, args.review_recovery
        allowed.update(("--review-recovery", "--recovery-action"))
        if action != "diagnose":
            allowed.add("--recovery-type")
        evidence_flags = _RECOVERY_EVIDENCE_FLAGS
    elif legacy:
        family, action, flag, evidence_flags = legacy
        entry_id = parsed[flag]
        allowed.add(flag)
    else:
        auxiliary = {flag for flags, _ in _RECOVERY_COMMANDS.values() for flag in flags}
        if any(parsed[flag] not in (None, False) for flag in auxiliary | {"--ledger-note", "--ledger-receipt"}):
            emit({"ok": False, "stage": "args", "error": "复核恢复参数须配合对应的恢复命令"}, 2)
        return

    _, actions = _RECOVERY_COMMANDS.get(family, ((), {}))
    if action == "apply":
        if family == "intent":
            allowed.update(("--ledger-note", "--ledger-receipt"))
        else:
            allowed.update((*evidence_flags, "--dry-run"))
    elif action == "revoke":
        allowed.add("--ledger-note")
    valid_action = family is None if action == "diagnose" else action in actions
    extra = " ".join(sorted(used - allowed))
    if not entry_id:
        emit({"ok": False, "stage": "args", "error": "复核恢复须给出台账记录编号"}, 2)
    if extra:
        emit({"ok": False, "stage": "args", "error": "复核恢复不接受这些参数：" + extra}, 2)
    if not valid_action:
        emit({"ok": False, "stage": "args", "error": "该恢复动作不适用于所选类型"}, 2)

    # 旧命令沿用各处理函数的目标校验；孤锁撤销接收的是 recovery_id。
    if unified and (family, action) != ("send-lock", "revoke"):
        try:
            target = review_ledger.recovery_target(args.ledger_dir, entry_id)
            options = _recovery_options(target)
            if action == "diagnose":
                emit({"ok": True, "stage": "recovery_diagnosis", "local_only": True,
                      "target": target, "recovery_options": options}, 0)
            if family not in options:
                raise ValueError("所选恢复类型不适用于该台账记录")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            emit({"ok": False, "stage": "recovery_diagnosis", "local_only": True, "error": str(exc)}, 2)
    _run_recovery(args, family, action, entry_id, evidence_flags,
                  tuple(parsed[flag] for flag in evidence_flags))


def _dispatch_main(*, offline_transport=None):
    global REQUEST_STARTED, RECEIPT_PUBLISHED, GUARDED_ID, GUARD_INSTANCE
    REQUEST_STARTED = RECEIPT_PUBLISHED = False
    GUARDED_ID = GUARD_INSTANCE = None
    args = parse_command()
    if args.new_cycle is not None:
        emit({"ok": False, "stage": "migration", "local_only": True,
              "error": "--new-cycle 已移除；使用 --previous、原 review_id 和经本地核验的整改证据继续"}, 2)
    _dispatch_recovery(args)
    if args.probe and (args.dry_run or args.finish_review):
        emit({"ok": False, "stage": "args", "error": "provider probe cannot be combined with a local operation"}, 2)
    if args.register_task_stop:
        allowed = {"--register-task-stop", "--task-approval", "--ledger-dir"}
        if (not args.task_approval or any(value.split("=", 1)[0] not in allowed
                                          for value in sys.argv[1:] if value.startswith("--"))):
            emit({"ok": False, "stage": "args", "error": "task stop requires only terminal evidence and task approval"}, 2)
        try:
            import review_task
            from types import SimpleNamespace
            task_id = review_task.register_stop(args.register_task_stop, args.task_approval,
                                                args.ledger_dir, SimpleNamespace(**globals()))
            emit({"ok": False, "stage": "task_stop_registered", "local_only": True, "task_id": task_id}, 0)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            emit({"ok": False, "stage": "binding", "error": str(exc)}, 2)
    if args.finish_review and (not args.pack or not args.point or not args.inputs
            or args.dry_run or args.unattended_state or args.unattended_action
            or args.ledger_backfill or args.probe or args.lint_pack
            or args.validate_report or args.show_contract
            or args.verify_local_edits or args.expected_receipt_sha256):
        emit({"ok": False, "stage": "args", "error": "--finish-review requires original send arguments"}, 2)
    if args.version_review and (not args.previous or args.unattended_state
            or args.recover_previous_format or args.corrected_previous
            or args.retry_truncated_tokens is not None):
        emit({"ok": False, "stage": "args", "error": "version review needs --previous and cannot mix recovery, fixture or retry"}, 2)
    if args.version_approval and not args.version_review:
        emit({"ok": False, "stage": "args", "error": "--version-approval is only for --version-review"}, 2)
    if args.task_approval and (args.unattended_state or args.unattended_action
            or args.retry_truncated_tokens is not None or args.ledger_backfill):
        emit({"ok": False, "stage": "args", "error": "task continuation cannot mix maintenance, fixture or retry operations"}, 2)
    if args.verify_local_edits is not None or args.expected_receipt_sha256 is not None:
        try:
            if (len(sys.argv) != 5 or not args.verify_local_edits
                    or not re.fullmatch(r"[a-fA-F0-9]{64}", args.expected_receipt_sha256 or "")):
                raise ValueError("只接受 --verify-local-edits 及首次送审时留存的 --expected-receipt-sha256")
            path = os.path.abspath(args.verify_local_edits)
            raw = open_bytes(path)
            if sha256_hex(raw) != args.expected_receipt_sha256.lower():
                raise ValueError("回执与首次送审时留存的摘要不符")
            _, items = load_checklist(3, REFERENCE_MD)
            receipt = load_receipt(path, len(items), raw=raw)
            binding = rules_binding(REFERENCE_MD)
            previous_rules = receipt["binding"]["rules_sha256"]
            transition = None
            if previous_rules != binding["rules_sha256"]:
                transition = compatible_rules_transition(previous_rules, binding)
            verified = verify_local_edits(receipt)
            if raw != open_bytes(path):
                raise ValueError("核对过程中复核回执变化")
            emit({"ok": False, "local_only": True, "local_release_ready": True,
                  "disposition": "locally_verified", "decision": receipt["report"]["decision"],
                  "review_completed": True, "receipt": path, "receipt_sha256": sha256_hex(raw),
                  "verified_files": verified, "rules_transition": transition,
                  "stage": "verify_local_edits"}, 0)
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
            emit({"ok": False, "local_only": True, "local_release_ready": False,
                  "stage": "verify_local_edits", "error": str(exc)}, 2)
    if args.unattended_state or args.unattended_action:
        if offline_transport is None:
            emit({"ok": False, "stage": "unattended", "error": "此版本仅支持离线运行夹具；不开放真实无人送审"}, 2)
        if (not args.unattended_state or not args.unattended_action or args.retry_truncated_tokens is not None or
            args.recover_previous_format or args.model or args.ledger_dir or args.probe or
            args.ledger_backfill or args.reference != REFERENCE_MD or
            args.port != DEFAULT_PORT or args.no_stream or args.transport != "responses" or
            args.provider_config or args.responses_url or args.api_key_env):
            emit({"ok": False, "stage": "unattended", "error": "无人值守只接受固定路由；不得重试、换模或新建周期"}, 2)

    if args.corrected_previous and (not args.previous or args.recover_previous_format
            or args.validate_report or args.show_contract or args.lint_pack or args.probe
            or args.unattended_state or args.ledger_backfill):
        emit({"ok": False, "stage": "args", "error": "格式纠正侧件仅用于原回执的有界增量复核"}, 2)
    if args.recover_previous_format and (not args.previous or args.validate_report or args.show_contract or args.lint_pack):
        emit({"ok": False, "stage": "args", "error": "格式恢复仅用于带--previous的增量包/预检"}, 2)
    if args.timeout <= 0:
        emit({"ok": False, "stage": "args", "error": "timeout须为正"}, 2)
    if args.max_output_tokens <= 0 or (args.retry_truncated_tokens is not None
                                      and args.retry_truncated_tokens <= args.max_output_tokens):
        emit({"ok": False, "stage": "args", "error": "输出cap须为正，截断重试cap须大于首次cap"}, 2)

    if args.ledger_backfill:
        try:
            summary = review_ledger.backfill(args.ledger_backfill, args.ledger_dir, read_only=args.dry_run)
            emit({"ok": True, "stage": "ledger_backfill", "local_only": True, **summary}, 0)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            emit({"ok": False, "stage": "ledger_backfill", "error": str(exc)}, 2)

    if args.lint_pack:
        try:
            if not args.pack:
                raise ValueError("--lint-pack须提供--pack和--inputs")
            with open(args.pack, "rb") as fh:
                lint = review_evidence.lint_pack(fh.read(), load_inputs(args.inputs))
            emit({"ok": False, "stage": "pack_lint", "local_only": True, "pack_lint": lint}, 0)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            emit({"ok": False, "stage": "pack_lint", "local_only": True, "error": str(exc)}, 2)

    if args.validate_report or args.show_contract:
        try:
            if not args.point:
                raise ValueError("离线校验/合同输出须指定 --point")
            _, items = load_checklist(args.point, args.reference)
            previous = None
            previous_revision = 1
            if args.previous:
                previous = {"report": parse_review(read_saved_report(args.previous, len(items)), len(items))}
                if args.version_review:
                    previous_revision = review_version.revision(load_receipt(args.previous, len(items)))
            if args.version_review:
                previous = None
            saved = None
            if args.validate_report:
                try:
                    container = json.loads(open_bytes(args.validate_report))
                except ValueError:
                    container = None
                if isinstance(container, dict) and container.get("schema", "").startswith("research-session/review/"):
                    saved = load_receipt(args.validate_report, len(items))
                    if receipt_context(saved)["stage"] == "version_initial":
                        previous = None
            first_review = (saved["binding"].get("first_review") if saved and saved["round"] == 1
                            else load_inputs(args.inputs).get("first_review") if args.inputs and not previous else None)
            contract = review_contract(len(items), previous, first_review=first_review)
            value = {"ok": False, "stage": "local_validation", "schema_validated": True,
                     "local_only": True, "contract": contract}
            value["context"] = receipt_context(saved) if saved else {
                "scope": "isolated_candidate" if first_review else "formal",
                "stage": "version_initial" if args.version_review else "remediation" if previous else "initial",
                "report_contract": contract["version"],
                "plugin_version": run_manifest.component_versions().get("plugin", "unknown"),
                "revision": previous_revision + 1 if args.version_review else 1,
                "interpretation": "current_contract"}
            if args.validate_report:
                value["report"] = parse_review(read_saved_report(args.validate_report, len(items)), len(items), previous,
                                               first_review=first_review)
            emit(value, 0)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            emit({"ok": False, "stage": "local_validation", "schema_validated": False,
                  "local_only": True, "error": str(exc)}, 2)

    if args.probe:
        try:
            route = responses_route(args, args.model)
            models_url = route["url"][:-len("responses")] + "models"
            status, raw = http_get_models(models_url, min(args.timeout, 30), provider_api_key(route))
        except ProviderNotConfigured:
            emit({"ok": False, "stage": "probe", "error": "provider_not_configured",
                  "request_started": False}, 2)
        except Exception as exc:
            emit(
                {"ok": False, "stage": "probe", "error": "%s: %s" % (type(exc).__name__, exc)},
                2,
            )
        ids = []
        try:
            payload = json.loads(raw)
            for row in payload.get("data") or []:
                if isinstance(row, dict) and row.get("id"):
                    ids.append(row["id"])
        except Exception:
            pass
        emit({"ok": status == 200, "stage": "probe", "status": status, "models": ids},
             0 if status == 200 else 2)

    if args.replace_unknown and (not args.task_approval or args.retry_truncated_tokens
                                 or args.version_review or args.unattended_state):
        emit({"ok": False, "stage": "args", "error": "replacement needs the original task and permits one request"}, 2)
    if not args.pack or not args.point:
        emit({"ok": False, "stage": "args", "error": "--pack 与 --point 均为必填"}, 2)

    if args.dry_run or args.finish_review:
        return _run_review(args, offline_transport)
    if not args.inputs:
        emit({"ok": False, "stage": "args", "error": "实际送审须 --inputs"}, 2)
    return _guarded_send(args, offline_transport)


def _run_review(args, offline_transport):
    global REQUEST_STARTED, RECEIPT_PUBLISHED
    unattended = None
    route = None
    if args.unattended_state or args.unattended_action:
        # 离线无人值守只走显式 offline_transport；不要求在线 provider，也不建路由。
        model = POINT_MODEL[args.point]
    elif args.dry_run:
        try:
            route = optional_responses_route(args, args.model)
        except Exception as exc:
            emit({"ok": False, "stage": "provider", "error": str(exc), "request_started": False}, 2)
        model = route["wire_model"] if route else (
            args.model or os.environ.get("RESEARCH_SESSION_MODEL") or POINT_MODEL[args.point])
    else:
        try:
            route = responses_route(args, args.model)
        except ProviderNotConfigured:
            emit({"ok": False, "stage": "provider", "error": "provider_not_configured",
                  "request_started": False}, 2)
        model = route["wire_model"]

    # ---- 1. 读包 + 正文 sha256 ----
    try:
        with open(args.pack, "rb") as fh:
            original = fh.read()
        pack_text = original.decode("utf-8")
    except Exception as exc:
        emit({"ok": False, "stage": "read_pack", "error": "%s: %s" % (type(exc).__name__, exc)}, 2)
    body_sha = sha256_hex(original)

    # ---- 2. 必查项（单一真源）----
    try:
        title, items = load_checklist(args.point, args.reference)
    except Exception as exc:
        emit({"ok": False, "stage": "checklist", "error": str(exc)}, 2)

    receipt_path = os.path.abspath(args.pack) + ".review.json"
    previous = None
    baseline = None
    recovered_previous = None
    def reuse_receipt(receipt, path):
        if args.replace_unknown:
            emit({"ok": False, "stage": "replacement", "error": "a review receipt already exists; use the receipt directly"}, 2)
        if args.dry_run:
            emit({"ok": False, "dry_run": True, "stage": "dry_run",
                  "receipt": os.path.abspath(path), "reused": False}, 0)
        summary = review_ledger.preflight(args.ledger_dir, scope, binding["review_id"], binding["point"])
        blocked = review_ledger.blocking_reason(summary)
        if blocked is not None:
            stage, message, details = blocked
            emit({"ok": False, "stage": stage, "error": message, **details}, 2)
        receipt_raw = open_bytes(path)
        if json.loads(receipt_raw) != receipt:
            raise ValueError("review receipt changed before reuse")
        digest = sha256_hex(receipt_raw)
        if not any(row.get("receipt_sha256") == digest for row in summary["canonical_receipts"]):
            raise ValueError("review receipt is not registered as canonical")
        load_receipt(path, len(items), raw=receipt_raw)
        if (make_binding(args, model, binding["pack_sha256"], for_send=False,
                         sent_at=review_evidence.receipt_send_time(receipt)) != binding
                or review_ledger.validate_scope(args.pack, binding) != scope):
            raise ValueError("current review binding changed during receipt reuse")
        result, code = review_result(receipt, path, reused=True)
        emit(result, code)

    rules_transition = None
    scope = None
    ledger_summary = None
    try:
        if args.inputs:
            scope = review_ledger.validate_scope(args.pack, load_inputs(args.inputs))
            if not args.unattended_state:
                if review_ledger.is_offline_fixture_path(args.pack):
                    raise ValueError("v4 合成项目不得使用普通预检或发送入口")
                review_ledger.verify_ledger_scope(args.ledger_dir, scope["project_root"])
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit({"ok": False, "stage": "review_scope", "error": str(exc)}, 2)
    try:
        if not original.strip():
            raise ValueError("复核包为空")
        if args.finish_review:
            inputs = load_inputs(args.inputs)
            key = sha256_hex(json.dumps([inputs["review_id"], args.point], ensure_ascii=False).encode())
            guard_path = os.path.join(scope["canonical"], ".review-send-" + key + ".lock")
            source = guard_path if os.path.isfile(guard_path) else receipt_path
            proof = review_ledger._read_json(source)
            bound_pack_sha256 = (proof["pack_sha256"] if source == guard_path else proof["binding"]["pack_sha256"])
            if source == guard_path:
                response_path = review_continuity.response_record_path(args.pack, proof["guard_id"])
                response = review_ledger._read_json(response_path)
                binding = response["binding"]
            else:
                binding = proof["binding"]
            if model != binding["model"] or bound_pack_sha256 != binding["pack_sha256"]:
                raise ValueError("saved response does not match the original model or package")
            review_ledger.bind_authoritative_ledger(args.ledger_dir, scope)
            path = finish_review(args, scope, binding, original, len(items))
            emit({"ok": False, "stage": "review_closeout", "local_only": True,
                  "receipt": path, "closeout_complete": True}, 0)
        if os.path.exists(receipt_path):
            cached = load_receipt(receipt_path, len(items))
            if cached.get("unattended"):
                raise ValueError("离线夹具回执不复用为普通或本轮复核结果")
            current = make_binding(args, model, cached["binding"]["pack_sha256"], for_send=False,
                                   sent_at=review_evidence.receipt_send_time(cached))
            if GUARDED_ID is not None and current["review_id"] != GUARDED_ID:
                raise ValueError("获取发送保护后 review_id 发生变化")
            if current != cached["binding"]:
                raise ValueError("审查对象/依赖/规则已变化；须出增量包，不得复用旧裁决")
            review_evidence.lint_pack(original[:cached["pack"]["before_bytes"]], current)
            binding = current
            reuse_receipt(cached, receipt_path)
        binding = make_binding(args, model, body_sha)
        if args.unattended_state:
            from autonomy_run import review_ticket, RunError
            try:
                unattended = review_ticket(args.unattended_state, args.unattended_action, args, binding)
                args.ledger_dir = unattended["ledger_dir"]
            except (RunError, ValueError, OSError, KeyError, TypeError) as exc:
                emit({"ok": False, "stage": "unattended", "error": str(exc)}, 2)
        if GUARDED_ID is not None and binding["review_id"] != GUARDED_ID:
            raise ValueError("获取发送保护后 review_id 发生变化")
        if scope is None:
            raise ValueError("实际送审须 --inputs")
        # A dry run has no later claim. A send refreshes history at its atomic claim.
        if args.dry_run:
            try:
                task_history = review_ledger.preview_history(args.ledger_dir, scope)
                ledger_summary = review_ledger.summarize(
                    task_history, scope["project_id"], binding["review_id"], binding["point"], scope["canonical"])
            except review_ledger.HistoryReconciliationError as exc:
                emit({"ok": False, "stage": "review_history", "error": str(exc)}, 2)
            if args.replace_unknown:
                review_ledger.check_replacement(ledger_summary, args.replace_unknown, binding, args.pack,
                                                args.task_approval, args.max_output_tokens)
            blocked = review_ledger.blocking_reason(ledger_summary, replaces_unknown=args.replace_unknown)
            if blocked is not None:
                emit({"ok": False, "stage": blocked[0], "error": blocked[1], **blocked[2]}, 2)
        related = related_receipts(args.pack, binding, len(items), fixture=bool(unattended))
        if not args.previous and re.search(
                r"(?m)^## 5\. 复核结论（[^\r\n]*自动填写）", pack_text):
            raise ValueError("已有审查意见但缺少有效回执；不得把旧包全文重新送审")
        if args.previous:
            if os.path.normcase(os.path.realpath(os.path.dirname(args.pack))) != os.path.normcase(
                    os.path.realpath(os.path.dirname(args.previous))):
                raise ValueError("复核包与上一轮回执须在同一目录")
            previous = load_receipt(args.previous, len(items))
            if args.corrected_previous:
                corrected_path = os.path.abspath(args.corrected_previous)
                bound_paths = {os.path.normcase(f["path"]) for f in binding["files"]}
                if not {os.path.normcase(os.path.realpath(p)) for p in
                        (args.previous, corrected_path)}.issubset(bound_paths):
                    raise ValueError("原回执和格式纠正侧件必须列入本轮绑定")
                previous, recovered_previous = recover_corrected_baseline(
                    args.previous, previous, len(items), corrected_path, args.ledger_dir)
                if not {os.path.normcase(os.path.realpath(row["path"])) for row in
                        recovered_previous["artifact_files"]}.issubset(bound_paths):
                    raise ValueError("格式纠正请求、原始返回和共享认领必须列入本轮绑定")
            if args.recover_previous_format:
                if os.path.normcase(os.path.realpath(os.path.dirname(args.pack))) != os.path.normcase(
                        os.path.realpath(os.path.dirname(args.previous))):
                    raise ValueError("格式恢复增量包须与原回执同目录，以核对已有轮次")
                previous, recovered_previous = recover_format_baseline(args.previous, previous, len(items))
            baseline = None if args.version_review else previous
            if previous["schema"] == review_version.V2_SCHEMA and not args.version_review:
                related = [(p, r) for p, r in related
                           if r.get("revision", 1) == previous["revision"] and cycle_of(r) == cycle_of(previous)]
            review_contract(len(items), baseline)
            if unattended and (previous.get("unattended", {}).get("run_id") != unattended["run_id"] or
                               previous.get("report") is None or previous["round"] != unattended["round"] - 1 or
                               previous["report"]["decision"] == "通过"):
                raise ValueError("无人值守续轮必须使用同一运行上一有效未通过回执")
            if not unattended and previous.get("unattended"):
                raise ValueError("不得从无人值守回执切换到普通整改以重置轮次")
            for key in ("review_id", "point", "model", "reasoning_effort_requested"):
                if binding[key] != previous["binding"][key]:
                    raise ValueError("整改复核与基线的 %s 不一致" % key)
            if previous["binding"].get("review_subject") and binding.get("review_subject") != previous["binding"]["review_subject"]:
                raise ValueError("continuation must retain the original review_subject")
            rules_changed = binding["rules_sha256"] != previous["binding"]["rules_sha256"]
            if rules_changed and (recovered_previous is None or args.corrected_previous):
                rules_transition = compatible_rules_transition(previous["binding"]["rules_sha256"], binding,
                    action="version_review" if args.version_review else "remediation")
            if recovered_previous is not None:
                recovered_previous.update(rules_changed=rules_changed,
                                          previous_rules_sha256=previous["binding"]["rules_sha256"],
                                          current_rules_sha256=binding["rules_sha256"])
            if binding == previous["binding"]:
                review_evidence.lint_pack(original, binding)
                reuse_receipt(previous, args.previous)
            consumed_recovery = previous.get("recovered_previous") or {}
            if consumed_recovery:
                if sha256_hex(open_bytes(consumed_recovery["source_receipt"])) != consumed_recovery["source_sha256"]:
                    raise ValueError("已消费的格式恢复原回执发生变化")
            if baseline and any(
                    record.get("report") is None and os.path.normcase(os.path.realpath(path)) !=
                    os.path.normcase(os.path.realpath(args.previous))
                    and sha256_hex(open_bytes(path)) != consumed_recovery.get("source_sha256")
                    for path, record in related):
                raise ValueError("已有未完成的审查响应；先离线诊断，不得更换包重复送审")
            if baseline and (baseline.get("report") or {}).get("decision") == "通过":
                raise ValueError("changed material after a pass requires an authorized --version-review")
        else:
            if derived_cycle_root(binding["review_id"]):
                raise ValueError("不得再创建派生 review_id；使用历史回执作为原链的基线")
            if related:
                for path, record in related:
                    if record["binding"] == binding:
                        review_evidence.lint_pack(original, binding)
                        reuse_receipt(record, path)
                raise ValueError("该 review_id/复核点已有审查记录；修改后须 --previous，不得改名重开主审")
        if args.task_approval and args.dry_run:
            import review_task
            review_task.validate(args.task_approval, binding, scope, args.timeout, task_history)
            review_task.claim_authority(args.task_approval, binding, scope, task_history,
                                        version_review=args.version_review)
        if args.dry_run and not previous and not unattended:
            review_ledger.validate_first_send(task_history, scope, binding)
        if args.dry_run and baseline and not unattended:
            review_ledger.validate_continuation(
                ledger_summary, binding, args.previous, baseline, cycle_of(previous),
                recovered_previous=recovered_previous)
        if args.dry_run and args.version_review:
            review_ledger.validate_version_predecessor(
                ledger_summary, binding, args.previous, previous, cycle_of(previous))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit({"ok": False, "stage": "binding", "error": str(exc)}, 2)

    try:
        pack_lint = review_evidence.lint_pack(original, binding)
        if binding.get("disputes") and not baseline:
            raise ValueError("disputes只用于带有效--previous的整改复核")
        active = set(review_contract(len(items), baseline)["active_blocker_ids"])
        if any(d["finding_id"] not in active for d in binding.get("disputes", [])):
            raise ValueError("disputes须定位上一轮当前blocking ID")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit({"ok": False, "stage": "pack_lint", "error": str(exc), "local_only": True}, 2)
    metadata = {key: binding[key] for key in ("timeline", "closures", "disputes", "task_approval", "remediation_progress") if key in binding}
    first_review = binding.get("first_review") if not baseline else None
    if first_review is not None:
        if unattended:
            emit({"ok": False, "stage": "review_scope", "error": "候选首审不能用于无人值守夹具"}, 2)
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
    provider = "offline-fixture" if unattended else binding.get("route", {}).get("provider", "responses")
    prompt = build_prompt(args.point, title, items, pack_text, baseline, metadata)

    if args.dry_run:
        contract = review_contract(len(items), baseline, binding.get("disputes"), first_review=first_review)
        # 使用真正消费端验证生产模板；不依赖模型凭空猜必需字段/销项集合。
        parse_review(json.dumps(contract["response_template"], ensure_ascii=False), len(items), baseline, binding.get("disputes"),
                     first_review=first_review)
        fd, path = tempfile.mkstemp(prefix="audit-prompt-", suffix=".txt")
        with os.fdopen(fd, "wb") as fh:
            fh.write(prompt.encode("utf-8"))
        emit(
            {
                "ok": False,
                "dry_run": True,
                "stage": "dry_run",
                "reasoning_effort_requested": REVIEW_REASONING_EFFORT,
                "model": model,
                "provider": provider,
                "point": args.point,
                "cycle": cycle_of(previous) if previous else 1,
                "checklist_count": len(items),
                "pack_sha256": body_sha,
                "prompt_chars": len(prompt),
                "prompt_path": path,
                "binding": binding,
                "schema_validated": True,
                "pack_lint": pack_lint,
                "output_budget": {"first_cap": args.max_output_tokens,
                                  "truncation_retry_cap": args.retry_truncated_tokens,
                                  "http_attempt_limit_per_send": RETRY_ATTEMPTS},
                "contract": contract,
                "recovered_previous": recovered_previous or (
                    previous.get("recovered_previous") if previous else None),
                "rules_transition": rules_transition,
                "ledger": {"path": review_ledger.ledger_path(args.ledger_dir),
                           "project_id": scope["project_id"], "project_root": scope["project_root"],
                           "history_count": len(ledger_summary["group"]),
                           "canonical_receipts": len(ledger_summary["canonical_receipts"]),
                           "coverage_complete": ledger_summary["coverage_complete"],
                           "coverage_review_complete": ledger_summary["coverage_review_complete"]},
            },
            0,
        )

    # ---- 3. 送审 ----
    stream = not args.no_stream
    log("point=%d model=%s provider=%s stream=%s" % (args.point, model, provider, stream))
    attempt_paths = []
    cycle_value = cycle_of(previous) if previous else 1
    intent_recorded = False
    claimed_intent_id = None
    revision_value = previous.get("revision", 1) if previous else 1
    ledger_error = None
    caps = [args.max_output_tokens] + ([args.retry_truncated_tokens] if args.retry_truncated_tokens else [])
    for send_index, cap in enumerate(caps):
        try:
            # Recheck before an optional retry; never send a stale or concurrently changed package.
            if make_binding(args, model, body_sha) != binding:
                raise ValueError("发送前输入/规则发生变化")
            with open(args.pack, "rb") as fh:
                if fh.read() != original:
                    raise ValueError("发送前复核包发生变化")
            review_evidence.lint_pack(original, binding)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            emit({"ok": False, "stage": "verify_binding", "error": str(exc),
                  "attempt_receipts": attempt_paths}, 2)
        if not intent_recorded:
            try:
                if unattended:
                    review_ticket(args.unattended_state, args.unattended_action, args, binding, consume=True)
                claim = review_ledger.claim_send(
                    args.ledger_dir, scope, binding, args.pack, cycle_value,
                    allow_existing_receipt=bool(args.previous),
                    previous_path=args.previous,
                    replaces_unknown=args.replace_unknown,
                    output_cap=cap,
                    recovered_previous=recovered_previous is not None,
                    effective_baseline=baseline,
                    recovery_proof=recovered_previous,
                    version_review=args.version_review,
                    task_timeout=args.timeout,
                    **({"task_approval": args.task_approval,
                        "task_round": baseline["round"] + 1 if baseline else 1} if args.task_approval else {}),
                    **({"unattended_round": unattended["round"]} if unattended else {}))
            except (ValueError, OSError, KeyError, TypeError) as exc:
                emit({"ok": False, "stage": "ledger",
                      "error": "复核台账认领失败，未发送: %s" % exc}, 2)
            if not claim["claimed"]:
                stage, message, details = claim["reason"]
                emit({"ok": False, "stage": stage, "error": message, **details}, 2)
            claimed_intent_id = claim["entry"]["intent_id"]
            revision_value = claim["entry"].get("revision", 1)
            intent_recorded = True
        transport_info = {}
        response_credential = None
        try:
            sent_at = datetime.datetime.now(datetime.timezone.utc)
            if make_binding(args, model, body_sha, sent_at=sent_at) != binding or open_bytes(args.pack) != original:
                raise ValueError("review inputs changed after claim")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            if not REQUEST_STARTED:
                try:
                    review_ledger.append_entries(args.ledger_dir, [review_ledger._base(
                        "resolution", scope, binding["review_id"], binding["point"],
                        resolves=claim["entry"]["entry_id"], resolution_type="claim_cancelled_before_transport",
                        note="claim cancelled before transport")])
                except (ValueError, OSError) as ledger_exc:
                    emit({"ok": False, "stage": "ledger", "error": str(ledger_exc)}, 2)
            emit({"ok": False, "stage": "verify_binding", "error": str(exc)}, 2)
        try:
            REQUEST_STARTED = True
            if unattended:
                status, raw = offline_transport(model, REVIEW_REASONING_EFFORT)
            else:
                response_credential = provider_api_key(binding["route"])
                status, raw = responses_post(binding["route"], response_credential,
                                             args.timeout, prompt, cap, stream, REVIEW_REASONING_EFFORT)
        except Exception as exc:
            status, raw = None, getattr(exc, "partial_response", "")
            transport_info = {"error_type": getattr(exc, "error_type", type(exc).__name__),
                              "received_bytes": getattr(exc, "received_bytes", 0)}
        diagnostic = upstream_diagnostic(raw)
        failure: dict[str, Any] | None = None
        if status is None:
            failure = {"stage": "transport", "failure_kind": "transport",
                       "error": "transport error: %s" % transport_info["error_type"], **transport_info}
        elif status != 200:
            failure = {"stage": "upstream", "failure_kind": "http_error", "status": status, "error": "上游 HTTP 请求失败"}
        elif has_failed_response(raw):
            truncated = diagnostic.get("reason") == "max_output_tokens"
            failure = {"stage": "upstream", "failure_kind": "response_truncated" if truncated else "response_incomplete",
                       "error": "上游响应未形成完整裁决；不是科学否决"}
        elif not extract_text(raw):
            failure = {"stage": "empty_text", "failure_kind": "empty_text",
                       "error": "上游返回中没有可提取的文本", "raw_bytes": len(raw.encode("utf-8"))}
        if failure is None:
            break
        if not unattended and (failure["failure_kind"] in {"transport", "response_incomplete"}
                               or status in {408, 409, 499} or status is not None and 500 <= status <= 599):
            recovered, lookup = retrieve_interrupted_response(binding["route"], response_credential, args.timeout, raw)
            if recovered is not None:
                raw = recovered
                break
            failure["delivery_lookup"] = lookup
        failure.update({"ok": False, "upstream": diagnostic, "model": model, "provider": provider,
                        "intent_id": claimed_intent_id, "guard_id": GUARD_INSTANCE, "cycle": cycle_value,
                        "disposition": "response_incomplete" if failure["failure_kind"] == "response_truncated" else "incomplete_stop"})
        if "version" in binding:
            failure["revision"] = revision_value
        try:
            if unattended:
                failure["unattended"] = {key: unattended[key] for key in ("run_id", "action_id", "round")}
                failure["offline_fixture"] = True
            attempt_details = dict(failure)
            if raw:
                saved = redact_response_body(raw, response_credential)
                attempt_details["response_body"] = {"text": saved,
                    "sha256": sha256_hex(saved.encode("utf-8")), "encoding": "utf-8"}
            attempt_paths.append(save_failed_attempt(args.pack, binding, attempt_details, cap))
        except OSError as exc:
            failure["attempt_save_error"] = str(exc)
            emit(failure, 2)
        try:
            review_ledger.append_entries(args.ledger_dir, [review_ledger.attempt_entry(
                scope, binding, attempt_paths[-1], failure["failure_kind"], cycle_value)])
        except (ValueError, OSError, KeyError, TypeError) as exc:
            failure["ledger_error"] = str(exc)
        if ("ledger_error" not in failure and failure["failure_kind"] == "response_truncated"
                and send_index == 0 and len(caps) == 2):
            log("max_output_tokens truncation: one explicitly budgeted retry")
            continue
        failure["attempt_receipts"] = attempt_paths
        if unattended:
            failure["usage"] = review_usage(raw)
        emit(failure, 2)
    else:
        emit({"ok": False, "stage": "upstream", "error": "没有完成的审查响应"}, 2)

    saved_body = redact_response_body(raw, response_credential)
    text = extract_text(saved_body)
    validation_error = None
    try:
        report = parse_review(text, len(items), baseline, binding.get("disputes"), first_review=first_review)
    except (ValueError, KeyError, TypeError) as exc:
        report = None
        validation_error = "裁决合同未通过: %s" % exc

    now = datetime.datetime.now().astimezone()
    ts = now.strftime("%Y-%m-%d %H:%M:%S%z")
    block = (
        "\n\n---\n\n"
        "## 5. 复核结论（%s 于 %s 自动填写）\n\n"
        "- 包内原有「## 5. 复核结论（Codex 填写）」占位段按纪律原样保留，实际结论见本节。\n"
        "- 请求的审计模型：`%s`；复核用途：%s\n"
        "- 请求的推理强度：`%s`（上游实际采用情况未由本脚本核验）\n"
        "- 发送时本地通道/provider：`%s`\n"
        "- 复核点：%d；包正文 sha256（本节追加前）：`%s`\n"
        "- 通道：`%s`；路由模型：`%s`（请求值，不代表已核验上游实际身份）\n"
        "- 本次为**自动送审**：结论属审查意见，不是证据，不改变证据层级。\n\n"
        "%s\n"
        % (
            model,
            ts,
            model,
            POINT_TIER[args.point],
            REVIEW_REASONING_EFFORT,
            provider,
            args.point,
            body_sha,
            binding.get("route", {}).get("url", "offline-fixture"),
            binding.get("route", {}).get("wire_model", model),
            text.rstrip(),
        )
    )
    expected_after = original + block.encode("utf-8")
    receipt = {
        "schema": review_version.V2_SCHEMA if "version" in binding else "research-session/review/v1",
        "intent_id": claimed_intent_id,
        "guard_id": GUARD_INSTANCE,
        "cycle": cycle_value,
        "round": (baseline["round"] if baseline else 0) + int(report is not None),
        "review_counted": report is not None,
        "raw_report": text,
        "pack_lint": pack_lint, "attempt_receipts": attempt_paths,
        "output_budget": {"first_cap": args.max_output_tokens, "truncation_retry_cap": args.retry_truncated_tokens,
                          "effective_cap": cap, "http_attempt_limit_per_send": RETRY_ATTEMPTS},
        "binding": binding, "report": report, "error": validation_error,
        "sent_at": sent_at.isoformat(),
        "created_at": now.isoformat() if args.task_approval else ts,
        "previous": os.path.abspath(args.previous) if args.previous else None,
        "new_cycle": previous.get("new_cycle") if previous else None,
        "recovered_previous": recovered_previous or (
            previous.get("recovered_previous") if previous else None),
        "rules_transition": rules_transition,
        "pack": {"path": os.path.abspath(args.pack), "before_bytes": len(original),
                 "after_sha256": sha256_hex(expected_after), "appendix": block},
    }
    receipt["context"] = {
        "scope": "isolated_candidate" if binding.get("first_review") else "formal",
        "stage": "version_initial" if args.version_review else "remediation" if baseline else "initial",
        "report_contract": review_contract(len(items), baseline, first_review=first_review)["version"],
        "plugin_version": run_manifest.component_versions().get("plugin", "unknown"),
        "revision": revision_value, "interpretation": "declared",
        **({"review_policy": "unified"} if not unattended and not binding.get("first_review") else {}),
    }
    if "version" in binding:
        receipt.update(revision=revision_value, version_parent=binding["version"]["parent"])
    if unattended:
        receipt["unattended"] = {key: unattended[key] for key in ("run_id", "action_id", "round")}
        receipt["usage"] = review_usage(raw)
    try:
        terminal_response = save_terminal_response(args.pack, binding, raw, saved_body, receipt)
        receipt["terminal_response"] = terminal_response
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit({"ok": False, "stage": "response_evidence", "response_received": True,
              "response_saved": False, "error": str(exc),
              "next_action": "preserve_send_guard_reconcile_existing_request_no_automatic_resubmit"}, 2)

    try:
        if unattended:
            review_ticket(args.unattended_state, args.unattended_action, args, binding, publish=True)
        if open_bytes(args.pack) != original:
            raise ValueError("送审期间复核包发生并行变化")
        review_evidence.lint_pack(original, binding)
        if make_binding(args, model, body_sha, for_send=False, sent_at=sent_at) != binding:
            raise ValueError("送审期间输入/规则发生变化")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit({"ok": False, "stage": "verify_binding", "error": str(exc), "response_received": True,
              "terminal_response": terminal_response["path"], "response_applies_to_current_inputs": False,
              "next_action": "reconcile_received_response_no_automatic_resubmit"}, 2)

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
            with open(args.pack, "r+b") as fh:
                if (not review_ledger._ordinary_unlinked_file(args.pack) or os.fstat(fh.fileno()).st_nlink != 1
                        or not os.path.samestat(os.fstat(fh.fileno()), os.stat(args.pack)) or fh.read() != original):
                    raise ValueError("写回前复核包发生并行变化")
                fh.write(block.encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            with open(args.pack, "rb") as fh:
                after = fh.read()
            if after != expected_after:
                raise ValueError("写回后复核包与预期不一致")
            if make_binding(args, model, body_sha, for_send=False, sent_at=sent_at) != binding:
                raise ValueError("current review inputs changed before receipt publication")
            # link 的目标已存在即失败，不会像 POSIX rename 那样覆盖旧证据。
            os.link(review_ledger._long_path(pending_path), review_ledger._long_path(receipt_path))
            RECEIPT_PUBLISHED = True
            try:
                review_ledger.append_entries(args.ledger_dir, [review_ledger.receipt_entry(
                    scope, binding, receipt_path, receipt, cycle_value)])
            except (ValueError, OSError, KeyError, TypeError) as exc:
                ledger_error = str(exc)
            os.unlink(pending_path)
            pending_path = None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        emit({"ok": False, "stage": "append", "error": "%s: %s" % (type(exc).__name__, exc),
              "pending_receipt": pending_path,
              "hint": "临时回执如存在已保留供核对；仅当包/输入与绑定相符时恢复，不重发掩盖写回故障"}, 2)
    finally:
        if lock_owned:
            os.unlink(lock_path)

    # ---- 5. 复验：前缀字节逐位一致 ----
    with open(args.pack, "rb") as fh:
        after = fh.read()
    if after[: len(original)] != original or sha256_hex(after[: len(original)]) != body_sha:
        emit(
            {
                "ok": False,
                "stage": "verify_prefix",
                "error": "写回后包正文前缀与原文不一致（正文可能被改动）",
                "pack_sha256_before": body_sha,
            },
            2,
        )

    result, code = review_result(receipt, receipt_path)
    result.update({"reasoning_effort_requested": REVIEW_REASONING_EFFORT, "model": model,
                   "provider": provider, "point": args.point, "pack": args.pack,
                   "pack_sha256": body_sha, "appended_chars": len(block)})
    if ledger_error:
        emit({"ok": False, "stage": "ledger", "response_received": True,
              "receipt": receipt_path, "ledger_error": ledger_error,
              "next_action": "reconcile_received_response_no_automatic_resubmit"}, 2)
    try:
        if (make_binding(args, model, body_sha, for_send=False, sent_at=sent_at) != binding
                or open_bytes(args.pack) != expected_after):
            raise ValueError("review binding changed during receipt publication")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit({"ok": False, "stage": "verify_binding", "error": str(exc),
              "receipt": receipt_path, "response_applies_to_current_inputs": False}, 2)
    if unattended:
        result["usage"] = receipt["usage"]
    emit(result, code)


def _guarded_send(args, offline_transport):
    global GUARDED_ID, GUARD_INSTANCE
    if not args.unattended_state:
        try:
            responses_route(args, args.model)
        except ProviderNotConfigured:
            emit({"ok": False, "stage": "provider", "error": "provider_not_configured",
                  "request_started": False}, 2)
    try:
        inputs = load_inputs(args.inputs)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        send_state = {"state": "not_checked"}
        try:
            declared = json.loads(open_bytes(args.inputs))
            if isinstance(declared, dict) and isinstance(declared.get("review_id"), str):
                send_state = review_continuity.inspect_send_state(args.pack, declared["review_id"], args.point)
        except (ValueError, OSError, KeyError, TypeError):
            pass
        emit({"ok": False, "stage": "send_guard", "error": str(exc), "send_state": send_state}, 2)
    try:
        scope = review_ledger.validate_scope(args.pack, inputs)
        if args.unattended_state or args.unattended_action:
            from autonomy_run import fixture_root
            fixture_root(scope["project_root"])
        elif review_ledger.is_offline_fixture_path(args.pack):
            raise ValueError("v4 合成项目不得使用正式发送入口")
        else:
            review_ledger.verify_ledger_scope(args.ledger_dir, scope["project_root"])
            review_ledger.bind_authoritative_ledger(args.ledger_dir, scope)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        emit({"ok": False, "stage": "review_scope", "error": str(exc)}, 2)
    review_id = inputs["review_id"]
    key = sha256_hex(json.dumps([review_id, args.point], ensure_ascii=False).encode("utf-8"))
    lock_path = os.path.join(os.path.dirname(os.path.realpath(args.pack)), ".review-send-" + key + ".lock")
    guard_home = args.ledger_dir
    if args.unattended_state and guard_home is None:
        guard_home = os.path.join(scope["project_root"], "runs", "run-001", "fixture-ledger")
    try:
        guard = review_ledger.create_send_guard(
            guard_home, scope, lock_path,
            {"pid": os.getpid(), "pack": os.path.abspath(args.pack),
                       "review_id": review_id, "point": args.point,
             **({"unattended": True} if args.unattended_state else {})})
        GUARD_INSTANCE = guard["guard_id"]
    except FileExistsError:
        emit({"ok": False, "stage": "send_guard",
              "error": "同一对象复核正在进行或上次发送状态未知；核查锁和回执，不得自动重发",
              "guard": lock_path,
              "send_state": review_continuity.inspect_send_state(args.pack, review_id, args.point)}, 2)
    except (OSError, ValueError) as exc:
        emit({"ok": False, "stage": "send_guard", "error": str(exc), "guard": lock_path}, 2)
    GUARDED_ID = review_id
    try:
        return _run_review(args, offline_transport)
    finally:
        if not REQUEST_STARTED or RECEIPT_PUBLISHED:
            review_ledger.release_send_guard(guard_home, lock_path, GUARD_INSTANCE)


def main(*, offline_transport=None):
    started = run_manifest.started_at()
    LAST_EMITTED.clear()
    try:
        return _dispatch_main(offline_transport=offline_transport)
    except SystemExit as stopped:
        code = stopped.code if isinstance(stopped.code, int) else 2
        if (LAST_EMITTED.get("stage") not in {"verify_local_edits", "recovery_diagnosis"}
                and "--dry-run" not in sys.argv):
            run_manifest.record_run(LAST_EMITTED, code, started)
        raise


if __name__ == "__main__":
    main()
