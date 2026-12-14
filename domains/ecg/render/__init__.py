"""ECG renderers, loaded lazily by the core figure registry.

The core never imports this package. `manifest.json` names `render/__init__.py`;
the registry loads it only when a figure template belongs to this pack. Every
function receives a context with the shared readers and drawing helpers, so the
pack owns its drawing code while the core owns validation and export.
"""

from .catalog import render_diagram, render_eer
from .panels import render_panels
from .waveform import render_waveform

PANEL_TEMPLATES = {"ecg-stacked", "ecg-fiducials", "ecg-baseline"}
TABLE_TEMPLATES = {"eer-series", "eer-bars"}
DIAGRAM_TEMPLATES = {"matrix", "auth-flow", "cnn-2d"}
GRID_CHECK = PANEL_TEMPLATES | TABLE_TEMPLATES | {"ecg-waveform", "threshold-sweep"}
PLOT_TEMPLATES = PANEL_TEMPLATES | TABLE_TEMPLATES | {"ecg-waveform", "threshold-sweep"}
COMPACT_FONTS = {"ecg-waveform"}
NAME_FALLBACK = {"ecg-waveform"}


def _readers(ctx):
    return {"read_csv": ctx.read_csv, "series_values": ctx.series_values, "text": ctx.text,
            "real": ctx.real, "obj": ctx.obj}


def _panels(spec, style, ctx):
    _, defaults = ctx.template_defaults(spec["template"])
    merged = {**defaults, **spec}
    if merged["mode"] != defaults["mode"]:
        raise ValueError(f"{spec['template']}: expected mode {defaults['mode']}")
    return render_panels(merged, style, **_readers(ctx))


def _threshold_sweep(spec, style, ctx):
    _, defaults = ctx.template_defaults("threshold-sweep")
    for key in ("eer", "show_auc", "diagonal"):
        if spec.get(key):
            raise ValueError(f"threshold-sweep: {key} is not supported for open-set sweeps")
    merged = {**defaults, **spec}
    merged["drawstyle"] = "steps-post"
    merged["labels"] = {**defaults["labels"], **ctx.obj(merged.get("labels"), "labels")}
    return ctx.render_roc(merged, style, threshold=True)


def _table(spec, style, ctx):
    _, defaults = ctx.template_defaults(spec["template"])
    return render_eer({**defaults, **spec}, style, **_readers(ctx))


def _diagram(spec, style, ctx):
    _, defaults = ctx.template_defaults(spec["template"])
    if spec["template"] == "matrix" and "kernel" in spec:
        defaults = {**defaults, "width_in": 7.16, "height_in": 1.62}
    elif spec["template"] == "matrix" and "signal" in spec:
        defaults = {**defaults, "width_in": 7.16, "height_in": 2.05}
    if spec["template"] == "auth-flow" and spec.get("normalize") is False:
        defaults = {**defaults, "height_in": 1.5}
    return render_diagram({**defaults, **spec}, style, **_readers(ctx))


RENDERERS = {
    "ecg-waveform": render_waveform,
    "threshold-sweep": _threshold_sweep,
    **{name: _panels for name in PANEL_TEMPLATES},
    **{name: _table for name in TABLE_TEMPLATES},
    **{name: _diagram for name in DIAGRAM_TEMPLATES},
}


def input_paths(spec):
    """Declare the spec fields that point at input tables for the export manifest."""
    template = spec["template"]
    candidates = []
    if spec.get("csv") and template in TABLE_TEMPLATES:
        candidates.append(spec["csv"])
    if isinstance(spec.get("signal"), dict) and spec["signal"].get("csv"):
        candidates.append(spec["signal"]["csv"])
    has_panels = template in PANEL_TEMPLATES or spec.get("mode") in ("stacked", "stages")
    for panel in spec["panels"] if has_panels else ():
        candidates.extend(panel[key] for key in ("csv", "annotations") if panel.get(key))
    if template == "auth-flow":
        candidates.extend(stage["csv"] for stage in spec["stages"] if "csv" in stage)
    return candidates
