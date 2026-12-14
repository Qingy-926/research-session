"""Render tabular metrics and compact diagrams for the ECG template catalog."""

import math
from pathlib import Path

from matplotlib import pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.ticker import MaxNLocator


def _size(spec, style, real):
    width = real(spec.get("width_in", style["canvas"]["width_in"]), "width_in")
    height = real(spec.get("height_in", style["canvas"]["height_in"]), "height_in")
    if min(width, height) <= 0:
        raise ValueError("width_in and height_in must be positive")
    return width, height


def _array(value, field):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{field}: expected a nonempty list")
    return value


def render_eer(spec, style, *, read_csv, series_values, text, real, obj):
    """Plot explicit EER values; no threshold fitting or aggregation is performed."""
    grouped = spec["template"] == "eer-bars"
    size = _size(spec, style, real)
    data_path = Path(spec["_base"]) / text(spec.get("csv"), "csv")
    x_field = text(spec.get("x"), "x")
    series = [obj(entry, "series entry") for entry in _array(spec.get("series"), "series")]
    columns = [text(item.get("column"), "series.column") for item in series]
    labels = [text(item.get("label"), "series.label") for item in series]
    if len(set(columns)) != len(columns) or len(set(labels)) != len(labels):
        raise ValueError("series: columns and labels must be unique")
    unit = spec.get("input_unit")
    if unit not in ("fraction", "percent"):
        raise ValueError("input_unit: expected fraction or percent")
    rows = read_csv(data_path, [x_field, *columns])
    if not rows:
        raise ValueError(f"{data_path.name}: expected at least one data row")
    if grouped:
        categories = [text(row[x_field], x_field) for row in rows]
        if len(set(categories)) != len(categories):
            raise ValueError(f"{x_field}: group labels must be unique")
        x = list(range(len(categories)))
    else:
        x = series_values(rows, x_field)
        if not all(map(math.isfinite, x)) or any(b <= a for a, b in zip(x, x[1:], strict=False)):
            raise ValueError(f"{x_field}: expected finite, strictly increasing numeric values")
        categories = [f"{value:g}" for value in x]
    raw_values = [series_values(rows, column) for column in columns]
    limit = 1 if unit == "fraction" else 100
    if any(not 0 <= value <= limit for values in raw_values for value in values):
        raise ValueError(f"{data_path.name}: EER {unit} must lie in [0, {limit}]")
    values_by_series = [[value * (100 / limit) for value in values] for values in raw_values]
    axis_labels = obj(spec.get("labels", {}), "labels")
    xlabel = text(axis_labels.get("x", x_field), "labels.x")
    title = text(spec["title"], "title") if "title" in spec else None

    fig, ax = plt.subplots(figsize=size, layout="constrained")
    colors = style["colors"]["accent"]
    markers = style["markers"]
    lines = style["linestyles"]
    hatches = (None, "///", "\\\\", "xx", "...", "++")
    bar_width = .76 / len(series)
    for index, (values, label) in enumerate(zip(values_by_series, labels, strict=False)):
        color = colors[index % len(colors)]
        if grouped:
            offset = (index - (len(series) - 1) / 2) * bar_width
            hatch = hatches[index % len(hatches)]
            ax.bar([value + offset for value in x], values, bar_width, label=label,
                   edgecolor=color, color=style["colors"]["panel"] if hatch else color,
                   hatch=hatch, linewidth=style["line"]["axis"])
        else:
            ax.plot(x, values, label=label, color=color, marker=markers[index % len(markers)],
                    linestyle=lines[index % len(lines)], linewidth=.9, markersize=3.4)
    ax.set_xticks(x, categories)
    ax.set(xlabel=xlabel, ylabel=text(axis_labels.get("y", "EER (%)"), "labels.y"),
           ylim=(0, max(max(map(max, values_by_series)) * 1.24, 1)))
    if title:
        ax.set_title(title, loc="left")
    fig.legend(loc="outside lower center", frameon=False, fontsize=style["font"]["small"])
    ax.grid(axis="y", color=style["colors"]["grid"], linewidth=style["line"]["grid"])
    ax.set_axisbelow(True)
    return fig, dict(zip(("width_in", "height_in"), size, strict=False))


def _matrix(spec, style, size, text):
    rows = _array(spec.get("cells"), "cells")
    columns = len(_array(rows[0], "cells[0]"))
    if any(not isinstance(row, list) or len(row) != columns for row in rows):
        raise ValueError("cells: expected a rectangular matrix")
    labels = [[str(cell) if type(cell) in (int, float) and math.isfinite(cell) else text(cell, "cell")
               for cell in row] for row in rows]
    highlights = spec.get("highlights", [])
    if not isinstance(highlights, list):
        raise ValueError("highlights: expected a list of [row, column] pairs")
    for item in highlights:
        if (not isinstance(item, list) or len(item) != 2 or any(type(index) is not int for index in item)
                or not 0 <= item[0] < len(rows) or not 0 <= item[1] < columns):
            raise ValueError("highlights: expected zero-based [row, column] positions inside cells")
    title = text(spec["title"], "title") if "title" in spec else None

    fig, ax = plt.subplots(figsize=size, layout="constrained")
    colors = style["colors"]
    cell_texts = []
    for row, labels_row in enumerate(labels):
        for col, label in enumerate(labels_row):
            ax.add_patch(Rectangle((col, row), 1, 1, fill=False, lw=style["line"]["axis"],
                                   edgecolor=colors["muted"]))
            cell_texts.append(ax.text(col + .5, row + .5, label, ha="center", va="center"))
    for row, col in highlights:
        ax.add_patch(Rectangle((col + .09, row + .09), .82, .82, fill=False, lw=.75,
                               edgecolor=colors["accent"][0]))
    ax.set(xlim=(-.03, columns + .03), ylim=(len(rows) + .03, -.03), aspect="equal", xticks=[], yticks=[])
    ax.set_axis_off()
    if title:
        ax.set_title(title)
    fig.canvas.draw()
    a, b = ax.transData.transform(((0, 0), (1, 1)))
    if any(box.width > (b[0] - a[0]) * .82 or box.height > (a[1] - b[1]) * .82
           for box in (artist.get_window_extent() for artist in cell_texts)):
        plt.close(fig)
        raise ValueError("cells: a label does not fit; shorten it or increase the figure size")
    return fig


def _trace(path, read_csv, series_values):
    rows = read_csv(path, ["time_s", "amplitude_mV"])
    times, values = (series_values(rows, field) for field in ("time_s", "amplitude_mV"))
    if (len(times) < 2 or not all(map(math.isfinite, times + values))
            or any(b <= a for a, b in zip(times, times[1:], strict=False))):
        raise ValueError(f"{path.name}: need finite amplitudes and strictly increasing times")
    return times, values


def _limits(value, field, real):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{field}: expected two increasing numbers")
    low, high = (real(x, field) for x in value)
    if not low < high:
        raise ValueError(f"{field}: expected two increasing numbers")
    return low, high


def _window_response(spec, signal, values, real):
    mask = spec.get("cells")
    if (not isinstance(mask, list) or len(mask) != 3 or
            any(not isinstance(row, list) or len(row) != 3 or
                any(type(w) is not int or w not in (0, 1) for w in row) for row in mask)):
        raise ValueError("cells: an ECG window requires a binary 3 x 3 mask")
    start = signal.get("window_start")
    view = signal.get("view", [0, len(values) - 1])
    if (type(start) is not int or not isinstance(view, list) or len(view) != 2
            or any(type(i) is not int for i in view)
            or not 0 <= view[0] <= start < start + 2 <= view[1] < len(values)):
        raise ValueError("signal: view must contain three consecutive samples starting at window_start")
    low, high = _limits(signal.get("thresholds_mV"), "signal.thresholds_mV", real)
    samples = values[start:start + 3]
    bins = [0 if sample >= high else 2 if sample < low else 1 for sample in samples]
    window = [[int(b == row) for b in bins] for row in range(3)]
    return mask, start, view, (low, high), window, bins


def _window_grid(fig, name, left, values, active, style):
    colors = style["colors"]
    grid = fig.add_axes((left, .31, .122, .49), xlim=(0, 3), ylim=(3, 0), aspect="equal")
    grid.set_axis_off()
    for row in range(3):
        for col in range(3):
            selected = (row, col) in active
            grid.add_patch(Rectangle((col, row), 1, 1, lw=.55, edgecolor=colors["muted"],
                                     facecolor=colors["chart_grid"] if selected else "white"))
            label = grid.text(col + .5, row + .5, str(values[row][col]), ha="center", va="center",
                              fontweight="bold" if selected else "normal")
            label.set_gid(f"{name}-{row}-{col}")
    return grid


def _window_traces(fig, times, values, start, view, limits, style):
    first, last = view
    ink, red = style["colors"]["ink"], style["colors"]["accent"][0]
    small = style["font"]["small"]
    center = times[start + 1]
    near = [max(first, start - 1), min(last, start + 3)]

    context = fig.add_axes((.075, .61, .327, .23))
    context.plot(times[first:last + 1], values[first:last + 1], color=ink, lw=.75, gid="ecg-context")
    context.axvspan(times[near[0]], times[near[1]], facecolor=red, alpha=.17)
    context.axvline(center, color=red, lw=.6)
    context.set_xlim(times[first], times[last])
    context.xaxis.set_major_locator(MaxNLocator(4, prune="both"))

    zoom = fig.add_axes((.075, .17, .327, .23))
    ms = [(t - center) * 1000 for t in times[near[0]:near[1] + 1]]
    zoom.plot(ms, values[near[0]:near[1] + 1], color=ink, lw=.75)
    offset = start - near[0]
    selected_ms = ms[offset:offset + 3]
    zoom.plot(selected_ms, values[start:start + 3], "o", color=red, ms=4, gid="ecg-window-samples")
    zoom.axvspan(selected_ms[0], selected_ms[2], facecolor=red, alpha=.09)
    for limit in limits:
        zoom.axhline(limit, linestyle=":", color=style["colors"]["muted"], lw=.65)
    zoom.set_xticks(selected_ms, [f"{t:.4g}" for t in selected_ms])
    for ax in (context, zoom):
        ax.set_ylabel("mV", fontsize=small, labelpad=1)
        ax.yaxis.set_major_locator(MaxNLocator(2, prune="both"))
        ax.tick_params(labelsize=small, length=2, pad=2)
    fig.text(.075, .89, "(a) ECG context (s)", fontweight="bold")
    fig.text(.075, .45, "3 samples about window center (ms)", fontweight="bold")
    fig.text(.075, .023, "Dotted cutoffs: " + " / ".join(f"{v:g}" for v in limits) + " mV", fontsize=small)


def _window_matrix(spec, style, size, read_csv, series_values, text, real, obj):
    signal = obj(spec["signal"], "signal")
    path = Path(spec["_base"]) / text(signal.get("csv"), "signal.csv")
    times, values = _trace(path, read_csv, series_values)
    mask, start, view, limits, window, bins = _window_response(spec, signal, values, real)
    selected = {(row, col) for col, row in enumerate(bins)}
    product = [[x * w for x, w in zip(x_row, w_row, strict=False)] for x_row, w_row in zip(window, mask, strict=False)]
    terms = [product[row][col] for col, row in enumerate(bins)]
    fig = plt.figure(figsize=size)
    red = style["colors"]["accent"][0]
    small = style["font"]["small"]
    _window_traces(fig, times, values, start, view, limits, style)
    for name, left, heading, cells in (("input", .483, "(b) Binned input", window),
                                       ("mask", .661, "(c) 3 x 3 mask", mask),
                                       ("product", .839, "(d) Cell products", product)):
        fig.text(left + .061, .89, heading, ha="center", fontweight="bold")
        grid = _window_grid(fig, name, left, cells, selected, style)
        if name == "mask":
            grid.add_patch(Rectangle((1, 1), 1, 1, fill=False, lw=1.1, edgecolor=red))
    for row, label in enumerate(("High", "Mid", "Low")):
        fig.text(.476, .555 + (.49 / 3) * (1 - row), label, ha="right", va="center", fontsize=small)
    for x, symbol in ((.633, "\N{MULTIPLICATION SIGN}"), (.811, "=")):
        fig.text(x, .555, symbol, ha="center", va="center", fontsize=12)
    fig.text(.544, .23, "Columns: samples 1-3", ha="center", fontsize=small)
    fig.text(.722, .23, "1 keep, 0 drop", ha="center", fontsize=small)
    fig.text(.900, .23, "Sum of products", ha="center", fontsize=small)
    equation = " + ".join(map(str, terms)) + f" = {sum(terms)}"
    fig.text(.900, .14, equation, ha="center", fontweight="bold")
    if "note" in spec:
        fig.text(.722, .023, text(spec["note"], "note"), ha="center", fontsize=small)
    return fig


def kernel_matrix_layout(spec, style, size, read_csv, series_values, text, real, obj):
    """Resolve the ECG segment, kernel heatmap and response geometry without drawing."""
    signal = obj(spec["signal"], "signal")
    path = Path(spec["_base"]) / text(signal.get("csv"), "signal.csv")
    times, values = _trace(path, read_csv, series_values)
    start = signal.get("window_start")
    view = signal.get("view", [0, len(values) - 1])
    if (type(start) is not int or not isinstance(view, list) or len(view) != 2
            or any(type(i) is not int for i in view)
            or not 0 <= view[0] <= start < start + 2 <= view[1] < len(values)):
        raise ValueError("signal: view must contain three consecutive samples starting at window_start")
    kernel = obj(spec["kernel"], "kernel")
    weights = kernel.get("weights")
    if (not isinstance(weights, list) or len(weights) != 3 or
            any(not isinstance(row, list) or len(row) != 3 for row in weights)):
        raise ValueError("kernel.weights: expected a 3 x 3 matrix")
    weights = [[real(value, "kernel.weights") for value in row] for row in weights]
    rows = kernel.get("rows", ["High", "Mid", "Low"])
    columns = kernel.get("columns", ["s1", "s2", "s3"])
    for key, labels in (("rows", rows), ("columns", columns)):
        if (not isinstance(labels, list) or len(labels) != 3
                or any(not isinstance(label, str) or not label for label in labels)):
            raise ValueError(f"kernel.{key}: expected three nonempty labels")
    response = obj(spec["response"], "response")
    response_values = response.get("values")
    if (not isinstance(response_values, list) or len(response_values) != 3
            or any(not isinstance(value, int | float) or not math.isfinite(value)
                   for value in response_values)):
        raise ValueError("response.values: expected three finite numbers")
    unit = text(response.get("unit", "a.u."), "response.unit")
    note = text(spec["note"], "note") if "note" in spec else None

    width, height = size
    grid_x, grid_y, grid_w, grid_h = 0.420, 0.17, 0.19, 0.62
    side = min(grid_w * width, grid_h * height)
    kernel_box = (grid_x + (grid_w * width - side) / width / 2,
                  grid_y + (grid_h * height - side) / height / 2,
                  side / width, side / height)
    peak = max(abs(value) for row in weights for value in row) or 1
    cells = []
    for row in range(3):
        for col in range(3):
            value = weights[row][col]
            shade = min(.9, max(.2, .55 + .30 * value / peak))
            cells.append({"row": row, "col": col, "value": value, "shade": shade,
                          "text": f"{value:+g}"})
    return {
        "width_in": width, "height_in": height,
        "context": {
            "box": (0.075, 0.26, 0.30, 0.52),
            "times": times[view[0]:view[1] + 1], "values": values[view[0]:view[1] + 1],
            "window": (times[start], times[start + 2], times[start + 1]),
            "xlim": (times[view[0]], times[view[1]]),
        },
        "kernel": {"box": kernel_box, "cells": cells, "rows": rows, "columns": columns},
        "response": {"box": (0.690, 0.22, 0.25, 0.52), "values": list(response_values),
                     "labels": rows, "unit": unit},
        "headings": [(0.055, .92, "(a) ECG segment"), (0.420, .92, "(b) 3 × 3 kernel"),
                     (0.690, .92, "(c) Window response")],
        "window_note": (0.055, .05, "Center line marks the selected window"),
        "note": (0.420, .02, note) if note else None,
    }


def _draw_kernel_matrix(layout, style, size):
    fig = plt.figure(figsize=size)
    colors = style["colors"]
    ink, muted, accent = colors["ink"], colors["muted"], colors["accent"][0]
    small = style["font"]["small"]
    context = fig.add_axes(layout["context"]["box"])
    context.plot(layout["context"]["times"], layout["context"]["values"], color=ink, lw=.7,
                 gid="ecg-context")
    start, end, center = layout["context"]["window"]
    context.axvspan(start, end, facecolor=accent, alpha=.16, lw=0)
    context.axvline(center, color=accent, lw=.7, gid="ecg-window-center")
    context.set_xlim(*layout["context"]["xlim"])
    context.set_ylabel("mV", labelpad=1)
    context.set_xlabel("time (s)", labelpad=1)
    context.tick_params(labelsize=small, length=2, pad=2)
    heading_a, heading_b, heading_c = (item[2] for item in layout["headings"])
    fig.text(0.055, .92, heading_a, fontweight="bold")
    fig.text(*layout["window_note"], fontsize=small, color=muted)

    kernel = layout["kernel"]
    grid_box = fig.add_axes(kernel["box"], xlim=(0, 3), ylim=(3, 0), aspect="equal")
    grid_box.set_axis_off()
    for cell in kernel["cells"]:
        shade = cell["shade"]
        patch = Rectangle((cell["col"], cell["row"]), 1, 1,
                          facecolor=(shade, shade * .9, shade * .9),
                          edgecolor="white", lw=1.2, clip_on=False)
        patch.set_gid(f"kernel-{cell['row']}-{cell['col']}")
        grid_box.add_patch(patch)
        label = grid_box.text(cell["col"] + .5, cell["row"] + .5, cell["text"],
                              ha="center", va="center", fontsize=small,
                              color="white" if shade < .45 else ink)
        label.set_gid(f"kernel-label-{cell['row']}-{cell['col']}")
    fig.text(0.420, .92, heading_b, fontweight="bold")
    if layout["note"]:
        fig.text(*layout["note"], fontsize=small, color=muted)

    response = layout["response"]
    response_axis = fig.add_axes(response["box"])
    positions = [2, 1, 0]
    palette = [accent if value == max(response["values"]) else muted
               for value in response["values"]]
    response_axis.barh(positions, response["values"], color=palette, height=.5)
    response_axis.set_yticks(positions, response["labels"], fontsize=small)
    response_axis.set_xlabel(f"response ({response['unit']})", labelpad=1, fontsize=small)
    response_axis.tick_params(labelsize=small, length=2, pad=2)
    fig.text(0.690, .92, heading_c, fontweight="bold")
    return fig


def _amplitude_limits(spec, traces, real):
    times = traces[0][0]
    if any(other_times != times for other_times, _ in traces[1:]):
        raise ValueError("auth-flow: calibrated traces must share the exact time samples")
    low, high = min(min(v) for _, v in traces), max(max(v) for _, v in traces)
    if "ylim" in spec:
        lower, upper = _limits(spec["ylim"], "ylim", real)
        if low < lower or high > upper:
            raise ValueError("ylim: must contain every calibrated amplitude")
        return lower, upper
    pad = (high - low) * .06 or .1
    return low - pad, high + pad


def stage_trace_geometry(content, bounds, limits, style):
    """Resolve one waveform stage without drawing, for both renderers."""
    times, values = content
    left, right, bottom, top = bounds
    small = style["font"]["small"]
    geometry = {"bounds": [left, right, bottom, top], "normalized": None, "ticks": [],
                "axis": None, "unit": None, "zero_label": None, "duration": None,
                "zero_line": None, "x_range": (times[0], times[-1]), "y_range": (0, 1),
                "points": [], "labels": []}
    if limits is None:
        low, high = min(values), max(values)
        geometry["normalized"] = (left, bottom + 7)
        bottom += 15
    else:
        low, high = limits
        tick_labels = [f"{x:.4g}".replace("-", "\N{MINUS SIGN}") for x in limits]
        axis = left + max(29, max(map(len, tick_labels)) * small * .65 + 5)
        bottom += 16
        top -= 4
        geometry["axis"] = (axis, bottom, top)
        for y, label in zip((bottom, top), tick_labels, strict=False):
            geometry["labels"].append((axis - 5, y, label, "right", "center"))
        geometry["unit"] = (axis - 5, (bottom + top) / 2)
        geometry["unit_label"] = "mV"
        geometry["zero_label"] = (axis, bottom - 8, "0", "left", "top")
        geometry["duration"] = (right, bottom - 8, f"{times[-1] - times[0]:g} s", "right", "top")
        left = axis + 1
        if low < 0 < high:
            geometry["zero_line"] = bottom - low * (top - bottom) / (high - low)
        geometry["y_range"] = (low, high)
    if right - left < 30 or top - bottom < (23 if limits else 10):
        raise ValueError("auth-flow: increase the waveform stage width or height")
    geometry["plot_bounds"] = (left, right, bottom, top)
    flat = high <= low
    if flat:
        low, high = 0, 1
    geometry["y_range"] = (low, high)
    geometry["points"] = [
        (left + (t - times[0]) * (right - left) / (times[-1] - times[0]),
         bottom + (0.5 if flat else (v - low) / (high - low)) * (top - bottom))
        for t, v in zip(times, values, strict=False)]
    geometry["data"] = [(float(t), float(v)) for t, v in zip(times, values, strict=False)]
    return geometry


def _draw_stage_trace(ax, geometry, style):
    small = style["font"]["small"]
    colors = style["colors"]
    if geometry["normalized"]:
        ax.text(*geometry["normalized"], "normalized", va="center", fontsize=small)
    if geometry["axis"]:
        axis, bottom, top = geometry["axis"]
        ax.vlines(axis, bottom, top, lw=.45, color=colors["muted"])
        ax.hlines([bottom, top], axis - 3, axis, lw=.45, color=colors["muted"])
        for x, y, label, horizontal, vertical in geometry["labels"]:
            ax.text(x, y, label, ha=horizontal, va=vertical, fontsize=small)
        ax.text(*geometry["unit"], geometry["unit_label"], ha="right", va="center", fontsize=small)
        zero = geometry["zero_label"]
        ax.text(zero[0], zero[1], zero[2], ha=zero[3], va=zero[4], fontsize=small)
        duration = geometry["duration"]
        ax.text(duration[0], duration[1], duration[2], ha=duration[3], va=duration[4],
                fontsize=small)
        if geometry["zero_line"] is not None:
            ax.hlines(geometry["zero_line"], axis, geometry["bounds"][1], lw=.45,
                      color=colors["muted"], linestyles=":")
    ax.plot([x for x, _ in geometry["points"]], [y for _, y in geometry["points"]],
            lw=.65, color=colors["accent"][0])


def stage_layout(spec, style, size, read_csv, series_values, text, real, obj):
    """Resolve the stage band geometry in points without drawing."""
    auth = spec["template"] == "auth-flow"
    stages = []
    for entry in _array(spec.get("stages"), "stages"):
        stage = obj(entry, "stage")
        title = text(stage.get("title"), "stage.title")
        weight = real(stage.get("weight", 1), "stage.weight")
        if weight <= 0:
            raise ValueError("stage.weight: expected a positive value")
        if "csv" in stage:
            if not auth or "text" in stage:
                raise ValueError("stage.csv: only auth-flow accepts a waveform instead of stage.text")
            path = Path(spec["_base"]) / text(stage["csv"], "stage.csv")
            content = _trace(path, read_csv, series_values)
        else:
            content = text(stage.get("text"), "stage.text")
        stages.append((title, content, weight, stage.get("accent") is True))
    limits = None
    if auth:
        normalize = spec.get("normalize", True)
        if type(normalize) is not bool or (normalize and "ylim" in spec):
            raise ValueError("auth-flow: normalize must be Boolean; ylim requires normalize=false")
        traces = [content for _, content, _, _ in stages if not isinstance(content, str)]
        if not normalize and traces:
            limits = _amplitude_limits(spec, traces, real)
    title = text(spec["title"], "title") if "title" in spec else None
    note = text(spec["note"], "note") if "note" in spec else None
    width, height = (dim * 72 for dim in size)
    gap = 11
    body_top = height - (23 if title else 6)
    body_bottom = 20 if note else 6
    free_width = width - 12 - gap * (len(stages) - 1)
    if free_width <= 0 or body_top - body_bottom < 34:
        raise ValueError("stages: increase width_in or height_in to fit the diagram")
    items = []
    arrows = []
    x = 6
    total_weight = sum(stage[2] for stage in stages)
    for i, (heading, content, weight, accent) in enumerate(stages):
        box_width = free_width * weight / total_weight
        right, left = x + box_width, x + 6
        line_y = body_top - 17
        item = {
            "box": (x, body_bottom, box_width, body_top - body_bottom),
            "heading": heading, "heading_xy": (left, body_top - 9),
            "heading_room": (box_width - 12, 15),
            "rule": (left, right - 6, line_y),
            "accent": accent,
            "text": content if isinstance(content, str) else None,
            "text_xy": (left, (line_y + body_bottom) / 2) if isinstance(content, str) else None,
            "text_room": (box_width - 12, line_y - body_bottom - 5),
            "trace": None,
        }
        if not isinstance(content, str):
            item["trace"] = stage_trace_geometry(
                content, (left, right - 6, body_bottom, line_y - 5), limits, style)
        items.append(item)
        if i < len(stages) - 1:
            mid = (body_bottom + body_top) / 2
            arrows.append(((right + 1, mid), (right + gap - 1, mid)))
        x = right + gap
    return {"width_in": size[0], "height_in": size[1], "width": width, "height": height,
            "title": title, "note": note, "stages": items, "arrows": arrows,
            "limits": limits}


def _draw_stages(layout, style, size):
    width, height = layout["width"], layout["height"]
    fig = plt.figure(figsize=size)
    ax = fig.add_axes((0, 0, 1, 1), xlim=(0, width), ylim=(0, height))
    ax.set_axis_off()
    colors = style["colors"]
    constraints = []
    if layout["title"]:
        label = ax.text(6, height - 10, layout["title"], va="center", fontweight="bold")
        constraints.append((label, width - 12, 19))
    if layout["note"]:
        label = ax.text(6, 9, layout["note"], va="center", fontsize=style["font"]["small"])
        constraints.append((label, width - 12, 16))
    for item in layout["stages"]:
        x, bottom, box_width, box_height = item["box"]
        right = x + box_width
        ax.add_patch(Rectangle((x, bottom), box_width, box_height, fill=False,
                               lw=style["line"]["node"], edgecolor=colors["ink"]))
        if item["accent"]:
            ax.hlines(bottom + box_height, x, right, color=colors["accent"][0], lw=1.2)
        label = ax.text(item["heading_xy"][0], item["heading_xy"][1], item["heading"], va="center", fontweight="bold")
        constraints.append((label, *item["heading_room"]))
        rule_left, rule_right, line_y = item["rule"]
        ax.hlines(line_y, rule_left, rule_right, color=colors["muted"], lw=.45)
        if item["text"] is not None:
            label = ax.text(item["text_xy"][0], item["text_xy"][1], item["text"], va="center",
                            fontsize=style["font"]["small"], linespacing=1.25)
            constraints.append((label, *item["text_room"]))
        else:
            _draw_stage_trace(ax, item["trace"], style)
        if item is not layout["stages"][-1]:
            start, end = layout["arrows"][layout["stages"].index(item)]
            ax.annotate("", end, start, arrowprops={
                "arrowstyle": "-|>", "mutation_scale": 6.5, "lw": style["line"]["arrow"],
                "color": colors["edge"], "shrinkA": 0, "shrinkB": 0})
    fig.canvas.draw()
    for label, allowed_width, allowed_height in constraints:
        box = label.get_window_extent()
        if box.width * 72 / fig.dpi > allowed_width or box.height * 72 / fig.dpi > allowed_height:
            plt.close(fig)
            raise ValueError(f"stages: {label.get_text()!r} does not fit; shorten it or increase the allotted space")
    return fig


def render_diagram(spec, style, *, read_csv, series_values, text, real, obj):
    """Draw an editable matrix or a left-to-right band of stages."""
    size = _size(spec, style, real)
    meta: dict = dict(zip(("width_in", "height_in"), size, strict=False))
    if spec["template"] == "matrix" and "kernel" in spec:
        layout = kernel_matrix_layout(spec, style, size, read_csv, series_values, text, real, obj)
        fig = _draw_kernel_matrix(layout, style, size)
        meta["catalog_layout"] = {"kind": "matrix_kernel", **layout}
    elif spec["template"] == "matrix" and "signal" in spec:
        fig = _window_matrix(spec, style, size, read_csv, series_values, text, real, obj)
    elif spec["template"] == "matrix":
        fig = _matrix(spec, style, size, text)
    else:
        layout = stage_layout(spec, style, size, read_csv, series_values, text, real, obj)
        fig = _draw_stages(layout, style, size)
        meta["catalog_layout"] = {"kind": "stages", **layout}
    return fig, meta
