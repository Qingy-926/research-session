import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/figure.py"
EXAMPLES = ROOT / "references/templates/examples"
ECG_EXAMPLES = ROOT / "domains/ecg/examples"
GALLERY = ECG_EXAMPLES / "ecg-gallery"


def run(*arguments):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)],
                          capture_output=True, text=True, check=False)


def check(output):
    result = run("check", output, "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_pptx_delivery_requires_visual_signoff_bound_to_four_outputs(tmp_path):
    pytest.importorskip("pptx")
    output = tmp_path / "waveform"
    result = run("render", ECG_EXAMPLES / "ecg-waveform.json", output, "--pptx")
    assert result.returncode == 0, result.stdout + result.stderr
    assert run("check", output).returncode == 0
    review = tmp_path / "review.json"
    assert run("check", output, "--delivery-review", review).returncode == 2
    fingerprints = json.loads((output / "figure-spec.json").read_bytes())["output_sha256"]
    capture = tmp_path / "capture.txt"
    capture.write_bytes(b"synthetic sign-off fixture, not an Office review")
    record = {"status": "pass", "reviewer": "fixture reviewer", "environment": "fixture Office",
              "output_sha256": fingerprints, "capture": capture.name,
              "capture_sha256": sha256(capture.read_bytes()).hexdigest(),
              "baseline_sha256": {name: sha256((output / name).read_bytes()).hexdigest()
                                  for name in ("figure-spec.json", "figure-check.json")}}
    review.write_text(json.dumps(record), encoding="utf-8")
    result = run("check", output, "--delivery-review", review, "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["status"] == "pass"
    assert run("check", output, "--delivery-review", review, "--write").returncode == 2
    capture.write_bytes(b"changed capture")
    assert run("check", output, "--delivery-review", review).returncode == 2
    capture.write_bytes(b"synthetic sign-off fixture, not an Office review")
    for update in ({"status": "review"}, {"output_sha256": {**fingerprints, "ecg-waveform.pptx": "0" * 64}}):
        review.write_text(json.dumps({**record, **update}), encoding="utf-8")
        assert run("check", output, "--delivery-review", review).returncode == 2
    baseline = output / "figure-spec.json"
    resolved = json.loads(baseline.read_bytes())
    del resolved["pptx_parity"]
    baseline.write_text(json.dumps(resolved), encoding="utf-8")
    review.write_text(json.dumps(record), encoding="utf-8")
    assert run("check", output, "--delivery-review", review).returncode == 2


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
    assert not response.category_axis.visible
    labels = {shape.text for shape in shapes if shape.has_text_frame}
    assert {"time (s)", "mV", "response (a.u.)", "High", "Mid", "Low"} <= labels
    for name, expected in (("Window start", 0.84), ("Window center", 0.88), ("Window end", 0.92)):
        x_values = next(series for series in trace.series if series.name == name)._element.find(qn("c:xVal"))
        assert [float(point.text) for point in x_values.xpath(".//c:pt/c:v")] == pytest.approx([expected, expected])
    assert "Illustrative kernel and response, not a model output" in texts(deck)
    assert "+2" in texts(deck) and "-2" in texts(deck)
    report = check(output)
    assert report["status"] == "pass", report
    assert any(item["name"] == "pptx_structure" for item in report["checks"])


@pytest.mark.parametrize(("name", "chart_count"), [
    ("ecg-waveform", 4), ("ecg-stacked", 2), ("ecg-fiducials", 1),
    ("ecg-baseline", 3), ("roc", 1), ("threshold-sweep", 1),
    ("eer-series", 1), ("eer-bars", 1),
])
def test_ecg_and_metrics_export_native_charts_with_parity(tmp_path, name, chart_count):
    pptx = pytest.importorskip("pptx")
    source = ECG_EXAMPLES if name == "ecg-waveform" else EXAMPLES if name == "roc" else GALLERY
    output = tmp_path / name
    result = run("render", source / f"{name}.json", output, "--pptx")
    assert result.returncode == 0, result.stdout + result.stderr
    deck = pptx.Presentation(output / f"{name}.pptx")
    charts = [shape.chart for shape in deck.slides[0].shapes if shape.has_chart]
    assert len(charts) == chart_count
    report = {item["name"]: item for item in check(output)["checks"]}
    assert all(report[role]["status"] == "pass" for role in (
        "pptx_data", "pptx_text", "pptx_geometry"))
    assert all((run.font.size or paragraph.font.size).pt >= 8
               for shape in all_shapes(deck.slides[0].shapes) if shape.has_text_frame
               for paragraph in shape.text_frame.paragraphs for run in paragraph.runs)
    assert report["grayscale_grid_text"]["status"] == "pass"
    grids = [shape for shape in deck.slides[0].shapes if shape.name == "plot-grid"]
    if name.startswith("ecg-"):
        assert not grids
    else:
        assert grids and all(shape.begin_y == shape.end_y for shape in grids)
        assert all(shape._element.spPr.get("bwMode") == "ltGray" for shape in grids)
    if name == "ecg-waveform":
        import csv

        with (ECG_EXAMPLES / "ecg-signal.csv").open(encoding="utf-8", newline="") as source_csv:
            rows = list(csv.DictReader(source_csv))
        times = [float(row["time_s"]) for row in rows]
        values = [float(row["amplitude_mV"]) for row in rows]
        peaks = [index for index, row in enumerate(rows) if row["r_peak"] == "1"][:3]
        frames = [shape for shape in deck.slides[0].shapes if shape.has_chart][1:]
        assert all(a.left + a.width <= b.left for a, b in zip(frames, frames[1:]))
        assert len({(chart.value_axis.minimum_scale, chart.value_axis.maximum_scale)
                    for chart in charts[1:]}) == 1
        zero_ticks = [shape for shape in deck.slides[0].shapes if shape.has_text_frame
                      and shape.text == "0.0" and shape.top >= min(frame.top + frame.height for frame in frames)]
        assert len(zero_ticks) == len(frames)
        for tick, frame in zip(sorted(zero_ticks, key=lambda shape: shape.left), frames, strict=True):
            zero_x = frame.left + frame.width * .25 / .70
            assert abs(tick.left + tick.width / 2 - zero_x) <= pptx.util.Pt(1)
        for index, (chart, peak) in enumerate(zip(charts[1:], peaks, strict=True), 1):
            assert (chart.category_axis.minimum_scale, chart.category_axis.maximum_scale) == (-0.25, 0.45)
            assert [series.name for series in chart.series] == [f"Beat {index}"]
            trace = chart.series[0]
            assert tuple(trace.values) == tuple(values[peak - 25:peak + 46])
            assert [float(value) for value in trace._element.xpath(".//c:xVal//c:v/text()")] == [
                time - times[peak] for time in times[peak - 25:peak + 46]]
    if name == "ecg-baseline":
        assert {chart.category_axis.minimum_scale for chart in charts} == {0}
        assert len({chart.category_axis.maximum_scale for chart in charts}) == 1
        assert len({tuple(chart.series[0]._element.xpath(".//c:xVal//c:v/text()"))
                    for chart in charts}) == 1
    if name == "ecg-fiducials":
        from pptx.enum.chart import XL_MARKER_STYLE

        assert {series.marker.style for series in charts[0].series} >= {
            XL_MARKER_STYLE.CIRCLE, XL_MARKER_STYLE.SQUARE}
        assert "Circles: marked | Open squares: illustrative estimates" in texts(deck)
    if name == "threshold-sweep":
        series = charts[0].series[0]._element
        x = [float(v) for v in series.xpath(".//c:xVal//c:v/text()")]
        y = [float(v) for v in series.xpath(".//c:yVal//c:v/text()")]
        assert len(x) > 3 and all(a == b or c == d for a, b, c, d in zip(x, x[1:], y, y[1:]))
    if name == "eer-bars":
        assert [category.label for category in charts[0].plots[0].categories] == [
            "Subject pool A", "Subject pool B", "Subject pool C"]


@pytest.mark.parametrize(("mutation", "diagnostic"), [
    ("worksheet", "workbook"), ("synced", "differs from source"),
    ("axis", "axis"), ("box", "chart"), ("label", "text"), ("font", "below 8 pt"),
])
def test_check_reports_semantic_drift_in_saved_matrix(tmp_path, mutation, diagnostic):
    import io
    from zipfile import ZipFile

    pytest.importorskip("pptx")
    from lxml import etree

    output = tmp_path / "matrix"
    result = run("render", GALLERY / "matrix.json", output, "--pptx")
    assert result.returncode == 0, result.stdout + result.stderr
    deck_path = output / "matrix.pptx"
    with ZipFile(deck_path) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}

    def change(part, xpath, *, attribute=None):
        root = etree.fromstring(part)
        target = root.xpath(xpath)[0]
        if attribute:
            target.set(attribute, str(int(float(target.get(attribute)) + 50000)))
        else:
            target.text = "0.123456789"
        return etree.tostring(root)

    if mutation in ("worksheet", "synced"):
        workbook = "ppt/embeddings/Microsoft_Excel_Sheet2.xlsx"
        sheet = "xl/worksheets/sheet1.xml"
        updated = io.BytesIO()
        with ZipFile(io.BytesIO(parts[workbook])) as before, ZipFile(updated, "w") as after:
            for name in before.namelist():
                part = before.read(name)
                after.writestr(name, change(part, "//*[local-name()='c'][@r='B2']/*")
                               if name == sheet else part)
        parts[workbook] = updated.getvalue()
        if mutation == "synced":
            chart = "ppt/charts/chart2.xml"
            parts[chart] = change(parts[chart], "//*[local-name()='val']//*[local-name()='pt'][@idx='0']/*")
    elif mutation == "axis":
        part = "ppt/charts/chart1.xml"
        parts[part] = change(parts[part], "//*[local-name()='scaling']/*[local-name()='max']",
                             attribute="val")
    elif mutation == "font":
        part = "ppt/slides/slide1.xml"
        root = etree.fromstring(parts[part])
        root.xpath("//*[local-name()='defRPr'][@sz='800']")[0].set("sz", "799")
        parts[part] = etree.tostring(root)
    else:
        part = "ppt/slides/slide1.xml"
        selector = ("//*[local-name()='graphicFrame']/*[local-name()='xfrm']/*[local-name()='off']"
                    if mutation == "box" else "//*[local-name()='t'][contains(text(), 'Center line')]")
        parts[part] = change(parts[part], selector, attribute="x" if mutation == "box" else None)
    with ZipFile(deck_path, "w") as archive:
        for name, part in parts.items():
            archive.writestr(name, part)
    result = run("check", output, "--json")
    assert result.returncode == 2
    checks = json.loads(result.stdout)["checks"]
    assert any(item["name"].startswith("pptx_") and item["status"] == "fail"
               and diagnostic in item["detail"].lower() for item in checks), checks


def test_moving_node_group_changes_cross_format_geometry(tmp_path):
    pptx = pytest.importorskip("pptx")

    output = tmp_path / "flow"
    result = run("render", EXAMPLES / "workflow-digits.json", output, "--pptx")
    assert result.returncode == 0, result.stdout + result.stderr
    path = output / "workflow.pptx"
    deck = pptx.Presentation(path)
    group = next(shape for shape in deck.slides[0].shapes if shape.name == "node-drop")
    group.left += 127000
    deck.save(path)
    report = json.loads(run("check", output, "--json").stdout)
    geometry = next(item for item in report["checks"] if item["name"] == "pptx_geometry")
    assert geometry["status"] == "fail" and "outline-drop" in geometry["detail"]


def test_compact_flow_rejects_pptx(tmp_path):
    result = run("render", EXAMPLES / "workflow-digits.json", tmp_path / "compact",
                 "--style", "compact", "--pptx")
    assert result.returncode == 2
    assert "omit --pptx" in result.stderr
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
    assert "matrix" in result.stderr and "omit --pptx" in result.stderr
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


def test_stage_deck_uses_the_unit_declared_by_the_renderer():
    import io

    pptx = pytest.importorskip("pptx")
    from research_session.figures import domain_render, kit
    from research_session.figures.pptx import stages_deck

    style = kit.load_style("journal-classic")
    spec = {"template": "auth-flow", "_base": str(GALLERY), "height_in": 1.5,
            "normalize": False, "ylim": [-1.2, 1.5],
            "stages": [{"title": "Trace", "csv": "raw.csv"}, {"title": "Output", "text": "Decision"}]}
    figure, meta = domain_render.call("auth-flow", spec, style, kit._render_context())
    kit.plt.close(figure)
    layout = meta["catalog_layout"]
    layout["stages"][0]["trace"]["unit_label"] = "custom-unit"
    deck = pptx.Presentation(io.BytesIO(stages_deck(layout, style)))
    assert "custom-unit" in texts(deck)
