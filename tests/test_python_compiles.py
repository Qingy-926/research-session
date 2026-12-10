"""Every shipped Python file must compile."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_PARTS = {"备份", "隔离", "隔离区", "04-验证", "01-资料", "dist", "__pycache__", ".git", ".pytest_cache", ".venv"}


def python_files():
    for folder, directories, names in os.walk(ROOT):
        directories[:] = sorted(set(directories) - SKIP_PARTS)
        for name in sorted(names):
            if name.endswith(".py"):
                yield Path(folder, name)


def test_all_python_files_compile():
    failed = []
    for path in python_files():
        try:
            compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as exc:
            failed.append((str(path.relative_to(ROOT)), str(exc)))
    assert not failed, failed
