"""Task-bound continued remediation, using the real dispatcher and local provider."""

import datetime as dt
import concurrent.futures
import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_review_closure as closure


class TaskReviewTest(unittest.TestCase):
    _shared_server = None
    _server_thread = None
    server = closure.ReviewClosureTest.server
    setUpClass = classmethod(closure.ReviewClosureTest.setUpClass.__func__)
    tearDownClass = classmethod(closure.ReviewClosureTest.tearDownClass.__func__)
    setUp = closure.ReviewClosureTest.setUp
    update_manifest = closure.ReviewClosureTest.update_manifest
    register_fixture_as_historical = closure.ReviewClosureTest.register_fixture_as_historical
    pack = closure.ReviewClosureTest.pack
    invoke = closure.ReviewClosureTest.invoke
    _restore_ledger_env = staticmethod(closure.ReviewClosureTest._restore_ledger_env)
    _restore_model_env = staticmethod(closure.ReviewClosureTest._restore_model_env)

    def approval(self, mode="autonomous", **overrides):
        now = dt.datetime.now(dt.timezone.utc)
        source = self.project / "task-approval.md"
        source.write_text("Approved: repair and independently review this fixture task.", encoding="utf-8")
        path = self.project / "task-approval.json"
        data = {
            "schema": "research-session/review-task/v1", "task_id": "fixture-task",
            "mode": mode, "project_id": self.project.parent.name.lower() + "/project-991",
            "review_ids": [self.review_id], "points": [1],
            "approval_source": {"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
            "started_at": (now - dt.timedelta(minutes=1)).isoformat(),
            "deadline": (now + dt.timedelta(hours=1)).isoformat(),
            "closeout_seconds": 60, "max_requests": 5, "reserved_requests": 0, "revoked": False,
        }
        data.update(overrides)
        path.write_text(json.dumps(data), encoding="utf-8")
        self.approval_files = [path, source]
        return path

    def progress(self, index, *, evidence=None, kind="verified_fix"):
        target = evidence or self.source
        target.write_text("threshold = %d\n" % index, encoding="utf-8")
        self.check_serial = getattr(self, "check_serial", 0) + 1
        verification = self.project / ("check-%d-%d.json" % (index, self.check_serial))
        run = subprocess.run([
            sys.executable, "-B", str(closure.ROOT / "scripts/review_evidence.py"),
            "--verify", str(verification), "--input", str(target), "--cwd", str(self.project),
            "--", sys.executable, "-c",
            "from pathlib import Path; assert Path(%r).read_text().strip() == %r"
            % (str(target), "threshold = %d" % index),
        ], capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        result = json.loads(run.stdout)
        self.update_manifest(extra=[*getattr(self, "approval_files", []), verification, result["log"],
                                    *([evidence] if evidence else [])])
        data = json.loads(self.manifest.read_text())
        data["verifications"] = [str(verification)]
        data["remediation_progress"] = [
            {"finding_id": "B1", "path": str(target), "verification": str(verification), "kind": kind}
        ]
        self.manifest.write_text(json.dumps(data), encoding="utf-8")

    def adverse(self, previous=False):
        value = closure.report("待整改", blocker=True)
        if previous:
            value["closed_findings"] = [{"id": "B1", "status": "未解决", "evidence": "Verified repair still needs judgment."}]
        closure.Proxy.response = value

    def invoke_with_clock(self, pack, approval, clock, after_response):
        sys.path.insert(0, str(closure.ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(closure.ROOT / "scripts"))
        import audit_dispatch

        base = dt.datetime

        class Clock(base):
            @classmethod
            def now(cls, tz=None):
                return clock[0].astimezone(tz).replace(tzinfo=tz)

        post = audit_dispatch.responses_post

        def advance_after_post(*args, **kwargs):
            response = post(*args, **kwargs)
            clock[0] = after_response
            return response

        argv = [str(closure.SCRIPT), "--pack", str(pack), "--point", "1",
                "--port", str(self.server.server_port), "--no-stream", "--inputs",
                str(self.manifest), "--task-approval", str(approval), "--timeout", "5"]
        messages = io.StringIO()
        with (patch.object(dt, "datetime", Clock), patch.object(sys, "argv", argv),
              patch.object(audit_dispatch, "responses_post", side_effect=advance_after_post),
              contextlib.redirect_stdout(messages), self.assertRaises(SystemExit) as stopped):
            audit_dispatch.main()
        return stopped.exception.code, json.loads(messages.getvalue())

    def test_valid_response_does_not_need_a_second_full_send_budget(self):
        now = dt.datetime.now(dt.timezone.utc)
        deadline = now + dt.timedelta(seconds=66)
        approval = self.approval(deadline=deadline.isoformat())
        self.update_manifest(extra=self.approval_files)
        code, result = self.invoke_with_clock(
            self.pack(), approval, [now], now + dt.timedelta(seconds=3))
        self.assertEqual(len(closure.Proxy.requests), 1)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["gate_passed"])

    def test_response_at_deadline_can_publish_for_an_authorized_send(self):
        now = dt.datetime.now(dt.timezone.utc)
        deadline = now + dt.timedelta(seconds=66)
        approval = self.approval(deadline=deadline.isoformat())
        self.update_manifest(extra=self.approval_files)
        pack = self.pack()
        before = pack.read_bytes()
        code, result = self.invoke_with_clock(pack, approval, [now], deadline)
        self.assertEqual(len(closure.Proxy.requests), 1)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["gate_passed"])
        self.assertTrue(pack.read_bytes().startswith(before))
        receipt = json.loads(Path(result["receipt"]).read_bytes())
        self.assertEqual(dt.datetime.fromisoformat(receipt["sent_at"]), now)
        self.assertEqual(dt.datetime.fromisoformat(receipt["created_at"]), deadline)

    def test_same_second_receipt_is_valid_in_its_approval_window(self):
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=500000)
        started = now - dt.timedelta(microseconds=250000)
        approval = self.approval(started_at=started.isoformat())
        self.update_manifest(extra=self.approval_files)
        code, result = self.invoke_with_clock(self.pack(), approval, [now], now)
        self.assertEqual(code, 0, result)
        import review_task

        receipt = json.loads(Path(result["receipt"]).read_bytes())
        chain = review_task.approval_chain(str(approval), receipt["binding"]["files"])
        review_task.validate_receipt(receipt, chain)

    def test_task_continues_same_id_past_two_rounds_in_both_modes(self):
        for mode in ("autonomous", "unattended"):
            with self.subTest(mode=mode):
                # Independent projects/ledgers for the two modes.
                if mode == "unattended":
                    self.doCleanups()
                    self.setUp()
                approval = self.approval(mode)
                task = json.loads(approval.read_text(encoding="utf-8"))
                task.pop("max_requests")
                task.pop("reserved_requests")
                approval.write_text(json.dumps(task), encoding="utf-8")
                self.update_manifest(extra=self.approval_files)
                options = ("--task-approval", str(approval), "--timeout", "5")
                self.adverse()
                run, first = self.invoke(self.pack(), extra=options)
                self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
                self.assertEqual(first["disposition"], "task_revise")
                previous = first["receipt"]
                for round_number in range(2, 7):
                    self.progress(round_number)
                    self.adverse(previous=True)
                    run, result = self.invoke(self.pack(f"round-{round_number}.md"),
                                              previous, extra=options)
                    self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
                    self.assertEqual(result["round"], round_number)
                    self.assertEqual(result["disposition"], "task_revise")
                    previous = result["receipt"]
                self.progress(7)
                closure.Proxy.response = closure.report()
                closure.Proxy.response["closed_findings"] = [
                    {"id": "B1", "status": "已解决", "evidence": "The current threshold and independent checks are explicit."}
                ]
                run, final = self.invoke(self.pack("round-7.md"), previous, extra=options)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertEqual(final["round"], 7)
                self.assertEqual(final["binding"]["review_id"], self.review_id)
                self.assertEqual(final["cycle"], 1)
                self.assertEqual(len(closure.Proxy.requests), 7)

    def test_task_rejects_no_progress_and_expired_or_wrong_project_approval(self):
        approval = self.approval()
        self.source.write_text("threshold = 0\n", encoding="utf-8")
        self.update_manifest(extra=self.approval_files)
        options = ("--task-approval", str(approval), "--timeout", "5")
        self.adverse()
        _, first = self.invoke(self.pack(), extra=options)
        before = len(closure.Proxy.requests)
        run, rejected = self.invoke(self.pack("no-progress.md", "Request again with no actual repairs."), first["receipt"], extra=options)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("progress", rejected["error"])
        self.assertEqual(len(closure.Proxy.requests), before)
        copied = self.project / "copied-baseline.txt"
        self.progress(0, evidence=copied)
        run, stopped = self.invoke(self.pack("copied-baseline.md"), first["receipt"], extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("repeats previously reviewed source bytes", stopped["error"])
        self.assertEqual(len(closure.Proxy.requests), 1)
        self.progress(1)
        for key, value in (("revoked", True), ("project_id", "other/project"),
                           ("deadline", "2020-01-01T00:00:00+00:00"),
                           ("mode", "controlled"), ("max_requests", 1)):
            original = json.loads(approval.read_text())
            changed = dict(original, **{key: value})
            approval.write_text(json.dumps(changed), encoding="utf-8")
            self.update_manifest(extra=self.approval_files)
            run, _ = self.invoke(self.pack(key + ".md"), first["receipt"], extra=options)
            self.assertNotEqual(run.returncode, 0, key)
            self.assertEqual(len(closure.Proxy.requests), before, key)
            approval.write_text(json.dumps(original), encoding="utf-8")

    def test_renewed_task_continues_to_round_four_and_keeps_cross_point_budget(self):
        approval = self.approval(mode="unattended", max_requests=4, points=[1, 2])
        self.update_manifest(extra=self.approval_files)
        options = ("--task-approval", str(approval), "--timeout", "5")
        self.adverse()
        run, current = self.invoke(self.pack(), extra=options)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        for index in (1, 2):
            self.progress(index)
            self.adverse(previous=True)
            run, current = self.invoke(self.pack(f"prior-{index}.md"), current["receipt"], extra=options)
            self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertEqual(current["round"], 3)
        original_bytes = approval.read_bytes()
        original_receipt = self.directory / "prior-2.md.review.json"
        receipt_bytes = original_receipt.read_bytes()
        old = json.loads(original_bytes)
        now = dt.datetime.now(dt.timezone.utc)
        decision = self.project / "renewal.md"
        decision.write_text("Approved: continue the same fixture with its cumulative budget.", encoding="utf-8")
        renewed = self.project / "renewal.json"
        new = dict(old, deadline=(now + dt.timedelta(hours=2)).isoformat(),
                   approval_source={"path": str(decision), "sha256": hashlib.sha256(decision.read_bytes()).hexdigest()},
                   continuation={
                       "previous": {"path": str(approval), "sha256": hashlib.sha256(original_bytes).hexdigest()},
                       "effective_at": now.isoformat(),
                   })
        renewed.write_text(json.dumps(new), encoding="utf-8")
        self.approval_files.extend([renewed, decision])
        self.progress(3)
        options = ("--task-approval", str(renewed), "--timeout", "5")
        for key, change in (
            ("started_at", now.isoformat()),
            ("max_requests", 5),
            ("points", [1, 2, 3]),
            ("revoked", True),
            ("continuation", dict(new["continuation"], effective_at=(now + dt.timedelta(hours=1)).isoformat())),
            ("continuation", dict(new["continuation"], previous={"path": str(approval), "sha256": "0" * 64})),
        ):
            renewed.write_text(json.dumps(dict(new, **{key: change})), encoding="utf-8")
            self.progress(3)
            run, _ = self.invoke(self.pack(f"reject-{self.check_serial}.md"), str(original_receipt), extra=options)
            self.assertEqual(run.returncode, 2, key)
            self.assertEqual(len(closure.Proxy.requests), 3, key)
        renewed.write_text(json.dumps(new), encoding="utf-8")
        self.progress(3)
        self.adverse(previous=True)
        run, fourth = self.invoke(self.pack("renewed.md"), str(original_receipt), extra=options)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertEqual((fourth["round"], fourth["cycle"]), (4, 1))
        self.assertEqual(fourth["binding"]["review_id"], self.review_id)
        self.assertEqual(original_receipt.read_bytes(), receipt_bytes)
        self.assertEqual(approval.read_bytes(), original_bytes)
        for flags in (("--dry-run",), ()):
            run, stopped = self.invoke(self.pack("result-point.md"), extra=(*options, "--point", "2", *flags))
            self.assertEqual(run.returncode, 2)
            self.assertIn("task request budget exhausted", stopped["error"])
            self.assertEqual(len(closure.Proxy.requests), 4)

    def test_approved_first_review_cannot_supply_progress_without_baseline(self):
        approval = self.approval()
        self.progress(1)
        pack = self.pack()
        for flags in (("--dry-run",), ()):
            run, result = self.invoke(pack, extra=("--task-approval", str(approval), "--timeout", "5", *flags))
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertIn("requires an unresolved predecessor", result["error"])
            self.assertEqual(closure.Proxy.requests, [])

    def test_new_approval_without_time_limits_runs_first_review_and_remediation(self):
        approval = self.approval()
        record = json.loads(approval.read_bytes())
        for field in ("deadline", "closeout_seconds", "max_requests", "reserved_requests"):
            del record[field]
        approval.write_text(json.dumps(record), encoding="utf-8")
        self.update_manifest(extra=self.approval_files)
        options = ("--task-approval", approval, "--timeout", "5")
        self.adverse()
        run, first = self.invoke(self.pack(), extra=options)
        self.assertEqual(run.returncode, 3, run.stdout)
        self.progress(1)
        self.adverse(previous=True)
        run, second = self.invoke(self.pack("repair.md"), first["receipt"], extra=options)
        self.assertEqual(run.returncode, 3, run.stdout)
        self.assertEqual(second["round"], 2)
        self.assertEqual(len(closure.Proxy.requests), 2)

    def test_continuation_keeps_request_budget_when_fields_are_omitted(self):
        approval = self.approval(max_requests=1)
        self.update_manifest(extra=self.approval_files)
        self.adverse()
        run, first = self.invoke(self.pack(), extra=("--task-approval", str(approval), "--timeout", "5"))
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertEqual(len(closure.Proxy.requests), 1)
        old = json.loads(approval.read_bytes())
        now = dt.datetime.now(dt.timezone.utc)
        decision = self.project / "uncapped.md"
        decision.write_text("Approved: extend the deadline.", encoding="utf-8")
        renewed = self.project / "uncapped.json"
        new = {key: value for key, value in old.items() if key not in ("max_requests", "reserved_requests")}
        new.update(deadline=(now + dt.timedelta(hours=2)).isoformat(),
                   approval_source={"path": str(decision), "sha256": hashlib.sha256(decision.read_bytes()).hexdigest()},
                   continuation={"previous": {"path": str(approval), "sha256": hashlib.sha256(approval.read_bytes()).hexdigest()},
                                 "effective_at": now.isoformat()})
        renewed.write_text(json.dumps(new), encoding="utf-8")
        self.approval_files.extend([renewed, decision])
        self.progress(1)
        self.adverse(previous=True)
        run, second = self.invoke(self.pack("uncapped-round.md"), first["receipt"],
                                  extra=("--task-approval", str(renewed), "--timeout", "5"))
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("request budget exhausted", second["error"])
        self.assertEqual(len(closure.Proxy.requests), 1)

    def test_valid_incomplete_receipt_can_continue_after_checklist_evidence(self):
        approval = self.approval()
        self.update_manifest(extra=self.approval_files)
        options = ("--task-approval", str(approval), "--timeout", "5")
        response = closure.report("未完成")
        response["checklist"][0].update(status="存疑", reason="Missing original threshold evidence.")
        closure.Proxy.response = response
        _, first = self.invoke(self.pack(), extra=options)
        self.assertTrue(first["review_completed"], first)

        missing = self.project / "threshold-evidence.txt"
        self.progress(1, evidence=missing)
        data = json.loads(self.manifest.read_bytes())
        data["remediation_progress"][0]["finding_id"] = "checklist:1"
        self.manifest.write_text(json.dumps(data), encoding="utf-8")
        closure.Proxy.response = closure.report("通过")
        run, second = self.invoke(self.pack("evidence-added.md"), first["receipt"], extra=options)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(second["round"], 2)
        self.assertEqual(len(closure.Proxy.requests), 2)

    def test_new_approval_replaces_expired_legacy_approval_without_expiring_the_receipt(self):
        sys.path.insert(0, str(closure.ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(closure.ROOT / "scripts"))
        import review_task

        start = dt.datetime(2026, 11, 22, tzinfo=dt.timezone.utc)
        old_path = self.approval(started_at=start.isoformat(),
                                 deadline=(start + dt.timedelta(hours=2)).isoformat())
        old = json.loads(old_path.read_bytes())
        new_path = self.project / "new.json"
        source = self.project / "new.md"
        source.write_text("Approve this continuation after expiry.", encoding="utf-8")

        def pin(path):
            return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

        effective = start + dt.timedelta(hours=4)
        new = dict(old, approval_source=pin(source), continuation={"previous": pin(old_path)})
        del new["deadline"], new["closeout_seconds"]
        new_path.write_text(json.dumps(new), encoding="utf-8")
        binding = {"review_id": self.review_id, "point": 1,
                   "files": [pin(path) for path in [*self.approval_files, new_path, source]]}
        scope = {"project_id": old["project_id"]}

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return effective + dt.timedelta(minutes=1)

        with patch.object(review_task.dt, "datetime", Clock):
            with self.assertRaisesRegex(ValueError, "budget"):
                review_task.validate(str(old_path), binding, scope, 5)
            binding["task_approval"] = review_task.validate(str(new_path), binding, scope, 5)
            prior = dict(binding=dict(task_approval=dict(
                pin(old_path), task_id=old["task_id"], mode=old["mode"])))
            chain = review_task.approval_chain(str(new_path), binding["files"])
            review_task.validate_receipt(dict(prior, created_at=(start + dt.timedelta(hours=1)).isoformat()), chain)
            review_task.validate_receipt(dict(prior, created_at=(start + dt.timedelta(hours=3)).isoformat()), chain)

    def test_task_legacy_two_round_stop_continues_without_new_cycle(self):
        self.adverse()
        _, first = self.invoke(self.pack())
        self.progress(1)
        self.adverse(previous=True)
        _, second = self.invoke(self.pack("legacy-second.md"), first["receipt"])
        path = Path(second["receipt"])
        legacy = json.loads(path.read_bytes())
        legacy["context"].pop("review_policy")
        path.write_text(json.dumps(legacy), encoding="utf-8")
        self.register_fixture_as_historical()
        approval = self.approval()
        self.progress(2)
        run, third = self.invoke(self.pack("continued.md"), second["receipt"],
                                 extra=("--task-approval", str(approval), "--timeout", "5"))
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertEqual(third["round"], 3)
        self.assertEqual(third["disposition"], "task_revise")
        self.assertEqual(third["cycle"], 1)

    def test_task_rejected_first_can_be_repaired_but_not_repeated(self):
        approval = self.approval()
        self.update_manifest(extra=self.approval_files)
        options = ("--task-approval", str(approval), "--timeout", "5")
        self.adverse()
        closure.Proxy.response["decision"] = "不通过"
        _, first = self.invoke(self.pack(), extra=options)
        self.progress(1)
        self.adverse(previous=True)
        run, second = self.invoke(self.pack("fixed.md"), first["receipt"], extra=options)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertEqual(second["round"], 2)
        self.progress(2)
        _, third = self.invoke(self.pack("fixed2.md"), second["receipt"], extra=options)
        self.progress(1)
        before = len(closure.Proxy.requests)
        run, stopped = self.invoke(self.pack("oscillation.md"), third["receipt"], extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("repeats", stopped["error"])
        self.assertEqual(len(closure.Proxy.requests), before)
        renamed = self.project / "repackaged-evidence.txt"
        self.progress(1, evidence=renamed)
        run, stopped = self.invoke(self.pack("repackaged.md"), third["receipt"], extra=options)
        self.assertEqual(run.returncode, 2, run.stdout)
        self.assertEqual(len(closure.Proxy.requests), before)
        self.progress(3, evidence=self.project / "new-evidence.txt")
        run, fourth = self.invoke(self.pack("new-evidence.md"), third["receipt"], extra=options)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertEqual(fourth["round"], 4)
        self.assertEqual(len(closure.Proxy.requests), before + 1)

    def test_task_request_allocation_is_atomic_across_review_objects(self):
        approval = self.approval(max_requests=1, review_ids=[self.review_id, "second-object"])
        self.update_manifest(extra=self.approval_files)
        other_manifest = self.directory / "other-inputs.json"
        other = json.loads(self.manifest.read_text())
        other["review_id"] = "second-object"
        other_manifest.write_text(json.dumps(other), encoding="utf-8")
        packs = [self.pack("object-a.md"), self.pack("object-b.md")]

        def send(pair):
            pack, manifest = pair
            return subprocess.run([
                sys.executable, "-B", str(closure.SCRIPT), "--pack", str(pack), "--point", "1",
                "--inputs", str(manifest), "--port", str(self.server.server_port), "--no-stream",
                "--task-approval", str(approval), "--timeout", "5",
            ], capture_output=True, text=True, encoding="utf-8", timeout=15)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            runs = list(executor.map(send, zip(packs, [self.manifest, other_manifest])))
        self.assertEqual(sum(run.returncode == 0 for run in runs), 1, [r.stdout + r.stderr for r in runs])
        self.assertEqual(len(closure.Proxy.requests), 1)

    def test_cancelled_claim_does_not_spend_task_request_budget(self):
        sys.path.insert(0, str(closure.ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(closure.ROOT / "scripts"))
        import audit_dispatch

        approval = self.approval(max_requests=1)
        self.update_manifest(extra=self.approval_files)
        pack = self.pack()
        original = pack.read_bytes()
        claim_send = audit_dispatch.review_ledger.claim_send

        def claim_then_change(*args, **kwargs):
            result = claim_send(*args, **kwargs)
            if result["claimed"]:
                pack.write_bytes(original + b"\nConcurrent edit.\n")
            return result

        with patch.object(audit_dispatch.review_ledger, "claim_send", side_effect=claim_then_change):
            code, stopped = self.invoke_with_clock(
                pack, approval, [dt.datetime.now(dt.timezone.utc)], dt.datetime.now(dt.timezone.utc))
        self.assertEqual((code, stopped["stage"]), (2, "verify_binding"), stopped)
        self.assertEqual(len(closure.Proxy.requests), 0)
        pack.write_bytes(original)
        run, result = self.invoke(pack, extra=("--task-approval", str(approval), "--timeout", "5"))
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertTrue(result["gate_passed"])
        self.assertEqual(len(closure.Proxy.requests), 1)

    def test_task_budget_uses_the_approved_request_count(self):
        # 6 and 12 are concrete approval values, never a plugin default or cap.
        for limit in (6, 12):
            if limit == 12:
                self.doCleanups()
                self.setUp()
            approval = self.approval(max_requests=limit, reserved_requests=0)
            self.update_manifest(extra=self.approval_files)
            options = ("--task-approval", str(approval), "--timeout", "5")
            self.adverse()
            run, current = self.invoke(self.pack(), extra=options)
            self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
            for index in range(1, limit):
                self.progress(index)
                self.adverse(previous=True)
                run, nxt = self.invoke(self.pack("budget-%d-%d.md" % (limit, index)),
                                       current["receipt"], extra=options)
                self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
                self.assertEqual(nxt["round"], index + 1)
                current = nxt
            self.assertEqual(limit, len(closure.Proxy.requests))
            self.progress(limit)
            self.adverse(previous=True)
            run, stopped = self.invoke(self.pack("budget-%d-over.md" % limit),
                                       current["receipt"], extra=options)
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertIn("task request budget exhausted", stopped["error"])
            self.assertEqual(limit, len(closure.Proxy.requests))

    def test_competing_continuations_cannot_split_authority_across_objects(self):
        approval = self.approval(review_ids=[self.review_id, "second-object", "third-object"])
        original = json.loads(approval.read_bytes())
        now = dt.datetime.now(dt.timezone.utc)
        inputs = []
        successors = []
        for index, review_id in enumerate(original["review_ids"][:2]):
            decision = self.project / ("continue-%d.md" % index)
            decision.write_text("Fixture approval %d" % index, encoding="utf-8")
            successor = self.project / ("continue-%d.json" % index)
            successor.write_text(json.dumps(dict(original,
                deadline=(now + dt.timedelta(hours=2)).isoformat(),
                approval_source={"path": str(decision), "sha256": hashlib.sha256(decision.read_bytes()).hexdigest()},
                continuation={"effective_at": now.isoformat(),
                              "previous": {"path": str(approval), "sha256": hashlib.sha256(approval.read_bytes()).hexdigest()}}
            )), encoding="utf-8")
            self.update_manifest(extra=[*self.approval_files, successor, decision])
            manifest = self.directory / ("continue-%d.inputs.json" % index)
            manifest.write_text(json.dumps(dict(json.loads(self.manifest.read_bytes()), review_id=review_id)),
                                encoding="utf-8")
            inputs.append(manifest)
            successors.append(successor)

        def send(index):
            return subprocess.run([
                sys.executable, "-B", str(closure.SCRIPT), "--pack", str(self.pack("claim-%d.md" % index)),
                "--point", "1", "--inputs", str(inputs[index]), "--port", str(self.server.server_port),
                "--no-stream", "--task-approval", str(successors[index]), "--timeout", "5",
            ], capture_output=True, text=True, encoding="utf-8", timeout=20)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            runs = list(executor.map(send, range(2)))
        self.assertEqual(sorted(run.returncode for run in runs), [0, 2], [r.stdout for r in runs])
        self.update_manifest(extra=self.approval_files)
        self.manifest.write_text(json.dumps(dict(json.loads(self.manifest.read_bytes()), review_id="third-object")),
                                 encoding="utf-8")
        run, refused = self.invoke(self.pack("stale.md"), extra=("--task-approval", str(approval), "--timeout", "5"))
        self.assertEqual(run.returncode, 2, run.stdout)
        self.assertRegex(refused["error"], "stale or conflicts|without a bound continuation")
        self.assertEqual(len(closure.Proxy.requests), 1)

    def test_task_unknown_send_never_retries_on_another_package(self):
        approval = self.approval()
        task = json.loads(approval.read_text(encoding="utf-8"))
        del task["max_requests"], task["reserved_requests"]
        approval.write_text(json.dumps(task), encoding="utf-8")
        self.update_manifest(extra=self.approval_files)
        options = ("--task-approval", str(approval), "--timeout", "5")
        closure.Proxy.response_status = "incomplete"
        run, first = self.invoke(self.pack(), extra=options)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        run, _ = self.invoke(self.pack("another.md", "Different envelope."), extra=options)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(len(closure.Proxy.requests), 1)

    def test_task_counts_legacy_explicit_retry_as_two_requests(self):
        approval = self.approval(max_requests=2)
        self.update_manifest(extra=self.approval_files)
        self.adverse()
        pack = self.pack()
        run, first = self.invoke(pack)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        # 历史同一意图下有一次截断和一次有效回执，不能因新 CLI 停用重试而少计。
        sys.path.insert(0, str(closure.ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(closure.ROOT / "scripts"))
        import audit_dispatch as audit
        receipt = json.loads(Path(first["receipt"]).read_bytes())
        binding = receipt["binding"]
        scope = audit.review_ledger.validate_scope(str(pack), binding)
        attempt = audit.save_failed_attempt(str(pack), binding, {
            "intent_id": receipt["intent_id"], "guard_id": receipt["guard_id"], "cycle": 1,
            "failure_kind": "response_truncated", "stage": "upstream"}, 12000)
        audit.review_ledger.append_entries(None, [audit.review_ledger.attempt_entry(
            scope, binding, attempt, "response_truncated", 1)])
        self.assertEqual(len(closure.Proxy.requests), 1)
        self.progress(1)
        self.adverse(previous=True)
        run, stopped = self.invoke(self.pack("third-request.md"), first["receipt"],
                                   extra=("--task-approval", str(approval), "--timeout", "5"))
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertIn("budget exhausted", stopped["error"])
        self.assertEqual(len(closure.Proxy.requests), 1)

    def test_task_format_recovered_original_survives_three_continuations(self):
        self.adverse()
        value = closure.Proxy.response
        value["findings"][0].update(domain="implementation", repair={
            "status": "patch_proposed", "reason": "Sufficient source.",
            "patch": "fixture patch", "test_case": {"input": "fixture", "expected": "reject"},
            "targets": [{"path": "protocol.md", "sha256": "a" * 64}],
        })
        _, first = self.invoke(self.pack())
        path = self.directory / "first.md.review.json"
        original = json.loads(path.read_text(encoding="utf-8"))
        original.pop("terminal_response", None)
        original.update(round=0, review_counted=False, report=None,
                        error="裁决合同未通过: repair补丁缺少patch/test_case")
        original["binding"]["rules_sha256"] = "8ae413ca0983351c65206f03c1c7b46e3b4db5b873132ca54ac14886016f62ac"
        path.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
        self.register_fixture_as_historical()
        original_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        approval = self.approval(max_requests=6)
        options = ("--task-approval", str(approval), "--timeout", "5")
        previous = first["receipt"]
        for index in (1, 2, 3):
            self.progress(index)
            self.adverse(previous=True)
            recovery = ("--recover-previous-format",) if index == 1 else ()
            run, current = self.invoke(self.pack("recovered-%d.md" % index), previous, extra=options + recovery)
            self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
            self.assertEqual(current["round"], index + 1)
            previous = current["receipt"]
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), original_hash)
