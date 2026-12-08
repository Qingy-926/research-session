"""Exercise the ordinary dispatcher against a loopback provider and a fresh ledger."""
import concurrent.futures
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest
import test_task_review as task

sys.path.insert(0, str(task.closure.ROOT / "scripts"))
import review_ledger as ledger
import audit_dispatch as dispatch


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


def unknown_case(client, *, limit=3, permitted=None, terms=None):
    approval = client.approval()
    source = client.approval_files[1]
    terms = terms or "One replacement may duplicate delivery and billing within this task budget."
    source.write_text(terms, encoding="utf-8")
    decision = json.loads(approval.read_bytes())
    if limit is None:
        del decision["max_requests"], decision["reserved_requests"]
    else:
        decision["max_requests"] = limit
    if permitted is not None:
        decision["allow_unknown_replacement"] = permitted
    decision["approval_source"]["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    approval.write_text(json.dumps(decision), encoding="utf-8")
    client.update_manifest(extra=client.approval_files)
    args = ["--task-approval", str(approval), "--timeout", "5"]
    task.closure.Proxy.response_status = "in_progress"
    old = client.pack()
    result, _ = client.invoke(old, extra=args)
    assert result.returncode == 2 and len(task.closure.Proxy.requests) == 1
    task.closure.Proxy.response_status = "completed"
    home = os.environ["RESEARCH_SESSION_LEDGER_DIR"]
    scope = {"project_id": ledger.project_identity(client.project), "project_root": str(client.project),
             "canonical": ledger.canonical_reviews(str(client.project))}
    summary = ledger.preflight(home, scope, client.review_id, 1)
    entry = summary["unknown_locks"][0]["entry_id"]
    assessment = ledger.send_lock_recovery_template(home, entry)
    note = client.project / "bounded-check.txt"
    note.write_text("No terminal record at the original pack or provider fixture. First send may be billed.",
                    encoding="utf-8")
    assessment.update(decision="reserve_one_replacement", outcome="unknown", operator="fixture",
                      reviewed_at=ledger.utc_now(), basis="bound local and provider records inspected",
                      limitations="remote outcome unknown", review_record=ledger._bound_file(str(note)),
                      duplicate_risk_authority=decision["approval_source"], authorization_excerpt=terms,
                      duplicate_cost_and_delivery_covered=True)
    return home, entry, assessment, args, old


def reserve(client, home, entry, assessment):
    path = client.project / "assessment.json"
    path.write_text(json.dumps(assessment), encoding="utf-8")
    return ledger.recover_send_lock(home, entry, str(path), hashlib.sha256(path.read_bytes()).hexdigest())


def test_one_distinct_send_under_competing_clients(client):
    home, entry, assessment, args, old = unknown_case(client, limit=2)
    old_bytes = old.read_bytes()
    attempt = Path(assessment["target"]["attempts"][0]["path"])
    attempt_bytes = attempt.read_bytes()
    reserved = reserve(client, home, entry, assessment)
    assert reserved["prior_outcome"] == "unknown"
    new = client.pack("replacement.md")
    assert client.invoke(new, extra=args)[0].returncode == 2
    args += ["--replace-unknown", reserved["replacement_of"]]
    assert client.invoke(client.pack("drift.md", "changed scope"), extra=args)[0].returncode == 2
    assert client.invoke(new, extra=args + ["--max-output-tokens", "99999"])[0].returncode == 2
    alias = new.with_name("linked.md")
    os.link(old, alias)
    try:
        assert client.invoke(alias, extra=args)[0].returncode == 2
    finally:
        alias.unlink()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda pack: client.invoke(pack, extra=args),
                                (new, client.pack("competitor.md"))))
    assert sorted(run.returncode for run, _ in results) == [0, 2], results
    assert len(task.closure.Proxy.requests) == 2
    assert client.invoke(client.pack("third.md"), extra=args)[0].returncode == 2
    intents = [row for row in ledger.read_entries(home) if row["kind"] == "send_intent"]
    assert len(intents) == len({row["intent_id"] for row in intents}) == 2
    assert intents[1]["replaces_unknown_intent"] == intents[0]["entry_id"]
    assert old.read_bytes() == old_bytes and attempt.read_bytes() == attempt_bytes


@pytest.mark.parametrize(("limit", "permitted", "reason"), [(1, True, "budget"), (2, False, "authority")])
def test_no_replacement_without_budget_and_authority(client, limit, permitted, reason):
    home, entry, assessment, _, _ = unknown_case(client, limit=limit, permitted=permitted)
    with pytest.raises(ValueError, match=reason):
        reserve(client, home, entry, assessment)
    assert len(task.closure.Proxy.requests) == 1 and Path(assessment["target"]["lock"]["path"]).exists()


def test_time_only_generic_permission_cannot_authorize_a_duplicate(client):
    home, entry, assessment, _, _ = unknown_case(client, limit=None, terms="Approved to review the fixture.")
    with pytest.raises(ValueError, match="authority"):
        reserve(client, home, entry, assessment)
    assert len(task.closure.Proxy.requests) == 1


def test_explicit_duplicate_delivery_and_charge_need_no_separate_quota(client):
    terms = "Approved to resend this review once and accept duplicate delivery and charges."
    home, entry, assessment, args, _ = unknown_case(client, limit=None, terms=terms)
    reserved = reserve(client, home, entry, assessment)
    run, result = client.invoke(client.pack("replacement.md"),
                                extra=args + ["--replace-unknown", reserved["replacement_of"]])
    assert run.returncode == 0, result
    assert len(task.closure.Proxy.requests) == 2


def add_supplement(client, assessment, approved_at=None):
    terms = "Approved to resend this review once and accept duplicate delivery and charges."
    decision = client.project / "supplemental-decision.md"
    target = assessment["target"]
    approved_at = approved_at or ledger.utc_now()
    fields = {
        "intent_entry_id": target["intent_entry_id"],
        "guard_id": target["lock"]["guard_id"],
        "pack_sha256": target["pack_sha256"],
        "approved_at": approved_at,
    }
    decision.write_text(terms + "\n\n" + "\n".join(f"- {key}: {value}" for key, value in fields.items()),
                        encoding="utf-8")
    assessment.update(
        duplicate_risk_authority=ledger._bound_file(str(decision)),
        authorization_excerpt=terms,
        duplicate_cost_and_delivery_covered=True,
        supplemental_authorization=fields,
    )
    assessment["reviewed_at"] = ledger.utc_now()
    return decision


def test_explicit_supplement_can_bind_unknown_send_without_rewriting_original(client):
    home, entry, assessment, args, old = unknown_case(
        client, limit=None, terms="Approved to review the fixture.")
    approval, original_decision = client.approval_files[:2]
    originals = [path.read_bytes() for path in (approval, original_decision, old)]
    decision = add_supplement(client, assessment)
    wrong = dict(assessment, supplemental_authorization=dict(
        assessment["supplemental_authorization"], intent_entry_id="another-intent"))
    with pytest.raises(ValueError, match="authority|authorization"):
        reserve(client, home, entry, wrong)
    assert len(task.closure.Proxy.requests) == 1
    reserved = reserve(client, home, entry, assessment)
    replacement_args = [*args, "--replace-unknown", reserved["replacement_of"]]
    decision_bytes = decision.read_bytes()
    decision.write_bytes(decision_bytes + b"\nchanged")
    assert client.invoke(client.pack("drifted-authority.md"), extra=replacement_args)[0].returncode == 2
    assert len(task.closure.Proxy.requests) == 1
    decision.write_bytes(decision_bytes)
    run, result = client.invoke(client.pack("supplemental-replacement.md"), extra=replacement_args)
    assert run.returncode == 0, result
    assert len(task.closure.Proxy.requests) == 2
    assert [path.read_bytes() for path in (approval, original_decision, old)] == originals


@pytest.mark.parametrize(("limit", "permitted", "approved_at", "omit_time", "reason"), [
    (1, True, None, False, "budget"),
    (2, False, None, False, "authority"),
    (2, True, "2000-01-01T00:00:00Z", False, "authoriz"),
    (2, True, "2099-01-01T00:00:00Z", False, "authoriz"),
    (2, True, None, True, "authoriz"),
])
def test_supplement_requires_live_budget_permission_and_bound_time(
        client, limit, permitted, approved_at, omit_time, reason):
    home, entry, assessment, _, _ = unknown_case(
        client, limit=limit, permitted=permitted, terms="Approved to review the fixture.")
    decision = add_supplement(client, assessment, approved_at=approved_at)
    if omit_time:
        time = assessment["supplemental_authorization"]["approved_at"]
        decision.write_text(decision.read_text(encoding="utf-8").replace(time, ""), encoding="utf-8")
        assessment["duplicate_risk_authority"] = ledger._bound_file(str(decision))
    with pytest.raises(ValueError, match=reason):
        reserve(client, home, entry, assessment)
    assert len(task.closure.Proxy.requests) == 1
    assert Path(assessment["target"]["lock"]["path"]).exists()


@pytest.mark.parametrize("defect", ["mention_only", "conflicting_guard", "partial_paragraph", "future_review"])
def test_supplement_binds_explicit_fields_and_complete_decision(client, defect):
    home, entry, assessment, _, _ = unknown_case(client, terms="Approved to review the fixture.")
    approved_at = "2099-01-01T00:00:00Z" if defect == "future_review" else None
    decision = add_supplement(client, assessment, approved_at=approved_at)
    text = decision.read_text(encoding="utf-8")
    if defect == "mention_only":
        text = text.replace("- guard_id: ", "Mentioned in discussion: ")
    elif defect == "conflicting_guard":
        text += "\n- guard_id: different-request"
    elif defect == "partial_paragraph":
        text = text.replace("\n\n", "\nOnly applies to a different request.\n\n", 1)
    else:
        assessment["reviewed_at"] = "2099-01-01T01:00:00Z"
    decision.write_text(text, encoding="utf-8")
    assessment["duplicate_risk_authority"] = ledger._bound_file(str(decision))
    with pytest.raises(ValueError, match="authoriz"):
        reserve(client, home, entry, assessment)
    assert len(task.closure.Proxy.requests) == 1
    assert Path(assessment["target"]["lock"]["path"]).exists()


def test_authority_ended_after_reservation(client):
    home, entry, assessment, args, _ = unknown_case(client)
    reserved = reserve(client, home, entry, assessment)
    original = next(row for row in ledger.read_entries(home) if row["entry_id"] == reserved["replacement_of"])
    ledger.append_entries(home, [ledger._base("resolution", original, original["review_id"], 1,
        resolution_type="task_authorization_ended", task_id=original["task_id"],
        task_started_at=original["task_started_at"])])
    result, payload = client.invoke(client.pack("new.md"), extra=args + ["--replace-unknown", reserved["replacement_of"]])
    assert result.returncode == 2 and "terminal record" in payload["error"]
    assert len(task.closure.Proxy.requests) == 1


def test_replace_bound_legacy_request_without_rewriting_approval(client, monkeypatch):
    predecessor = os.environ.get("RS_TEST_PREDECESSOR_DISPATCH")
    if not predecessor:
        pytest.skip("set RS_TEST_PREDECESSOR_DISPATCH to a read-only 7.1.0 dispatcher")
    installed = Path(predecessor)
    with monkeypatch.context() as patch:
        patch.setattr(task.closure, "SCRIPT", installed)
        home, entry, assessment, args, _ = unknown_case(client, limit=2)
    reserved = reserve(client, home, entry, assessment)
    result, _ = client.invoke(client.pack("new.md"), extra=args + ["--replace-unknown", reserved["replacement_of"]])
    assert result.returncode == 0, result.stdout
    assert len(task.closure.Proxy.requests) == 2


def test_local_commands_do_not_enter_send_gate(client, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("local command entered network or send guard")
    monkeypatch.setattr(dispatch, "_guarded_send", unexpected)
    monkeypatch.setattr(dispatch, "responses_post", unexpected)
    monkeypatch.setattr(dispatch, "http_get_models", unexpected)
    pack = client.pack()
    for command, expected in [(["--show-contract"], 0), (["--lint-pack"], 0),
                              (["--dry-run"], 0), (["--dry-run", "--probe"], 2)]:
        monkeypatch.setattr(sys, "argv", ["audit_dispatch", "--pack", str(pack), "--point", "1",
                                          "--inputs", str(client.manifest), *command])
        with pytest.raises(SystemExit) as result:
            dispatch._dispatch_main()
        assert result.value.code == expected
    assert not task.closure.Proxy.requests


def test_missing_patch_only_blocks_patch_use():
    original = task.closure.report("待整改", blocker=True)
    finding = original["findings"][0]
    finding.update(domain="implementation", repair={"status": "patch_proposed", "reason": "check threshold"})
    parsed = dispatch.parse_review(json.dumps(original), len(original["checklist"]))
    row = parsed["findings"][0]
    assert row["kind"] == "blocking" and row["repair"]["status"] == "needs_context"
    assert row["repair"]["missing_fields"] == ["patch", "test_case", "targets"]
    finding["repair"]["test_case"] = {}
    assert dispatch.parse_review(json.dumps(original), len(original["checklist"]))["decision"] == "待整改"
    del finding["evidence"]
    with pytest.raises(ValueError, match="evidence"):
        dispatch.parse_review(json.dumps(original), len(original["checklist"]))
