"""A release edit keeps the contract stable unless it changes a review criterion."""

import argparse
import hashlib
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Protocol, cast
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))


class AuditModule(Protocol):
    def make_binding(self, args: argparse.Namespace, model: str, body_sha: str) -> dict[str, object]: ...


class SplitRuleBindingTest(unittest.TestCase):
    def test_release_edits_keep_the_binding_and_a_checklist_edit_changes_it(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules), patch.object(sys, "path", list(sys.path)):
            root = Path(directory)
            copied = root / "skill"
            for directory in ("scripts", "references"):
                _ = shutil.copytree(ROOT / directory, copied / directory,
                                    ignore=shutil.ignore_patterns("__pycache__"))
            script = copied / "scripts" / "audit_dispatch.py"
            spec = importlib.util.spec_from_file_location("split_binding_audit", script)
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            audit = cast(AuditModule, cast(object, module))
            source = root / "protocol.md"
            _ = source.write_bytes(b"fixture protocol\n")
            manifest = root / "inputs.json"
            _ = manifest.write_text(json.dumps({"review_id": "rule-split-fixture",
                "files": [{"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}]}), encoding="utf-8")
            args = argparse.Namespace(inputs=str(manifest), pack=str(root / "pack.md"),
                reference=str(copied / "references/review" / "codex-review-pack.md"), point=1)
            before = audit.make_binding(args, "fixture-review-model", "0" * 64)
            for relative in ("references/entry/research-session.md", "references/project-work.md", "references/scientific-figures.md",
                             "scripts/audit_dispatch.py"):
                path = copied / relative
                change = b"\n# Optional release note.\n"
                _ = path.write_bytes(path.read_bytes() + change)
            self.assertEqual(before, audit.make_binding(args, "fixture-review-model", "0" * 64))
            reference = Path(args.reference)
            _ = reference.write_bytes(reference.read_bytes().replace(b"- [ ] ", b"- [ ] Revised criterion: ", 1))
            self.assertNotEqual(before["rules_sha256"],
                                audit.make_binding(args, "fixture-review-model", "0" * 64)["rules_sha256"])


if __name__ == "__main__":
    _ = unittest.main()
