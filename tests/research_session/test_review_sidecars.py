"""Bound review sidecars: schema validation and digest binding."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import review_adjudication
import review_lineage
import review_plan
import review_point
import review_sidecar


SHA = "a" * 64


def plan_payload(**overrides):
    data = {
        "schema": review_plan.SCHEMA,
        "review_id": "demo",
        "risk_tier": "R2",
        "review_depth": "standard",
        "risk_basis": ["secondary result"],
        "claim_refs": [{"path": "claim.md", "sha256": SHA}],
        "recompute_scope": ["recompute the secondary denominator"],
        "independence": {
            "reviewer_roles": ["technical_reviewer"],
            "executor_separated": True,
        },
        "authorization_ref": {"path": "approval.json", "sha256": SHA},
    }
    data.update(overrides)
    return data


def adjudication_payload(**overrides):
    data = {
        "schema": review_adjudication.SCHEMA,
        "event_id": "adj-1",
        "subject_id": "subject-1",
        "review_id": "demo",
        "point": 2,
        "finding_ids": ["B1"],
        "receipt_sha256": SHA,
        "evidence_refs": [{"path": "evidence.json", "sha256": SHA}],
        "question": "Does the denominator include repeat records?",
        "alternatives": ["records are subjects", "records are visits"],
        "decision": "uphold_objection",
        "rationale": "The bound protocol uses records as visits.",
        "conditions": ["recompute the denominator"],
        "residual_risk": "No residual risk after recomputation.",
        "requires_rereview": True,
        "authority_ref": {"path": "delegation.json", "sha256": SHA},
        "signer": "domain-expert",
        "competence_basis": "Clinical epidemiology.",
        "conflict_statement": "No conflict of interest.",
        "signed_at": "2026-12-11T20:00:00+08:00",
    }
    data.update(overrides)
    return data


def lineage_payload(**overrides):
    data = {
        "schema": review_lineage.SCHEMA,
        "previous_review_id": "demo-v1",
        "previous_receipt": {"path": "old.review.json", "sha256": SHA},
        "change_reason": "The primary endpoint changed from secondary to primary.",
        "design_diff": {"path": "design.diff", "sha256": SHA},
        "user_decision": {"path": "decision.json", "sha256": SHA},
        "substantive_change": True,
        "inherited_findings": [
            {"finding_id": "B1", "status": "inherited", "basis": "still applies"}
        ],
    }
    data.update(overrides)
    return data


def test_valid_sidecars_load(tmp_path):
    for module, payload in (
        (review_plan, plan_payload()),
        (review_adjudication, adjudication_payload()),
        (review_lineage, lineage_payload()),
    ):
        path = tmp_path / (module.SCHEMA.rsplit("/", 1)[-1] + ".json")
        path.write_text(json.dumps(payload), encoding="utf-8")
        data, digest = module.load(path)
        assert data["schema"] == module.SCHEMA
        assert digest == review_sidecar.sha256(path.read_bytes())


@pytest.mark.parametrize(
    "module,payload,error",
    [
        (review_plan, plan_payload(risk_tier="R9"), "risk_tier"),
        (review_plan, plan_payload(risk_tier="R3", review_depth="light"), "too light"),
        (review_plan, plan_payload(independence={"reviewer_roles": [], "executor_separated": True}), "reviewer_roles"),
        (review_adjudication, adjudication_payload(decision="pass"), "decision"),
        (review_adjudication, adjudication_payload(signed_at="not-a-date"), "signed_at"),
        (review_lineage, lineage_payload(substantive_change=False), "substantive_change"),
        (review_lineage, lineage_payload(inherited_findings=[]), "inherited_findings"),
    ],
)
def test_invalid_sidecars_are_rejected(tmp_path, module, payload, error):
    path = tmp_path / "sidecar.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        module.load(path)


def test_sidecar_must_be_bound_by_digest(tmp_path):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan_payload()), encoding="utf-8")
    digest = review_sidecar.sha256(path.read_bytes())
    args = SimpleNamespace(review_plan=path, adjudication=None, lineage=None,
                           review_id="demo", point=2)
    result = {}
    assert review_point.load_sidecars(args, [{"path": str(path), "sha256": digest}], result) is True
    assert result["sidecars"]["review_plan"]["sha256"] == digest

    result = {}
    assert review_point.load_sidecars(args, [{"path": str(path), "sha256": "b" * 64}], result) is False
    assert result["stage"] == "sidecar_invalid"
    assert "same SHA-256" in result["error"]


def test_lineage_previous_receipt_sha_must_match(tmp_path):
    reviews = tmp_path / "reviews"
    reviews.mkdir()
    receipt = reviews / "prev.review.json"
    receipt.write_text(json.dumps({"binding": {"review_id": "old"}}), encoding="utf-8")
    digest = review_sidecar.sha256(receipt.read_bytes())
    lineage = tmp_path / "lineage.json"
    lineage.write_text(json.dumps(lineage_payload(
        previous_review_id="old", previous_receipt={"path": "reviews/prev.review.json", "sha256": digest}
    )), encoding="utf-8")
    args = SimpleNamespace(review_plan=None, adjudication=None, lineage=lineage,
                           review_id="demo", point=2, reviews_dir=reviews)
    result = {}
    assert review_point.load_sidecars(
        args, [{"path": str(lineage), "sha256": review_sidecar.sha256(lineage.read_bytes())}], result
    ) is True
    assert result["sidecars"]["lineage"]["previous_review_id"] == "old"

    lineage.write_text(json.dumps(lineage_payload(
        previous_review_id="old", previous_receipt={"path": "reviews/prev.review.json", "sha256": "b" * 64}
    )), encoding="utf-8")
    result = {}
    assert review_point.load_sidecars(
        args, [{"path": str(lineage), "sha256": review_sidecar.sha256(lineage.read_bytes())}], result
    ) is False
    assert "SHA-256 mismatch" in result["error"]

    args.reviews_dir = tmp_path / "other"
    result = {}
    assert review_point.load_sidecars(
        args, [{"path": str(lineage), "sha256": review_sidecar.sha256(lineage.read_bytes())}], result
    ) is False
    assert "under --reviews-dir" in result["error"]


def test_lineage_cannot_reference_the_current_review_id(tmp_path):
    lineage = tmp_path / "lineage.json"
    lineage.write_text(json.dumps(lineage_payload(previous_review_id="demo")), encoding="utf-8")
    args = SimpleNamespace(review_plan=None, adjudication=None, lineage=lineage,
                           review_id="demo", point=2, reviews_dir=tmp_path)
    result = {}
    assert review_point.load_sidecars(
        args, [{"path": str(lineage), "sha256": review_sidecar.sha256(lineage.read_bytes())}], result
    ) is False
    assert "previous_review_id" in result["error"]

    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(plan_payload()), encoding="utf-8")
    args = SimpleNamespace(review_plan=plan, adjudication=None, lineage=None,
                           review_id="other", point=2)
    result = {}
    assert review_point.load_sidecars(args, [{"path": str(plan), "sha256": review_sidecar.sha256(plan.read_bytes())}], result) is False
    assert "review_id" in result["error"]

    adjudication = tmp_path / "adjudication.json"
    adjudication.write_text(json.dumps(adjudication_payload()), encoding="utf-8")
    args = SimpleNamespace(review_plan=None, adjudication=adjudication, lineage=None,
                           review_id="demo", point=1)
    result = {}
    assert review_point.load_sidecars(args, [{"path": str(adjudication), "sha256": review_sidecar.sha256(adjudication.read_bytes())}], result) is False
    assert "point" in result["error"]
