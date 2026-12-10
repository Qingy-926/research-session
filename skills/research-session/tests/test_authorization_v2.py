"""Authorization v2: no time window, no request quota, append-only revocation."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import review_evidence  # noqa: E402
import review_task  # noqa: E402


def pin(path):
    return {"path": str(path), "sha256": review_evidence.sha(Path(path).read_bytes())}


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
    revocation = write_json(tmp_path / "revocation.json", {
        "schema": review_task.REVOCATION_SCHEMA,
        "approval": pin(approval),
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
    new = write_json(tmp_path / "new.json",
                     v2_record(approver, material, task_id="task-new", supersedes=pin(old)))
    files = [pin(old), pin(new), pin(approver), pin(material)]

    assert review_task.authorization_state(str(old), files) == "superseded"
    assert review_task.authorization_state(str(new), files) == "active"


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
