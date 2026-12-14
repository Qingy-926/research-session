"""Command-level golden snapshots for the host-facing CLI surface.

These snapshots pin stdout, stderr and exit codes for representative offline
commands. They are intentionally normalized only for temporary paths, plugin
root and timestamps; contract hashes and decisions stay visible.

Regenerate with::

    $env:UPDATE_CLI_SNAPSHOTS = "1"; python -m pytest tests/golden_cli -q
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOTS = Path(__file__).resolve().parent / "snapshots"
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _sha(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _preflight_fixture(tmp: Path) -> list[str]:
    reviews = tmp / "project-999-fixture" / "01-资料" / "reviews"
    reviews.mkdir(parents=True)
    protocol = _write(reviews / "protocol.md", "Frozen synthetic protocol input.\n")
    pack = _write(reviews / "pack.md", "Synthetic evidence, no real research.\n")
    inputs = _write(
        reviews / "inputs.json",
        json.dumps(
            {"review_id": "golden-review", "point": 2,
             "files": [{"path": str(protocol), "sha256": _sha(protocol)}]},
            ensure_ascii=False,
        ),
    )
    return ["review", "preflight", "--pack", str(pack), "--point", "2", "--inputs", str(inputs)]


def _citation_fixture(tmp: Path, *, note: bool) -> list[str]:
    _write(tmp / "source.txt", "Verified quote appears here in the source.\n")
    _write(
        tmp / "sources.json",
        json.dumps({"sources": [{"id": "S1", "verified": True, "path": "source.txt",
                                 "quote": "Verified quote", "locator": "p.1", "access": "full_text"}]}),
    )
    draft = "A verified statement [[cite:S1]]."
    if note:
        draft += " 检索限制：仅本地样例。"
    _write(tmp / "draft.md", draft)
    arguments = ["claim", "--draft", str(tmp / "draft.md"),
                 "--sources", str(tmp / "sources.json"), "--require-search-note"]
    return arguments


def _evidence_fixture(tmp: Path) -> list[str]:
    _write(tmp / "source.txt", "Verified quote appears here in the source.\n")
    _write(
        tmp / "sources.json",
        json.dumps({"sources": [{"id": "S1", "verified": True, "path": "source.txt",
                                 "quote": "Verified quote appears", "locator": "p.1",
                                 "access": "full_text"}]}),
    )
    return ["evidence-context", "--sources", str(tmp / "sources.json"), "--id", "S1"]


CASES = {
    "audit_probe": lambda tmp: ["review", "dispatch", "--probe"],
    "audit_contract_point1": lambda tmp: ["review", "dispatch", "--show-contract", "--point", "1"],
    "audit_contract_point2": lambda tmp: ["review", "dispatch", "--show-contract", "--point", "2"],
    "audit_contract_point3": lambda tmp: ["review", "dispatch", "--show-contract", "--point", "3"],
    "figure_list_styles": lambda tmp: ["figure", "list", "styles"],
    "figure_list_templates": lambda tmp: ["figure", "list", "templates"],
    "repro_status_missing": lambda tmp: ["repro", "status",
                                         "--profile", str(tmp / "missing.json")],
    "session_status_missing": lambda tmp: ["guard", "status",
                                           "--state", str(tmp / "missing.json")],
    "citation_guard_pass": lambda tmp: _citation_fixture(tmp, note=True),
    "citation_guard_missing_note": lambda tmp: _citation_fixture(tmp, note=False),
    "evidence_context_select": _evidence_fixture,
    "review_preflight_minimal": _preflight_fixture,
}


def _clean(value, tmp: Path):
    if isinstance(value, str):
        for path in (str(tmp), str(ROOT)):
            value = value.replace(path, "<PATH>")
            value = value.replace(path.replace("\\", "\\\\"), "<PATH>")
        if "<PATH>" in value:
            value = re.sub(r"\\+", "/", value)
        return TIMESTAMP.sub("<TIMESTAMP>", value)
    if isinstance(value, list):
        return [_clean(item, tmp) for item in value]
    if isinstance(value, dict):
        result = {key: _clean(item, tmp) for key, item in value.items()}
        for key, source in (("dispatch_sha256", "audit_dispatch.py"), ("preflight_sha256", "review/preflight.py")):
            if key in result:
                assert result[key] == _sha(ROOT / "research_session" / source)
                result[key] = "<SHA256>"
        return result
    return value


def _normalize(text: str, tmp: Path) -> str:
    text = text.replace("\r\n", "\n")
    try:
        data = json.loads(text)
    except ValueError:
        for value in (str(tmp), str(ROOT)):
            text = text.replace(value, "<PATH>")
        return TIMESTAMP.sub("<TIMESTAMP>", text)
    return json.dumps(_clean(data, tmp), ensure_ascii=False, sort_keys=True)


def _run(name: str, tmp: Path) -> dict:
    arguments = CASES[name](tmp)
    environment = {k: v for k, v in os.environ.items() if not k.startswith("RESEARCH_SESSION_")}
    environment.update({
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "HOME": str(tmp / "home"),
        "USERPROFILE": str(tmp / "home"),
        "RESEARCH_SESSION_LEDGER_DIR": str(tmp / "ledger"),
    })
    completed = subprocess.run(
        [sys.executable, "-B", "-m", "research_session", *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
    )
    return {
        "exit": completed.returncode,
        "stdout": _normalize(completed.stdout, tmp),
        "stderr": _normalize(completed.stderr, tmp),
    }


@pytest.mark.parametrize("name", sorted(CASES))
def test_cli_snapshot(name, tmp_path):
    actual = _run(name, tmp_path)
    target = SNAPSHOTS / f"{name}.json"

    if os.environ.get("UPDATE_CLI_SNAPSHOTS") == "1":
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(actual, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return

    expected = json.loads(target.read_text(encoding="utf-8"))
    assert actual == expected, (
        f"{name} changed.\n"
        f"exit: {actual['exit']} != {expected['exit']}\n"
        f"stdout:\n{actual['stdout']}\n--- expected ---\n{expected['stdout']}\n"
        f"stderr:\n{actual['stderr']}\n--- expected ---\n{expected['stderr']}"
    )
