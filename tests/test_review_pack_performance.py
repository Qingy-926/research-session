import importlib.util
import tracemalloc
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "skills/research-session/scripts/review_evidence.py"


def test_pack_lint_reads_each_marker_without_copying_the_entire_prefix():
    spec = importlib.util.spec_from_file_location("review_evidence_under_test", SCRIPT)
    evidence = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(evidence)
    example = b"<!-- research-example -->\r\n```python\r\n" + b"# evidence example\n" * 12 + b"```\r\n"
    pack = example * 1500

    tracemalloc.start()
    try:
        result = evidence.lint_pack(pack, {"files": []})
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert result["example_blocks"] == 1500
    assert peak < len(pack) * 4
