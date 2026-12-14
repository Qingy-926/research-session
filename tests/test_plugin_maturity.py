"""Maturity checks for marketplace, skill entries, host hooks and evals."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_marketplace_matches_plugin_manifest():
    marketplace = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    entry = marketplace["plugins"][0]
    assert entry["name"] == plugin["name"]
    assert entry["version"] == plugin["version"]
    assert entry["source"] == "./"
    assert marketplace["name"] == plugin["name"]
    assert marketplace["metadata"]["version"] == plugin["version"]
    assert marketplace["metadata"]["description"] == plugin["description"]
    assert marketplace["owner"]["name"].strip()
    assert len({item["name"] for item in marketplace["plugins"]}) == len(marketplace["plugins"])


def test_skill_entries_are_self_contained():
    for path in sorted((ROOT / "skills").glob("*/SKILL.md")):
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\n"), path
        assert "## Quick start" in text, path
        assert "](" in text, path
        assert len(text.splitlines()) >= 10, path


def test_host_hooks_and_git_hooks_coexist():
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert "SessionStart" in hooks["hooks"]
    assert (ROOT / "hooks" / "pre-commit").is_file()
    assert (ROOT / "hooks" / "README.md").is_file()


def test_structural_evals_pass():
    result = subprocess.run(
        [sys.executable, "-B", "evals/run.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_trigger_in_body_only_does_not_pass(tmp_path, monkeypatch, capsys):
    from evals import run

    skill = tmp_path / "skills/demo/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\ndescription: Other\n---\nTarget phrase\n", encoding="utf-8")
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{"skill": "demo", "triggers": ["Target phrase"]}]), encoding="utf-8")
    monkeypatch.setattr(run, "CASES", cases)
    monkeypatch.setattr(run, "ROOT", tmp_path)
    assert run.main() == 1
    assert json.loads(capsys.readouterr().out)["failures"][0]["missing_triggers"] == ["Target phrase"]


@pytest.mark.parametrize("mutation", ["omit", "duplicate", "mixed", "collision", "prompt"])
def test_trigger_inventory_rejects_ambiguous_entries(tmp_path, monkeypatch, capsys, mutation):
    from evals import run

    cases = []
    for name in ("first", "second"):
        path = tmp_path / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        extra = {"mixed": " 中文", "collision": " first"}.get(mutation, "") if name == "second" else ""
        path.write_text(f"---\nname: {name}\ndescription: Use for {name}{extra}.\n---\n", encoding="utf-8")
        cases.append({"skill": name, "triggers": [name], "prompt": f"Choose {name}"})
    if mutation == "omit":
        cases.pop()
    elif mutation == "duplicate":
        cases.append(cases[0])
    elif mutation == "prompt":
        cases[1]["prompt"] = cases[0]["prompt"]
    fixture = tmp_path / "cases.json"
    fixture.write_text(json.dumps(cases), encoding="utf-8")
    monkeypatch.setattr(run, "CASES", fixture)
    monkeypatch.setattr(run, "ROOT", tmp_path)
    assert run.main() == 1
    assert json.loads(capsys.readouterr().out)["failures"]
