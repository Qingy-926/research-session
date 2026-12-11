"""Exercise authorization records, their event chains and publication."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import review_evidence  # noqa: E402
import review_task  # noqa: E402


def pin(path):
    return {"path": str(Path(path).resolve()), "sha256": review_evidence.sha(Path(path).read_bytes())}


def v2_record(approver, material, *, task_id="task-v2", supersedes=None, revoked=False):
    return {
        "schema": review_task.V2_SCHEMA,
        "task_id": task_id,
        "approver": pin(approver),
        "scope": {
            "project_id": "project-v2",
            "review_ids": ["object-v2"],
            "points": [1, 2],
            "materials": [pin(material)],
        },
        "revoked": revoked,
        "supersedes": supersedes,
        "replacement_of": None,
    }


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_v2_accepts_scope_only_approval(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve this review scope.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    approval = write_json(tmp_path / "approval.json", v2_record(approver, material))
    files = [pin(approval), pin(approver), pin(material)]

    normalized, digest = review_task.approval_record_v2(str(approval), files)

    assert normalized["mode"] == "authorized"
    assert normalized["project_id"] == "project-v2"
    assert normalized["review_ids"] == ["object-v2"]
    assert normalized["points"] == [1, 2]
    assert digest == pin(approval)["sha256"]
    assert review_task.authorization_state(str(approval), files) == "active"


def test_v2_rejects_unknown_fields(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    data = v2_record(approver, material)
    data["deadline"] = "2099-01-01T00:00:00+00:00"
    approval = write_json(tmp_path / "approval.json", data)
    files = [pin(approval), pin(approver), pin(material)]

    with pytest.raises(ValueError, match="unsupported"):
        review_task.approval_record_v2(str(approval), files)


def test_v2_rejects_material_drift(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    approval = write_json(tmp_path / "approval.json", v2_record(approver, material))
    files = [pin(approval), pin(approver), pin(material)]
    material.write_text("changed after approval", encoding="utf-8")

    with pytest.raises(ValueError, match="SHA256 mismatch"):
        review_task.approval_record_v2(str(approval), files)


def test_revocation_record_marks_approval_revoked(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    approval = write_json(tmp_path / "approval.json", v2_record(approver, material))
    decision = tmp_path / "revoke.md"
    decision.write_text("I revoke the approval.", encoding="utf-8")
    revocation = write_json(tmp_path / "revocation.json", {
        "schema": review_task.REVOCATION_SCHEMA,
        "approval": pin(approval),
        "approver": pin(decision),
        "revoked_at": "2026-12-10T00:00:00+00:00",
    })
    files = [pin(approval), pin(approver), pin(material), pin(revocation)]

    assert review_task.authorization_state(str(approval), files) == "revoked"


def test_new_approval_supersedes_old_one(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    old = write_json(tmp_path / "old.json", v2_record(approver, material))
    successor_decision = tmp_path / "update.md"
    successor_decision.write_text("I approve the updated scope.", encoding="utf-8")
    new = write_json(tmp_path / "new.json",
                     v2_record(successor_decision, material, task_id="task-new", supersedes=pin(old)))
    files = [pin(old), pin(new), pin(approver), pin(successor_decision), pin(material)]

    assert review_task.authorization_state(str(old), files) == "superseded"
    assert review_task.authorization_state(str(new), files) == "active"
    revocation_decision = tmp_path / "withdraw.md"
    revocation_decision.write_text("I revoke the original approval.", encoding="utf-8")
    revocation = write_json(tmp_path / "revoke.json", {"schema": review_task.REVOCATION_SCHEMA,
        "approval": pin(old), "approver": pin(revocation_decision), "revoked_at": "2026-12-10T00:00:00Z"})
    assert review_task.authorization_state(str(old), [*files, pin(revocation)]) == "revoked"


def test_migration_keeps_authority_scope(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve this task.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    legacy = write_json(tmp_path / "legacy.json", {
        "schema": "research-session/review-task/v1",
        "task_id": "task-legacy",
        "mode": "autonomous",
        "revoked": False,
        "approval_source": pin(approver),
        "project_id": "project-legacy",
        "review_ids": ["object-legacy"],
        "points": [1],
        "started_at": "2026-01-01T00:00:00+00:00",
        "deadline": "2026-01-02T00:00:00+00:00",
        "closeout_seconds": 30,
        "max_requests": 3,
        "reserved_requests": 0,
    })
    files = [pin(legacy), pin(approver), pin(material)]

    migrated = review_task.migrate_v1_approval(str(legacy), files)

    assert "deadline" not in migrated
    assert "closeout_seconds" not in migrated
    assert "max_requests" not in migrated
    assert "reserved_requests" not in migrated
    assert migrated["approver"] == pin(approver)
    assert migrated["scope"]["project_id"] == "project-legacy"
    assert migrated["scope"]["review_ids"] == ["object-legacy"]
    assert migrated["supersedes"] == pin(legacy)


def test_v2_validate_accepts_scope_only_approval(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve this review scope.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    approval = write_json(tmp_path / "approval.json", v2_record(approver, material))
    files = [pin(approval), pin(approver), pin(material)]
    binding = {"review_id": "object-v2", "point": 1, "files": files}
    scope = {"project_id": "project-v2"}

    result = review_task.validate(str(approval), binding, scope, 5)

    assert result["task_id"] == "task-v2"
    assert result["mode"] == "authorized"


def test_revocation_requires_bound_approver(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    approval = write_json(tmp_path / "approval.json", v2_record(approver, material))
    revocation = write_json(tmp_path / "revocation.json", {
        "schema": review_task.REVOCATION_SCHEMA,
        "approval": pin(approval),
        "revoked_at": "2026-12-10T00:00:00+00:00",
    })
    files = [pin(approval), pin(approver), pin(material), pin(revocation)]

    with pytest.raises(ValueError, match="revocation"):
        review_task.authorization_state(str(approval), files)


def test_unreadable_event_fails_closed(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    approval = write_json(tmp_path / "approval.json", v2_record(approver, material))
    events = tmp_path / "authorization-events"
    events.mkdir()
    (events / "broken.json").write_text("{", encoding="utf-8")

    with pytest.raises(ValueError, match="unreadable authorization event"):
        review_task.authorization_state(str(approval), [pin(approval), pin(approver), pin(material)])


@pytest.mark.parametrize("name, content", [
    ("stray.txt", "not JSON"),
    ("unknown.json", "{}"),
    ("incomplete.json", '{"schema":"research-session/task-approval/v2"}'),
])
def test_event_directory_rejects_invalid_records_even_after_revocation(tmp_path, name, content):
    source = tmp_path / "decision.md"
    source.write_text("I approve this scope.", encoding="utf-8")
    decision = tmp_path / "withdraw.md"
    decision.write_text("I revoke this scope.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol", encoding="utf-8")
    approval = write_json(tmp_path / "approval.json", v2_record(source, material))
    events = tmp_path / "authorization-events"
    events.mkdir()
    write_json(events / "00-revoke.json", {"schema": review_task.REVOCATION_SCHEMA,
        "approval": pin(approval), "approver": pin(decision), "revoked_at": "2026-12-10T00:00:00Z"})
    (events / name).write_text(content, encoding="utf-8")
    files = [pin(approval), pin(source), pin(material)]

    with pytest.raises(ValueError, match=name):
        review_task.authorization_state(str(approval), files)
    assert review_task.authorization_state(str(approval), files, historical=True) == "historical"


@pytest.mark.parametrize("problem", ["old-decision", "copied-decision", "drift"])
def test_revocation_verifies_separate_decision_path_and_bytes(tmp_path, problem):
    source = tmp_path / "approve.md"
    source.write_text("I approve the scope.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol", encoding="utf-8")
    approval = write_json(tmp_path / "approval.json", v2_record(source, material))
    decision = tmp_path / "revoke.md"
    decision.write_bytes(source.read_bytes() if problem == "copied-decision" else b"I revoke the scope.")
    events = tmp_path / "authorization-events"
    events.mkdir()
    write_json(events / "revoke.json", {"schema": review_task.REVOCATION_SCHEMA,
        "approval": pin(approval), "approver": pin(source if problem == "old-decision" else decision),
        "revoked_at": "2026-12-10T00:00:00Z"})
    if problem == "drift":
        decision.write_text("Changed decision.", encoding="utf-8")

    with pytest.raises(ValueError, match="revoc|approver"):
        review_task.authorization_state(str(approval), [pin(approval), pin(source), pin(material)])


def test_state_rejects_a_cross_project_predecessor(tmp_path):
    source = tmp_path / "decision.md"
    source.write_text("Approve this scope.", encoding="utf-8")
    successor = tmp_path / "update.md"
    successor.write_text("Approve the new scope.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol", encoding="utf-8")
    previous_data = v2_record(source, material)
    previous_data["scope"]["project_id"] = "another-project"
    previous = write_json(tmp_path / "previous.json", previous_data)
    current = write_json(tmp_path / "current.json", v2_record(successor, material, supersedes=pin(previous)))

    with pytest.raises(ValueError, match="another project"):
        review_task.authorization_state(str(current), [pin(current), pin(successor), pin(material), pin(previous)])


def test_approval_rejects_self_supersession_before_checking_the_hash(tmp_path):
    decision = tmp_path / "decision.md"
    decision.write_text("Approve the scope.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol", encoding="utf-8")
    path = tmp_path / "approval.json"
    approval = write_json(path, v2_record(decision, material, supersedes={"path": str(path), "sha256": "0" * 64}))

    with pytest.raises(ValueError, match="cannot supersede itself"):
        review_task.authorization_state(str(approval), [pin(approval), pin(decision), pin(material)])


def test_event_chain_rejects_a_predecessor_that_links_back(tmp_path):
    decision = tmp_path / "decision.md"
    decision.write_text("Approve the scope.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol", encoding="utf-8")
    latest = tmp_path / "latest.json"
    previous = write_json(tmp_path / "previous.json", v2_record(
        decision, material, supersedes={"path": str(latest), "sha256": "0" * 64}))
    write_json(latest, v2_record(decision, material, supersedes=pin(previous)))

    with pytest.raises(ValueError, match="cyclic task authorization"):
        review_task.authorization_state(str(latest), [pin(latest), pin(decision), pin(material), pin(previous)])


def test_migrate_cli_writes_v2(tmp_path):
    write_json(tmp_path / ".review-project.json", {"project_id": "project-legacy"})
    approver = tmp_path / "approver.md"
    approver.write_text("I approve this task.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    legacy = write_json(tmp_path / "legacy.json", {
        "schema": "research-session/review-task/v1", "task_id": "task-legacy",
        "mode": "autonomous", "revoked": False, "approval_source": pin(approver),
        "project_id": "project-legacy", "review_ids": ["object-legacy"], "points": [1],
        "started_at": "2026-01-01T00:00:00+00:00",
    })
    inputs = write_json(tmp_path / "inputs.json", {
        "review_id": "object-legacy",
        "files": [pin(legacy), pin(approver), pin(material)],
    })
    events = tmp_path / "authorization-events"
    events.mkdir()
    output = events / "migrated.json"
    original = legacy.read_bytes()

    code = review_task.main(["migrate", "--output", str(output),
                             "--approval", str(legacy), "--inputs", str(inputs)])

    assert code == 0
    migrated = json.loads(output.read_bytes())
    assert migrated["schema"] == review_task.V2_SCHEMA
    assert migrated["scope"]["project_id"] == "project-legacy"
    assert migrated["approver"] == pin(approver)
    assert migrated["supersedes"] == pin(legacy)

    assert review_task.authorization_state(str(legacy), [pin(legacy), pin(approver), pin(material)]) == "superseded"
    assert original == legacy.read_bytes()
    assert review_task.main(["migrate", "--output", str(events / "second.json"), "--approval", str(legacy),
                             "--inputs", str(inputs)]) == 2
    assert not (events / "second.json").exists()


def test_revoke_cli_binds_approver(tmp_path):
    write_json(tmp_path / ".review-project.json", {"project_id": "project-v2"})
    approver = tmp_path / "approver.md"
    approver.write_text("I revoke this authorization.", encoding="utf-8")
    source = tmp_path / "original.md"
    source.write_text("I approve this authorization.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    approval = write_json(tmp_path / "approval.json", v2_record(source, material))
    events = tmp_path / "authorization-events"
    events.mkdir()
    output = events / "revocation.json"

    assert review_task.main(["revoke", "--output", str(output), "--approval", str(approval),
                             "--approver", str(source)]) == 2
    assert not output.exists()

    code = review_task.main(["revoke", "--output", str(output),
                             "--approval", str(approval), "--approver", str(approver)])

    assert code == 0
    revocation = json.loads(output.read_bytes())
    assert revocation["approver"] == pin(approver)
    files = [pin(approval), pin(source), pin(material)]
    assert review_task.authorization_state(str(approval), files) == "revoked"


def test_migrated_record_is_valid_v2(tmp_path):
    approver = tmp_path / "approver.md"
    approver.write_text("I approve this task.", encoding="utf-8")
    material = tmp_path / "protocol.md"
    material.write_text("protocol body", encoding="utf-8")
    legacy = write_json(tmp_path / "legacy.json", {
        "schema": "research-session/review-task/v1",
        "task_id": "task-legacy",
        "mode": "autonomous",
        "revoked": False,
        "approval_source": pin(approver),
        "project_id": "project-legacy",
        "review_ids": ["object-legacy"],
        "points": [1],
        "started_at": "2026-01-01T00:00:00+00:00",
        "deadline": "2026-01-02T00:00:00+00:00",
        "closeout_seconds": 30,
        "max_requests": 3,
        "reserved_requests": 0,
    })
    files = [pin(legacy), pin(approver), pin(material)]
    migrated = review_task.migrate_v1_approval(str(legacy), files)
    target = write_json(tmp_path / "migrated.json", migrated)
    files = [pin(legacy), pin(approver), pin(material), pin(target)]

    normalized, _ = review_task.approval_record_v2(str(target), files)

    assert normalized["task_id"] == "task-legacy"
    assert normalized["project_id"] == "project-legacy"
    assert review_task.authorization_state(str(target), files) == "active"
