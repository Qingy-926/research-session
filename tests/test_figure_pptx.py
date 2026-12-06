import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/research-session/scripts/figure.py"
EXAMPLES = ROOT / "skills/research-session/templates/examples"
GALLERY = EXAMPLES / "ecg-gallery"


def run(*arguments):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)],
                          capture_output=True, text=True, check=False)


def check(output):
    result = run("check", output, "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def texts(deck):
    return " ".join(shape.text_frame.text for shape in all_shapes(deck.slides[0].shapes)
                    if shape.has_text_frame)


def all_shapes(shapes):
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        yield shape
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from all_shapes(shape.shapes)


def test_flow_pptx_is_an_editable_deck(tmp_path):
    pptx = pytest.importorskip("pptx")
    from pptx.oxml.ns import qn

    output = tmp_path / "flow"
    result = run("render", EXAMPLES / "workflow-digits.json", output, "--pptx")
    assert result.returncode == 0, result.stdout + result.stderr
    deck = pptx.Presentation(output / "workflow.pptx")
    assert (deck.slide_width, deck.slide_height) == (pytest.approx(7.16 * 914400, abs=10),
                                                     pytest.approx(2.92 * 914400, abs=10))
    names = {shape.name for shape in deck.slides[0].shapes}
    assert {"node-drop", "node-arm-a", "panel-0", "connector-0-0"} <= names
    assert "Drop >= 15 pp?" in texts(deck)
    shapes = {shape.name: shape for shape in all_shapes(deck.slides[0].shapes)}
    label = next(shape for shape in shapes["node-drop"].shapes if shape.name == "label-drop")
    assert label.text == "Drop >= 15 pp?"
    for name, source, target in (("connector-1-0", "baseline", "drop"),
                                 ("connector-2-0", "drop", "arm-a")):
        connector = shapes[name]
        props = connector._element.find(qn("p:nvCxnSpPr")).find(qn("p:cNvCxnSpPr"))
        assert props.find(qn("a:stCxn")).get("id") == str(shapes[f"outline-{source}"].shape_id)
        assert props.find(qn("a:endCxn")).get("id") == str(shapes[f"outline-{target}"].shape_id)
    report = check(output)
    assert report["status"] == "pass", report
    pptx_check = next(item for item in report["checks"] if item["name"] == "pptx_structure")
    assert pptx_check["status"] == "pass"
    assert "shapes" in pptx_check["detail"]


def test_stage_templates_export_native_charts_and_keep_vector_outputs(tmp_path):
    pptx = pytest.importorskip("pptx")
    for name, chart_count in (("cnn-2d", 0), ("auth-flow", 2)):
        output = tmp_path / name
        result = run("render", GALLERY / f"{name}.json", output, "--pptx")
        assert result.returncode == 0, result.stdout + result.stderr
        deck = pptx.Presentation(output / f"{name}.pptx")
        charts = [shape for shape in deck.slides[0].shapes if shape.has_chart]
        assert len(charts) == chart_count, (name, len(charts))
        report = check(output)
        assert report["status"] == "pass", report
        resolved = json.loads((output / "figure-spec.json").read_text(encoding="utf-8"))
        assert f"{name}.pptx" in resolved["outputs"]

        plain = tmp_path / f"{name}-plain"
        assert run("render", GALLERY / f"{name}.json", plain).returncode == 0
        for suffix in ("pdf", "svg", "png"):
            assert (output / f"{name}.{suffix}").read_bytes() == (plain / f"{name}.{suffix}").read_bytes()


def test_matrix_kernel_exports_heatmap_cells_and_native_response(tmp_path):
    pptx = pytest.importorskip("pptx")
    from pptx.enum.chart import XL_TICK_LABEL_POSITION
    from pptx.oxml.ns import qn

    spec = json.loads((GALLERY / "matrix.json").read_text(encoding="utf-8"))
    spec["signal"]["csv"] = str(GALLERY / "raw.csv")
    spec["note"] = "Illustrative kernel and response, not a model output"
    spec_path = tmp_path / "matrix.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    output = tmp_path / "matrix"
    result = run("render", spec_path, output, "--pptx")
    assert result.returncode == 0, result.stdout + result.stderr
    deck = pptx.Presentation(output / "matrix.pptx")
    shapes = list(deck.slides[0].shapes)
    assert sum(1 for shape in shapes if shape.has_chart) == 2
    names = {shape.name for shape in shapes}
    assert {"kernel-0-0", "kernel-2-2"} <= names
    trace, response = [shape.chart for shape in shapes if shape.has_chart]
    assert [(series.name, tuple(series.values)) for series in response.series] == [
        ("response", (-0.4, 0.6, -0.1))]
    assert response.category_axis.tick_label_position == XL_TICK_LABEL_POSITION.LOW
    assert trace.category_axis.axis_title.text_frame.text == "time (s)"
    assert trace.value_axis.axis_title.text_frame.text == "mV"
    assert response.value_axis.axis_title.text_frame.text == "response (a.u.)"
    for name, expected in (("Window start", 0.84), ("Window center", 0.88), ("Window end", 0.92)):
        x_values = next(series for series in trace.series if series.name == name)._element.find(qn("c:xVal"))
        assert [float(point.text) for point in x_values.xpath(".//c:pt/c:v")] == pytest.approx([expected, expected])
    assert "Illustrative kernel and response, not a model output" in texts(deck)
    assert "+2" in texts(deck) and "-2" in texts(deck)
    report = check(output)
    assert report["status"] == "pass", report
    assert any(item["name"] == "pptx_structure" for item in report["checks"])


def test_pptx_is_rejected_for_templates_without_an_emitter(tmp_path):
    result = run("render", GALLERY / "ecg-stacked.json", tmp_path / "stacked", "--pptx")
    assert result.returncode == 2
    assert "no editable PowerPoint emitter" in result.stderr
    assert not (tmp_path / "stacked").exists()


def test_compact_flow_rejects_pptx(tmp_path):
    result = run("render", EXAMPLES / "workflow-digits.json", tmp_path / "compact",
                 "--style", "compact", "--pptx")
    assert result.returncode == 2
    assert "not supported" in result.stderr
    assert not (tmp_path / "compact").exists()


def test_legacy_mask_keeps_vector_export_but_rejects_pptx(tmp_path):
    spec = tmp_path / "mask.json"
    spec.write_text(json.dumps({"template": "matrix", "style": "journal-classic",
                                "signal": {"csv": str(GALLERY / "raw.csv"),
                                           "window_start": 10, "view": [0, 16],
                                           "thresholds_mV": [-1, 1]},
                                "cells": [[1, 1, 0], [1, 1, 1], [0, 1, 0]]}), encoding="utf-8")
    assert run("render", spec, tmp_path / "plain").returncode == 0
    output = tmp_path / "mask"
    result = run("render", spec, output, "--pptx")
    assert result.returncode == 2
    assert "matrix" in result.stderr and "kernel" in result.stderr
    assert not output.exists()


def test_auth_flow_preserves_amplitude_range_and_right_anchors(tmp_path):
    pptx = pytest.importorskip("pptx")
    from pptx.enum.text import PP_ALIGN

    spec = tmp_path / "auth.json"
    spec.write_text(json.dumps({"template": "auth-flow", "style": "journal-classic",
                                "height_in": 1.5, "normalize": False, "ylim": [-1.2, 1.5],
                                "stages": [{"title": "ECG", "csv": str(GALLERY / "raw.csv")},
                                           {"title": "Output", "text": "Accept / reject"}]}), encoding="utf-8")
    output = tmp_path / "auth"
    result = run("render", spec, output, "--pptx")
    assert result.returncode == 0, result.stdout + result.stderr
    slide = pptx.Presentation(output / "auth-flow.pptx").slides[0]
    chart = next(shape.chart for shape in slide.shapes if shape.has_chart)
    assert (chart.value_axis.minimum_scale, chart.value_axis.maximum_scale) == (-1.2, 1.5)
    labels = {shape.text: shape for shape in slide.shapes if shape.has_text_frame}
    unit = labels["mV"]
    for key in ("mV", "\N{MINUS SIGN}1.2", "1.5"):
        shape = labels[key]
        assert shape.text_frame.paragraphs[0].alignment == PP_ALIGN.RIGHT
        assert shape.left + shape.width == pytest.approx(unit.left + unit.width, abs=2)
