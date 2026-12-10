"""User-facing continuity regressions; real CLI paths and an isolated transport."""

import contextlib
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from types import SimpleNamespace
from unittest import mock

import pytest

import test_review_closure as closure
import test_version_review as versions

sys.path.insert(0, str(closure.ROOT / "scripts"))
import audit_dispatch as dispatch
import review_continuity
import review_evidence
import review_preflight
import review_version


ORIGINAL_RESPONSES_POST = dispatch.responses_post


def invoke(fn, args):
    output = io.StringIO()
    with mock.patch.object(sys, "argv", ["audit_dispatch.py", *map(str, args)]), \
            contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
        try:
            code = fn()
        except SystemExit as stopped:
            code = stopped.code
    return SimpleNamespace(returncode=code or 0, stdout=output.getvalue(), stderr=""), json.loads(output.getvalue())


class OfflineCase(versions.VersionReviewTest):
    __test__ = False
    remediation = closure.ReviewClosureTest.remediation

    def invoke(self, pack, previous=None, inputs=True, extra=()):
        args = ["--pack", pack, "--point", "1", "--provider-config", json.dumps({
            "url": "https://offline.invalid/v1/responses",
            "model": "fixture-review-model", "api_key_env": None,
        })]
        if inputs:
            args += ["--inputs", self.manifest]
        if previous:
            args += ["--previous", previous]
        return invoke(dispatch.main, [*args, *extra])

    def inspect(self, pack, receipt=None, extra=()):
        args = ["--pack", pack, "--point", "1", "--inputs", self.manifest,
                "--model", "fixture-review-model", *extra]
        if receipt:
            args += ["--receipt", receipt]
        return invoke(review_preflight.main, args)


@pytest.fixture
def case(monkeypatch):
    case = OfflineCase()
    case.setUp()
    state = {"report": closure.report(), "on_return": None, "calls": []}

    def reply(route, token, timeout, prompt, *args):
        assert token == state.get("credential")
        state["calls"].append(timeout)
        assert route["url"] == state.get("recipient", "https://offline.invalid/v1/responses")
        if state["on_return"]:
            state["on_return"]()
        return 200, state.get("raw") or json.dumps({
            "id": "resp-offline", "status": "completed", "output_text": json.dumps(state["report"])})

    def forbidden(*args, **kwargs):
        raise AssertionError("network and real history must not be accessed")

    monkeypatch.setattr(dispatch, "responses_post", reply)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.delenv("RESEARCH_SESSION_RUN_MANIFEST_DIR", raising=False)
    try:
        yield case, state
    finally:
        case.doCleanups()


def test_second_round_continuity_recommends_verified_remediation(case):
    t, state = case
    state["report"] = closure.report("待整改", blocker=True)
    run, first = t.invoke(t.pack())
    assert run.returncode == 3, run.stdout
    t.remediation("0.1")
    state["report"]["closed_findings"] = [
        {"id": "B1", "status": "未解决", "evidence": "The same counterexample remains."}]
    pack = t.pack("second.md", "First attempted correction.")
    run, second = t.invoke(pack, first["receipt"])
    assert run.returncode == 3, run.stdout
    run, local = t.inspect(pack, second["receipt"])
    assert run.returncode == 0, run.stdout
    assert local["receipt_current"] is True
    assert second["round"] == 2
    assert second["disposition"] == "task_revise"
    assert local["next_action"] == second["next_action"] == "repair_verify_progress_then_continue_within_task_budget"
    assert "user_decision" not in local["blocked_conditions"]
    assert local["gate_passed"] is False
    assert len(state["calls"]) == 2


def test_one_task_approval_covers_verified_remediation_until_pass(case):
    t, state = case
    approval = t.approval(recipient={"url": "https://offline.invalid/v1/responses",
                                    "provider": "responses", "api_key_env": None})
    path, original = Path(approval), Path(approval).read_bytes()
    source = Path(json.loads(original)["approval_source"]["path"])
    source_bytes = source.read_bytes()
    t.update_manifest(extra=t.approval_files)
    options = ("--task-approval", approval)
    pack = t.pack()
    run, _ = t.invoke(pack, extra=(*options, "--dry-run"))
    assert run.returncode == 0 and not state["calls"], run.stdout
    state["report"] = closure.report("待整改", blocker=True)
    run, first = t.invoke(pack, extra=options)
    assert run.returncode == 3 and first["round"] == 1, run.stdout
    first_path = Path(first["receipt"])
    frozen = first_path.read_bytes()
    run, repeated = t.invoke(t.pack("identical.md"), first_path, extra=options)
    assert run.returncode == 3 and repeated["reused"] and len(state["calls"]) == 1, run.stdout
    run, _ = t.invoke(t.pack("no-progress.md", "Request again without changing the evidence."),
                      first_path, extra=options)
    assert run.returncode == 2 and len(state["calls"]) == 1, run.stdout
    t.progress(1)
    state["report"] = closure.report()
    state["report"]["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "Fixture passes."}]
    corrected = t.pack("corrected.md", "The controlled change has been verified.")
    run, second = t.invoke(corrected, first_path, extra=options)
    assert run.returncode == 0 and second["round"] == 2 and second["gate_passed"], run.stdout
    assert second["next_action"] == "use_current_binding_with_existing_authorization"
    assert first["binding"]["review_id"] == second["binding"]["review_id"] == t.review_id
    assert first["binding"]["task_approval"] == second["binding"]["task_approval"]
    assert second["binding"]["task_approval"]["sha256"] == hashlib.sha256(original).hexdigest()
    assert path.read_bytes() == original and source.read_bytes() == source_bytes
    assert first_path.read_bytes() == frozen and len(state["calls"]) == 2


def test_remediation_cannot_change_the_responses_recipient(case):
    t, state = case
    state["report"] = closure.report("待整改", blocker=True)
    _, first = t.invoke(t.pack())
    t.remediation("0.1")
    state["report"] = closure.report()
    state["report"]["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "Fixture passes."}]
    pack = t.pack("recipient.md", "Verified correction.")
    other = ("--responses-url", "https://other.invalid/v1/responses")
    for option in (("--dry-run",), ()):
        run, refused = t.invoke(pack, first["receipt"], extra=(*other, *option))
        assert run.returncode == 2, run.stdout
        assert "recipient" in refused["error"]
        assert len(state["calls"]) == 1
    run, result = t.invoke(pack, first["receipt"])
    assert run.returncode == 0 and result["round"] == 2, run.stdout
    assert len(state["calls"]) == 2


def test_recipient_change_uses_a_linked_approval_without_resetting_budget(case):
    t, state = case
    approval = t.approval(max_requests=2)
    t.update_manifest(extra=t.approval_files)
    state["report"] = closure.report("待整改", blocker=True)
    _, first = t.invoke(t.pack(), extra=("--task-approval", approval))
    t.remediation("0.1")
    original = json.loads(t.manifest.read_bytes())
    renewed = t.project / "recipient-approval.json"
    decision = t.project / "recipient-decision.md"
    decision.write_bytes(b"Authorize sending the fixture to https://other.invalid/v1/responses.")

    def proof(path):
        return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

    new_url = "https://other.invalid/v1/responses"
    value = json.loads(approval.read_bytes())
    value.update(approval_source=proof(decision),
                 deadline=(dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat(),
                 continuation={"previous": proof(approval), "effective_at": dt.datetime.now(dt.timezone.utc).isoformat()},
                 recipient={"url": new_url, "provider": "responses", "api_key_env": None})
    del value["max_requests"], value["reserved_requests"]
    renewed.write_text(json.dumps(value), encoding="utf-8")
    approvals = [*t.approval_files, renewed, decision]
    original["files"].extend(proof(path) for path in approvals)
    t.manifest.write_text(json.dumps(original), encoding="utf-8")
    state["recipient"] = new_url
    state["report"]["closed_findings"] = [{"id": "B1", "status": "未解决", "evidence": "Fixture still fails."}]
    options = ("--task-approval", renewed, "--responses-url", new_url)
    run, second = t.invoke(t.pack("new-recipient.md", "Verified correction."), first["receipt"], extra=options)
    assert run.returncode == 3 and second["round"] == 2, run.stdout
    t.remediation("0.2")
    original = json.loads(t.manifest.read_bytes())
    original["files"].extend(proof(path) for path in approvals)
    t.manifest.write_text(json.dumps(original), encoding="utf-8")
    run, refused = t.invoke(t.pack("over-budget.md", "Another correction."), second["receipt"], extra=options)
    assert run.returncode == 2 and "request budget exhausted" in refused["error"], run.stdout
    assert len(state["calls"]) == 2


@pytest.mark.parametrize("upgrade", [False, True])
def test_local_closeout_recovers_saved_response_before_receipt_staging(case, monkeypatch, upgrade):
    t, state = case
    pack = t.pack()
    original = pack.read_bytes()
    original_link = os.link

    def fail_staging(source, destination):
        if ".audit-receipt-" in str(destination):
            raise OSError("injected receipt staging failure")
        return original_link(source, destination)

    build_binding = dispatch.make_binding
    legacy_rules = "ba7f490fc30e12d60e625d554a585125194f1e5f8c6fa92b081ebfaf2f16a67a"

    def legacy_binding(*args, **kwargs):
        binding = build_binding(*args, **kwargs)
        binding.pop("review_checklist_count")
        binding["rules_sha256"] = legacy_rules
        return binding

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", fail_staging)
        if upgrade:
            patch.setattr(dispatch, "make_binding", legacy_binding)
        run, result = t.invoke(pack)
    assert run.returncode == 2 and result["stage"] == "append", run.stdout
    assert pack.read_bytes() == original and not list(t.directory.glob(".audit-receipt-*.pending"))
    monkeypatch.setattr(dispatch.review_ledger, "_pid_started_at", lambda pid: None)
    local = inspect_new_process(t, pack)
    assert local["send_state"]["local_closeout_available"]
    for _ in range(2):
        run, result = t.invoke(pack, extra=("--finish-review",))
        assert run.returncode == 0 and result["closeout_complete"], run.stdout
    assert pack.read_bytes().startswith(original)
    assert len(state["calls"]) == 1
    assert not list(t.directory.glob(".review-send-*.lock"))
    receipt = json.loads(Path(result["receipt"]).read_bytes())
    if upgrade:
        assert "review_checklist_count" not in receipt["binding"]
        assert receipt["binding"]["rules_sha256"] == legacy_rules


def test_exact_materials_reuse_a_canonical_legacy_receipt(case, monkeypatch):
    t, state = case
    build_binding = dispatch.make_binding
    legacy_rules, legacy_manifest = PRIOR_RULE_PAIRS[0]

    def legacy_binding(*args, **kwargs):
        binding = build_binding(*args, **kwargs)
        binding.pop("review_checklist_count")
        return dict(binding, rules_sha256=legacy_rules, compatibility_manifest_sha256=legacy_manifest)

    pack = t.pack()
    with monkeypatch.context() as patch:
        patch.setattr(dispatch, "make_binding", legacy_binding)
        run, first = t.invoke(pack)
    assert run.returncode == 0 and first["gate_passed"], run.stdout
    receipt = Path(first["receipt"])
    original = receipt.read_bytes()
    for path in (pack, t.pack("same-materials.md")):
        run, reused = t.invoke(path)
        assert run.returncode == 0 and reused["reused"], run.stdout
        assert Path(reused["receipt"]) == receipt
    assert receipt.read_bytes() == original and len(state["calls"]) == 1


def test_local_closeout_uses_original_authorization_window(case, monkeypatch):
    t, state = case
    approval = t.approval()
    t.update_manifest(extra=t.approval_files)
    pack = t.pack()
    with monkeypatch.context() as patch:
        patch.setattr(dispatch, "stage_receipt", mock.Mock(side_effect=OSError("injected write failure")))
        run, result = t.invoke(pack, extra=("--task-approval", approval))
    assert run.returncode == 2 and result["stage"] == "append", run.stdout
    monkeypatch.setattr(dispatch.review_ledger, "_pid_started_at", lambda pid: None)
    real_clock = dt.datetime

    class ExpiredClock(real_clock):
        @classmethod
        def now(cls, tz=None):
            return real_clock.now(tz) + dt.timedelta(hours=2)

    monkeypatch.setattr(dt, "datetime", ExpiredClock)
    run, result = t.invoke(pack, extra=("--task-approval", approval, "--finish-review"))
    assert run.returncode == 0 and result["closeout_complete"], run.stdout
    assert len(state["calls"]) == 1


def test_local_closeout_preserves_historical_http_route(case, monkeypatch):
    t, state = case
    pack = t.pack()
    url = "http://offline.invalid/v1/responses"
    state["recipient"] = url
    route = dispatch.responses_route
    link = os.link

    def legacy_route(args, model):
        approved = route(SimpleNamespace(**{**vars(args), "responses_url": url.replace("http:", "https:")}), model)
        return dict(approved, url=url)

    def fail_publication(source, destination):
        if str(destination).endswith(".review.json"):
            raise OSError("injected receipt publication failure")
        return link(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(dispatch, "responses_route", legacy_route)
        patch.setattr(os, "link", fail_publication)
        run, failed = t.invoke(pack, extra=("--responses-url", url))
    assert run.returncode == 2 and failed["pending_receipt"], run.stdout
    monkeypatch.setattr(dispatch.review_ledger, "_pid_started_at", lambda pid: None)
    run, closed = t.invoke(pack, extra=("--responses-url", url, "--finish-review"))
    assert run.returncode == 0 and closed["closeout_complete"] and closed["local_only"], run.stdout
    receipt = json.loads(Path(closed["receipt"]).read_bytes())
    assert receipt["binding"]["route"]["url"] == url
    assert len(state["calls"]) == 1


def test_saved_verdict_remains_usable_after_send_authorization_expires(case, monkeypatch):
    t, state = case
    approval = t.approval()
    t.update_manifest(extra=t.approval_files)
    options = ("--task-approval", approval)
    pack = t.pack()
    run, first = t.invoke(pack, extra=options)
    assert run.returncode == 0, run.stdout
    receipt_path = Path(first["receipt"])
    original_receipt = receipt_path.read_bytes()
    clock = dt.datetime

    class ExpiredClock(clock):
        @classmethod
        def now(cls, tz=None):
            return clock.now(tz) + dt.timedelta(hours=2)

    monkeypatch.setattr(dt, "datetime", ExpiredClock)
    run, reused = t.invoke(pack, extra=options)
    assert run.returncode == 0 and reused["reused"] and reused["gate_passed"], run.stdout
    run, local = t.inspect(pack, receipt_path, extra=options)
    assert run.returncode == 0 and local["receipt_current"], run.stdout
    assert local["authorization"]["state"] == "expired"
    assert local["next_action"] == "use_current_binding_with_existing_authorization"
    assert next(row for row in local["requirements"]
                if row["condition"] == "task_authorization")["affected_actions"] == ["send"]
    run, refused = t.invoke(t.pack("new.md", "Requires a new request."), extra=options)
    assert run.returncode == 2 and "task time budget" in refused["error"], run.stdout
    assert receipt_path.read_bytes() == original_receipt
    assert len(state["calls"]) == 1


def test_response_after_authorization_deadline_retains_timely_send(case, monkeypatch):
    t, state = case
    approval = t.approval()
    t.update_manifest(extra=t.approval_files)
    deadline = dt.datetime.fromisoformat(json.loads(approval.read_bytes())["deadline"])
    clock = dt.datetime

    class ExpiredClock(clock):
        @classmethod
        def now(cls, tz=None):
            return (deadline + dt.timedelta(seconds=1)).astimezone(tz)

    state["on_return"] = lambda: monkeypatch.setattr(dt, "datetime", ExpiredClock)
    run, result = t.invoke(t.pack(), extra=("--task-approval", approval))
    assert run.returncode == 0 and result["gate_passed"], run.stdout
    receipt = json.loads(Path(result["receipt"]).read_bytes())
    assert clock.fromisoformat(receipt["sent_at"]) < deadline < clock.fromisoformat(receipt["created_at"])
    assert len(state["calls"]) == 1


def test_ordinary_send_scans_once_at_claim(case, monkeypatch):
    t, state = case
    roots = []
    scan = dispatch.review_ledger.scan_project

    def counted(root, *args, **kwargs):
        roots.append(Path(root).resolve())
        return scan(root, *args, **kwargs)

    monkeypatch.setattr(dispatch.review_ledger, "scan_project", counted)
    run, _ = t.invoke(t.pack())
    assert run.returncode == 0 and len(state["calls"]) == 1
    assert roots == [t.project.resolve()]


def test_dry_run_never_reuses_a_formal_pass(case):
    t, state = case
    receipt = t.first_pass()
    pack = Path(json.loads(receipt.read_bytes())["pack"]["path"])
    run, result = t.invoke(pack, extra=("--dry-run",))
    assert run.returncode == 0, run.stdout
    assert result["dry_run"] and not result["gate_passed"]
    assert len(state["calls"]) == 1


def test_current_input_is_rechecked_after_ledger_claim(case, monkeypatch):
    t, state = case
    claim_send = dispatch.review_ledger.claim_send

    def claim_then_change(*args, **kwargs):
        result = claim_send(*args, **kwargs)
        if result["claimed"]:
            t.source.write_text("threshold = 0.123\n", encoding="utf-8")
        return result

    monkeypatch.setattr(dispatch.review_ledger, "claim_send", claim_then_change)
    run, result = t.invoke(t.pack())
    assert run.returncode == 2, run.stdout
    assert not result["gate_passed"]
    assert not state["calls"]


def test_ledger_failure_does_not_publish_a_pass_and_can_be_reconciled(case, monkeypatch):
    t, state = case
    pack = t.pack()
    append = dispatch.review_ledger.append_entries

    def fail_receipt(home, rows):
        if any(row["kind"] == "receipt" for row in rows):
            raise OSError("injected receipt registration failure")
        return append(home, rows)

    with monkeypatch.context() as patch:
        patch.setattr(dispatch.review_ledger, "append_entries", fail_receipt)
        run, result = t.invoke(pack)
    assert run.returncode == 2 and not result["gate_passed"], run.stdout
    run, result = t.invoke(pack)
    assert run.returncode == 0 and result["gate_passed"], run.stdout
    assert len(state["calls"]) == 1


@pytest.mark.parametrize("partial", [False, True])
def test_local_closeout_publishes_pending_receipt_without_resend(case, monkeypatch, partial):
    t, state = case
    pack = t.pack()
    original_size = len(pack.read_bytes())
    original_link = os.link

    def fail_receipt(source, destination):
        if str(destination).endswith(".review.json"):
            raise OSError("injected publication failure")
        return original_link(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", fail_receipt)
        run, result = t.invoke(pack)
    assert run.returncode == 2 and result["pending_receipt"], run.stdout
    if partial:
        pack.write_bytes(pack.read_bytes()[:original_size + 8])
    local = inspect_new_process(t, pack)
    assert local["send_state"]["local_closeout_available"]
    assert local["send_state"]["current_inputs_match"]
    monkeypatch.setattr(dispatch.review_ledger, "_pid_started_at", lambda pid: None)
    for _ in range(2):
        run, result = t.invoke(pack, extra=("--finish-review",))
        assert run.returncode == 0 and result["closeout_complete"], run.stdout
        assert not result["gate_passed"]
    assert len(state["calls"]) == 1
    assert not list(t.directory.glob(".review-send-*.lock"))


def test_local_closeout_rejects_a_rewritten_pending_report(case, monkeypatch):
    t, state = case
    pack = t.pack()
    original_link = os.link

    def stop_publish(source, destination):
        if str(destination).endswith(".review.json"):
            raise OSError("injected publication failure")
        return original_link(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", stop_publish)
        run, result = t.invoke(pack)
    assert run.returncode == 2 and result["pending_receipt"], run.stdout
    pending = Path(result["pending_receipt"])
    record = json.loads(pending.read_bytes())
    record["report"]["summary"] = "Not the saved response."
    pending.write_bytes(json.dumps(record).encode())
    monkeypatch.setattr(dispatch.review_ledger, "_pid_started_at", lambda pid: None)
    run, blocked = t.invoke(pack, extra=("--finish-review",))
    assert run.returncode == 2 and "differs from the original request" in blocked["error"], run.stdout
    assert not pack.with_suffix(".md.review.json").exists()
    assert len(list(t.directory.glob(".review-send-*.lock"))) == 1 and len(state["calls"]) == 1


def test_release_provenance_drift_does_not_invalidate_receipt(case, monkeypatch):
    t, state = case
    pack = t.pack()
    run, first = t.invoke(pack)
    assert run.returncode == 0, run.stdout
    receipt = Path(first["receipt"])
    frozen = receipt.read_bytes()
    rules_binding = dispatch.rules_binding

    def changed_table(reference):
        return {**rules_binding(reference), "compatibility_manifest_sha256": "a" * 64}

    monkeypatch.setattr(dispatch, "rules_binding", changed_table)
    run, replayed = t.invoke(pack)
    assert run.returncode == 0 and replayed["reused"], run.stdout
    assert receipt.read_bytes() == frozen and len(state["calls"]) == 1


def test_dry_run_cannot_resolve_a_pending_intent(case):
    t, state = case
    pack = t.pack()
    state["raw"] = '{"status":"in_progress","output_text":"partial"}'
    _, first = t.invoke(pack)
    assert first["attempt_receipts"]
    ledger = dispatch.review_ledger
    path = Path(ledger.ledger_path())
    before = path.read_bytes()
    target = next(row for row in ledger.read_entries() if row["kind"] == "send_intent")
    run, result = t.invoke(pack, extra=("--dry-run", "--resolve-ledger", target["entry_id"],
                                       "--ledger-note", "must not write"))
    assert run.returncode == 2 and not result["gate_passed"], run.stdout
    assert path.read_bytes() == before


def test_passed_material_cannot_use_ordinary_remediation(case):
    t, state = case
    previous = t.first_pass()
    t.source.write_text("changed evidence\n", encoding="utf-8")
    t.update_manifest()
    run, result = t.invoke(t.pack("changed.md"), previous)
    assert run.returncode == 2 and not result["gate_passed"], run.stdout
    assert "--version-review" in result["error"]
    assert len(state["calls"]) == 1


def test_missing_terminal_response_prevents_reuse(case):
    t, state = case
    receipt = t.first_pass()
    data = json.loads(receipt.read_bytes())
    Path(data["terminal_response"]["path"]).unlink()
    run, result = t.invoke(data["pack"]["path"])
    assert run.returncode == 2 and not result["gate_passed"], run.stdout
    assert len(state["calls"]) == 1


def test_reuse_rechecks_input_after_history_scan(case, monkeypatch):
    t, state = case
    receipt = t.first_pass()
    pack = json.loads(receipt.read_bytes())["pack"]["path"]
    preflight = dispatch.review_ledger.preflight

    def scan_then_change(*args, **kwargs):
        summary = preflight(*args, **kwargs)
        t.source.write_text("changed during history scan\n", encoding="utf-8")
        return summary

    monkeypatch.setattr(dispatch.review_ledger, "preflight", scan_then_change)
    run, result = t.invoke(pack)
    assert run.returncode == 2 and not result["gate_passed"], run.stdout
    assert len(state["calls"]) == 1


def test_same_package_remains_reserved_for_the_first_object(case, monkeypatch):
    t, state = case
    pack = t.pack("reserved-body.md")
    manifest = json.loads(t.manifest.read_bytes())
    manifest["review_id"] = "reserved-object"
    t.manifest.write_text(json.dumps(manifest), encoding="utf-8")

    def fail_publication(source, destination):
        if str(destination).endswith(".review.json"):
            raise OSError("injected publication failure")
        return original_link(source, destination)

    original_link = os.link
    monkeypatch.setattr(os, "link", fail_publication)
    original = pack.read_bytes()
    run, _ = t.invoke(pack)
    assert run.returncode == 2
    pack.write_bytes(original)
    manifest["review_id"] = "different-object"
    t.manifest.write_text(json.dumps(manifest), encoding="utf-8")
    run, result = t.invoke(pack)
    assert run.returncode == 2 and not result["gate_passed"], run.stdout
    assert len(state["calls"]) == 1


def test_project_copy_cannot_switch_to_another_ledger(case, tmp_path):
    t, state = case
    marker = t.project / ".review-project.json"
    marker.write_text('{"project_id":"shared/sample"}', encoding="utf-8")
    t.first_pass()
    other = tmp_path / "project-992-copy"
    directory = other / "01-\u8d44\u6599" / "reviews"
    directory.mkdir(parents=True)
    (other / marker.name).write_bytes(marker.read_bytes())
    source = directory / t.source.name
    source.write_bytes(t.source.read_bytes())
    manifest = directory / "inputs.json"
    manifest.write_text(json.dumps({"review_id": t.review_id, "files": [
        {"path": str(source), "sha256": versions.digest(source)}]}), encoding="utf-8")
    pack = directory / "competing.md"
    pack.write_text("Competing package.", encoding="utf-8")
    command = [sys.executable, "-B", str(closure.SCRIPT), "--pack", str(pack), "--point", "1",
               "--inputs", str(manifest), "--ledger-dir", str(tmp_path / "different-ledger"),
               "--port", "1", "--model", "fixture-review-model"]
    run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=15)
    result = json.loads(run.stdout)
    assert run.returncode == 2 and result["stage"] == "review_scope", run.stdout
    assert "authoritative review ledger" in result["error"]
    assert len(state["calls"]) == 1


def test_preparing_the_same_package_path_preserves_the_first_bytes(tmp_path):
    output = tmp_path / "pack.md"
    first = tmp_path / "first.md"
    second = tmp_path / "second.md"
    first.write_bytes(b"first reviewer input\n")
    second.write_bytes(b"second reviewer input\n")
    command = [sys.executable, "-B", str(closure.ROOT / "scripts" / "review_evidence.py")]
    processes = [subprocess.Popen([*command, "--prepare-pack", str(draft), "--output", str(output)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for draft in (first, second)]
    for process in processes:
        process.communicate(timeout=15)
    codes = [process.returncode for process in processes]
    assert sorted(codes) == [0, 2]
    assert output.read_bytes() == (first, second)[codes.index(0)].read_bytes()


def test_foreign_object_is_explained_before_following_old_verdict(case):
    t, state = case
    receipt = t.first_pass()
    pack = Path(json.loads(receipt.read_bytes())["pack"]["path"])
    manifest = json.loads(t.manifest.read_bytes())
    manifest["review_id"] = "different-object"
    t.manifest.write_text(json.dumps(manifest), encoding="utf-8")
    run, local = t.inspect(pack, receipt)
    assert run.returncode == 2
    assert local["receipt_current"] is False
    assert local["next_action"] == "select_matching_receipt"
    assert "receipt_identity" in local["blocked_conditions"]
    assert "review_id" in local["receipt"]["identity_mismatches"]
    assert len(state["calls"]) == 1


def test_unchanged_v2_receipt_is_current_and_has_its_original_action(case):
    t, state = case
    previous = t.first_pass()
    options = t.version_materials(previous)
    state["report"] = closure.report("待整改", blocker=True)
    pack = t.pack("version2.md")
    run, result = t.invoke(pack, previous, extra=options)
    assert run.returncode == 3, run.stdout
    run, local = t.inspect(pack, result["receipt"])
    assert run.returncode == 0, run.stdout
    assert local["receipt_current"] is True
    assert local["receipt"]["revision"] == 2
    assert result["disposition"] == "task_revise"
    assert local["next_action"] == result["next_action"] == "repair_verify_progress_then_continue_within_task_budget"
    assert len(state["calls"]) == 2


def test_draft_directory_is_a_preparation_condition_not_missing_evidence(case):
    t, state = case
    draft = t.project / "draft.md"
    draft.write_text("Working material.", encoding="utf-8")
    _, local = t.inspect(draft)
    assert local["next_action"] == "prepare_review_in_authoritative_directory"
    assert local["files"]["state"] == "unchanged"
    assert "evidence" not in local["blocked_conditions"]
    requirement = next(r for r in local["requirements"] if r["condition"] == "review_directory")
    assert dispatch.review_ledger.norm_path(str(t.directory)) == requirement["canonical"]
    assert state["calls"] == []


def version_window(t, seconds):
    previous = t.first_pass()
    options = t.version_materials(previous)
    moment = dt.datetime.now(dt.timezone.utc)
    approval = json.loads(t.version_approval.read_bytes())
    approval["deadline"] = (moment + dt.timedelta(seconds=seconds)).isoformat()
    t.version_approval.write_text(json.dumps(approval), encoding="utf-8")
    manifest = json.loads(t.manifest.read_bytes())
    for row in manifest["files"]:
        if Path(row["path"]) == t.version_approval:
            row["sha256"] = versions.digest(t.version_approval)
    t.manifest.write_text(json.dumps(manifest), encoding="utf-8")
    return previous, options, moment


def test_explicit_short_timeout_reaches_atomic_version_claim(case):
    t, state = case
    previous, options, _ = version_window(t, 180)
    pack = t.pack("short-window.md")
    state["calls"].clear()
    run, _ = t.invoke(pack, previous, extra=(*options, "--dry-run"))
    assert run.returncode == 0, run.stdout
    assert state["calls"] == []
    run, result = t.invoke(pack, previous, extra=options)
    assert run.returncode == 0, run.stdout
    assert result["review_completed"] is True
    assert state["calls"] == [5]
    rows = dispatch.review_ledger.read_entries(os.environ["RESEARCH_SESSION_LEDGER_DIR"])
    assert len([row for row in rows if row["kind"] == "send_intent" and row.get("revision") == 2]) == 1


@pytest.mark.parametrize("seconds", [-1, 3])
def test_expired_or_insufficient_version_window_never_sends(case, seconds):
    t, state = case
    previous, options, _ = version_window(t, seconds)
    state["calls"].clear()
    run, result = t.invoke(t.pack("invalid-window.md"), previous, extra=options)
    assert run.returncode == 2
    assert "window" in result["error"]
    assert state["calls"] == []


def test_version_window_is_rechecked_at_claim_after_preflight(case, monkeypatch):
    t, state = case
    previous, options, moment = version_window(t, 180)
    pack = t.pack("expires-before-claim.md")
    state["calls"].clear()
    run, _ = t.invoke(pack, previous, extra=(*options, "--dry-run"))
    assert run.returncode == 0, run.stdout
    original_claim = dispatch.review_ledger.claim_send

    class ExpiredClock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return (moment + dt.timedelta(seconds=181)).astimezone(tz)

    def late_claim(*args, **kwargs):
        with mock.patch.object(review_version.dt, "datetime", ExpiredClock):
            return original_claim(*args, **kwargs)

    monkeypatch.setattr(dispatch.review_ledger, "claim_send", late_claim)
    run, result = t.invoke(pack, previous, extra=options)
    assert run.returncode == 2
    assert result["stage"] == "ledger"
    assert "window" in result["error"]
    assert state["calls"] == []


def test_read_only_binding_is_independent_of_proposed_send_timeout(case):
    t, state = case
    approval = t.approval(deadline=(dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=300)).isoformat())
    t.update_manifest(extra=t.approval_files)
    pack = t.pack()
    results = []
    for timeout in (5, 1200):
        run, local = t.inspect(pack, extra=("--task-approval", approval, "--timeout", str(timeout)))
        assert run.returncode == 0, run.stdout
        assert local["authorization"]["state"] == "valid"
        results.append(local)
    assert results[0]["binding"] == results[1]["binding"]
    assert state["calls"] == []


def inspect_new_process(t, pack):
    run = subprocess.run([
        sys.executable, "-B", str(closure.ROOT / "scripts/review_preflight.py"),
        "--pack", str(pack), "--point", "1", "--inputs", str(t.manifest),
        "--model", "fixture-review-model",
    ], capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert run.stdout.startswith("{"), run.stderr
    return json.loads(run.stdout)


@pytest.mark.parametrize("changed", ["source", "pack"])
def test_completed_reply_survives_input_drift_and_new_process(case, changed):
    t, state = case
    pack = t.pack()
    original_source = versions.digest(t.source)
    original_pack = versions.digest(pack)
    target = t.source if changed == "source" else pack
    state["on_return"] = lambda: target.write_text("Legitimate concurrent edit.\n", encoding="utf-8")
    run, result = t.invoke(pack)
    assert run.returncode == 2
    assert result["stage"] == "verify_binding"
    assert result.get("response_received") is True
    terminal = Path(result["terminal_response"])
    record = json.loads(terminal.read_bytes())
    assert json.loads(record["response_body"]["text"])["output_text"] == json.dumps(state["report"])
    assert record["response_sha256"] and record["response_bytes"] > 0
    assert record["upstream"] == {"response_id": "resp-offline", "response_status": "completed"}
    assert record["binding"]["pack_sha256"] == original_pack
    assert record["binding"]["files"][0]["sha256"] == original_source
    assert record["gate_passed"] is False
    assert record["intent_id"] and record["guard_id"]
    assert not list(t.directory.glob("*.review.json"))
    locks = list(t.directory.glob(".review-send-*.lock"))
    assert len(locks) == 1
    before = {str(path): path.read_bytes() for path in (terminal, locks[0], target)}
    for _ in range(2):
        local = inspect_new_process(t, pack)
        assert local["send_state"]["state"] == "received_unreconciled"
        assert local["send_state"]["current_inputs_match"] is False
        assert local["send_state"]["changed_inputs"]
        content = local["send_state"]["response_content"]
        assert content["state"] == "available"
        assert content["path"] == str(terminal)
        assert content["json_pointer"] == "/response_body/text"
        saved = json.loads(Path(content["path"]).read_bytes())["response_body"]["text"]
        assert json.loads(saved)["output_text"] == json.dumps(state["report"])
        assert hashlib.sha256(saved.encode("utf-8")).hexdigest() == content["sha256"]
        assert local["next_action"] == "reconcile_received_response_no_automatic_resubmit"
        assert local["gate_passed"] is False
        retry, refused = t.invoke(pack)
        assert retry.returncode == 2 and refused["stage"] == "send_guard"
        assert refused["send_state"]["state"] == "received_unreconciled"
    assert {str(path): path.read_bytes() for path in (terminal, locks[0], target)} == before
    assert state["calls"] == [1200]


def test_ordinary_success_keeps_receipt_and_terminal_record_separate(case):
    t, state = case
    run, result = t.invoke(t.pack())
    assert run.returncode == 0, run.stdout
    receipt = json.loads(Path(result["receipt"]).read_bytes())
    terminal = json.loads(Path(receipt["terminal_response"]["path"]).read_bytes())
    assert receipt["terminal_response"]["sha256"] == versions.digest(
        Path(receipt["terminal_response"]["path"]))
    assert terminal["response_received"] is True and terminal["gate_passed"] is False
    assert result["review_completed"] is True and result["gate_passed"] is True
    assert not list(t.directory.glob(".review-send-*.lock"))
    assert len(state["calls"]) == 1


def test_incomplete_response_remains_unknown_and_cannot_resend(case, monkeypatch):
    t, state = case
    pack = t.pack()

    def incomplete(*args):
        state["calls"].append(1)
        return 200, json.dumps({"id": "resp-in-progress", "status": "in_progress",
                                "output_text": "unfinished text"})

    monkeypatch.setattr(dispatch, "responses_post", incomplete)
    run, result = t.invoke(pack)
    assert run.returncode == 2 and result["gate_passed"] is False
    assert not list(t.directory.glob("*.response-*.json"))
    local = inspect_new_process(t, pack)
    assert local["send_state"]["state"] == "unknown"
    assert local["next_action"] == "reconcile_unknown_send_no_automatic_resubmit"
    retry, _ = t.invoke(pack)
    assert retry.returncode == 2
    assert len(state["calls"]) == 1


def test_terminal_record_write_failure_preserves_unknown_guard(case, monkeypatch):
    t, state = case
    pack = t.pack()
    original_link = os.link

    def denied(source, destination, *args, **kwargs):
        if ".response-" in str(destination):
            raise OSError("synthetic terminal storage failure")
        return original_link(source, destination, *args, **kwargs)

    monkeypatch.setattr(dispatch.os, "link", denied)
    run, result = t.invoke(pack)
    assert run.returncode == 2
    assert result["stage"] == "response_evidence"
    assert result["response_received"] is True
    assert result["response_saved"] is False
    assert "synthetic terminal storage failure" in result["error"]
    assert len(list(t.directory.glob(".review-send-*.lock"))) == 1
    assert not list(t.directory.glob("*.review.json"))
    assert not list(t.directory.glob("*.response-*.json"))
    assert not list(t.directory.glob("*.pending"))
    for _ in range(2):
        local = inspect_new_process(t, pack)
        assert local["send_state"]["state"] == "unknown"
        retry, _ = t.invoke(pack)
        assert retry.returncode == 2
    assert len(state["calls"]) == 1


@pytest.mark.parametrize("stream", [False, True])
def test_terminal_record_retains_answer_with_only_credentials_redacted(case, monkeypatch, stream):
    t, state = case
    pack = t.pack()
    credential = "opaque-fixture-secret-173"
    bearer_fixture = "bearer-fixture-secret"
    state["credential"] = credential
    monkeypatch.setattr(dispatch, "provider_api_key", lambda route: credential)
    state["report"]["summary"] = (
        "Independent answer prefix. Bearer " + bearer_fixture + "; "
        "sk-fixture-secret-174; " + credential + "; independent answer suffix.")
    # Encoded echo exercises decoded JSON strings, not just raw.replace(token).
    state["raw"] = json.dumps({
        "id": "resp-offline", "status": "completed",
        "output_text": json.dumps(state["report"]),
        "credential_echo": credential,
    }).replace("opaque", "\\u006fpaque")
    if stream:
        state["raw"] = 'event: response.completed\r\ndata: ' + json.dumps({
            "type": "response.completed", "response": json.loads(state["raw"])}) + '\r\n\r\n'
    state["on_return"] = lambda: t.source.write_text("Edited input.", encoding="utf-8")
    _, result = t.invoke(pack)
    assert result.get("terminal_response"), result
    raw = Path(result["terminal_response"]).read_text(encoding="utf-8")
    record = json.loads(raw)
    saved = record["response_body"]["text"]
    if stream:
        assert saved.startswith("event: response.completed\r\n")
        assert saved.endswith("\r\n\r\n")
        envelope = json.loads(saved.split("data:", 1)[1].strip())["response"]
    else:
        envelope = json.loads(saved)
    summary = json.loads(envelope["output_text"])["summary"]
    for secret in (credential, bearer_fixture, "sk-fixture-secret-174"):
        assert secret not in raw and secret not in saved and secret not in summary
    assert summary.startswith("Independent answer prefix.")
    assert summary.endswith("independent answer suffix.")
    assert envelope["credential_echo"] == "[REDACTED]"
    assert record["response_sha256"] == hashlib.sha256(state["raw"].encode("utf-8")).hexdigest()
    assert record["response_bytes"] == len(state["raw"].encode("utf-8"))
    assert record["response_hash_scope"] == "transport_normalized_utf8"
    assert record["response_body"]["sha256"] == hashlib.sha256(saved.encode("utf-8")).hexdigest()
    assert record["response_body"]["bytes"] == len(saved.encode("utf-8"))
    assert record["response_body"]["sha256"] != record["response_sha256"]
    assert record["upstream"] == {"response_id": "resp-offline", "response_status": "completed"}
    assert inspect_new_process(t, pack)["send_state"]["response_content"]["state"] == "available"


@pytest.mark.parametrize("drift", [False, True])
def test_credentials_split_across_sse_deltas_are_redacted_on_disk(case, monkeypatch, drift):
    t, state = case
    pack = t.pack()
    credential = "opaque-fixture-credential"
    report = closure.report()
    report["summary"] = "Keep prefix. " + credential + "; Bearer fixture-bearer; sk-fixture-secret; keep suffix."
    answer = json.dumps(report)
    cuts = [0, *(answer.index(part) + len(part) for part in ("opaque", "Bearer ", "sk-fix")), len(answer)]
    deltas = [answer[start:end] for start, end in zip(cuts, cuts[1:])]
    events = [("response.output_text.delta", {"delta": delta}) for delta in deltas]
    events.append(("response.completed", {"response": {"id": "resp-offline", "status": "completed"}}))
    raw = "".join("event: " + kind + "\r\ndata:" + json.dumps({"type": kind, **fields}) + "\r\n\r\n"
                  for kind, fields in events)
    monkeypatch.setattr(dispatch, "provider_api_key", lambda route: credential)
    monkeypatch.setattr(dispatch, "responses_post", ORIGINAL_RESPONSES_POST)

    def transport(request, timeout, stream, **kwargs):
        state["calls"].append(timeout)
        if drift:
            t.source.write_text("Edited while waiting.", encoding="utf-8")
        return 200, raw

    monkeypatch.setattr(dispatch, "_request_with_deadline", transport)
    run, result = t.invoke(pack)
    if drift:
        assert run.returncode == 2 and result["stage"] == "verify_binding"
        assert not list(t.directory.glob("*.review.json"))
        local = inspect_new_process(t, pack)
        content = local["send_state"]["response_content"]
        assert content["state"] == "available" and content["json_pointer"] == "/response_body/text"
        assert local["gate_passed"] is False
        path = Path(content["path"])
        t.invoke(pack)
        assert len(list(t.directory.glob(".review-send-*.lock"))) == 1
    else:
        assert run.returncode == 0, result
        receipt_path = Path(result["receipt"])
        receipt = json.loads(receipt_path.read_bytes())
        path = Path(receipt["terminal_response"]["path"])
        for persisted in (receipt_path, pack):
            data = persisted.read_text(encoding="utf-8")
            assert not any(secret in data for secret in (credential, "fixture-bearer", "sk-fixture-secret"))
    record = json.loads(path.read_bytes())
    saved = record["response_body"]["text"]
    frames = [json.loads(line[5:]) for line in saved.splitlines() if line.startswith("data:")]
    assert [frame["type"] for frame in frames] == [kind for kind, _ in events]
    restored = json.loads("".join(frame["delta"] for frame in frames[:-1]))
    assert restored["summary"] == "Keep prefix. [REDACTED]; [REDACTED]; [REDACTED]; keep suffix."
    assert all(value is False for value in (record["gate_passed"], record["review_completed"],
                                            record["review_counted"]))
    assert len(state["calls"]) == 1


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("changed", [False, True])
def test_complete_malformed_report_is_retained_without_approval(case, stream, changed):
    t, state = case
    pack = t.pack()
    answer = "Complete answer with an invalid report contract; keep this final sentence."
    envelope = {"id": "resp-offline", "status": "completed", "output_text": answer}
    state["raw"] = (
        'event: response.completed\ndata: ' + json.dumps({
            "type": "response.completed", "response": envelope}) + '\n\n'
        if stream else json.dumps(envelope))
    if changed:
        state["on_return"] = lambda: t.source.write_text("Edited input.", encoding="utf-8")
    run, result = t.invoke(pack)
    assert run.returncode == 2
    if changed:
        assert result["stage"] == "verify_binding"
        local = inspect_new_process(t, pack)
        content = local["send_state"]["response_content"]
        path = Path(content["path"])
        assert not list(t.directory.glob("*.review.json"))
        assert local["gate_passed"] is False
        assert len(list(t.directory.glob(".review-send-*.lock"))) == 1
    else:
        assert result["stage"] == "done"
        receipt = json.loads(Path(result["receipt"]).read_bytes())
        path = Path(receipt["terminal_response"]["path"])
        assert receipt["report"] is None
        assert result["gate_passed"] is False
        assert result["review_completed"] is False
        assert not list(t.directory.glob(".review-send-*.lock"))
    body = json.loads(path.read_bytes())["response_body"]
    assert body["text"] == state["raw"]
    assert answer in body["text"]
    assert len(state["calls"]) == 1


@pytest.mark.parametrize("corruption", ["text", "sha256", "bytes", "missing"])
def test_corrupt_saved_body_is_not_reported_as_available(case, corruption):
    t, state = case
    pack = t.pack()
    state["on_return"] = lambda: t.source.write_text("Edited input.", encoding="utf-8")
    _, result = t.invoke(pack)
    path = Path(result["terminal_response"])
    record = json.loads(path.read_bytes())
    if corruption == "missing":
        record.pop("response_body", None)
    else:
        body = record.setdefault("response_body", {})
        body[corruption] = {"text": "Tampered answer", "sha256": "0" * 64, "bytes": 1}[corruption]
    path.write_text(json.dumps(record), encoding="utf-8")
    local = inspect_new_process(t, pack)
    assert local["send_state"]["state"] == "unverifiable"
    assert local["send_state"].get("response_content", {}).get("state") != "available"
    assert local["gate_passed"] is False
    assert len(list(t.directory.glob(".review-send-*.lock"))) == 1
    assert len(state["calls"]) == 1


def test_legacy_metadata_record_reports_body_unavailable_without_rewriting(case):
    t, state = case
    pack = t.pack()
    state["on_return"] = lambda: t.source.write_text("Edited input.", encoding="utf-8")
    _, result = t.invoke(pack)
    path = Path(result["terminal_response"])
    record = json.loads(path.read_bytes())
    record["schema"] = "research-session/review-response/v1"
    record.pop("response_body", None)
    record.pop("response_hash_scope", None)
    path.write_text(json.dumps(record), encoding="utf-8")
    before = path.read_bytes()
    local = inspect_new_process(t, pack)
    assert local["send_state"]["state"] == "received_unreconciled"
    assert local["send_state"]["response_content"] == {
        "state": "unavailable", "reason": "legacy_metadata_only"}
    assert local["gate_passed"] is False
    assert path.read_bytes() == before
    assert len(state["calls"]) == 1


def test_terminal_record_from_another_guard_is_not_a_received_fact(case):
    t, state = case
    pack = t.pack()
    state["on_return"] = lambda: t.source.write_text("Edited input.", encoding="utf-8")
    _, result = t.invoke(pack)
    assert result.get("terminal_response"), result
    path = Path(result["terminal_response"])
    record = json.loads(path.read_bytes())
    record["guard_id"] = "another-guard"
    path.write_text(json.dumps(record), encoding="utf-8")
    local = inspect_new_process(t, pack)
    assert local["send_state"]["state"] == "unverifiable"
    assert local["gate_passed"] is False
    assert len(list(t.directory.glob(".review-send-*.lock"))) == 1
    assert len(state["calls"]) == 1


PRIOR_RULE_PAIRS = [
    ("ba7f490fc30e12d60e625d554a585125194f1e5f8c6fa92b081ebfaf2f16a67a",
     "6b9d3068241d561c973c39237728f23bd56e2f4e007485c882d497827ec5d561"),
    ("d3a96d9cf9ca398ea7b59e6680fb9cf5d4a409f09355352e0377a5dce2dc897b",
     "5c28defad30d90f7adee22174001989429938dfdafa632aa742f3554aa0ffcb9"),
    ("0443e518101546377130109ad07256f379ca46b173be8963dd1f239e077adc3a",
     "aeb36f3f8df9f674887b8ff0e8033a2a056864892272d772225591e41d2c89f4"),
    ("7c1a5ff3adcf2cbc49e1c4d79eb7a8d0f7cb259f7b82e0faea5e95e608ac366b",
     "5ce9f6450fe47490c55267c4aaa73b02e6d9d297f7e45630c596d1b0761ab462"),
]


@pytest.mark.parametrize("rules_hash,manifest_hash", PRIOR_RULE_PAIRS)
def test_prior_rule_pair_preserves_bounded_read_only_continuation(case, rules_hash, manifest_hash):
    t, state = case
    state["report"] = closure.report("待整改", blocker=True)
    run, first = t.invoke(t.pack())
    assert run.returncode == 3, run.stdout
    t.remediation("0.1")
    state["report"]["closed_findings"] = [
        {"id": "B1", "status": "未解决", "evidence": "The same counterexample remains."}]
    pack = t.pack("second.md", "First attempted correction.")
    run, second = t.invoke(pack, first["receipt"])
    assert run.returncode == 3, run.stdout
    path = Path(second["receipt"])
    record = json.loads(path.read_bytes())
    record.pop("terminal_response", None)
    record["context"].pop("review_policy", None)
    record["binding"]["rules_sha256"] = rules_hash
    record["binding"]["compatibility_manifest_sha256"] = manifest_hash
    path.write_text(json.dumps(record), encoding="utf-8")
    before = path.read_bytes()
    run, local = t.inspect(pack, path)
    assert run.returncode == 2
    assert local["rules"]["state"] == "compatible"
    assert local["receipt_current"] is False
    assert local["compatible_for_continuation"] is True
    assert local["next_action"] == "stop_dependent_steps_record_disagreement_no_third_round"
    assert "user_decision" in local["blocked_conditions"]
    assert local["gate_passed"] is False
    assert path.read_bytes() == before
    assert len(state["calls"]) == 2


@pytest.mark.skipif(os.name != "nt", reason="Windows legacy path length")
@pytest.mark.parametrize("changed", [False, True])
def test_long_package_name_does_not_break_terminal_evidence(case, changed):
    t, state = case
    pack = t.pack("p" * 130 + ".md")
    if changed:
        state["on_return"] = lambda: t.source.write_text("Edited input.", encoding="utf-8")
    run, result = t.invoke(pack)
    assert run.returncode == (2 if changed else 0), run.stdout
    terminal_path = (result["terminal_response"] if changed else
                     json.loads(Path(result["receipt"]).read_bytes())["terminal_response"]["path"])
    assert len(str(pack) + ".response-" + "a" * 64 + ".json") > 260
    assert len(Path(terminal_path).name) <= 255
    assert json.loads(Path(dispatch.review_ledger._long_path(terminal_path)).read_bytes())["response_received"]
    if changed:
        assert inspect_new_process(t, pack)["send_state"]["state"] == "received_unreconciled"
    assert len(state["calls"]) == 1


@pytest.mark.parametrize("action", ["remediation", "version_review"])
@pytest.mark.parametrize("rules_hash,manifest_hash", PRIOR_RULE_PAIRS)
def test_prior_transition_preserves_adverse_verdict_and_request_count(case, action, rules_hash, manifest_hash):
    t, state = case
    if action == "remediation":
        state["report"] = closure.report("待整改", blocker=True)
        _, first = t.invoke(t.pack())
        previous = Path(first["receipt"])
    else:
        previous = t.first_pass()
    baseline = json.loads(previous.read_bytes())
    baseline.pop("terminal_response", None)
    baseline["context"].pop("review_policy", None)
    baseline["binding"]["rules_sha256"] = rules_hash
    baseline["binding"]["compatibility_manifest_sha256"] = manifest_hash
    previous.write_text(json.dumps(baseline), encoding="utf-8")
    before = previous.read_bytes()
    t.register_fixture_as_historical()
    state["report"] = closure.report("待整改", blocker=True)
    if action == "remediation":
        t.remediation("0.1")
        state["report"]["closed_findings"] = [
            {"id": "B1", "status": "未解决", "evidence": "The same counterexample remains."}]
        options = ()
    else:
        options = t.version_materials(previous)
    run, result = t.invoke(t.pack("changed.md", "Changed current material."), previous, extra=options)
    assert run.returncode == 3, run.stdout
    assert result["gate_passed"] is False
    assert result["decision"] == "待整改"
    assert result["disposition"] == "task_revise"
    assert previous.read_bytes() == before
    assert len(state["calls"]) == 2


def test_terminal_artifact_keeps_a_valid_filename_for_long_package_names(tmp_path):
    pack = tmp_path / ("p" * 250 + ".md")
    record = Path(dispatch.review_continuity.response_record_path(pack, "a" * 32))
    assert record.parent == pack.parent
    assert len(record.name) <= 255


def test_consumer_binding_accepts_path_aliases_and_rejects_identical_copies(tmp_path):
    source = tmp_path / "consumer.py"
    source.write_text("raise SystemExit(0)\n", encoding="utf-8")
    verification = tmp_path / "verification.json"
    review_evidence.run_verification(
        verification, [sys.executable, "-B", str(source)], [str(source)], str(tmp_path))

    def inspected(name, evidence_path):
        record = tmp_path / name
        log = Path(json.loads(verification.read_bytes())["log"])
        record.write_text(json.dumps({
            "schema": "research-session/consumer-check/v1", "compatible": True,
            "basis": "verified_execution", "reason": "Synthetic consumer binding check.",
            "target": {"receipt_schema": "research-session/review/v2", "revision": 2, "round": 1},
            "verification": {"path": str(verification),
                             "sha256": hashlib.sha256(verification.read_bytes()).hexdigest()},
            "evidence": [{"path": str(row), "sha256": hashlib.sha256(Path(row).read_bytes()).hexdigest()}
                         for row in (evidence_path, log)],
        }), encoding="utf-8")
        return review_continuity.inspect_consumer(str(record))

    (tmp_path / "sub").mkdir()
    assert inspected("aliased.json", tmp_path / "sub" / ".." / "consumer.py")["state"] == "compatible"

    copy = tmp_path / "consumer-copy.py"
    copy.write_bytes(source.read_bytes())
    rejected = inspected("copy.json", copy)
    assert rejected["state"] != "compatible"
    assert "bound" in rejected["error"]
