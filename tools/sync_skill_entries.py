# pyright: basic
"""Regenerate skill entry files from their current frontmatter and canonical link.

Each entry keeps the trigger description and adds a short self-contained quick
start plus one-level links to the canonical document.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
LINK = re.compile(r"\]\(([^)]+)\)")

TEMPLATE = """---
name: {name}
description: {description}
---

# {name}

## Quick start

Follow the [{name} instructions]({target}) for the procedure, evidence requirements and scope.
"""


def parse(path: Path) -> tuple[str, str, str]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"{path}: missing frontmatter")
    end = lines.index("---", 1)
    name = next(line.split(":", 1)[1].strip() for line in lines[1:end] if line.startswith("name:"))
    description = next(line.split(":", 1)[1].strip() for line in lines[1:end] if line.startswith("description:"))
    match = LINK.search(text)
    if match is None:
        raise ValueError(f"{path}: missing canonical link")
    return name, description, match.group(1)


def main() -> int:
    updated = 0
    for path in sorted(SKILLS.glob("*/SKILL.md")):
        name, description, target = parse(path)
        path.write_text(TEMPLATE.format(name=name, description=description, target=target),
                        encoding="utf-8", newline="\n")
        updated += 1
    print(f"updated {updated} skill entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
