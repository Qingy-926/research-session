"""Review diagnostics persisted by the ordinary loopback dispatcher."""

import hashlib
import json
import os
from pathlib import Path
import sys

import pytest

from test_unknown_replacement import client as client_fixture, ledger, task
from review_evidence import run_verification
from review_receipt import load_receipt

client = client_fixture


def review_rows():
    return [row for row in ledger.read_entries(os.environ["RESEARCH_SESSION_LEDGER_DIR"])
            if row["kind"] in {"send_intent", "receipt"}]


def host_sidecar(client, pack, **timing):
    path = pack.with_name(pack.name + ".diagnostics")
    payload = {"review_id": client.review_id, "point": 1,
               "pack_sha256": hashlib.sha256(pack.read_bytes()).hexdigest(), **timing}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_remediation_records_observed_counts_and_bound_progress(client):
    approval = client.approval()
    client.update_manifest(extra=client.approval_files)
    options = ["--task-approval", str(approval), "--timeout", "5"]
    client.adverse()
    result, first = client.invoke(client.pack(), extra=options)
    assert result.returncode == 3, first
    previous = Path(first["receipt"])
    previous_raw = previous.read_bytes()

    client.progress(2)
    manifest = json.loads(client.manifest.read_bytes())
    progress = manifest["remediation_progress"][0]
    del progress["kind"]
    client.manifest.write_text(json.dumps(manifest), encoding="utf-8")
    new_advice = dict(task.closure.report("待整改", blocker=True)["findings"][0],
                          id="A2", kind="advice")
    client.adverse(previous=True)
    task.closure.Proxy.response["findings"].append(new_advice)
    pack = client.pack("round-2.md")
    timing = {"paused_at": "2026-12-13T10:00:00+08:00", "resumed_at": "2026-12-13T10:02:03+08:00",
              "blocked_seconds": 123, "blocked_reason": "local_check", "waiting_on": "host"}
    host_sidecar(client, pack, **timing)
    result, outcome = client.invoke(pack, previous=previous, extra=options)
    assert result.returncode == 3 and outcome["round"] == 2, outcome.get("error")

    rows = review_rows()
    first_intent, intent = [row for row in rows if row["kind"] == "send_intent"]
    first_receipt, receipt = [json.loads(path.read_bytes()) for path in (previous, Path(outcome["receipt"]))]
    assert first_intent["diagnostics"]["round"] == 1
    assert first_receipt["diagnostics"]["new_finding_ids"] == ["B1"]
    assert all(first_receipt["diagnostics"][key] is None for key in timing)
    row = intent["diagnostics"]["progress_rows"][0]
    assert row == {
        "finding_id": "B1", "kind": "unspecified", "assertion_present": False, "result_present": False,
        "source_path": str(Path(progress["path"]).resolve()),
        "source_sha256": hashlib.sha256(Path(progress["path"]).read_bytes()).hexdigest(),
        "verification_path": str(Path(progress["verification"]).resolve()),
        "verification_sha256": hashlib.sha256(Path(progress["verification"]).read_bytes()).hexdigest(),
    }
    common = {"round": 2, "progress_rows": [row], **timing}
    assert {key: intent["diagnostics"][key] for key in common} == common
    assert all(intent["diagnostics"][key] is None for key in
               ("decision", "finding_count", "blocking_count", "closed_count",
                "new_finding_ids", "repeated_finding_ids"))
    assert receipt["diagnostics"] == {**common, "decision": "待整改", "finding_count": 2,
                                     "blocking_count": 1, "closed_count": 0,
                                     "new_finding_ids": ["A2"], "repeated_finding_ids": ["B1"]}
    assert previous.read_bytes() == previous_raw
    assert intent["entry_id"] == ledger._fingerprint({
        key: value for key, value in intent.items() if key != "diagnostics"})
    assert "local_check" not in json.dumps(task.closure.Proxy.requests)


@pytest.mark.parametrize("sidecar", ["missing", "invalid", "wrong_pack"])
def test_old_command_and_receipt_work_without_host_timing(client, sidecar):
    pack = client.pack()
    if sidecar != "missing":
        path = host_sidecar(client, pack, paused_at="2026-12-13T10:00:00+08:00")
        path.write_text("not JSON" if sidecar == "invalid" else
                        path.read_text(encoding="utf-8").replace(
                            hashlib.sha256(pack.read_bytes()).hexdigest(), "0" * 64),
                        encoding="utf-8")
    result, outcome = client.invoke(pack)
    assert result.returncode == 0 and outcome["gate_passed"], outcome
    intent, _ = review_rows()
    path = Path(outcome["receipt"])
    raw = path.read_bytes()
    receipt = json.loads(raw)
    assert intent["diagnostics"]["paused_at"] is None
    assert receipt["diagnostics"]["resumed_at"] is None
    assert receipt["diagnostics"]["decision"] == "通过"
    assert receipt["diagnostics"]["progress_rows"] == []

    reused, repeat = client.invoke(pack)
    assert reused.returncode == 0 and repeat["reused"], repeat
    assert load_receipt(str(path), 7) == receipt
    assert path.read_bytes() == raw


def test_legacy_receipt_is_read_without_diagnostics(client):
    pack = client.pack()
    raw = pack.read_bytes()
    receipt = {
        "schema": "research-session/review/v1", "round": 1,
        "pack": {"path": str(pack), "before_bytes": len(raw),
                 "after_sha256": hashlib.sha256(raw).hexdigest()},
        "binding": {"point": 1, "pack_sha256": hashlib.sha256(raw).hexdigest()},
        "report": task.closure.report(),
    }
    path = pack.with_name(pack.name + ".review.json")
    path.write_text(json.dumps(receipt), encoding="utf-8")
    saved = path.read_bytes()
    assert load_receipt(str(path), 7) == receipt
    assert path.read_bytes() == saved


def test_resolved_finding_and_quoted_progress(client):
    approval = client.approval()
    client.update_manifest(extra=client.approval_files)
    options = ["--task-approval", str(approval), "--timeout", "5"]
    client.adverse()
    result, first = client.invoke(client.pack(), extra=options)
    assert result.returncode == 3, first

    client.source.write_text("threshold = 2\n", encoding="utf-8")
    verification = client.project / "quoted-check.json"
    proof = run_verification(
        verification,
        [sys.executable, "-c", "from pathlib import Path; assert Path('protocol.md').read_text().strip() "
         "== 'threshold = 2'; print('threshold-ok')"],
        [client.source], client.directory,
    )
    client.update_manifest(extra=[*client.approval_files, verification, Path(proof["log"])])
    manifest = json.loads(client.manifest.read_bytes())
    manifest.update(verifications=[str(verification)], remediation_progress=[{
        "finding_id": "B1", "kind": "verified_fix", "path": str(client.source),
        "verification": str(verification), "assertion": "Threshold is two.", "result": "threshold-ok",
    }])
    client.manifest.write_text(json.dumps(manifest), encoding="utf-8")
    result_report = task.closure.report()
    result_report["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "Threshold verified."}]
    task.closure.Proxy.response = result_report
    result, outcome = client.invoke(client.pack("resolved.md"), previous=first["receipt"], extra=options)
    assert result.returncode == 0 and outcome["gate_passed"], outcome
    diagnostics = json.loads(Path(outcome["receipt"]).read_bytes())["diagnostics"]
    assert diagnostics["closed_count"] == 1
    assert diagnostics["new_finding_ids"] == diagnostics["repeated_finding_ids"] == []
    row, = diagnostics["progress_rows"]
    assert row["kind"] == "verified_fix" and row["assertion_present"] and row["result_present"]
    assert "assertion" not in row and "result" not in row


def test_invalid_report_remains_uncounted_with_unknown_diagnostics(client):
    task.closure.Proxy.response = {"decision": "通过"}
    result, outcome = client.invoke(client.pack())
    assert result.returncode == 2 and outcome["round"] == 0 and not outcome["review_counted"], outcome
    record = json.loads(Path(outcome["receipt"]).read_bytes())
    assert record["report"] is None and record["error"]
    diagnostics = record["diagnostics"]
    assert diagnostics["round"] == 0
    assert all(diagnostics[key] is None for key in
               ("decision", "finding_count", "blocking_count", "closed_count",
                "new_finding_ids", "repeated_finding_ids"))
