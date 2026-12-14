"""Project profile contract: explicit paths win, legacy layouts still work."""

from __future__ import annotations

import json

import pytest

from research_session.review import paths


def profile(root, **overrides):
    payload = {
        "schema": "research-session/project/v1",
        "project_id": "my-paper",
        "reviews_dir": ".research-session/reviews",
    }
    payload.update(overrides)
    (root / ".research-session.json").write_text(json.dumps(payload), encoding="utf-8")


def test_profile_drives_identity_and_reviews(tmp_path):
    root = tmp_path / "my-paper"
    reviews = root / ".research-session" / "reviews"
    reviews.mkdir(parents=True)
    profile(root)
    pack = reviews / "pack.md"
    pack.write_text("Synthetic pack\n", encoding="utf-8")
    protocol = root / "protocol.md"
    protocol.write_text("Frozen protocol\n", encoding="utf-8")

    assert paths.is_project_dir(str(root))
    assert paths.project_root_for_path(str(pack)) == paths.norm_path(str(root))
    assert paths.project_identity(str(root)) == "my-paper"
    assert paths.canonical_reviews(str(root)) == paths.norm_path(str(reviews))

    import hashlib

    scope = paths.validate_scope(
        str(pack), {"files": [{"path": str(protocol), "sha256": hashlib.sha256(protocol.read_bytes()).hexdigest()}]}
    )
    assert scope["project_id"] == "my-paper"
    assert scope["canonical"] == paths.norm_path(str(reviews))


def test_legacy_fixture_layout_still_works(tmp_path):
    root = tmp_path / "project-999-fixture"
    reviews = root / "01-资料" / "reviews"
    reviews.mkdir(parents=True)

    assert paths.is_project_dir(str(root))
    assert paths.project_identity(str(root)).endswith("project-999")
    assert paths.canonical_reviews(str(root)) == paths.norm_path(str(reviews))


def test_profile_rejects_absolute_reviews_dir(tmp_path):
    root = tmp_path / "my-paper"
    root.mkdir()
    profile(root, reviews_dir=str(tmp_path / "outside"))

    with pytest.raises(ValueError):
        paths.canonical_reviews(str(root))


def test_malformed_legacy_marker_is_a_clean_value_error(tmp_path):
    root = tmp_path / "legacy-project"
    root.mkdir()
    (root / ".review-project.json").write_text("[]", encoding="utf-8")

    for action in (paths.canonical_reviews, paths.project_identity):
        with pytest.raises(ValueError, match="JSON 对象"):
            action(str(root))

    (root / ".review-project.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="不可读"):
        paths.project_identity(str(root))


def test_profile_requires_project_id(tmp_path):
    root = tmp_path / "my-paper"
    root.mkdir()
    (root / ".research-session.json").write_text('{"schema":"research-session/project/v1"}', encoding="utf-8")

    with pytest.raises(ValueError, match="project_id"):
        paths.project_profile(str(root))


def test_profile_domains_dir_defaults_and_rejects_escape(tmp_path):
    root = tmp_path / "my-paper"
    root.mkdir()
    profile(root)
    assert paths.project_profile(str(root))["domains_dir"] == "domains"
    profile(root, domains_dir="custom")
    assert paths.project_profile(str(root))["domains_dir"] == "custom"
    for value in ("../outside", str(tmp_path / "absolute"), ""):
        profile(root, domains_dir=value)
        with pytest.raises(ValueError, match="domains_dir"):
            paths.project_profile(str(root))


@pytest.mark.parametrize("local", [False, True])
def test_preflight_reports_selected_domain(tmp_path, capsys, local):
    import hashlib

    from research_session.review import preflight

    root = tmp_path / "my-paper"
    reviews = root / ".research-session" / "reviews"
    reviews.mkdir(parents=True)
    profile(root, domain="ecg", domains_dir="custom")
    if local:
        directory = root / "custom/ecg"
        directory.mkdir(parents=True)
        (directory / "review.md").write_text("Local criteria", encoding="utf-8")
        (directory / "manifest.json").write_text(json.dumps({
            "schema": "research-session/domain/v1", "version": "1.0.0", "name": "ecg",
            "review": "review.md", "description": "Local override",
        }), encoding="utf-8")
    pack = reviews / "pack.md"
    pack.write_text("Synthetic pack\n", encoding="utf-8")
    protocol = root / "protocol.md"
    protocol.write_text("Frozen protocol\n", encoding="utf-8")
    inputs = root / "inputs.json"
    inputs.write_text(json.dumps({
        "review_id": "my-paper-review",
        "point": 2,
        "files": [{"path": str(protocol), "sha256": hashlib.sha256(protocol.read_bytes()).hexdigest()}],
    }), encoding="utf-8")

    code = preflight.main(["--pack", str(pack), "--point", "2", "--inputs", str(inputs)])
    payload = json.loads(capsys.readouterr().out)

    assert code == 0 and payload["ready"], payload.get("error")
    assert payload["gate_passed"] is False
    assert payload["domain"]["name"] == "ecg"
    assert payload["domain"]["state"] == "loaded"
    if local:
        from pathlib import Path

        assert Path(payload["domain"]["review"]) == root / "custom/ecg/review.md"
        assert payload["domain"]["source"] == "project"
    else:
        assert payload["domain"]["review"].endswith("domains\\ecg\\review.md") or \
            payload["domain"]["review"].endswith("domains/ecg/review.md")
        assert payload["domain"]["source"] == "plugin"


def test_preflight_refuses_a_manifest_changed_after_file_comparison(tmp_path, capsys, monkeypatch):
    import hashlib

    from research_session.review import preflight

    root = tmp_path / "my-paper"
    reviews = root / ".research-session" / "reviews"
    reviews.mkdir(parents=True)
    profile(root)
    pack = reviews / "pack.md"
    pack.write_bytes(b"Synthetic review pack\n")
    protocol = root / "protocol.md"
    protocol.write_bytes(b"Frozen protocol\n")
    inputs = root / "inputs.json"
    manifest = {
        "review_id": "first-object",
        "files": [{"path": "protocol.md", "sha256": hashlib.sha256(protocol.read_bytes()).hexdigest()}],
    }
    inputs.write_text(json.dumps(manifest), encoding="utf-8")
    compare = preflight.review_continuity.compare_file_bindings

    def compare_then_update(*args, **kwargs):
        result = compare(*args, **kwargs)
        inputs.write_text(json.dumps(dict(manifest, review_id="second-object")), encoding="utf-8")
        return result

    monkeypatch.setattr(preflight.review_continuity, "compare_file_bindings", compare_then_update)
    code = preflight.main(["--pack", str(pack), "--point", "2", "--inputs", str(inputs)])
    payload = json.loads(capsys.readouterr().out)

    assert code == 2 and not payload["ready"], payload
    assert "binding" not in payload and "send_state" not in payload
    assert "输入清单已变化" in payload["error"]
