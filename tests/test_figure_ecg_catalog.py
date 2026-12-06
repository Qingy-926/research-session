import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from hashlib import sha256
from pathlib import Path

import pytest


SKILL = Path(__file__).resolve().parents[1] / "skills/research-session"
SCRIPT = SKILL / "scripts/figure.py"
TEMPLATES = SKILL / "templates"
SVG = {"s": "http://www.w3.org/2000/svg"}
CATALOG = [
    ("ecg-stacked", "Repro record B", ("record-a.csv", "record-b.csv", "peaks.csv")),
    ("ecg-fiducials", "T", ("beat.csv", "fiducials.csv")),
    ("ecg-baseline", "Signal minus baseline", ("raw.csv", "baseline.csv", "corrected.csv")),
    ("threshold-sweep", "False positive identification rate", ("sweep-a.csv", "sweep-b.csv")),
    ("eer-series", "Beat-split seed", ("eer-by-seed.csv",)),
    ("eer-bars", "Subject pool A", ("eer-by-pool.csv",)),
    ("matrix", "Synthetic repro: illustrative kernel and response", ("raw.csv",)),
    ("auth-flow", "Accept / reject", ("raw.csv", "corrected.csv")),
    ("cnn-2d", "64 channels", ()),
]


def test_grayscale_grid_text_fails_for_in_plot_legend_and_annotation(monkeypatch):
    monkeypatch.syspath_prepend(str(SKILL / "scripts"))
    from figure_kit import _grid_text_check, plt

    fig, ax = plt.subplots()
    try:
        ax.set(xlim=(0, 1), ylim=(0, 1))
        ax.plot([0, 1], [.2, .8], label="Method A")
        ax.set_yticks([.5])
        ax.grid(axis="y", color="#dedbd9")
        legend = ax.legend(loc="center", frameon=False)
        annotation = ax.annotate("operating point", (.2, .5), va="center")
        fig.canvas.draw()
        result = _grid_text_check(fig)
        assert result["status"] == "fail"
        assert all(label in result["detail"] for label in ("Method A", "operating point"))
        legend.remove()
        annotation.set_visible(False)
        fig.legend(loc="lower center", frameon=False)
        fig.canvas.draw()
        assert _grid_text_check(fig)["status"] == "pass"
    finally:
        plt.close(fig)


def cli(*args):
    return subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), *map(str, args)],
                          capture_output=True, encoding="utf-8", check=False)


def test_all_ecg_templates_are_listed_with_runnable_examples():
    result = cli("list", "templates")
    assert result.returncode == 0, result.stderr
    names = {line.split()[0] for line in result.stdout.splitlines()[1:] if line.strip()}
    assert {item[0] for item in CATALOG} <= names
    for name, _, _ in CATALOG:
        assert f"example: examples/ecg-gallery/{name}.json" in result.stdout


@pytest.mark.parametrize("name,label,inputs", CATALOG, ids=[item[0] for item in CATALOG])
def test_catalog_example_exports_editable_svg_and_checked_bundle(tmp_path, name, label, inputs):
    example = TEMPLATES / "examples/ecg-gallery" / f"{name}.json"
    out = tmp_path / "export"
    result = cli("render", example, out)
    assert result.returncode == 0, result.stdout + result.stderr
    meta = json.loads((out / "figure-spec.json").read_text(encoding="utf-8"))
    assert meta["template"] == name and meta["style"] == "journal-classic"
    assert meta["spec_sha256"] == sha256(example.read_bytes()).hexdigest()
    assert meta["input_sha256"] == {
        path: sha256((example.parent / path).read_bytes()).hexdigest() for path in inputs
    }
    assert set(meta["outputs"]) == {f"{name}.{ext}" for ext in ("png", "pdf", "svg")}
    assert meta["output_sha256"] == {file: sha256((out / file).read_bytes()).hexdigest()
                                    for file in meta["outputs"]}
    svg = ET.parse(out / f"{name}.svg")
    texts = {el.text for el in svg.findall(".//s:text", SVG)}
    assert label in texts
    assert not svg.findall(".//s:image", SVG)
    if name == "threshold-sweep":
        assert "Chance" not in texts
        assert not any("AUC" in text for text in texts if text)
    if name == "auth-flow":
        assert {"Synthetic repro", "normalized"} <= texts
        assert "mV" not in texts
    checked = cli("check", out, "--json")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert json.loads(checked.stdout)["status"] == "pass"


def test_eer_accepts_replacement_tables_and_identifies_input_units(tmp_path):
    spec = {
        "template": "eer-series", "style": "journal-classic", "csv": "replacement.csv",
        "x": "trial", "input_unit": "fraction", "series": [{"column": "method_z", "label": "Method Z"}],
    }
    csv = tmp_path / "replacement.csv"
    csv.write_text("trial,method_z\n101,0.1\n203,0.3\n", encoding="utf-8")
    source = tmp_path / "spec.json"
    source.write_text(json.dumps(spec), encoding="utf-8")
    out = tmp_path / "export"
    result = cli("render", source, out)
    assert result.returncode == 0, result.stdout + result.stderr
    svg = ET.parse(out / "eer-series.svg")
    texts = {el.text for el in svg.findall(".//s:text", SVG)}
    assert {"101", "203", "Method Z", "EER (%)", "30"} <= texts

    csv.write_text("trial,method_z\n101,10\n203,30\n", encoding="utf-8")
    invalid = tmp_path / "invalid"
    result = cli("render", source, invalid)
    assert result.returncode == 2 and "fraction" in result.stderr
    assert not invalid.exists()


def test_threshold_sweep_rejects_roc_only_eer_overlay(tmp_path):
    example = TEMPLATES / "examples/ecg-gallery/threshold-sweep.json"
    spec = json.loads(example.read_text(encoding="utf-8"))
    for item in spec["series"]:
        item["csv"] = str(example.parent / item["csv"])
    spec["eer"] = {"value": 0.4}
    source = tmp_path / "spec.json"
    source.write_text(json.dumps(spec), encoding="utf-8")
    out = tmp_path / "export"
    result = cli("render", source, out)
    assert result.returncode == 2 and "eer" in result.stderr
    assert not out.exists()


def test_auth_flow_uses_one_mv_scale_and_rejects_misaligned_traces(tmp_path):
    raw, corrected = (tmp_path / name for name in ("raw.csv", "corrected.csv"))
    raw.write_text("time_s,amplitude_mV\n0,-1\n0.5,0\n1,-0.5\n", encoding="utf-8")
    corrected.write_text("time_s,amplitude_mV\n0,0\n0.5,1\n1,0.5\n", encoding="utf-8")
    spec = {"template": "auth-flow", "style": "journal-classic", "height_in": 1.3,
            "normalize": False, "ylim": [-1.2, 1.2],
            "stages": [{"title": "Recorded ECG", "csv": raw.name},
                       {"title": "Preprocessing", "csv": corrected.name}]}
    path = tmp_path / "auth.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    out = tmp_path / "auth"
    result = cli("render", path, out)
    assert result.returncode == 0, result.stdout + result.stderr
    svg = ET.parse(out / "auth-flow.svg")
    texts = [el.text for el in svg.findall(".//s:text", SVG)]
    assert texts.count("mV") == 2
    assert texts.count("1.2") == 2 and texts.count("−1.2") == 2
    assert "normalized" not in texts

    corrected.write_text("time_s,amplitude_mV\n0,0\n0.6,1\n1,0.5\n", encoding="utf-8")
    result = cli("render", path, tmp_path / "misaligned")
    assert result.returncode == 2 and "share the exact time samples" in result.stderr


def test_ecg_matrix_computes_mask_response_from_selected_samples(tmp_path):
    csv = tmp_path / "signal.csv"
    csv.write_text("time_s,amplitude_mV\n0,2\n0.001,2\n0.002,0\n0.003,-2\n0.004,0\n",
                   encoding="utf-8")
    spec = {"template": "matrix", "style": "journal-classic",
            "signal": {"csv": csv.name, "window_start": 1, "thresholds_mV": [-1, 1], "view": [0, 4]},
            "cells": [[1, 1, 0], [1, 1, 1], [0, 1, 0]]}
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    out = tmp_path / "export"
    result = cli("render", path, out)
    assert result.returncode == 0, result.stdout + result.stderr
    svg = ET.parse(out / "matrix.svg")
    texts = {el.text for el in svg.findall(".//s:text", SVG)}
    assert {"1 + 1 + 0 = 2", "Dotted cutoffs: -1 / 1 mV"} <= texts
    groups = {el.get("id"): el for el in svg.findall(".//s:g", SVG) if el.get("id")}
    for layer, coordinate, expected in (("input", (2, 2), "1"), ("mask", (2, 2), "0"),
                                        ("product", (0, 0), "1"), ("product", (1, 1), "1"),
                                        ("product", (2, 2), "0")):
        row, col = coordinate
        assert groups[f"{layer}-{row}-{col}"].find("s:text", SVG).text == expected
    assert {"ecg-context", "ecg-window-samples"} <= set(groups)
    meta = json.loads((out / "figure-spec.json").read_text(encoding="utf-8"))
    assert (meta["width_in"], meta["height_in"]) == (7.16, 2.05)
    assert meta["input_sha256"] == {csv.name: sha256(csv.read_bytes()).hexdigest()}
    checked = cli("check", out, "--json")
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_matrix_kernel_mode_renders_heatmap_and_declared_response(tmp_path):
    csv = tmp_path / "signal.csv"
    csv.write_text("time_s,amplitude_mV\n0,0\n0.001,1\n0.002,-1\n0.003,2\n0.004,0\n",
                   encoding="utf-8")
    spec = {"template": "matrix", "style": "journal-classic",
            "signal": {"csv": csv.name, "window_start": 1, "view": [0, 4]},
            "kernel": {"weights": [[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]]},
            "response": {"values": [-0.2, 0.5, -0.1], "unit": "a.u."},
            "note": "Illustrative kernel"}
    path = tmp_path / "kernel-matrix.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    out = tmp_path / "export"
    result = cli("render", path, out)
    assert result.returncode == 0, result.stdout + result.stderr
    svg = ET.parse(out / "matrix.svg")
    texts = {el.text for el in svg.findall(".//s:text", SVG)}
    assert {"+2", "-2", "response (a.u.)", "Illustrative kernel"} <= texts
    groups = {el.get("id") for el in svg.findall(".//s:g", SVG) if el.get("id")}
    assert {"kernel-1-1", "kernel-label-1-1", "ecg-window-center"} <= groups
    meta = json.loads((out / "figure-spec.json").read_text(encoding="utf-8"))
    assert (meta["width_in"], meta["height_in"]) == (7.16, 1.62)
    checked = cli("check", out, "--json")
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_check_flags_changed_and_missing_catalog_exports(tmp_path):
    example = tmp_path / "legacy-matrix.json"
    example.write_text(json.dumps({"template": "matrix", "style": "journal-classic",
                                  "cells": [["1/0", 0]], "highlights": [[0, 1]]}), encoding="utf-8")
    out = tmp_path / "export"
    rendered = cli("render", example, out)
    assert rendered.returncode == 0, rendered.stdout + rendered.stderr
    svg = out / "matrix.svg"
    assert b"1/0" in svg.read_bytes()
    svg.write_bytes(svg.read_bytes().replace(b"1/0", b"2/0"))
    (out / "matrix.pdf").unlink()
    checked = cli("check", out, "--json")
    assert checked.returncode == 2, checked.stdout + checked.stderr
    checks = json.loads(checked.stdout)["checks"]
    entry = next(check for check in checks if check["name"] == "output_integrity")
    assert entry["status"] == "fail"
    assert "missing matrix.pdf" in entry["detail"] and "changed matrix.svg" in entry["detail"]
