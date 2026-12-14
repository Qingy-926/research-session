# pyright: basic
"""Create a domain pack skeleton.

A new pack starts as review criteria only. ``--with-renderer`` adds a working
example template, renderer and check so the whole contract is visible and
runnable immediately.

Usage::

    python tools/new_domain.py <name> --description "..." [--root domains] [--with-renderer]
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")

REVIEW = """# {title} 领域检查档案

仅在项目 profile 声明 `"domain": "{name}"`，且任务涉及该领域时按需加载；此表不是普适科研标准，也不预设结果。

- **层级和泄漏**：TODO 写明主体、分组与切片的实际划分，以及 train/validation/test 之间是否共享来源。
- **操作点**：TODO 写明校准、阈值、选模和部署评价各用哪一个数据源。
- **随机和统计**：TODO 写明哪些随机轴必须分开、哪些样本不能冒充独立个体。
- **主张等级**：TODO 写明算法效应、群体构成效应、机制诊断与外部效度各需什么证据。
- **阴性结果**：TODO 写明方法主张未达门槛时如何关闭该主张，以及哪些机制证据仍需单独检查。

本档案只写领域通用判据，不写任何具体项目的编号、路径、结果或结论。项目状态、有效总账与预注册仍以项目自身文件为准。
"""

RENDERER = '''"""{title} renderers, loaded lazily by the core figure registry."""

from __future__ import annotations

from matplotlib import pyplot as plt


def render_example(spec, style, ctx):
    width = float(ctx.real(spec.get("width_in", 4.0), "width_in"))
    height = float(ctx.real(spec.get("height_in", 2.5), "height_in"))
    fig = plt.figure(figsize=(width, height), layout="constrained")
    ax = fig.add_subplot(111)
    ax.plot([0.0, 1.0, 2.0], [0.0, 1.0, 0.0], color="#202322", linewidth=0.8)
    ax.set_xlabel(ctx.text(spec.get("x_label", "x"), "x_label"))
    ax.set_ylabel(ctx.text(spec.get("y_label", "y"), "y_label"))
    return fig, {{"width_in": width, "height_in": height}}


RENDERERS = {{"{template}": render_example}}
GRID_CHECK = {{"{template}"}}
PLOT_TEMPLATES = {{"{template}"}}
'''

CHECK = '''"""Mechanical check for the example spec; replace with a real invariant."""

from __future__ import annotations

import json
from pathlib import Path

SPEC = Path(__file__).resolve().parents[1] / "examples" / "example.json"


def check(spec: Path = SPEC) -> int:
    data = json.loads(spec.read_text(encoding="utf-8"))
    if data.get("template") != "{template}":
        raise ValueError(f"{{spec.name}}: expected the {template} template")
    return 1


if __name__ == "__main__":
    check()
    print(f"{{SPEC.name}}: example spec OK")
'''


def write(path: Path, text: str) -> None:
    if path.exists():
        raise SystemExit(f"refusing to overwrite: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def manifest(name: str, description: str, with_renderer: bool) -> dict:
    payload = {
        "schema": "research-session/domain/v1",
        "name": name,
        "version": "0.1.0",
        "requires": ">=9.0.0",
        "description": description,
        "codeowners": [],
        "documentation": "review.md",
        "review": "review.md",
    }
    if with_renderer:
        payload["renderer"] = "render/__init__.py"
        payload["templates"] = ["templates/index.json"]
        payload["examples"] = ["examples/example.json"]
        payload["checks"] = ["checks/check_example.py"]
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--description", required=True)
    parser.add_argument("--root", type=Path, default=ROOT / "domains")
    parser.add_argument("--with-renderer", action="store_true",
                        help="also create a runnable example template, renderer and check")
    args = parser.parse_args(argv)

    if NAME.fullmatch(args.name) is None:
        parser.error("domain names use lowercase letters, digits and hyphens")
    target = args.root / args.name
    if target.exists():
        parser.error(f"domain already exists: {target}")

    title = args.name.replace("-", " ").title()
    write(target / "manifest.json",
          json.dumps(manifest(args.name, args.description, args.with_renderer), ensure_ascii=False, indent=2) + "\n")
    write(target / "review.md", REVIEW.format(name=args.name, title=title))
    if args.with_renderer:
        template = f"{args.name}-example"
        write(target / "render" / "__init__.py", RENDERER.format(title=title, template=template))
        write(target / "templates" / "index.json", json.dumps({
            "templates": [{
                "name": template,
                "label": f"{title} example",
                "definition": "example.json",
                "examples": ["../examples/example.json"],
            }]
        }, ensure_ascii=False, indent=2) + "\n")
        write(target / "templates" / "example.json", json.dumps({
            "name": template,
            "label": f"{title} example",
            "description": "Replace with a real template; defaults must stay renderable.",
            "defaults": {"width_in": 4.0, "height_in": 2.5},
        }, ensure_ascii=False, indent=2) + "\n")
        write(target / "examples" / "example.json", json.dumps({
            "template": template,
            "style": "journal-classic",
            "x_label": "x",
            "y_label": "y",
        }, ensure_ascii=False, indent=2) + "\n")
        write(target / "checks" / "check_example.py", CHECK.format(template=template))
    print(f"domain created: {target}")
    print("next: run python tools/check_domains.py --run-checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
