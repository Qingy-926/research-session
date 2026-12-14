"""Check saved PowerPoint values, editable text and geometry against the plotted source."""

import io
import math
from collections import Counter
from zipfile import BadZipFile

import lxml.etree as etree

EMU_PER_INCH = 914400
ONE_PT = 1 / 72
CHART_NS = {"c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}


def chart_xpath(node, path):
    return etree.XPath(path, namespaces=CHART_NS)(node)

EXCEPTIONS = {
    "font_metrics": "PowerPoint lays out glyphs differently; wording and minimum size still match.",
    "native_chart_paint": "Stroke, marker and hatch rasterization differ; coordinates and plot bounds still match.",
    "matrix_window": "Two boundary series replace the shaded band; both edges and the center are checked.",
    "auth_trace_labels": "Amplitude and duration labels are editable slide text; regenerate after changing trace scales or times.",
    "plot_labels": "Annotations, ticks and legends stay editable but fixed to the exported scales; regenerate to update them after data edits.",
}


def legacy_contract(fig, template, meta, label_texts):
    """Describe the chart, text and boxes of the existing diagram emitters."""
    width, height = meta["width_in"], meta["height_in"]
    expected = {"texts": label_texts, "boxes": {}, "charts": [], "connections": {},
                "exceptions": ["font_metrics"]}
    if template == "flow":
        layout = meta["flow_layout"]
        expected["boxes"] = {f"panel-{obj['id']}": obj["box"] for obj in layout["panels"]}
        expected["boxes"].update({f"outline-{obj['id']}": obj["box"] for obj in layout["nodes"]
                                  if "box" in obj})
        expected["connections"] = {f"connector-{edge['id']}-0": [edge["source"], edge["target"]]
                                   for edge in layout["edges"]}
        return expected
    layout = meta["catalog_layout"]
    if layout.get("kind") != "matrix_kernel":
        for index, stage in enumerate(layout["stages"], 1):
            left, bottom, w, h = stage["box"]
            expected["boxes"][f"stage-{index}"] = [left / 72, height - (bottom + h) / 72, w / 72, h / 72]
            trace = stage["trace"]
            if trace:
                x, y = map(list, zip(*trace["data"], strict=False))
                left, right, bottom, top = trace["plot_bounds"]
                chart_box = [left / 72, height - top / 72, (right - left) / 72, (top - bottom) / 72]
                expected["charts"].append({"box": chart_box, "xlim": trace["x_range"], "ylim": trace["y_range"],
                                           "series": [{"name": "trace", "x": x, "y": y}]})
        if expected["charts"]:
            expected["exceptions"] += ["auth_trace_labels", "native_chart_paint"]
        return expected

    def box(bounds):
        x, y, w, h = bounds
        return [x * width, (1 - y - h) * height, w * width, h * height]

    context, kernel, response = (layout[key] for key in ("context", "kernel", "response"))
    x, y, w, h = box(kernel["box"])
    for cell in kernel["cells"]:
        r, c = cell["row"], cell["col"]
        expected["boxes"][f"kernel-{r}-{c}"] = [x + c * w / 3, y + r * h / 3, w / 3, h / 3]
    y_range = list(fig.axes[0].get_ylim())
    trace = [{"name": "Signal", "x": context["times"], "y": context["values"]}]
    trace.extend({"name": f"Window {name}", "x": [value, value], "y": y_range}
                 for name, value in zip(("start", "end", "center"), context["window"], strict=False))
    expected["charts"] = [
        {"box": box((.045, .17, .34, .66)), "plot": box(context["box"]),
         "xlim": context["xlim"], "ylim": y_range, "series": trace},
        {"box": box((.665, .17, .31, .66)), "plot": box(response["box"]),
         "ylim": list(fig.axes[2].get_xlim()), "categories": response["labels"][::-1],
         "series": [{"name": "response", "y": response["values"][::-1]}]},
    ]
    expected["exceptions"] += ["native_chart_paint", "plot_labels", "matrix_window"]
    return expected


def _check(name, problems, detail):
    return {"name": f"pptx_{name}", "status": "fail" if problems else "pass",
            "detail": "; ".join(problems[:8]) if problems else detail}


def _reference_values(ref):
    cache, = chart_xpath(ref, "./c:numCache|./c:strCache")
    convert = float if cache.tag.endswith("numCache") else str
    value = f"{{{CHART_NS['c']}}}v"
    points = sorted((int(pt.get("idx")), convert(pt.findtext(value)))
                    for pt in chart_xpath(cache, "./c:pt"))
    count, = chart_xpath(cache, "./c:ptCount/@val")
    if [i for i, _ in points] != list(range(int(count))):
        raise ValueError("cache point indexes or count do not match")
    return [value for _, value in points]


def _workbook_values(book, ref):
    formula, = chart_xpath(ref, "./c:f/text()")
    sheet, address = formula.rsplit("!", 1)
    sheet = sheet.strip("'").replace("''", "'")
    cells = book[sheet][address]
    if not isinstance(cells, tuple):
        cells = ((cells,),)
    return [cell.value for row in cells for cell in row]


def _data(chart, wanted, name, problems):
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        part = chart.part.chart_workbook.xlsx_part
        if part is None:
            raise ValueError("no embedded workbook")
        book = load_workbook(io.BytesIO(part.blob), data_only=True, read_only=False)
    except (BadZipFile, InvalidFileException, OSError, KeyError, ValueError) as error:
        problems.append(f"{name} workbook: {error}")
        return
    try:
        series = list(chart.series)
        if len(series) != len(wanted["series"]):
            problems.append(f"{name} series count: {len(series)} vs {len(wanted['series'])}")
        for index, (actual, expected) in enumerate(zip(series, wanted["series"], strict=False), 1):
            if "x" in expected:
                fields = {"xVal": expected["x"], "yVal": expected["y"]}
            else:
                fields = {"cat": wanted["categories"], "val": expected["y"]}
            for field, values in {"tx": [expected["name"]], **fields}.items():
                location = f"{name} series {index} {field}"
                try:
                    ref, = actual._element.xpath(f"./c:{field}/c:numRef|./c:{field}/c:strRef")
                    cached = _reference_values(ref)
                    if cached != _workbook_values(book, ref):
                        problems.append(f"{location}: workbook differs from chart cache")
                    if cached != values:
                        problems.append(f"{location}: chart cache differs from source")
                except (ValueError, IndexError, KeyError, TypeError) as error:
                    problems.append(f"{location}: unreadable workbook or cache ({error})")
    finally:
        book.close()


def _dimensions(shape):
    return [value / EMU_PER_INCH for value in (shape.left, shape.top, shape.width, shape.height)]


def _box_matches(actual, expected):
    return all(math.isfinite(a) and abs(a - b) <= ONE_PT for a, b in zip(actual, expected, strict=False))


def _chart_geometry(shape, wanted, name, geometry, data):
    chart = shape.chart
    box = _dimensions(shape)
    if not _box_matches(box, wanted["box"]):
        geometry.append(f"{name} frame differs from source by more than 1 pt")
    for axis, key in ((chart.category_axis, "xlim"), (chart.value_axis, "ylim")):
        if wanted.get(key) is not None and [axis.minimum_scale, axis.maximum_scale] != list(wanted[key]):
            data.append(f"{name} {key[0]} axis range differs from source")
    target = chart._chartSpace.xpath(".//c:plotArea/c:layout/c:manualLayout")
    try:
        layout, = target
        fractions = [float(chart_xpath(layout, f"./c:{key}/@val")[0]) for key in "xywh"]
        if not all(map(math.isfinite, fractions)):
            raise ValueError("non-finite layout")
        x, y, w, h = fractions
        if min(x, y) < -1e-9 or min(w, h) <= 0 or max(x + w, y + h) > 1 + 1e-9:
            geometry.append(f"{name} plot is outside its chart container")
        left, top, width, height = box
        if not _box_matches([left + x * width, top + y * height, w * width, h * height],
                            wanted.get("plot", wanted["box"])):
            geometry.append(f"{name} plot differs from source by more than 1 pt")
    except (IndexError, ValueError):
        geometry.append(f"{name}: no valid declared plot layout")


def _texts(shapes, minimum, problems):
    from pptx.oxml.ns import qn

    texts = []
    for shape in shapes:
        if shape.has_text_frame and shape.text_frame.text.strip():
            frame = shape.text_frame
            texts.append(frame.text)
            for paragraph in frame.paragraphs:
                for run in paragraph.runs:
                    size = run.font.size or paragraph.font.size
                    if run.text.strip() and (size is None or size.pt < minimum):
                        problems.append(f"text below {minimum:g} pt or unspecified: {run.text!r}")
        if not shape.has_chart:
            continue
        chart = shape.chart
        for axis in (chart.category_axis, chart.value_axis):
            if not axis.visible:
                continue
            size = axis.tick_labels.font.size or chart.font.size
            if size is None or size.pt < minimum:
                problems.append(f"chart tick text below {minimum:g} pt or unspecified")
            title = axis._element.find(qn("c:title"))
            if title is not None:
                frame = axis.axis_title.text_frame
                texts.append(frame.text)
                for paragraph in frame.paragraphs:
                    for run in paragraph.runs:
                        size = run.font.size or paragraph.font.size
                        if run.text.strip() and (size is None or size.pt < minimum):
                            problems.append(f"chart title text below {minimum:g} pt or unspecified")
    return Counter(texts)


def _connector_geometry(named, expected, problems):
    sites = {"top": "0", "left": "1", "bottom": "2", "right": "3"}
    for name, endpoints in expected.items():
        shape = named.get(name)
        if shape is None:
            problems.append(f"missing connector {name}")
            continue
        for (node, side), kind in zip(endpoints, ("stCxn", "endCxn"), strict=False):
            outline = named.get(f"outline-{node}")
            if outline is None:
                continue
            connection = shape._element.xpath(f"./p:nvCxnSpPr/p:cNvCxnSpPr/a:{kind}")
            if len(connection) != 1 or (connection[0].get("id"), connection[0].get("idx")) != (
                str(outline.shape_id), sites[side]
            ):
                problems.append(f"{name} is not attached to {node}:{side}")


def check_parity(deck, expected, style, width, height):
    """Return independent data, text and declared geometry results for a saved deck."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def descendants(shapes, transform=(0, 0, 1, 1)):
        tx, ty, sx, sy = transform
        for shape in shapes:
            x, y, w, h = _dimensions(shape)
            box = [tx + x * sx, ty + y * sy, w * sx, h * sy]
            yield shape, box
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                xfrm = shape._element.grpSpPr.xfrm
                child_x, child_y = xfrm.chOff.x / EMU_PER_INCH, xfrm.chOff.y / EMU_PER_INCH
                child_w, child_h = xfrm.chExt.cx / EMU_PER_INCH, xfrm.chExt.cy / EMU_PER_INCH
                scale_x, scale_y = box[2] / child_w if child_w else 1, box[3] / child_h if child_h else 1
                yield from descendants(shape.shapes, (box[0] - child_x * scale_x, box[1] - child_y * scale_y,
                                                       scale_x, scale_y))

    data, text, geometry = [], [], []
    objects = list(descendants(deck.slides[0].shapes)) if len(deck.slides) == 1 else []
    shapes = [shape for shape, _ in objects]
    charts = [shape for shape in shapes if shape.has_chart]
    named = {shape.name: shape for shape in shapes}
    if not _box_matches([deck.slide_width / EMU_PER_INCH, deck.slide_height / EMU_PER_INCH], [width, height]):
        geometry.append("slide dimensions differ from source by more than 1 pt")
    if len(charts) != len(expected["charts"]):
        data.append(f"editable chart count {len(charts)} vs {len(expected['charts'])}")
    for index, (shape, model) in enumerate(zip(charts, expected["charts"], strict=False), 1):
        _data(shape.chart, model, f"chart {index}", data)
        _chart_geometry(shape, model, f"chart {index}", geometry, data)
    boxes = {shape.name: box for shape, box in objects}
    for name, box in expected.get("boxes", {}).items():
        if name not in boxes or not _box_matches(boxes[name], box):
            geometry.append(f"{name} differs from source by more than 1 pt or is missing")
    _connector_geometry(named, expected.get("connections", {}), geometry)
    observed = _texts(shapes, style["font"]["min"], text)
    wanted = Counter(expected["texts"])
    if observed != wanted:
        text.append(f"text differs: missing {list((wanted - observed).elements())[:5]!r}; "
                    f"unexpected {list((observed - wanted).elements())[:5]!r}")
    return [_check("data", data, f"{len(charts)} charts: source, caches, workbooks and axis ranges match"),
            _check("text", text, f"{sum(observed.values())} editable labels match; font floor checked"),
            _check("geometry", geometry, "slide, declared boxes, plots and connector attachments match within 1 pt"),
            {"name": "pptx_render_review", "status": "review",
             "detail": "Open in PowerPoint to inspect rendered clipping, overlap and grayscale."}]
