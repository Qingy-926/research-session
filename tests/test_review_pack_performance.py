import hashlib
import json
import tracemalloc
from pathlib import Path

import pytest


def test_line_excerpt_uses_the_bytes_read_for_hash_validation(tmp_path, monkeypatch):
    from research_session.review import evidence

    source = tmp_path / "source.txt"
    raw = b"first line\r\nselected line\r\nlast line"
    source.write_bytes(raw)
    excerpt = evidence.render_source(source, 2, 2).encode("utf-8")
    inputs = {"files": [{"path": str(source), "sha256": hashlib.sha256(raw).hexdigest()}]}
    read_bytes = Path.read_bytes
    reads = []

    def count_reads(path):
        if path == source:
            reads.append(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", count_reads)
    assert evidence.lint_pack(excerpt, inputs)["source_blocks"] == 1
    assert reads == [source]


def test_line_excerpt_still_requires_a_utf8_source(tmp_path):
    from research_session.review import evidence

    source = tmp_path / "source.txt"
    original = b"selected\nvalid"
    invalid = b"selected\n\xff"
    source.write_bytes(original)
    pack = evidence.render_source(source, 1, 1).encode("utf-8")
    digest = hashlib.sha256(invalid).hexdigest()
    source.write_bytes(invalid)
    pack = pack.replace(hashlib.sha256(original).hexdigest().encode(), digest.encode())

    with pytest.raises(UnicodeDecodeError):
        evidence.lint_pack(pack, {"files": [{"path": str(source), "sha256": digest}]})


def test_preflight_bounds_memory_for_large_binary_evidence(tmp_path, capsys):
    from research_session.review import preflight

    source = tmp_path / "evidence.bin"
    chunk = b"x" * (1024 * 1024)
    digest = hashlib.sha256()
    with source.open("wb") as stream:
        for _ in range(16):
            stream.write(chunk)
            digest.update(chunk)
    rows = [{"path": str(source), "sha256": digest.hexdigest()}]
    (tmp_path / ".research-session.json").write_text('{"project_id":"memory"}', encoding="utf-8")
    reviews = tmp_path / ".research-session" / "reviews"
    reviews.mkdir(parents=True)
    pack = reviews / "pack.md"
    pack.write_bytes(b"Synthetic review pack\n")
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps({"review_id": "memory", "files": rows}), encoding="utf-8")

    tracemalloc.start()
    try:
        code = preflight.main(["--pack", str(pack), "--point", "2", "--inputs", str(inputs)])
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    result = json.loads(capsys.readouterr().out)
    assert code == 0 and result["ready"], result
    assert result["files"]["items"][0]["actual_sha256"] == digest.hexdigest()
    assert peak < 4 * len(chunk)


def test_verify_inputs_streams_large_text_evidence(tmp_path):
    from research_session.review.inputs import verify_inputs

    source = tmp_path / "notes.md"
    digest = hashlib.sha256()
    chunk = b"# evidence line\n" * 4096
    with source.open("wb") as stream:
        for _ in range(256):
            stream.write(chunk)
            digest.update(chunk)
    rows = [{"path": str(source), "sha256": digest.hexdigest()}]

    tracemalloc.start()
    try:
        result = verify_inputs(tmp_path / "inputs.json", {"review_id": "large", "files": rows})
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert result["files"][0]["sha256"] == digest.hexdigest()
    assert peak < 4 * 1024 * 1024


def test_large_leading_whitespace_still_reaches_the_sidecar_schema(tmp_path):
    from research_session.review.inputs import verify_inputs

    source = tmp_path / "hidden.json"
    raw = b" " * 8192 + b'{"schema":"research-session/review-plan/v1"}'
    source.write_bytes(raw)
    rows = [{"path": str(source), "sha256": hashlib.sha256(raw).hexdigest()}]

    with pytest.raises(ValueError, match="migrate"):
        verify_inputs(tmp_path / "inputs.json", {"review_id": "hidden", "files": rows})


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-32"])
def test_hashing_still_rejects_renamed_review_sidecar(tmp_path, encoding):
    from research_session.review.inputs import verify_inputs

    source = tmp_path / "renamed.bin"
    raw = '{"schema":"research-session/review-evidence-context/v1"}'.encode(encoding)
    source.write_bytes(raw)
    rows = [{"path": str(source), "sha256": hashlib.sha256(raw).hexdigest()}]

    with pytest.raises(ValueError, match="filename must end"):
        verify_inputs(tmp_path / "inputs.json", {"review_id": "candidate", "files": rows})


@pytest.mark.parametrize(("encoding", "leading"), [
    ("utf-16-be", ""), ("utf-32-be", ""), ("utf-16-le", " "), ("utf-32-le", " "),
])
def test_probe_preserves_long_bomless_json_sidecar_detection(tmp_path, encoding, leading):
    from research_session.review.inputs import verify_inputs

    source = tmp_path / "renamed.bin"
    raw = (leading + json.dumps({
        "schema": "research-session/review-evidence-context/v1", "note": "x" * 5000,
    })).encode(encoding)
    source.write_bytes(raw)
    rows = [{"path": str(source), "sha256": hashlib.sha256(raw).hexdigest()}]

    with pytest.raises(ValueError, match="filename must end"):
        verify_inputs(tmp_path / "inputs.json", {"review_id": "candidate", "files": rows})


def test_evidence_cache_refuses_entries_above_its_memory_budget():
    from research_session.review.evidence import EvidenceCache

    cache = EvidenceCache(max_bytes=10, max_entry_bytes=5)
    cache.put("large", b"x" * 6, "digest")
    cache.put("first", b"x" * 4, "digest")
    cache.put("second", b"x" * 7, "digest")

    assert cache.get("large") is None
    assert cache.get("first") == (b"x" * 4, "digest")
    assert cache.get("second") is None


def test_pack_lint_reads_a_repeated_source_once(tmp_path, monkeypatch):
    import research_session.review.evidence as evidence

    source = tmp_path / "source.txt"
    original = b"line one\r\nline two\r\nline three\r\n" * 400
    source.write_bytes(original)
    digest = hashlib.sha256(original).hexdigest()
    marker = ("<!-- research-source " + json.dumps({
        "path": str(source), "sha256": digest, "bytes": len(original), "mode": "full",
    }) + " -->").encode("utf-8")
    block = marker + b"\n```text\n" + original + b"\n```\n"
    read_bytes = Path.read_bytes
    reads = []

    def count_reads(path):
        if path == source:
            reads.append(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", count_reads)
    result = evidence.lint_pack(block * 5, {"files": [{"path": str(source), "sha256": digest}]})

    assert result["source_blocks"] == 5
    assert reads == [source]


def test_inspect_receipt_does_not_copy_a_large_package_prefix(tmp_path):
    from research_session.review import reader

    prefix = b"x" * (16 * 1024 * 1024)
    report = {
        "decision": "通过",
        "summary": "fixture",
        "checklist": [{"item": i, "status": "通过", "reason": ""} for i in range(1, 8)],
        "findings": [],
        "closed_findings": [],
    }
    raw_report = json.dumps(report, ensure_ascii=False)
    pack = tmp_path / "pack.md"
    pack.write_bytes(prefix + raw_report.encode("utf-8"))
    receipt = {
        "schema": "research-session/review/v1",
        "cycle": 1,
        "round": 1,
        "review_counted": True,
        "error": None,
        "binding": {"review_id": "memory", "point": 2,
                    "pack_sha256": hashlib.sha256(prefix).hexdigest()},
        "context": {"scope": "formal", "stage": "initial", "revision": 1,
                    "report_contract": "research-session/response-contract/v1.2",
                    "plugin_version": "10.0.1"},
        "report": report,
        "raw_report": raw_report,
        "pack": {"path": str(pack), "before_bytes": len(prefix),
                 "after_sha256": hashlib.sha256(pack.read_bytes()).hexdigest()},
        "sent_at": "2026-12-13T00:00:00+00:00",
    }
    target = tmp_path / "pack.md.review.json"
    target.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")

    tracemalloc.start()
    try:
        result = reader.inspect_receipt(target, 7)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert result["receipt"]["report"]["decision"] == "通过"
    assert peak < 6 * 1024 * 1024


def test_inspect_drifted_receipt_does_not_allocate_its_untrusted_tail(tmp_path):
    from research_session.review.reader import inspect_receipt

    pack = tmp_path / "pack.md"
    pack.write_bytes(b"x" * (16 * 1024 * 1024))
    target = tmp_path / "pack.md.review.json"
    target.write_text(json.dumps({
        "schema": "research-session/review/v1",
        "round": 0,
        "report": None,
        "binding": {"pack_sha256": hashlib.sha256(b"x").hexdigest(), "point": 2, "review_id": "drifted"},
        "pack": {"path": str(pack), "before_bytes": 1, "after_sha256": "0" * 64},
        "context": {"scope": "formal", "stage": "initial", "revision": 1,
                    "report_contract": "research-session/response-contract/v1.2", "plugin_version": "10.0.1"},
    }), encoding="utf-8")

    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match="漂移"):
            inspect_receipt(target, 7)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4 * 1024 * 1024


def test_chain_gaps_hashes_large_files_without_whole_file_allocation(tmp_path):
    from research_session.review import point

    target = tmp_path / "large.bin"
    digest = hashlib.sha256()
    chunk = b"x" * (1024 * 1024)
    with target.open("wb") as stream:
        for _ in range(16):
            stream.write(chunk)
            digest.update(chunk)
    rows = [{"path": str(target), "sha256": digest.hexdigest()}]

    tracemalloc.start()
    try:
        gaps = point.chain_gaps(rows, None)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert gaps == []
    assert peak < 4 * 1024 * 1024


def test_pack_lint_reads_each_marker_without_copying_the_entire_prefix():
    import research_session.review.evidence as evidence
    example = b"<!-- research-example -->\r\n```python\r\n" + b"# evidence example\n" * 12 + b"```\r\n"
    pack = example * 1500

    tracemalloc.start()
    try:
        result = evidence.lint_pack(pack, {"files": []})
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert result["example_blocks"] == 1500
    assert peak < len(pack) * 4
