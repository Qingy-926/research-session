"""Failure evidence survives broken streams; unfinished text cannot approve."""

import http.client
import io
import json
from pathlib import Path
import sys
from unittest import mock
import urllib.error

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import audit_dispatch as dispatch


class MemoryResponse:
    status = 200
    headers = {"Content-Type": "text/event-stream"}

    def __init__(self, pieces):
        self.pieces = iter(pieces)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read1(self, _):
        value = next(self.pieces, b"")
        if isinstance(value, BaseException):
            raise value
        return value


def event(kind, response):
    return ("event: %s\ndata: %s\n\n" % (
        kind, json.dumps({"type": kind, "response": response}))).encode()


def invoke(tmp_path, monkeypatch, capsys, pieces, *, response=None, lookup=None, exit_code=2):
    project = tmp_path / "project-991-stream-evidence"
    reviews = project / "01-资料" / "reviews"
    reviews.mkdir(parents=True)
    pack = reviews / "pack.md"
    pack.write_text("Synthetic review evidence.", encoding="utf-8")
    source = project / "source.md"
    source.write_text("Synthetic controlled input.", encoding="utf-8")
    inputs = project / "inputs.json"
    inputs.write_text(json.dumps({
        "review_id": "stream-evidence",
        "files": [{"path": str(source), "sha256": dispatch.sha256_hex(source.read_bytes())}],
    }), encoding="utf-8")
    monkeypatch.setenv("RESEARCH_SESSION_LEDGER_DIR", str(tmp_path / "ledger"))
    monkeypatch.delenv("RESEARCH_SESSION_RUN_MANIFEST_DIR", raising=False)
    monkeypatch.setenv("RS_STREAM_TEST_KEY", "fixture-private-token")
    monkeypatch.setattr(sys, "argv", [
        "audit_dispatch.py", "--pack", str(pack), "--point", "1", "--inputs", str(inputs),
        "--responses-url", "http://127.0.0.1:1/v1/responses",
        "--model", "fixture-review-model", "--api-key-env", "RS_STREAM_TEST_KEY",
    ])
    response = response or MemoryResponse(pieces)
    opener = mock.Mock()
    if isinstance(response, urllib.error.HTTPError):
        opener.open.side_effect = response
    elif lookup is not None:
        opener.open.side_effect = [response, lookup]
    else:
        opener.open.return_value = response
    with mock.patch.object(dispatch.urllib.request, "build_opener", return_value=opener):
        with pytest.raises(SystemExit) as stopped:
            dispatch.main()
    output = capsys.readouterr()
    assert stopped.value.code == exit_code
    assert [call.args[0].get_method() for call in opener.open.call_args_list] == (
        ["POST", "GET"] if lookup is not None else ["POST"])
    if lookup is not None:
        request = opener.open.call_args.args[0]
        assert request.full_url.endswith("/v1/responses/resp_lookup")
        assert request.data is None
    assert "fixture-private-token" not in output.out + output.err
    if exit_code == 0:
        assert Path(str(pack) + ".review.json").exists()
        return json.loads(output.out), None
    assert pack.read_text(encoding="utf-8") == "Synthetic review evidence."
    assert not Path(str(pack) + ".review.json").exists()
    assert len(list(reviews.glob(".review-send-*.lock"))) == 1
    attempts = list(reviews.glob("*.attempt-*.json"))
    assert len(attempts) == 1
    raw_attempt = attempts[0].read_text(encoding="utf-8")
    assert "fixture-private-token" not in raw_attempt
    attempt = json.loads(raw_attempt)
    assert attempt["gate_passed"] is False
    assert attempt["review_completed"] is False
    return json.loads(output.out), attempt


@pytest.mark.parametrize("available", [True, False])
def test_one_lookup_recovers_original_response_or_keeps_unknown(tmp_path, monkeypatch, capsys, available):
    from test_review_closure import report

    class LookupResponse(MemoryResponse):
        headers = {"Content-Type": "application/json"}

        def read(self):
            return self.read1(-1)

    created = event("response.created", {"id": "resp_lookup", "status": "in_progress"})
    payload = {"id": "resp_lookup", "status": "completed" if available else "in_progress",
               "output_text": json.dumps(report())}
    result, attempt = invoke(tmp_path, monkeypatch, capsys, [created, ConnectionResetError()],
                             lookup=LookupResponse([json.dumps(payload).encode()]), exit_code=0 if available else 2)
    if available:
        assert result["gate_passed"] is True
    else:
        assert attempt["delivery_lookup"] == "lookup_unresolved"
        assert attempt["upstream"]["response_status"] == "in_progress"


@pytest.mark.parametrize("error", [ConnectionResetError, TimeoutError])
def test_transport_error_keeps_received_response_identity(tmp_path, monkeypatch, capsys, error):
    created = event("response.created", {
        "id": "resp-fixture", "status": "in_progress",
        "error": {"message": "fixture-private-token"},
    })
    result, attempt = invoke(tmp_path, monkeypatch, capsys, [
        created, error("synthetic interrupted read"),
    ])
    assert result["failure_kind"] == "transport"
    assert attempt.get("upstream", {}).get("response_id") == "resp-fixture"
    assert attempt.get("upstream", {}).get("response_status") == "in_progress"
    assert attempt.get("error_type") == error.__name__
    assert attempt.get("received_bytes") == len(created)


def test_empty_completed_response_keeps_a_failed_attempt(tmp_path, monkeypatch, capsys):
    result, attempt = invoke(tmp_path, monkeypatch, capsys, [
        event("response.completed", {"id": "resp-empty", "status": "completed", "output": []}),
    ])
    assert result["stage"] == "empty_text"
    assert attempt.get("upstream", {}).get("response_id") == "resp-empty"
    assert attempt.get("upstream", {}).get("response_status") == "completed"


@pytest.mark.parametrize("reason, rejected", [
    ("stop", False), ("length", True), ("content_filter", True),
    ("tool_calls", True), (None, True),
])
def test_legacy_text_requires_a_successful_finish_reason(reason, rejected):
    _, items = dispatch.load_checklist(1, dispatch.REFERENCE_MD)
    report = {
        "decision": "通过", "summary": "Synthetic review only.",
        "checklist": [{"item": n + 1, "status": "通过", "reason": "Fixture."}
                      for n in range(len(items))],
        "findings": [], "closed_findings": [],
    }
    raw = json.dumps({"object": "chat.completion", "choices": [
        {"message": {"content": json.dumps(report)}, "finish_reason": reason},
    ]})
    assert dispatch.has_failed_response(raw) is rejected
    if not rejected:
        parsed = dispatch.parse_review(dispatch.extract_text(raw), len(items))
        result, code = dispatch.review_result({
            "report": parsed, "round": 1, "cycle": 1, "binding": {},
        }, "memory-only.review.json")
        assert code == 0 and result["gate_passed"] is True


def test_response_text_without_completion_status_is_not_finished():
    assert dispatch.has_failed_response(json.dumps({"output_text": "unconfirmed text"}))


@pytest.mark.parametrize("reason", ["length", "content_filter", "tool_calls", None, "stop"])
def test_sse_choices_use_the_same_completion_rule(tmp_path, monkeypatch, capsys, reason):
    report = {
        "decision": "通过", "summary": "Synthetic full-entry report.",
        "checklist": [{"item": n, "status": "通过", "reason": "Fixture."}
                      for n in range(1, 8)],
        "findings": [], "closed_findings": [],
    }
    frame = event("response.completed", {
        "id": "resp-finish", "status": "completed",
        "choices": [{"message": {"content": json.dumps(report)}, "finish_reason": reason}],
    })
    result, _ = invoke(tmp_path, monkeypatch, capsys, [frame],
                       exit_code=0 if reason == "stop" else 2)
    assert result.get("gate_passed") is (reason == "stop")


@pytest.mark.parametrize("with_prefix", [False, True])
def test_read1_partial_body_is_preserved_once_and_redacted(tmp_path, monkeypatch, capsys, with_prefix):
    body = event("response.created", {
        "id": "resp-partial-body", "status": "in_progress",
        "error": {"message": "fixture-private-token"},
    })
    prefix = b": received before error\n\n" if with_prefix else b""
    result, attempt = invoke(tmp_path, monkeypatch, capsys, [
        prefix, http.client.IncompleteRead(body, len(body) + 7),
    ] if prefix else [http.client.IncompleteRead(body, len(body) + 7)])
    assert result["failure_kind"] == "transport"
    assert attempt["received_bytes"] == len(prefix) + len(body)
    assert attempt["upstream"]["response_id"] == "resp-partial-body"


class SocketBytes:
    def __init__(self, wire):
        self.wire = wire

    def makefile(self, *_):
        return io.BytesIO(self.wire)


def test_native_read_partial_body_survives_without_read1(tmp_path, monkeypatch, capsys):
    body = event("response.created", {
        "id": "resp-native-partial", "status": "in_progress",
        "error": {"message": "fixture-private-token"},
    })
    wire = (b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            + ("Content-Length: %d\r\n\r\n" % (len(body) + 10)).encode() + body)
    native = http.client.HTTPResponse(SocketBytes(wire))
    native.begin()

    class ReadAdapter:
        status = native.status
        headers = native.headers

        def __enter__(self):
            return self

        def __exit__(self, *_):
            native.close()
            return False

        def read(self):
            return native.read()

    _, attempt = invoke(tmp_path, monkeypatch, capsys, [], response=ReadAdapter())
    assert attempt["received_bytes"] == len(body)
    assert attempt["upstream"]["response_id"] == "resp-native-partial"
    assert attempt["error_type"] == "IncompleteRead"


@pytest.mark.parametrize("wrapped", [False, True])
def test_native_chunk_framing_partial_is_not_added_as_body(tmp_path, monkeypatch, capsys, wrapped):
    body = event("response.created", {"id": "resp-chunk", "status": "in_progress"})
    wire = (b"HTTP/1.1 503 Unavailable\r\nContent-Type: text/event-stream\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n"
            + ("%x\r\n" % len(body)).encode() + body + b"\r")
    native = http.client.HTTPResponse(SocketBytes(wire))
    native.begin()
    response = urllib.error.HTTPError(
        "http://127.0.0.1:1/v1/responses", 503, "fixture", native.headers, native,
    ) if wrapped else native
    _, attempt = invoke(tmp_path, monkeypatch, capsys, [], response=response)
    assert attempt["received_bytes"] == len(body)
    assert attempt["upstream"]["response_id"] == "resp-chunk"


@pytest.mark.parametrize("wrapped", [False, True])
def test_http_error_chunked_body_retained_without_protocol_cr(wrapped):
    body = b'{"error":{"code":"fixture","message":"synthetic"}}'
    wire = (b"HTTP/1.1 503 Unavailable\r\nContent-Type: application/json\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n"
            + b"32\r\n" + body + b"\r")
    native = http.client.HTTPResponse(SocketBytes(wire))
    native.begin()
    opener = mock.Mock()
    if wrapped:
        opener.open.side_effect = urllib.error.HTTPError(
            "http://127.0.0.1:1/v1/responses", 503, "fixture", native.headers, native,
        )
    else:
        opener.open.return_value = native
    with mock.patch.object(dispatch.urllib.request, "build_opener", return_value=opener):
        with pytest.raises(dispatch.ResponseReadError) as stopped:
            dispatch.responses_post(
                {"url": "http://127.0.0.1:1/v1/responses", "wire_model": "offline"},
                None, 5, "synthetic", 100, True,
            )
    assert stopped.value.error_type == "IncompleteRead"
    assert stopped.value.received_bytes == 50
    assert stopped.value.partial_response == body.decode()
    assert opener.open.call_count == 1


def test_completed_sse_diagnostic_has_no_missing_terminal_reason():
    raw = event("response.completed", {"id": "resp-good", "status": "completed"}).decode()
    assert "reason" not in dispatch.upstream_diagnostic(raw)
