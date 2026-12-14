"""Tests for the canonical result, file and JSON primitives."""

from __future__ import annotations

import hashlib
import json

import pytest

from research_session.core import (
    ResearchSessionError,
    Result,
    canonical_json,
    publish_bytes,
    read_bytes,
    read_json,
    read_json_snapshot,
    sha256_bytes,
    sha256_file,
    write_json,
)


def test_result_envelope_keeps_payload_and_writes_authoritative_keys():
    result = Result.failure(
        "args",
        "bad input",
        {"ok": True, "stage": "spoofed", "decision": "未完成"},
        next_action="fix args",
        diagnostics=({"code": "bad"},),
    )

    envelope = result.envelope()

    assert envelope["ok"] is False
    assert envelope["stage"] == "args"
    assert envelope["error"] == "bad input"
    assert envelope["decision"] == "未完成"
    assert envelope["next_action"] == "fix args"
    assert envelope["diagnostics"] == [{"code": "bad"}]
    assert result.exit_code() == 2


def test_result_success_exits_zero():
    result = Result.success("done", {"review_counted": True})
    assert result.exit_code() == 0
    assert result.envelope()["review_counted"] is True


def test_error_to_result_carries_code_and_details():
    error = ResearchSessionError("missing", code="evidence", stage="files", details={"path": "x"})
    envelope = error.to_result().envelope()
    assert envelope["ok"] is False
    assert envelope["stage"] == "files"
    assert envelope["code"] == "evidence"
    assert envelope["path"] == "x"


def test_claim_does_not_remove_another_writers_pending_file(tmp_path):
    from research_session.review.paths import publish_json_link

    pending = tmp_path / 'pending'
    pending.write_bytes(b'other writer')
    with pytest.raises(FileExistsError):
        publish_json_link(tmp_path / 'lock', pending, {})
    assert pending.read_bytes() == b'other writer'
    assert not (tmp_path / 'lock').exists()


def test_publish_bytes_refuses_to_replace(tmp_path):
    target = tmp_path / "artifact.bin"
    publish_bytes(target, b"first")
    assert target.read_bytes() == b"first"

    with pytest.raises(FileExistsError):
        publish_bytes(target, b"second")

    assert target.read_bytes() == b"first"


def test_hash_and_read_helpers_match_stdlib(tmp_path):
    target = tmp_path / "data.bin"
    payload = b"research-session" * 1000
    target.write_bytes(payload)

    assert read_bytes(target) == payload
    assert sha256_bytes(payload) == hashlib.sha256(payload).hexdigest()
    assert sha256_file(target) == hashlib.sha256(payload).hexdigest()


def test_file_prefix_hash_matches_tail_across_chunk_boundaries(tmp_path):
    from research_session.core.fs import sha256_file_prefix

    target = tmp_path / "split.bin"
    payload = b"0123456789"
    target.write_bytes(payload)

    full, prefix, matched, size = sha256_file_prefix(target, 5, tail_contains=b"56789", chunk_size=4)
    assert full == hashlib.sha256(payload).hexdigest()
    assert prefix == hashlib.sha256(payload[:5]).hexdigest()
    assert matched
    assert size == len(payload)

    _, _, matched, _ = sha256_file_prefix(target, 5, tail_contains=b"456", chunk_size=4)
    assert not matched


@pytest.mark.parametrize(("payload", "split_at"), [
    (b"", 0),
    (b"", 5),
    (b"0123456789", 0),
    (b"0123456789", 4),
    (b"0123456789", 10),
    (b"0123456789", 99),
])
def test_file_prefix_hash_boundary_cases(tmp_path, payload, split_at):
    from research_session.core.fs import sha256_file_prefix

    target = tmp_path / "boundary.bin"
    target.write_bytes(payload)

    full, prefix, matched, size = sha256_file_prefix(target, split_at, tail_contains=b"9", chunk_size=4)

    assert full == hashlib.sha256(payload).hexdigest()
    assert prefix == hashlib.sha256(payload[:split_at]).hexdigest()
    assert matched == (b"9" in payload[split_at:])
    assert size == len(payload)


def test_json_roundtrip_and_snapshot(tmp_path):
    target = tmp_path / "value.json"
    raw = write_json(target, {"b": 1, "a": [2, 3]})

    assert read_json(target) == {"b": 1, "a": [2, 3]}
    snapshot_raw, snapshot_value = read_json_snapshot(target)
    assert snapshot_raw == raw
    assert snapshot_value == {"b": 1, "a": [2, 3]}


def test_canonical_json_is_sorted_and_compact():
    assert canonical_json({"b": 1, "a": 2}) == b'{"a":2,"b":1}'


def test_write_json_refuses_to_replace(tmp_path):
    target = tmp_path / "receipt.json"
    write_json(target, {"round": 1})

    with pytest.raises(FileExistsError):
        write_json(target, {"round": 2})

    assert json.loads(target.read_text(encoding="utf-8")) == {"round": 1}
