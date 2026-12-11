"""The rules digest must cover every file that changes review criteria or continuation."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT
sys.path.insert(0, str(SKILL / "scripts"))
import rule_sources
import audit_dispatch

REQUIRED_CRITERIA = {
    "references/paper-audit.md",
    "references/manuscript-writing.md",
}

FORMAL_CONTRACT = "57b8e48b0991bae920a79a82f04974a95380edcb3f3b8458ed348fe49cfcd26e"
POINT_CONTRACTS = (
    "01f69f16b42aa4d08c1fb4c02a283787f8d7b59f13f121125a5a0641fea939f7",
    "7936fbe360aca1874e7797df7b2750874b674165bc849030fb39880e292d2073",
    "7936fbe360aca1874e7797df7b2750874b674165bc849030fb39880e292d2073",
)


def test_formal_contract_matches_reviewed_snapshot():
    assert audit_dispatch.rules_binding(audit_dispatch.REFERENCE_MD)["rules_sha256"] == FORMAL_CONTRACT
    for point, expected in enumerate(POINT_CONTRACTS, 1):
        result = subprocess.check_output([sys.executable, "-B", str(SKILL / "scripts/audit_dispatch.py"),
                                          "--show-contract", "--point", str(point)])
        schema = json.loads(result)["contract"]
        normalized = json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()
        assert hashlib.sha256(normalized).hexdigest() == expected, point


def unbound(required, files):
    return sorted(set(required) - set(files))


def test_required_criteria_files_are_bound():
    assert unbound(REQUIRED_CRITERIA, rule_sources.RULE_FILES) == []


def test_removing_a_required_file_is_detected():
    reduced = tuple(name for name in rule_sources.RULE_FILES
                    if name != "references/paper-audit.md")
    assert unbound(REQUIRED_CRITERIA, reduced) == ["references/paper-audit.md"]


def test_criteria_references_exist_in_the_tree():
    for name in REQUIRED_CRITERIA:
        assert (SKILL / name).is_file(), name
    independent = (SKILL / "references/review/independent-review.md").read_text(encoding="utf-8")
    manuscript = (SKILL / "references/manuscript-writing.md").read_text(encoding="utf-8")
    assert "paper-audit.md" in independent
    assert "independent-review.md" in manuscript and "point 3" in manuscript


def test_every_bound_file_exists():
    for name in rule_sources.RULE_FILES:
        assert (SKILL / name).is_file(), name


def test_reference_argument_does_not_duplicate_a_bound_file():
    reference = SKILL / "references/review" / "codex-review-pack.md"
    resolved = rule_sources.paths(str(SKILL), str(reference))
    assert len(resolved) == len({os.path.normcase(path) for path in resolved})
    assert rule_sources.digest(str(SKILL), str(reference)) == rule_sources.digest(str(SKILL))


def test_digest_is_line_ending_independent(tmp_path):
    copied = tmp_path / "skill"
    shutil.copytree(SKILL, copied, ignore=shutil.ignore_patterns("__pycache__"))
    reference = copied / "references/review" / "codex-review-pack.md"
    before = rule_sources.digest(str(copied), str(reference))
    for name in rule_sources.RULE_FILES:
        path = copied / name
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert rule_sources.digest(str(copied), str(reference)) == before


def test_contract_ignores_release_prose_but_binds_criteria(tmp_path):
    source = SKILL / "references"
    reference = tmp_path / "codex-review-pack.md"
    paper = tmp_path / "paper-audit.md"
    shutil.copyfile(source / "review" / reference.name, reference)
    shutil.copyfile(source / paper.name, paper)

    def digest():
        return rule_sources.contract_digest(reference, paper, audit_dispatch.load_checklist,
                                            audit_dispatch.build_prompt)

    original = digest()
    with reference.open("a", encoding="utf-8") as stream:
        stream.write("\n## Release notes\nVersion bump and equivalent implementation changes.\n")
    assert digest() == original
    text = reference.read_text(encoding="utf-8")
    reference.write_text(text.replace("复核点 1", "复核点 1 新标题", 1), encoding="utf-8")
    assert digest() == original
    text = reference.read_text(encoding="utf-8")
    reference.write_text(text.replace("- [ ] ", "- [ ] Additional criterion: ", 1), encoding="utf-8")
    assert digest() != original
    reference.write_text(text, encoding="utf-8")
    text = paper.read_text(encoding="utf-8")
    paper.write_text(text.replace("both gates passed", "only one gate passed"), encoding="utf-8")
    assert digest() != original


@pytest.mark.parametrize("field", ["first_review", "disputes"])
def test_contract_changes_with_scoped_response_requirements(monkeypatch, field):
    original = audit_dispatch.build_prompt

    def changed(point, title, items, pack_text, previous=None, metadata=None):
        prompt = original(point, title, items, pack_text, previous, metadata)
        if (metadata or {}).get(field):
            return prompt + "\nRequire independent evidence for every item in this section."
        return prompt

    before = audit_dispatch.rules_binding(audit_dispatch.REFERENCE_MD)["rules_sha256"]
    monkeypatch.setattr(audit_dispatch, "build_prompt", changed)
    assert audit_dispatch.rules_binding(audit_dispatch.REFERENCE_MD)["rules_sha256"] != before
