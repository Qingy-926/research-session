# pyright: basic
"""Structural trigger evals for the shipped skill entries.

These cases do not call a model. They check that each expected skill exists and
that its frontmatter description still contains the trigger phrases users rely
on. Behavioural evals belong to a host/provider run.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals" / "cases" / "skill-triggers.json"


def main() -> int:
    payload = json.loads(CASES.read_text(encoding="utf-8"))
    cases = payload.get("cases") if isinstance(payload, dict) else payload
    if not isinstance(cases, list) or not cases:
        print(json.dumps({"error": "evals/cases/skill-triggers.json has no cases"}, ensure_ascii=False))
        return 2

    failures = []
    descriptions = {}
    for path in sorted((ROOT / "skills").glob("*/SKILL.md")):
        name = path.parent.name
        header, separator, _ = path.read_text(encoding="utf-8").partition("\n---\n")
        fields = [line.removeprefix("description:").strip() for line in header.splitlines()
                  if line.startswith("description:")]
        if (not separator or not header.startswith("---\n") or len(fields) != 1
                or not fields[0].isascii() or not fields[0].isprintable() or not any(c.isalpha() for c in fields[0])):
            failures.append({"skill": name, "reason": "expected one English ASCII description"})
            continue
        descriptions[name] = fields[0].casefold()

    seen, prompts = set(), set()
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("skill"), str):
            failures.append({"case": case, "reason": "invalid case"})
            continue
        name = case["skill"]
        if name in seen or name not in descriptions:
            failures.append({"skill": name, "reason": "duplicate case or missing valid entry"})
            continue
        seen.add(name)
        triggers = case.get("triggers")
        if not isinstance(triggers, list) or not triggers or not all(isinstance(t, str) and t.strip() for t in triggers):
            failures.append({"skill": case["skill"], "reason": "invalid triggers"})
            continue
        missing = [trigger for trigger in triggers if trigger.casefold() not in descriptions[name]]
        if missing:
            failures.append({"skill": name, "missing_triggers": missing})
        for other, description in descriptions.items():
            if other != name and all(t.casefold() in description for t in triggers):
                failures.append({"skill": name, "also_matches": other})
        prompt = case.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or prompt.strip() in prompts:
            failures.append({"skill": name, "reason": "missing or duplicate prompt"})
        else:
            prompts.add(prompt.strip())
    for name in sorted(descriptions.keys() - seen):
        failures.append({"skill": name, "reason": "missing case"})

    print(json.dumps({"cases": len(cases), "failures": failures}, ensure_ascii=False, sort_keys=True))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
