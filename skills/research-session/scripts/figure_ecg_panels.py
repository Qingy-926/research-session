"""Render calibrated ECG panels from explicit traces and fiducial tables."""

import math
from pathlib import Path

from matplotlib import pyplot as plt
from matplotlib.ticker import MultipleLocator


def ecg_grid(ax, colors):
    for axis, minor, major in ((ax.xaxis, .04, .2), (ax.yaxis, .1, .5)):
        axis.set_minor_locator(MultipleLocator(minor))
        axis.set_major_locator(MultipleLocator(major))
        axis.set_tick_params(which="minor", length=0)
    ax.grid(which="minor", color=colors.get("grid_minor", "#efdfdf"), linewidth=.23)
    ax.grid(which="major", color=colors["grid"], linewidth=.47)


def render_panels(spec, style, *, read_csv, series_values, real, text, obj):
    mode = spec["mode"]
    items = spec.get("panels")
    if not isinstance(items, list) or not items or (mode == "stages" and len(items) != 3):
        raise ValueError("panels: expected a nonempty list (exactly three for stages)")
    unit = text(spec.get("unit"), "unit")
    if spec.get("ecg_grid") and unit != "mV":
        raise ValueError("ecg_grid: expected amplitudes in mV")
    width = real(spec.get("width_in", style["canvas"]["width_in"]), "width_in")
    height = real(spec.get("height_in", .65 + 1.05 * len(items)), "height_in")
    base = Path(spec["_base"])
    colors = style["colors"]
    traces = []
    for i, raw in enumerate(items):
        item = obj(raw, f"panels[{i}]")
        field = text(item.get("amplitude", "amplitude_mV"), "amplitude")
        rows = read_csv(base / text(item.get("csv"), "panel.csv"), ["time_s", field])
        times, values = series_values(rows, "time_s"), series_values(rows, field)
        if (len(times) < 2 or not all(map(math.isfinite, times + values))
                or any(b <= a for a, b in zip(times, times[1:]))):
            raise ValueError("panel.csv: need finite amplitudes and strictly increasing times")
        if mode == "stages" and traces and times != traces[0][0]:
            raise ValueError("stages: all panels must share the exact time samples")
        annotations = []
        if item.get("annotations"):
            rows = read_csv(base / text(item["annotations"], "panel.annotations"),
                            ["sample", "label", "kind", "dx_pt", "dy_pt"])
            for row in rows:
                sample = int(row["sample"])
                kind = row["kind"]
                dx, dy = float(row["dx_pt"]), float(row["dy_pt"])
                if (not 0 <= sample < len(times) or kind not in ("line", "marked", "estimated")
                        or not all(map(math.isfinite, (dx, dy)))):
                    raise ValueError("panel.annotations: invalid sample, kind or text offset")
                annotations.append((sample, row["label"], kind, dx, dy))
        traces.append((times, values, text(item.get("label"), "panel.label"), annotations))
    fig, axes = plt.subplots(len(traces), 1, figsize=(width, height), layout="constrained",
                             sharex=True, sharey=spec.get("shared_amplitude", True), squeeze=False)
    for ax, (times, values, label, annotations) in zip(axes[:, 0], traces):
        if spec.get("ecg_grid"):
            ecg_grid(ax, colors)
        ax.plot(times, values, linewidth=.76, color=colors["ink"], zorder=3)
        ax.set_title(label, loc="left", fontsize=style["font"]["title"], pad=4)
        for sample, annotation, kind, dx, dy in annotations:
            x, y = times[sample], values[sample]
            if kind == "line":
                ax.axvline(x, color=colors["accent"][0], linewidth=.55, linestyle="--", zorder=2)
                continue
            ax.scatter([x], [y], marker="o" if kind == "marked" else "s", s=10,
                       color=colors["accent"][0], facecolors="white" if kind == "estimated" else None,
                       linewidths=.7, zorder=4)
            if annotation:
                ax.annotate(annotation, (x, y), (dx, dy), textcoords="offset points",
                            ha="center", va="bottom" if dy >= 0 else "top",
                            fontsize=style["font"]["small"], color=colors["ink"],
                            arrowprops={"arrowstyle": "-", "lw": .5, "color": colors["muted"],
                                        "shrinkA": 1.8, "shrinkB": 2.8}, zorder=5)
        if "ylim" in spec:
            ax.set_ylim(*spec["ylim"])
    if spec.get("ecg_grid"):
        # Keep every major grid line while labeling only selected time ticks.
        tick_step = real(spec.get("time_tick_s", 1), "time_tick_s")
        if tick_step <= 0 or not math.isclose(tick_step / .2, round(tick_step / .2)):
            plt.close(fig)
            raise ValueError("time_tick_s: expected a positive multiple of 0.2")
        axes[-1, 0].xaxis.set_major_formatter(
            lambda x, _: f"{x:g}" if abs(x) < 1e-12 or math.isclose(x / tick_step, round(x / tick_step), abs_tol=1e-8) else ""
        )
    axes[-1, 0].set_xlim(min(t[0][0] for t in traces), max(t[0][-1] for t in traces))
    axes[-1, 0].set_xlabel("Time (s)")
    if spec.get("shared_amplitude", True):
        fig.supylabel(f"Amplitude ({unit})", fontsize=style["font"]["size"])
    else:
        for ax in axes[:, 0]:
            ax.set_ylabel(unit)
    if spec.get("note"):
        fig.supxlabel(text(spec["note"], "note"), fontsize=style["font"]["small"], color=colors["note"])
    return fig, {"width_in": width, "height_in": height}
