# pyright: basic
"""Unified command entry: ``python -m research_session <group> [verb] ...``.

The legacy ``scripts/*.py`` files remain shims. This module only dispatches to
the package implementations and preserves each command's own parser, exit code
and JSON output.
"""

from __future__ import annotations

import importlib
import sys

from research_session import __version__

TARGETS = {
    ("review", "dispatch"): ("research_session.audit_dispatch", "main"),
    ("review", "point"): ("research_session.review.point", "main"),
    ("review", "preflight"): ("research_session.review.preflight", "main"),
    ("review", "prepare"): ("research_session.review.prepare", "main"),
    ("review", "task"): ("research_session.review.task", "main"),
    ("review", "evidence"): ("research_session.review.evidence", "main"),
    ("review", "manifest"): ("research_session.review.manifest", "main"),
    ("guard", None): ("research_session.session_guard", "main"),
    ("repro", None): ("research_session.governance.repro", "main"),
    ("logs", None): ("research_session.governance.logs", "main"),
    ("claim", None): ("research_session.governance.citation_guard", "main"),
    ("evidence-context", None): ("research_session.governance.evidence_context", "main"),
    ("autonomy", None): ("research_session.governance.autonomy", "main"),
    ("figure", None): ("research_session.figures.cli", "main"),
    ("medical", None): ("research_session.figures.medical", "main"),
    ("diagram", None): ("research_session.figures.diagram", "main"),
    ("research-figure", None): ("research_session.figures.research", "main"),
    ("domain", None): ("research_session.domains.cli", "main"),
}

HELP = """usage: python -m research_session <group> [verb] [options]

groups:
  review dispatch|point|preflight|prepare|task|evidence|manifest
      dispatch   送审或本地预检
      point      单命令推进一个复核点并生成整改工单
      preflight  只读预检，不发送、不写台账
      prepare    校验草稿并原子发布复核包
      task       签发、迁移或撤销复核授权
      evidence   渲染源码摘录或运行显式验证命令
      manifest   从受控原件生成输入清单
  guard
      in-session 授权计划与动作状态守卫
  repro | logs | claim | evidence-context | autonomy
  figure | medical | diagram | research-figure
  domain list|show|check
      domain check 同时做静态审计与声明的检查

options:
  -h, --help       显示本帮助
  -V, --version    显示插件版本

Run `<group> [verb] --help` for the exact options. Legacy scripts/*.py remain
compatible shims.
"""


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] in {"-h", "--help"}:
        sys.stdout.write(HELP)
        return 0
    if arguments[0] in {"-V", "--version"}:
        sys.stdout.write(f"research-session {__version__}\n")
        return 0

    group = arguments[0]
    rest = arguments[1:]
    verb = None
    if group == "review":
        if not rest or rest[0] in {"-h", "--help"}:
            sys.stdout.write(HELP)
            return 0
        verb, rest = rest[0], rest[1:]

    target = TARGETS.get((group, verb))
    if target is None:
        sys.stderr.write(f"unknown command: {group}" + (f" {verb}" if verb else "") + "\n"
                         "run 'python -m research_session --help' for available commands\n")
        return 2

    module_name, function_name = target
    module = importlib.import_module(module_name)
    return getattr(module, function_name)(rest) or 0


if __name__ == "__main__":
    raise SystemExit(main())
