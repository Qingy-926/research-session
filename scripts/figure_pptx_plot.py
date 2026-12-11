"""Map rendered scientific plot artists to editable PowerPoint objects."""

import io
import math

from matplotlib.colors import to_hex, to_rgba
from matplotlib.legend import Legend
from matplotlib.lines import Line2D
from matplotlib.text import Annotation, Text
from matplotlib.transforms import Bbox

PLOT_TEMPLATES = ("ecg-waveform", "ecg-stacked", "ecg-fiducials", "ecg-baseline",
                  "roc", "threshold-sweep", "eer-series", "eer-bars")


def _box(fig, rect):
    scale = 1 / fig.dpi
    return [rect.x0 * scale, (fig.bbox.y1 - rect.y1) * scale,
            rect.width * scale, rect.height * scale]


def _point_marker(artist):
    vertices = artist.get_paths()[0].vertices
    if len(vertices) == 5:
        return "s" if all(math.isclose(abs(v), .5) for v in vertices[0]) else "D"
    return "o"


def _series(ax):
    for index, line in enumerate(sorted(ax.lines, key=lambda item: item.get_zorder()), 1):
        x, y = map(list, line.get_data(orig=False))
        marker = line.get_marker()
        linestyle = line.get_linestyle()
        name = line.get_label()
        if name.startswith("_"):
            if line.get_transform() is ax.get_xaxis_transform():
                name = "Alignment at R peak" if x[0] == 0 and ax.get_xlabel().startswith("Time from") else f"Peak at {x[0]:g} s"
            else:
                name = "ECG" if len(ax.lines) == 1 or len(x) > 2 else f"Reference {index}"
        if line.get_transform() is ax.get_xaxis_transform():
            y = list(ax.get_ylim())
        if line.get_drawstyle() == "steps-post":
            x, y = ([float(v) for v in coords] for coords in (
                [x[0], *(v for value in x[1:] for v in (value, value))],
                [y[0], *(v for pair in zip(y, y[1:]) for v in pair)],
            ))
            marker = None
        step = line.get_markevery()
        sparse = marker in MARKERS and isinstance(step, int) and step > 1
        yield {"name": name, "x": list(map(float, x)), "y": list(map(float, y)),
               "color": to_hex(line.get_color()), "width": line.get_linewidth(),
               "dash": linestyle, "marker": None if sparse else marker, "size": line.get_markersize()}
        if sparse:
            yield {"name": f"{name} markers", "x": list(map(float, x[::step])),
                   "y": list(map(float, y[::step])), "color": to_hex(line.get_color()),
                   "dash": "None", "marker": marker, "size": line.get_markersize()}

    for index, artist in enumerate(ax.collections):
        points = artist.get_offsets()
        if len(points) == 0:
            continue
        marker = _point_marker(artist)
        x, y = points.T
        fill = to_hex(artist.get_facecolors()[0])
        edge = to_hex(artist.get_edgecolors()[0])
        annotations = [text.get_text() for text in ax.texts if isinstance(text, Annotation)
                       and tuple(text.xy) == (x[0], y[0])]
        name = artist.get_label()
        if name.startswith("_"):
            name = (annotations + [f"Marker {index + 1}"])[0]
        yield {"name": name, "x": list(map(float, x)), "y": list(map(float, y)),
               "color": edge, "fill": fill, "dash": "None", "marker": marker,
               "size": math.sqrt(artist.get_sizes()[0])}


MARKERS = {"o": "CIRCLE", "s": "SQUARE", "D": "DIAMOND", "^": "TRIANGLE",
           "v": "TRIANGLE", "x": "X", "+": "PLUS", "d": "DIAMOND"}


def axis_strokes(fig, ax):
    for axis, other_axis, horizontal in ((ax.xaxis, ax.yaxis, False), (ax.yaxis, ax.xaxis, True)):
        low, high = other_axis.get_view_interval()
        for tick in [*axis.get_major_ticks(), *axis.get_minor_ticks()]:
            pos = tick.get_loc()
            lo, hi = axis.get_view_interval()
            if not min(lo, hi) <= pos <= max(lo, hi):
                continue
            for mark in (tick.gridline, tick.tick1line, tick.tick2line):
                if not mark.get_visible():
                    continue
                if mark is tick.gridline:
                    data = [(low, pos), (high, pos)] if horizontal else [(pos, low), (pos, high)]
                    points = ax.transData.transform(data)
                    color = to_rgba(mark.get_color(), mark.get_alpha())
                    width = mark.get_linewidth()
                elif mark.get_markersize() > 0:
                    point = mark.get_transform().transform(mark.get_xydata())[0]
                    distance = mark.get_markersize() * fig.dpi / 72
                    sign = 1 if mark is tick.tick2line else -1
                    points = [point, point + ([sign * distance, 0] if horizontal else [0, sign * distance])]
                    color = to_rgba(mark.get_color())
                    width = mark.get_markeredgewidth()
                else:
                    continue
                stroke = _stroke(fig, points, color, width)
                if mark is tick.gridline:
                    stroke["grid"] = True
                yield stroke
    for spine in ax.spines.values():
        if spine.get_visible():
            points = spine.get_transform().transform(spine.get_path().vertices)
            yield _stroke(fig, points, to_rgba(spine.get_edgecolor()), spine.get_linewidth())


def _stroke(fig, points, rgba, width, dash="-"):
    r, g, b, alpha = rgba
    return {"points": [(x / fig.dpi, (fig.bbox.y1 - y) / fig.dpi) for x, y in points],
            "color": to_hex([1 - alpha + channel * alpha for channel in (r, g, b)]),
            "width": width, "dash": dash}


def _bars(ax):
    categories = [label.get_text() for label in ax.get_xticklabels()]
    series = []
    for bars in ax.containers:
        bar = bars.patches[0]
        series.append({"name": bars.get_label(), "y": list(map(float, bars.datavalues)),
                       "color": to_hex(bar.get_edgecolor()), "fill": to_hex(bar.get_facecolor()),
                       "hatch": bar.get_hatch()})
    return categories, series


def resolved_labels(fig, axes=None):
    """Read rendered label geometry without annotation leader extents."""
    renderer = fig.canvas.get_renderer()
    selected = fig.axes if axes is None else axes
    disabled = {id(label) for ax in selected if not ax.axison
                for axis in (ax.xaxis, ax.yaxis) for label in axis.findobj(Text)}
    hidden = {id(label) for ax in selected for labels, axis, i in (
        (ax.get_xticklabels(), ax.xaxis, 0), (ax.get_yticklabels(), ax.yaxis, 1))
        for label in labels if not min(axis.get_view_interval()) - 1e-9 <= label.get_position()[i]
        <= max(axis.get_view_interval()) + 1e-9}
    labels = []
    strokes = []
    artists = fig.findobj(Text) if axes is None else (
        [artist for ax in axes for artist in ax.findobj(Text)] if axes else fig.texts)
    for artist in artists:
        if not artist.get_text().strip() or not artist.get_visible() or id(artist) in hidden | disabled:
            continue
        # Annotation extents normally include the leader, not just its text.
        box = Text.get_window_extent(artist, renderer)
        if min(box.width, box.height) <= 0:
            continue
        if artist.get_text().startswith("$"):
            raise ValueError("pptx: mathematical labels need plain Unicode text")
        labels.append({"text": artist.get_text(), "box": _box(fig, box),
                       "size": artist.get_fontsize(), "color": to_hex(artist.get_color()),
                       "rotation": artist.get_rotation(),
                       "bold": artist.get_fontweight() in ("bold", "heavy", 700, 800, 900)})
        if isinstance(artist, Annotation) and artist.arrow_patch is not None:
            arrow = artist.arrow_patch
            strokes.append(_stroke(fig, arrow.get_path().vertices, to_rgba(arrow.get_edgecolor()),
                                   arrow.get_linewidth()))
    return labels, strokes


def plot_contract(fig, template):
    """Read plotted values, plot rectangles and text from the Matplotlib source."""
    renderer = fig.canvas.get_renderer()
    labels, strokes = resolved_labels(fig)
    charts = []
    swatches = []
    for ax in fig.axes:
        grouped = template == "eer-bars"
        categories, series = _bars(ax) if grouped else (None, list(_series(ax)))
        charts.append({"box": _box(fig, ax.bbox), "xlim": None if grouped else list(ax.get_xlim()),
                       "ylim": list(ax.get_ylim()), "series": series, "categories": categories,
                       "xlabel": ax.get_xlabel(), "ylabel": ax.get_ylabel()})
        strokes.extend(axis_strokes(fig, ax))
    for legend in fig.findobj(Legend):
        if not legend.get_visible():
            continue
        for artist in legend.legend_handles:
            if isinstance(artist, Line2D):
                points = artist.get_transform().transform(artist.get_xydata())
                if artist.get_linestyle() != "None":
                    strokes.append(_stroke(fig, points, to_rgba(artist.get_color()),
                                           artist.get_linewidth(), artist.get_linestyle()))
                if artist.get_marker() in MARKERS:
                    point = points[len(points) // 2]
                    size = artist.get_markersize() * fig.dpi / 72
                    bounds = Bbox.from_bounds(point[0] - size / 2, point[1] - size / 2, size, size)
                    swatches.append((_box(fig, bounds), to_hex(artist.get_markerfacecolor()),
                                     to_hex(artist.get_markeredgecolor()), artist.get_marker(), None))
            elif hasattr(artist, "get_offsets"):
                point = artist.get_offset_transform().transform(artist.get_offsets())[0]
                size = math.sqrt(artist.get_sizes()[0]) * fig.dpi / 72
                bounds = Bbox.from_bounds(point[0] - size / 2, point[1] - size / 2, size, size)
                swatches.append((_box(fig, bounds), to_hex(artist.get_facecolors()[0]),
                                 to_hex(artist.get_edgecolors()[0]), _point_marker(artist), None))
            else:
                swatches.append((_box(fig, artist.get_window_extent(renderer)), to_hex(artist.get_facecolor()),
                                 to_hex(artist.get_edgecolor()), "s", artist.get_hatch()))
    return {"charts": charts, "labels": labels, "strokes": strokes, "swatches": swatches}


def _line_dash(line, dash):
    from pptx.enum.dml import MSO_LINE_DASH_STYLE

    if dash in ("--", ":", "-."):
        line.dash_style = {"--": MSO_LINE_DASH_STYLE.DASH, ":": MSO_LINE_DASH_STYLE.ROUND_DOT,
                           "-.": MSO_LINE_DASH_STYLE.DASH_DOT}[dash]


def _pattern(fill, hatch, foreground, background):
    from pptx.enum.dml import MSO_PATTERN_TYPE

    fill.patterned()
    fill.pattern = {"///": MSO_PATTERN_TYPE.LIGHT_UPWARD_DIAGONAL,
                    "\\\\": MSO_PATTERN_TYPE.LIGHT_DOWNWARD_DIAGONAL,
                    "xx": MSO_PATTERN_TYPE.DIAGONAL_CROSS,
                    "...": MSO_PATTERN_TYPE.DOTTED_GRID,
                    "++": MSO_PATTERN_TYPE.SMALL_GRID}[hatch]
    fill.fore_color.rgb = foreground
    fill.back_color.rgb = background


def _chart(slide, model):
    from pptx.chart.data import CategoryChartData, XyChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_MARKER_STYLE
    from pptx.util import Inches, Pt

    from figure_pptx import _chart_no_fill, _hide_chart_axes, _rgb

    grouped = model["categories"] is not None
    if grouped:
        data = CategoryChartData()
        data.categories = model["categories"]
        for spec in model["series"]:
            data.add_series(spec["name"], spec["y"])
    else:
        data = XyChartData()
        for spec in model["series"]:
            record = data.add_series(spec["name"])
            for x, y in zip(spec["x"], spec["y"]):
                record.add_data_point(x, y)
    kind = XL_CHART_TYPE.COLUMN_CLUSTERED if grouped else XL_CHART_TYPE.XY_SCATTER
    frame = slide.shapes.add_chart(kind, *(Inches(v) for v in model["box"]), data)
    chart = frame.chart
    _hide_chart_axes(chart)
    _chart_no_fill(chart)
    chart.value_axis.minimum_scale, chart.value_axis.maximum_scale = model["ylim"]
    if grouped:
        chart.plots[0].gap_width = 32
    else:
        chart.category_axis.minimum_scale, chart.category_axis.maximum_scale = model["xlim"]
    for series, spec in zip(chart.series, model["series"]):
        color = _rgb(spec["color"])
        if grouped:
            series.format.line.color.rgb = color
            series.format.line.width = Pt(.65)
            if spec["hatch"]:
                _pattern(series.format.fill, spec["hatch"], color, _rgb(spec["fill"]))
            else:
                series.format.fill.solid()
                series.format.fill.fore_color.rgb = _rgb(spec["fill"])
            continue
        series.smooth = False
        line = series.format.line
        if spec["dash"] == "None":
            line.fill.background()
        else:
            line.color.rgb = color
            line.width = Pt(spec.get("width", .65))
            _line_dash(line, spec["dash"])
        marker = spec.get("marker")
        if marker in MARKERS:
            series.marker.style = getattr(XL_MARKER_STYLE, MARKERS[marker])
            series.marker.size = max(2, min(72, round(spec["size"])))
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = _rgb(spec.get("fill", spec["color"]))
            series.marker.format.line.color.rgb = color
            series.marker.format.line.width = Pt(.65)
        else:
            series.marker.style = XL_MARKER_STYLE.NONE
    return frame


def draw_strokes(slide, strokes):
    from figure_pptx import _line

    for stroke in strokes:
        for start, end in zip(stroke["points"], stroke["points"][1:]):
            is_grid = stroke.get("grid", False)
            line = _line(slide, start, end, stroke["color"], stroke["width"],
                         name="plot-grid" if is_grid else None)
            if is_grid:
                line._element.spPr.set("bwMode", "ltGray")
            _line_dash(line.line, stroke["dash"])


def draw_labels(slide, labels, style):
    from figure_pptx import _font_faces, _text_box

    faces = _font_faces(style)
    for index, item in enumerate(labels, 1):
        x, y, w, h = item["box"]
        rotation = item["rotation"]
        if rotation in (90, 270):
            x, y, w, h = x + (w - h) / 2, y + (h - w) / 2, h, w
        shape = _text_box(slide, (x - .03, y - .015, w + .06, h + .03), item["text"],
                          item["size"], item["color"], faces=faces, bold=item["bold"], wrap=False)
        shape.name = f"plot-label-{index}"
        shape.rotation = (360 - rotation) % 360


def plot_deck(model, style, width, height, source):
    """Emit one PowerPoint slide with native chart data and editable labels."""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches

    from figure_pptx import _rgb, _shape
    from figure_pptx_workbook import preserve_chart_numbers

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(width), Inches(height)
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    draw_strokes(slide, model["strokes"])
    for index, chart in enumerate(model["charts"], 1):
        shape = _chart(slide, chart)
        shape.name = f"chart-{index}"
        preserve_chart_numbers(shape.chart, source=source,
                               xlabel=(chart["xlabel"] or "X") if chart["categories"] is None else None)
    for box, fill, edge, marker, hatch in model["swatches"]:
        kind = {"o": MSO_SHAPE.OVAL, "D": MSO_SHAPE.DIAMOND, "^": MSO_SHAPE.ISOSCELES_TRIANGLE}.get(
            marker, MSO_SHAPE.RECTANGLE)
        swatch = _shape(slide, kind, box, fill=fill, line=edge, width_pt=.65)
        if hatch:
            _pattern(swatch.fill, hatch, _rgb(edge), _rgb(fill))
    draw_labels(slide, model["labels"], style)
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()
