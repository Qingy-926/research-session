"""Tests for the unified receipt model and its legacy adapters."""

from __future__ import annotations

import json

import pytest

from research_session.review import FORMAT, SCHEMA, Receipt
from research_session.review.io import read_receipt, receipt_bytes, write_receipt


def legacy_v1():
    return {
        "schema": "research-session/review/v1",
        "cycle": 1,
        "round": 1,
        "review_counted": True,
        "intent_id": "intent-1",
        "guard_id": "guard-1",
        "binding": {
            "review_id": "review-1",
            "point": 2,
            "model": "review-model",
            "route": {"provider": "example"},
        },
        "context": {
            "scope": "formal",
            "stage": "initial",
            "revision": 1,
            "report_contract": "research-session/response-contract/v1.2",
            "plugin_version": "8.1.1",
            "extra": "kept",
        },
        "report": {"decision": "通过", "findings": []},
        "pack": {"path": "pack.md", "before_bytes": 10, "after_sha256": "0" * 64},
        "raw_report": "{\"decision\": \"通过\"}",
        "error": None,
        "new_cycle": None,
        "sent_at": "2026-12-13T00:00:00+00:00",
    }


def legacy_v2(parent):
    value = legacy_v1()
    value.update(
        {
            "schema": "research-session/review/v2",
            "revision": 2,
            "version_parent": parent,
            "context": {"scope": "formal", "stage": "version_initial", "revision": 2},
            "binding": {
                **value["binding"],
                "version": {"parent": parent},
            },
        }
    )
    return value


def test_v1_receipt_maps_to_unified_shape():
    receipt = Receipt.from_dict(legacy_v1())

    assert receipt.review.id == "review-1"
    assert receipt.review.point == 2
    assert receipt.review.revision == 1
    assert receipt.review.cycle == 1
    assert receipt.review.round == 1
    assert receipt.lineage.parent is None
    assert receipt.transport["model"] == "review-model"
    assert receipt.review.report_contract == "research-session/response-contract/v1.2"
    assert receipt.review.plugin_version == "8.1.1"
    assert receipt.review.context_extra == {"extra": "kept"}
    assert receipt.legacy["new_cycle"] is None

    unified = receipt.to_dict()
    assert unified["schema"] == SCHEMA
    assert unified["format"] == FORMAT
    assert unified["review"]["revision"] == 1
    assert unified["review"]["report_contract"] == "research-session/response-contract/v1.2"
    assert unified["review"]["context_extra"] == {"extra": "kept"}
    assert unified["lineage"]["parent"] is None
    assert unified["report"] == {"decision": "通过", "findings": []}
    assert unified["new_cycle"] is None

    legacy = receipt.to_legacy_dict()
    assert legacy["schema"] == "research-session/review/v1"
    assert "revision" not in legacy
    assert legacy["context"]["report_contract"] == "research-session/response-contract/v1.2"
    assert legacy["context"]["extra"] == "kept"


def test_v2_receipt_keeps_parent_and_revision():
    parent = {"path": "parent.json", "sha256": "a" * 64, "revision": 1, "cycle": 1}
    receipt = Receipt.from_dict(legacy_v2(parent))

    assert receipt.review.revision == 2
    assert receipt.review.stage == "version_initial"
    assert receipt.lineage.parent == parent

    unified = receipt.to_dict()
    assert unified["lineage"]["parent"] == parent
    assert unified["review"]["revision"] == 2

    legacy = receipt.to_legacy_dict()
    assert legacy["schema"] == "research-session/review/v2"
    assert legacy["revision"] == 2
    assert legacy["version_parent"] == parent
    assert legacy["context"]["revision"] == 2


def test_unified_receipt_roundtrip_is_stable():
    unified = Receipt.from_dict(legacy_v2(
        {"path": "parent.json", "sha256": "a" * 64, "revision": 1, "cycle": 1}
    )).to_dict()

    again = Receipt.from_dict(unified).to_dict()
    assert again == unified


def test_unknown_schema_is_rejected():
    with pytest.raises(ValueError, match="unknown receipt schema"):
        Receipt.from_dict({"schema": "research-session/review/v9", "round": 1})


@pytest.mark.parametrize("field,value", [("round", 2), ("cycle", True), ("revision", 2),
                                         ("point", 3), ("id", "foreign"), ("stage", "remediation")])
def test_conflicting_grouped_fields_are_rejected(field, value):
    value_on_disk = Receipt.from_dict(legacy_v1()).to_dict()
    value_on_disk["review"][field] = value
    with pytest.raises(ValueError):
        Receipt.from_dict(value_on_disk)


def test_historical_shape_is_preserved_and_missing_parent_is_not_invented():
    old = legacy_v1()
    del old["context"], old["cycle"]
    assert Receipt.from_dict(old).to_legacy_dict() == old
    current = legacy_v2({"revision": 1, "sha256": "a" * 64})
    del current["version_parent"]
    with pytest.raises(ValueError, match="version chain"):
        Receipt.from_dict(current)


def test_read_and_write_receipt(tmp_path):
    target = tmp_path / "receipt.json"
    receipt = Receipt.from_dict(legacy_v1())

    raw = write_receipt(target, receipt)

    assert target.read_bytes() == raw
    assert receipt_bytes(receipt) == raw
    assert read_receipt(target).to_dict() == receipt.to_dict()
    assert json.loads(raw)["schema"] == SCHEMA

    with pytest.raises(FileExistsError):
        write_receipt(target, receipt)
