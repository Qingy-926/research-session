"""Smoke tests for the unified ``python -m research_session`` entry."""

from __future__ import annotations

import ast
import importlib
import inspect
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*arguments: str):
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-m", "research_session", *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def test_help_lists_groups():
    result = run("--help")
    assert result.returncode == 0
    assert "review dispatch" in result.stdout
    assert "figure" in result.stdout
    assert "domain list|show|check" in result.stdout
    assert "--version" in result.stdout


def test_version_is_available_without_loading_a_subcommand():
    from research_session import __version__

    result = run("--version")
    assert result.returncode == 0
    assert result.stdout.strip() == f"research-session {__version__}"


def test_dispatch_contract_matches_legacy_shim():
    unified = run("review", "dispatch", "--show-contract", "--point", "1")
    legacy = subprocess.run(
        [sys.executable, "-B", "scripts/audit_dispatch.py", "--show-contract", "--point", "1"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert unified.returncode == legacy.returncode == 0
    assert unified.stdout == legacy.stdout
    assert json.loads(unified.stdout)["contract"]["version"] == "research-session/response-contract/v1.2"


def test_figure_list_is_available_through_the_entry():
    result = run("figure", "list", "templates")
    assert result.returncode == 0
    assert result.stdout.startswith("templates:")


def test_unknown_command_is_refused():
    result = run("nope")
    assert result.returncode == 2
    assert "unknown command" in result.stderr


def test_all_dispatcher_targets_resolve():
    from research_session.cli import TARGETS

    implementations = {'.'.join(p.relative_to(ROOT).with_suffix('').parts)
                       for p in (ROOT / 'research_session').rglob('*.py')
                       if p.stem != 'cli' or p.parent.name in {'figures', 'domains'}
                       if any(isinstance(n, ast.FunctionDef) and n.name == 'main'
                              for n in ast.parse(p.read_bytes()).body)}
    assert implementations == {name for name, _ in TARGETS.values()}
    for module_name, function_name in TARGETS.values():
        module = importlib.import_module(module_name)
        inspect.signature(getattr(module, function_name)).bind([])


def test_scripts_directory_only_contains_shims(monkeypatch):
    scripts = ROOT / 'scripts'
    monkeypatch.syspath_prepend(str(scripts))
    targets = set()
    for path in sorted(scripts.glob('*.py')):
        tree = ast.parse(path.read_bytes())
        assert not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda))
                       for n in ast.walk(tree)), path
        target, = [n for n in tree.body if isinstance(n, ast.ImportFrom) and n.names[0].asname == '_impl']
        name = f'{target.module}.{target.names[0].name}'
        assert name.startswith('research_session.') and name not in targets
        targets.add(name)
        assert importlib.import_module(path.stem) is importlib.import_module(name), path
    assert len(targets) == 49


def test_linked_shared_entry_finds_the_complete_plugin(tmp_path):
    shared = tmp_path / 'shared-entry'
    if os.name == 'nt':
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(shared), str(ROOT)], capture_output=True, check=True)
    else:
        shared.symlink_to(ROOT, target_is_directory=True)
    result = subprocess.run(
        [sys.executable, '-B', str(shared / 'scripts' / 'audit_dispatch.py'),
         '--show-contract', '--point', '1'],
        capture_output=True, text=True, encoding='utf-8', check=True, cwd=tmp_path,
    )
    payload = json.loads(result.stdout)
    assert payload['schema_validated'] and payload['local_only']
    assert payload['contract']['checklist']['count'] > 0


def test_package_does_not_depend_on_scripts_path(tmp_path):
    shutil.copytree(ROOT / 'research_session', tmp_path / 'research_session',
                    ignore=shutil.ignore_patterns('__pycache__'))
    code = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import research_session.review.evidence as evidence\n"
        "import research_session.review.publication as publication\n"
        "print(callable(evidence.lint_pack) and callable(publication.receipt_bytes))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", code, str(tmp_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("True")


def test_import_kit_preserves_selected_backend():
    code = "import matplotlib as m; m.use('svg'); import research_session.figures.kit; assert m.get_backend() == 'svg'"
    subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, timeout=60, check=True)
