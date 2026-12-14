"""Governance tooling: scaffolding, static audits and gallery repro manifests."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from research_session import domains
from research_session.figures import domain_render
from tools import package_release as release
from tools.gallery import gallery_dirs, repro_manifest, write_repro_manifest

ROOT = Path(__file__).resolve().parents[1]


def test_scaffold_creates_a_coherent_review_only_pack(tmp_path):
    completed = subprocess.run(
        [sys.executable, "tools/new_domain.py", "demo", "--description", "Demo pack", "--root", str(tmp_path)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    pack = domains.load("demo", roots=(tmp_path,))
    assert pack.source == domains.SOURCE_PROJECT
    assert pack.requires == ">=9.0.0"
    assert domains.audit(pack) == []
    assert pack.template_names == ()


def test_scaffold_with_renderer_is_runnable(tmp_path):
    completed = subprocess.run(
        [sys.executable, "tools/new_domain.py", "demo", "--description", "Demo pack",
         "--root", str(tmp_path), "--with-renderer"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    pack = domains.load("demo", roots=(tmp_path,))
    assert domains.audit(pack) == []
    loaded = domain_render.module(pack)
    assert set(loaded.RENDERERS) == set(pack.template_names) == {"demo-example"}
    check = subprocess.run(
        [sys.executable, "-B", str(pack.checks[0])],
        cwd=pack.root, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert check.returncode == 0, check.stdout + check.stderr


def test_scaffold_refuses_to_overwrite(tmp_path):
    (tmp_path / "demo").mkdir()
    completed = subprocess.run(
        [sys.executable, "tools/new_domain.py", "demo", "--description", "Demo", "--root", str(tmp_path)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert completed.returncode != 0


@pytest.mark.slow
def test_two_scaffolds_export_from_a_project(tmp_path):
    (tmp_path / ".research-session.json").write_text(
        '{"project_id":"paper","domains_dir":"packs","domain":"demo"}', encoding="utf-8")
    for name in ("demo", "other"):
        subprocess.run(
            [sys.executable, str(ROOT / "tools/new_domain.py"), name, "--description", "Demo",
             "--root", "packs", "--with-renderer"], cwd=tmp_path, check=True,
        )
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "research_session", "figure", "render",
             f"packs/{name}/examples/example.json", name],
            cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(ROOT)},
            capture_output=True, encoding="utf-8", timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads((tmp_path / name / "figure-spec.json").read_bytes())
        assert report["template"] == f"{name}-example"
        assert (tmp_path / name / f"{report['template']}.png").read_bytes().startswith(b"\x89PNG")


def test_shipped_repro_manifests_match_previews():
    for directory in gallery_dirs(ROOT):
        recorded = repro_manifest(directory)
        actual = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in sorted(directory.glob("*.png"))}
        assert recorded == actual, directory


def _minimal_gallery(root: Path, *, manifest=True, tamper=False) -> Path:
    templates = root / "references/templates"
    previews = templates / "previews"
    previews.mkdir(parents=True)
    (templates / "gallery.md").write_text(
        "| 模板 | 预览 | 示例 spec | 替换什么 |\n| --- | --- | --- | --- |\n"
        "| `flow` | ![流程](previews/flow.png) | [JSON](examples/flow.json) | nodes |\n",
        encoding="utf-8",
    )
    (templates / "examples").mkdir()
    (templates / "examples/flow.json").write_text(json.dumps({"template": "flow"}), encoding="utf-8")
    (previews / "flow.png").write_bytes(b"png-bytes")
    if manifest:
        write_repro_manifest(previews)
    if tamper:
        (previews / "flow.png").write_bytes(b"tampered")
    return previews


def test_release_requires_repro_manifest(tmp_path):
    _minimal_gallery(tmp_path, manifest=False)
    with pytest.raises(release.PackageError, match="missing repro manifest"):
        release.verify_galleries(tmp_path)


def test_release_rejects_tampered_preview(tmp_path):
    _minimal_gallery(tmp_path, tamper=True)
    with pytest.raises(release.PackageError, match="hash mismatch"):
        release.verify_galleries(tmp_path)


def test_release_accepts_matching_manifest(tmp_path):
    _minimal_gallery(tmp_path)
    release.verify_galleries(tmp_path)


@pytest.mark.parametrize("extra", ["extra.png", "extra.PNG", "nested/extra.png"])
def test_release_rejects_unlisted_images(tmp_path, extra):
    previews = _minimal_gallery(tmp_path)
    image = previews / extra
    image.parent.mkdir(exist_ok=True)
    image.write_bytes(b"extra")
    with pytest.raises(release.PackageError, match="extra"):
        release.verify_galleries(tmp_path)


def test_release_rejects_unreferenced_gallery_directory(tmp_path):
    _minimal_gallery(tmp_path)
    previews = tmp_path / "domains/demo/previews"
    previews.mkdir(parents=True)
    (previews / "flow.png").write_bytes(b"unlisted")
    write_repro_manifest(previews)
    with pytest.raises(release.PackageError, match="demo"):
        release.verify_galleries(tmp_path)


@pytest.mark.parametrize("files", [{}, {"renamed.png": "a" * 64}, {"Flow.png": "b" * 64},
                                  {"flow.png": "bad"}, {"flow.png": "0" * 64, "extra.png": "1" * 64}])
def test_release_declines_invalid_repro_entries(tmp_path, files):
    previews = _minimal_gallery(tmp_path)
    path = previews / "repro.json"
    payload = json.loads(path.read_bytes())
    payload["previews"] = files
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(release.PackageError):
        release.verify_galleries(tmp_path)


def test_audit_reports_renderer_and_definition_errors(tmp_path, monkeypatch):
    from tools import check_domains

    monkeypatch.chdir(tmp_path)
    root = tmp_path / "domains/demo"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({
        "schema": domains.DOMAIN_SCHEMA, "name": "demo", "version": "1.0.0", "description": "demo",
        "review": "review.md", "renderer": "renderer.py", "templates": ["index.json"],
    }), encoding="utf-8")
    (root / "review.md").write_text("review", encoding="utf-8")
    (root / "renderer.py").write_text("RENDERERS = {'demo': None, 'extra': print}", encoding="utf-8")
    index = root / "index.json"
    index.write_text(json.dumps({"templates": [
        {"name": name, "label": name, "definition": f"{name}.json"} for name in ("demo", "missing")
    ]}), encoding="utf-8")
    (root / "demo.json").write_text('{"name":"demo","defaults":{}}', encoding="utf-8")
    other = root / "missing.json"
    other.write_text('{"name":"missing","defaults":{}}', encoding="utf-8")
    pack = domains.load("demo", roots=(root.parent,))
    problems = " ".join(check_domains.renderer_problems(pack))
    assert "missing" in problems and "extra" in problems and "callable" in problems
    for content in ('{"name":"wrong","defaults":{}}', '[]', '{', '{"name":"missing","defaults":4}'):
        other.write_text(content, encoding="utf-8")
        assert any("definition" in message for message in domains.audit(pack))
    index.write_text("{}", encoding="utf-8")
    ok, reports = check_domains.audit(False)
    assert not ok and "index" in reports[0]["problems"][0]


def test_domain_commands_report_input_errors_as_json(tmp_path, monkeypatch, capsys):
    from research_session.domains import cli
    from tools import check_domains

    monkeypatch.chdir(tmp_path)
    assert cli.main(["check", "unknown"]) == 2
    assert "unknown" in json.loads(capsys.readouterr().out)["error"]
    directory = tmp_path / "domains/broken"
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text("{}", encoding="utf-8")
    assert cli.main(["check"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert check_domains.main(["--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_declared_check_is_opt_in_and_reports_exit_code(tmp_path, monkeypatch, capsys):
    from research_session.domains import cli
    from tools import check_domains

    monkeypatch.chdir(tmp_path)
    directory = tmp_path / "domains/demo"
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(json.dumps({
        "schema": domains.DOMAIN_SCHEMA, "name": "demo", "version": "1.0.0",
        "description": "demo", "review": "review.md", "checks": ["check.py"],
    }), encoding="utf-8")
    (directory / "review.md").write_text("review", encoding="utf-8")
    (directory / "check.py").write_text("raise SystemExit(7)", encoding="utf-8")
    assert cli.main(["check", "demo"]) == 0
    assert json.loads(capsys.readouterr().out)["packs"][0]["checks"] == []
    assert cli.main(["check", "demo", "--run-checks"]) == 2
    assert json.loads(capsys.readouterr().out)["packs"][0]["checks"][0]["exit"] == 7
    ok, reports = check_domains.audit(True)
    assert not ok and reports[0]["checks"][0]["exit"] == 7


def test_check_domains_reports_problems_for_a_broken_pack(tmp_path):
    broken = tmp_path / "domains" / "broken"
    (broken / "templates").mkdir(parents=True)
    (broken / "manifest.json").write_text(json.dumps({
        "schema": domains.DOMAIN_SCHEMA, "name": "broken", "version": "1.0.0",
        "description": "broken", "review": "review.md", "templates": ["templates/index.json"],
    }), encoding="utf-8")
    (broken / "review.md").write_text("# review\n", encoding="utf-8")
    (broken / "templates/index.json").write_text(json.dumps({
        "templates": [{"name": "sample", "label": "Sample", "definition": "missing.json"}]
    }), encoding="utf-8")
    problems = domains.audit(domains.load("broken", roots=(tmp_path / "domains",)))
    assert any("definition missing" in item for item in problems)
    assert any("no renderer" in item for item in problems)
