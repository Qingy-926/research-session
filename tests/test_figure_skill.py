import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from hashlib import sha256
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/figure.py"
EXAMPLES = ROOT / "references/templates/examples"
ECG_EXAMPLES = ROOT / "domains/ecg/examples"


def run(*arguments):
    return subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), *map(str, arguments)],
                          capture_output=True, encoding="utf-8", check=False)


def test_list_styles_and_templates():
    styles = run("list", "styles")
    assert styles.returncode == 0, styles.stderr
    for name in ("compact", "ieee", "journal-classic", "nature", "thesis", "slides"):
        assert name in styles.stdout
    templates = run("list", "templates")
    assert templates.returncode == 0, templates.stderr
    for name in ("flow", "roc"):
        assert name in templates.stdout


@pytest.mark.parametrize("args", [("--help",), ("list", "styles"), ("list", "templates")])
def test_figure_discovery_without_site_packages(args):
    result = subprocess.run([sys.executable, "-X", "utf8", "-S", str(SCRIPT), *args],
                            capture_output=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr


def test_flow_check_rejects_missing_declared_png(tmp_path):
    pytest.importorskip("matplotlib")
    output = tmp_path / "flow"
    assert run("render", EXAMPLES / "workflow-digits.json", output, "--style", "nature").returncode == 0
    assert run("check", output).returncode == 0
    (output / "workflow.png").unlink()
    result = run("check", output, "--json")
    assert result.returncode == 2, result.stdout
    assert "missing workflow.png" in result.stdout


def test_flow_renders_with_each_style(tmp_path):
    pytest.importorskip("matplotlib")
    for style in ("ieee", "nature", "thesis", "slides"):
        output = tmp_path / style
        result = run("render", EXAMPLES / "workflow-digits.json", output, "--style", style)
        assert result.returncode == 0, result.stderr
        report = json.loads((output / "figure-check.json").read_text(encoding="utf-8"))
        assert report["status"] == "pass", report
        resolved = json.loads((output / "figure-spec.json").read_text(encoding="utf-8"))
        assert resolved["style"] == style
        assert resolved["template"] == "flow"
        assert (output / "workflow.pdf").read_bytes().startswith(b"%PDF")
        assert b"Development views" in (output / "workflow.svg").read_bytes()


def test_compact_workflow_exports_print_geometry_and_preserves_fixture(tmp_path):
    pytest.importorskip("matplotlib")
    fixture = EXAMPLES / "workflow-digits.json"
    output = tmp_path / "compact"
    result = run("render", fixture, output, "--style", "compact")
    assert result.returncode == 0, result.stdout + result.stderr
    assert {p.name for p in output.iterdir()} == {
        "workflow.pdf", "workflow.png", "workflow.svg", "figure-spec.json", "figure-check.json",
    }
    resolved = json.loads((output / "figure-spec.json").read_text(encoding="utf-8"))
    assert (resolved["width_in"], resolved["height_in"]) == pytest.approx((7.16, 1.9093333333))
    assert resolved["spec_sha256"] == sha256(fixture.read_bytes()).hexdigest()

    root = ET.parse(output / "workflow.svg").getroot()
    ns = {"s": "http://www.w3.org/2000/svg"}
    assert float(root.attrib["width"].removesuffix("pt")) == pytest.approx(515.52)
    svg_texts = {"".join(e.itertext()).strip(): e for e in root.findall(".//s:text", ns)}
    for label, minimum in (("Logistic regression", 8), ("Robustness accuracy", 7),
                           ("Both arms on both views", 6.5)):
        assert float(re.search(r"([\d.]+)(?:px|pt)\b", svg_texts[label].attrib["style"])[1]) >= minimum
    groups = {e.get("id"): e for e in root.findall(".//s:g", ns) if e.get("id")}
    for side, target in (("No", "arm-a"), ("Yes", "arm-b")):
        label = groups[f"edge-label-drop-{target}"].find("s:text", ns)
        assert label.text == side
        assert f"connector-drop-{target}" in groups
    assert len([name for name in groups if name.startswith("connector-")]) == 6
    spec = json.loads(fixture.read_text(encoding="utf-8"))
    for index, item in enumerate(spec["nodes"][0]["items"]):
        for row, values in enumerate(item["values"]):
            for col, value in enumerate(values):
                patch = groups[f"node-views-{index}-cell-{row}-{col}"].find("s:path", ns)
                gray = round(250 - 234 * value / 15)
                assert f"fill: #{gray:02x}{gray:02x}{gray:02x}" in patch.attrib["style"]
    assert not root.findall(".//s:image", ns)
    checked = run("check", output, "--write")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert "status: pass" in checked.stdout
    report = json.loads((output / "figure-check.json").read_text(encoding="utf-8"))
    palette = next(check for check in report["checks"] if check["name"] == "grayscale_palette")
    assert "single accent" in palette["detail"]


@pytest.mark.parametrize("name, size, title, labels, inputs", [
    ("ecg-waveform", (7.16, 3.1), "Calibrated ECG and R-peak-aligned beats",
     ("Time (s)", "Amplitude (mV)", "Time from R peak (s)", "R peak"),
     ("ecg-signal.csv",)),
    ("roc", (3.45, 3.05), "Open-set verification ROC",
     ("False positive rate", "True positive rate", "Chance", "operating point"),
     ("roc-model-a.csv", "roc-model-b.csv")),
])
def test_compact_plot_exports_at_print_size(tmp_path, name, size, title, labels, inputs):
    pytest.importorskip("matplotlib")
    output = tmp_path / "figure"
    base = ECG_EXAMPLES if name == "ecg-waveform" else EXAMPLES
    source = base / f"{name}.json"
    result = run("render", source, output, "--style", "compact")
    assert result.returncode == 0, result.stdout + result.stderr
    assert {p.name for p in output.iterdir()} == {
        f"{name}.pdf", f"{name}.svg", f"{name}.png", "figure-spec.json", "figure-check.json",
    }
    meta = json.loads((output / "figure-spec.json").read_text(encoding="utf-8"))
    assert (meta["width_in"], meta["height_in"]) == pytest.approx(size)
    assert meta["spec_sha256"] == sha256(source.read_bytes()).hexdigest()
    assert meta["input_sha256"] == {path: sha256((base / path).read_bytes()).hexdigest() for path in inputs}
    svg = ET.parse(output / f"{name}.svg").getroot()
    ns = {"s": "http://www.w3.org/2000/svg"}
    assert float(svg.attrib["width"].removesuffix("pt")) == pytest.approx(size[0] * 72)
    texts = {e.text: e.attrib["style"] for e in svg.findall(".//s:text", ns)}
    assert meta["fonts"]["panel"] in texts[title]
    assert all(meta["fonts"]["body"] in texts[label] for label in labels)
    assert not svg.findall(".//s:image", ns)
    if name == "ecg-waveform":
        assert all(meta["fonts"]["panel"] in texts[f"Beat {i}"] for i in (1, 2, 3))
    if name == "roc":
        assert "Proposed (AUC 0.763)" in texts
        assert "Baseline (AUC 0.643)" in texts
        assert not any(label.startswith("EER") for label in texts)
        legend = svg.find(".//s:g[@id='legend_1']", ns)
        assert legend is not None
        assert "operating point" in {e.text for e in legend.findall(".//s:text", ns)}
    checked = run("check", output, "--write", "--json")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert json.loads(checked.stdout)["status"] == "pass"


def test_compact_roc_renders_explicit_eer(tmp_path):
    pytest.importorskip("matplotlib")
    spec = json.loads((EXAMPLES / "roc.json").read_text(encoding="utf-8"))
    for series in spec["series"]:
        series["csv"] = str(EXAMPLES / series["csv"])
    spec["eer"] = {"value": 0.25}
    source = tmp_path / "roc.json"
    source.write_text(json.dumps(spec), encoding="utf-8")
    output = tmp_path / "figure"
    result = run("render", source, output, "--style", "compact")
    assert result.returncode == 0, result.stdout + result.stderr
    svg = ET.parse(output / "roc.svg")
    labels = {e.text for e in svg.findall(".//{http://www.w3.org/2000/svg}text")}
    assert {"EER 0.250", "operating point"} <= labels


def test_compact_flow_uses_spec_ids_and_labels_without_assuming_example_names(tmp_path):
    pytest.importorskip("matplotlib")
    spec = json.loads((EXAMPLES / "workflow-digits.json").read_text(encoding="utf-8"))
    spec["nodes"][3].update(id="control", text="Resample originals\n700 + 700")
    for edge in spec["edges"]:
        for end in ("from", "to"):
            if edge[end] == "arm-a":
                edge[end] = "control"
    source = tmp_path / "renamed.json"
    source.write_text(json.dumps(spec), encoding="utf-8")
    output = tmp_path / "figure"
    result = run("render", source, output, "--style", "compact")
    assert result.returncode == 0, result.stdout + result.stderr
    svg = (output / "workflow.svg").read_text(encoding="utf-8")
    assert all(text in svg for text in ("Resample originals", "700 + 700", "connector-drop-control"))
    assert "Repeat originals" not in svg


def test_compact_flow_rejects_unsupported_routes(tmp_path):
    pytest.importorskip("matplotlib")
    spec = json.loads((EXAMPLES / "workflow-digits.json").read_text(encoding="utf-8"))
    spec["edges"].append({"from": "arm-a", "to": "eval-b"})
    source = tmp_path / "crossed.json"
    source.write_text(json.dumps(spec), encoding="utf-8")
    output = tmp_path / "figure"
    result = run("render", source, output, "--style", "compact")
    assert result.returncode == 2
    assert "compact flow: unsupported edge arm-a -> eval-b" in result.stderr
    assert not output.exists()


def test_ecg_and_roc_examples(tmp_path):
    pytest.importorskip("matplotlib")
    for name in ("ecg-waveform", "roc"):
        output = tmp_path / name
        base = ECG_EXAMPLES if name == "ecg-waveform" else EXAMPLES
        result = run("render", base / f"{name}.json", output, "--style", "ieee")
        assert result.returncode == 0, result.stderr
        report = json.loads((output / "figure-check.json").read_text(encoding="utf-8"))
        assert report["status"] == "pass", report


def test_unknown_style_leaves_no_output(tmp_path):
    output = tmp_path / "figure"
    result = run("render", EXAMPLES / "workflow-digits.json", output, "--style", "missing")
    assert result.returncode == 2
    assert "unknown style" in result.stderr
    assert not output.exists()


def test_existing_output_directory_is_rejected(tmp_path):
    output = tmp_path / "figure"
    output.mkdir()
    result = run("render", EXAMPLES / "workflow-digits.json", output, "--style", "ieee")
    assert result.returncode == 2
    assert "already exists" in result.stderr
    assert not any(output.iterdir())


def test_check_reports_existing_exports(tmp_path):
    pytest.importorskip("matplotlib")
    output = tmp_path / "figure"
    assert run("render", EXAMPLES / "workflow-digits.json", output, "--style", "ieee").returncode == 0
    result = run("check", output)
    assert result.returncode == 0, result.stderr
    assert "status: pass" in result.stdout
    as_json = run("check", output, "--json")
    assert as_json.returncode == 0
    assert json.loads(as_json.stdout)["status"] == "pass"
    written = run("check", output, "--write")
    assert written.returncode == 0
    refreshed = json.loads((output / "figure-check.json").read_text(encoding="utf-8"))
    assert refreshed["status"] == "pass"
    assert "text_overlap" in {check["name"] for check in refreshed["checks"]}


def test_ecg_requires_a_calibrated_unit(tmp_path):
    pytest.importorskip("matplotlib")
    spec = json.loads((ECG_EXAMPLES / "ecg-waveform.json").read_text(encoding="utf-8"))
    spec.pop("unit")
    spec["signal"]["csv"] = str(ECG_EXAMPLES / "ecg-signal.csv")
    source = tmp_path / "ecg.json"
    source.write_text(json.dumps(spec), encoding="utf-8")
    output = tmp_path / "figure"
    result = run("render", source, output, "--style", "ieee")
    assert result.returncode == 2
    assert "unit" in result.stderr
    assert not output.exists()


def test_classic_ecg_stacks_calibrated_data_and_explicit_marks(tmp_path):
    pytest.importorskip("matplotlib")
    signal = tmp_path / "signal.csv"
    signal.write_text("time_s,amplitude_mV\n0,-0.2\n0.2,0.5\n0.4,-0.2\n0.6,0.1\n", encoding="utf-8")
    marks = tmp_path / "marks.csv"
    marks.write_text("sample,label,kind,dx_pt,dy_pt\n1,R,marked,0,8\n2,,line,0,0\n", encoding="utf-8")
    spec = {"template": "ecg-waveform", "style": "journal-classic", "mode": "stacked", "unit": "mV",
            "ecg_grid": True, "time_tick_s": .2, "note": "Automatic R annotation",
            "panels": [{"label": "(a) Record one", "csv": signal.name, "annotations": marks.name},
                       {"label": "(b) Record two", "csv": signal.name}]}
    src = tmp_path / "ecg.json"
    src.write_text(json.dumps(spec), encoding="utf-8")
    out = tmp_path / "export"
    result = run("render", src, out)
    assert result.returncode == 0, result.stdout + result.stderr
    meta = json.loads((out / "figure-spec.json").read_text(encoding="utf-8"))
    assert meta["input_sha256"] == {p.name: sha256(p.read_bytes()).hexdigest() for p in (signal, marks)}
    svg = (out / "ecg-waveform.svg").read_text(encoding="utf-8")
    assert all(label in svg for label in ("(a) Record one", "(b) Record two", ">R<", "Automatic R annotation"))
    spec.update(mode="stages")
    signal2 = tmp_path / "baseline.csv"
    signal2.write_text("time_s,amplitude_mV\n0,0\n0.3,0\n0.5,0\n", encoding="utf-8")
    spec["panels"].append({"label": "(c) Baseline", "csv": signal2.name})
    src.write_text(json.dumps(spec), encoding="utf-8")
    invalid = tmp_path / "invalid"
    result = run("render", src, invalid)
    assert result.returncode == 2 and "share the exact time samples" in result.stderr
    assert not invalid.exists()


def test_classic_roc_step_uses_step_area_and_can_omit_chance(tmp_path):
    pytest.importorskip("matplotlib")
    data = tmp_path / "series.csv"
    data.write_text("fpr,tpr\n0,0\n0.5,0.8\n1,1\n", encoding="utf-8")
    src = tmp_path / "roc.json"
    src.write_text(json.dumps({"template": "roc", "style": "journal-classic", "drawstyle": "steps-post",
                               "diagonal": False, "markers": False,
                               "series": [{"csv": data.name, "label": "Recorded curve"}]}), encoding="utf-8")
    out = tmp_path / "export"
    result = run("render", src, out)
    assert result.returncode == 0, result.stdout + result.stderr
    svg = (out / "roc.svg").read_text(encoding="utf-8")
    assert "Recorded curve (AUC 0.400)" in svg and "Chance" not in svg
