"""Core review protocol: single authorization, one replacement, material binding by package."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
import test_review_closure as closure

from research_session.review import ledger, task


@pytest.fixture
def client():
    test = closure.ReviewClosureTest()
    test.setUpClass()
    try:
        test.setUp()
        yield test
    finally:
        test.doCleanups()
        test.tearDownClass()


def pin(path):
    import hashlib
    path = Path(path)
    return {"path": str(path.resolve()), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def write_json(path, value):
    path = Path(path)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def approval(client, name, *, task_id="fixture-task", review_ids=None, point=1):
    manifest = json.loads(client.manifest.read_bytes())
    source = client.project / (name + ".md")
    source.write_text("用户批准本次复核；如需补发一次，接受重复送达与重复计费。", encoding="utf-8")
    event = write_json(client.project / (name + ".json"), {
        "schema": "research-session/task-approval/v2", "task_id": task_id,
        "approver": pin(source), "revoked": False,
        "scope": {"project_id": ledger.project_identity(client.project),
                  "review_ids": [review_ids or client.review_id], "points": [point]},
    })
    manifest["files"].extend([pin(event), pin(source)])
    write_json(client.manifest, manifest)
    return event, source


def dispatch(client, pack, event, *options, previous=None):
    return client.invoke(pack, previous, extra=["--task-approval", str(event), "--timeout", "5", *options])


def test_first_send_with_single_authorization(client):
    event, _ = approval(client, "first")
    run, data = dispatch(client, client.pack(), event)
    assert run.returncode == 0 and data["gate_passed"], data
    assert len(closure.Proxy.requests) == 1
    entries = ledger.read_entries()
    assert [row["kind"] for row in entries] == ["receipt"]


def test_rerun_registers_existing_receipt_after_ledger_failure(client, monkeypatch):
    from research_session import audit_dispatch
    pack = client.pack()
    def deny_registration(*args):
        raise OSError("registration interrupted")
    monkeypatch.setattr(ledger, "append_entries", deny_registration)
    with pytest.raises(audit_dispatch.Emitted) as stopped:
        audit_dispatch.main(["--pack", str(pack), "--point", "1", "--inputs", str(client.manifest),
                             "--port", str(client.server.server_port), "--no-stream"])
    assert stopped.value.result["stage"] == "ledger"
    receipt = Path(stopped.value.result["receipt"])
    original = receipt.read_bytes()
    run, data = client.invoke(pack)
    assert run.returncode == 0 and data["gate_passed"] and data["reused"], data
    assert [row["kind"] for row in ledger.read_entries()] == ["receipt"]
    assert receipt.read_bytes() == original and len(closure.Proxy.requests) == 1


@pytest.mark.parametrize(("same_pack", "different_id"), [(False, False), (True, False), (True, True)])
def test_concurrent_dispatch_does_not_send_a_second_request(client, same_pack, different_id):
    first = client.pack("first.md", "First package for this review.")
    second = first if same_pack else client.pack("second.md", "Second package for this review.")
    original = second.read_bytes()
    entered, release = Event(), Event()
    second_options = []
    if different_id:
        manifest = json.loads(client.manifest.read_bytes())
        other_manifest = write_json(client.directory / "other-inputs.json", dict(manifest, review_id="other-review"))
        second_options = ["--inputs", str(other_manifest)]

    def pause_first_request():
        if not entered.is_set():
            entered.set()
            release.wait(10)

    closure.Proxy.callbacks["on_request"] = pause_first_request
    with ThreadPoolExecutor(max_workers=1) as pool:
        sending = pool.submit(client.invoke, first)
        try:
            assert entered.wait(5)
            run, blocked = client.invoke(second, extra=second_options)
            assert run.returncode == 2 and blocked["request_started"] is False, blocked
        finally:
            release.set()
        run, completed = sending.result(timeout=10)

    assert run.returncode == 0 and completed["gate_passed"], completed
    if not same_pack:
        assert second.read_bytes() == original
    assert list(client.directory.glob("*.review.json")) == [Path(completed["receipt"])]
    assert [row["kind"] for row in ledger.read_entries()] == ["receipt"]
    assert len(closure.Proxy.requests) == 1


def test_unindexed_newer_archived_receipt_blocks_dry_run_and_send(client):
    closure.Proxy.response = closure.report("待整改", blocker=True)
    run, first = client.invoke(client.pack())
    assert run.returncode == 3, first
    previous = Path(first["receipt"])
    historical = closure.legacy_receipt(json.loads(previous.read_bytes()))
    archive = client.project / "archived-reviews"
    archive.mkdir()
    write_json(archive / "newer.review.json", dict(historical, round=2))

    client.source.write_text("threshold = 0.7\n", encoding="utf-8")
    client.update_manifest(extra=[previous])
    pack = client.pack("next.md", "A changed threshold is provided for this round.")
    for options in (("--dry-run",), ()):
        run, blocked = client.invoke(pack, previous, extra=options)
        assert run.returncode == 2 and "newer round" in blocked["error"], blocked
    assert len(closure.Proxy.requests) == 1
    assert [row["round"] for row in ledger.read_entries()] == [1]


def test_unindexed_archived_receipt_blocks_preview_of_a_second_first_review(client):
    run, first = client.invoke(client.pack())
    assert run.returncode == 0, first
    archive = client.project / "archived-reviews"
    archive.mkdir()
    previous = Path(first["receipt"])
    previous.rename(archive / previous.name)

    pack = client.pack("another-first.md", "Attempted second initial review.")
    for options in (("--dry-run",), ()):
        run, blocked = client.invoke(pack, extra=["--ledger-dir", str(client.project / "unindexed"), *options])
        assert run.returncode == 2 and blocked["stage"] == "review_history", blocked
        assert blocked["request_started"] is False
    assert len(closure.Proxy.requests) == 1


def test_rerun_recovers_a_package_append_interrupted_mid_character(client, monkeypatch):
    from research_session import audit_dispatch
    from research_session.review import publication

    def interrupt(path, before, suffix, error):
        cut = next(i for i, byte in enumerate(suffix) if byte >= 0xC0)
        with open(path, "ab") as stream:
            stream.write(suffix[:cut + 1])
        raise OSError("interrupted in a UTF-8 character")

    pack = client.pack()
    monkeypatch.setattr(publication, "append_verified", interrupt)
    with pytest.raises(audit_dispatch.Emitted) as stopped:
        audit_dispatch.main(["--pack", str(pack), "--point", "1", "--inputs", str(client.manifest),
                             "--port", str(client.server.server_port), "--no-stream"])
    assert stopped.value.result["stage"] == "append"
    with pytest.raises(UnicodeDecodeError):
        pack.read_text(encoding="utf-8")
    run, data = client.invoke(pack)
    assert run.returncode == 0 and data["gate_passed"] and data["reused"], data
    assert len(closure.Proxy.requests) == 1


@pytest.mark.parametrize("stage", ["upstream", "script_timeout"])
def test_point_returns_retry_confirmation_instead_of_resubmitting(client, monkeypatch, capsys, stage):
    from research_session.review import point

    outcomes = iter([(0, {"stage": "dry_run"}), (2, {
        "stage": stage, "failure_kind": "response_truncated", "error": "synthetic failure",
    })])
    monkeypatch.setattr(point, "run_script", lambda *_: next(outcomes))
    assert point.main(["--reviews-dir", str(client.directory), "--point", "1", "--review-id", client.review_id,
                       "--pack", str(client.pack()), "--inputs", str(client.manifest)]) == 2
    data = json.loads(capsys.readouterr().out)
    assert data["decision_point"] == "send_unknown"
    assert data["decision_choices"] == ["已解除，重发", "还没解除"]
    assert next(outcomes, None) is None


def test_repeated_blocker_with_no_new_material_requires_a_decision(client, capsys):
    from research_session.review import point

    note = client.project / "unrelated-note.txt"
    note.write_text("Old context not used to close B1.", encoding="utf-8")
    client.update_manifest(extra=[note])
    closure.Proxy.response = closure.report("不通过", blocker=True)
    first_run, first = client.invoke(client.pack())
    assert first_run.returncode == 3, first

    client.update_manifest(extra=[Path(first["receipt"])])
    closure.Proxy.response["closed_findings"] = [{"id": "B1", "status": "未解决", "evidence": "Same blocker."}]
    run, data = client.invoke(client.pack("second.md", "The note was removed."), first["receipt"])
    assert run.returncode == 3, data
    result = point.base_result()
    result.update(review_id=client.review_id, point=1)
    assert point.remediation_outcome(client.directory, result, data, incomplete=False) == 3
    output = json.loads(capsys.readouterr().out)
    assert output["decision_point"] == "repeated_failure"
    assert output["decision_choices"] == ["继续整改", "换设计", "停止"]


def test_issue_pins_only_execution_plans_and_honors_recipient(client):
    decision = client.project / "decision.md"
    decision.write_text("Approved for this recipient", encoding="utf-8")
    event = client.project / task.EVENTS_DIR / "approval.json"
    route = write_json(client.project / "route.json", {
        "url": "https://example.invalid/responses", "provider": "responses", "api_key_env": None})
    plan = write_json(client.project / "plan.json", {"schema": "research-session/autonomous-plan/v2"})
    client.update_manifest(extra=[plan])
    assert task.main(["issue", "--output", str(event), "--approver", str(decision),
                      "--inputs", str(client.manifest), "--project-id", ledger.project_identity(client.project),
                      "--task-id", "fixture", "--point", "1", "--recipient", str(route)]) == 0
    assert json.loads(event.read_bytes())["scope"]["materials"] == [pin(plan)]
    client.update_manifest(extra=[event, decision])
    run, blocked = dispatch(client, client.pack(), event)
    assert run.returncode == 2 and "recipient" in blocked["error"] and not closure.Proxy.requests


def test_interrupted_send_is_retried_directly(client):
    event, _ = approval(client, "first")
    closure.Proxy.response_status = "in_progress"
    run, failed = dispatch(client, client.pack(), event)
    assert run.returncode == 2 and failed["failure_kind"] == "response_incomplete", failed
    assert ledger.read_entries() == []

    # No receipt: the request is treated as not having happened, so retry directly.
    client.source.write_text("threshold = 0.8\n", encoding="utf-8")
    successor, successor_source = approval(client, "replacement")
    client.update_manifest(extra=[successor, successor_source])
    closure.Proxy.response_status = "completed"
    run, data = dispatch(client, client.pack("retry.md"), successor)
    assert run.returncode == 0 and data["gate_passed"], data
    assert len(closure.Proxy.requests) == 2
    assert [row["kind"] for row in ledger.read_entries()] == ["receipt"]


def test_version_permission_binds_the_previous_receipt(client):
    from research_session.review import version
    event, source = approval(client, "first")
    _, first = dispatch(client, client.pack(), event)
    parent = pin(first["receipt"])
    scope = {"project_id": ledger.project_identity(client.project)}
    permission = write_json(client.project / "version.json", {
        "schema": "research-session/version-approval/v1", **scope, "review_id": client.review_id,
        "point": 1, "revoked": False, "previous": dict(parent, sha256="0" * 64), "approval_source": pin(source)})
    client.update_manifest(extra=[permission, source, Path(first["receipt"])])
    binding = dict(json.loads(client.manifest.read_bytes()), point=1)
    with pytest.raises(ValueError, match="previous receipt"):
        version.validate_authorization(permission, parent, binding, scope, version.file_map(binding))


def test_version_review_requires_previous_pass_and_declared_changes(client):
    event, _ = approval(client, "first")
    run, first = dispatch(client, client.pack(), event)
    assert run.returncode == 0, first
    previous = Path(first["receipt"])

    client.source.write_text("threshold = 0.9\n", encoding="utf-8")
    approver = Path(json.loads(event.read_bytes())["approver"]["path"])
    client.update_manifest(extra=[event, approver, previous])
    manifest = json.loads(client.manifest.read_bytes())
    old_sha = next(row["sha256"] for row in first["binding"]["files"]
                   if Path(row["path"]).resolve() == client.source.resolve())
    manifest["version_changes"] = [{
        "kind": "modified",
        "old": {"path": str(client.source), "sha256": old_sha},
        "new": pin(client.source),
    }]
    write_json(client.manifest, manifest)

    run, blocked = dispatch(client, client.pack("changed.md", "Changed protocol text for the version review."),
                            event, previous=previous)
    assert run.returncode == 2 and "version" in blocked["error"], blocked

    run, versioned = dispatch(client, client.pack("changed.md", "Changed protocol text for the version review."),
                              event, "--version-review", previous=previous)
    assert run.returncode == 0 and versioned["revision"] == 2, versioned
    for options in (("--dry-run",), ()):
        run, stale = dispatch(client, client.pack("stale.md", "Old parent replay."), event,
                              "--version-review", *options, previous=previous)
        assert run.returncode == 2 and "latest" in stale["error"], stale
    assert len(closure.Proxy.requests) == 2


def test_remediation_needs_changed_material_not_wording(client):
    event, _ = approval(client, "first")
    closure.Proxy.response = closure.report("待整改", blocker=True)
    run, first = dispatch(client, client.pack(), event)
    assert run.returncode == 3, first
    previous = Path(first["receipt"])
    approver = Path(json.loads(event.read_bytes())["approver"]["path"])

    client.update_manifest(extra=[event, approver, previous])
    run, blocked = dispatch(client, client.pack("same.md", "Only wording reordered."),
                            event, previous=previous)
    assert run.returncode == 2 and "实质变化" in blocked["error"], blocked
    assert len(closure.Proxy.requests) == 1

    client.source.write_text("threshold = 0.7\n", encoding="utf-8")
    client.update_manifest(extra=[event, approver, previous])
    report = closure.report()
    report["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "threshold = 0.7"}]
    closure.Proxy.response = report
    run, passed = dispatch(client, client.pack("fixed.md", "Changed threshold; result cited in B1."),
                           event, previous=previous)
    assert run.returncode == 0 and passed["round"] == 2, passed


