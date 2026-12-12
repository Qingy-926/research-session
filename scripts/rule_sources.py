"""Formal review contract identity and the legacy source digest."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


# Changes to these semantics require a new contract and replay before allowing migration.
REVIEW_POLICY = (
    "formal-gates/v1: preregistration before execution, raw results before registration, evidence before final claims",
    "binding/v1: exact package, inputs, review object, point, prior verdict, provider route and applicable authority",
    "continuation/v1: reuse exact binding; count same-object rounds; new version after changed passed material",
    "send/v1: verify current authority and evidence; claim the guard and journal intent before transport",
    "closeout/v1: original authority at send time; exact response, package, intent and guard; local publication only",
    "replacement/v1: unknown delivery stays unknown; explicit duplicate-cost and delivery authority, single reservation, same inputs and route, original output limit",
)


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
    value = json.dumps([REVIEW_POLICY, prompts, double_gate.strip()], ensure_ascii=False)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

# Shared by diagnostics and material reuse, not the historical contract digest.
REVIEW_COMPONENTS = (
    "review_baseline.py", "review_claim.py", "review_history.py", "review_inputs.py",
    "review_local.py", "review_paths.py", "review_plan.py", "review_publication.py",
    "review_recovery_evidence.py", "review_resolutions.py", "review_rules.py", "review_scan.py",
    "review_store.py", "review_evidence_context.py",
)

# Source inventory for diagnostics. Historical digests use their original releases.
RULE_FILES = (
    "scripts/audit_dispatch.py",
    *("scripts/" + name for name in REVIEW_COMPONENTS),
    "scripts/review_evidence.py",
    "scripts/review_ledger.py",
    "scripts/review_format.py",
    "scripts/review_task.py",
    "scripts/review_preflight.py",
    "scripts/review_continuity.py",
    "scripts/review_version.py",
    "scripts/review_receipt.py",
    "scripts/rule_sources.py",
    "references/entry/research-session.md",
    "references/review/triggers.md",
    "references/review/codex-review-pack.md",
    "references/autonomy-bounds.md",
    "references/review/review-evidence.md",
    "references/project-work.md",
    "references/preregistration.md",
    "references/review/independent-review.md",
    "references/review/continuity-version-review.md",
    "references/autonomous-start.md",
    "references/retrieval-evidence.md",
    "references/claim-evidence.md",
    "references/paper-audit.md",
    "references/manuscript-writing.md",
    "references/research-progression.md",
    "references/scientific-figures.md",
    "references/figure-inputs.md",
    "references/journal-templates.md",
)


def _normalized(path: str) -> str:
    return os.path.normpath(os.path.abspath(path))


def canonical(raw: bytes) -> bytes:
    """Hash LF bytes regardless of the checkout's line-ending conversion."""
    return raw.replace(b"\r\n", b"\n")


def paths(root: str, reference: str | None = None) -> list[str]:
    base = _normalized(root)
    result = [_normalized(os.path.join(base, name)) for name in RULE_FILES]
    if reference:
        candidate = _normalized(reference)
        if candidate not in result:
            result.append(candidate)
    return result


def digest(root: str, reference: str | None = None) -> str:
    value = hashlib.sha256()
    for path in paths(root, reference):
        with open(path, "rb") as handle:
            value.update(canonical(handle.read()))
    return value.hexdigest()
