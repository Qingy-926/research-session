"""Render the pinned ECG-InterpBench Fig. 2 from audited aggregate CSVs."""

import argparse
import io
import json
import os
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from figure_bundle import json_bytes, object_at, save_bundle, sha256, text_at
from medical_figure import PRIVATE_TEXT, logical_id

UPSTREAM = Path(__file__).resolve().parents[1] / "upstream" / "ecg-interpbench"
REVISION = "de4e19d9ee8786eadef9d6530a01d585f933e8fc"
TABLES = {
    "surface": (("model", "relative_depth", "expansion_E"), ("test_semantic_alignment_mean",)),
    "model_profiles": (("model", "metric"), ("observed_common_scale_auc", "ci_low", "ci_high")),
    "concept_profiles": (("model", "concept"), ("observed_common_scale_auc_abs_correlation",)),
}


def load_source(spec, name, base):
    source = object_at(spec.get(name), name)
    record = {key: logical_id(source.get(key), f"{name}.{key}")
              for key in ("result_id", "approval")}
    if source.get("classification") != "aggregate":
        raise ValueError(f"{name}: an approved aggregate table is required")
    command = text_at(source.get("command"), f"{name}.command")
    if PRIVATE_TEXT.search(command):
        raise ValueError(f"{name}.command: use portable logical placeholders")
    expected = source.get("sha256")
    if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise ValueError(f"{name}.sha256: expected a lowercase SHA-256")
    path = base / text_at(source.get("table"), f"{name}.table")
    try:
        raw = path.read_bytes()
    except OSError:
        raise ValueError(f"{name}.table: could not read the referenced table") from None
    if sha256(raw) != expected:
        raise ValueError(f"{name}.sha256: referenced table changed")
    return raw, {**record, "classification": "aggregate", "sha256": expected, "command": command}


def read_table(pd, raw, name):
    keys, values = TABLES[name]
    columns = set(keys + values)
    table = pd.read_csv(io.BytesIO(raw))
    if (set(table.columns) != columns or not isinstance(table.index, pd.RangeIndex)
            or table.empty or table.isna().to_numpy().any()):
        raise ValueError(f"{name}: expected populated columns {', '.join(sorted(columns))}")
    numeric = values + (keys[1:] if name == "surface" else ())
    for column in numeric:
        data = pd.to_numeric(table[column], errors="raise")
        if not data.between(0, float("inf"), inclusive="left").all():
            raise ValueError(f"{name}.{column}: expected finite nonnegative values")
        table[column] = data
    if table.duplicated(list(keys)).any():
        raise ValueError(f"{name}: duplicate rows for {', '.join(keys)}")
    return table


def validate_layout(surface, profiles, concepts, registry, models):
    for name, table in zip(TABLES, (surface, profiles, concepts)):
        if set(table.model) != set(models):
            raise ValueError(f"{name}: expected exactly the six upstream models")
    if not surface.relative_depth.between(0, 1).all():
        raise ValueError("surface.relative_depth: expected values between 0 and 1")
    if not ((surface.expansion_E >= 1) & (surface.expansion_E % 1 == 0)).all():
        raise ValueError("surface.expansion_E: expected positive integers")
    grid_size = surface.relative_depth.nunique() * surface.expansion_E.nunique()
    if not surface.groupby("model").size().eq(grid_size).all():
        raise ValueError("surface: expected the same complete depth/expansion grid for each model")
    if set(profiles.metric) != {"semantic_alignment"} or not (
        profiles.ci_low.le(profiles.observed_common_scale_auc)
        & profiles.observed_common_scale_auc.le(profiles.ci_high)
    ).all():
        raise ValueError("model_profiles: expected semantic alignment estimates inside supplied intervals")
    if not set(concepts.concept) <= set(registry.concept_id):
        raise ValueError("concept_profiles: expected concept IDs from the pinned registry")
    if not concepts.groupby("model").size().eq(concepts.concept.nunique()).all():
        raise ValueError("concept_profiles: expected the same concept IDs for each model")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--arial-dir", type=Path, required=True, help="directory of installed Arial faces")
    args = parser.parse_args(argv)
    try:
        if args.output_dir.exists():
            raise ValueError("output directory already exists")
        spec_raw = args.spec.read_bytes()
        spec = object_at(json.loads(spec_raw), "spec")
        if type(spec.get("version")) is not int or spec["version"] != 1:
            raise ValueError("version: expected 1")
        analysis = object_at(spec.get("analysis"), "analysis")
        fields = ("test_set", "observation_unit", "denominator", "exclusions", "interval_source",
                  "family_aggregation", "display_peak")
        analysis = {key: text_at(analysis.get(key), f"analysis.{key}") for key in fields}
        if any(PRIVATE_TEXT.search(value) for value in analysis.values()):
            raise ValueError("analysis: use descriptions without private paths or absolute dates")
        if analysis["family_aggregation"] != "unweighted_mean" or analysis["display_peak"] != "per_model_grid_max":
            raise ValueError("analysis: declare the upstream family mean and display peak conventions")
        sources = object_at(spec.get("sources"), "sources")
        inputs = {name: load_source(sources, name, args.spec.parent) for name in TABLES}

        import matplotlib
        import numpy as np
        import pandas as pd
        os.environ["SOURCE_DATE_EPOCH"] = "0"
        matplotlib.use("Agg")
        sys.path.insert(0, str(UPSTREAM / "scripts"))
        import make_multiscale_sae_figures as renderer
        import paper_figure_style

        paper_figure_style.DEFAULT_ARIAL_DIR = args.arial_dir.resolve()
        registry_raw = (UPSTREAM / "configs" / "concepts.csv").read_bytes()
        registry = pd.read_csv(io.BytesIO(registry_raw))
        surface, profiles, concepts = (read_table(pd, inputs[name][0], name) for name in TABLES)
        validate_layout(surface, profiles, concepts, registry, renderer.MODEL_ORDER)
        with TemporaryDirectory(prefix="ecg-interpbench-") as temp, matplotlib.rc_context():
            renderer.configure_paper_fonts()
            renderer.semantic_summary_figure(surface, profiles, concepts, registry, Path(temp) / "figure")
            files = {name: (Path(temp) / name).read_bytes() for name in ("figure.pdf", "figure.png")}
        files["sources.json"] = json_bytes({
            "version": 1, "upstream_commit": REVISION, "spec_sha256": sha256(spec_raw),
            "analysis": analysis, "sources": {name: record for name, (_, record) in inputs.items()},
            "registry_sha256": sha256(registry_raw),
            "renderer_sha256": sha256(Path(renderer.__file__).read_bytes()),
            "style_sha256": sha256(Path(paper_figure_style.__file__).read_bytes()),
            "versions": {"matplotlib": matplotlib.__version__, "numpy": np.__version__, "pandas": pd.__version__},
            "rebuild": "python ecg_interpbench_figure.py <figure-spec.json> <new-output-dir> --arial-dir <Arial-font-directory>",
            "outputs": {name: sha256(contents) for name, contents in files.items()},
        })
        save_bundle(args.output_dir, files)
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        print(f"ecg_interpbench_figure: {error}", file=sys.stderr)
        return 2
    print(args.output_dir.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
