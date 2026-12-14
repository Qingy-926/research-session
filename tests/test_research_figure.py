import csv
import hashlib
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/research_figure.py"


def invoke(tmp_path, rows, *options):
    source = tmp_path / "counts.csv"
    with source.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows([("label", "successes", "total"), *rows])
    out = tmp_path / "figure"
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(source), str(out), "--axis-label", "Accuracy", *options],
        capture_output=True, text=True, check=False,
    ), out


def test_invalid_denominator_leaves_no_chart(tmp_path):
    proc, out = invoke(tmp_path, [("Reference", 2, 1)])
    assert proc.returncode == 2, proc.stderr
    assert "0 <= successes <= total" in proc.stderr
    assert not out.exists()


def test_counts_rebuild_figure_with_interval_and_source(tmp_path):
    pytest.importorskip("matplotlib")
    proc, out = invoke(tmp_path, [("Reference", 5, 10), ("Control", 9, 10)])
    assert proc.returncode == 0, proc.stderr
    data = json.loads((out / "figure-data.json").read_text(encoding="utf-8"))
    assert data["rows"][0]["proportion"] == 0.5
    assert data["rows"][0]["wilson_95"] == pytest.approx([0.23659, 0.76341], abs=1e-5)
    assert (out / "counts.csv").read_bytes() == (tmp_path / "counts.csv").read_bytes()
    assert (out / "figure.pdf").read_bytes().startswith(b"%PDF")
    assert (out / "figure.png").read_bytes().startswith(b"\x89PNG")
    assert b"<svg " in (out / "figure.svg").read_bytes()
    again, _ = invoke(tmp_path, [("Replacement", 1, 10)])
    assert again.returncode == 2
    assert (out / "figure-data.json").read_text(encoding="utf-8").find("Reference") >= 0


def test_column_width_preserves_readable_svg_text(tmp_path):
    pytest.importorskip("matplotlib")
    proc, out = invoke(tmp_path, [("Shift augmentation", 425, 450)], "--width-in", "3.5")
    assert proc.returncode == 0, proc.stderr
    svg = ET.parse(out / "figure.svg").getroot()
    assert svg.attrib["width"] == "252pt"
    labels = {node.text for node in svg.findall(".//{http://www.w3.org/2000/svg}text")}
    assert {"Accuracy", "Shift augmentation (425/450)"} <= labels


def test_svg_point_interval_and_label_can_be_edited_separately(tmp_path):
    pytest.importorskip("matplotlib")
    proc, out = invoke(tmp_path, [("Reference", 5, 10), ("Control", 9, 10)])
    assert proc.returncode == 0, proc.stderr
    ns = {"s": "http://www.w3.org/2000/svg"}
    svg = ET.parse(out / "figure.svg")
    point = svg.find(".//s:g[@id='estimate-1']", ns)
    interval = svg.find(".//s:g[@id='interval-1']/s:path", ns)
    label = svg.find(".//s:g[@id='label-1']/s:text", ns)
    assert point is not None and interval is not None and label is not None
    assert label.text == "Reference (5/10)"
    point.set("transform", "translate(5 0)")
    label.text = "Reference group (5/10)"
    edited = out / "edited.svg"
    svg.write(edited, encoding="utf-8")
    reopened = ET.parse(edited)
    assert reopened.find(".//s:g[@id='estimate-1']", ns).get("transform") == "translate(5 0)"
    assert reopened.find(".//s:g[@id='interval-1']/s:path", ns).get("d") == interval.get("d")
    assert reopened.find(".//s:g[@id='label-1']/s:text", ns).text == "Reference group (5/10)"
    assert reopened.find(".//s:g[@id='label-2']/s:text", ns).text == "Control (9/10)"
    metadata = json.loads((out / "figure-data.json").read_text(encoding="utf-8"))
    original = (out / "figure.svg").read_bytes()
    assert metadata["figures"]["figure.svg"] == hashlib.sha256(original).hexdigest()
