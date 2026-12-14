# pyright: basic
"""List, preview, render, and check scientific figures."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from research_session.core.jsonio import emit_json
from research_session.figures.bundle import list_styles, list_templates, object_at


def _print_styles():
    print("styles:")
    for entry in list_styles():
        print(f"  {entry['name']:<10} {entry['label']}")


def _print_templates(include_domains=False, domain=None):
    entries = list_templates(include_domains=include_domains, domain=domain)
    print("templates:")
    for entry in entries:
        scope = f" [{entry['domain']}]" if entry.get("domain") else ""
        print(f"  {entry['name']:<14} {entry['label']}{scope}")
        for example in entry.get("examples", []):
            print(f"  {'':<14} example: {example}")


def _print_report(report):
    print(f"status: {report['status']}")
    if "scope" in report:
        print(report["scope"])
    for check in report["checks"]:
        print(f"  {check['name']:<22} {check['status']:<5} {check['detail']}")


def _produce(args):
    preview = args.command == "preview"
    spec = object_at(json.loads(args.spec.read_bytes()), "spec")
    if "template" in spec:
        route = "template"
    elif "nodes" in spec or "edges" in spec:
        route = "diagram"
    elif "panels" in spec:
        route = "panels"
    else:
        raise ValueError("spec: expected a template, panels, or editable diagram nodes and edges")

    share = getattr(args, "share", False)
    include_tables = getattr(args, "include_tables", False)
    if route != "panels" and (share or include_tables):
        raise ValueError("--share and --include-tables apply only to panel exports")
    if route != "template" and args.style is not None:
        raise ValueError("--style applies only to template specs")

    if route == "diagram":
        from research_session.figures.diagram import build_bundle

        build_bundle(args.spec, args.output_dir, preview=preview)
    elif route == "panels":
        from research_session.figures.domain_render import panel_module

        panel_module().build_bundle(args.spec, args.output_dir, share=share, include_tables=include_tables,
                                    preview=preview, pptx=getattr(args, 'pptx', False))
    else:
        import matplotlib

        matplotlib.use("Agg")
        from research_session.figures.kit import render

        report = render(args.spec, args.output_dir, args.style, preview=preview,
                        pptx=getattr(args, "pptx", False))
        if report is not None:
            print(args.output_dir.resolve())
            _print_report(report)
            return 0 if report["status"] != "fail" else 2
    print((args.output_dir / "preview.png" if preview else args.output_dir).resolve())
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("list", help="list available styles or templates")
    listing.add_argument("kind", choices=("styles", "templates"))
    listing.add_argument("--all", action="store_true", dest="all_domains",
                         help="merge every installed domain pack's templates")
    listing.add_argument("--domain", help="list the templates of one domain pack")

    for name, help_text in (("preview", "render a local PNG proof only"),
                            ("render", "export a template, panel figure or editable diagram")):
        producing = commands.add_parser(name, help=help_text)
        producing.add_argument("spec", type=Path)
        producing.add_argument("output_dir", type=Path, help="new output directory")
        producing.add_argument("--style", help="override the style named in a template spec")
        if name == "render":
            producing.add_argument("--share", action="store_true", help="require approved panels")
            producing.add_argument("--include-tables", action="store_true", help="include approved display tables")
            producing.add_argument("--pptx", action="store_true",
                                   help="also export an editable PowerPoint deck for supported templates")

    checking = commands.add_parser("check", help="recheck exports from an existing output directory")
    checking.add_argument("output_dir", type=Path)
    checking.add_argument("--json", action="store_true", help="print the check report as JSON")
    check_mode = checking.add_mutually_exclusive_group()
    check_mode.add_argument("--write", action="store_true", help="rewrite figure-check.json with this report")
    check_mode.add_argument("--delivery-review", type=Path,
                          help="require strict PPTX delivery checks and a bound visual sign-off JSON")

    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            if args.kind == "styles":
                _print_styles()
            else:
                _print_templates(getattr(args, "all_domains", False), getattr(args, "domain", None))
            return 0
        if args.command in ("preview", "render"):
            return _produce(args)
        from research_session.figures.kit import check_outputs

        report = check_outputs(args.output_dir, delivery_review=args.delivery_review)
        if args.write:
            (args.output_dir / "figure-check.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.json:
            emit_json(report, ensure_ascii=False, indent=2)
        else:
            _print_report(report)
        return 0 if report["status"] != "fail" else 2
    except (OSError, ValueError, ImportError, KeyError, OverflowError, csv.Error) as error:
        dependency = {"matplotlib": "matplotlib", "pptx": "python-pptx", "openpyxl": "openpyxl"}
        package = dependency.get(getattr(error, "name", "") or "")
        hint = f"; install {package} in the Python environment used for figures" if package else ""
        print(f"figure: {error}{hint}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
