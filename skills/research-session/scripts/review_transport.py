"""Responses route validation, HTTP transport and response decoding."""

import http.client
import inspect
import json
import os
import queue
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# 显式声明工具身份，不依赖 Python-urllib 的默认 UA。
DISPATCH_USER_AGENT = "research-session-dispatch/1.0"

def log(msg):
    # 控制台一律 ASCII：Windows PowerShell 5.1 按系统代码页读 UTF-8 会乱码。
    sys.stderr.write("[audit_dispatch] %s\n" % msg.encode("ascii", "backslashreplace").decode("ascii"))
    sys.stderr.flush()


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
    route = _configured_route(args, model)
    parsed = urllib.parse.urlsplit(route["url"])
    if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "::1", "localhost"}:
        raise ProviderNotConfigured("remote Responses endpoints require HTTPS")
    return route


def _configured_route(args, model):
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


def optional_responses_route(args, model, *, resolve_route=responses_route):
    try:
        return resolve_route(args, model)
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


def responses_post(route, token, timeout, prompt, max_output_tokens, stream, reasoning_effort=None, *, request=None):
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
        status, raw = (request or _request_with_deadline)(req, timeout, stream, no_redirect=True)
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


def retrieve_interrupted_response(route, token, timeout, raw, *, request=None):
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
        status, recovered = (request or _request_with_deadline)(req, min(timeout, 10), False, no_redirect=True)
        payload = json.loads(recovered)
        if (status == 200 and isinstance(payload, dict) and payload.get("id") == response_id
                and payload.get("status") == "completed" and not has_failed_response(recovered)
                and extract_text(recovered)):
            return recovered.replace(token, "[redacted]") if token else recovered, "retrieved"
    except (OSError, ValueError, ResponseReadError, http.client.HTTPException):
        pass
    return None, "lookup_unresolved"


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
