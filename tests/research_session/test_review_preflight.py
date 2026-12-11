"""Local contract validation and recovery, without an external model."""

import copy
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

from test_review_closure import report


ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import review_preflight

SCRIPT = ROOT / "scripts" / "audit_dispatch.py"
SPEC = importlib.util.spec_from_file_location("dispatch_preflight", SCRIPT)
DISPATCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DISPATCH)


class PreflightTest(unittest.TestCase):
    def test_file_diagnosis_keeps_all_changes_when_hashes_are_stale(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            changed = root / "changed.py"
            changed.write_bytes(b"new bytes\n")
            omitted = root / "omitted.md"
            omitted.write_bytes(b"still present\n")
            (root / "added.md").write_bytes(b"added\n")
            removed = root / "removed.json"
            removed_hash = "a" * 64
            current = [
                {"path": str(changed), "sha256": "b" * 64},
                {"path": str(root / "missing.txt"), "sha256": "c" * 64},
                {"path": str(root / "added.md"), "sha256": "d" * 64},
            ]
            previous = [
                {"path": str(changed), "sha256": "b" * 64},
                {"path": str(omitted), "sha256": "e" * 64},
                {"path": str(removed), "sha256": removed_hash},
                {"path": str(root / "missing.txt"), "sha256": "c" * 64},
            ]

            result = review_preflight.compare_file_bindings(current, previous)

            self.assertEqual(result["state"], "changed")
            statuses = {(row["path"], row["status"]) for row in result["items"]}
            self.assertIn((str(changed.resolve()), "modified"), statuses)
            self.assertIn((str(root.joinpath("missing.txt").resolve()), "missing"), statuses)
            self.assertIn((str(root.joinpath("added.md").resolve()), "added"), statuses)
            self.assertIn((str(omitted.resolve()), "omitted"), statuses)
            self.assertIn((str(removed.resolve()), "deleted"), statuses)
            changed_row = next(row for row in result["items"] if row["path"] == str(changed.resolve()))
            self.assertFalse(changed_row["declared_hash_matches"])
            self.assertEqual(changed_row["actual_sha256"],
                             __import__("hashlib").sha256(b"new bytes\n").hexdigest())

    def test_file_diagnosis_requires_explicit_rename_mapping(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            old = root / "old-name.txt"
            old.write_bytes(b"same\n")
            new = root / "new-name.txt"
            new.write_bytes(b"same\n")
            digest = __import__("hashlib").sha256(b"same\n").hexdigest()

            result = review_preflight.compare_file_bindings(
                [{"path": str(new), "sha256": digest}],
                [{"path": str(old), "sha256": digest}],
                renames=[{"from": str(old), "to": str(new)}],
            )

            self.assertEqual(result["state"], "changed")
            self.assertTrue(any(row["status"] == "renamed" for row in result["items"]))
            new.unlink()
            missing = review_preflight.compare_file_bindings(
                [{"path": str(new), "sha256": digest}],
                [{"path": str(old), "sha256": digest}],
                renames=[{"from": str(old), "to": str(new)}],
            )
            self.assertEqual(missing["items"][0]["status"], "missing")
            self.assertEqual(missing["missing_inputs"], [str(new.resolve())])

    def test_next_action_preserves_changed_files_when_rules_are_unknown(self):
        result = review_preflight.derive_next_action(
            rules={"state": "unknown", "reason": "no exact compatibility record"},
            files={"state": "changed", "items": [{"path": "src/model.py", "status": "modified"}]},
            receipt={"state": "valid", "decision": "通过", "round": 1},
            authorization={"state": "missing"},
            consumer={"state": "not_checked"},
        )

        self.assertEqual(result["next_action"], "establish_rules_compatibility")
        self.assertEqual(result["files"]["items"][0]["path"], "src/model.py")
        self.assertIn("rules_sha256", result["blocked_steps"])
        self.assertIn("version_authorization", result["blocked_steps"])

    def test_passed_changed_version_can_be_prepared_but_not_sent_without_auth_or_consumer(self):
        result = review_preflight.derive_next_action(
            rules={"state": "compatible", "reason": "reviewed exact rule transition"},
            files={"state": "changed", "items": [{"path": "src/model.py", "status": "modified"}]},
            receipt={"state": "valid", "decision": "通过", "round": 1},
            authorization={"state": "version_approval_missing"},
            consumer={"state": "incompatible", "reason": "consumer accepts only v1 round <= 2"},
        )

        self.assertEqual(result["next_action"], "prepare_version_review")
        self.assertEqual(result["receipt"]["decision"], "通过")
        self.assertIn("version_authorization", result["blocked_steps"])
        self.assertIn("consumer_compatibility", result["blocked_steps"])
        self.assertFalse(result["ready"])
        self.assertFalse(result["review_completed"])
        self.assertFalse(result["gate_passed"])

    def test_initial_and_remediation_routes_are_distinct(self):
        initial = review_preflight.derive_next_action(
            rules={"state": "current"},
            files={"state": "unchanged", "items": []},
            receipt={"state": "absent"},
            authorization={"state": "not_required_for_controlled"},
            consumer={"state": "not_applicable"},
        )
        remediation = review_preflight.derive_next_action(
            rules={"state": "current"},
            files={"state": "changed", "items": [{"path": "src/model.py", "status": "modified"}]},
            receipt={"state": "valid", "decision": "待整改", "round": 1},
            authorization={"state": "valid"},
            consumer={"state": "compatible"},
        )

        self.assertEqual(initial["next_action"], "prepare_initial_review")
        self.assertEqual(remediation["next_action"], "prepare_remediation")

    def test_compatible_unchanged_receipt_follows_previous_verdict(self):
        result = review_preflight.derive_next_action(
            rules={"state": "compatible", "reason": "exact transition"},
            files={"state": "unchanged", "items": []},
            receipt={"state": "valid", "decision": "通过", "round": 1},
            authorization={"state": "not_checked"},
            consumer={"state": "not_checked"},
        )

        self.assertEqual(result["next_action"], "follow_previous_verdict")
        self.assertIn("authorization", result["unverified"])
        self.assertIn("consumer", result["unverified"])

    def test_structured_evidence_preserves_counterexample_without_rejection(self):
        value = report("待整改", blocker=True)
        value["findings"][0]["evidence"] = {
            "source_category": "静态推演，未运行",
            "actual_evidence": "A list-valued field enumerates zero records.",
            "synthetic_counterexample": {"path": [], "sha256": []},
        }
        try:
            parsed = DISPATCH.parse_review(json.dumps(value), 7)
        except ValueError as exc:
            self.fail("Structured evidence was incorrectly rejected: %s" % exc)
        self.assertEqual(parsed["decision"], "待整改")
        self.assertEqual(json.loads(parsed["findings"][0]["evidence"])["synthetic_counterexample"],
                         {"path": [], "sha256": []})

    def test_extra_historical_closure_is_not_an_active_blocker_or_approval(self):
        previous = {"report": report("待整改", blocker=True)}
        value = report("待整改", blocker=True)
        value["closed_findings"] = [
            {"id": "B1", "status": "未解决", "evidence": "The listed counterexample still fails."},
            {"id": "B02", "status": "已解决", "evidence": "Historical source field was supplied."},
        ]
        try:
            parsed = DISPATCH.parse_review(json.dumps(value), 7, previous)
        except ValueError as exc:
            self.fail("Historical annotation discarded the substantive decision: %s" % exc)
        self.assertEqual([r["id"] for r in parsed["closed_findings"]], ["B1"])
        self.assertEqual(parsed["historical_closed_findings"][0]["id"], "B02")
        self.assertEqual(parsed["decision"], "待整改")

    def test_unknown_closure_cannot_replace_the_required_active_id(self):
        previous = {"report": report("待整改", blocker=True)}
        value = report()
        value["closed_findings"] = [{"id": "B01", "status": "已解决", "evidence": "Wrong identifier."}]
        with self.assertRaises(ValueError):
            DISPATCH.parse_review(json.dumps(value), 7, previous)

    def test_empty_structured_evidence_is_still_rejected(self):
        for evidence in ({}, {"source_category": "suggestion"}, {"actual_evidence": " "}):
            with self.subTest(evidence=evidence):
                value = report("待整改", blocker=True)
                value["findings"][0]["evidence"] = evidence
                with self.assertRaises(ValueError):
                    DISPATCH.parse_review(json.dumps(value), 7)

    def test_each_mandatory_finding_field_remains_required(self):
        for field in ("id", "kind", "location", "evidence", "impact", "change", "acceptance"):
            with self.subTest(field=field):
                value = report("待整改", blocker=True)
                del value["findings"][0][field]
                with self.assertRaises(ValueError):
                    DISPATCH.parse_review(json.dumps(value), 7)

    def test_markdown_json_fence_is_a_lossless_local_repair(self):
        text = "```json\n" + json.dumps(report("待整改", blocker=True)) + "\n```"
        try:
            parsed = DISPATCH.parse_review(text, 7)
        except ValueError as exc:
            self.fail("JSON fence should not require a new model call: %s" % exc)
        self.assertEqual(parsed["decision"], "待整改")

    def test_crlf_uppercase_fence_and_locator_wrappers_are_lossless(self):
        value = report("待整改", blocker=True)
        value["findings"][0]["quantitative_claim"] = {
            "artifact": "fixture.json", "observed": 1, "expected": 1,
            "json_pointer": ["/a", "/b"],
            "command": {"argv": ["python", "check.py"], "cwd": "."},
        }
        text = "```JSON\r\n" + json.dumps(value) + "\r\n```"
        parsed = DISPATCH.parse_review(text, 7)
        claim = parsed["findings"][0]["quantitative_claim"]
        self.assertEqual(claim["json_pointer"], "/a")
        self.assertEqual(claim["json_pointer_context"], ["/a", "/b"])
        self.assertEqual(claim["command"], ["python", "check.py"])
        self.assertEqual(claim["command_context"], {"argv": ["python", "check.py"], "cwd": "."})

    def test_non_finite_json_numbers_are_rejected(self):
        value = report("待整改", blocker=True)
        value["findings"][0]["quantitative_claim"] = {
            "artifact": "fixture.json", "observed": float("nan"), "expected": 1,
            "json_pointer": "/a",
        }
        with self.assertRaisesRegex(ValueError, "non-finite"):
            DISPATCH.parse_review(json.dumps(value), 7)

    def test_overflow_to_infinity_is_rejected(self):
        value = report("待整改", blocker=True)
        value["findings"][0]["quantitative_claim"] = {
            "artifact": "fixture.json", "observed": "OVERFLOW", "expected": 1,
            "json_pointer": "/a",
        }
        text = json.dumps(value).replace('"OVERFLOW"', "1e400")
        with self.assertRaisesRegex(ValueError, "non-finite"):
            DISPATCH.parse_review(text, 7)

    def test_valid_incomplete_report_is_completed_but_not_passed(self):
        parsed = DISPATCH.parse_review(json.dumps(report("未完成")), 7)
        result, code = DISPATCH.review_result({"round": 1, "report": parsed, "binding": {}}, "old.json")
        self.assertEqual(code, 2)
        self.assertTrue(result["review_completed"])
        self.assertFalse(result["gate_passed"])
        self.assertEqual(result["disposition"], "incomplete_stop")

    def test_incomplete_with_actionable_blocker_routes_to_remediation(self):
        value = report("未完成", blocker=True)
        value["findings"][0]["domain"] = "implementation"
        value["findings"][0]["repair"] = {"status": "needs_context", "reason": "Need the missing caller context."}
        parsed = DISPATCH.parse_review(json.dumps(value), 7)
        result, code = DISPATCH.review_result({"round": 1, "report": parsed, "binding": {}}, "old.json")
        self.assertEqual(code, 2)
        self.assertTrue(result["review_completed"])
        self.assertEqual(result["disposition"], "revise_once")

    def test_incomplete_with_only_evidence_blocker_stays_on_evidence_route(self):
        value = report("未完成", blocker=True)
        value["findings"][0]["domain"] = "evidence"
        parsed = DISPATCH.parse_review(json.dumps(value), 7)
        result, code = DISPATCH.review_result({"round": 1, "report": parsed, "binding": {}}, "old.json")
        self.assertEqual(code, 2)
        self.assertEqual(result["disposition"], "incomplete_stop")

    def test_prompt_prioritizes_confirmed_blockers_over_missing_evidence(self):
        prompt = DISPATCH.build_prompt(1, "fixture", ["check"], "pack")
        self.assertIn("只要存在已证实的 blocking 缺陷", prompt)
        self.assertIn("未完成仅用于没有已证实阻断", prompt)
        self.assertIn("domain=evidence", prompt)

    def test_local_cli_validation_succeeds_without_pack_or_proxy(self):
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "report.json"
            path.write_text(json.dumps(report()), encoding="utf-8")
            run = subprocess.run([sys.executable, "-B", str(SCRIPT), "--point", "1",
                                  "--validate-report", str(path), "--port", "1"],
                                 capture_output=True, text=True, encoding="utf-8", timeout=10)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            data = json.loads(run.stdout)
            self.assertTrue(data["schema_validated"])
            self.assertFalse(data["gate_passed"])
            self.assertFalse(data["review_completed"])

    def test_response_template_roundtrips_through_the_same_validator(self):
        try:
            contract = DISPATCH.review_contract(7, {"report": report("待整改", blocker=True)})
        except AttributeError as exc:
            self.fail("Missing producer/consumer contract: %s" % exc)
        template = contract["response_template"]
        template["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "fixture.json::pass=true"}]
        parsed = DISPATCH.parse_review(json.dumps(template), 7, {"report": report("待整改", blocker=True)})
        self.assertEqual(parsed["decision"], "通过")
        self.assertEqual(contract["active_blocker_ids"], ["B1"])

    def test_missing_legacy_verification_status_is_unverified_not_retroactive_proof(self):
        previous = {"report": report("待整改", blocker=True)}
        value = report()
        value["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "Historical claim, not rechecked."}]
        parsed = DISPATCH.parse_review(json.dumps(value), 7, previous)
        self.assertEqual(parsed["closed_findings"][0]["verification_status"], "unverified")

    def test_quantitative_claim_requires_reproducible_locator(self):
        value = report("待整改", blocker=True)
        value["findings"][0]["quantitative_claim"] = {
            "artifact": "inputs.json", "observed": 140, "expected": 142}
        with self.assertRaises(ValueError):
            DISPATCH.parse_review(json.dumps(value), 7)
        value["findings"][0]["quantitative_claim"]["json_pointer"] = "/entry_count"
        self.assertEqual(DISPATCH.parse_review(json.dumps(value), 7)["decision"], "待整改")

    def test_disputes_must_be_answered_in_same_incremental_round(self):
        previous = {"report": report("待整改", blocker=True)}
        reproduction = {"artifact": "entries.json", "json_pointer": "/entries", "observed": 142, "expected": 142}
        disputes = [{"id": "D1", "finding_id": "B1", "claim": "The count was wrong.", "reproduction": reproduction}]
        value = report("待整改", blocker=True)
        value["closed_findings"] = [{"id": "B1", "status": "未解决", "evidence": "Other missing evidence remains."}]
        with self.assertRaises(ValueError):
            DISPATCH.parse_review(json.dumps(value), 7, previous, disputes)
        value["dispute_resolutions"] = [{"id": "D1", "status": "accepted", "evidence": "142 records, 141 unique paths.",
                                         "verification_status": "verified_external", "reproduction": reproduction}]
        parsed = DISPATCH.parse_review(json.dumps(value), 7, previous, disputes)
        self.assertEqual(parsed["decision"], "待整改")
        self.assertEqual(parsed["dispute_resolutions"][0]["status"], "accepted")

    def test_unresolved_dispute_does_not_silently_pass(self):
        reproduction = {"artifact": "entries.json", "command": ["count", "entries.json"], "observed": 142, "expected": 142}
        disputes = [{"id": "D1", "finding_id": "B1", "claim": "Count disputed.", "reproduction": reproduction}]
        value = report()
        value["dispute_resolutions"] = [{"id": "D1", "status": "unresolved", "evidence": "Not checked.",
                                         "verification_status": "unverified", "reproduction": reproduction}]
        with self.assertRaises(ValueError):
            DISPATCH.parse_review(json.dumps(value), 7, disputes=disputes)

    def test_implementation_blocker_requires_patch_or_specific_repair_limit(self):
        value = report("待整改", blocker=True)
        value["findings"][0]["domain"] = "implementation"
        with self.assertRaises(ValueError):
            DISPATCH.parse_review(json.dumps(value), 7)
        value["findings"][0]["repair"] = {
            "status": "needs_context", "reason": "Need the bound comparator function and its registry schema, not the entire pack."}
        self.assertEqual(DISPATCH.parse_review(json.dumps(value), 7)["decision"], "待整改")

    def test_reviewer_patch_is_bound_and_not_itself_an_approval(self):
        value = report("待整改", blocker=True)
        value["findings"][0].update(domain="implementation", repair={
            "status": "patch_proposed", "reason": "Reject list-valued roles before comparing differences.",
            "patch": "--- a/comparator.py\n+++ b/comparator.py\n@@ -1 +1 @@\n-pass\n+raise ValueError()\n",
            "test_case": "Call comparator with identical role lists; assert CONTROL_INVALID.",
            "targets": [{"path": "comparator.py", "sha256": "a" * 64}],
        })
        parsed = DISPATCH.parse_review(json.dumps(value), 7)
        result, code = DISPATCH.review_result({"report": parsed, "round": 1, "binding": {}}, "fixture.review.json")
        self.assertEqual(code, 3)
        self.assertFalse(result["gate_passed"])
        self.assertEqual(result["proposed_repair_ids"], ["B1"])
        self.assertIn("apply_bounded_reviewer_patch", result["next_action"])
        del value["findings"][0]["repair"]["targets"]
        parsed = DISPATCH.parse_review(json.dumps(value), 7)
        self.assertEqual(parsed["findings"][0]["repair"]["missing_fields"], ["targets"])
        self.assertEqual(parsed["findings"][0]["kind"], "blocking")

    def test_optional_null_repair_on_nonimplementation_finding_does_not_crash(self):
        value = report("待整改", blocker=True)
        value["findings"][0]["repair"] = None
        parsed = DISPATCH.parse_review(json.dumps(value), 7)
        result, code = DISPATCH.review_result({"report": parsed, "round": 1, "binding": {}}, "fixture.review.json")
        self.assertEqual(code, 3)
        self.assertEqual(result["proposed_repair_ids"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
