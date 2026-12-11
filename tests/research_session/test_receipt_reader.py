"""Offline consumer contract: reading a receipt never grants execution."""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("reader_dispatch", ROOT / "scripts/audit_dispatch.py")
dispatch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dispatch)


class ReceiptReaderTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.path = self.directory / "receipt.json"
        self.report = dict(decision="通过", summary="Fixture only.",
                           checklist=[dict(item=i, status="通过", reason="") for i in range(1, 8)],
                           findings=[], closed_findings=[])
        self.receipt = dict(schema="research-session/review/v1", round=1, cycle=1,
                            review_counted=True, error=None, binding={}, report=self.report)

    def save(self):
        prefix = b"Frozen fixture package.\n"
        raw = json.dumps(self.report, ensure_ascii=False)
        self.receipt["raw_report"] = raw
        pack = self.directory / "pack.md"
        pack.write_bytes(prefix + raw.encode("utf-8"))
        self.receipt["pack"] = dict(path=str(pack), before_bytes=len(prefix),
                                    after_sha256=hashlib.sha256(pack.read_bytes()).hexdigest())
        self.receipt["binding"]["pack_sha256"] = hashlib.sha256(prefix).hexdigest()
        self.path.write_text(json.dumps(self.receipt), encoding="utf-8")

    def inspect(self):
        self.assertTrue(callable(getattr(dispatch, "inspect_receipt", None)),
                        "The dispatcher must expose the canonical read-only consumer API")
        return dispatch.inspect_receipt(self.path, 7)

    def test_native_pass_is_read_without_execution_permission_or_writes(self):
        self.save()
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        result = self.inspect()
        self.assertEqual(result["receipt"]["report"]["decision"], "通过")
        self.assertEqual(result["context"]["report_contract"], "research-session/response-contract/v1.2")
        self.assertNotIn("gate_passed", result)
        self.assertNotIn("approved", result)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})

    def test_unfinished_without_new_blockers_and_candidate_fields_is_legal_history(self):
        self.report["decision"] = "未完成"
        self.report["checklist"][0].update(status="存疑", reason="Original evidence is missing.")
        self.save()
        self.assertEqual(self.inspect()["receipt"]["report"]["decision"], "未完成")

    def test_report_cannot_disagree_with_frozen_raw_response(self):
        self.save()
        self.receipt["report"] = copy.deepcopy(self.report)
        self.receipt["report"]["summary"] = "Forged parsed report."
        self.path.write_text(json.dumps(self.receipt), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "raw|原文"):
            self.inspect()

    def save_legacy_repair_projection(self):
        self.report["decision"] = "待整改"
        self.report["findings"] = [dict(id="B1", kind="blocking", domain="implementation",
            location="fixture.py:publish", evidence="Value omitted.", impact="Cannot check total.",
            change="Keep the value.", acceptance="Total is present.", repair=dict(
                status="patch_proposed", reason="Partial proposal.", patch="fixture patch",
                targets=[dict(path="fixture.py", sha256="a" * 64)]))]
        self.save()
        self.receipt["report"] = copy.deepcopy(self.report)
        repair = dict(status="needs_context", reason="Partial proposal.", missing_fields=["test_case"])
        self.receipt["report"]["findings"][0]["repair"] = repair
        return repair

    def test_legacy_downgraded_repair_is_read_without_rewriting_the_receipt(self):
        repair = self.save_legacy_repair_projection()
        self.receipt["binding"]["rules_sha256"] = (
            "c570606d5b363b764ef2449ac8894ae134de099917b189d72b70e10c935c3f71")
        self.path.write_text(json.dumps(self.receipt), encoding="utf-8")
        before = self.path.read_bytes()
        result = self.inspect()
        self.assertEqual(result["receipt"]["report"]["findings"][0]["repair"], repair)
        self.assertEqual(result["diagnostics"][0]["code"], "history_only")
        self.assertEqual(self.path.read_bytes(), before)
        repair["reason"] = "Altered reason."
        self.path.write_text(json.dumps(self.receipt), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "raw_report"):
            self.inspect()

    def test_dropped_repair_fields_require_a_known_legacy_rules_binding(self):
        self.save_legacy_repair_projection()
        current = dispatch.rules_binding(dispatch.REFERENCE_MD)["rules_sha256"]
        for digest in (current, "f" * 64, None):
            with self.subTest(rules_sha256=digest):
                if digest is None:
                    self.receipt["binding"].pop("rules_sha256", None)
                else:
                    self.receipt["binding"]["rules_sha256"] = digest
                self.path.write_text(json.dumps(self.receipt), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "raw_report"):
                    self.inspect()

    def test_package_bytes_are_verified(self):
        self.save()
        Path(self.receipt["pack"]["path"]).write_bytes(b"Changed")
        with self.assertRaises(ValueError):
            self.inspect()

    def test_historical_closures_use_the_producer_normalization(self):
        self.report["closed_findings"] = [dict(id="OLD", status="已解决",
                                              evidence={"actual_evidence": "Frozen old evidence."})]
        self.save()
        saved = dispatch.parse_review(self.receipt["raw_report"], 7,
                                      previous={"report": {"findings": []}})
        self.receipt["report"] = saved
        self.path.write_text(json.dumps(self.receipt), encoding="utf-8")
        self.assertEqual(self.inspect()["receipt"]["report"], saved)

    def test_unknown_schema_or_contract_is_rejected(self):
        for field in ("schema", "context"):
            with self.subTest(field=field):
                self.save()
                original = copy.deepcopy(self.receipt)
                self.receipt[field] = ("research-session/review/v999" if field == "schema" else
                    dict(scope="formal", stage="initial", report_contract="unknown"))
                self.path.write_text(json.dumps(self.receipt), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.inspect()
                self.receipt = original

    def test_immediate_version_parent_hash_is_checked(self):
        parent = self.directory / "parent.json"
        parent.write_text("{}", encoding="utf-8")
        pin = dict(path=str(parent), sha256=hashlib.sha256(parent.read_bytes()).hexdigest(), revision=1)
        self.receipt.update(schema="research-session/review/v2", revision=2, version_parent=pin,
                            context=dict(scope="formal", stage="version_initial", revision=2,
                                         report_contract="research-session/response-contract/v1.2"))
        self.receipt["binding"]["version"] = dict(parent=pin)
        self.save()
        self.inspect()
        parent.write_text("Changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "parent"):
            self.inspect()

    def test_uncounted_pass_has_only_historical_meaning(self):
        self.receipt["review_counted"] = False
        self.save()
        self.assertEqual(self.inspect()["diagnostics"][0]["code"], "history_only")

    def test_isolated_reader_does_not_open_declared_scientific_inputs(self):
        missing = self.directory / "scientific-source-must-not-be-opened.json"
        self.receipt["binding"]["files"] = [dict(path=str(missing), sha256="f" * 64)]
        self.save()
        reader = ROOT / "scripts/review_receipt.py"
        code = ("import sys,pathlib; p=pathlib.Path(sys.argv[1]); "
                "ns={'__file__':str(p),'__name__':'isolated_reader'}; "
                "exec(compile(p.read_bytes(),str(p),'exec'),ns); "
                "r=ns['inspect_receipt'](sys.argv[2],7); "
                "assert r['receipt']['report']['decision']=='通过'; "
                "assert 'approved' not in r and 'gate_passed' not in r")
        result = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", code,
                                 str(reader), str(self.path)], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(missing.exists())


if __name__ == "__main__":
    unittest.main()
