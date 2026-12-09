import json
import os
import subprocess
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def test_linked_shared_entry_finds_the_complete_plugin(tmp_path):
    shared = tmp_path / "shared-entry"
    target = PLUGIN_ROOT / "skills" / "research-session"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(shared), str(target)],
                       capture_output=True, check=True)
    else:
        shared.symlink_to(target, target_is_directory=True)
    result = subprocess.run(
        [sys.executable, "-B", str(shared / "scripts" / "audit_dispatch.py"),
         "--show-contract", "--point", "1"],
        capture_output=True, text=True, encoding="utf-8", check=True, cwd=tmp_path,
    )
    payload = json.loads(result.stdout)
    assert payload["schema_validated"] and payload["local_only"]
    assert payload["contract"]["checklist"]["count"] > 0
