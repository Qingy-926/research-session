# pyright: basic
"""Run the repository's local quality gate.

Default: compile every Python source, audit domain packs, and run the offline
test suite without the ``slow`` marker.
``--quick`` runs only the contract/compile smoke set.
``--all`` includes the slow rendering suite.
``--lint`` additionally requires ruff and pyright.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SMOKE = (
    "tests/test_python_compiles.py",
    "tests/test_contracts.py",
    "tests/test_dual_host.py",
    "tests/test_docs_consistency.py",
    "tests/test_cli_entry.py",
    "tests/test_plugin_maturity.py",
    "tests/test_project_profile.py",
    "tests/test_domain_packs.py",
    "tests/test_domain_governance.py",
    "tests/core",
    "tests/review",
    "tests/golden_cli",
)


def run(name: str, command: list[str]) -> int:
    print(f"== {name} ==", flush=True)
    return subprocess.run(command, cwd=ROOT).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="compile plus the smoke test set")
    parser.add_argument("--all", action="store_true", help="include the slow rendering suite")
    parser.add_argument("--lint", action="store_true", help="require ruff and pyright")
    args = parser.parse_args(argv)

    codes = [run("compile", [sys.executable, "-m", "compileall", "-q", "skills", "scripts", "research_session", "tests", "tools"])]

    if args.lint:
        for tool, options in (("ruff", ["check", "scripts", "research_session", "tools", "domains"]), ("pyright", [])):
            executable = shutil.which(tool)
            if not executable:
                parser.error(f"--lint requires {tool}")
            codes.append(run(tool, [executable, *options]))

    codes.append(run("domains", [sys.executable, "tools/check_domains.py"]))

    tests = list(SMOKE) if args.quick else ["tests"]
    marker = [] if args.all else ["-m", "not slow"]
    codes.append(run("pytest", [sys.executable, "-m", "pytest", *tests, "-q", *marker]))
    return max(codes)


if __name__ == "__main__":
    raise SystemExit(main())
