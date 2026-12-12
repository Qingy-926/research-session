"""Exercise the declared evidence and manifest pins through the formal review entry."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from test_review_point import client, closure, ledger, review_point, run_point
from test_authorization_send import approval, dispatch, pin, write_json
import review_evidence_context as context
import audit_dispatch
import review_task


def manifest(client, **fields):
    write_json(client.manifest, {**json.loads(client.manifest.read_bytes()), **fields})


def intents():
    return [row for row in ledger.read_entries() if row["kind"] == "send_intent"]


@pytest.mark.parametrize("schema", [context.SCHEMA, "research-session/adjudication/v1"])
def test_renaming_context_or_retired_sidecars_does_not_hide_the_declaration(schema):
    with pytest.raises(ValueError):
        context.check_declaration("notes.txt", json.dumps({"schema": schema}).encode("utf-16"), None)


def test_direct_dispatch_pins_manifest_and_resolves_progress_relative_to_it(tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"current")
    path = write_json(tmp_path / "inputs.json", {"review_id": "one", "files": [pin(source)],
        "verifications": ["check.json"], "remediation_progress": [
            {"finding_id": "B1", "path": source.name, "verification": "check.json"}]})
    args = SimpleNamespace(inputs=str(path))
    data = audit_dispatch.dispatch_inputs(args)
    progress = data["remediation_progress"][0]
    assert Path(progress["path"]) == source and progress["verification"] == data["verifications"][0]
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="输入清单已变化"):
        audit_dispatch.dispatch_inputs(args)


@pytest.mark.parametrize("defect", ["same-line", "missing-assertion", "artifact-first", "artifact-last", None])
def test_progress_checks_all_outputs_and_shared_logs_before_accepting_sources(tmp_path, defect):
    source = tmp_path / "source.txt"
    source.write_bytes(b"new evidence")
    check = tmp_path / "check.json"
    record = context.review_evidence.run_verification(check, [sys.executable, "-c", "print('one'); print('two')"],
                                                       [source], tmp_path)
    log = Path(record["log"])
    if defect in {"artifact-first", "artifact-last"}:
        record["artifacts"].append(pin(source))
    other = write_json(tmp_path / "other.json", record)
    progress = [{"finding_id": key, "path": str(source), "verification": str(path),
                 "assertion": key, "result": result}
                for key, path, result in [("B1", check, "one"), ("B2", other, "two")]]
    if defect == "artifact-first":
        progress.reverse()
    if defect == "same-line":
        progress[1]["result"] = "one"
    if defect == "missing-assertion":
        del progress[0]["assertion"], progress[0]["result"]
    previous = {"round": 1, "created_at": "2000-01-01T00:00:00Z", "binding": {"files": []},
                "report": {"decision": "待整改", "findings": [{"kind": "blocking", "id": k} for k in ("B1", "B2")]}}
    binding = {"files": [pin(p) for p in (source, check, other, log)], "verifications": [str(check), str(other)],
               "remediation_progress": progress}
    if defect:
        with pytest.raises(ValueError, match="log line|distinct assertion|changed controlled source"):
            review_task.validate_progress(binding, previous)
    else:
        assert review_task.validate_progress(binding, previous) == {"B1", "B2"}


def test_wrapper_rejects_a_different_approved_object(client):
    expected = client.review_id
    client.review_id = "other-object"
    client.update_manifest()
    event, _ = approval(client, "other-object-approval")
    client.review_id = expected
    code, result, _ = run_point(client, client.pack(), approval=event)
    assert code == 2 and "review_id" in result["error"]
    assert not result["request_started"] and not closure.Proxy.requests and not intents()


def test_wrapper_rejects_manifest_replacement_after_preflight(client, monkeypatch, capsys):
    event, _ = approval(client, "initial")
    pack = client.pack()
    run = review_point.run_script

    def replace_after_preflight(script, args, timeout):
        code, result = run(script, args, timeout)
        if "--dry-run" in args:
            assert code == 0, result
            manifest(client, review_subject=str(client.source))
        return code, result

    monkeypatch.setattr(review_point, "run_script", replace_after_preflight)
    code = review_point.main(["--reviews-dir", str(client.directory), "--point", "1",
                              "--review-id", client.review_id, "--pack", str(pack), "--inputs", str(client.manifest),
                              "--task-approval", str(event), "--port", str(client.server.server_port), "--timeout", "5"])
    result = json.loads(capsys.readouterr().out)
    assert code == 2 and "输入清单已变化" in result["error"]
    assert not result["request_started"] and not closure.Proxy.requests and not intents()


@pytest.mark.parametrize("defect", ["undeclared", "wrong-point", "array", "candidate", "outside-project", "omitted"])
def test_direct_dispatch_validates_context_without_wrapper_flags(client, tmp_path, defect):
    parent = tmp_path if defect == "outside-project" else client.directory
    path = parent / ("old.json" if defect == "candidate" else "sample" + context.SUFFIX)
    data = {"schema": context.SCHEMA, "review_id": client.review_id, "point": 1, "lineage": {}}
    if defect == "array":
        data = []
    if defect == "wrong-point":
        data["point"] = 2
    if defect == "candidate":
        data["schema"] = "research-session/adjudication/v1"
    write_json(path, data)
    event, _ = approval(client, "initial", include=[path])
    if defect == "omitted":
        files = json.loads(client.manifest.read_bytes())["files"]
        manifest(client, files=[row for row in files if row["path"] != str(path)])
    elif defect not in {"undeclared", "candidate"}:
        manifest(client, review_evidence_context=pin(path))
    code, result = dispatch(client, client.pack(), event)
    assert code == 2 and not result["request_started"], result
    assert not closure.Proxy.requests and not intents()


def predecessor(client):
    manifest(client, review_subject=str(client.source))
    event, _ = approval(client, "predecessor")
    client.adverse()
    code, result = dispatch(client, client.pack(), event)
    assert code == 3, result
    return Path(result["receipt"])


@pytest.mark.parametrize("defect", [None, "uncovered-finding", "stale-history", "fake-receipt"])
def test_lineage_checks_latest_formal_predecessor_at_atomic_claim(client, defect):
    old = predecessor(client)
    prior_id = client.review_id
    if defect == "stale-history":
        # Simulate an independently published, later entry at the same project and point.
        old_entry = next(row for row in ledger.read_entries() if row["kind"] == "receipt")
        candidate = {key: value for key, value in old_entry.items() if key not in {"entry_id", "created_at", "schema"}}
        ledger.append_entries(None, [dict(candidate, round=2)])
    if defect == "fake-receipt":
        old = write_json(client.directory / "fake.review.json", {"binding": {"review_id": prior_id, "point": 1}})
    client.review_id = "successor"
    client.source = client.project / "new-protocol.md"
    client.source.write_text("new population and threshold", encoding="utf-8")
    client.update_manifest()
    path = write_json(client.directory / ("successor" + context.SUFFIX), {
        "schema": context.SCHEMA, "review_id": client.review_id, "point": 1,
        "lineage": {"previous_review_id": prior_id, "previous_receipt": pin(old),
                    "design_change": "The new study uses a different population.",
                    "findings": {} if defect == "uncovered-finding" else {
                        "B1": {"status": "inherited", "basis": "Threshold verification still applies."}}},
    })
    event, _ = approval(client, "successor-approval", include=[path, old], task_id="successor-task")
    manifest(client, review_subject=str(client.source), review_evidence_context=pin(path))
    pack = client.pack("successor.md", "New population with a controlled threshold.")
    code, result = dispatch(client, pack, event)
    if defect:
        assert code == 2 and not result["request_started"] and len(intents()) == 1, result
        assert len(closure.Proxy.requests) == 1
    else:
        assert code == 3 and not result["gate_passed"] and len(intents()) == 2, result
        receipt = json.loads(Path(result["receipt"]).read_bytes())
        assert receipt["binding"]["review_evidence_context"] == pin(path)
        assert "predecessor_findings" in json.dumps(closure.Proxy.requests[-1])


@pytest.mark.parametrize("defect", [None, "wrong-finding", "unbound-evidence", "wrong-log"])
def test_expert_adjudication_and_progress_are_bound_evidence(client, defect):
    old = predecessor(client)
    extra = []
    verification = client.project / "remediation-check.json"
    client.source.write_text("threshold = 2\n", encoding="utf-8")
    record = review_point.review_evidence.run_verification(
        verification, [sys.executable, "-c", "from pathlib import Path; import sys; "
                       "assert Path(sys.argv[1]).read_text().strip() == 'threshold = 2'; "
                       "print('threshold assertion passed')", str(client.source)], [client.source], client.project)
    extra.extend([verification, Path(record["log"])])
    expert = client.project / "expert.md"
    expert.write_text("The evidence supports the amended threshold.", encoding="utf-8")
    path = write_json(client.directory / ("expert" + context.SUFFIX), {
        "schema": context.SCHEMA, "review_id": client.review_id, "point": 1,
        "adjudication": {"receipt": pin(old), "findings": ["B99" if defect == "wrong-finding" else "B1"],
                         "decision": "objection_rebutted", "rationale": "Threshold matches the evidence.",
                         "expert": "Fixture expert", "competence": "Protocol and threshold design",
                         "conflicts": "None declared", "signed_at": ledger.utc_now(), "evidence": [pin(expert)]},
    })
    old_approval = Path(json.loads(old.read_bytes())["binding"]["task_approval"]["path"])
    old_user = Path(json.loads(old_approval.read_bytes())["approver"]["path"])
    client.update_manifest()
    event, _ = approval(client, "remediation", supersedes=old_approval,
                        include=[*extra, path, old, old_approval, old_user,
                                 *([] if defect == "unbound-evidence" else [expert])])
    manifest(client, review_subject=str(client.source), review_evidence_context=pin(path),
             verifications=[str(verification)], remediation_progress=[
                 {"finding_id": "B1", "path": str(client.source), "verification": str(verification),
                  "kind": "verified_fix", "assertion": "Threshold is 2.",
                  "result": "fabricated" if defect == "wrong-log" else "threshold assertion passed"}])
    client.adverse(previous=True)
    code, result = dispatch(client, client.pack("next.md"), event, previous=old)
    if defect:
        assert code == 2 and len(intents()) == len(closure.Proxy.requests) == 1, result
    else:
        assert code == 3 and result["review_completed"] and not result["gate_passed"], result
        assert len(intents()) == len(closure.Proxy.requests) == 2
