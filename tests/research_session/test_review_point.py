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
import review_point
from test_review_format_workflow import workflow, correction, write
import audit_dispatch as audit
import review_format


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
               "--point", "1", "--review-id", client.review_id,
               "--inputs", str(client.manifest), "--port", str(client.server.server_port),
               "--no-stream", "--timeout", "5"]
    if pack is not None:
        command += ["--pack", str(pack)]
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


def test_template_never_overwrites_partial_confirmation_or_switches_lock(tmp_path):
    def template(lock):
        state = {"ledger_entries": [{"kind": "lock", "entry_id": lock}]}
        return Path(review_point.write_confirmation_template(tmp_path, "review", 1, state))

    first = template("first")
    assert template("first") == first
    partial = b'{"decision":"", "confirmed_at":"pending"}'
    first.write_bytes(partial)
    second = template("first")
    assert second != first and first.read_bytes() == partial
    assert template("other") != second
    assert json.loads(second.read_bytes())["lock_entry_id"] == "first"


def test_dispatch_timeout_is_not_a_local_success_or_automatic_retry(client, monkeypatch, capsys):
    calls = []

    def run(command, **options):
        calls.append(command)
        if "--dry-run" in command:
            return subprocess.CompletedProcess(command, 0, '{"stage":"dry_run"}')
        raise subprocess.TimeoutExpired(command, options["timeout"])

    monkeypatch.setattr(subprocess, "run", run)
    code = review_point.main(["--reviews-dir", str(client.directory), "--point", "1",
                              "--review-id", client.review_id, "--pack", str(client.pack()),
                              "--inputs", str(client.manifest)])
    result = json.loads(capsys.readouterr().out)
    assert code == 2 and result["delivery_unknown"] and not result["local_only"]
    assert len(calls) == 2 and not result["review_completed"]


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
    assert again["request_started"] is False and again["local_only"] is True


def test_incomplete_review_is_not_reported_as_a_dispatch_error(client):
    data = closure.report("未完成")
    data["checklist"] = [{"item": i, "status": "存疑", "reason": "缺少受控证据"} for i in range(1, 8)]
    closure.Proxy.response = data
    pack = client.pack()
    code, result, run = run_point(client, pack)
    assert code == 2, run.stdout + run.stderr
    assert result["stage"] == "incomplete_review"
    assert result["review_completed"] is True
    assert result["decision"] == "未完成"
    assert result["request_started"] is True
    assert result["next_action"] == "diagnose_missing_evidence_or_contract_no_automatic_resubmit"
    assert Path(result["receipt"]).is_file()
    code, again, run = run_point(client, pack)
    assert code == 2 and again["stage"] == "incomplete_review", run.stdout + run.stderr
    assert again["receipt"] == result["receipt"] and again["dispatch"]["reused"]
    assert not again["request_started"] and len(closure.Proxy.requests) == 1


def test_incomplete_with_blocker_projects_work_without_automatic_draft(client):
    approval = with_approval(client)
    pack = client.pack()
    closure.Proxy.response = closure.report("未完成", blocker=True)
    closure.Proxy.response["findings"][0]["domain"] = "scientific"
    for reused in (False, True):
        code, result, run = run_point(client, pack, approval=approval)
        assert code == 2 and result["stage"] == "incomplete_review", run.stdout + run.stderr
        assert result["review_completed"] and result["disposition"] == "task_revise"
        assert [row["id"] for row in result["work_order"]] == ["B1"]
        assert not result.get("draft") and Path(result["receipt"]).is_file()
        assert result["request_started"] is not reused and len(closure.Proxy.requests) == 1


@pytest.mark.parametrize("reused", [False, True])
def test_incomplete_with_progress_preserves_task_verdict(reused):
    payload = dict(decision="未完成", disposition="task_revise", review_completed=True, reused=reused)
    assert review_point.classify_dispatch(2, payload) == "incomplete"
    assert review_point.classify_dispatch(2, dict(payload, review_completed=False)) == "blocked"


def test_initial_and_legacy_receipts_do_not_invent_repeated_failures():
    report = closure.report("待整改", blocker=True)
    report["closed_findings"] = [{"id": "B1", "status": "未解决"}, {}]
    assert review_point.repeated_findings(dict(round=1, binding={}, report=report)) == []
    report.pop("closed_findings")
    assert review_point.repeated_findings(dict(round=2, binding={}, report=report)) == []


@pytest.mark.parametrize("state", ["unknown", "received_unreconciled"])
def test_dry_run_never_closes_or_reserves_a_pending_send(client, monkeypatch, capsys, state):
    calls = []

    def pending(script, args, timeout):
        calls.append(args)
        return 2, {"stage": "send_guard", "send_state": {"state": state, "current_inputs_match": True}}

    monkeypatch.setattr(review_point, "run_script", pending)
    code = review_point.main(["--reviews-dir", str(client.directory), "--point", "1", "--dry-run",
                              "--review-id", client.review_id, "--pack", str(client.pack()),
                              "--inputs", str(client.manifest)])
    result = json.loads(capsys.readouterr().out)
    assert code == 2 and result["stage"] == "preflight_failed" and "confirmation_template" not in result
    assert len(calls) == 1 and "--dry-run" in calls[0]


def test_adverse_returns_work_order_and_draft(client):
    approval = with_approval(client)
    client.adverse()
    code, result, run = run_point(client, client.pack(), approval=approval)
    assert code == 3, run.stdout + run.stderr
    assert result["stage"] == "needs_remediation" and result["decision_point"] is None
    assert [row["id"] for row in result["work_order"]] == ["B1"]
    draft = Path(result["draft"]).read_text(encoding="utf-8")
    assert "| B1 |" in draft and "Set the preregistered threshold" in draft


def write_tasks_args(client, receipt, target, *, digest=None):
    return [
        "--reviews-dir", str(client.directory), "--point", "1", "--review-id", client.review_id,
        "--previous", str(receipt), "--write-tasks", str(target),
        "--expected-receipt-sha256", digest or hashlib.sha256(receipt.read_bytes()).hexdigest(),
    ]


def test_write_tasks_appends_distinct_work_and_preserves_manual_items(client, monkeypatch, capsys):
    approval = with_approval(client)
    report = closure.report("待整改", blocker=True)
    second = dict(report["findings"][0], id="B2", change="Retain the raw threshold evidence.")
    report["findings"].append(second)
    closure.Proxy.response = report
    code, first, run = run_point(client, client.pack(), approval=approval)
    assert code == 3, run.stdout + run.stderr
    receipt = Path(first["receipt"])
    receipt_bytes = receipt.read_bytes()
    tasks = client.project / "tasks.md"
    manual = b"# Tasks\r\n\r\n- [x] Keep the manual item."
    tasks.write_bytes(manual)

    def unexpected(*args, **kwargs):
        pytest.fail("task projection must not dispatch or scan the ledger")

    monkeypatch.setattr(review_point, "run_script", unexpected)
    monkeypatch.setattr(ledger, "read_entries", unexpected)
    args = write_tasks_args(client, receipt, tasks)
    assert review_point.main(args) == 0
    outcome = json.loads(capsys.readouterr().out)
    assert outcome["appended"] == 2
    assert outcome["local_only"] and not outcome["request_started"] and not outcome["gate_passed"]
    saved = tasks.read_bytes()
    assert outcome["tasks_sha256"] == hashlib.sha256(saved).hexdigest()
    assert saved.startswith(manual)
    assert saved.count(b"- [ ] [B1]") == saved.count(b"- [ ] [B2]") == 1
    assert second["change"].encode() in saved
    assert second["acceptance"].encode() in saved
    assert second["location"].encode() in saved
    assert review_point.main(args) == 0
    assert json.loads(capsys.readouterr().out)["appended"] == 0
    assert tasks.read_bytes() == saved and receipt.read_bytes() == receipt_bytes
    assert len(closure.Proxy.requests) == 1
    monkeypatch.undo()

    client.progress(1)
    code, partial, run = run_point(client, client.pack("partial.md"), previous=receipt, approval=approval)
    assert code == 2 and partial["stage"] == "preflight_failed", run.stdout + run.stderr
    assert "missing progress for: B2" in partial["error"]
    assert len(closure.Proxy.requests) == 1

    first_progress = json.loads(client.manifest.read_bytes())
    client.progress(2, evidence=client.project / "raw-threshold.txt")
    combined = json.loads(client.manifest.read_bytes())
    combined["remediation_progress"][0]["finding_id"] = "B2"
    combined["files"] = list({row["path"]: row for row in first_progress["files"] + combined["files"]}.values())
    for key in ("verifications", "remediation_progress"):
        combined[key] = first_progress[key] + combined[key]
    client.manifest.write_text(json.dumps(combined), encoding="utf-8")
    answer = closure.report()
    answer["closed_findings"] = [
        {"id": finding, "status": "已解决", "evidence": "Verified bound change."} for finding in ("B1", "B2")
    ]
    closure.Proxy.response = answer
    code, fixed, run = run_point(client, client.pack("corrected.md"), previous=receipt, approval=approval)
    assert code == 0 and fixed["gate_passed"], run.stdout + run.stderr
    final_receipt = Path(fixed["receipt"])
    final_raw = json.loads(final_receipt.read_bytes())
    assert final_raw["binding"]["review_id"] == client.review_id and final_raw["binding"]["point"] == 1
    assert [(row["id"], row["status"]) for row in final_raw["report"]["closed_findings"]] == [
        ("B1", "已解决"), ("B2", "已解决")
    ]
    assert review_point.main(write_tasks_args(client, final_receipt, tasks)) == 0
    assert json.loads(capsys.readouterr().out)["appended"] == 0
    assert tasks.read_bytes() == saved and receipt.read_bytes() == receipt_bytes
    assert len(closure.Proxy.requests) == 2


def test_write_tasks_rejects_mismatched_identity_and_leaves_empty_order_untouched(client, capsys):
    code, passed, run = run_point(client, client.pack(), approval=with_approval(client))
    assert code == 0, run.stdout + run.stderr
    receipt = Path(passed["receipt"])
    tasks = client.project / "tasks.md"
    args = write_tasks_args(client, receipt, tasks)
    for option, wrong in (("--review-id", "wrong-object"), ("--point", "2"),
                          ("--expected-receipt-sha256", "0" * 64)):
        invalid = args.copy()
        invalid[invalid.index(option) + 1] = wrong
        assert review_point.main(invalid) == 2
        assert json.loads(capsys.readouterr().out)["stage"] == "write_tasks"
        assert not tasks.exists()
    assert review_point.main(args) == 0
    assert json.loads(capsys.readouterr().out)["appended"] == 0
    assert not tasks.exists()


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
    assert again["decision_choices"] == ["已解除，重发", "还没解除"]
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


@pytest.mark.parametrize("with_pack", [False, True])
def test_resend_argument_errors_are_local_recovery_steps(client, with_pack):
    approval = with_approval(client)
    pack = client.pack() if with_pack else None
    code, outcome, run = run_point(client, pack, approval=approval, extra=["--resend-confirmed"])
    assert code == 2, run.stdout + run.stderr
    assert outcome["decision_point"] is None
    assert outcome["next_action"] == ("rerun_without_resend" if with_pack else "provide_failed_request")
    assert not closure.Proxy.requests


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
                              extra=["--preregistration", str(client.source), "--scientific-scope-changed"])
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

@pytest.mark.parametrize("field,value", [("review_id", "another-review"), ("point", 2), ("lock_entry_id", "another-lock")])
def test_confirmation_cannot_authorize_a_different_review(client, field, value):
    approval = with_approval(client)
    closure.Proxy.response_status = 'in_progress'
    pack = client.pack()
    _, stop, _ = run_point(client, pack, approval=approval)
    confirmation = confirm(client, stop)
    record = json.loads(confirmation.read_text(encoding='utf-8'))
    record[field] = value
    confirmation.write_text(json.dumps(record), encoding='utf-8')
    closure.Proxy.response_status = 'completed'
    code, result, run = run_point(client, pack, approval=approval,
        extra=['--resend-confirmed', '--confirmation', str(confirmation)])
    assert code == 2, run.stdout
    assert len(closure.Proxy.requests) == 1


def test_preregistration_byte_drift_requires_local_comparison_before_user_decision(client):
    approval = with_approval(client)
    pack = client.pack()
    client.source.write_text(client.source.read_text(encoding="utf-8") + chr(10), encoding="utf-8")
    code, result, _ = run_point(client, pack, approval=approval,
                                extra=["--preregistration", str(client.source)])
    assert code == 2 and result["decision_point"] is None
    assert result["stage"] == "preregistration_drift"
    assert not closure.Proxy.requests


def test_reused_adverse_receipt_preserves_completed_remediation_draft(client):
    approval = with_approval(client)
    client.adverse()
    pack = client.pack()
    _, first, _ = run_point(client, pack, approval=approval)
    draft = Path(first["draft"])
    completed = draft.read_bytes() + b"\nCompleted remediation and verification evidence.\n"
    draft.write_bytes(completed)
    code, _, run = run_point(client, pack, approval=approval)
    assert code == 3, run.stdout + run.stderr
    assert draft.read_bytes() == completed
    assert len(closure.Proxy.requests) == 1


@pytest.mark.parametrize("status", [408, 409, 499])
def test_uncertain_http_failure_requires_fault_confirmation(status):
    payload = {"failure_kind": "http_error", "status": status}
    assert review_point.classify_dispatch(2, payload) in review_point.TECHNICAL_FAILURES


def test_corrected_previous_is_accepted_by_review_point_cli(client):
    approval = with_approval(client)
    client.adverse()
    _, first = client.invoke(client.pack(), extra=("--task-approval", str(approval), "--timeout", "5"))
    correction = client.directory / "missing.format-correction.json"
    code, result, run = run_point(client, client.pack("next.md"), previous=first["receipt"],
                                 approval=approval, extra=["--corrected-previous", str(correction)])
    assert code == 2 and result.get("stage") == "preflight_failed", run.stdout + run.stderr
    assert "unrecognized arguments" not in run.stderr
    assert len(closure.Proxy.requests) == 1


def test_first_failure_counts_toward_two_consecutive_unresolved_reviews():
    second = {"cycle": 1, "round": 2, "binding": {"remediation_progress": [
        {"finding_id": "B1", "kind": "verified_fix"}]},
        "report": closure.report("待整改", blocker=True)}
    second["report"]["closed_findings"] = [{"id": "B1", "status": "未解决"}]
    assert review_point.repeated_findings(second) == ["B1"]


@pytest.mark.parametrize("kind", ["new_evidence", "counterevidence"])
def test_new_evidence_allows_another_remediation_round(kind):
    second = {"cycle": 1, "round": 2, "binding": {"remediation_progress": [
        {"finding_id": "B1", "kind": kind}]}, "report": closure.report("待整改", blocker=True)}
    second["report"]["closed_findings"] = [{"id": "B1", "status": "未解决"}]
    assert review_point.repeated_findings(second) == []


def test_fault_stop_keeps_the_request_accounting(capsys):
    result = review_point.base_result()
    result.update(request_started=True, local_only=False)
    review_point.decision_stop(result, "fault_confirmation", "fixture failure",
                               "confirm_fault_cleared_then_resend")
    emitted = json.loads(capsys.readouterr().out)
    assert emitted["request_started"] is True and emitted["local_only"] is False


def test_corrected_report_supplies_remediation_work_order(workflow):
    w = workflow
    assert correction(w) == 0
    run = subprocess.run([sys.executable, "-B", str(SCRIPT), "--reviews-dir", str(w["reviews"]),
        "--point", "1", "--review-id", "format-demo", "--previous", str(w["receipt"]),
        "--corrected-previous", str(w["output"]), "--prepare-only"],
        capture_output=True, encoding="utf-8", timeout=20)
    result = json.loads(run.stdout)
    assert run.returncode == 0, run.stdout + run.stderr
    assert [row["id"] for row in result["work_order"]] == ["B1"]
    assert len(closure.Proxy.requests) == 1


def test_corrected_baseline_reaches_a_pass_through_review_point(workflow, monkeypatch):
    w = workflow
    assert correction(w) == 0
    original = w["receipt"].read_bytes()
    _, provenance = review_format.recover(w["receipt"], json.loads(original), 7, w["output"], audit)
    protocol = w["protocol"]
    protocol.write_text("synthetic remediation", encoding="utf-8")
    verification = w["reviews"] / "verification.json"
    checked = audit.review_evidence.run_verification(verification, [sys.executable, "-c",
        "from pathlib import Path; import sys; assert Path(sys.argv[1]).read_text() == 'synthetic remediation'",
        str(protocol)], [protocol], protocol.parent)
    files = [protocol, verification, Path(checked["log"]), w["receipt"], w["output"],
             *[Path(row["path"]) for row in provenance["artifact_files"]]]
    manifest = w["reviews"] / "second.inputs.json"
    write(manifest, {"review_id": "format-demo", "files": [
        {"path": str(path), "sha256": audit.sha256_hex(path.read_bytes())} for path in dict.fromkeys(files)],
        "verifications": [str(verification)], "remediation_progress": [
            {"finding_id": "B1", "path": str(protocol), "verification": str(verification)}]})
    pack = w["reviews"] / "second.md"
    pack.write_text("Bound synthetic changes and closure evidence.", encoding="utf-8")
    answer = closure.report()
    answer["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "Bound remediation."}]
    monkeypatch.setattr(closure.Proxy, "response", answer)
    run = subprocess.run([sys.executable, "-B", str(SCRIPT), "--reviews-dir", str(w["reviews"]),
        "--review-id", "format-demo", "--pack", str(pack), "--inputs", str(manifest), "--point", "1",
        "--previous", str(w["receipt"]), "--corrected-previous", str(w["output"]),
        "--responses-url", w["url"], "--model", "fixture-reviewer", "--no-stream"],
        capture_output=True, encoding="utf-8", timeout=20)
    result = json.loads(run.stdout)
    assert run.returncode == 0 and result["gate_passed"] is True, run.stdout + run.stderr
    assert result["dispatch"]["round"] == 2 and len(closure.Proxy.requests) == 2
    assert w["receipt"].read_bytes() == original
