import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/figure.py"
EXAMPLES = SCRIPT.parent.parent / "references/templates/examples"
ECG_EXAMPLES = SCRIPT.parent.parent / "domains/ecg/examples"


def run(*arguments):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)],
                          capture_output=True, encoding="utf-8", errors="replace")


def diagram(path, label="Signal"):
    path.write_text(json.dumps({
        "width_in": 6.5, "height_in": 2.2,
        "nodes": [
            {"id": "input", "label": label, "box": [0.2, 0.5, 1.8, 0.6],
             "role": "input", "source": "Methods 2.1"},
            {"id": "model", "label": "Model", "box": [3.0, 0.5, 2, 0.6],
             "role": "process", "source": "Methods 2.2"},
        ],
        "edges": [{"from": "input", "to": "model", "from_side": "right", "to_side": "left"}],
    }), encoding="utf-8")
    return path


def test_diagram_preview_then_revise_and_export_native_objects(tmp_path):
    pytest.importorskip("matplotlib")
    pptx = pytest.importorskip("pptx")
    source = diagram(tmp_path / "layout.json")
    first = tmp_path / "preview-first"
    result = run("preview", source, first)
    assert result.returncode == 0, result.stderr
    assert {p.name for p in first.iterdir()} == {"preview.png"}
    initial = (first / "preview.png").read_bytes()
    assert initial.startswith(b"\x89PNG\r\n\x1a\n")

    revised = diagram(tmp_path / "layout-r2.json", "Input ECG signal")
    second = tmp_path / "preview-second"
    result = run("preview", revised, second)
    assert result.returncode == 0, result.stderr
    assert (second / "preview.png").read_bytes() != initial
    assert (first / "preview.png").read_bytes() == initial

    output = tmp_path / "bundle"
    result = run("render", revised, output)
    assert result.returncode == 0, result.stderr
    shapes = {shape.name: shape for shape in pptx.Presentation(output / "diagram.pptx").slides[0].shapes}
    assert shapes["input"].text == "Input ECG signal"
    arrow = shapes["input-to-model-1"]._element
    assert arrow.xpath(".//a:stCxn")[0].get("id") == str(shapes["input"].shape_id)
    assert arrow.xpath(".//a:endCxn")[0].get("id") == str(shapes["model"].shape_id)
    assert "Input ECG signal" in (output / "diagram.svg").read_text(encoding="utf-8")
    assert run("check", output).returncode == 0


def test_template_preview_uses_selected_style_without_writing_delivery_files(tmp_path):
    pytest.importorskip("matplotlib")
    source = EXAMPLES / "workflow-digits.json"
    images = []
    for style in ("ieee", "compact"):
        output = tmp_path / style
        result = run("preview", source, output, "--style", style)
        assert result.returncode == 0, result.stderr
        assert {p.name for p in output.iterdir()} == {"preview.png"}
        images.append((output / "preview.png").read_bytes())
    assert images[0] != images[1]
    sentinel = tmp_path / "ieee" / "preview.png"
    result = run("preview", source, sentinel.parent, "--style", "compact")
    assert result.returncode == 2
    assert sentinel.read_bytes() == images[0]


def test_catalog_template_panels_do_not_route_as_medical(tmp_path):
    pytest.importorskip("matplotlib")
    output = tmp_path / "preview"
    result = run("preview", ECG_EXAMPLES / "ecg-gallery/ecg-stacked.json", output)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (output / "preview.png").is_file()


def test_nonmedical_flags_do_not_silently_apply_to_a_diagram(tmp_path):
    source = diagram(tmp_path / "layout.json")
    for flag in (("--share",), ("--include-tables",), ("--style", "ieee")):
        output = tmp_path / "invalid"
        result = run("render", source, output, *flag)
        assert result.returncode == 2
        assert flag[0] in result.stderr
        assert not output.exists()
