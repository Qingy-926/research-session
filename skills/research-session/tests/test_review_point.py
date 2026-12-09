"""One-command review point: loopback provider, isolated ledger, no external calls."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import test_task_review as task

closure = task.closure
SCRIPT = closure.ROOT / "scripts" / "review_point.py"
sys.path.insert(0, str(closure.ROOT / "scripts"))
import review_ledger as ledger


@pytest.fixture
def client():
    test = task.TaskReviewTest()
    test.setUpClass()
    try:
        test.setUp()
        yield test
    finally:
        test.doCleanups()
        test.tearDownClass()


def run_point(client, pack, *, previous=None, approval=None, extra=()):
    command = [sys.executable, "-B", str(SCRIPT), "--reviews-dir", str(client.directory),
               "--point", "1", "--review-id", client.review_id, "--pack", str(pack),
               "--inputs", str(client.manifest), "--port", str(client.server.server_port),
               "--no-stream", "--timeout", "5"]
    if previous:
        command += ["--previous", str(previous)]
    if approval:
        command += ["--task-approval", str(approval)]
    command += list(extra)
    run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=120)
    payload = json.loads(run.stdout.strip().splitlines()[-1]) if run.stdout.strip() else {}
    return run.returncode, payload, run


def with_approval(client):
    approval = client.approval()
    client.update_manifest(extra=client.approval_files)
    return approval


def confirm(client, stop):
    """Stand in for the host: fill the template the stop wrote, in place, as the user's confirmation."""
    template = Path(stop["confirmation_template"])
    record = json.loads(template.read_text(encoding="utf-8"))
    assert record["decision"] == "" and record["confirmed_at"] == ""
    record.update(decision="fault_cleared", confirmed_at=ledger.utc_now())
    template.write_text(json.dumps(record), encoding="utf-8")
    return template


def test_first_pass_returns_passed_and_reuse_is_not_a_new_request(client):
    approval = with_approval(client)
    pack = client.pack()
    code, result, run = run_point(client, pack, approval=approval)
    assert code == 0, run.stdout + run.stderr
    assert result["stage"] == "passed" and result["decision"] == "通过"
    assert len(closure.Proxy.requests) == 1
    code, again, run = run_point(client, pack, approval=approval)
    assert code == 0 and again["dispatch"].get("reused") is True, run.stdout
    assert len(closure.Proxy.requests) == 1


def test_adverse_returns_work_order_and_draft(client):
    approval = with_approval(client)
    client.adverse()
    code, result, run = run_point(client, client.pack(), approval=approval)
    assert code == 3, run.stdout + run.stderr
    assert result["stage"] == "needs_remediation" and result["decision_point"] is None
    assert [row["id"] for row in result["work_order"]] == ["B1"]
    draft = Path(result["draft"]).read_text(encoding="utf-8")
    assert "| B1 |" in draft and "Set the preregistered threshold" in draft


def test_reused_adverse_receipt_is_not_reported_as_passed(client):
    approval = with_approval(client)
    client.adverse()
    pack = client.pack()
    run_point(client, pack, approval=approval)
    code, result, _ = run_point(client, pack, approval=approval)
    assert code == 3 and result["stage"] == "needs_remediation"
    assert result["ok"] is False and len(closure.Proxy.requests) == 1


@pytest.mark.parametrize("failure", ["unknown", "truncated"])
def test_technical_failure_waits_for_confirmation_then_chains_resends(client, failure):
    approval = with_approval(client)
    if failure == "unknown":
        closure.Proxy.response_status = "in_progress"
    else:
        closure.Proxy.incomplete_remaining = 2
    pack = client.pack()
    code, stop, run = run_point(client, pack, approval=approval)
    assert code == 2, run.stdout + run.stderr
    assert stop["decision_point"] == "fault_confirmation"
    assert stop["decision_choices"] == ["已解除，重发", "还没解除"]
    assert len(closure.Proxy.requests) == 1

    # Without a confirmation nothing is resent, and the lock blocks a plain rerun.
    code, blocked, _ = run_point(client, pack, approval=approval)
    assert code == 2 and blocked["decision_point"] == "fault_confirmation"
    assert len(closure.Proxy.requests) == 1

    # First confirmed resend fails again: the loop stops and asks once more.
    confirmation = confirm(client, blocked)
    code, again, run = run_point(client, pack, approval=approval,
                                 extra=["--resend-confirmed", "--confirmation", str(confirmation)])
    assert code == 2, run.stdout + run.stderr
    assert again["decision_point"] == "fault_confirmation", again
    assert again["decision_choices"] == ["故障仍在，我再查", "已再次解除，再重发一次"]
    assert len(closure.Proxy.requests) == 2

    # Second confirmed resend replaces the replacement and completes; the bound first
    # confirmation stays intact and the new stop gets a fresh template.
    closure.Proxy.response_status = "completed"
    replacement = Path(again["resend"]["pack"])
    code, blocked, _ = run_point(client, replacement, approval=approval)
    assert code == 2 and blocked["decision_point"] == "fault_confirmation", blocked
    assert blocked["confirmation_template"] != str(confirmation)
    assert json.loads(confirmation.read_text(encoding="utf-8"))["decision"] == "fault_cleared"
    confirmation = confirm(client, blocked)
    code, passed, run = run_point(client, replacement, approval=approval,
                                  extra=["--resend-confirmed", "--confirmation", str(confirmation)])
    assert code == 0, run.stdout + run.stderr
    assert passed["stage"] == "passed" and len(closure.Proxy.requests) == 3

    intents = [row for row in ledger.read_entries() if row["kind"] == "send_intent"]
    assert len(intents) == 3
    assert intents[1]["replaces_unknown_intent"] == intents[0]["entry_id"]
    assert intents[2]["replaces_unknown_intent"] == intents[1]["entry_id"]


def test_confirmation_authorizes_one_resend_only(client):
    approval = with_approval(client)
    closure.Proxy.response_status = "in_progress"
    pack = client.pack()
    _, stop, _ = run_point(client, pack, approval=approval)
    confirmation = confirm(client, stop)
    code, again, _ = run_point(client, pack, approval=approval,
                               extra=["--resend-confirmed", "--confirmation", str(confirmation)])
    assert code == 2 and len(closure.Proxy.requests) == 2
    closure.Proxy.response_status = "completed"
    code, reused, run = run_point(client, Path(again["resend"]["pack"]), approval=approval,
                                  extra=["--resend-confirmed", "--confirmation", str(confirmation)])
    assert code == 2, run.stdout
    assert len(closure.Proxy.requests) == 2


def test_missing_controlled_original_stops(client):
    approval = with_approval(client)
    pack = client.pack()
    client.source.unlink()
    code, stop, _ = run_point(client, pack, approval=approval)
    assert code == 2 and stop["decision_point"] == "missing_controlled_original"
    assert not closure.Proxy.requests


def test_preregistration_drift_stops_for_scope_decision(client):
    approval = with_approval(client)
    pack = client.pack()
    client.source.write_text("threshold = 0.7\n", encoding="utf-8")
    code, stop, _ = run_point(client, pack, approval=approval,
                              extra=["--preregistration", str(client.source)])
    assert code == 2 and stop["decision_point"] == "scientific_scope_change"
    assert not closure.Proxy.requests


def test_ordinary_input_drift_is_left_to_the_dispatcher(client):
    approval = with_approval(client)
    pack = client.pack()
    client.source.write_text("threshold = 0.7\n", encoding="utf-8")
    code, stop, _ = run_point(client, pack, approval=approval)
    assert code == 2 and stop["decision_point"] is None and stop["stage"] == "preflight_failed"
    assert not closure.Proxy.requests


def test_repeated_failure_without_new_evidence_stops(client):
    approval = with_approval(client)
    options = ("--task-approval", str(approval), "--timeout", "5")
    client.adverse()
    _, first = client.invoke(client.pack(), extra=options)
    client.progress(1)
    client.adverse(previous=True)
    _, second = client.invoke(client.pack("fixed.md"), first["receipt"], extra=options)
    client.progress(2)
    code, stop, run = run_point(client, client.pack("fixed2.md"), previous=second["receipt"],
                                approval=approval)
    assert code == 3, run.stdout + run.stderr
    assert stop["decision_point"] == "repeated_failure" and stop["repeated_findings"] == ["B1"]
    assert stop["decision_choices"] == ["继续整改", "换设计", "停止"]


def test_remediation_round_passes_and_later_format_failure_is_not_resent(client):
    approval = with_approval(client)
    client.adverse()
    code, first, _ = run_point(client, client.pack(), approval=approval)
    assert code == 3 and first["stage"] == "needs_remediation"
    client.progress(1)
    closure.Proxy.response = closure.report()  # omits the old B1: a contract failure
    code, broken, run = run_point(client, client.pack("fixed.md"), previous=first["receipt"], approval=approval)
    assert code == 2 and broken["stage"] == "format_failure", run.stdout + run.stderr
    assert broken["decision_point"] is None and len(closure.Proxy.requests) == 2


def test_prepare_only_builds_scaffold_without_sending(client):
    approval = with_approval(client)
    client.adverse()
    _, first = client.invoke(client.pack(), extra=("--task-approval", str(approval), "--timeout", "5"))
    before = len(closure.Proxy.requests)
    code, prepared, _ = run_point(client, client.pack("next.md"), previous=first["receipt"],
                                  extra=["--prepare-only"])
    assert code == 0 and prepared["stage"] == "prepared"
    assert Path(prepared["draft"]).is_file() and len(closure.Proxy.requests) == before
