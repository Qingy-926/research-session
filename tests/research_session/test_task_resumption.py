"""Explicitly resume a stopped task without resetting review or request history."""

import datetime as dt
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_review_closure as closure
import test_task_review as task
import test_version_review as version


def pin(path):
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


class TaskResumptionTest(unittest.TestCase):
    server = closure.ReviewClosureTest.server
    setUpClass = classmethod(closure.ReviewClosureTest.setUpClass.__func__)
    tearDownClass = classmethod(closure.ReviewClosureTest.tearDownClass.__func__)
    setUp = closure.ReviewClosureTest.setUp
    update_manifest = closure.ReviewClosureTest.update_manifest
    pack = closure.ReviewClosureTest.pack
    invoke = closure.ReviewClosureTest.invoke
    _restore_ledger_env = staticmethod(closure.ReviewClosureTest._restore_ledger_env)
    _restore_model_env = staticmethod(closure.ReviewClosureTest._restore_model_env)
    approval = task.TaskReviewTest.approval
    progress = task.TaskReviewTest.progress
    adverse = task.TaskReviewTest.adverse
    first_pass = version.VersionReviewTest.first_pass
    version_materials = version.VersionReviewTest.version_materials
    consumer_source = version.VersionReviewTest.consumer_source
    consumer_materials = version.VersionReviewTest.consumer_materials

    def resumed_approval(self, old_path, receipt_path):
        old = json.loads(old_path.read_bytes())
        # Derive the stop from the published receipt so the fixture keeps
        # ended_at < started_at even on coarser system clocks.
        now = dt.datetime.fromisoformat(json.loads(receipt_path.read_bytes())["created_at"])
        terminal = self.project / "stopped-task.json"
        terminal.write_text(json.dumps({
            "schema": "fixture/task-terminal/v1", "task_id": old["task_id"],
            "status": "STOP_REVIEW_GATE", "observed_at": now.isoformat(),
            "terminal_for_current_user_authorization": True,
            "review": {"receipt": pin(receipt_path)},
        }), encoding="utf8")
        decision = self.project / "resumption-decision.md"
        decision.write_text(
            "Approve a new task linked to the stopped task and its final adverse receipt; "
            "preserve the object, rounds, original terminal state and cumulative budget.",
            encoding="utf8",
        )
        resumed = self.project / "resumed-task.json"
        record = dict(old, task_id="new-approved-task",
                      started_at=(now + dt.timedelta(milliseconds=1)).isoformat(),
                      approval_source=pin(decision),
                      resumption={"previous": pin(old_path), "receipt": pin(receipt_path),
                                  "terminal": pin(terminal), "ended_at": now.isoformat()})
        record.pop("version_continuation", None)
        resumed.write_text(json.dumps(record), encoding="utf8")
        previous_files = [
            Path(row["path"]) for row in json.loads(self.manifest.read_bytes())["files"]
            if Path(row["path"]) != self.source
        ]
        self.approval_files = list(dict.fromkeys(
            [*previous_files, *self.approval_files, resumed, decision, terminal, receipt_path]))
        return resumed, terminal

    def test_new_task_resumes_same_rounds_and_cannot_reset_legacy_request_budget(self):
        original = self.approval(max_requests=2, points=[1, 2])
        self.update_manifest(extra=self.approval_files)
        self.adverse()
        run, first = self.invoke(
            self.pack(), extra=("--task-approval", str(original), "--timeout", "5"))
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        previous = Path(first["receipt"])
        old_bytes, receipt_bytes = original.read_bytes(), previous.read_bytes()
        resumed, _ = self.resumed_approval(original, previous)
        self.progress(1)
        closure.Proxy.response = closure.report()
        closure.Proxy.response["closed_findings"] = [
            {"id": "B1", "status": "已解决", "evidence": "Changed source and fresh verification."}]
        options = ("--task-approval", str(resumed), "--timeout", "5")
        run, current = self.invoke(self.pack("resumed.md"), str(previous), extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual((current["round"], current["cycle"]), (2, 1))
        self.assertEqual(current["binding"]["task_approval"]["task_id"], "new-approved-task")
        self.assertEqual(len(closure.Proxy.requests), 2)
        run, refused = self.invoke(self.pack("point2.md"), extra=(*options, "--point", "2"))
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("task request budget exhausted", refused["error"])
        self.assertEqual(len(closure.Proxy.requests), 2)
        self.assertEqual(original.read_bytes(), old_bytes)
        self.assertEqual(previous.read_bytes(), receipt_bytes)

    def test_registered_stop_blocks_old_approval_across_points(self):
        original = self.approval(points=[1, 2])
        self.update_manifest(extra=self.approval_files)
        self.adverse()
        options = ("--task-approval", str(original), "--timeout", "5")
        run, first = self.invoke(self.pack(), extra=options)
        self.assertEqual(run.returncode, 3, run.stdout)
        resumed, terminal = self.resumed_approval(original, Path(first["receipt"]))
        import subprocess
        command = [sys.executable, "-B", str(closure.SCRIPT), "--register-task-stop", str(terminal),
                   "--task-approval", str(original)]
        for _ in range(2):
            registered = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=20)
            self.assertEqual(registered.returncode, 0, registered.stdout + registered.stderr)
        self.progress(1)
        run, refused = self.invoke(self.pack("old-point2.md"), extra=(*options, "--point", "2"))
        self.assertEqual(run.returncode, 2, run.stdout)
        self.assertIn("registered terminal record", refused["error"])
        self.assertEqual(len(closure.Proxy.requests), 1)
        self.adverse(previous=True)
        run, result = self.invoke(self.pack("resumed.md"), first["receipt"],
                                  extra=("--task-approval", str(resumed), "--timeout", "5"))
        self.assertEqual(run.returncode, 3, run.stdout)
        self.assertEqual(result["round"], 2)

    def test_missing_or_wrong_stop_binding_refuses_before_transport(self):
        original = self.approval()
        self.update_manifest(extra=self.approval_files)
        self.adverse()
        _, first = self.invoke(
            self.pack(), extra=("--task-approval", str(original), "--timeout", "5"))
        previous = Path(first["receipt"])
        resumed, terminal = self.resumed_approval(original, previous)
        initial_task = json.loads(resumed.read_bytes())
        initial_terminal = terminal.read_bytes()
        for mutation in ("missing_link", "wrong_terminal_task", "not_terminal",
                         "wrong_terminal_receipt", "wrong_receipt_sha",
                         "wrong_object", "changed_budget", "overlapping_windows"):
            with self.subTest(mutation=mutation):
                changed = json.loads(json.dumps(initial_task))
                stop = json.loads(initial_terminal)
                if mutation == "missing_link":
                    changed.pop("resumption")
                elif mutation == "wrong_terminal_task":
                    stop["task_id"] = "other-task"
                elif mutation == "not_terminal":
                    stop["terminal_for_current_user_authorization"] = False
                elif mutation == "wrong_terminal_receipt":
                    stop["review"]["receipt"]["sha256"] = "0" * 64
                elif mutation == "wrong_receipt_sha":
                    changed["resumption"]["receipt"]["sha256"] = "0" * 64
                elif mutation == "wrong_object":
                    changed["review_ids"] = ["other-object"]
                elif mutation == "changed_budget":
                    changed["max_requests"] = 9
                else:
                    changed["started_at"] = json.loads(original.read_bytes())["started_at"]
                terminal.write_text(json.dumps(stop), encoding="utf8")
                if "resumption" in changed:
                    changed["resumption"]["terminal"] = pin(terminal)
                resumed.write_text(json.dumps(changed), encoding="utf8")
                self.progress(2)
                closure.Proxy.response = closure.report()
                closure.Proxy.response["closed_findings"] = [
                    {"id": "B1", "status": "已解决", "evidence": "Fresh source."}]
                run, result = self.invoke(self.pack(mutation + ".md"), str(previous),
                    extra=("--task-approval", str(resumed), "--timeout", "5"))
                self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
                self.assertEqual(len(closure.Proxy.requests), 1, result)

    def resumed_version(self, explicit, *, separate_version_task=False):
        original = (self.approval(max_requests=1, reserved_requests=0) if separate_version_task
                    else self.approval(allow_version_rechecks=True))
        parent = self.first_pass(original)
        if separate_version_task:
            decision = self.project / "version-task-decision.md"
            decision.write_text("Approve a successor version task.", encoding="utf8")
            next_task = self.project / "version-task.json"
            record = json.loads(original.read_bytes())
            for key in ("max_requests", "reserved_requests", "deadline", "closeout_seconds"):
                record.pop(key)
            record.update(task_id="separately-approved-version",
                          started_at=dt.datetime.now(dt.timezone.utc).isoformat(), approval_source=pin(decision),
                          version_continuation={"previous": pin(original), "receipt": pin(parent)})
            next_task.write_text(json.dumps(record), encoding="utf8")
            self.approval_files.extend((decision, next_task))
            original = next_task
        options = self.version_materials(parent, approval=original, explicit=explicit)
        self.adverse()
        run, first = self.invoke(self.pack("version-initial.md"), str(parent), extra=options)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        previous = Path(first["receipt"])
        version_binding = json.loads(previous.read_bytes())["binding"]["version"]
        previous_bytes = previous.read_bytes()
        resumed, terminal = self.resumed_approval(original, previous)
        if separate_version_task:
            registered = subprocess.run([sys.executable, "-B", str(closure.SCRIPT),
                "--register-task-stop", str(terminal), "--task-approval", str(original)],
                capture_output=True, encoding="utf-8", timeout=20)
            self.assertEqual(registered.returncode, 0, registered.stdout + registered.stderr)
        self.progress(3)
        consumer = self.consumer_materials(revision=2, round_number=2)
        closure.Proxy.response = closure.report()
        closure.Proxy.response["closed_findings"] = [
            {"id": "B1", "status": "已解决", "evidence": "Bound source and new check."}]
        run, result = self.invoke(self.pack("resumed-version.md"), str(previous),
            extra=("--task-approval", str(resumed), "--timeout", "5", *consumer))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual((result["revision"], result["round"], result["cycle"]), (2, 2, 1))
        self.assertEqual(result["binding"]["version"], version_binding)
        self.assertEqual(previous.read_bytes(), previous_bytes)
        self.assertEqual(len(closure.Proxy.requests), 3)

    def test_resumption_preserves_initial_version_permission(self):
        self.resumed_version(explicit=False)

    def test_resumption_preserves_explicit_version_permission(self):
        self.resumed_version(explicit=True)

    def test_resumption_after_separately_approved_version_keeps_its_revision(self):
        self.resumed_version(explicit=True, separate_version_task=True)

    def test_resumed_task_can_extend_without_changing_scope_or_budget(self):
        original = self.approval()
        self.update_manifest(extra=self.approval_files)
        self.adverse()
        _, first = self.invoke(
            self.pack(), extra=("--task-approval", str(original), "--timeout", "5"))
        previous = Path(first["receipt"])
        resumed, _ = self.resumed_approval(original, previous)
        initial = json.loads(resumed.read_bytes())
        decision = self.project / "extension-decision.md"
        decision.write_text("Explicitly extend the same resumed task.", encoding="utf8")
        continued = self.project / "extended-task.json"
        record = dict(
            initial, approval_source=pin(decision),
            deadline=(dt.datetime.fromisoformat(initial["deadline"]) + dt.timedelta(hours=1)).isoformat(),
            continuation={"previous": pin(resumed),
                          "effective_at": dt.datetime.now(dt.timezone.utc).isoformat()})
        record.pop("resumption")
        self.approval_files.extend([continued, decision])
        for mutation in ("task_id", "started_at", "review_ids", "max_requests", "none"):
            with self.subTest(mutation=mutation):
                changed = dict(record)
                if mutation == "task_id":
                    changed["task_id"] = "unapproved-new-task"
                elif mutation == "started_at":
                    changed["started_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
                elif mutation == "review_ids":
                    changed["review_ids"] = ["another-object"]
                elif mutation == "max_requests":
                    changed["max_requests"] += 1
                continued.write_text(json.dumps(changed), encoding="utf8")
                self.progress(4)
                closure.Proxy.response = closure.report()
                closure.Proxy.response["closed_findings"] = [
                    {"id": "B1", "status": "已解决", "evidence": "Changed source and fresh verification."}]
                run, result = self.invoke(self.pack("extended-" + mutation + ".md"), str(previous),
                    extra=("--task-approval", str(continued), "--timeout", "5"))
                self.assertEqual(run.returncode, 0 if mutation == "none" else 2,
                                 run.stdout + run.stderr)
                self.assertEqual(len(closure.Proxy.requests), 2 if mutation == "none" else 1, result)
        self.assertEqual((result["round"], result["cycle"]), (2, 1))
        self.assertEqual(result["binding"]["task_approval"]["task_id"], initial["task_id"])

    def test_historical_permission_cannot_extend_a_controlled_task_window(self):
        scripts = str(closure.ROOT / "scripts")
        sys.path.insert(0, scripts)
        self.addCleanup(sys.path.remove, scripts)
        import review_version

        now = dt.datetime.now(dt.timezone.utc)
        previous = self.project / "controlled-parent.json"
        parent = {"binding": {}, "created_at": (now - dt.timedelta(hours=3)).isoformat()}
        previous.write_text(json.dumps(parent), encoding="utf8")
        source = self.project / "controlled-human.md"
        source.write_text("Approve this controlled version only within its window.", encoding="utf8")
        permission = self.project / "controlled-permission.json"
        permission.write_text(json.dumps({
            "schema": "research-session/version-approval/v1", "revoked": False,
            "project_id": "fixture/project-991", "review_id": self.review_id, "point": 1,
            "previous": pin(previous), "approval_source": pin(source),
            "effective_at": (now - dt.timedelta(hours=2)).isoformat(),
            "deadline": (now - dt.timedelta(hours=1)).isoformat(),
        }), encoding="utf8")
        binding = {"files": [pin(p) for p in (previous, source, permission)],
                   "review_id": self.review_id, "point": 1}
        historical = {"round": 1, "created_at": (now - dt.timedelta(minutes=90)).isoformat()}
        scope = {"project_id": "fixture/project-991"}
        with self.assertRaisesRegex(ValueError, "expired|window"):
            review_version.validate_authorization(
                str(permission), str(previous), parent, binding, scope, 5,
                historical_receipt=historical)

        approval = self.approval()
        record = json.loads(approval.read_bytes())
        for field in ("deadline", "closeout_seconds", "max_requests", "reserved_requests"):
            del record[field]
        approval.write_text(json.dumps(record), encoding="utf-8")
        binding["files"] += [pin(path) for path in self.approval_files]
        binding["task_approval"] = dict(pin(approval), task_id=record["task_id"], mode=record["mode"])
        historical["binding"] = {"version": {"authorization": pin(permission)}}
        checked = review_version.validate_authorization(
            str(permission), str(previous), parent, binding, scope, 5, historical_receipt=historical)
        self.assertEqual(checked["sha256"], pin(permission)["sha256"])
