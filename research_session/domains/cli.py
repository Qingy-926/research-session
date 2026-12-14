# pyright: basic
"""List, inspect, and check optional domain packs."""

from __future__ import annotations

import argparse
import subprocess
import sys

from research_session.core.jsonio import emit_json

from . import audit, discover, load, panel_owner, roots_from_cwd, template_owners


def _describe(pack):
    return {
        "name": pack.name,
        "version": pack.manifest.get("version"),
        "description": pack.manifest.get("description"),
        "source": pack.source,
        "requires": pack.requires,
        "codeowners": list(pack.codeowners),
        "documentation": pack.documentation,
        "review": str(pack.review_path),
    }


def run_checks(pack):
    results = []
    for script in pack.checks:
        try:
            completed = subprocess.run(
                [sys.executable, "-B", str(script)],
                cwd=pack.root, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            results.append({"check": str(script), "exit": None, "stdout": "", "stderr": str(exc)})
            continue
        results.append({
            "check": str(script),
            "exit": completed.returncode,
            "stdout": completed.stdout.strip(),
            "stderr": completed.stderr.strip(),
        })
    return results


def audit_reports(names, run_declared_checks, renderer_check=None):
    """Share static validation and check execution across both command entry points."""
    packs = discover(roots=roots_from_cwd())
    for name in names:
        if name not in packs:
            raise ValueError(f"unknown domain pack: {name}")
    template_owners(packs.values())
    panel_owner(packs.values())
    report = []
    failed = False
    for name in dict.fromkeys(names or packs):
        pack = packs[name]
        problems = audit(pack)
        if renderer_check and not problems:
            problems.extend(renderer_check(pack))
        checks = run_checks(pack) if run_declared_checks and not problems else []
        failed = failed or bool(problems) or any(item["exit"] != 0 for item in checks)
        report.append({**_describe(pack), "templates": list(pack.template_names), "problems": problems, "checks": checks})
    return not failed, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="research-session domain", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    show = sub.add_parser("show")
    show.add_argument("name")
    check = sub.add_parser("check", help="statically audit installed packs")
    check.add_argument("names", nargs="*", help="pack names; defaults to every installed pack")
    check.add_argument("--run-checks", action="store_true",
                       help="also execute the checks each pack declares")
    args = parser.parse_args(argv)

    try:
        if args.command == "list":
            packs = discover(roots=roots_from_cwd())
            emit_json({"domains": [_describe(pack) for pack in packs.values()]}, sort_keys=True)
            return 0
        if args.command == "check":
            ok, reports = audit_reports(args.names, args.run_checks)
            emit_json({"ok": ok, "packs": reports}, sort_keys=True)
            return 0 if ok else 2
        pack = load(args.name, roots=roots_from_cwd())
    except (ValueError, OSError) as exc:
        emit_json({"ok": False, "error": str(exc), "packs": []} if args.command == "check" else {"error": str(exc)})
        return 2
    emit_json({**_describe(pack), "manifest": pack.manifest}, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
