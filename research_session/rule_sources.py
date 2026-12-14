"""Formal review contract identity."""

from __future__ import annotations

import json
from pathlib import Path

from research_session.core.fs import sha256_bytes


def contract_digest(reference, paper_audit, load_checklist, build_prompt):
    """Hash the operative checklists and initial and remediation review instructions."""
    previous = {"report": {"findings": [{"id": "B1", "kind": "blocking"}]}}
    first_review = {"claims": ["claim"], "editable_reports": ["report.md"]}
    dispute = {"id": "D1", "finding_id": "B1", "claim": "claim",
               "reproduction": {"artifact": "results.json", "json_pointer": "/count",
                                "observed": 1, "expected": 2}}
    prompts = []
    for point in (1, 2, 3):
        _, checks = load_checklist(point, reference)
        cases = [(None, None), (previous, None), (previous, {"disputes": [dispute]})]
        if point == 3:
            cases.extend([(None, {"first_review": first_review}),
                          ({**previous, "binding": {"first_review": first_review}}, None)])
        prompts.extend(build_prompt(point, "", checks, "", baseline, metadata)
                       for baseline, metadata in cases)
    sections = Path(paper_audit).read_text(encoding="utf-8").split("\n## ")
    double_gate, = (section for section in sections if section.startswith("Two-gate check "))
    value = json.dumps([prompts, double_gate.strip()], ensure_ascii=False)
    return sha256_bytes(value.encode("utf-8"))
