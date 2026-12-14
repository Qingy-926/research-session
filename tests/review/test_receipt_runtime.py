"""Runtime compatibility: unified bytes are readable through the legacy API."""

from __future__ import annotations

import hashlib
import json

import pytest

from research_session.review import publication as review_publication
from research_session.review import reader as review_receipt
from research_session.review.baseline import related_receipts


def build_receipt(tmp_path):
    prefix = b"Frozen fixture package.\n"
    report = {
        "decision": "通过",
        "summary": "Fixture only.",
        "checklist": [{"item": i, "status": "通过", "reason": ""} for i in range(1, 8)],
        "findings": [],
        "closed_findings": [],
    }
    raw_report = json.dumps(report, ensure_ascii=False)
    pack = tmp_path / "pack.md"
    pack.write_bytes(prefix + raw_report.encode("utf-8"))
    receipt = {
        "schema": "research-session/review/v1",
        "cycle": 1,
        "round": 1,
        "review_counted": True,
        "error": None,
        "binding": {
            "review_id": "review-1",
            "point": 2,
            "pack_sha256": hashlib.sha256(prefix).hexdigest(),
        },
        "context": {
            "scope": "formal",
            "stage": "initial",
            "revision": 1,
            "report_contract": "research-session/response-contract/v1.2",
            "plugin_version": "8.1.1",
        },
        "report": report,
        "raw_report": raw_report,
        "pack": {
            "path": str(pack),
            "before_bytes": len(prefix),
            "after_sha256": hashlib.sha256(pack.read_bytes()).hexdigest(),
        },
        "sent_at": "2026-12-13T00:00:00+00:00",
    }
    return receipt, raw_report


def test_unified_receipt_is_readable_by_inspect_receipt(tmp_path):
    legacy, _ = build_receipt(tmp_path)
    unified_raw = review_publication.receipt_bytes(legacy)
    target = tmp_path / "pack.md.review.json"
    target.write_bytes(unified_raw)

    stored = json.loads(unified_raw)
    assert stored["schema"] == "research-session/review"
    assert stored["format"] == 1
    assert stored["review"]["round"] == 1
    assert stored["context"]["report_contract"] == "research-session/response-contract/v1.2"

    result = review_receipt.inspect_receipt(target, 7)

    assert result["receipt"]["schema"] == "research-session/review/v1"
    assert result["receipt"]["round"] == 1
    assert result["receipt"]["context"]["report_contract"] == "research-session/response-contract/v1.2"
    assert result["receipt"]["report"]["decision"] == "通过"
    assert related_receipts(legacy["pack"]["path"], legacy["binding"], 7) == [(str(target), legacy)]


def test_preview_history_includes_the_unindexed_historical_receipt(tmp_path):
    from research_session.review import ledger, paths

    root = tmp_path / "project-123-example"
    reviews = root / "01-资料" / "reviews"
    reviews.mkdir(parents=True)
    payload = json.dumps({"binding": {"review_id": "r1", "point": 1}})
    receipt = reviews / "a.review.json"
    receipt.write_text(payload, encoding="utf-8")
    backup = root / "backup"
    backup.mkdir()
    historical = backup / "b.review.json"
    historical.write_text(json.dumps({"binding": {"review_id": "r1", "point": 1}, "round": 2}), encoding="utf-8")
    scope = {
        "project_id": paths.project_identity(str(root)),
        "project_root": paths.norm_path(str(root)),
        "canonical": paths.norm_path(str(reviews)),
    }

    entries, summary = ledger.preview_summary(str(tmp_path / "state"), scope, "r1", 1)

    assert {paths.norm_path(row["receipt"]) for row in entries} == {
        paths.norm_path(str(receipt)), paths.norm_path(str(historical)),
    }
    assert [row["classification"] for row in summary["canonical_receipts"]] == ["canonical_receipt"]
    assert max(row["round"] or 0 for row in summary["receipts"]) == 2


@pytest.mark.parametrize('change', ['revision', 'parent'])
def test_historical_receipt_rejects_contradictory_lineage(tmp_path, change):
    legacy, _ = build_receipt(tmp_path)
    if change == 'parent':
        legacy['version_parent'] = {'revision': 1}
    else:
        legacy['context']['revision'] = True
    with pytest.raises(ValueError, match='revision|parent'):
        review_receipt.validate_receipt_data(legacy, 7)
