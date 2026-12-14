import hashlib
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/medical_figure.py"
SVG = {"s": "http://www.w3.org/2000/svg"}


@pytest.fixture
def agreement(tmp_path):
    table = tmp_path / "private-input.csv"
    table.write_bytes(b"x,y\n2,0.4\n4,0.6\n")
    return {
        "version": 1,
        "panels": [{
            "kind": "bland-altman",
            "axes": {"x": "Pair mean", "y": "Difference", "x_unit": "mV", "y_unit": "mV"},
            "source": {
                "table": table.name, "id": "analysis/paired-table",
                "sha256": hashlib.sha256(table.read_bytes()).hexdigest(),
                "result_id": "agreement-01", "command": "python analysis.py --result agreement-01",
                "classification": "restricted",
            },
            "analysis": {
                "population": "All eligible device comparisons", "denominator": "2 matched visits",
                "exclusions": "none", "interval": {"status": "not_shown"},
                "pair_unit": "visit", "pairing_rule": "Matched visit and acquisition window",
                "difference": "candidate minus reference", "design": "repeated",
                "cluster_unit": "participant", "method": "Prespecified mixed effects agreement",
                "limits_source": "agreement-01:limits", "bias": 0.3, "lower": -1.2, "upper": 1.8,
            },
        }],
    }


def run(tmp_path, spec, *options):
    source = tmp_path / "figure_spec.json"
    source.write_text(json.dumps(spec), encoding="utf-8")
    output = tmp_path / "bundle"
    result = subprocess.run([sys.executable, str(SCRIPT), str(source), str(output), *options],
                            capture_output=True, text=True)
    return result, output


def test_agreement_publishes_bound_limits_without_copying_input(tmp_path, agreement):
    pytest.importorskip("matplotlib")
    result, output = run(tmp_path, agreement)
    assert result.returncode == 0, result.stderr
    assert sorted(item.name for item in output.iterdir()) == ["figure.pdf", "figure.svg", "sources.json"]
    svg = ET.parse(output / "figure.svg")
    texts = {node.text for node in svg.findall(".//s:text", SVG)}
    assert {"Bias 0.3", "Lower LoA -1.2", "Upper LoA 1.8"} <= texts
    manifest = json.loads((output / "sources.json").read_text(encoding="utf-8"))
    assert manifest["distribution"] == "controlled"
    assert "analysis/paired-table" in str(manifest)
    assert "private-input.csv" not in str(manifest)
    assert str(tmp_path) not in str(manifest)
    assert (output / "figure.pdf").read_bytes().startswith(b"%PDF")


@pytest.mark.parametrize(("missing", "expected"), [
    ("cluster_unit", "cluster_unit"), ("method", "method"), ("limits_source", "limits_source"),
])
def test_missing_repeated_measure_contract_rejects_before_export(tmp_path, agreement, missing, expected):
    del agreement["panels"][0]["analysis"][missing]
    result, output = run(tmp_path, agreement)
    assert result.returncode == 2
    assert expected in result.stderr
    assert not output.exists()


def test_changed_source_rejected_before_export(tmp_path, agreement):
    (tmp_path / "private-input.csv").write_bytes(b"x,y\n2,0.8\n")
    result, output = run(tmp_path, agreement)
    assert result.returncode == 2
    assert "source.sha256" in result.stderr
    assert not output.exists()


def test_restricted_point_geometry_cannot_be_shared(tmp_path, agreement):
    result, output = run(tmp_path, agreement, "--share", "--include-tables")
    assert result.returncode == 2
    assert "restricted" in result.stderr
    assert not output.exists()


def test_unified_check_verifies_medical_bundle_hashes(tmp_path, agreement):
    pytest.importorskip("matplotlib")
    result, output = run(tmp_path, agreement)
    assert result.returncode == 0, result.stderr
    command = [sys.executable, str(SCRIPT.with_name("figure.py")), "check", str(output), "--json"]
    checked = subprocess.run(command, capture_output=True, text=True)
    assert checked.returncode == 0, checked.stderr
    assert json.loads(checked.stdout)["renderer"] == "medical_figure"
    (output / "figure.svg").write_bytes((output / "figure.svg").read_bytes() + b"\n")
    checked = subprocess.run(command, capture_output=True, text=True)
    assert checked.returncode == 2
    assert "changed figure.svg" in checked.stdout


def test_unified_medical_preview_is_local_and_keeps_export_guards(tmp_path, agreement):
    pytest.importorskip("matplotlib")
    spec = tmp_path / "agreement.json"
    spec.write_text(json.dumps(agreement), encoding="utf-8")
    command = [sys.executable, str(SCRIPT.with_name("figure.py"))]
    preview = tmp_path / "preview"
    run = subprocess.run([*command, "preview", str(spec), str(preview)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert {path.name for path in preview.iterdir()} == {"preview.png"}
    assert (preview / "preview.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    output = tmp_path / "bundle"
    for flag, reason in (("--share", "restricted"), ("--include-tables", "restricted"), ("--pptx", "--pptx")):
        run = subprocess.run([*command, "render", str(spec), str(output), flag], capture_output=True, text=True)
        assert run.returncode == 2
        assert reason in run.stderr
        assert not output.exists()
    run = subprocess.run([*command, "render", str(spec), str(output)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert {path.name for path in output.iterdir()} == {"figure.pdf", "figure.svg", "sources.json"}


def test_explicit_approved_table_is_opt_in(tmp_path, agreement):
    pytest.importorskip("matplotlib")
    agreement["panels"][0]["source"].update(classification="deidentified", approval="share-001")
    result, output = run(tmp_path, agreement, "--share", "--include-tables")
    assert result.returncode == 0, result.stderr
    assert (output / "panel-1.csv").read_bytes() == (tmp_path / "private-input.csv").read_bytes()
    assert "private-input.csv" not in (output / "sources.json").read_text(encoding="utf-8")
    command = [sys.executable, str(SCRIPT.with_name('figure.py')), 'check', str(output), '--json']
    assert subprocess.run(command, capture_output=True).returncode == 0
    manifest = json.loads((output / 'sources.json').read_bytes())
    manifest['outputs']['panel-9.csv'] = manifest['outputs']['panel-1.csv']
    (output / 'sources.json').write_text(json.dumps(manifest), encoding='utf-8')
    checked = subprocess.run(command, capture_output=True, text=True)
    assert checked.returncode == 2 and 'sources.json.outputs' in checked.stderr


@pytest.mark.parametrize("kind", ["roc", "pr", "calibration", "confusion"])
def test_ai_operating_points_validate_threshold_provenance(tmp_path, agreement, kind):
    panel = agreement["panels"][0]
    panel["kind"] = kind
    panel["analysis"].update(
        test_set="external-v1", observation_unit="participant", positive_class="Positive",
        prevalence=0.2, prevalence_denominator=20, averaging="binary",
        threshold={"status": "shown", "value": 0.4, "rule": "Fixed on development"},
        binning="Analysis-defined fixed bins", labels=["Negative", "Positive"], normalization="count",
    )
    result, output = run(tmp_path, agreement)
    assert result.returncode == 2
    assert "threshold.source_dataset" in result.stderr
    assert not output.exists()


def replace_table(tmp_path, panel, data):
    table = tmp_path / panel["source"]["table"]
    table.write_bytes(data)
    panel["source"]["sha256"] = hashlib.sha256(data).hexdigest()


def test_sensor_interval_displays_precomputed_values(tmp_path, agreement):
    pytest.importorskip("matplotlib")
    panel = agreement["panels"][0]
    panel["kind"] = "sensor-drift"
    panel["analysis"].update(
        participant="participant cohort", device="paired sensors", time="elapsed days",
        time_basis="days after installation", calibration="post-calibration", grouping="protocol A/B",
        repeated_measure="per-device visits", aggregation="precomputed median",
        interval={"status": "shown", "level": 0.95, "method": "cluster bootstrap", "source": "sensor:interval"},
    )
    replace_table(tmp_path, panel, b"x,y,series,lower,upper\n1,0.5,Sensor A,0.1,0.9\n2,0.65,Sensor A,0.3,1.5\n")
    result, output = run(tmp_path, agreement)
    assert result.returncode == 0, result.stderr
    assert ET.parse(output / "figure.svg").find(".//s:g[@id='panel-1-interval-1']", SVG) is not None


def test_ai_curves_and_confusion_keep_supplied_analytical_values(tmp_path, agreement):
    from copy import deepcopy

    pytest.importorskip("matplotlib")
    base = agreement["panels"][0]
    base["analysis"].update(
        test_set="external-v1", observation_unit="participant", positive_class="Positive",
        prevalence=0.375, prevalence_denominator=40, averaging="binary",
        threshold={"status": "shown", "value": 0.42, "rule": "Fixed on development",
                   "source_dataset": "development-v2", "x": 0.21, "y": 0.81},
        binning="Equal-width bins set in analysis", labels=["Negative", "Positive"], normalization="count",
    )
    panels = []
    for kind in ("roc", "pr", "calibration", "confusion"):
        panel = deepcopy(base)
        panel.update(kind=kind, title=kind.upper())
        panel["source"]["table"] = f"{kind}.csv"
        data = b"x,y\n0.1,0.25\n0.9,0.8\n"
        if kind == "confusion":
            data = (b"actual,predicted,value\nNegative,Negative,22\nNegative,Positive,3\n"
                    b"Positive,Negative,2\nPositive,Positive,13\n")
        replace_table(tmp_path, panel, data)
        panels.append(panel)
    agreement["panels"] = panels
    result, output = run(tmp_path, agreement)
    assert result.returncode == 0, result.stderr
    svg = ET.parse(output / "figure.svg")
    labels = [node.text for node in svg.findall(".//s:text", SVG)]
    assert {"Prevalence 37.5%", "Threshold 0.42", "22", "13"} <= set(labels)
    assert svg.find(".//s:g[@id='panel-3-threshold']", SVG) is not None
    assert svg.find(".//s:g[@id='panel-4-cell-2-2']", SVG) is not None


def test_share_rejects_private_date_exposed_by_label(tmp_path, agreement):
    panel = agreement["panels"][0]
    panel["source"].update(classification="deidentified", approval="share-001")
    panel["axes"]["x"] = "Baseline 2026-04-12"
    result, output = run(tmp_path, agreement, "--share")
    assert result.returncode == 2
    assert "absolute dates" in result.stderr
    assert not output.exists()
