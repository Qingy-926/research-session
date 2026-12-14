"""Domain packs are optional, discoverable, versioned and free of project identifiers."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from research_session import domains

ROOT = Path(__file__).resolve().parents[1]


def write_pack(base: Path, name: str, **manifest) -> Path:
    pack = base / name
    pack.mkdir(parents=True)
    (pack / "review.md").write_text("# review\n", encoding="utf-8")
    payload = {
        "schema": domains.DOMAIN_SCHEMA,
        "name": name,
        "version": "1.0.0",
        "description": "test pack",
        "review": "review.md",
    }
    payload.update(manifest)
    (pack / "manifest.json").write_text(json.dumps(payload), encoding="utf-8")
    return pack


def test_shipped_packs_are_discoverable_and_coherent():
    packs = domains.discover()
    assert packs, "at least one shipped pack is required for the gallery"
    for pack in packs.values():
        assert pack.source == domains.SOURCE_PLUGIN
        assert pack.review_path.is_file(), pack.name
        assert pack.manifest["version"]
        assert domains.audit(pack) == [], pack.name


def test_packs_have_no_project_identifiers():
    for pack in domains.discover().values():
        for path in pack.root.rglob("*"):
            if path.suffix in {".md", ".json", ".py"}:
                assert not re.search(r"(?i)\b(?:project-|p)?\d{3}-[a-z]|\bproject-\d+", path.read_text(encoding="utf-8")), path


def test_shipped_pack_requires_the_current_core():
    pack = domains.load("ecg")
    assert pack.requires is not None
    assert domains.requires_ok(pack.requires)


def test_panel_renderer_is_separate_from_template_catalog(monkeypatch, tmp_path):
    from research_session.figures import domain_render, medical

    pack = domains.load('medical')
    assert pack.template_names == () and pack.renderer_path is None
    assert domains.audit(pack) == []
    assert pack.panel_renderer_path == pack.root / 'panels.py'
    assert domain_render.panel_module().build_bundle is medical.build_bundle
    # Checking an existing controlled export must not import project code.
    monkeypatch.chdir(tmp_path)
    project = write_pack(tmp_path / 'domains', 'medical', panel_renderer='local.py')
    (project / 'local.py').write_text('raise RuntimeError("project code")', encoding='utf-8')
    assert domain_render.panel_module().build_bundle is medical.build_bundle


def test_panel_renderer_contract(tmp_path, monkeypatch, capsys):
    from research_session.figures import domain_render, medical
    from tools import check_domains

    monkeypatch.setattr(domains, 'plugin_root', lambda: tmp_path)
    base = tmp_path / 'domains'
    with pytest.raises(ValueError, match='panel renderer'):
        domain_render.panel_module()
    assert medical.main([]) == 2
    assert 'no shipped panel renderer' in capsys.readouterr().err
    local = write_pack(tmp_path / 'project', 'local', panel_renderer='local.py')
    (local / 'local.py').write_text('raise RuntimeError()', encoding='utf-8')
    with pytest.raises(ValueError, match='reserved for shipped packs'):
        domains.load('local', local.parent)
    write_pack(tmp_path / 'invalid', 'missing', panel_renderer='../outside.py')
    with pytest.raises(ValueError, match='panel_renderer'):
        domains.load('missing', tmp_path / 'invalid')
    for name in ('first', 'extra'):
        pack = write_pack(base, name, panel_renderer='bad.py')
        (pack / 'bad.py').write_text('build_bundle = 0', encoding='utf-8')
        assert 'build_bundle' in ' '.join(check_domains.renderer_problems(domains.load(name)))
    with pytest.raises(ValueError, match='panel renderer'):
        domain_render.panel_module()


def test_ecg_baseline_example_and_inconsistent_difference(tmp_path):
    from domains.ecg.checks import check_baseline

    pack = domains.load("ecg")
    assert pack.checks == (Path(check_baseline.__file__),)
    assert check_baseline.check(check_baseline.SPEC) > 0
    spec = tmp_path / "baseline.json"
    panels = [{"csv": f"{i}.csv"} for i in range(3)]
    spec.write_text(json.dumps({"panels": panels}), encoding="utf-8")
    for panel in panels:
        (tmp_path / panel["csv"]).write_text("time_s,amplitude_mV\n0,1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="raw - baseline"):
        check_baseline.check(spec)


def test_profile_selects_domain_pack(tmp_path):
    write_pack(tmp_path / "domains", "demo")
    assert domains.for_profile({"domain": "demo"}, project_root=tmp_path).name == "demo"
    assert domains.for_profile({"project_id": "my-paper"}) is None


def test_unknown_domain_is_refused():
    with pytest.raises(ValueError, match="unknown domain"):
        domains.load("missing")
    with pytest.raises(ValueError, match="unknown domain"):
        domains.for_profile({"domain": "missing"})


def test_project_pack_shadows_shipped_pack(tmp_path):
    write_pack(tmp_path / "domains", "ecg", description="project override")
    pack = domains.for_profile({"domain": "ecg"}, project_root=tmp_path)
    assert pack.source == domains.SOURCE_PROJECT
    assert pack.manifest["description"] == "project override"
    assert domains.load("ecg").source == domains.SOURCE_PLUGIN


def test_project_domains_dir_defaults_and_rejects_escape(tmp_path):
    write_pack(tmp_path / "custom", "demo")
    profile = {"domain": "demo", "domains_dir": "custom"}
    assert domains.for_profile(profile, project_root=tmp_path).name == "demo"
    with pytest.raises(ValueError, match="project-relative"):
        domains.for_profile({"domain": "demo", "domains_dir": "../outside"}, project_root=tmp_path)


def test_requires_newer_core_is_refused(tmp_path):
    write_pack(tmp_path / "domains", "future", requires=">=99.0.0")
    with pytest.raises(ValueError, match="requires"):
        domains.load("future", roots=(tmp_path / "domains",))


@pytest.mark.parametrize(("requires", "current", "ok"), [
    (">=9.9.0", "9.10.0", True), ("10.0.0", "9.99.99", False),
    ("==9.0.0", "9.0.1", False), ("==9.0.0", "9.0.0", True),
])
def test_version_contract(requires, current, ok):
    assert domains.requires_ok(requires, current) is ok


@pytest.mark.parametrize(("field", "value"), [
    ("codeowners", ["owner", 7]), ("codeowners", [" "]),
    ("documentation", []), ("documentation", ""), ("review", "folder"),
    ("requires", "9.x"), ("templates", "index.json"),
])
def test_bad_manifest_field_is_named(tmp_path, field, value):
    pack = write_pack(tmp_path, "demo", **{field: value})
    (pack / "folder").mkdir()
    with pytest.raises(ValueError, match=field):
        domains.load("demo", roots=(tmp_path,))


def test_nearest_profile_controls_nested_discovery(tmp_path):
    root = tmp_path / "paper"
    nested = root / "work"
    write_pack(nested / "domains", "unrelated")
    write_pack(root / "local/packs", "selected")
    profile = root / ".research-session.json"
    profile.write_text(json.dumps({"project_id": "demo", "domains_dir": "local/packs"}), encoding="utf-8")
    assert domains.roots_from_cwd(nested)[0] == root / "local/packs"
    profile.write_text('{"project_id":"demo","domains_dir":42}', encoding="utf-8")
    with pytest.raises(ValueError, match="domains_dir"):
        domains.roots_from_cwd(nested)


def write_renderer(base, name, template, value):
    pack = write_pack(base, name, templates=["index.json"], renderer="render/__init__.py")
    (pack / "index.json").write_text(json.dumps({"templates": [
        {"name": template, "label": "Demo", "definition": "def.json"},
    ]}), encoding="utf-8")
    (pack / "def.json").write_text(json.dumps({"name": template, "defaults": {}}), encoding="utf-8")
    (pack / "render").mkdir()
    (pack / "render/data.py").write_text(f"VALUE = {value!r}\n", encoding="utf-8")
    (pack / "render/__init__.py").write_text(
        f"from .data import VALUE\nRENDERERS = {{{template!r}: lambda *args: VALUE}}\n", encoding="utf-8")
    return pack


def test_project_switch_isolates_renderer_relative_imports(tmp_path, monkeypatch):
    from research_session.figures import domain_render

    for name in ("one", "two", "one"):
        project = tmp_path / name
        if not project.exists():
            write_renderer(project / "domains", "local", "custom", name)
        monkeypatch.chdir(project)
        assert domain_render.call("custom", {}, {}, None) == name


def test_registry_tracks_changes_and_only_imports_the_owner(tmp_path, monkeypatch):
    from research_session.figures import bundle, domain_render

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".research-session.json").write_text('{"project_id":"demo"}', encoding="utf-8")
    assert domain_render.module_for("custom") is None
    write_renderer(tmp_path / "domains", "owner", "custom", 17)
    assert domain_render.call("custom", {}, {}, None) == 17
    unrelated = write_renderer(tmp_path / "domains", "another", "unused", 33)
    (unrelated / "render/__init__.py").write_text("raise RuntimeError('unused renderer')", encoding="utf-8")
    assert domain_render.call("custom", {}, {}, None) == 17
    write_pack(tmp_path / "domains", "review-only")
    assert bundle.list_templates(domain="review-only", roots=domains.roots_from_cwd()) == []
    (tmp_path / "domains/owner/manifest.json").unlink()
    assert domain_render.module_for("custom") is None


@pytest.mark.parametrize("name", ["custom", "flow"])
def test_conflicting_template_owners_fail_static_and_dynamic_checks(tmp_path, monkeypatch, capsys, name):
    from research_session.domains import cli
    from research_session.figures import domain_render
    from tools import check_domains

    monkeypatch.chdir(tmp_path)
    write_renderer(tmp_path / "domains", "first", name, 1)
    if name != "flow":
        write_renderer(tmp_path / "domains", "second", name, 2)
        with pytest.raises(ValueError, match="duplicate template"):
            domain_render.module_for(name)
    assert cli.main(["check"]) == 2
    assert "duplicate template" in capsys.readouterr().out
    assert check_domains.audit(False)[0] is False


def test_domain_renderer_owns_its_templates():
    from research_session.figures import domain_render

    pack = domains.load("ecg")
    loaded = domain_render.module(pack)
    declared = set(pack.template_names)
    assert {"ecg-waveform", "threshold-sweep", "matrix", "auth-flow"} <= declared
    assert declared == set(loaded.RENDERERS)
    for name in loaded.RENDERERS:
        assert domain_render.module_for(name) is loaded


@pytest.mark.parametrize("adapter", ["ecg_catalog", "ecg_panels"])
def test_legacy_adapter_reports_missing_shipped_renderer(tmp_path, monkeypatch, adapter):
    import runpy

    write_pack(tmp_path / "domains", "ecg")
    monkeypatch.setattr(domains, "plugin_root", lambda: tmp_path)
    with pytest.raises(ImportError, match="renderer"):
        runpy.run_path(str(ROOT / f"research_session/figures/{adapter}.py"))


def test_core_has_no_domain_templates():
    core = json.loads((ROOT / "references/templates/index.json").read_text(encoding="utf-8"))
    assert {entry["name"] for entry in core["templates"]} == {"flow", "roc"}
    for entry in core["templates"]:
        assert (ROOT / "references/templates" / entry["definition"]).is_file()
    for path in (ROOT / "references/templates").glob("*.json"):
        assert path.name in {"flow.json", "roc.json", "index.json"}, path.name


def test_core_figure_modules_do_not_name_domain_templates():
    figures = ROOT / "research_session/figures"
    legacy = {"ecg_catalog.py", "ecg_panels.py"}
    domain_names = sorted({name for pack in domains.discover().values() for name in pack.template_names})
    for path in sorted((ROOT / "research_session").rglob("*.py")):
        if path.parent == figures and path.name in legacy:
            continue
        text = path.read_text(encoding="utf-8")
        assert "ecg" not in text.casefold(), f"{path.name} mentions ECG"
        assert not re.search(r'bland-altman|sensor-timeseries|medical_figure|limits_source|prevalence_denominator', text, re.I), path
        if path.name != 'cli.py' or path.parent == figures:
            assert 'medical' not in text.casefold(), path
        assert not re.search(r"""['"](?:mV|Alignment at R peak)['"]""", text, re.I), path
        for name in domain_names:
            assert f'"{name}"' not in text.casefold() and f"'{name}'" not in text.casefold(), \
                f"{path.name} names domain template {name}"
    for path in (ROOT / "references/styles").glob("*.json"):
        style = json.loads(path.read_bytes())
        assert set(style.get("template_defaults", {})).isdisjoint(domain_names)
        assert set(style.get("templates", [])).isdisjoint(domain_names)


def test_domain_renderer_path_must_exist(tmp_path):
    pack = tmp_path / "bad"
    pack.mkdir()
    (pack / "review.md").write_text("# review\n", encoding="utf-8")
    (pack / "manifest.json").write_text(json.dumps({
        "schema": domains.DOMAIN_SCHEMA, "name": "bad", "version": "1.0.0", "description": "test",
        "review": "review.md", "renderer": "render.py",
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="renderer does not exist"):
        domains.load("bad", tmp_path)


def test_domain_cli_lists_shows_and_checks():
    listed = subprocess.run(
        [sys.executable, "-B", "-m", "research_session", "domain", "list"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert listed.returncode == 0, listed.stderr
    rows = json.loads(listed.stdout)["domains"]
    assert any(item["name"] == "ecg" and item["source"] == "plugin" for item in rows)

    shown = subprocess.run(
        [sys.executable, "-B", "-m", "research_session", "domain", "show", "ecg"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert shown.returncode == 0, shown.stderr
    payload = json.loads(shown.stdout)
    assert payload["name"] == "ecg"
    assert Path(payload["review"]) == domains.load("ecg").review_path

    checked = subprocess.run(
        [sys.executable, "-B", "tools/check_domains.py", "--json"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert json.loads(checked.stdout)["ok"] is True
