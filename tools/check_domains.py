# pyright: basic
"""Audit installed domain packs.

Static checks come from ``research_session.domains.audit``; this tool adds the
dynamic parts the core must not do on its own: loading each pack's renderer to
compare declared templates against ``RENDERERS``, and optionally executing the
checks the pack declares.

Usage::

    python tools/check_domains.py [--run-checks] [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research_session import domains  # noqa: E402
from research_session.domains.cli import audit_reports  # noqa: E402
from research_session.figures import domain_render  # noqa: E402


def renderer_problems(pack: domains.DomainPack) -> list[str]:
    try:
        if pack.panel_renderer_path is not None:
            domain_render.load_panels(pack)
        if pack.renderer_path is None:
            return []
        loaded = domain_render.module(pack)
    except Exception as exc:  # noqa: BLE001 - a broken pack must be reported, not raised
        return [f"renderer failed to load: {exc}"]
    declared = set(pack.template_names)
    renderers = getattr(loaded, "RENDERERS", None)
    if not isinstance(renderers, Mapping) or not all(isinstance(key, str) for key in renderers):
        return ["RENDERERS must map template names to callables"]
    provided = set(renderers)
    problems = []
    if invalid := sorted(name for name, renderer in renderers.items() if not callable(renderer)):
        problems.append(f"non-callable renderers: {invalid}")
    if missing := sorted(declared - provided):
        problems.append(f"declared templates without a renderer: {missing}")
    if extra := sorted(provided - declared):
        problems.append(f"rendered templates not declared in an index: {extra}")
    return problems


def audit(run_declared_checks: bool) -> tuple[bool, list[dict]]:
    try:
        ok, reports = audit_reports([], run_declared_checks, renderer_problems)
    except (OSError, ValueError) as exc:
        return False, [{"name": None, "problems": [str(exc)]}]
    for report in reports:
        for field in ("review", "description", "documentation", "codeowners"):
            report.pop(field)
        for check in report["checks"]:
            check["check"] = Path(check["check"]).name
    if not reports:
        ok = False
        reports.append({"name": None, "problems": ["no domain packs discovered"]})
    return ok, reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-checks", action="store_true", help="execute each pack's declared checks")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args(argv)
    ok, reports = audit(args.run_checks)
    if args.json:
        print(json.dumps({"ok": ok, "packs": reports}, sort_keys=True))
        return 0 if ok else 1
    for report in reports:
        head = report.get("name") or "<none>"
        print(f"{head} [{report.get('source', '-')}] requires={report.get('requires') or '-'}")
        for problem in report.get("problems", []):
            print(f"  problem: {problem}")
        for check in report.get("checks", []):
            state = "ok" if check["exit"] == 0 else f"exit {check['exit']}"
            print(f"  check: {check['check']} {state}")
    print("domains: ok" if ok else "domains: failed")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
