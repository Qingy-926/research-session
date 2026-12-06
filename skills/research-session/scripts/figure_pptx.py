# pyright: basic
"""Emit an editable PowerPoint deck from a resolved flow or stage layout."""

from __future__ import annotations

import io
import json
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"


def supported_templates():
    return ("flow", "cnn-2d", "auth-flow", "matrix")


def _rgb(value: str):
    from pptx.dml.color import RGBColor

    return RGBColor.from_string(value.lstrip("#").upper())


def _gray(shade: float):
    from pptx.dml.color import RGBColor

    level = max(0, min(255, int(round(shade * 255))))
    return RGBColor(level, level, level)


def _font_faces(style):
    stack = [str(name) for name in style.get("font", {}).get("stack", [])]
    latin = stack[0] if stack else "Arial"
    east = next((name for name in stack if name in ("SimSun", "Microsoft YaHei", "Noto Sans SC")), latin)
    return latin, east


def _clear_theme_effects(shape):
    for effect in shape._element.xpath("./p:style/a:effectRef"):
        effect.set("idx", "0")
    shape.shadow.inherit = False


def _format_text(text_frame, text, size, color, *, bold=False, align="center",
                 line_spacing=None, faces=("Arial", "Arial")):
    from pptx.enum.text import PP_ALIGN
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Pt

    text_frame.text = text
    alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}[align]
    for paragraph in text_frame.paragraphs:
        paragraph.alignment = alignment
        paragraph.font.name = faces[0]
        paragraph.font.size = Pt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = _rgb(color)
        if line_spacing is not None:
            paragraph.line_spacing = line_spacing
        fallback = OxmlElement("a:ea")
        fallback.set("typeface", faces[1])
        paragraph.font._element.append(fallback)


def _text_box(slide, box, text, size, color, *, bold=False, align="center",
              anchor="middle", faces=("Arial", "Arial"), fill=None, line_spacing=None, wrap=True):
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Inches

    shape = slide.shapes.add_textbox(*(Inches(value) for value in box))
    frame = shape.text_frame
    frame.word_wrap = wrap
    frame.margin_left = frame.margin_right = 0
    frame.margin_top = frame.margin_bottom = 0
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE if anchor == "middle" else MSO_ANCHOR.BOTTOM
    frame.auto_size = None
    if fill is not None:
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(fill)
        shape.line.fill.background()
    _format_text(frame, text, size, color, bold=bold, align=align,
                 line_spacing=line_spacing, faces=faces)
    return shape


def _shape(slide, kind, box, *, fill=None, line=None, width_pt=0.8, name=None):
    from pptx.util import Inches, Pt

    shape = slide.shapes.add_shape(kind, *(Inches(value) for value in box))
    _clear_theme_effects(shape)
    if name:
        shape.name = name
    if fill is None:
        shape.fill.background()
    else:
        from pptx.dml.color import RGBColor

        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(fill) if isinstance(fill, str) else RGBColor(*fill)
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = _rgb(line)
        shape.line.width = Pt(width_pt)
    return shape


def _line(slide, start, end, color, width_pt, *, arrow=False, name=None, elbow=False):
    from pptx.enum.shapes import MSO_CONNECTOR
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Inches, Pt

    connector = slide.shapes.add_connector(
        MSO_CONNECTOR.ELBOW if elbow else MSO_CONNECTOR.STRAIGHT,
        Inches(start[0]), Inches(start[1]), Inches(end[0]), Inches(end[1]))
    _clear_theme_effects(connector)
    if name:
        connector.name = name
    connector.line.color.rgb = _rgb(color)
    connector.line.width = Pt(width_pt)
    if arrow:
        element = OxmlElement("a:tailEnd")
        element.set("type", "triangle")
        connector.line._get_or_add_ln().append(element)
    return connector


def _icons():
    return json.loads((ASSETS_DIR / "icons.json").read_text(encoding="utf-8"))


def _draw_icon(slide, name, x, y, size, color, width_pt):
    """Redraw a vector icon as native PowerPoint line and outline shapes."""
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches

    library = _icons()
    icon = library["icons"][name]
    view_width, view_height = library["view"]
    scale = size / max(view_width, view_height)
    for index, stroke in enumerate(icon.get("strokes", [])):
        points = [(x + px * scale, y + py * scale) for px, py in stroke]
        for step in range(len(points) - 1):
            _line(slide, points[step], points[step + 1], color, width_pt,
                  name=f"icon-{name}-stroke-{index}-{step}")
    for index, (cx, cy, radius) in enumerate(icon.get("circles", [])):
        box = (x + (cx - radius) * scale, y + (cy - radius) * scale,
               2 * radius * scale, 2 * radius * scale)
        _shape(slide, MSO_SHAPE.OVAL, box, line=color, width_pt=width_pt,
               name=f"icon-{name}-circle-{index}")
    for index, (rx, ry, width, height) in enumerate(icon.get("rects", [])):
        box = (x + rx * scale, y + ry * scale, width * scale, height * scale)
        _shape(slide, MSO_SHAPE.RECTANGLE, box, line=color, width_pt=width_pt,
               name=f"icon-{name}-rect-{index}")
    for index, (cx, cy, rx, ry) in enumerate(icon.get("ellipses", [])):
        box = (x + (cx - rx) * scale, y + (cy - ry) * scale, 2 * rx * scale, 2 * ry * scale)
        _shape(slide, MSO_SHAPE.OVAL, box, line=color, width_pt=width_pt,
               name=f"icon-{name}-ellipse-{index}")


def _anchored_text(slide, x, y, text, size, color, *, horizontal="center",
                   vertical="center", faces=("Arial", "Arial"), bold=False):
    from pptx.util import Inches

    slide_width = slide.part.package.presentation_part.presentation.slide_width / Inches(1)
    width = {"left": slide_width - x, "right": x, "center": 2 * min(x, slide_width - x)}[horizontal]
    height = max(0.12, 1.45 * size * (text.count("\n") + 1) / 72)
    left = x - width if horizontal == "right" else x - width / 2 if horizontal == "center" else x
    top = y if vertical == "top" else y - height / 2
    return _text_box(slide, (left, top, width, height), text, size, color,
                     bold=bold, align=horizontal, faces=faces, wrap=False)


def _hide_chart_axes(chart):
    chart.value_axis.visible = False
    chart.category_axis.visible = False
    chart.value_axis.has_major_gridlines = False
    chart.category_axis.has_major_gridlines = False
    chart.has_legend = False
    chart.has_title = False
    _set_plot_area(chart, (0, 0, 1, 1))


def _set_plot_area(chart, bounds):
    from pptx.oxml.ns import qn
    from pptx.oxml.xmlchemy import OxmlElement

    plot_area = chart._chartSpace.chart.plotArea
    for old in plot_area.findall(qn("c:layout")):
        plot_area.remove(old)
    layout = OxmlElement("c:layout")
    manual = OxmlElement("c:manualLayout")
    target = OxmlElement("c:layoutTarget")
    target.set("val", "inner")
    manual.append(target)
    x, y, width, height = bounds
    for tag, value in (("c:xMode", "edge"), ("c:yMode", "edge"), ("c:x", x),
                       ("c:y", y), ("c:w", width), ("c:h", height)):
        node = OxmlElement(tag)
        node.set("val", str(value))
        manual.append(node)
    layout.append(manual)
    plot_area.insert(0, layout)


def _trace_chart(slide, geometry, style, canvas_height):
    from pptx.chart.data import XyChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_MARKER_STYLE
    from pptx.util import Inches, Pt

    left, right, bottom, top = geometry["plot_bounds"]
    data = XyChartData()
    series_data = data.add_series("trace")
    for x_value, y_value in geometry["data"]:
        series_data.add_data_point(x_value, y_value)
    frame = slide.shapes.add_chart(
        XL_CHART_TYPE.XY_SCATTER, Inches(left / 72), Inches((canvas_height - top) / 72),
        Inches((right - left) / 72), Inches((top - bottom) / 72), data)
    chart = frame.chart
    series = chart.plots[0].series[0]
    series.marker.style = XL_MARKER_STYLE.NONE
    series.smooth = False
    series.format.line.color.rgb = _rgb(style["colors"]["accent"][0])
    series.format.line.width = Pt(0.65)
    low, high = geometry["y_range"]
    chart.value_axis.minimum_scale = low
    chart.value_axis.maximum_scale = high
    chart.category_axis.minimum_scale = geometry["x_range"][0]
    chart.category_axis.maximum_scale = geometry["x_range"][1]
    _hide_chart_axes(chart)
    return frame


def stages_deck(layout, style):
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches

    faces = _font_faces(style)
    font = style["font"]
    colors = style["colors"]
    width, height = layout["width"], layout["height"]

    def iy(value):
        return (height - value) / 72

    deck = Presentation()
    deck.slide_width = Inches(layout["width_in"])
    deck.slide_height = Inches(layout["height_in"])
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    if layout["title"]:
        _anchored_text(slide, 6 / 72, iy(height - 10), layout["title"], font["size"],
                       colors["ink"], horizontal="left", faces=faces, bold=True)
    if layout["note"]:
        _anchored_text(slide, 6 / 72, iy(9), layout["note"], font["small"], colors["ink"],
                       horizontal="left", faces=faces)

    for item in layout["stages"]:
        x, bottom, box_width, box_height = item["box"]
        _shape(slide, MSO_SHAPE.RECTANGLE,
               (x / 72, iy(bottom + box_height), box_width / 72, box_height / 72),
               line=colors["ink"], width_pt=style["line"]["node"], name="stage-box")
        if item["accent"]:
            _line(slide, (x / 72, iy(bottom + box_height)),
                  ((x + box_width) / 72, iy(bottom + box_height)), colors["accent"][0], 1.2)
        heading_x, heading_y = item["heading_xy"]
        _anchored_text(slide, heading_x / 72, iy(heading_y), item["heading"], font["size"],
                       colors["ink"], horizontal="left", faces=faces, bold=True)
        rule_left, rule_right, line_y = item["rule"]
        _line(slide, (rule_left / 72, iy(line_y)), (rule_right / 72, iy(line_y)),
              colors["muted"], 0.45)
        if item["text"] is not None:
            text_x, text_y = item["text_xy"]
            _anchored_text(slide, text_x / 72, iy(text_y), item["text"], font["small"],
                           colors["ink"], horizontal="left", faces=faces)
            continue
        geometry = item["trace"]
        _trace_chart(slide, geometry, style, height)
        if geometry["normalized"]:
            norm_x, norm_y = geometry["normalized"]
            _anchored_text(slide, norm_x / 72, iy(norm_y), "normalized",
                           font["small"], colors["ink"], horizontal="left", faces=faces)
        if geometry["axis"]:
            axis, axis_bottom, axis_top = geometry["axis"]
            _line(slide, (axis / 72, iy(axis_bottom)), (axis / 72, iy(axis_top)),
                  colors["muted"], 0.45)
            for tick_y in (axis_bottom, axis_top):
                _line(slide, ((axis - 3) / 72, iy(tick_y)), (axis / 72, iy(tick_y)),
                      colors["muted"], 0.45)
            for label_x, label_y, label, horizontal, vertical in geometry["labels"]:
                _anchored_text(slide, label_x / 72, iy(label_y), label, font["small"],
                               colors["ink"], horizontal=horizontal, vertical=vertical, faces=faces)
            unit_x, unit_y = geometry["unit"]
            _anchored_text(slide, unit_x / 72, iy(unit_y), "mV", font["small"],
                           colors["ink"], horizontal="right", faces=faces)
            zero = geometry["zero_label"]
            _anchored_text(slide, zero[0] / 72, iy(zero[1] + 3), zero[2], font["small"],
                           colors["ink"], horizontal=zero[3], vertical=zero[4], faces=faces)
            duration = geometry["duration"]
            _anchored_text(slide, duration[0] / 72, iy(duration[1] + 3), duration[2], font["small"],
                           colors["ink"], horizontal=duration[3], vertical=duration[4], faces=faces)
            if geometry["zero_line"] is not None:
                connector = _line(slide, (axis / 72, iy(geometry["zero_line"])),
                                  (geometry["bounds"][1] / 72, iy(geometry["zero_line"])),
                                  colors["muted"], 0.45)
                from pptx.enum.dml import MSO_LINE

                connector.line.dash_style = MSO_LINE.DASH

    for start, end in layout["arrows"]:
        _line(slide, (start[0] / 72, iy(start[1])), (end[0] / 72, iy(end[1])),
              colors["edge"], style["line"]["arrow"], arrow=True)

    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def _chart_no_fill(chart):
    from pptx.dml.fill import FillFormat
    from pptx.oxml.ns import qn
    from pptx.oxml.xmlchemy import OxmlElement

    space = chart._chartSpace
    plot_area = space.chart.plotArea
    for container, successors in (
        (space, ("c:txPr", "c:externalData", "c:printSettings", "c:userShapes", "c:extLst")),
        (plot_area, ("c:extLst",)),
    ):
        sp_pr = container.find(qn("c:spPr"))
        if sp_pr is None:
            sp_pr = OxmlElement("c:spPr")
            container.insert_element_before(sp_pr, *successors)
        FillFormat.from_fill_parent(sp_pr).background()


def _chart_text(chart, size, faces):
    from pptx.util import Pt

    chart.font.size = Pt(size)
    chart.font.name = faces[0]


def _axis_title(axis, text, size, color, faces):
    _format_text(axis.axis_title.text_frame, text, size, color, faces=faces)


def _context_chart(slide, layout, style, faces):
    from pptx.chart.data import XyChartData
    from pptx.enum.chart import XL_AXIS_CROSSES, XL_CHART_TYPE, XL_MARKER_STYLE, XL_TICK_LABEL_POSITION
    from pptx.util import Inches, Pt

    context = layout["context"]
    left, top, width, height = _box_inches(layout, (0.045, 0.17, 0.34, 0.66))
    data = XyChartData()
    series_data = data.add_series("ECG")
    for x_value, y_value in zip(context["times"], context["values"]):
        series_data.add_data_point(x_value, y_value)
    low, high = min(context["values"]), max(context["values"])
    pad = 0.05 * (high - low) or 0.1
    lower, upper = low - pad, high + pad
    start, end, center = context["window"]
    for name, time in (("Window start", start), ("Window end", end), ("Window center", center)):
        marker = data.add_series(name)
        marker.add_data_point(time, lower)
        marker.add_data_point(time, upper)
    frame = slide.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, Inches(left), Inches(top),
                                   Inches(width), Inches(height), data)
    chart = frame.chart
    colors = style["colors"]
    for series, color, line_width in zip(chart.series,
                                        (colors["ink"], "#d3a7a2", "#d3a7a2", colors["accent"][0]),
                                        (0.7, 0.35, 0.35, 0.7)):
        series.marker.style = XL_MARKER_STYLE.NONE
        series.smooth = False
        series.format.line.color.rgb = _rgb(color)
        series.format.line.width = Pt(line_width)
    chart.category_axis.minimum_scale = context["xlim"][0]
    chart.category_axis.maximum_scale = context["xlim"][1]
    chart.value_axis.minimum_scale = lower
    chart.value_axis.maximum_scale = upper
    chart.value_axis.crosses = XL_AXIS_CROSSES.MINIMUM
    chart.category_axis.crosses = XL_AXIS_CROSSES.MINIMUM
    chart.value_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    chart.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    chart.value_axis.has_major_gridlines = False
    chart.category_axis.has_major_gridlines = False
    chart.has_legend = False
    chart.has_title = False
    size = style["font"]["small"]
    _chart_text(chart, size, faces)
    _axis_title(chart.category_axis, "time (s)", size, colors["ink"], faces)
    _axis_title(chart.value_axis, "mV", size, colors["ink"], faces)
    for axis in (chart.category_axis, chart.value_axis):
        axis.tick_labels.number_format = "0.##"
    _chart_no_fill(chart)
    _set_plot_area(chart, (0.27, 0.04, 0.70, 0.67))
    return frame


def _response_chart(slide, layout, style, faces):
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_TICK_LABEL_POSITION
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Inches

    response = layout["response"]
    left, top, width, height = _box_inches(layout, (0.665, 0.17, 0.31, 0.66))
    data = CategoryChartData()
    labels = list(reversed(response["labels"]))
    values = list(reversed(response["values"]))
    data.categories = labels
    data.add_series("response", values)
    frame = slide.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, Inches(left), Inches(top),
                                   Inches(width), Inches(height), data)
    chart = frame.chart
    chart.has_legend = False
    chart.has_title = False
    chart.value_axis.has_major_gridlines = False
    chart.category_axis.has_major_gridlines = False
    chart.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    tick_skip = OxmlElement("c:tickLblSkip")
    tick_skip.set("val", "1")
    chart.category_axis._element.insert_element_before(
        tick_skip, "c:tickMarkSkip", "c:noMultiLvlLbl", "c:extLst")
    size = style["font"]["small"]
    _chart_text(chart, size, faces)
    _axis_title(chart.value_axis, f"response ({response['unit']})", size, style["colors"]["ink"], faces)
    _chart_no_fill(chart)
    _set_plot_area(chart, (0.25, 0.04, 0.70, 0.67))
    plot = chart.plots[0]
    plot.gap_width = 120
    plot.series[0].invert_if_negative = False
    peak = max(response["values"])
    for index, value in enumerate(values):
        point = plot.series[0].points[index]
        point.format.fill.solid()
        point.format.fill.fore_color.rgb = _rgb(
            style["colors"]["accent"][0] if value == peak else style["colors"]["muted"])
    return frame


def _box_inches(layout, box):
    x, y, width, height = box
    return (x * layout["width_in"], (1 - y - height) * layout["height_in"],
            width * layout["width_in"], height * layout["height_in"])


def _heading(slide, layout, x, y, text, size, color, faces):
    width = max(0.6, 0.062 * len(text) + 0.1)
    _text_box(slide, (x * layout["width_in"], (1 - y) * layout["height_in"] - 0.18,
                      width, 0.18), text, size, color, bold=True, align="left",
              anchor="bottom", faces=faces)


def matrix_deck(layout, style):
    """Editable kernel-matrix deck: shaped heatmap cells and a native response chart."""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Inches

    faces = _font_faces(style)
    font = style["font"]
    colors = style["colors"]
    deck = Presentation()
    deck.slide_width = Inches(layout["width_in"])
    deck.slide_height = Inches(layout["height_in"])
    slide = deck.slides.add_slide(deck.slide_layouts[6])

    for x, y, text in layout["headings"]:
        _heading(slide, layout, x, y, text, font["size"], colors["ink"], faces)

    _context_chart(slide, layout, style, faces)
    note_x, note_y, note_text = layout["window_note"]
    _text_box(slide, (note_x * layout["width_in"], (1 - note_y) * layout["height_in"] - 0.16,
                      3.2, 0.16), note_text, font["small"], colors["muted"],
              align="left", anchor="bottom", faces=faces)

    kernel = layout["kernel"]
    kx, ky, kw, kh = _box_inches(layout, kernel["box"])
    cell_w, cell_h = kw / 3, kh / 3
    for cell in kernel["cells"]:
        shade = cell["shade"]
        shape = _shape(slide, MSO_SHAPE.RECTANGLE,
                       (kx + cell["col"] * cell_w, ky + cell["row"] * cell_h, cell_w, cell_h),
                       fill=(int(round(shade * 255)), int(round(shade * 0.9 * 255)),
                             int(round(shade * 0.9 * 255))),
                       line="#ffffff", width_pt=1.2, name=f"kernel-{cell['row']}-{cell['col']}")
        frame = shape.text_frame
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        _format_text(frame, cell["text"], font["small"],
                     "#ffffff" if shade < 0.45 else colors["ink"], faces=faces)
    if layout["note"]:
        note_x, note_y, note_text = layout["note"]
        _text_box(slide, (note_x * layout["width_in"],
                          (1 - note_y) * layout["height_in"] - 0.16, 3.2, 0.16),
                  note_text, font["small"], colors["muted"], align="left",
                  anchor="bottom", faces=faces)

    _response_chart(slide, layout, style, faces)
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def _flow_connector(slide, edge, ports, width_pt):
    from pptx.util import Inches

    points = edge["points"]
    start, end = points[0], points[-1]
    source_id, source_side = edge["source"]
    target_id, target_side = edge["target"]
    sites = {"top": 0, "left": 1, "bottom": 2, "right": 3}
    elbow = len(points) > 2
    connector = _line(slide, start, end, edge["color"], width_pt, arrow=True,
                      name=f"connector-{edge['id']}-0", elbow=elbow)
    if source_id in ports:
        connector.begin_connect(ports[source_id], sites[source_side])
    if target_id in ports:
        connector.end_connect(ports[target_id], sites[target_side])
    if elbow and source_side in ("top", "bottom"):
        xfrm = connector._element.spPr.xfrm
        center_x, center_y = (a + b for a, b in zip(start, end))
        dx, dy = (abs(a - b) for a, b in zip(start, end))
        xfrm.x, xfrm.y = Inches((center_x - dy) / 2), Inches((center_y - dx) / 2)
        xfrm.cx, xfrm.cy = Inches(dy), Inches(dx)
        connector.rotation = 90
        xfrm.flipH, xfrm.flipV = end[1] < start[1], end[0] > start[0]


def flow_deck(layout, style):
    """Build a one-slide deck from the geometry recorded while drawing the figure."""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches

    faces = _font_faces(style)
    font = style["font"]
    colors = style["colors"]
    deck = Presentation()
    deck.slide_width = Inches(layout["width_in"])
    deck.slide_height = Inches(layout["height_in"])
    slide = deck.slides.add_slide(deck.slide_layouts[6])

    for panel in layout["panels"]:
        x, y, width, height = panel["box"]
        _shape(slide, MSO_SHAPE.RECTANGLE, panel["box"], fill=panel["fill"],
               name=f"panel-{panel['id']}")
        _line(slide, (x, y + 0.04), (x + width, y + 0.04), panel["rule"],
              style["line"]["panel"], name=f"panel-rule-{panel['id']}")
        _text_box(slide, (panel["title_x"], panel["title_y"] - 0.10, width - 0.16, 0.20),
                  panel["title"], font["panel"], colors["ink"], bold=True, align="left",
                  faces=faces, anchor="middle")

    ports = {}
    for node in layout["nodes"]:
        kind = node["kind"]
        node_id = node["id"]
        if kind == "text":
            _text_box(slide, (node["x"] - node["width"] / 2, node["y"] - 0.20,
                              node["width"], 0.40),
                      node["text"], font["size"], node["color"], faces=faces, anchor="middle")
            continue
        group = slide.shapes.add_group_shape()
        group.name = f"node-{node_id}"
        if kind == "image-grid":
            ports[node_id] = _shape(group, MSO_SHAPE.RECTANGLE, node["box"], name=f"outline-{node_id}")
            for index, cell in enumerate(node["cells"]):
                _shape(group, MSO_SHAPE.RECTANGLE, cell["box"], fill=_gray(cell["shade"]),
                       name=f"cell-{index}")
            for label in node["labels"]:
                _text_box(group, (label["x"] - 0.30, label["y"] - 0.08, 0.60, 0.16),
                          label["text"], font["small"], colors["ink"], faces=faces)
            continue
        outline = MSO_SHAPE.DIAMOND if kind == "diamond" else MSO_SHAPE.RECTANGLE
        ports[node_id] = _shape(group, outline, node["box"], fill=node["fill"], line=node["stroke"],
                                width_pt=style["line"]["node"], name=f"outline-{node_id}")
        if node.get("icon"):
            _draw_icon(group, node["icon"], node["icon_x"], node["icon_y"], node["icon_size"],
                       node["stroke"], style["line"]["node"])
        label = _text_box(group, node["text_box"], node["text"], font["size"], node["color"],
                          align=node.get("text_align", "center"), faces=faces, line_spacing=1.18)
        label.name = f"label-{node_id}"

    for edge in layout["edges"]:
        _flow_connector(slide, edge, ports, style["line"]["arrow"])
        if edge.get("label"):
            label_width = max(0.10, 0.062 * len(edge["label"]) + 0.06)
            _text_box(slide, (edge["label_x"] - label_width / 2, edge["label_y"] - 0.07,
                              label_width, 0.14),
                      edge["label"], font["small"], edge["color"], faces=faces,
                      fill="#ffffff")

    for note in layout["notes"]:
        _text_box(slide, (note["x"] - note["width"] / 2, note["y"] - 0.24, note["width"], 0.48),
                  note["text"], font["small"], note["color"], faces=faces,
                  line_spacing=1.18)

    footnote = layout.get("footnote")
    if footnote:
        _text_box(slide, (footnote["x"] - layout["width_in"] / 2, footnote["y"] - 0.16,
                          layout["width_in"], 0.16),
                  footnote["text"], font["small"], footnote["color"], faces=faces, anchor="bottom")

    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()
