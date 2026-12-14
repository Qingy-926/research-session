"""Render binomial proportions and marginal Wilson intervals from a count table."""

import argparse
import csv
import io
import json
import math
import sys
from pathlib import Path

from research_session.core.fs import sha256_bytes


def read_counts(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    if reader.fieldnames != ["label", "successes", "total"]:
        raise ValueError("expected CSV columns label,successes,total")
    rows = []
    labels = set()
    z = 1.959963984540054
    for line, row in enumerate(reader, 2):
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"line {line}: expected three columns")
        label = row["label"].strip()
        if not label or label in labels:
            raise ValueError(f"line {line}: labels must be nonempty and unique")
        try:
            successes, total = int(row["successes"]), int(row["total"])
        except ValueError as error:
            raise ValueError(f"line {line}: counts must be integers") from error
        if not 0 <= successes <= total or total == 0:
            raise ValueError(f"line {line}: expected total > 0 and 0 <= successes <= total")
        p = successes / total
        scale = 1 + z**2 / total
        center = (p + z**2 / (2 * total)) / scale
        half_width = z * math.sqrt((p * (1 - p) + z**2 / (4 * total)) / total) / scale
        rows.append({"label": label, "successes": successes, "total": total,
                     "proportion": p, "wilson_95": [min(p, center - half_width),
                                                     max(p, center + half_width)]})
        labels.add(label)
    if not rows:
        raise ValueError("at least one count row is required")
    return rows


def render_figures(rows, axis_label, dpi, width_in):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.ticker import MaxNLocator

    labels = [f'{row["label"]} ({row["successes"]}/{row["total"]})' for row in rows]
    # Print settings adapted from K-Dense's publication.mplstyle (MIT), see THIRD_PARTY_NOTICES.md.
    style = {
        "figure.facecolor": "white", "axes.facecolor": "white",
        "font.family": "sans-serif", "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
        "font.size": 8, "axes.labelsize": 8, "axes.linewidth": 0.6,
        "axes.spines.top": False, "axes.spines.right": False,
        "xtick.labelsize": 7, "ytick.labelsize": 7,
        "xtick.major.width": 0.6, "ytick.major.width": 0.6,
        "pdf.fonttype": 42, "svg.fonttype": "none", "svg.hashsalt": "research-session",
        "text.parse_math": False,
    }
    height_in = max(1.65, 0.65 + 0.33 * len(rows))
    with plt.rc_context(style):
        fig, ax = plt.subplots(figsize=(width_in, height_in), layout="constrained")
        try:
            positions = range(len(rows))
            for position, row in enumerate(rows):
                value = row["proportion"]
                lower, upper = row["wilson_95"]
                name = position + 1
                estimate, caps, (interval,) = ax.errorbar(
                    value, position, fmt="o", color="#202020", capsize=2.5,
                    markersize=3.8, elinewidth=0.9, xerr=[[value - lower], [upper - value]],
                )
                estimate.set_gid(f"estimate-{name}")
                interval.set_gid(f"interval-{name}")
                for side, cap in zip(("lower", "upper"), caps, strict=False):
                    cap.set_gid(f"interval-{name}-{side}-cap")
            for name, label in enumerate(ax.set_yticks(positions, labels), 1):
                label.label1.set_gid(f"label-{name}")
            ax.invert_yaxis()
            ax.set(xlim=(0, 1), ylim=(len(rows) - 0.5, -0.5), xlabel=axis_label)
            ax.xaxis.set_major_locator(MaxNLocator(nbins=5))
            ax.set_axisbelow(True)
            ax.grid(axis="x", color="#dedede", linewidth=0.45)
            rendered = {}
            for extension, metadata in (("pdf", {"CreationDate": None}),
                                        ("svg", {"Date": None}), ("png", {})):
                buffer = io.BytesIO()
                fig.savefig(buffer, format=extension, dpi=dpi, metadata=metadata)
                rendered[f"figure.{extension}"] = buffer.getvalue()
            return rendered, matplotlib.__version__
        finally:
            plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("counts", type=Path, help="UTF-8 CSV: label,successes,total")
    parser.add_argument("output_dir", type=Path, help="new directory for the figure bundle")
    parser.add_argument("--axis-label", required=True)
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--width-in", type=float, default=6.5, help="final figure width in inches")
    args = parser.parse_args(argv)
    try:
        if not args.axis_label.strip() or args.dpi <= 0:
            raise ValueError("a nonempty axis label and positive DPI are required")
        if not math.isfinite(args.width_in) or args.width_in <= 0:
            raise ValueError("figure width must be finite and positive")
        if args.output_dir.exists():
            raise ValueError(f"output already exists: {args.output_dir}")
        raw = args.counts.read_bytes()
        rows = read_counts(raw)
        files, version = render_figures(rows, args.axis_label, args.dpi, args.width_in)
        metadata = {"source_sha256": sha256_bytes(raw), "axis_label": args.axis_label,
                    "dpi": args.dpi, "width_in": args.width_in, "matplotlib": version, "rows": rows,
                    "figures": {name: sha256_bytes(data) for name, data in files.items()}}
        args.output_dir.mkdir(parents=True, exist_ok=False)
        for name, data in {"counts.csv": raw, **files}.items():
            (args.output_dir / name).write_bytes(data)
        (args.output_dir / "figure-data.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (ImportError, OSError, ValueError, OverflowError) as error:
        print(f"research_figure: {error}", file=sys.stderr)
        return 2
    print(args.output_dir.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
