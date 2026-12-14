"""Behavior regressions for bounded research reviews; no external model calls."""

from __future__ import annotations

import contextlib
import hashlib
import http.server
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from typing import Any, ClassVar, cast
from unittest import mock

from research_session.review.reader import legacy_receipt

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "audit_dispatch.py"


def report(decision="通过", blocker=False) -> dict[str, Any]:
    findings = []
    if blocker:
        findings.append({
            "id": "B1", "kind": "blocking", "location": "protocol.md:2",
            "evidence": "代码仿真: fixture.json::threshold = null",
            "impact": "The current gate is undefined.",
            "change": "Set the preregistered threshold before results exist.",
            "acceptance": "The threshold is explicit and its fixture passes.",
        })
    return {
        "decision": decision, "summary": "Review of the supplied evidence only.",
        "checklist": [{"item": i, "status": "通过", "reason": ""} for i in range(1, 8)],
        "findings": findings, "closed_findings": [],
    }


class Proxy(http.server.BaseHTTPRequestHandler):
    requests = []
    response: Any = report()
    callbacks: ClassVar[dict[str, Callable[[], Any]]] = {}
    response_status = "completed"
    incomplete_remaining = 0

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.requests.append(payload)
        callback = type(self).callbacks.get("on_request")
        if callback is not None:
            callback()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if type(self).incomplete_remaining > 0:
            type(self).incomplete_remaining -= 1
            self.wfile.write(json.dumps({"id": "resp_cut", "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"}}).encode("utf-8"))
            return
        text = self.response if isinstance(self.response, str) else json.dumps(self.response, ensure_ascii=False)
        self.wfile.write(json.dumps({"status": self.response_status, "output_text": text}).encode("utf-8"))


class ReviewClosureTest(unittest.TestCase):
    _shared_server: ClassVar[http.server.HTTPServer | None] = None
    _server_thread: ClassVar[threading.Thread | None] = None

    def __init__(self, methodName="runTest"):
        super().__init__(methodName)
        self.directory = pathlib.Path()
        self.source = pathlib.Path()
        self.manifest = pathlib.Path()

    @property
    def server(self) -> http.server.HTTPServer:
        server = type(self)._shared_server
        if server is None:
            raise RuntimeError("Review test server has not started")
        return server

    @classmethod
    def setUpClass(cls):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        cls._shared_server = server
        cls._server_thread = thread
        thread.start()

    @classmethod
    def tearDownClass(cls):
        server, thread = cls._shared_server, cls._server_thread
        if server is None or thread is None:
            raise RuntimeError("Review test server was not started")
        server.shutdown()
        server.server_close()
        thread.join()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = pathlib.Path(temp.name) / "project-991-fixture"
        self.directory = self.project / "01-资料" / "reviews"
        self.directory.mkdir(parents=True)
        self.review_id = "fixture-protocol-point-1"
        self.source = self.directory / "protocol.md"
        self.source.write_text("threshold = null\n", encoding="utf-8")
        self.manifest = self.directory / "inputs.json"
        self.update_manifest()
        old_ledger = os.environ.get("RESEARCH_SESSION_LEDGER_DIR")
        os.environ["RESEARCH_SESSION_LEDGER_DIR"] = str(pathlib.Path(temp.name) / "ledger")
        self.addCleanup(self._restore_ledger_env, old_ledger)
        old_model = os.environ.get("RESEARCH_SESSION_MODEL")
        os.environ["RESEARCH_SESSION_MODEL"] = "fixture-review-model"
        self.addCleanup(self._restore_model_env, old_model)
        Proxy.requests.clear()
        Proxy.response = report()
        Proxy.callbacks.clear()
        Proxy.response_status = "completed"
        Proxy.incomplete_remaining = 0

    @staticmethod
    def _restore_ledger_env(old: str | None) -> None:
        if old is None:
            os.environ.pop("RESEARCH_SESSION_LEDGER_DIR", None)
        else:
            os.environ["RESEARCH_SESSION_LEDGER_DIR"] = old

    @staticmethod
    def _restore_model_env(old: str | None) -> None:
        if old is None:
            os.environ.pop("RESEARCH_SESSION_MODEL", None)
        else:
            os.environ["RESEARCH_SESSION_MODEL"] = old

    def update_manifest(self, extra=(), review_id=None):
        files = [self.source, *[pathlib.Path(p) for p in extra]]
        self.manifest.write_text(json.dumps({
            "review_id": review_id or self.review_id,
            "files": [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in files],
        }), encoding="utf-8")

    def remediation(self, threshold, *, finding_id="B1", kind=None, source=None, manifest=None):
        source = self.source if source is None else source
        manifest = self.manifest if manifest is None else manifest
        expected = f"threshold = {threshold}"
        source.write_text(expected + "\n", encoding="utf-8")
        self.verification_serial = getattr(self, "verification_serial", 0) + 1
        verification = source.parent / f"verification-{self.verification_serial}.json"
        result = subprocess.run([
            sys.executable, "-B", "-m", "research_session", "review", "evidence",
            "--verify", str(verification), "--input", str(source), "--cwd", str(source.parent),
            "--", sys.executable, "-c",
            "from pathlib import Path; import sys; "
            "assert Path(sys.argv[1]).read_text().strip() == sys.argv[2]",
            str(source), expected,
        ], capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        log = pathlib.Path(json.loads(result.stdout)["log"])
        progress = {"finding_id": finding_id, "path": str(source), "verification": str(verification)}
        if kind is not None:
            progress["kind"] = kind
        manifest.write_text(json.dumps({
            "review_id": self.review_id,
            "files": [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                      for p in (source, verification, log)],
            "verifications": [str(verification)],
            "remediation_progress": [progress],
        }), encoding="utf-8")

    def register_fixture_as_historical(self):
        # Tests construct historical receipts by editing a synthetic receipt. Register
        # that final fixture into a fresh ledger, just as a first backfill would.
        ledger = pathlib.Path(os.environ["RESEARCH_SESSION_LEDGER_DIR"]) / "ledger.jsonl"
        ledger.rename(ledger.with_suffix(".fixture-history"))
        run = subprocess.run([sys.executable, "-B", "-m", "research_session", "review", "dispatch", "--ledger-backfill", str(self.project)],
                             capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def pack(self, name="first.md", text="Current protocol and evidence: threshold is explicit."):
        path = self.directory / name
        path.write_text(text, encoding="utf-8")
        return path

    def invoke(self, pack, previous=None, inputs=True, extra=()):
        command = [sys.executable, "-B", "-m", "research_session", "review", "dispatch", "--pack", str(pack), "--point", "1",
                   "--port", str(self.server.server_port), "--no-stream"]
        if inputs:
            command.extend(["--inputs", str(self.manifest)])
        if previous:
            command.extend(["--previous", str(previous)])
        command.extend(extra)
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=15)
        payload = json.loads(result.stdout) if result.stdout.strip().startswith("{") else {}
        return result, payload

    def test_legacy_conditional_approval_never_returns_success(self):
        Proxy.response = "总体裁决：修改后放行"
        run, data = self.invoke(self.pack(), inputs=False)
        self.assertNotEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertFalse(data.get("gate_passed", True))

    def test_pending_is_completed_but_not_passed(self):
        Proxy.response = report("待整改", blocker=True)
        pack = self.pack()
        original = pack.read_bytes()
        run, data = self.invoke(pack)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertTrue(data["review_completed"])
        self.assertFalse(data["gate_passed"])
        self.assertFalse(data["ok"])
        self.assertEqual(data["disposition"], "task_revise")
        self.assertTrue(pack.read_bytes().startswith(original))
        self.assertTrue(pathlib.Path(data["receipt"]).is_file())

    def test_crash_after_request_allows_a_fresh_attempt(self):
        entered = threading.Event()
        release = threading.Event()
        Proxy.callbacks["on_request"] = lambda: (entered.set(), release.wait(8))
        first = subprocess.Popen(
            [sys.executable, "-B", "-m", "research_session", "review", "dispatch", "--pack", str(self.pack("crash.md")),
             "--point", "1", "--port", str(self.server.server_port), "--no-stream",
             "--inputs", str(self.manifest)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.assertTrue(entered.wait(5))
            first.kill()
            first.communicate(timeout=5)
            Proxy.callbacks.pop("on_request", None)
            run, data = self.invoke(self.pack("after-crash.md"))
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertTrue(data["gate_passed"])
            self.assertEqual(len(Proxy.requests), 2)
        finally:
            release.set()
            if first.poll() is None:
                first.kill()
                first.communicate(timeout=5)

    def test_unknown_transport_result_is_not_automatically_retried(self):
        def disconnect():
            raise ConnectionResetError("fixture disconnect after request received")

        Proxy.callbacks["on_request"] = disconnect
        run, data = self.invoke(self.pack("disconnect.md"))
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertFalse(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 1)

    def test_moved_receipt_cannot_restart_review(self):
        Proxy.response = report("待整改", blocker=True)
        first, data = self.invoke(self.pack("first.md"))
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        receipt = pathlib.Path(data["receipt"])
        moved = self.project / "02-执行" / "old-location" / receipt.name
        moved.parent.mkdir(parents=True)
        receipt.rename(moved)
        second, result = self.invoke(self.pack("second.md", "Changed evidence"))
        self.assertEqual(second.returncode, 2, second.stdout + second.stderr)
        self.assertEqual(result["stage"], "review_history")
        self.assertEqual(len(Proxy.requests), 1)

    def test_copied_project_with_same_number_cannot_start_second_first_review(self):
        first, _ = self.invoke(self.pack("first.md"))
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        copy_project = self.project.parent / "project-991-copy"
        copy_reviews = copy_project / "01-资料" / "reviews"
        copy_reviews.mkdir(parents=True)
        copy_source = copy_project / "protocol.md"
        copy_source.write_text("Copied research data.", encoding="utf-8")
        copy_manifest = copy_project / "inputs.json"
        copy_manifest.write_text(json.dumps({
            "review_id": self.review_id,
            "files": [{"path": str(copy_source),
                       "sha256": hashlib.sha256(copy_source.read_bytes()).hexdigest()}],
        }), encoding="utf-8")
        self.source = copy_source
        self.manifest = copy_manifest
        copy_pack = copy_reviews / "copy.md"
        copy_pack.write_text("Copied project review.", encoding="utf-8")
        run, result = self.invoke(copy_pack)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertEqual(result["stage"], "review_history")
        self.assertEqual(len(Proxy.requests), 1)

    def test_same_number_in_another_category_is_not_blocked(self):
        first, _ = self.invoke(self.pack("first.md"))
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        other_project = self.project.parent / "其他" / "project-991"
        other_reviews = other_project / "01-资料" / "reviews"
        other_reviews.mkdir(parents=True)
        other_source = other_project / "protocol.md"
        other_source.write_text("Independent project data.", encoding="utf-8")
        other_manifest = other_project / "inputs.json"
        other_manifest.write_text(json.dumps({
            "review_id": self.review_id,
            "files": [{"path": str(other_source),
                       "sha256": hashlib.sha256(other_source.read_bytes()).hexdigest()}],
        }), encoding="utf-8")
        self.source = other_source
        self.manifest = other_manifest
        other_pack = other_reviews / "pack.md"
        other_pack.write_text("Independent project review.", encoding="utf-8")
        run, result = self.invoke(other_pack)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue(result["gate_passed"])
        self.assertEqual(len(Proxy.requests), 2)

    def test_backup_pack_cannot_send(self):
        backup = self.project / "02-执行" / "备份" / "batch" / "01-资料" / "reviews"
        backup.mkdir(parents=True)
        pack = backup / "pack.md"
        pack.write_text("Backup package.", encoding="utf-8")
        run, data = self.invoke(pack)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertEqual(data["stage"], "review_scope")
        self.assertEqual(len(Proxy.requests), 0)

    def test_nonnumbered_project_with_root_marker_can_review(self):
        with tempfile.TemporaryDirectory() as td:
            project = pathlib.Path(td) / "research-project"
            reviews = project / "01-资料" / "reviews"
            reviews.mkdir(parents=True)
            project.joinpath("AGENTS.md").write_text("Project marker.", encoding="utf-8")
            source = project / "protocol.md"
            source.write_text("Research data.", encoding="utf-8")
            manifest = project / "inputs.json"
            manifest.write_text(json.dumps({
                "review_id": "marker-project-fixture",
                "files": [{"path": str(source),
                           "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}],
            }), encoding="utf-8")
            pack = reviews / "pack.md"
            pack.write_text("Review fixture.", encoding="utf-8")
            run = subprocess.run(
                [sys.executable, "-B", "-m", "research_session", "review", "dispatch", "--pack", str(pack), "--point", "1",
                 "--port", str(self.server.server_port), "--no-stream", "--inputs", str(manifest),
                 "--ledger-dir", os.environ["RESEARCH_SESSION_LEDGER_DIR"]],
                capture_output=True, text=True, encoding="utf-8", timeout=15)
            data = json.loads(run.stdout)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertTrue(data["gate_passed"])
            self.assertEqual(len(Proxy.requests), 1)

    def test_unnumbered_backup_with_copied_project_marker_cannot_send(self):
        with tempfile.TemporaryDirectory() as td:
            project = pathlib.Path(td) / "research-project"
            (project / "01-资料" / "reviews").mkdir(parents=True)
            project.joinpath("AGENTS.md").write_text("Project marker.", encoding="utf-8")
            backup = project / "02-执行" / "备份" / "snapshot"
            copied_reviews = backup / "01-资料" / "reviews"
            copied_reviews.mkdir(parents=True)
            backup.joinpath("AGENTS.md").write_text("Copied marker.", encoding="utf-8")
            source = backup / "protocol.md"
            source.write_text("Copied data.", encoding="utf-8")
            manifest = backup / "inputs.json"
            manifest.write_text(json.dumps({
                "review_id": "marker-backup-fixture",
                "files": [{"path": str(source),
                           "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}],
            }), encoding="utf-8")
            pack = copied_reviews / "pack.md"
            pack.write_text("Copied review.", encoding="utf-8")
            run = subprocess.run(
                [sys.executable, "-B", "-m", "research_session", "review", "dispatch", "--pack", str(pack), "--point", "1",
                 "--port", str(self.server.server_port), "--no-stream", "--inputs", str(manifest),
                 "--ledger-dir", os.environ["RESEARCH_SESSION_LEDGER_DIR"]],
                capture_output=True, text=True, encoding="utf-8", timeout=15)
            data = json.loads(run.stdout)
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertEqual(data["stage"], "review_scope")
            self.assertEqual(len(Proxy.requests), 0)

    def test_previous_receipt_in_another_directory_is_rejected(self):
        Proxy.response = report("待整改", blocker=True)
        first, baseline = self.invoke(self.pack("baseline.md"))
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        other = self.directory / "another-directory"
        other.mkdir()
        pack = other / "revision.md"
        pack.write_text("Revised evidence.", encoding="utf-8")
        second, data = self.invoke(pack, baseline["receipt"])
        self.assertEqual(second.returncode, 2, second.stdout + second.stderr)
        self.assertFalse(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 1)

    def test_invalid_remediation_can_retry_from_original_baseline(self):
        Proxy.response = report("待整改", blocker=True)
        first, baseline = self.invoke(self.pack("baseline.md"))
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        self.remediation("0.1")
        Proxy.response = "invalid structured response"
        failed, data = self.invoke(self.pack("invalid-repair.md", "Attempted repair."), baseline["receipt"])
        self.assertEqual(failed.returncode, 2, failed.stdout + failed.stderr)
        self.assertEqual(data["failure_kind"], "format_failure")
        self.assertNotIn("receipt", data)
        Proxy.response = report()
        Proxy.response["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "fixture passes"}]
        again, result = self.invoke(self.pack("another-repair.md", "Another full package."), baseline["receipt"])
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertEqual(result["round"], 2)
        self.assertEqual(len(Proxy.requests), 3)

    def test_only_unambiguous_pass_returns_zero(self):
        run, data = self.invoke(self.pack())
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue(data["gate_passed"])
        self.assertEqual(data["decision"], "通过")

    def test_fresh_official_template_placeholder_is_not_an_old_review(self):
        pack = self.pack(text="# Review\n\n## 5. 复核结论（Codex 填写）\n待填写。\n")
        run, data = self.invoke(pack)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 1)

    def test_actual_appended_review_without_receipt_is_not_resubmitted(self):
        pack = self.pack(text="# Review\n\n## 5. 复核结论（fixture-review-model 于 2026-11-07 自动填写）\n旧意见。\n")
        run, data = self.invoke(pack)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertFalse(data["gate_passed"])
        self.assertEqual(Proxy.requests, [])

    def test_pass_with_blocker_is_incomplete_not_approved(self):
        Proxy.response = report("通过", blocker=True)
        run, data = self.invoke(self.pack())
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertFalse(data["gate_passed"])

    def test_explicit_noncompleted_response_status_never_approves(self):
        for status in ("cancelled", "in_progress", "queued"):
            with self.subTest(status=status):
                self.update_manifest(review_id="status-" + status)
                Proxy.response_status = status
                run, data = self.invoke(self.pack(status + ".md", "Protocol evidence for " + status))
                self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
                self.assertFalse(data["gate_passed"])
                self.assertEqual(data["upstream"]["response_status"], status)

    def test_failed_pack_write_does_not_publish_an_empty_receipt(self):

        pack = self.pack()
        original = pack.read_bytes()
        import research_session.audit_dispatch as module
        real_open = open

        def deny_pack_write(path, mode="r", *args, **kwargs):
            if mode == "r+b" and module.review_ledger.norm_path(path) == module.review_ledger.norm_path(pack):
                raise PermissionError("fixture transient write denial")
            return real_open(path, mode, *args, **kwargs)

        argv = [str(SCRIPT), "--pack", str(pack), "--point", "1", "--inputs", str(self.manifest),
                "--port", str(self.server.server_port), "--no-stream"]
        captured = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch("builtins.open", side_effect=deny_pack_write), contextlib.redirect_stdout(captured):
            with self.assertRaises(SystemExit) as exited:
                module.main()
        self.assertEqual(exited.exception.code, 2, captured.getvalue())
        self.assertEqual(pack.read_bytes(), original)
        self.assertFalse(pathlib.Path(str(pack) + ".review.json").exists())
        run, data = self.invoke(pack)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 1)
        receipt = pathlib.Path(data["receipt"])
        self.assertTrue(receipt.is_file())
        self.assertIsNotNone(json.loads(receipt.read_bytes())["report"])
        self.assertTrue(pack.read_bytes().startswith(original))

        run, data = self.invoke(pack, extra=["--finish-review"])
        self.assertEqual(run.returncode, 0, data)
        self.assertTrue(data["closeout_complete"])
        self.assertFalse(data["gate_passed"])

    def test_rejection_is_not_transport_failure(self):
        Proxy.response = report("不通过", blocker=True)
        run, data = self.invoke(self.pack())
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        self.assertTrue(data["review_completed"])
        self.assertEqual(data["decision"], "不通过")
        self.assertEqual(data["disposition"], "task_revise")

    def test_rejected_first_round_requires_verified_progress_before_resending(self):
        Proxy.response = report("不通过", blocker=True)
        first, data = self.invoke(self.pack("rejected.md"))
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        second, result = self.invoke(self.pack("rejected-remediation.md", "Changed evidence."),
                                     data["receipt"])
        self.assertEqual(second.returncode, 2, second.stdout + second.stderr)
        self.assertIn("实质变化", result["error"])
        self.assertFalse(result["gate_passed"])
        self.assertEqual(len(Proxy.requests), 1)
        self.remediation("0.1")
        Proxy.response = report()
        Proxy.response["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "fixture passes"}]
        second, result = self.invoke(self.pack("verified-remediation.md", "Verified correction."), data["receipt"])
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(result["round"], 2)
        self.assertEqual(len(Proxy.requests), 2)

    def test_missing_binding_does_not_send_a_request(self):
        run, data = self.invoke(self.pack(), inputs=False)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertFalse(data["gate_passed"])
        self.assertEqual(Proxy.requests, [])

    def test_unchanged_pack_reuses_receipt_without_another_request(self):
        pack = self.pack()
        first, first_data = self.invoke(pack)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        saved = pack.read_bytes()
        second, data = self.invoke(pack)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertTrue(data["reused"])
        self.assertEqual(data["receipt"], first_data["receipt"])
        self.assertEqual(pack.read_bytes(), saved)
        self.assertEqual(len(Proxy.requests), 1)

        self.source.write_text("threshold = 0.9\n", encoding="utf-8")
        self.update_manifest()
        run, changed = self.invoke(pack)
        self.assertEqual(run.returncode, 2, changed)
        self.assertFalse(changed["gate_passed"])
        self.assertEqual(len(Proxy.requests), 1)

    def test_cached_approval_rechecks_verification_freshness_even_if_bytes_are_unchanged(self):

        import research_session.review.evidence as evidence
        record = self.directory / "verification.json"
        evidence.run_verification(record, [sys.executable, "-c", "print('184 passed in 0.01s')"],
                                  [self.source], self.directory)
        files = [self.source, record, record.with_suffix(".log")]
        self.manifest.write_text(json.dumps({"review_id": "cached-verification-fixture",
            "files": [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in files],
            "verifications": [str(record)]}), encoding="utf-8")
        pack = self.pack(text="Full suite: 184 passed")
        first, _ = self.invoke(pack)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        future = time.time() + 60
        os.utime(self.source, (future, future))
        second, data = self.invoke(pack)
        self.assertEqual(second.returncode, 2, second.stdout + second.stderr)
        self.assertFalse(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 1)

    def test_renaming_a_pack_cannot_reset_the_review_cycle(self):
        Proxy.response = report("待整改", blocker=True)
        first, _ = self.invoke(self.pack())
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        self.source.write_text("threshold = 0.1\n", encoding="utf-8")
        self.update_manifest()
        second, data = self.invoke(self.pack("renamed.md", "Revised evidence without previous receipt."))
        self.assertNotEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertFalse(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 1)

    def test_truncated_stream_with_complete_json_text_is_not_approval(self):

        import research_session.audit_dispatch as module
        raw = 'event: response.output_text.delta\ndata: ' + json.dumps({
            "type": "response.output_text.delta", "delta": json.dumps(report(), ensure_ascii=False)
        }) + '\n\n'
        self.assertTrue(module.has_failed_response(raw))

    def test_incremental_review_must_close_every_old_blocker(self):
        Proxy.response = report("待整改", blocker=True)
        first, first_data = self.invoke(self.pack(text="ORIGINAL-LARGE-CONTENT"))
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        self.remediation("0.1")
        Proxy.response = report()
        second, data = self.invoke(self.pack("second.md", "Actual change and passing fixture."), first_data["receipt"])
        self.assertEqual(second.returncode, 2, second.stdout + second.stderr)
        self.assertFalse(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 2)

    def test_incremental_prompt_uses_findings_not_the_entire_old_pack(self):
        Proxy.response = report("待整改", blocker=True)
        first, first_data = self.invoke(self.pack(text="ORIGINAL-LARGE-CONTENT"))
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        self.remediation("0.1")
        Proxy.response = report()
        Proxy.response["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "protocol.md:1 and fixture.json::passed=true"}]
        second, data = self.invoke(self.pack("second.md", "Actual change and passing fixture."), first_data["receipt"])
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(data["round"], 2)
        self.assertIn("B1", Proxy.requests[-1]["input"])
        self.assertNotIn("ORIGINAL-LARGE-CONTENT", Proxy.requests[-1]["input"])

    def test_incremental_structured_evidence_survives_receipt_without_extra_round(self):
        Proxy.response = report("待整改", blocker=True)
        first, first_data = self.invoke(self.pack())
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        self.remediation("0.1")
        evidence = {"actual_evidence": "fixture passes", "path": "protocol.md"}
        Proxy.response = report()
        Proxy.response["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": evidence}]
        second, data = self.invoke(self.pack("second.md", "B1 corrected."), first_data["receipt"])
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        saved = json.loads(pathlib.Path(data["receipt"]).read_text(encoding="utf-8"))
        self.assertEqual(json.loads(saved["report"]["closed_findings"][0]["evidence"]), evidence)
        self.assertEqual(saved["round"], 2)
        third, out = self.invoke(self.pack("third.md"), data["receipt"])
        self.assertEqual(third.returncode, 2, third.stdout + third.stderr)
        self.assertIn("--version-review", out["error"])
        self.assertEqual(len(Proxy.requests), 2)

    def test_third_round_with_new_evidence_keeps_original_review_id(self):
        Proxy.response = report("待整改", blocker=True)
        _, first_data = self.invoke(self.pack())
        self.assertIn("receipt", first_data)
        self.remediation("0.1")
        Proxy.response["closed_findings"] = [{"id": "B1", "status": "未解决", "evidence": "fixture still fails"}]
        second, second_data = self.invoke(self.pack("second.md", "First attempted correction."), first_data["receipt"])
        self.assertEqual(second.returncode, 3, second.stdout + second.stderr)
        self.assertEqual(second_data["disposition"], "task_revise")
        self.remediation("0.2", kind="new_evidence")
        third, data = self.invoke(self.pack("third.md", "Another attempted correction."), second_data["receipt"])
        self.assertEqual(third.returncode, 3, third.stdout + third.stderr)
        self.assertEqual(data["round"], 3)
        self.assertEqual(data["binding"]["review_id"], self.review_id)
        self.assertEqual(data["disposition"], "task_revise")
        self.assertFalse(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 3)

    def unresolved_second_round(self):
        Proxy.response = report("待整改", blocker=True)
        first, first_data = self.invoke(self.pack())
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        self.remediation("0.1")
        Proxy.response = report("待整改", blocker=True)
        Proxy.response["closed_findings"] = [{"id": "B1", "status": "未解决", "evidence": "fixture still fails"}]
        second, second_data = self.invoke(self.pack("second.md", "First attempted correction."), first_data["receipt"])
        self.assertEqual(second.returncode, 3, second.stdout + second.stderr)
        self.assertEqual(second_data["disposition"], "task_revise")
        return pathlib.Path(second_data["receipt"])

    def decision_record(self, name, old_id, old_receipt, new_id):
        path = self.directory / name
        receipt_sha = hashlib.sha256(old_receipt.read_bytes()).hexdigest()
        path.write_text(
            "# 用户决定新周期\n\n"
            "用户原话：同意开启新周期，补充新证据后重审。\n"
            "决定时间：2026-11-14\n"
            "上一周期 review_id：%s\n"
            "上一周期最终回执 SHA256：%s\n"
            "新周期 review_id：%s\n"
            "未解决 blocking：B1\n"
            "变化原因：补充了新的阈值证据。\n"
            "不审范围：不重审已关闭项。\n"
            % (old_id, receipt_sha, new_id),
            encoding="utf-8",
        )
        return path

    def test_historical_derived_receipt_can_be_validated_locally(self):
        Proxy.response = report("待整改", blocker=True)
        pack = self.pack()
        run, first = self.invoke(pack)
        self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
        receipt = pathlib.Path(first["receipt"])
        historical = legacy_receipt(json.loads(receipt.read_bytes()))
        historical.pop("terminal_response", None)
        historical["context"].pop("review_policy", None)
        historical["binding"]["review_id"] += "__c2"
        historical["cycle"] = 2
        receipt.write_text(json.dumps(historical), encoding="utf-8")
        before = receipt.read_bytes()
        checked, data = self.invoke(pack, inputs=False, extra=["--validate-report", str(receipt)])
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertTrue(data["schema_validated"])
        self.assertEqual(data["report"]["findings"][0]["id"], "B1")
        self.assertEqual(receipt.read_bytes(), before)
        self.assertEqual(len(Proxy.requests), 1)

    def test_substantive_incomplete_reports_continue_with_verified_checklist_evidence(self):
        response = report("未完成")
        response["checklist"][0].update(status="存疑", reason="Missing original threshold evidence.")
        Proxy.response = response
        first, first_data = self.invoke(self.pack(text="Current evidence lacks a source field."))
        self.assertEqual(first.returncode, 2, first.stdout + first.stderr)
        self.assertTrue(first_data["review_counted"])
        self.remediation("0.1", finding_id="checklist:1")
        second, data = self.invoke(self.pack("second.md", "The requested source field remains unavailable."), first_data["receipt"])
        self.assertEqual(second.returncode, 2, second.stdout + second.stderr)
        self.assertEqual(data["round"], 2)
        self.assertTrue(data["review_counted"])
        self.assertEqual(data["disposition"], "task_revise")
        self.assertFalse(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 2)

    def test_unbound_source_snippet_stops_before_model_call(self):
        run, data = self.invoke(self.pack(text="Original source:\n```python\nx = {{1: 2}}\n```\n"))
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertEqual(data["stage"], "pack_lint")
        self.assertEqual(Proxy.requests, [])

    def test_truncation_default_stops_without_a_substantive_round(self):
        Proxy.incomplete_remaining = 3
        pack = self.pack()
        original = pack.read_bytes()
        run, data = self.invoke(pack)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertEqual(data["failure_kind"], "response_truncated")
        self.assertFalse(data["review_counted"])
        self.assertEqual(data["disposition"], "response_incomplete")
        self.assertEqual(len(Proxy.requests), 1)
        self.assertEqual(pack.read_bytes(), original)
        self.assertFalse(pathlib.Path(str(pack) + ".review.json").exists())
        self.assertEqual(list(self.directory.glob("*.attempt-*.json")), [])

    def test_truncation_sends_one_request_at_the_requested_cap(self):
        Proxy.incomplete_remaining = 4
        run, data = self.invoke(self.pack(), extra=["--max-output-tokens", "12000"])
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertEqual([r["max_output_tokens"] for r in Proxy.requests], [12000])
        self.assertFalse(data["review_counted"])
        self.assertEqual(list(self.directory.glob("*.attempt-*.json")), [])

    def test_dependency_drift_during_review_prevents_append_and_approval(self):
        pack = self.pack()
        original = pack.read_bytes()
        Proxy.callbacks["on_request"] = lambda: self.source.write_text("concurrent change\n", encoding="utf-8")
        run, data = self.invoke(pack)
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertFalse(data["gate_passed"])
        self.assertEqual(pack.read_bytes(), original)

    def test_invalid_report_leaves_no_receipt_and_can_retry_the_same_round(self):
        pack = self.pack()
        original = pack.read_bytes()
        Proxy.response = "not a JSON review"
        first, data = self.invoke(pack)
        self.assertEqual(first.returncode, 2, first.stdout + first.stderr)
        self.assertEqual(data["failure_kind"], "format_failure")
        self.assertFalse(data["review_counted"])
        self.assertFalse(pathlib.Path(str(pack) + ".review.json").exists())
        self.assertEqual(pack.read_bytes(), original)
        Proxy.response = report()
        second, result = self.invoke(pack)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(result["round"], 1)
        self.assertEqual(len(Proxy.requests), 2)

    def test_default_output_budget_is_larger_and_explicitly_overridable(self):
        first, _ = self.invoke(self.pack())
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertEqual(Proxy.requests[-1]["max_output_tokens"], 32768)
        self.source.write_text("different review object\n", encoding="utf-8")
        self.manifest.write_text(json.dumps({
            "review_id": "second-output-budget",
            "files": [{"path": str(self.source), "sha256": hashlib.sha256(self.source.read_bytes()).hexdigest()}],
        }), encoding="utf-8")
        second, _ = self.invoke(self.pack("other.md", "Independent protocol and evidence: window size is explicit."),
                                extra=["--max-output-tokens", "48000"])
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(Proxy.requests[-1]["max_output_tokens"], 48000)

    def test_structured_repair_test_is_preserved_in_valid_review(self):
        value = report("未完成", blocker=True)
        value["findings"][0].update(domain="implementation", repair={
            "status": "patch_proposed", "reason": "Source is sufficient.",
            "patch": "patch for fixture", "test_case": {"input": "fixture", "expected": "reject"},
            "targets": [{"path": "protocol.md", "sha256": "a" * 64}],
        })
        Proxy.response = value
        run, data = self.invoke(self.pack())
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        receipt = json.loads(pathlib.Path(data["receipt"]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["round"], 1)
        self.assertEqual(receipt["report"]["decision"], "未完成")
        self.assertEqual(json.loads(receipt["report"]["findings"][0]["repair"]["test_case"]),
                         {"input": "fixture", "expected": "reject"})
        self.assertFalse(data["gate_passed"])

    def test_real_architecture_baseline_receipt_preserves_lifecycle(self):
        def mapping(value: object) -> dict[str, object]:
            if not isinstance(value, dict):
                raise ValueError("Expected a JSON object from the migration fixture")
            return cast(dict[str, object], value)

        def receipt_path(data: dict[str, object]) -> pathlib.Path:
            path = data["receipt"]
            if not isinstance(path, str):
                raise ValueError("Missing migration receipt path")
            return pathlib.Path(path)

        def request_count() -> int:
            requests = cast(object, vars(Proxy)["requests"])
            if not isinstance(requests, list):
                raise ValueError("Invalid loopback request capture")
            return len(cast(list[object], requests))

        def invoke(script: pathlib.Path, pack: pathlib.Path, previous: pathlib.Path | None = None,
                   *, dry_run: bool = False) -> tuple[subprocess.CompletedProcess[str], dict[str, object]]:
            command = [sys.executable, "-B", str(script), "--pack", str(pack), "--point", "1",
                       "--port", str(self.server.server_port), "--no-stream", "--inputs", str(self.manifest)]
            if previous is not None:
                command.extend(["--previous", str(previous)])
            if dry_run:
                command.append("--dry-run")
            run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=15)
            return run, mapping(cast(object, json.loads(run.stdout)))

        old_root = os.environ.get("RESEARCH_ARCHITECTURE_OLD_ROOT")
        if not old_root:
            self.skipTest("Migration test requires the verified pre-refactor snapshot")
        old_script = pathlib.Path(old_root) / "scripts" / "audit_dispatch.py"
        Proxy.response = report("待整改", blocker=True)
        first_run, first = invoke(old_script, self.pack())
        self.assertEqual(first_run.returncode, 3, first_run.stdout + first_run.stderr)
        first_binding = mapping(first["binding"])
        self.assertEqual(first_binding["rules_sha256"],
            "32a00a6aaa344e5c10a5a31eec984f3386e3a226f4da27e0273fe7f860dbdd34")
        receipt = receipt_path(first)
        before = receipt.read_bytes()
        self.remediation("0.1")
        pack = self.pack("migration.md", "B1: actual correction and passing fixture.")
        preflight, current = invoke(SCRIPT, pack, receipt, dry_run=True)
        self.assertEqual(preflight.returncode, 0, preflight.stdout + preflight.stderr)
        contract = mapping(current["contract"])
        self.assertEqual(contract["active_blocker_ids"], ["B1"])
        self.assertFalse(current["gate_passed"])
        self.assertEqual(receipt.read_bytes(), before)
        self.assertEqual(request_count(), 1)
        response = report()
        response["closed_findings"] = [{"id": "B1", "status": "已解决", "evidence": "fixture passes"}]
        Proxy.response = response
        second_run, second = invoke(SCRIPT, pack, receipt)
        self.assertEqual(second_run.returncode, 0, second_run.stdout + second_run.stderr)
        saved = mapping(cast(object, json.loads(receipt_path(second).read_text(encoding="utf-8"))))
        self.assertEqual(saved["round"], 2)
        third_run, third = invoke(SCRIPT, self.pack("third.md"), receipt_path(second))
        self.assertEqual(third_run.returncode, 2, third_run.stdout + third_run.stderr)
        self.assertIn("--version-review", third["error"])
        self.assertEqual(receipt.read_bytes(), before)
        self.assertEqual(request_count(), 2)
        evidence = os.environ.get("RESEARCH_ARCHITECTURE_MIGRATION_EVIDENCE")
        if evidence:
            _ = pathlib.Path(evidence).write_text(json.dumps({
                "previous_rules_sha256": first_binding["rules_sha256"],
                "active_blocker_ids": contract["active_blocker_ids"],
                "preflight_gate_passed": current["gate_passed"],
                "original_receipt_unchanged": receipt.read_bytes() == before,
                "second_round": saved["round"], "third_stage": third["stage"],
                "model_requests": request_count(), "transport": "loopback fixture, not a real model",
            }, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_receipt_binding_must_match_saved_terminal_response(self):
        Proxy.response = report("待整改", blocker=True)
        _, first = self.invoke(self.pack())
        receipt = pathlib.Path(first["receipt"])
        old = json.loads(receipt.read_text(encoding="utf-8"))
        old["binding"]["rules_sha256"] = "f" * 64
        receipt.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        self.source.write_text("threshold = 0.1\n", encoding="utf-8")
        self.update_manifest()
        run, data = self.invoke(self.pack("second.md", "B1: correction and fixture result."), receipt, extra=["--dry-run"])
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertEqual(data["stage"], "binding")
        self.assertIn("terminal response", data["error"])
        self.assertEqual(len(Proxy.requests), 1)

    def test_dry_run_exports_active_ids_and_checks_contract_without_a_request(self):
        Proxy.response = report("待整改", blocker=True)
        _, first = self.invoke(self.pack())
        self.remediation("0.1")
        pack = self.pack("second.md", "B1: actual correction and fixture result.")
        run = subprocess.run([sys.executable, "-B", "-m", "research_session", "review", "dispatch", "--pack", str(pack), "--point", "1",
                              "--inputs", str(self.manifest), "--previous", first["receipt"], "--dry-run"],
                             capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        data = json.loads(run.stdout)
        self.assertEqual(data["contract"]["active_blocker_ids"], ["B1"])
        self.assertTrue(data["schema_validated"])
        self.assertFalse(data["gate_passed"])
        self.assertEqual(len(Proxy.requests), 1)

    def test_upstream_incomplete_reason_is_preserved(self):
        class IncompleteProxy(Proxy):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"id": "resp_fixture", "status": "incomplete",
                    "incomplete_details": {"reason": "max_output_tokens"}}).encode("utf-8"))

        server = http.server.HTTPServer(("127.0.0.1", 0), IncompleteProxy)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        old_server = type(self)._shared_server
        type(self)._shared_server = server
        try:
            run, data = self.invoke(self.pack())
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertEqual(data["upstream"]["reason"], "max_output_tokens")
            self.assertEqual(data["upstream"]["response_id"], "resp_fixture")
            self.assertFalse(data["gate_passed"])
        finally:
            type(self)._shared_server = old_server
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main(verbosity=2)
