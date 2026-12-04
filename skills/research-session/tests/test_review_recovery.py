"""统一复核恢复入口：诊断、模板、应用、撤销与参数仲裁。"""
import hashlib
import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import audit_dispatch as dispatch
import review_ledger as ledger


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def make_case(tmp_path, name="project-992"):
    project = tmp_path / name
    canonical = project / "01-资料" / "reviews"
    canonical.mkdir(parents=True)
    broken = project / "tests" / "case" / "broken.review.json"
    broken.parent.mkdir(parents=True)
    broken.write_text("{not json", encoding="utf8")
    home = tmp_path / "ledger"
    scope = {"project_id": ledger.project_identity(str(project)),
             "project_root": str(project), "canonical": str(canonical)}
    ledger.scan_and_register(str(project), scope["project_id"], str(canonical), str(home))
    row = next(x for x in ledger.read_entries(str(home)) if x["kind"] == "unreadable")
    return scope, home, row


def attestation(tmp_path, row, category="misregistered_fixture"):
    evidence = tmp_path / "evidence.txt"
    evidence.write_text("independent review notes", encoding="utf8")
    record = tmp_path / "review-output.txt"
    record.write_text("reviewer transcript", encoding="utf8")
    document = {
        "schema": ledger.DEADLOCK_SCHEMA, "target": ledger._deadlock_target_keys(row),
        "category": category, "reviewer": "independent-reviewer", "operator": "operator",
        "reviewed_at": "2026-12-01T10:00:00+08:00",
        "basis": "Confirmed the path is a pytest basetemp artifact from an earlier scan.",
        "limitations": "Path existence verified on this machine only.",
        "evidence": [{"path": str(evidence), "sha256": sha(evidence)}],
        "review_record": {"path": str(record), "sha256": sha(record)},
    }
    path = tmp_path / "deadlock-attestation.json"
    path.write_text(json.dumps(document), encoding="utf8")
    return path


def run(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["audit_dispatch.py", *argv])
    with pytest.raises(SystemExit) as stopped:
        dispatch.main()
    payload = json.loads(capsys.readouterr().out.strip())
    return stopped.value.code, payload


def blocked(scope, home):
    entries = ledger.read_entries(str(home))
    summary = ledger.summarize(entries, scope["project_id"], "review", 1, scope["canonical"])
    return ledger.blocking_reason(summary)


def test_diagnosis_lists_applicable_options(tmp_path, monkeypatch, capsys):
    scope, home, row = make_case(tmp_path)
    code, payload = run(monkeypatch, capsys, "--review-recovery", row["entry_id"],
                        "--ledger-dir", str(home))
    assert code == 0
    assert payload["stage"] == "recovery_diagnosis"
    assert payload["target"]["kind"] == "unreadable"
    assert set(payload["recovery_options"]) == {"deadlock"}


def test_diagnosis_rejects_unknown_entry(tmp_path, monkeypatch, capsys):
    scope, home, row = make_case(tmp_path)
    code, payload = run(monkeypatch, capsys, "--review-recovery", "not-an-entry",
                        "--ledger-dir", str(home))
    assert code == 2
    assert payload["stage"] == "recovery_diagnosis"
    assert "未找到" in payload["error"]


def test_type_must_match_the_record_kind(tmp_path, monkeypatch, capsys):
    scope, home, row = make_case(tmp_path)
    code, payload = run(monkeypatch, capsys, "--review-recovery", row["entry_id"],
                        "--recovery-type", "fixture", "--recovery-action", "template",
                        "--ledger-dir", str(home))
    assert code == 2
    assert payload["stage"] == "recovery_diagnosis"
    assert "不适用" in payload["error"]


def test_unified_template_apply_and_revoke_keep_blocking_semantics(tmp_path, monkeypatch, capsys):
    scope, home, row = make_case(tmp_path)
    document = attestation(tmp_path, row)
    digest = sha(document)
    common = ["--review-recovery", row["entry_id"], "--recovery-type", "deadlock",
              "--ledger-dir", str(home)]

    code, payload = run(monkeypatch, capsys, *common, "--recovery-action", "template")
    assert code == 0 and payload["stage"] == "deadlock_template"
    assert payload["template"]["target"]["entry_id"] == row["entry_id"]
    assert blocked(scope, home) is not None

    before = (home / "ledger.jsonl").read_bytes()
    code, payload = run(monkeypatch, capsys, *common, "--recovery-action", "apply", "--dry-run",
                        "--recovery-evidence", str(document), "--recovery-sha256", digest)
    assert code == 0 and payload["applied"] is False
    assert (home / "ledger.jsonl").read_bytes() == before

    code, payload = run(monkeypatch, capsys, *common, "--recovery-action", "apply",
                        "--recovery-evidence", str(document), "--recovery-sha256", digest)
    assert code == 2 and "confirm-recovery-review" in payload["error"]

    code, payload = run(monkeypatch, capsys, *common, "--recovery-action", "apply",
                        "--confirm-recovery-review",
                        "--recovery-evidence", str(document), "--recovery-sha256", digest)
    assert code == 0 and payload["applied"] is True
    assert blocked(scope, home) is None

    code, payload = run(monkeypatch, capsys, *common, "--recovery-action", "revoke",
                        "--ledger-note", "second review found real history")
    assert code == 0 and payload["stage"] == "deadlock_revocation"
    assert blocked(scope, home) is not None


def test_apply_requires_evidence_and_digest(tmp_path, monkeypatch, capsys):
    scope, home, row = make_case(tmp_path)
    code, payload = run(monkeypatch, capsys, "--review-recovery", row["entry_id"],
                        "--recovery-type", "deadlock", "--recovery-action", "apply",
                        "--ledger-dir", str(home))
    assert code == 2
    assert "--recovery-evidence" in payload["error"]


def test_extra_arguments_are_rejected(tmp_path, monkeypatch, capsys):
    scope, home, row = make_case(tmp_path)
    for extra in (["--pack", "p", "--point", "1"], ["--model", "m"], ["--dry-run"]):
        code, payload = run(monkeypatch, capsys, "--review-recovery", row["entry_id"],
                            "--recovery-type", "deadlock", "--recovery-action", "template",
                            "--ledger-dir", str(home), *extra)
        assert code == 2
        assert payload["stage"] == "args"


def test_intent_family_only_supports_apply(tmp_path, monkeypatch, capsys):
    scope, home, row = make_case(tmp_path)
    code, payload = run(monkeypatch, capsys, "--review-recovery", row["entry_id"],
                        "--recovery-type", "intent", "--recovery-action", "revoke",
                        "--ledger-note", "note", "--ledger-dir", str(home))
    assert code == 2
    assert payload["stage"] == "args"


@pytest.mark.parametrize("native_request", [False, True])
def test_unified_intent_recovery_uses_existing_send_evidence_rules(
        tmp_path, monkeypatch, capsys, native_request):
    scope = {"project_id": "project-992", "project_root": str(tmp_path)}
    binding = {"review_id": "review", "point": 1, "pack_sha256": "a" * 64}
    intent = ledger.send_intent(scope, binding, str(tmp_path / "pack.md"), 1)
    if native_request:
        intent["request_type"] = "first_review"
    home = tmp_path / "ledger"
    row, = ledger.append_entries(str(home), [intent])
    path = home / "ledger.jsonl"
    before = path.read_bytes()
    common = ["--review-recovery", row["entry_id"], "--ledger-dir", str(home)]

    code, payload = run(monkeypatch, capsys, *common)
    assert code == 0 and payload["stage"] == "recovery_diagnosis"
    assert payload["target"]["kind"] == "send_intent"
    assert set(payload["recovery_options"]) == {"intent"}
    assert path.read_bytes() == before

    code, payload = run(monkeypatch, capsys, *common, "--recovery-type", "intent",
                        "--recovery-action", "apply", "--ledger-note", "verified unsent")
    assert payload["stage"] == "ledger_resolution"
    if native_request:
        assert code == 2 and "cannot be marked unsent by a note" in payload["error"]
        assert path.read_bytes() == before
    else:
        assert code == 0 and payload["resolves"] == row["entry_id"]
        original, resolution = ledger.read_entries(str(home))
        assert original == row
        assert resolution["resolution_type"] == "intent_confirmed_not_sent"
        assert resolution["resolves"] == row["entry_id"]


def test_legacy_deadlock_apply_is_not_masked_by_the_fixture_confirmation(
        tmp_path, monkeypatch, capsys):
    """7.3.0 的夹具孤儿参数检查先于卡死分支，导致 --confirm-independent-review 永远被拒。"""
    scope, home, row = make_case(tmp_path)
    document = attestation(tmp_path, row)
    code, payload = run(monkeypatch, capsys, "--resolve-deadlock", row["entry_id"],
                        "--deadlock-attestation", str(document),
                        "--deadlock-sha256", sha(document),
                        "--confirm-independent-review", "--ledger-dir", str(home))
    assert code == 0
    assert payload["stage"] == "deadlock_resolution"
    assert blocked(scope, home) is None
