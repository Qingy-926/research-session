"""Import the same implementation objects that production code uses."""

from __future__ import annotations

import hashlib
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_package(name):
    module = import_module(f"research_session.{name}")
    assert Path(module.__file__).resolve().is_relative_to(ROOT / "research_session")
    return module


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
