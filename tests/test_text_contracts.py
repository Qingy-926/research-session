"""Executable contracts for source Markdown."""

import pytest

from tools.text_audit import audit


@pytest.fixture(scope="module")
def report():
    return audit()


def test_markdown_links_resolve(report):
    assert not report["broken_links"], report["broken_links"]
    assert not report["broken_anchors"], report["broken_anchors"]


def test_reference_files_have_inbound_links(report):
    assert not report["orphan_references"], report["orphan_references"]


def test_no_duplicate_normative_lines(report):
    assert not report["duplicate_normative_sources"], report["duplicate_normative_sources"]


def test_text_audit_reports_source_budget(report):
    assert report["files"] > 0
    assert report["entry_tokens"] > 0
    assert report["md_tokens"] > report["entry_tokens"]


def test_review_guides_stay_within_measured_limits(report):
    assert not report["length_violations"], report["length_violations"]


def test_text_audit_flags_broken_anchors_and_length_growth(tmp_path):
    entry = tmp_path / "skills/research-session/SKILL.md"
    guide = tmp_path / "references/review/independent-review.md"
    guide.parent.mkdir(parents=True)
    entry.parent.mkdir(parents=True)
    entry.write_text("[good](../../references/review/independent-review.md#send)\n"
                     "[bad](../../references/review/independent-review.md#obsolete)\n", encoding="utf-8")
    guide.write_text("# Send\n" + "word " * 5000, encoding="utf-8")
    result = audit(tmp_path)
    assert result["broken_anchors"] == [{"source": "skills/research-session/SKILL.md",
                                         "target": "../../references/review/independent-review.md#obsolete"}]
    assert [item["path"] for item in result["length_violations"]] == [
        "references/review/independent-review.md"]
