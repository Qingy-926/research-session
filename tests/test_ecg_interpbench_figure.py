import hashlib
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1] / "skills" / "research-session"
sys.path.insert(0, str(SKILL / "scripts"))
import ecg_interpbench_figure as figure


@pytest.mark.parametrize(("name", "blob"), [
    ("LICENSE", "7eebfb5420131563d01d312a5b035c52aef9dc04"),
    ("scripts/make_multiscale_sae_figures.py", "7756c6a842dde142eec8b408d949f65f0cf69df0"),
    ("scripts/paper_figure_style.py", "712301ea0b293237af57eaf887161665f16515da"),
    ("configs/concepts.csv", "521cab9437648cfea4d154a70c7fe50ed60c9657"),
])
def test_bundled_upstream_bytes_match_pinned_git_blobs(name, blob):
    contents = (figure.UPSTREAM / name).read_bytes()
    assert hashlib.sha1(f"blob {len(contents)}\0".encode() + contents).hexdigest() == blob


def test_input_hash_and_sharing_approval_are_required(tmp_path):
    table = tmp_path / "surface.csv"
    table.write_bytes(b"aggregate")
    source = {
        "table": table.name,
        "result_id": "audit-01",
        "approval": "fixture-approval",
        "classification": "aggregate",
        "command": "python analyze.py",
        "sha256": figure.sha256(table.read_bytes()),
    }
    sources = {"surface": source}
    assert figure.load_source(sources, "surface", tmp_path)[0] == b"aggregate"
    with pytest.raises(ValueError, match="approved aggregate"):
        figure.load_source({"surface": {**source, "classification": "restricted"}}, "surface", tmp_path)
    with pytest.raises(ValueError, match="approval"):
        figure.load_source({"surface": {**source, "approval": None}}, "surface", tmp_path)
    table.write_bytes(b"changed")
    with pytest.raises(ValueError, match="referenced table changed"):
        figure.load_source(sources, "surface", tmp_path)


def test_table_rejects_extra_patient_column_and_implicit_index():
    pd = pytest.importorskip("pandas")
    header = b"model,metric,observed_common_scale_auc,ci_low,ci_high"
    with pytest.raises(ValueError, match="populated columns"):
        figure.read_table(pd, header + b",patient_id\nECG-FM,semantic_alignment,0.5,0.4,0.6,id\n",
                          "model_profiles")
    with pytest.raises(ValueError, match="populated columns"):
        figure.read_table(pd, header + b"\nid,ECG-FM,semantic_alignment,0.5,0.4,0.6\n",
                          "model_profiles")
