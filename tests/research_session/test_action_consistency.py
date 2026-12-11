import hashlib
import json
from pathlib import Path

import pytest

from test_continuity_fixes import case as case, closure, dispatch, inspect_new_process
from test_local_preflight import fixture as fixture, invoke, write_receipt


@pytest.mark.parametrize(("kind", "changed", "disposition", "action", "local_exit"), [
    ("v1", False, "revise_once",
     "apply_bounded_reviewer_patch_verify_then_at_most_one_incremental_review", 0),
    ("candidate", False, "candidate_passed", "use_candidate_result_in_isolation_only", 0),
    ("candidate", True, "candidate_passed", "use_candidate_result_in_isolation_only", 2),
    ("fixture", False, "fixture_passed", "use_fixture_result_in_offline_run_only", 2),
])
@pytest.mark.parametrize("fixture", [True], indirect=True)
def test_preflight_and_dispatch_preserve_receipt_scope(fixture, kind, changed, disposition, action, local_exit):
    path = fixture["receipt"]
    receipt = json.loads(path.read_bytes())
    report = receipt["report"]
    inputs = json.loads(fixture["inputs"].read_bytes())
    for row in report["checklist"]:
        row.update(status="通过", reason="Bound inputs were checked.", finding_ids=[])
    report.update(decision="通过", summary="Synthetic review decision.")
    if kind == "v1":
        report["decision"] = "待整改"
        report["checklist"][0].update(status="存疑", finding_ids=["B1"])
        report["findings"] = [{
            "id": "B1", "kind": "blocking", "domain": "implementation",
            "location": "metrics.json", "evidence": "Incorrect count.",
            "impact": "Wrong metric.", "change": "Recompute count.", "acceptance": "Matches source.",
            "repair": {"status": "needs_context", "reason": "Review does not include the counting script."},
        }]
    elif kind == "candidate":
        receipt["binding"]["first_review"] = inputs["first_review"] = {
            "claims": ["The count matches the bound input."], "editable_reports": []}
        report["claim_checks"] = [report["checklist"][0].copy()]
    else:
        receipt["unattended"] = {"run_id": "offline", "action_id": "fixture", "round": 1}
    if changed:
        raw = b'{"metric":0.2}'
        fixture["source"].write_bytes(raw)
        inputs["files"][0]["sha256"] = hashlib.sha256(raw).hexdigest()
    fixture["inputs"].write_text(json.dumps(inputs), encoding="utf-8")
    write_receipt(path, receipt)

    local_code, local = invoke(fixture)
    formal, code = fixture["dispatch"].review_result(receipt, str(path))
    assert local["receipt"]["state"] == "valid", local["receipt"]
    assert (local_code, code) == (local_exit, 3 if kind == "v1" else 0)
    assert (formal["disposition"], formal["next_action"]) == (disposition, action)
    assert local["next_action"] == action
    assert local["receipt"]["continuation"]["disposition"] == disposition
    assert not local["gate_passed"] and not formal["gate_passed"]
    if changed:
        assert "current_review_binding" in local["blocked_conditions"]


def test_v2_remediation_is_not_demoted_to_historical_only(case):
    t, state = case
    previous = t.first_pass()
    options = t.version_materials(previous)
    state["report"] = closure.report("待整改", blocker=True)
    pack = t.pack("version2.md")
    run, formal = t.invoke(pack, previous, extra=options)
    preflight, local = t.inspect(pack, formal["receipt"])
    assert (run.returncode, preflight.returncode) == (3, 0)
    assert local["receipt"]["revision"] == 2 and local["receipt_current"]
    assert local["receipt"]["continuation"]["disposition"] == formal["disposition"] == "task_revise"
    assert local["next_action"] == formal["next_action"] == "repair_verify_progress_then_continue_within_task_budget"
    assert not local["gate_passed"] and not formal["gate_passed"]
    assert len(state["calls"]) == 2


def test_unknown_delivery_blocks_both_entries_without_a_retry(case):
    t, state = case
    state["raw"] = '{"status":"in_progress","output_text":"partial"}'
    pack = t.pack()
    first, _ = t.invoke(pack)
    local = inspect_new_process(t, pack)
    stopped, formal = t.invoke(pack)
    assert (first.returncode, stopped.returncode) == (2, 2)
    assert formal["stage"] == "send_guard"
    assert local["send_state"]["state"] == formal["send_state"]["state"] == "unknown"
    assert local["next_action"] == formal["send_state"]["next_action"] == (
        "reconcile_unknown_send_no_automatic_resubmit")
    assert "unreconciled_send" in local["blocked_conditions"]
    assert not local["gate_passed"] and not formal["gate_passed"]
    assert len(state["calls"]) == 1


def test_published_receipt_is_not_proof_of_ledger_registration(case, monkeypatch):
    t, state = case
    pack = t.pack()
    append = dispatch.review_ledger.append_entries

    def fail_registration(home, rows):
        if any(row["kind"] == "receipt" for row in rows):
            raise OSError("injected registration failure")
        return append(home, rows)

    with monkeypatch.context() as patch:
        patch.setattr(dispatch.review_ledger, "append_entries", fail_registration)
        run, formal = t.invoke(pack)
    assert run.returncode == 2 and formal["stage"] == "ledger"
    assert Path(formal["receipt"]).is_file() and formal["response_received"]
    assert formal["next_action"] == "reconcile_received_response_no_automatic_resubmit"
    preflight, local = t.inspect(pack, formal["receipt"])
    # Preflight can read the original verdict, but cannot see canonical ledger state.
    assert preflight.returncode == 0 and local["receipt_current"]
    assert local["receipt"]["decision"] == "通过" and "send_history" in local["unverified"]
    assert not local["gate_passed"] and not formal["gate_passed"]
    assert len(state["calls"]) == 1
