import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/research_diagram.py"
SVG = {"s": "http://www.w3.org/2000/svg"}


def test_diagram_links_editable_nodes_and_retains_uncertainty(tmp_path):
    pytest.importorskip("matplotlib")
    pptx = pytest.importorskip("pptx")
    spec = tmp_path / "diagram.json"
    spec.write_text(json.dumps({
        "width_in": 6.5, "height_in": 2.2,
        "nodes": [
            {"id": "input", "label": "Signal", "box": [0.2, 0.5, 1.8, 0.6], "role": "input", "source": "Methods 2.1"},
            {"id": "model", "label": "Model", "box": [3.0, 0.5, 2, 0.6], "role": "process", "source": "Fig. 2",
             "status": "uncertain"},
        ],
        "edges": [{"from": "input", "to": "model", "from_side": "right", "to_side": "left", "label": "Voltage"}],
    }), encoding="utf-8")
    output = tmp_path / "bundle"
    result = subprocess.run([sys.executable, str(SCRIPT), str(spec), str(output)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    presentation = pptx.Presentation(output / "diagram.pptx")
    shapes = {shape.name: shape for shape in presentation.slides[0].shapes}
    assert shapes["input"].text == "Signal"
    assert "UNCERTAIN" in shapes["model"].text
    arrow = shapes["input-to-model-1"]
    assert int(arrow._element.xpath(".//a:stCxn")[0].get("id")) == shapes["input"].shape_id
    assert int(arrow._element.xpath(".//a:endCxn")[0].get("id")) == shapes["model"].shape_id
    shapes["model"].left += pptx.util.Inches(0.2)
    shapes["input"].text = "Input signal"
    presentation.save(tmp_path / "edited.pptx")
    reopened = {shape.name: shape for shape in pptx.Presentation(tmp_path / "edited.pptx").slides[0].shapes}
    assert reopened["model"].left == pptx.util.Inches(3.2)
    assert reopened["input"].text == "Input signal"
    assert int(reopened["input-to-model-1"]._element.xpath(".//a:endCxn")[0].get("id")) == reopened["model"].shape_id
    svg = ET.parse(output / "diagram.svg")
    assert svg.find(".//s:g[@id='label-input']//s:text", SVG).text == "Signal"
    assert (output / "diagram.pdf").read_bytes().startswith(b"%PDF")
    assert (output / "diagram.json").read_bytes() == spec.read_bytes()


def test_bilingual_diagram_retains_chinese_in_vector_and_editable_slide(tmp_path):
    pytest.importorskip("matplotlib")
    from matplotlib.font_manager import fontManager

    pptx = pytest.importorskip("pptx")
    if not {entry.name for entry in fontManager.ttflist} & {
        "Noto Sans SC", "Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC",
    }:
        pytest.skip("a supported Simplified Chinese system font is required")
    label = "ECG \u91c7\u96c6"
    spec = tmp_path / "diagram.json"
    spec.write_text(json.dumps({
        "width_in": 4, "height_in": 1.5,
        "nodes": [{"id": "input", "label": label, "box": [0.2, 0.3, 2, 0.5],
                   "role": "input", "source": "fixture"}],
        "edges": [],
    }), encoding="utf-8")
    output = tmp_path / "bundle"
    result = subprocess.run([sys.executable, str(SCRIPT), str(spec), str(output)],
                            capture_output=True, encoding="utf-8", errors="replace")
    assert result.returncode == 0, result.stderr
    assert "missing from font" not in result.stderr
    node = pptx.Presentation(output / "diagram.pptx").slides[0].shapes[0]
    assert node.text == label
    east_asian = node._element.xpath(".//a:defRPr/a:ea")
    assert east_asian and east_asian[0].get("typeface")


def test_grouped_diagram_exports_an_attached_orthogonal_branch(tmp_path):
    pytest.importorskip("matplotlib")
    pptx = pytest.importorskip("pptx")
    spec = tmp_path / "diagram.json"
    spec.write_text(json.dumps({
        "width_in": 6, "height_in": 2,
        "panels": [{"id": "prep", "label": "(a) Preprocessing", "box": [0.1, 0.1, 2.3, 1.8]}],
        "nodes": [
            {"id": "input", "label": "Signal", "box": [0.3, 0.5, 1.7, 0.4], "role": "input", "source": "Methods 2.1"},
            {"id": "model", "label": "Model", "box": [3.6, 1.3, 1.8, 0.4], "role": "process", "source": "Methods 2.2"},
        ],
        "edges": [{"from": "input", "to": "model", "from_side": "right", "to_side": "left",
                   "route": "elbow", "source": "Methods 2.2, signal input"}],
        "caption": "Signal preparation and modeling.",
    }), encoding="utf-8")
    output = tmp_path / "bundle"
    run = subprocess.run([sys.executable, str(SCRIPT), str(spec), str(output)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    shapes = {shape.name: shape for shape in pptx.Presentation(output / "diagram.pptx").slides[0].shapes}
    arrow = shapes["input-to-model-1"]._element
    assert arrow.xpath('.//a:prstGeom[@prst="bentConnector3"]')
    assert arrow.xpath(".//a:stCxn")[0].get("id") == str(shapes["input"].shape_id)
    assert arrow.xpath(".//a:endCxn")[0].get("id") == str(shapes["model"].shape_id)
    assert shapes["panel-title-prep"].text == "(a) Preprocessing"
    svg = ET.parse(output / "diagram.svg")
    branch = svg.find(".//s:g[@id='connector-input-to-model-1']/s:path", SVG)
    # The first run leaves the source horizontally. The next turns vertically at 2.8 in.
    assert branch.get("d").split()[:9] == ["M", "144", "50.4", "L", "201.6", "50.4", "L", "201.6", "108"]
    assert svg.find(".//s:g[@id='panel-title-prep']//s:text", SVG).text == "(a) Preprocessing"
    assert json.loads((output / "sources.json").read_text(encoding="utf-8"))["caption"] == "Signal preparation and modeling."
