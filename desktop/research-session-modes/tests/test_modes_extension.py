"""Offline static contract tests for the research-session-modes candidate.

Optional host checks read the installed package and shared spec skill.
No network or host configuration writes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
RENDERER_PATH = SRC / "renderer.js"
CODEXPP_PATH = SRC / "codexpp.json"
BACKEND_PATH = SRC / "backend" / "main.mjs"
MANIFEST_PATH = ROOT / "baseline" / "MANIFEST.json"
INSTALLED_DIR = Path(
    r"C:\Users\HUAWEI\AppData\Roaming\Codex++\user_scripts\research-session-modes"
)
SKILL_PATH = Path(r"C:\Users\HUAWEI\.agents\skills\spec\SKILL.md")


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def renderer() -> str:
    assert RENDERER_PATH.is_file(), f"missing {RENDERER_PATH}"
    return read_text(RENDERER_PATH)


@pytest.fixture(scope="module")
def manifest() -> dict:
    assert MANIFEST_PATH.is_file(), f"missing {MANIFEST_PATH}"
    return json.loads(read_text(MANIFEST_PATH))


# ---------------------------------------------------------------------------
# src/renderer.js
# ---------------------------------------------------------------------------


def test_renderer_version_matches_manifest(renderer: str) -> None:
    version = json.loads(read_text(CODEXPP_PATH))["version"]
    assert f"const version = '{version}'" in renderer


def test_plan_injection_text(renderer: str) -> None:
    assert "update_plan 建立 3–10 条中文短待办" in renderer


def test_backend_reads_task_checkboxes() -> None:
    assert BACKEND_PATH.is_file(), f"missing {BACKEND_PATH}"
    text = read_text(BACKEND_PATH)
    assert "readTasks" in text
    assert "tasks.md" in text
    assert "checklist.md" in text
    assert "sessionQuery.readSession" in text
    assert r"\[([ xX])\]" in text


def test_renderer_merges_task_file(renderer: str) -> None:
    assert "mergeItems" in renderer
    assert "fileItems" in renderer
    assert "ctx.backend.call('readTasks'" in renderer
    assert "source:'file'" in renderer or "source: 'file'" in renderer


# ---------------------------------------------------------------------------
# src/codexpp.json
# ---------------------------------------------------------------------------


def test_codexpp_manifest_fields() -> None:
    meta = json.loads(read_text(CODEXPP_PATH))
    assert meta["id"] == "research-session-modes"
    assert "renderer.js" in meta["renderer"]
    assert meta["backend"]["script"] == "backend/main.mjs"


# ---------------------------------------------------------------------------
# baseline/MANIFEST.json
# ---------------------------------------------------------------------------


def test_manifest_hashes_match_files(manifest: dict) -> None:
    assert manifest["files"], "manifest lists no files"
    for entry in manifest["files"]:
        rel = entry["path"]
        path = ROOT / rel
        assert path.is_file(), f"missing baseline file {rel}"
        assert sha256(path) == entry["sha256"], f"sha256 mismatch for {rel}"
        assert len(read_text(path).splitlines()) == entry["lines"], (
            f"line count mismatch for {rel}"
        )


@pytest.mark.skipif(not INSTALLED_DIR.is_dir(), reason="local Codex++ extension unavailable")
def test_same_version_install_matches_candidate() -> None:
    installed_meta = json.loads(read_text(INSTALLED_DIR / "codexpp.json"))
    candidate_meta = json.loads(read_text(CODEXPP_PATH))
    if installed_meta["version"] != candidate_meta["version"]:
        pytest.skip("installed extension and candidate are different versions")
    for field in ("id", "renderer", "backend"):
        assert installed_meta[field] == candidate_meta[field]
    for name in ("renderer.js", "backend/main.mjs"):
        assert sha256(INSTALLED_DIR / name) == sha256(SRC / name)


# ---------------------------------------------------------------------------
# Shared spec skill
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not SKILL_PATH.is_file(), reason="shared spec skill unavailable")
def test_spec_skill_declares_native_asking_flow() -> None:
    assert SKILL_PATH.is_file(), f"missing {SKILL_PATH}"
    text = read_text(SKILL_PATH)
    for token in (
        "request_user_input",
        "AskUserQuestion",
        "直接执行",
        "先说明如何做",
        "未选择",
    ):
        assert token in text, f"SKILL.md missing {token!r}"
