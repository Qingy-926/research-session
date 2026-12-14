"""A copied runtime must distinguish implementation drift from changed criteria."""

import hashlib
import json
import shutil
import subprocess
import sys

from support import ROOT


def test_release_edits_keep_the_binding_and_a_checklist_edit_changes_it(tmp_path):
    for name in ("research_session", "references"):
        shutil.copytree(ROOT / name, tmp_path / name, ignore=shutil.ignore_patterns("__pycache__"))
    source = tmp_path / "protocol.md"
    source.write_bytes(b"fixture protocol\n")
    (tmp_path / "inputs.json").write_text(json.dumps({"review_id": "rule-split-fixture", "files": [
        {"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}]}), encoding="utf-8")

    def binding():
        code = """
import argparse, json
from research_session import audit_dispatch as audit
args = argparse.Namespace(inputs='inputs.json', pack='pack.md', reference=audit.REFERENCE_MD, point=1)
print(json.dumps(audit.make_binding(args, 'fixture-review-model', '0'*64)))
"""
        return json.loads(subprocess.check_output([sys.executable, '-E', '-S', '-B', '-c', code], cwd=tmp_path))

    before = binding()
    for name in ('references/entry/research-session.md', 'references/project-work.md',
                 'references/scientific-figures.md', 'research_session/audit_dispatch.py', 'research_session/core/jsonio.py'):
        with (tmp_path / name).open('ab') as stream:
            stream.write(b'\n# Optional release note.\n')
    assert before == binding()
    reference = tmp_path / 'references/review/codex-review-pack.md'
    reference.write_bytes(reference.read_bytes().replace(b'- [ ] ', b'- [ ] Revised criterion: ', 1))
    assert before['rules_sha256'] != binding()['rules_sha256']
