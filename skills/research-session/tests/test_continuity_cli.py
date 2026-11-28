"""Continuity facts from the ordinary local CLI, using an isolated fake provider."""

import datetime as dt
import hashlib
import json
import pathlib
import subprocess
import sys
import unittest

import test_review_closure as closure

PLUGIN_VERSION = json.loads(
    (pathlib.Path(__file__).resolve().parents[3] / ".codex-plugin/plugin.json").read_bytes())["version"]


class ContinuityCLI(unittest.TestCase):
    server = closure.ReviewClosureTest.server
    setUpClass = classmethod(closure.ReviewClosureTest.setUpClass.__func__)
    tearDownClass = classmethod(closure.ReviewClosureTest.tearDownClass.__func__)
    setUp = closure.ReviewClosureTest.setUp
    update_manifest = closure.ReviewClosureTest.update_manifest
    pack = closure.ReviewClosureTest.pack
    invoke = closure.ReviewClosureTest.invoke
    _restore_ledger_env = staticmethod(closure.ReviewClosureTest._restore_ledger_env)
    _restore_model_env = staticmethod(closure.ReviewClosureTest._restore_model_env)

    def inspect(self, pack, receipt=None, extra=()):
        command = [sys.executable, "-B", str(closure.ROOT / "scripts/review_preflight.py"),
                   "--pack", str(pack), "--inputs", str(self.manifest), "--point", "1",
                   "--model", "fixture-review-model", *extra]
        if receipt:
            command += ["--receipt", str(receipt)]
        requests_before = len(closure.Proxy.requests)
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(len(closure.Proxy.requests), requests_before)
        return result, json.loads(result.stdout)

    def test_initial_cli_offers_preparation_without_creating_a_receipt(self):
        pack = self.pack()
        result, output = self.inspect(pack)
        self.assertEqual(output["next_action"], "prepare_initial_review", result.stderr)
        self.assertFalse(output["review_completed"])
        self.assertFalse(output["gate_passed"])
        self.assertFalse(pack.with_suffix(".md.review.json").exists())

    def test_saved_receipt_replay_exposes_the_same_contract_context(self):
        run, first = self.invoke(self.pack())
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        replay = subprocess.run(
            [sys.executable, "-B", str(closure.SCRIPT), "--point", "1",
             "--validate-report", first["receipt"]],
            capture_output=True, text=True, encoding="utf-8", timeout=10)
        value = json.loads(replay.stdout)
        self.assertEqual(replay.returncode, 0, replay.stdout + replay.stderr)
        self.assertEqual(value["context"]["scope"], "formal")
        self.assertEqual(value["context"]["stage"], "initial")
        self.assertEqual(value["context"]["report_contract"], value["contract"]["version"])
        self.assertEqual(value["context"]["revision"], 1)
        self.assertEqual(value["context"]["plugin_version"], PLUGIN_VERSION)
        self.assertFalse(value["gate_passed"])

    def test_version_contract_identifies_stage_and_revision_without_sending(self):
        run, first = self.invoke(self.pack())
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        before = len(closure.Proxy.requests)
        run = subprocess.run([
            sys.executable, "-B", str(closure.SCRIPT), "--show-contract", "--point", "1",
            "--version-review", "--previous", first["receipt"],
        ], capture_output=True, text=True, encoding="utf-8", timeout=10)
        value = json.loads(run.stdout)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(value["context"]["stage"], "version_initial")
        self.assertEqual(value["context"]["revision"], 2)
        self.assertEqual(value["context"]["plugin_version"], PLUGIN_VERSION)
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_hash_drift_does_not_hide_unknown_rules_or_previous_pass(self):
        pack = self.pack()
        result, first = self.invoke(pack)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = pathlib.Path(first["receipt"])
        record = json.loads(receipt.read_bytes())
        record.pop("terminal_response", None)
        record["binding"]["rules_sha256"] = "f" * 64
        receipt.write_text(json.dumps(record), encoding="utf-8")
        self.source.write_text("threshold = 0.2\n", encoding="utf-8")
        result, output = self.inspect(pack, receipt)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(output["rules"]["state"], "unknown")
        self.assertEqual(output["files"]["state"], "changed")
        self.assertEqual(output["receipt"]["decision"], "通过")
        self.assertEqual(output["next_action"], "establish_rules_compatibility")
        self.assertIn("ledger_balance", output["unverified"])

    def test_passed_changed_cli_reports_missing_version_authorization_and_incompatible_consumer(self):
        pack = self.pack()
        run, first = self.invoke(pack)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        consumer = self.project / "consumer.py"
        consumer.write_text("assert receipt['round'] > 2\n", encoding="utf-8")
        check = self.project / "consumer-check.json"
        check.write_text(json.dumps({
            "schema": "research-session/consumer-check/v1", "compatible": False,
            "basis": "static_counterexample", "reason": "Version round 1 violates the current round > 2 guard.",
            "target": {"receipt_schema": "research-session/review/v2", "revision": 2, "round": 1},
            "evidence": [{"path": str(consumer), "sha256": hashlib.sha256(consumer.read_bytes()).hexdigest()}],
        }), encoding="utf-8")
        self.source.write_text("threshold = 0.2\n", encoding="utf-8")
        result, output = self.inspect(pack, first["receipt"], ("--consumer-check", str(check)))
        self.assertEqual(output["next_action"], "prepare_version_review", result.stdout + result.stderr)
        self.assertEqual(output["consumer"]["state"], "incompatible")
        self.assertIn("version_authorization", output["blocked_conditions"])
        self.assertIn("consumer_compatibility", output["blocked_conditions"])
        self.assertEqual(output["summary"],
            "第 1 轮通过适用于修改前的文件。当前可准备新版点 1 的差异和验证材料，并处理项目端的新版回执读取；正式送审还缺本次版本复核授权。")

    def test_missing_declared_source_is_recover_evidence_not_deleted(self):
        pack = self.pack()
        result, first = self.invoke(pack)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.source.unlink()
        _, output = self.inspect(pack, first["receipt"])
        self.assertEqual(output["next_action"], "recover_evidence")
        self.assertEqual(output["files"]["items"][0]["status"], "missing")

    def test_expired_task_is_reported_even_if_source_hash_has_drifted(self):
        pack = self.pack()
        result, first = self.invoke(pack)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        source = self.project / "approval.md"
        source.write_text("Synthetic historical task approval.", encoding="utf-8")
        approval = self.project / "approval.json"
        approval.write_text(json.dumps({
            "schema": "research-session/review-task/v1", "task_id": "example",
            "mode": "autonomous", "revoked": False, "project_id": "fixture",
            "review_ids": [self.review_id], "points": [1], "closeout_seconds": 0,
            "started_at": "2000-01-01T00:00:00+00:00",
            "deadline": "2000-01-02T00:00:00+00:00",
            "approval_source": {"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
        }), encoding="utf-8")
        self.update_manifest(extra=[source, approval])
        self.source.write_text("threshold = 0.2\n", encoding="utf-8")
        _, output = self.inspect(pack, first["receipt"], ("--task-approval", str(approval)))
        self.assertEqual(output["authorization"]["state"], "expired")
        self.assertEqual(output["next_action"], "renew_task_authorization")
        self.assertEqual(output["files"]["state"], "changed")
