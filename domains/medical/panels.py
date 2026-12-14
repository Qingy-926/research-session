"""Render source-bound, precomputed medical results from a JSON figure spec."""

import argparse
import csv
import io
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

from research_session.core.fs import sha256_bytes as sha256
from research_session.figures.bundle import (
    json_bytes,
    object_at,
    preview_png,
    print_style,
    real_at,
    save_bundle,
    text_at,
)

SENSOR = {"sensor-timeseries", "sensor-calibration", "sensor-drift", "sensor-repeatability"}
AI = {"roc", "pr", "calibration", "confusion"}
KINDS = SENSOR | AI | {"bland-altman"}
STYLES = (
    ("#1f6780", "o", "-"), ("#a54834", "s", "--"), ("#365c46", "^", "-."),
    ("#635486", "D", ":"), ("#785722", "v", "--"), ("#343b49", "P", "-."),
)
LOGICAL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}\Z")
PRIVATE_TEXT = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\|[\\/](?:Users|home|mnt)[\\/]|(?:^|[\s\"'])/[^/\s]|"
    r"\b\d{4}-\d{2}-\d{2}\b|[\r\n])", re.IGNORECASE,
)


def fields(data, key, *names):
    for name in names:
        text_at(data.get(name), f"{key}.{name}")


def logical_id(value, field):
    text_at(value, field)
    if not LOGICAL_ID.fullmatch(value) or PRIVATE_TEXT.search(value) or ".." in value.split("/"):
        raise ValueError(f"{field}: use a logical identifier")
    return value


def choice(value, values, field):
    if not isinstance(value, str) or value not in values:
        raise ValueError(f"{field}: expected one of {', '.join(sorted(values))}")
    return value


def fraction(value, field) -> float:
    if not 0 <= real_at(value, field) <= 1:
        raise ValueError(f"{field}: expected a value between 0 and 1")
    return value


def validate_analysis(panel, key):
    kind = choice(panel.get("kind"), KINDS, f"{key}.kind")
    name = f"{key}.analysis"
    data = object_at(panel.get("analysis"), name)
    fields(data, name, "population", "denominator", "exclusions")
    interval = object_at(data.get("interval"), f"{name}.interval")
    status = choice(interval.get("status"), {"shown", "not_shown", "not_applicable"}, f"{name}.interval.status")
    if status == "shown":
        fields(interval, f"{name}.interval", "method", "source")
        if not 0 < fraction(interval.get("level"), f"{name}.interval.level") < 1:
            raise ValueError(f"{name}.interval.level: expected an open-unit fraction")
        if kind == "confusion":
            raise ValueError(f"{name}.interval.status: confusion cells have no interval overlay")
    if kind in SENSOR:
        fields(data, name, "participant", "device", "time", "time_basis", "calibration",
               "grouping", "repeated_measure", "aggregation")
    elif kind == "bland-altman":
        fields(data, name, "pair_unit", "pairing_rule", "difference", "method", "limits_source")
        design = choice(data.get("design"), {"independent", "repeated", "clustered"}, f"{name}.design")
        if design != "independent":
            fields(data, name, "cluster_unit")
        lower, bias, upper = (real_at(data.get(field), f"{name}.{field}")
                              for field in ("lower", "bias", "upper"))
        if not lower <= bias <= upper:
            raise ValueError(f"{name}: require lower <= bias <= upper")
    else:
        fields(data, name, "test_set", "observation_unit", "positive_class", "averaging")
        fraction(data.get("prevalence"), f"{name}.prevalence")
        denominator = data.get("prevalence_denominator")
        if type(denominator) is not int or denominator <= 0:
            raise ValueError(f"{name}.prevalence_denominator: expected a positive integer")
        threshold = object_at(data.get("threshold"), f"{name}.threshold")
        status_threshold = choice(threshold.get("status"), {"shown", "not_shown", "not_applicable"},
                                  f"{name}.threshold.status")
        if status_threshold == "shown":
            real_at(threshold.get("value"), f"{name}.threshold.value")
            fields(threshold, f"{name}.threshold", "rule", "source_dataset")
            if kind in {"roc", "pr", "calibration"}:
                fraction(threshold.get("x"), f"{name}.threshold.x")
                fraction(threshold.get("y"), f"{name}.threshold.y")
        if kind == "calibration":
            fields(data, name, "binning")
        if kind == "confusion":
            if status_threshold == "not_shown":
                raise ValueError(f"{name}.threshold.status: supply threshold provenance or declare not_applicable")
            if status_threshold == "not_applicable":
                fields(threshold, f"{name}.threshold", "rule")
            fields(data, name, "normalization")
            labels = data.get("labels")
            if not isinstance(labels, list) or len(labels) < 2:
                raise ValueError(f"{name}.labels: give ordered class labels")
            for label in labels:
                text_at(label, f"{name}.labels")
            if len(set(labels)) != len(labels) or data["positive_class"] not in labels:
                raise ValueError(f"{name}.labels: labels must be unique and contain the positive class")
        if status_threshold != "shown" and set(threshold) & {"value", "source_dataset", "x", "y"}:
            raise ValueError(f"{name}.threshold.status: conflicting declared threshold values")
    return kind, data


def read_table(raw, kind, analysis, field):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    bounds = {"lower", "upper"} if analysis["interval"]["status"] == "shown" else set()
    columns = {"actual", "predicted", "value"} if kind == "confusion" else {"x", "y"}
    optional = {"series"} if kind != "confusion" else set()
    header = reader.fieldnames or []
    if (not columns | bounds <= set(header) or len(header) != len(set(header))
            or set(header) - columns - optional - bounds):
        raise ValueError(f"{field}: expected {', '.join(sorted(columns | bounds))}"
                         + (" with optional series" if optional else ""))
    rows = []
    for index, fields in enumerate(reader, 2):
        row: dict = dict(fields)
        location = f"{field} row {index}"
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"{location}: wrong number of columns")
        for name in (columns | bounds) - {"actual", "predicted"}:
            try:
                row[name] = float(row[name])
            except ValueError:
                raise ValueError(f"{location}.{name}: expected a number") from None
            real_at(row[name], f"{location}.{name}")
        if bounds and row["lower"] > row["upper"]:
            raise ValueError(f"{location}: interval lower exceeds upper")
        if kind in AI - {"confusion"}:
            for name in {"x", "y"} | bounds:
                fraction(row[name], f"{location}.{name}")
        if kind == "confusion" and row["value"] < 0:
            raise ValueError(f"{location}.value: expected nonnegative cell")
        if "series" in row:
            text_at(row["series"], f"{location}.series")
        rows.append(row)
    if not rows:
        raise ValueError(f"{field}: at least one row is required")
    if kind == "confusion":
        labels = analysis["labels"]
        cells = {(row["actual"], row["predicted"]) for row in rows}
        if len(cells) != len(rows) or cells != {(a, p) for a in labels for p in labels}:
            raise ValueError(f"{field}: expected exactly one supplied value for each ordered class pair")
    return rows


def read_panel(item, index, base, share, include):
    key = f"panels[{index}]"
    item = object_at(item, key)
    kind, analysis = validate_analysis(item, key)
    axes = object_at(item.get("axes"), f"{key}.axes")
    fields(axes, f"{key}.axes", "x", "y", "x_unit", "y_unit")
    title = item.get("title")
    if title is not None:
        text_at(title, f"{key}.title")
    source = object_at(item.get("source"), f"{key}.source")
    for field in ("id", "result_id"):
        logical_id(source.get(field), f"{key}.source.{field}")
    command = text_at(source.get("command"), f"{key}.source.command")
    if PRIVATE_TEXT.search(command):
        raise ValueError(f"{key}.source.command: use a portable command with logical placeholders")
    classification = choice(source.get("classification"), {"restricted", "aggregate", "deidentified"},
                            f"{key}.source.classification")
    if share or include:
        if classification == "restricted":
            raise ValueError(f"{key}.source.classification: restricted content stays in a controlled environment")
        logical_id(source.get("approval"), f"{key}.source.approval")
    expected = source.get("sha256")
    if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise ValueError(f"{key}.source.sha256: expected a lowercase SHA-256")
    path = base / text_at(source.get("table"), f"{key}.source.table")
    try:
        raw = path.read_bytes()
    except OSError:
        raise ValueError(f"{key}.source.table: could not read the referenced table") from None
    if sha256(raw) != expected:
        raise ValueError(f"{key}.source.sha256: referenced table changed")
    rows = read_table(raw, kind, analysis, f"{key}.source.table")
    visible = [*(axes[field] for field in ("x", "y", "x_unit", "y_unit")), title or "",
               *(row.get("series", "") for row in rows)]
    if kind == "confusion":
        visible.extend(analysis["labels"])
    if (share or include) and any(isinstance(value, str) and PRIVATE_TEXT.search(value) for value in visible):
        raise ValueError(f"{key}: remove private paths or absolute dates from display labels")
    record = {field: source[field] for field in ("id", "result_id", "sha256", "command", "classification")}
    if share or include:
        record["approval"] = source["approval"]
    return kind, analysis, axes, title, rows, raw, record


def draw_confusion(ax, rows, analysis, panel_id):
    labels = analysis["labels"]
    cells = {(row["actual"], row["predicted"]): row["value"] for row in rows}
    values = [[cells[actual, predicted] for predicted in labels] for actual in labels]
    upper = max(max(row) for row in values)
    from matplotlib import colormaps
    from matplotlib.colors import Normalize
    from matplotlib.patches import Rectangle

    color = colormaps["Blues"]
    scale = Normalize(0, upper or 1)
    for index, row in enumerate(values):
        for column, value in enumerate(row):
            patch = Rectangle((column - 0.5, index - 0.5), 1, 1, facecolor=color(scale(value)),
                              edgecolor="white", linewidth=0.8)
            patch.set_gid(f"{panel_id}-cell-{index + 1}-{column + 1}")
            ax.add_patch(patch)
            ax.text(column, index, f"{value:g}", ha="center", va="center",
                    color="white" if scale(value) > 0.6 else "#1d2939", weight="semibold")
    ax.set(xlim=(-0.5, len(labels) - 0.5), ylim=(len(labels) - 0.5, -0.5), aspect="equal")
    ax.set_xticks(range(len(labels)), labels)
    ax.set_yticks(range(len(labels)), labels)


def draw_series(ax, kind, rows, analysis, panel_id):
    series = defaultdict(list)
    for row in rows:
        series[row.get("series")].append(row)
    if len(series) > len(STYLES):
        raise ValueError(f"{panel_id}: split more than {len(STYLES)} series across panels")
    for index, (label, points) in enumerate(series.items(), 1):
        color, marker, line = STYLES[index - 1]
        x = [point["x"] for point in points]
        y = [point["y"] for point in points]
        scatter = kind in {"bland-altman", "sensor-calibration", "sensor-repeatability"}
        artist, = ax.plot(x, y, color=color, linestyle="none" if scatter else line,
                          marker=marker if scatter or len(points) <= 25 else None,
                          markersize=3.5, linewidth=1.2, label=label)
        artist.set_gid(f"{panel_id}-series-{index}")
        if analysis["interval"]["status"] == "shown":
            lower = [point["lower"] for point in points]
            upper = [point["upper"] for point in points]
            if scatter:
                band = ax.vlines(x, lower, upper, color=color, linewidth=0.8)
            else:
                band = ax.fill_between(x, lower, upper, color=color, alpha=0.15)
            band.set_gid(f"{panel_id}-interval-{index}")
    if kind == "bland-altman":
        for field, label, style in (("bias", "Bias", "-"), ("lower", "Lower LoA", "--"),
                                    ("upper", "Upper LoA", "--")):
            value = analysis[field]
            mark = ax.axhline(value, color="#485364", linestyle=style, linewidth=0.85)
            mark.set_gid(f"{panel_id}-{field}")
            ax.annotate(f"{label} {value:g}", (1, value), xycoords=ax.get_yaxis_transform(),
                        xytext=(-4, 2), textcoords="offset points", ha="right", va="bottom",
                        fontsize=6.5, bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.4})
        ax.margins(y=0.11)
    if kind in AI:
        if kind in {"roc", "calibration"}:
            ax.plot([0, 1], [0, 1], ":", color="#748091", linewidth=0.85)
        if kind == "pr":
            ax.axhline(analysis["prevalence"], color="#748091", linestyle=":", linewidth=0.85,
                       label=f"Prevalence {analysis['prevalence']:.1%}")
        ax.set(xlim=(0, 1), ylim=(0, 1))
        threshold = analysis["threshold"]
        if threshold["status"] == "shown":
            mark, = ax.plot(threshold["x"], threshold["y"], marker="x", color="#a22f24",
                            linestyle="none", label=f"Threshold {threshold['value']:g}")
            mark.set_gid(f"{panel_id}-threshold")
    if ax.get_legend_handles_labels()[0]:
        ax.legend(frameon=False, fontsize=6.5, loc="best")
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#e4e8ec", linewidth=0.5)


def render(panels, width, columns, *, preview=False):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    rows = math.ceil(len(panels) / columns)
    with plt.rc_context(print_style()):
        fig, axes = plt.subplots(rows, columns, squeeze=False, layout="constrained",
                                 figsize=(width, rows * max(2.15, width / columns * 0.73)))
        try:
            for index, (kind, analysis, labels, title, points, _, _) in enumerate(panels):
                ax = axes.flat[index]
                panel_id = f"panel-{index + 1}"
                ax.set_gid(panel_id)
                if kind == "confusion":
                    draw_confusion(ax, points, analysis, panel_id)
                else:
                    draw_series(ax, kind, points, analysis, panel_id)
                if len(panels) > 1:
                    ax.set_title(chr(65 + index), loc="left", weight="bold")
                if title:
                    ax.set_title(title)
                for axis in ("x", "y"):
                    label = labels[axis]
                    unit = labels[f"{axis}_unit"]
                    label = label if unit == "1" else f"{label} ({unit})"
                    if axis == "x" and kind == "confusion" and analysis["threshold"]["status"] == "shown":
                        label += f"\nThreshold {analysis['threshold']['value']:g}"
                    getattr(ax, f"set_{axis}label")(label)
            for ax in list(axes.flat)[len(panels):]:
                ax.remove()
            if preview:
                return preview_png(fig), matplotlib.__version__
            files = {}
            for extension, metadata in (("svg", {"Date": None}), ("pdf", {"CreationDate": None})):
                buffer = io.BytesIO()
                fig.savefig(buffer, format=extension, metadata=metadata)
                files[f"figure.{extension}"] = buffer.getvalue()
            return files, matplotlib.__version__
        finally:
            plt.close(fig)


def bundle_outputs(script, names):
    required = {'figure.pdf', 'figure.svg'}
    if script != 'medical_figure.py':
        raise ValueError('sources.json: unknown panel renderer')
    return required <= names and all(re.fullmatch(r'panel-[1-8]\.csv', name) for name in names - required)


def build_bundle(spec_path, output_dir, *, share=False, include_tables=False, preview=False, pptx=False):
    if pptx:
        raise ValueError('--pptx is not supported for medical panel specs; use the PDF/SVG bundle')
    if output_dir.exists():
        raise ValueError("output directory already exists")
    if preview and (share or include_tables):
        raise ValueError("medical previews are local only and cannot include tables")
    spec_raw = spec_path.read_bytes()
    spec = object_at(json.loads(spec_raw), "spec")
    if type(spec.get("version")) is not int or spec["version"] != 1:
        raise ValueError("version: expected 1")
    panels = spec.get("panels")
    if not isinstance(panels, list) or not 1 <= len(panels) <= 8:
        raise ValueError("panels: expected one to eight panels")
    width = real_at(spec.get("width_in", 6.5), "width_in")
    columns = spec.get("columns", 1 if len(panels) == 1 else 2)
    if type(columns) is not int or not 1 <= columns <= len(panels) or width > 16 or width / columns < 2.25:
        raise ValueError("layout: require a valid column count and 2.25 inches per column, up to 16 inches")
    panels = [read_panel(item, index, spec_path.parent, share, include_tables)
              for index, item in enumerate(panels)]
    files, version = render(panels, width, columns, preview=preview)
    if not preview:
        entries = []
        for index, (kind, _, _, _, _, raw, record) in enumerate(panels, 1):
            entry = {"kind": kind, **record}
            if include_tables:
                name = f"panel-{index}.csv"
                files[name] = raw
                entry["bundle_table"] = name
            entries.append(entry)
        rebuild = "python medical_figure.py <controlled-figure-spec.json> <new-output-dir>"
        if share:
            rebuild += " --share"
        if include_tables:
            rebuild += " --include-tables"
        files["sources.json"] = json_bytes({
            "version": 1, "distribution": "approved-share" if share else "controlled",
            "spec_sha256": sha256(spec_raw), "width_in": width, "columns": columns,
            "matplotlib": version, "rebuild": rebuild, "panels": entries,
            "outputs": {name: sha256(raw) for name, raw in files.items()},
        })
    save_bundle(output_dir, files)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output_dir", type=Path, help="new directory in the intended distribution environment")
    parser.add_argument("--share", action="store_true", help="require individually approved shareable panels")
    parser.add_argument("--include-tables", action="store_true", help="include individually approved display tables")
    args = parser.parse_args(argv)
    try:
        build_bundle(args.spec, args.output_dir, share=args.share, include_tables=args.include_tables)
    except (OSError, ValueError, OverflowError, ImportError, csv.Error) as error:
        print(f"medical_figure: {error}", file=sys.stderr)
        return 2
    print(args.output_dir.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
