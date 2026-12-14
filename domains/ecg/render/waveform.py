"""Render one calibrated ECG record and its aligned beat windows."""

from pathlib import Path

from matplotlib import pyplot as plt

from .panels import render_panels


def render_waveform(spec, style, ctx):
    if spec.get("mode") in ("stacked", "stages"):
        return render_panels(spec, style, read_csv=ctx.read_csv, series_values=ctx.series_values,
                             real=ctx.real, text=ctx.text, obj=ctx.obj)
    _, defaults = ctx.template_defaults("ecg-waveform")
    base = Path(spec["_base"])
    signal_spec = ctx.obj(spec.get("signal"), "signal")
    csv_path = base / ctx.text(signal_spec.get("csv"), "signal.csv")
    if not csv_path.exists():
        raise ValueError(f"signal.csv: missing {csv_path.name}")
    time_field = signal_spec.get("time", "time_s")
    amplitude_field = signal_spec.get("amplitude", "amplitude_mV")
    peak_field = signal_spec.get("peak")
    rows = ctx.read_csv(csv_path, [time_field, amplitude_field] + ([peak_field] if peak_field else []))
    times = ctx.series_values(rows, time_field)
    amplitudes = ctx.series_values(rows, amplitude_field)
    if len(times) < 3 or any(b <= a for a, b in zip(times, times[1:], strict=False)):
        raise ValueError("signal.csv: time must be strictly increasing")
    if not spec.get("unit"):
        raise ValueError("unit: a calibrated amplitude unit is required")
    unit = ctx.text(spec["unit"], "unit")
    peaks = [index for index, row in enumerate(rows) if peak_field and row[peak_field].strip() in ("1", "true", "True")]
    if not peaks:
        threshold = max(amplitudes) * 0.6
        spacing = max(1, int(round(0.4 / (times[1] - times[0]))))
        for index in range(1, len(amplitudes) - 1):
            if (amplitudes[index] >= threshold and amplitudes[index] > amplitudes[index - 1]
                    and amplitudes[index] >= amplitudes[index + 1]
                    and (not peaks or index - peaks[-1] >= spacing)):
                peaks.append(index)
    if len(peaks) < 2:
        raise ValueError("signal.csv: fewer than two R peaks were found")
    max_beats = int(spec.get("max_beats", defaults["max_beats"]))
    if max_beats < 1:
        raise ValueError("max_beats: expected a positive integer")
    all_peaks = list(peaks)
    peaks = peaks[:max_beats]
    before = float(spec.get("windows", {}).get("before_s", defaults["before_s"]))
    after = float(spec.get("windows", {}).get("after_s", defaults["after_s"]))
    if before <= 0 or after <= 0:
        raise ValueError("windows: before_s and after_s must be positive")
    dt = (times[-1] - times[0]) / (len(times) - 1)
    before_samples = int(round(before / dt))
    after_samples = int(round(after / dt))
    windows = []
    for peak in peaks:
        if peak - before_samples < 0 or peak + after_samples >= len(times):
            continue
        windows.append((times[peak], amplitudes[peak - before_samples:peak + after_samples + 1],
                        [value - times[peak] for value in times[peak - before_samples:peak + after_samples + 1]]))
    if not windows:
        raise ValueError("signal.csv: no complete beat window fits inside the record")
    mode = spec.get("mode", "both")
    ctx.choice(mode, ("both", "raw", "aligned"), "mode")
    width = ctx.real(spec.get("width_in", style["canvas"]["width_in"]), "width_in")
    columns = min(len(windows), 3 if width >= 6 else 2 if width >= 4.5 else 1)
    rows = (len(windows) + columns - 1) // columns if mode != "raw" else 0
    height = ctx.real(spec.get("height_in", (3.1 if mode == "both" else 1.9)
                                + 1.2 * max(0, rows - 1)), "height_in")
    compact = style["_name"] == "compact"
    heading = {"fontfamily": style["_panel_font"]} if compact else {}
    colors = style["colors"]
    fig = plt.figure(figsize=(width, height), layout="constrained")
    raw_rows = int(mode != "aligned")
    grid = fig.add_gridspec(raw_rows + rows, columns, hspace=0.10,
                            height_ratios=[1.0] * raw_rows + [1.15] * rows)
    raw_ax = fig.add_subplot(grid[0, :]) if raw_rows else None
    labels = spec.get("labels", {})
    accent = colors["accent"]
    if raw_ax is not None:
        raw_ax.plot(times, amplitudes, color=colors["ink"] if compact else accent[0],
                    linewidth=defaults["line_width"], zorder=2)
        peak_style = ({"facecolors": "white", "edgecolors": accent[0], "linewidths": 0.75}
                      if compact else {"color": accent[1]})
        raw_ax.scatter([times[index] for index in all_peaks], [amplitudes[index] for index in all_peaks],
                       s=13 if compact else 9, zorder=3, label="R peak", **peak_style)
        raw_ax.set_xlabel(labels.get("x", "Time (s)"))
        raw_ax.set_ylabel(labels.get("y", f"Amplitude ({unit})"))
        raw_ax.set_xlim(times[0], times[-1])
        raw_ax.set_title("(a) Calibrated signal", loc="left", fontweight="bold",
                         fontsize=style["font"]["title"], color=colors["ink"], **heading)
        raw_legend = ({"loc": "lower right", "bbox_to_anchor": (1, 1), "borderaxespad": 0}
                      if compact and width >= 5 else {"loc": "upper left"})
        raw_ax.legend(frameon=False, fontsize=max(8, style["font"]["small"]), **raw_legend)
    if rows:
        from matplotlib.ticker import MaxNLocator

        first = None
        for index, (_, values, relative) in enumerate(windows):
            row, column = divmod(index, columns)
            beat_ax = fig.add_subplot(grid[raw_rows + row, column], sharex=first, sharey=first)
            if first is None:
                first = beat_ax
                beat_ax.xaxis.set_major_locator(MaxNLocator(nbins=4))
            beat_ax.plot(relative, values, color=colors["ink"], linewidth=defaults["line_width"],
                         label=f"Beat {index + 1}")
            if column == 0:
                beat_ax.set_ylabel(labels.get("y", f"Amplitude ({unit})"))
            else:
                beat_ax.tick_params(axis="y", labelleft=False)
            beat_ax.set_title(f"Beat {index + 1}", loc="left", fontweight="bold",
                              fontsize=style["font"]["title"], color=colors["ink"], **heading)
        if first is None:
            raise ValueError("missing ECG beats")
        first.set_xlim(-before, after)
        fig.supxlabel("Time from R peak (s)", fontsize=style["font"]["size"], color=colors["ink"])
    if compact:
        ctx.compact_data_axes(fig, style)
    for ax in fig.axes:
        ax.tick_params(labelsize=max(8, style["font"]["small"]))
    if spec.get("title"):
        title_position = {"x": 0.02, "ha": "left", "fontweight": "bold"} if compact else {}
        fig.suptitle(spec["title"], fontsize=style["font"]["title"], color=colors["ink"],
                     **heading, **title_position)
    return fig, {"width_in": width, "height_in": height}
