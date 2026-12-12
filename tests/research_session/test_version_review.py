"""Version reviews through the ordinary CLI with isolated ledgers and a fake transport."""

import datetime as dt
import difflib
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import test_review_closure as closure
import test_task_review as task


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class VersionReviewTest(unittest.TestCase):
    server = closure.ReviewClosureTest.server
    setUpClass = classmethod(closure.ReviewClosureTest.setUpClass.__func__)
    tearDownClass = classmethod(closure.ReviewClosureTest.tearDownClass.__func__)
    setUp = closure.ReviewClosureTest.setUp
    update_manifest = closure.ReviewClosureTest.update_manifest
    pack = closure.ReviewClosureTest.pack
    invoke = closure.ReviewClosureTest.invoke
    register_fixture_as_historical = closure.ReviewClosureTest.register_fixture_as_historical
    _restore_ledger_env = staticmethod(closure.ReviewClosureTest._restore_ledger_env)
    _restore_model_env = staticmethod(closure.ReviewClosureTest._restore_model_env)
    approval = task.TaskReviewTest.approval
    progress = task.TaskReviewTest.progress
    remediation = closure.ReviewClosureTest.remediation

    def first_pass(self, approval=None):
        self.old_source = self.source.read_bytes()
        self.old_snapshot = self.project / "old-source.snapshot"
        self.old_snapshot.write_bytes(self.old_source)
        if approval:
            self.update_manifest(extra=self.approval_files)
        consumer = self.consumer_source()
        material = json.loads(self.manifest.read_bytes())
        material["files"].append({"path": str(consumer), "sha256": digest(consumer)})
        self.manifest.write_text(json.dumps(material), encoding="utf-8")
        run, first = self.invoke(self.pack(), extra=(
            ("--task-approval", str(approval), "--timeout", "5") if approval else ()))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return pathlib.Path(first["receipt"])

    def version_materials(self, previous, *, approval=None, explicit=True, consumer=True, timed=True,
                          revision=2, new_source=b"threshold = 0.25\n"):
        self.source.write_bytes(new_source)
        verification = self.project / f"version-{revision}-check.json"
        run = subprocess.run([
            sys.executable, "-B", str(closure.ROOT / "scripts/review_evidence.py"),
            "--verify", str(verification), "--input", str(self.source), "--cwd", str(self.project),
            "--", sys.executable, "-c", "from pathlib import Path; assert Path(%r).read_bytes() == %r"
            % (str(self.source), new_source),
        ], capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        log = pathlib.Path(json.loads(run.stdout)["log"])
        patch = self.project / f"version-{revision}-diff.json"
        patch.write_text(json.dumps({"lines": list(difflib.ndiff(
            self.old_source.decode().splitlines(keepends=True),
            self.source.read_text().splitlines(keepends=True)))}), encoding="utf-8")
        self.version_decision = self.project / "version-user-decision.md"
        self.version_decision.write_text("Approved: independently review this changed version.", encoding="utf-8")
        self.version_approval = self.project / "version-approval.json"
        now = dt.datetime.now(dt.timezone.utc)
        record = {"schema": "research-session/version-approval/v1",
                  "project_id": self.project.parent.name.lower() + "/project-991",
                  "review_id": self.review_id, "point": 1,
                  "previous": {"path": str(previous), "sha256": digest(previous)},
                  "approval_source": {"path": str(self.version_decision), "sha256": digest(self.version_decision)},
                  "revoked": False}
        if timed:
            record.update(effective_at=now.isoformat(), deadline=(now + dt.timedelta(hours=1)).isoformat())
        if approval:
            task_data = json.loads(approval.read_bytes())
            record["task_approval"] = {"path": str(approval), "sha256": digest(approval),
                                       "task_id": task_data["task_id"]}
            if timed and "deadline" in task_data:
                record["deadline"] = task_data["deadline"]
        self.version_approval.write_text(json.dumps(record), encoding="utf-8")
        extra = [previous, self.old_snapshot, verification, log, patch, self.consumer_source()]
        if approval:
            extra += self.approval_files
        if explicit:
            extra += [self.version_approval, self.version_decision]
        self.update_manifest(extra=extra)
        data = json.loads(self.manifest.read_bytes())
        data.update(verifications=[str(verification)], version_changes=[{
            "kind": "modified",
            "old": {"path": str(self.source), "sha256": hashlib.sha256(self.old_source).hexdigest(),
                    "snapshot": {"path": str(self.old_snapshot), "sha256": digest(self.old_snapshot)}},
            "new": {"path": str(self.source), "sha256": digest(self.source)},
            "diff": {"path": str(patch), "sha256": digest(patch)},
            "verification": str(verification),
        }])
        self.manifest.write_text(json.dumps(data), encoding="utf-8")
        options = ("--version-review", "--timeout", "5")
        if explicit:
            options += ("--version-approval", str(self.version_approval))
        if approval:
            options += ("--task-approval", str(approval))
        if consumer:
            options += self.consumer_materials(revision=revision)
        return options

    def test_version_parent_is_not_a_progress_baseline(self):
        approval = self.approval()
        previous = self.first_pass(approval)
        options = self.version_materials(previous, approval=approval)
        data = json.loads(self.manifest.read_bytes())
        data["remediation_progress"] = [{"finding_id": "B1", "path": str(self.source),
            "verification": data["version_changes"][0]["verification"], "kind": "verified_fix"}]
        self.manifest.write_text(json.dumps(data), encoding="utf-8")
        for flags in (("--dry-run",), ()):
            run, result = self.invoke(self.pack("changed.md", "Changed threshold."), previous, extra=(*options, *flags))
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertIn("requires an unresolved predecessor", result["error"])
            self.assertEqual(len(closure.Proxy.requests), 1)

    def consumer_source(self):
        source = self.project / "consumer.py"
        source.write_text(
            "import sys\nassert sys.argv[1] == 'research-session/review/v2'\n"
            "assert int(sys.argv[2]) >= 2 and int(sys.argv[3]) >= 1\n", encoding="utf-8")
        return source

    def consumer_materials(self, revision=2, round_number=1):
        source = self.consumer_source()
        stem = "consumer-r%s-round%s" % (revision, round_number)
        verification = self.project / (stem + "-verification.json")
        checked = subprocess.run([
            sys.executable, "-B", str(closure.ROOT / "scripts/review_evidence.py"),
            "--verify", str(verification), "--input", str(source), "--cwd", str(self.project),
            "--", sys.executable, str(source), "research-session/review/v2",
            str(revision), str(round_number),
        ], capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        log = pathlib.Path(json.loads(checked.stdout)["log"])
        check = self.project / (stem + ".json")
        check.write_text(json.dumps({
            "schema": "research-session/consumer-check/v1", "compatible": True,
            "basis": "verified_execution", "reason": "Synthetic consumer accepts this contract and counters.",
            "target": {"receipt_schema": "research-session/review/v2",
                       "revision": revision, "round": round_number},
            "verification": {"path": str(verification), "sha256": digest(verification)},
            "evidence": [{"path": str(p), "sha256": digest(p)} for p in (source, log)],
        }), encoding="utf-8")
        material = json.loads(self.manifest.read_bytes())
        added = [source, verification, log, check]
        keys = {str(p) for p in added}
        material["files"] = [row for row in material["files"] if row["path"] not in keys]
        material["files"].extend({"path": str(p), "sha256": digest(p)} for p in added)
        self.manifest.write_text(json.dumps(material), encoding="utf-8")
        return ("--consumer-check", str(check))

    def test_version_requires_verified_consumer_evidence_before_send(self):
        previous = self.first_pass()
        options = self.version_materials(previous, consumer=False)
        before = len(closure.Proxy.requests)
        run, rejected = self.invoke(self.pack("unchecked-consumer.md"), previous, extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("consumer", rejected["error"])
        self.assertEqual(len(closure.Proxy.requests), before)
        consumer_options = self.consumer_materials()
        consumer = self.project / "consumer.py"
        consumer.write_text("raise ValueError('changed consumer')\n", encoding="utf-8")
        material = json.loads(self.manifest.read_bytes())
        for row in material["files"]:
            if row["path"] == str(consumer):
                row["sha256"] = digest(consumer)
        self.manifest.write_text(json.dumps(material), encoding="utf-8")
        run, rejected = self.invoke(self.pack("stale-consumer.md"), previous, extra=options + consumer_options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("consumer", rejected["error"])
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_version_without_time_limits_can_review_and_remediate(self):
        previous = self.first_pass()
        previous_bytes = previous.read_bytes()
        options = self.version_materials(previous, timed=False)
        closure.Proxy.response = closure.report("待整改", blocker=True)
        run, second = self.invoke(self.pack("version2.md"), previous, extra=options)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        value = json.loads(pathlib.Path(second["receipt"]).read_bytes())
        self.assertEqual(value["schema"], "research-session/review/v2")
        self.assertEqual(value["revision"], 2)
        self.assertNotIn("deadline", value["binding"]["version"]["authorization"])
        self.assertEqual(value["round"], 1)
        self.assertEqual(value["context"]["stage"], "version_initial")
        self.assertEqual(value["version_parent"]["sha256"], hashlib.sha256(previous_bytes).hexdigest())
        self.assertEqual(value["binding"]["review_id"], self.review_id)
        closure.Proxy.response = closure.report()
        closure.Proxy.response["closed_findings"] = [
            {"id": "B1", "status": "已解决", "evidence": "Synthetic evidence reviewed."}]
        material = json.loads(self.manifest.read_bytes())
        self.remediation(0.3, source=self.project / "version-repair-evidence.txt")
        progress = json.loads(self.manifest.read_bytes())
        material["files"] = list({row["path"]: row for row in material["files"] + progress["files"]}.values())
        material["verifications"] += progress["verifications"]
        material["remediation_progress"] = progress["remediation_progress"]
        material["files"].append({"path": second["receipt"], "sha256": digest(pathlib.Path(second["receipt"]))})
        self.manifest.write_text(json.dumps(material), encoding="utf-8")
        consumer_options = self.consumer_materials(round_number=2)
        run, third = self.invoke(self.pack("version2-fix.md"), second["receipt"],
                                 extra=("--timeout", "5", *consumer_options))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        fixed = json.loads(pathlib.Path(third["receipt"]).read_bytes())
        self.assertEqual((fixed["revision"], fixed["round"]), (2, 2))
        self.assertEqual(previous.read_bytes(), previous_bytes)
        material["files"].append({"path": third["receipt"], "sha256": digest(pathlib.Path(third["receipt"]))})
        self.manifest.write_text(json.dumps(material), encoding="utf-8")
        before = len(closure.Proxy.requests)
        run, rejected = self.invoke(self.pack("version2-third.md"), third["receipt"], extra=("--timeout", "5"))
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_missing_version_authorization_never_sends(self):
        previous = self.first_pass()
        options = self.version_materials(previous, explicit=False)
        before = len(closure.Proxy.requests)
        run, result = self.invoke(self.pack("unauthorized.md"), previous, extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("author", result["error"].lower())
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_initial_task_permission_accepts_a_version_without_changing_the_task(self):
        approval = self.approval(allow_version_rechecks=True)
        record = json.loads(approval.read_bytes())
        for field in ("deadline", "closeout_seconds", "max_requests", "reserved_requests"):
            del record[field]
        approval.write_text(json.dumps(record), encoding="utf-8")
        previous = self.first_pass(approval)
        approved_bytes = approval.read_bytes()
        options = self.version_materials(previous, approval=approval, explicit=False)
        run, result = self.invoke(self.pack("initially-authorized.md"), previous, extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(result["revision"], 2)
        self.assertEqual(approval.read_bytes(), approved_bytes)

    def test_successive_versions_keep_the_latest_pass_and_cumulative_task_budget(self):
        approval = self.approval(allow_version_rechecks=True, max_requests=3)
        previous = self.first_pass(approval)
        first_bytes = previous.read_bytes()
        options = self.version_materials(previous, approval=approval, explicit=False)
        run, second = self.invoke(self.pack("revision2.md"), previous, extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        second_path = pathlib.Path(second["receipt"])
        second_bytes = second_path.read_bytes()
        self.old_source = self.source.read_bytes()
        self.old_snapshot = self.project / "revision2-source.snapshot"
        self.old_snapshot.write_bytes(self.old_source)
        self.source.write_bytes(b"threshold = 0.5\n")
        verification = self.project / "revision3-check.json"
        checked = subprocess.run([
            sys.executable, "-B", str(closure.ROOT / "scripts/review_evidence.py"),
            "--verify", str(verification), "--input", str(self.source),
            "--cwd", str(self.project), "--", sys.executable, "-c",
            "from pathlib import Path; assert Path(%r).read_bytes() == b'threshold = 0.5\\n'"
            % str(self.source),
        ], capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        patch = self.project / "revision3-diff.json"
        patch.write_text(json.dumps({"lines": list(difflib.ndiff(
            self.old_source.decode().splitlines(keepends=True),
            self.source.read_bytes().decode().splitlines(keepends=True)))}), encoding="utf-8")
        self.update_manifest(extra=[
            *self.approval_files, second_path, self.old_snapshot, verification,
            pathlib.Path(json.loads(checked.stdout)["log"]), patch, self.consumer_source(),
        ])
        material = json.loads(self.manifest.read_bytes())
        material.update(verifications=[str(verification)], version_changes=[{
            "kind": "modified",
            "old": {"path": str(self.source), "sha256": hashlib.sha256(self.old_source).hexdigest(),
                    "snapshot": {"path": str(self.old_snapshot), "sha256": digest(self.old_snapshot)}},
            "new": {"path": str(self.source), "sha256": digest(self.source)},
            "diff": {"path": str(patch), "sha256": digest(patch)},
            "verification": str(verification),
        }])
        self.manifest.write_text(json.dumps(material), encoding="utf-8")
        consumer_options = self.consumer_materials(revision=3)
        options = options[:-2] + consumer_options
        run, third = self.invoke(self.pack("revision3.md"), second_path, extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        receipt = json.loads(pathlib.Path(third["receipt"]).read_bytes())
        self.assertEqual((receipt["revision"], receipt["round"]), (3, 1))
        self.assertEqual(receipt["version_parent"]["sha256"], hashlib.sha256(second_bytes).hexdigest())
        self.assertEqual(previous.read_bytes(), first_bytes)
        self.assertEqual(second_path.read_bytes(), second_bytes)
        rows = [json.loads(line) for line in
                (pathlib.Path(os.environ["RESEARCH_SESSION_LEDGER_DIR"]) / "ledger.jsonl")
                .read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row.get("revision", 1) for row in rows if row["kind"] == "send_intent"],
                         [1, 2, 3])
        before = len(closure.Proxy.requests)
        run, rejected = self.invoke(self.pack("budget-exhausted.md"), second_path, extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("budget", rejected["error"])
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_version_accounts_for_added_deleted_renamed_and_modified_files(self):
        deleted = self.project / "retired.txt"
        renamed = self.project / "before-name.txt"
        deleted.write_bytes(b"retired\n")
        renamed.write_bytes(b"same renamed contents\n")
        self.update_manifest(extra=[deleted, renamed])
        previous = self.first_pass()
        options = self.version_materials(previous)
        added = self.project / "added.txt"
        destination = self.project / "after-name.txt"
        added.write_bytes(b"new dependency\n")
        destination.write_bytes(renamed.read_bytes())
        verification = self.project / "all-new-inputs-check.json"
        run = subprocess.run([sys.executable, "-B", str(closure.ROOT / "scripts/review_evidence.py"),
             "--verify", str(verification), "--input", str(self.source), "--input", str(added),
             "--input", str(destination), "--cwd", str(self.project),
             "--", sys.executable, "-c",
             "from pathlib import Path; assert Path(%r).read_bytes() == b'new dependency\\n'; "
             "assert Path(%r).read_bytes() == b'same renamed contents\\n'" % (str(added), str(destination))],
             capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        material = json.loads(self.manifest.read_bytes())
        paths = [added, destination, verification, pathlib.Path(json.loads(run.stdout)["log"])]
        material["verifications"].append(str(verification))
        for kind, old_path, new_path in (("added", None, added), ("deleted", deleted, None),
                                         ("renamed", renamed, destination)):
            row = {"kind": kind, "verification": str(verification)}
            before, after = b"", b""
            if old_path:
                snapshot = self.project / (kind + "-snapshot")
                snapshot.write_bytes(old_path.read_bytes())
                paths.append(snapshot)
                row["old"] = {"path": str(old_path), "sha256": digest(old_path),
                              "snapshot": {"path": str(snapshot), "sha256": digest(snapshot)}}
                before = old_path.read_bytes()
            if new_path:
                row["new"] = {"path": str(new_path), "sha256": digest(new_path)}
                after = new_path.read_bytes()
            diff = self.project / (kind + "-difference.json")
            diff.write_text(json.dumps({"lines": list(difflib.ndiff(
                before.decode().splitlines(keepends=True), after.decode().splitlines(keepends=True)))}))
            paths.append(diff)
            row["diff"] = {"path": str(diff), "sha256": digest(diff)}
            material["version_changes"].append(row)
        material["files"].extend({"path": str(path), "sha256": digest(path)} for path in paths)
        self.manifest.write_text(json.dumps(material), encoding="utf-8")
        run, result = self.invoke(self.pack("all-file-mappings.md"), previous, extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(result["revision"], 2)

    def test_exact_v660_pass_can_start_an_explicit_version_without_inheriting_pass(self):
        self.assert_cross_version_pass_does_not_inherit_gate(
            "695b33b19608ca19afa9e8d27dab4f4a82da14571271c08a1f2cdd6ce3a29856")

    def test_matched_ce_r4_rules_can_start_an_explicit_version_without_inheriting_pass(self):
        self.assert_cross_version_pass_does_not_inherit_gate(
            "c570606d5b363b764ef2449ac8894ae134de099917b189d72b70e10c935c3f71")

    def test_v760_rules_can_start_an_explicit_version_without_inheriting_pass(self):
        self.assert_cross_version_pass_does_not_inherit_gate(
            "7bd355952fca141e0b4fc399d4ca85113f6d810eafe799866deac5cafa2761d7")

    def test_v790_rules_can_start_an_explicit_version_without_inheriting_pass(self):
        self.assert_cross_version_pass_does_not_inherit_gate(
            "3420903ca8298fbd1c9fc7f9d5d025290f0968a5eb703666a338eb34001289c4")

    def assert_cross_version_pass_does_not_inherit_gate(self, previous_digest):
        previous = self.first_pass()
        old = json.loads(previous.read_bytes())
        old.pop("terminal_response", None)
        old["binding"]["rules_sha256"] = previous_digest
        previous.write_text(json.dumps(old), encoding="utf-8")
        self.register_fixture_as_historical()
        options = self.version_materials(previous)
        closure.Proxy.response = closure.report("待整改", blocker=True)
        run, result = self.invoke(self.pack("compatible-upgrade-version.md"), previous, extra=options)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertFalse(result["gate_passed"])
        self.assertEqual(result["revision"], 2)
        receipt = json.loads(pathlib.Path(result["receipt"]).read_bytes())
        self.assertEqual(receipt["rules_transition"]["action"], "version_review")

    def test_preflight_validates_append_only_permission_without_sending(self):
        approval = self.approval(mode="unattended")
        previous = self.first_pass(approval)
        self.version_materials(previous, approval=approval)
        first = json.loads(previous.read_bytes())
        command = [sys.executable, "-B", str(closure.ROOT / "scripts/review_preflight.py"),
                   "--pack", first["pack"]["path"], "--point", "1", "--inputs", str(self.manifest),
                   "--receipt", str(previous), "--task-approval", str(approval),
                   "--version-approval", str(self.version_approval), "--model", "fixture-review-model"]
        before = len(closure.Proxy.requests)
        run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=15)
        result = json.loads(run.stdout)
        self.assertEqual(result["authorization"]["version_rechecks"], True, run.stdout + run.stderr)
        self.assertNotIn("version_authorization", result["blocked_conditions"])
        self.assertEqual(result["next_action"], "prepare_version_review")
        self.assertFalse(result["gate_passed"])
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_v2_permission_can_start_a_version_from_a_v1_pass(self):
        from test_authorization_send import approval as issue_event
        from test_authorization_v2 import pin, review_task, write_json
        import review_receipt

        legacy = self.approval(mode="unattended", max_requests=1)
        previous = self.first_pass(legacy)
        original = previous.read_bytes()
        legacy_bytes = legacy.read_bytes()
        rows = json.loads(self.manifest.read_bytes())["files"]
        migrated = write_json(self.project / "migrated.json",
                              review_task.migrate_v1_approval(str(legacy), rows))
        checked = review_receipt.inspect_receipt(str(previous))
        self.assertEqual(checked["receipt"]["binding"]["task_approval"]["sha256"], digest(legacy))

        options = self.version_materials(previous, explicit=False)
        source = pathlib.Path(json.loads(legacy_bytes)["approval_source"]["path"])
        event, _ = issue_event(self, "new-version", supersedes=migrated, include=(migrated, legacy, source))
        candidate = self.pack("candidate-v2.json.md")
        command = [sys.executable, "-B", str(closure.ROOT / "scripts/review_preflight.py"),
                   "--pack", str(candidate), "--point", "1", "--inputs", str(self.manifest),
                   "--previous", str(previous), "--task-approval", str(event),
                   "--consumer-check", options[-1], "--model", "fixture-review-model"]
        before = len(closure.Proxy.requests)
        preflight = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=15)
        result = json.loads(preflight.stdout)
        self.assertEqual(result["authorization"]["version_rechecks"], True, preflight.stdout)
        self.assertEqual(result["version_candidate"]["state"], "valid", preflight.stdout)
        self.assertEqual(len(closure.Proxy.requests), before)

        version_permission = json.loads(self.version_approval.read_bytes())
        version_permission["task_approval"] = {**pin(event), "task_id": "fixture-task"}
        write_json(self.version_approval, version_permission)
        manifest_bytes = self.manifest.read_bytes()
        run, refused = self.invoke(candidate, previous, extra=(*options, "--task-approval", str(event),
            "--version-approval", str(self.version_approval)))
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("v2 authorization event covers the version review", refused["error"])
        self.assertEqual(len(closure.Proxy.requests), before)
        self.assertEqual(self.manifest.read_bytes(), manifest_bytes)

        run, result = self.invoke(candidate, previous, extra=(*options, "--task-approval", str(event)))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(result["revision"], 2)
        self.assertEqual(len(closure.Proxy.requests), before + 1)
        self.assertEqual(previous.read_bytes(), original)
        self.assertEqual(legacy.read_bytes(), legacy_bytes)

        events = self.project / "authorization-events"
        events.mkdir()
        decision = events.parent / "withdraw.md"
        decision.write_text("The user withdraws approval for this review version.", encoding="utf-8")
        write_json(events / "revocation.json", {
            "schema": "research-session/authorization-revocation/v1", "approval": pin(event),
            "approver": pin(decision),
            "revoked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        })
        inspected = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=15)
        result = json.loads(inspected.stdout)
        self.assertEqual(result["authorization"]["state"], "revoked", inspected.stdout)
        self.assertEqual(result["version_candidate"]["state"], "invalid", inspected.stdout)
        self.assertIn("task_authorization", result["blocked_conditions"])
        self.assertEqual(len(closure.Proxy.requests), before + 1)

    def test_adding_new_task_permission_in_a_continuation_is_rejected(self):
        approval = self.approval()
        previous = self.first_pass(approval)
        original = json.loads(approval.read_bytes())
        renewed = self.project / "renewed-task.json"
        decision = self.project / "renewal-decision.md"
        decision.write_text("Synthetic time extension, not a task mutation.")
        now = dt.datetime.now(dt.timezone.utc)
        value = dict(original, allow_version_rechecks=True,
                     deadline=(now + dt.timedelta(hours=2)).isoformat(),
                     approval_source={"path": str(decision), "sha256": digest(decision)},
                     continuation={"previous": {"path": str(approval), "sha256": digest(approval)},
                                   "effective_at": now.isoformat()})
        renewed.write_text(json.dumps(value), encoding="utf-8")
        self.update_manifest(extra=[*self.approval_files, renewed, decision, previous])
        before = len(closure.Proxy.requests)
        run, result = self.invoke(self.pack("illegal-enable.md"), previous,
                                 extra=("--task-approval", str(renewed), "--timeout", "5"))
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("preserve task scope", result["error"])
        self.assertEqual(len(closure.Proxy.requests), before)

    def new_version_task(self, old_task, previous, *, name="next-task",
                         terms="Approved: review and remedy the next material revision."):
        decision = self.project / (name + "-decision.md")
        decision.write_text(terms, encoding="utf-8")
        new_task = self.project / (name + ".json")
        record = json.loads(old_task.read_bytes())
        for key in ("max_requests", "reserved_requests", "deadline", "closeout_seconds"):
            record.pop(key)
        record.update(task_id=name, review_ids=[self.review_id],
                      started_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                      approval_source={"path": str(decision), "sha256": digest(decision)},
                      version_continuation={
                          "previous": {"path": str(old_task), "sha256": digest(old_task)},
                          "receipt": {"path": str(previous), "sha256": digest(previous)},
                      })
        new_task.write_text(json.dumps(record), encoding="utf-8")
        self.approval_files.extend((new_task, decision))
        return new_task

    def test_new_version_task_can_continue_from_a_pass_with_exhausted_legacy_limit(self):
        old_task = self.approval(max_requests=1, reserved_requests=0)
        previous = self.first_pass(old_task)
        new_task = self.new_version_task(old_task, previous)
        options = self.version_materials(previous, approval=new_task)
        candidate = self.pack("continued-version.md")
        before = len(closure.Proxy.requests)
        run, preview = self.invoke(candidate, previous, extra=(*options, "--dry-run"))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(preview["stage"], "dry_run")
        self.assertEqual(len(closure.Proxy.requests), before)
        run, result = self.invoke(candidate, previous, extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(result["revision"], 2)
        self.assertEqual(len(closure.Proxy.requests), before + 1)

    def test_migrated_version_task_uses_the_latest_pass(self):
        from test_authorization_v2 import pin, review_task, write_json

        original = self.approval()
        first = self.first_pass(original)
        legacy = self.new_version_task(original, first)
        options = self.version_materials(first, approval=legacy)
        run, second = self.invoke(self.pack("legacy-version.md"), first, extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        latest = pathlib.Path(second["receipt"])
        self.old_source = self.source.read_bytes()
        self.old_snapshot = self.project / "version-2-source.snapshot"
        self.old_snapshot.write_bytes(self.old_source)
        options = self.version_materials(latest, approval=legacy, explicit=False,
                                         revision=3, new_source=b"threshold = 0.75\n")
        manifest = json.loads(self.manifest.read_bytes())
        manifest["files"].append(pin(first))
        events = self.project / "authorization-events"
        events.mkdir()
        migrated = write_json(events / "migrated-version.json",
                              review_task.migrate_v1_approval(str(legacy), manifest["files"]))
        manifest["files"].append(pin(migrated))
        write_json(self.manifest, manifest)

        before = len(closure.Proxy.requests)
        run, third = self.invoke(self.pack("authorized-version.md"), latest,
                                 extra=(*options, "--task-approval", str(migrated)))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(third["revision"], 3)
        self.assertEqual(len(closure.Proxy.requests), before + 1)

    def test_interrupted_version_initial_can_use_one_bound_replacement(self):
        from test_unknown_replacement import add_supplement, ledger, reserve

        predecessor = pathlib.Path(os.environ.get("RS_TEST_VERSION_REPLACEMENT_PREDECESSOR") or closure.SCRIPT)
        current_dispatch = predecessor == closure.SCRIPT
        old_task = self.approval(max_requests=1, reserved_requests=0)
        with patch.object(closure, "SCRIPT", predecessor):
            previous = self.first_pass(old_task)
        previous_bytes = previous.read_bytes()
        terms = "Approved to review the fixture."
        new_task = self.new_version_task(old_task, previous, terms=terms)
        options = self.version_materials(previous, approval=new_task)
        candidate = self.pack("version-first.md")
        original_bytes = candidate.read_bytes()
        closure.Proxy.response_status = "in_progress"
        with patch.object(closure, "SCRIPT", predecessor):
            run, failed = self.invoke(candidate, previous, extra=options)
        self.assertEqual(run.returncode, 2, failed)
        self.assertEqual(failed["failure_kind"], "response_incomplete")
        self.assertEqual(len(closure.Proxy.requests), 2)
        closure.Proxy.response_status = "completed"
        home = os.environ["RESEARCH_SESSION_LEDGER_DIR"]
        scope = {"project_id": ledger.project_identity(self.project), "project_root": str(self.project),
                 "canonical": ledger.canonical_reviews(str(self.project))}
        summary = ledger.preflight(home, scope, self.review_id, 1)
        rows = ledger.read_entries(home)
        claim = next(row for row in rows if row.get("intent_id") == failed["intent_id"]
                     and row["kind"] == "send_intent")
        entry = summary["unknown_locks"][0]["entry_id"]
        assessment = ledger.send_lock_recovery_template(home, entry)
        note = self.project / "bounded-check.txt"
        note.write_text("The first send has no available terminal response.", encoding="utf-8")
        assessment.update(
            decision="reserve_one_replacement", outcome="unknown", operator="fixture",
            reviewed_at=ledger.utc_now(), basis="bound originals inspected",
            limitations="remote outcome unknown", review_record=ledger._bound_file(str(note)))
        add_supplement(self, assessment)
        replacement = reserve(self, home, entry, assessment)
        retry = (*options, "--replace-unknown", replacement["replacement_of"])
        new_pack = self.pack("version-replacement.md")
        run, preview = self.invoke(new_pack, previous, extra=(*retry, "--dry-run"))
        self.assertEqual(run.returncode, 0, preview)
        run, _ = self.invoke(self.pack("drift.md", "Changed material."), previous, extra=retry)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(len(closure.Proxy.requests), 2)
        if current_dispatch:
            self.assertTrue(claim["recovery_request"]["binding"]["version"])
            self.assertGreater(claim["recovery_request"]["max_output_tokens"], 0)
        run, result = self.invoke(new_pack, previous, extra=retry)
        self.assertEqual(run.returncode, 0, result)
        self.assertEqual(result["revision"], 2)
        receipt = json.loads(pathlib.Path(result["receipt"]).read_bytes())
        self.assertEqual(receipt["round"], 1)
        self.assertEqual(receipt["context"]["stage"], "version_initial")
        claims = [row for row in ledger.read_entries(home) if row["kind"] == "send_intent"]
        self.assertEqual(len(claims), 3)
        self.assertEqual(claims[-1]["replaces_unknown_intent"], claim["entry_id"])
        self.assertEqual(claims[-1]["version_parent_sha256"], digest(previous))
        run, _ = self.invoke(self.pack("version-third.md"), previous, extra=retry)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(len(closure.Proxy.requests), 3)
        self.assertEqual(candidate.read_bytes(), original_bytes)
        self.assertEqual(previous.read_bytes(), previous_bytes)

    def test_new_version_does_not_consume_another_objects_legacy_authority(self):
        other = "independent-subject"
        old_task = self.approval(review_ids=[self.review_id, other], max_requests=2, reserved_requests=0)
        previous = self.first_pass(old_task)
        new_task = self.new_version_task(old_task, previous)
        options = self.version_materials(previous, approval=new_task)
        run, _ = self.invoke(self.pack("version-a.md"), previous, extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.review_id = other
        self.source = self.project / "other.py"
        self.source.write_text("threshold = 0.5\n", encoding="utf-8")
        self.update_manifest(extra=self.approval_files[:2])
        options = ("--task-approval", str(old_task), "--timeout", "5")
        pack = self.pack("other.md", text="Evidence for the other subject.")
        before = len(closure.Proxy.requests)
        preview, _ = self.invoke(pack, extra=(*options, "--dry-run"))
        self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
        run, _ = self.invoke(pack, extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(len(closure.Proxy.requests), before + 1)

    def test_read_only_preflight_distinguishes_candidate_pack_from_previous_receipt(self):
        previous = self.first_pass()
        options = self.version_materials(previous)
        candidate = self.pack("version-preflight.md")
        before = len(closure.Proxy.requests)
        command = [sys.executable, "-B", str(closure.ROOT / "scripts/review_preflight.py"),
                              "--pack", str(candidate), "--point", "1", "--inputs", str(self.manifest),
                              "--previous", str(previous), "--model", "fixture-review-model",
                              "--version-approval", str(self.version_approval), "--consumer-check", options[-1]]
        run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertTrue(run.stdout, run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result["receipt"]["state"], "valid")
        self.assertEqual(result["next_action"], "prepare_version_review")
        self.assertEqual(result["version_candidate"]["state"], "valid")
        self.assertFalse(result["receipt_current"])
        self.assertFalse(result["gate_passed"])
        candidate.write_bytes(b" \n")
        run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=15)
        result = json.loads(run.stdout)
        self.assertEqual(result["version_candidate"]["state"], "invalid")
        self.assertIn("复核包为空", result["error"])
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_conflicting_latest_passes_cannot_start_a_version(self):
        previous = self.first_pass()
        duplicate = json.loads(previous.read_bytes())
        other_pack = self.directory / "second-original.md"
        other_pack.write_bytes(pathlib.Path(duplicate["pack"]["path"]).read_bytes())
        duplicate["pack"]["path"] = str(other_pack)
        duplicate.pop("terminal_response", None)
        other_pack.with_suffix(".md.review.json").write_text(json.dumps(duplicate), encoding="utf-8")
        self.register_fixture_as_historical()
        options = self.version_materials(previous)
        before = len(closure.Proxy.requests)
        for suffix in ((), ("--dry-run",)):
            run, result = self.invoke(self.pack("conflict.md"), previous, extra=(*options, *suffix))
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertIn("conflicting receipts", result["error"])
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_task_bound_pass_cannot_be_downgraded_to_controlled_version(self):
        approval = self.approval()
        previous = self.first_pass(approval)
        options = self.version_materials(previous, approval=approval)
        position = options.index("--task-approval")
        options = options[:position] + options[position + 2:]
        before = len(closure.Proxy.requests)
        run, result = self.invoke(self.pack("downgrade-task.md"), previous, extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("task", result["error"])
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_tampered_diff_and_missing_changed_source_are_rejected_before_send(self):
        previous = self.first_pass()
        options = self.version_materials(previous)
        original = json.loads(self.manifest.read_bytes())
        changed = json.loads(self.manifest.read_bytes())
        diff_path = pathlib.Path(changed["version_changes"][0]["diff"]["path"])
        diff_path.write_text(json.dumps({"lines": ["  threshold = 0.1\n"]}), encoding="utf-8")
        changed["version_changes"][0]["diff"]["sha256"] = digest(diff_path)
        for row in changed["files"]:
            if row["path"] == str(diff_path):
                row["sha256"] = digest(diff_path)
        self.manifest.write_text(json.dumps(changed), encoding="utf-8")
        before = len(closure.Proxy.requests)
        run, result = self.invoke(self.pack("false-diff.md"), previous, extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("reconstruct", result["error"])
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_wrong_object_expired_and_wrong_parent_authorization_cannot_send(self):
        previous = self.first_pass()
        options = self.version_materials(previous)
        original = json.loads(self.version_approval.read_bytes())
        before = len(closure.Proxy.requests)
        for field, replacement in (("review_id", "different-object"),
                                   ("deadline", "2000-01-01T00:00:00+00:00"),
                                   ("previous", {"path": str(previous), "sha256": "0" * 64})):
            with self.subTest(field=field):
                value = dict(original, **{field: replacement})
                self.version_approval.write_text(json.dumps(value), encoding="utf-8")
                material = json.loads(self.manifest.read_bytes())
                for row in material["files"]:
                    if row["path"] == str(self.version_approval):
                        row["sha256"] = digest(self.version_approval)
                self.manifest.write_text(json.dumps(material), encoding="utf-8")
                run, result = self.invoke(self.pack("wrong-" + field + ".md"), previous, extra=options)
                self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
                self.assertEqual(len(closure.Proxy.requests), before)

    def test_unpassed_new_version_cannot_be_replaced_by_replaying_older_pass(self):
        previous = self.first_pass()
        options = self.version_materials(previous)
        closure.Proxy.response = closure.report("待整改", blocker=True)
        run, first_version = self.invoke(self.pack("pending-version.md"), previous, extra=options)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        before = len(closure.Proxy.requests)
        run, preview = self.invoke(self.pack("preview-old-pass.md"), previous, extra=(*options, "--dry-run"))
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("latest", preview["error"])
        run, blocked = self.invoke(self.pack("replayed-old-pass.md"), previous, extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("latest", blocked["error"])
        self.assertEqual(len(closure.Proxy.requests), before)

    def test_unknown_send_on_new_version_stops_replay_and_consumes_one_request(self):
        approval = self.approval(max_requests=5)
        previous = self.first_pass(approval)
        options = self.version_materials(previous, approval=approval)
        closure.Proxy.callbacks["on_request"] = lambda: (_ for _ in ()).throw(ConnectionResetError("fixture"))
        before = len(closure.Proxy.requests)
        run, failed = self.invoke(self.pack("uncertain-version.md"), previous, extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertEqual(len(closure.Proxy.requests), before + 1)
        closure.Proxy.callbacks.clear()
        run, blocked = self.invoke(self.pack("after-uncertain.md"), previous, extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertEqual(len(closure.Proxy.requests), before + 1)
        self.assertFalse(blocked["gate_passed"])
        backfill = subprocess.run([
            sys.executable, "-B", str(closure.SCRIPT), "--ledger-backfill", str(self.project),
        ], capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(backfill.returncode, 0, backfill.stdout + backfill.stderr)
        rows = [json.loads(line) for line in
                (pathlib.Path(os.environ["RESEARCH_SESSION_LEDGER_DIR"]) / "ledger.jsonl")
                .read_text(encoding="utf-8").splitlines()]
        attempts = [row for row in rows if row["kind"] == "attempt"]
        self.assertTrue(attempts)
        self.assertTrue(all(row.get("revision") == 2 for row in attempts), attempts)
        self.assertTrue(all(row.get("version_parent_sha256") == digest(previous)
                            for row in attempts), attempts)
        self.assertEqual(len([row for row in rows if row["kind"] == "send_intent"]), 2)

    def test_legacy_and_autonomous_tasks_accept_append_only_version_authorization(self):
        for mode in ("autonomous", "unattended"):
            with self.subTest(mode=mode):
                if mode == "unattended":
                    self.doCleanups()
                    self.setUp()
                approval = self.approval(mode=mode)
                approved_bytes = approval.read_bytes()
                previous = self.first_pass(approval)
                options = self.version_materials(previous, approval=approval)
                run, result = self.invoke(self.pack("version2.md"), previous, extra=options)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertEqual(result["round"], 1)
                self.assertEqual(approval.read_bytes(), approved_bytes)

    def test_concurrent_version_requests_only_send_once(self):
        previous = self.first_pass()
        options = self.version_materials(previous)
        entered, release = threading.Event(), threading.Event()
        closure.Proxy.callbacks["on_request"] = lambda: (entered.set(), release.wait(5))
        before = len(closure.Proxy.requests)
        processes = []
        try:
            for name in ("parallel-a.md", "parallel-b.md"):
                cmd = [sys.executable, "-B", str(closure.SCRIPT), "--pack", str(self.pack(name)),
                       "--point", "1", "--port", str(self.server.server_port), "--no-stream",
                       "--inputs", str(self.manifest), "--previous", str(previous), *options]
                processes.append(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                  text=True, encoding="utf-8"))
                if len(processes) == 1:
                    self.assertTrue(entered.wait(5))
        finally:
            release.set()
            outputs = [process.communicate(timeout=15) for process in processes]
        self.assertEqual(len(closure.Proxy.requests) - before, 1, outputs)
