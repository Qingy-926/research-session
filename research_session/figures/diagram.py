"""Build an editable PowerPoint and vector diagram from an explicit layout."""

import argparse
import io
import json
import re
import sys
from pathlib import Path

from research_session.core.fs import sha256_bytes as sha256
from research_session.figures.bundle import (
    EAST_ASIAN_FONTS,
    LATIN_FONTS,
    installed_font_families,
    json_bytes,
    object_at,
    preview_png,
    print_style,
    real_at,
    save_bundle,
    text_at,
)

PALETTE = {
    "input": ("#e8f3f6", "#206678"),
    "process": ("#f0f2f7", "#4b5c85"),
    "decision": ("#fff3e2", "#915624"),
    "output": ("#edf5ec", "#416443"),
}
SIDES = {"top": 0, "left": 1, "bottom": 2, "right": 3}
EDGE_COLOR = "#485364"
PANEL_FILL = "#f5f7f8"
NODE_SIZE = 9.5
CAPTION_SIZE = 8


def layout_box(value, field, width, height):
    if not isinstance(value, list) or len(value) != 4:
        raise ValueError(f"{field}: expected left, top, width, height")
    x, y, w, h = (real_at(part, field) for part in value)
    if not (0 <= x <= width - w and 0 <= y <= height - h and w >= 0.4 and h >= 0.25):
        raise ValueError(f"{field}: box lies outside the canvas or has no room for text")
    return x, y, w, h


def read_layout(raw):
    spec = object_at(json.loads(raw), "diagram")
    width = real_at(spec.get("width_in"), "width_in")
    height = real_at(spec.get("height_in"), "height_in")
    if not 2.25 <= width <= 16 or not 1 <= height <= 12:
        raise ValueError("canvas: require width 2.25 to 16 inches and height 1 to 12 inches")
    if not isinstance(spec.get("nodes"), list) or not spec["nodes"]:
        raise ValueError("nodes: expected a nonempty list")
    if not isinstance(spec.get("edges"), list):
        raise ValueError("edges: expected a list")
    nodes = {}
    for index, raw_node in enumerate(spec["nodes"]):
        loc = f"nodes[{index}]"
        node = object_at(raw_node, loc)
        name = text_at(node.get("id"), f"{loc}.id")
        if not re.fullmatch("[A-Za-z][A-Za-z0-9_-]*", name) or name in nodes:
            raise ValueError(f"{loc}.id: expected a unique slug")
        text_at(node.get("label"), f"{loc}.label")
        text_at(node.get("source"), f"{loc}.source")
        role = node.get("role")
        if not isinstance(role, str) or role not in PALETTE:
            raise ValueError(f"{loc}.role: expected input, process, decision or output")
        if node.get("status", "confirmed") not in ("confirmed", "uncertain"):
            raise ValueError(f"{loc}.status: expected confirmed or uncertain")
        x, y, w, h = layout_box(node.get("box"), f"{loc}.box", width, height)
        for previous in nodes.values():
            px, py, pw, ph = previous["box"]
            if max(x, px) < min(x + w, px + pw) and max(y, py) < min(y + h, py + ph):
                raise ValueError(f"{loc}.box: overlaps {previous['id']}")
        nodes[name] = node
    edges = []
    shape_names = set(nodes)
    panels = spec.get("panels", [])
    if not isinstance(panels, list):
        raise ValueError("panels: expected a list")
    for index, raw_panel in enumerate(panels):
        loc = f"panels[{index}]"
        panel = object_at(raw_panel, loc)
        name = text_at(panel.get("id"), f"{loc}.id")
        text_at(panel.get("label"), f"{loc}.label")
        layout_box(panel.get("box"), f"{loc}.box", width, height)
        names = {f"panel-{name}", f"panel-title-{name}"}
        if not re.fullmatch("[A-Za-z][A-Za-z0-9_-]*", name) or shape_names & names:
            raise ValueError(f"{loc}.id: expected a unique slug")
        shape_names.update(names)
    for index, raw_edge in enumerate(spec["edges"], 1):
        loc = f"edges[{index - 1}]"
        edge = object_at(raw_edge, loc)
        for endpoint in ("from", "to"):
            name = text_at(edge.get(endpoint), f"{loc}.{endpoint}")
            if name not in nodes:
                raise ValueError(f"{loc}.{endpoint}: unknown node")
            side = text_at(edge.get(f"{endpoint}_side"), f"{loc}.{endpoint}_side")
            if side not in SIDES:
                raise ValueError(f"{loc}.{endpoint}_side: expected top, left, bottom or right")
        if edge["from"] == edge["to"]:
            raise ValueError(f"{loc}: add a separate step to depict a return loop")
        if "label" in edge:
            text_at(edge["label"], f"{loc}.label")
        if "source" in edge:
            text_at(edge["source"], f"{loc}.source")
        route = edge.get("route", "straight")
        if route not in ("straight", "elbow"):
            raise ValueError(f"{loc}.route: expected straight or elbow")
        if route == "elbow":
            points = edge_points(nodes, edge)
            start, end = points[0], points[-1]
            directions = {"right": (0, 1), "left": (0, -1), "bottom": (1, 1), "top": (1, -1)}
            axis, sign = directions[edge["from_side"]]
            if directions[edge["to_side"]] != (axis, -sign) or sign * (end[axis] - start[axis]) <= 0:
                raise ValueError(f"{loc}.route: elbow requires facing sides across an open gap")
        edge_id = f"{edge['from']}-to-{edge['to']}-{index}"
        if {edge_id, f"{edge_id}-label"} & shape_names:
            raise ValueError(f"{loc}: derived connector name conflicts with a node")
        shape_names.update((edge_id, f"{edge_id}-label"))
        edges.append((edge_id, edge))
    caption = text_at(spec["caption"], "caption") if "caption" in spec else None
    return width, height, nodes, edges, panels, caption


def anchor(node, side):
    x, y, width, height = node["box"]
    points = {
        "top": (x + width / 2, y), "left": (x, y + height / 2),
        "bottom": (x + width / 2, y + height), "right": (x + width, y + height / 2),
    }
    return points[side]


def edge_points(nodes, edge):
    start = anchor(nodes[edge["from"]], edge["from_side"])
    end = anchor(nodes[edge["to"]], edge["to_side"])
    if edge.get("route") != "elbow":
        return (start, end)
    mx, my = ((a + b) / 2 for a, b in zip(start, end, strict=False))
    if edge["from_side"] in ("left", "right"):
        return (start, (mx, start[1]), (mx, end[1]), end)
    return (start, (start[0], my), (end[0], my), end)


def label_center(points):
    if len(points) == 4 and points[1] != points[2]:
        start, end = points[:2]
        return ((start[0] + end[0]) / 2, start[1] - 0.12) if start[1] == end[1] else (
            start[0] + 0.16, (start[1] + end[1]) / 2
        )
    start, end = points[0], points[-1]
    return ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2 - 0.12)


def node_label(node):
    if node.get("status") == "uncertain":
        return node["label"] + "\n[UNCERTAIN]"
    return node["label"]


def render_powerpoint(width, height, nodes, edges, panels, caption):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Inches, Pt

    installed = installed_font_families()
    latin = next((family for family in LATIN_FONTS if family in installed), "DejaVu Sans")
    east_asian = next((family for family in EAST_ASIAN_FONTS if family in installed), "Noto Sans SC")

    def format_text(paragraph, size, color, *, heading=False):
        paragraph.alignment = PP_ALIGN.LEFT if heading else PP_ALIGN.CENTER
        paragraph.font.name = latin
        paragraph.font.size = Pt(size)
        paragraph.font.bold = heading
        paragraph.font.color.rgb = RGBColor.from_string(color)
        fallback = OxmlElement("a:ea")
        fallback.set("typeface", east_asian)
        paragraph.font._element.append(fallback)

    def clear_theme_effects(shape):
        for effect in shape._element.xpath("./p:style/a:effectRef"):
            effect.set("idx", "0")

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(width), Inches(height)
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    for panel in panels:
        x, y, w, h = panel["box"]
        area = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *(Inches(value) for value in (x, y, w, h)))
        area.name = f"panel-{panel['id']}"
        clear_theme_effects(area)
        area.fill.solid()
        area.fill.fore_color.rgb = RGBColor.from_string(PANEL_FILL[1:])
        area.line.fill.background()
        title = slide.shapes.add_textbox(Inches(x + .10), Inches(y + .06), Inches(w - .20), Inches(.20))
        title.name = f"panel-title-{panel['id']}"
        frame = title.text_frame
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = Pt(0)
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        frame.text = panel["label"]
        format_text(frame.paragraphs[0], NODE_SIZE, "1D2939", heading=True)
    if caption:
        notes = slide.notes_slide.notes_text_frame
        if notes is None:
            raise ValueError("missing notes text frame")
        notes.text = caption
    shapes = {}
    for name, node in nodes.items():
        fill, stroke = PALETTE[node["role"]]
        shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *(Inches(value) for value in node["box"]))
        shape.name = name
        clear_theme_effects(shape)
        shapes[name] = shape
        shape.fill.solid()
        shape.fill.fore_color.rgb = RGBColor.from_string(fill[1:].upper())
        shape.line.color.rgb = RGBColor.from_string(stroke[1:].upper())
        shape.line.width = Pt(0.8)
        tf = shape.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Pt(5)
        tf.margin_top = tf.margin_bottom = Pt(2)
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf.text = node_label(node)
        for paragraph in tf.paragraphs:
            format_text(paragraph, NODE_SIZE, "1D2939")
    for name, edge in edges:
        points = edge_points(nodes, edge)
        start, end = points[0], points[-1]
        kind = MSO_CONNECTOR.ELBOW if edge.get("route") == "elbow" else MSO_CONNECTOR.STRAIGHT
        arrow = slide.shapes.add_connector(kind, *(Inches(pos) for pos in (*start, *end)))
        arrow.name = name
        clear_theme_effects(arrow)
        arrow.begin_connect(shapes[edge["from"]], SIDES[edge["from_side"]])
        arrow.end_connect(shapes[edge["to"]], SIDES[edge["to_side"]])
        # PowerPoint's elbow preset starts horizontally. Rotate its frame for vertical ports.
        if kind == MSO_CONNECTOR.ELBOW and edge["from_side"] in ("top", "bottom"):
            xfrm = arrow._element.spPr.xfrm
            center_x, center_y = (a + b for a, b in zip(start, end, strict=False))
            dx, dy = (abs(a - b) for a, b in zip(start, end, strict=False))
            xfrm.x, xfrm.y = Inches((center_x - dy) / 2), Inches((center_y - dx) / 2)
            xfrm.cx, xfrm.cy = Inches(dy), Inches(dx)
            arrow.rotation = 90
            xfrm.flipH, xfrm.flipV = end[1] < start[1], end[0] > start[0]
        arrow.line.width = Pt(0.9)
        arrow.line.color.rgb = RGBColor.from_string(EDGE_COLOR[1:])
        element = OxmlElement("a:tailEnd")
        element.set("type", "triangle")
        arrow.line._get_or_add_ln().append(element)
        if edge.get("label"):
            cx, cy = label_center(points)
            caption = slide.shapes.add_textbox(Inches(cx - 0.45), Inches(cy - 0.08),
                                               Inches(0.9), Inches(0.16))
            caption.name = f"{name}-label"
            frame = caption.text_frame
            frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = Pt(0)
            p = frame.paragraphs[0]
            p.text = edge["label"]
            format_text(p, CAPTION_SIZE, EDGE_COLOR[1:])
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def render_vector(width, height, nodes, edges, panels, *, preview=False):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.patches import FancyArrowPatch, Rectangle
    from matplotlib.path import Path as VectorPath

    with plt.rc_context(print_style()):
        fig = plt.figure(figsize=(width, height))
        try:
            ax = fig.add_axes((0, 0, 1, 1), xlim=(0, width), ylim=(height, 0))
            ax.set_axis_off()
            for panel in panels:
                x, y, w, h = panel["box"]
                box = Rectangle((x, y), w, h, facecolor=PANEL_FILL, edgecolor="none", zorder=1)
                box.set_gid(f"panel-{panel['id']}")
                ax.add_patch(box)
                title = ax.text(x + .10, y + .16, panel["label"], va="center",
                                fontsize=NODE_SIZE, fontweight="bold", zorder=3)
                title.set_gid(f"panel-title-{panel['id']}")
            for name, node in nodes.items():
                fill, stroke = PALETTE[node["role"]]
                x, y, w, h = node["box"]
                box = Rectangle((x, y), w, h, facecolor=fill, edgecolor=stroke,
                                linewidth=0.8, zorder=2)
                box.set_gid(f"node-{name}")
                ax.add_patch(box)
                label = ax.text(x + w / 2, y + h / 2, node_label(node), ha="center", va="center",
                                fontsize=NODE_SIZE, zorder=3)
                label.set_gid(f"label-{name}")
            for name, edge in edges:
                points = edge_points(nodes, edge)
                geometry: dict = ({"path": VectorPath(points)} if len(points) > 2 else
                            {"posA": points[0], "posB": points[-1]})
                arrow = FancyArrowPatch(**geometry, arrowstyle="-|>", shrinkA=0, shrinkB=0,
                                        mutation_scale=9, color=EDGE_COLOR, linewidth=0.9, zorder=2)
                arrow.set_gid(f"connector-{name}")
                ax.add_patch(arrow)
                if edge.get("label"):
                    caption = ax.text(*label_center(points), edge["label"], ha="center", va="center",
                                      fontsize=CAPTION_SIZE, color=EDGE_COLOR, zorder=3)
                    caption.set_gid(f"label-{name}")
            if preview:
                return preview_png(fig)
            files = {}
            for extension, metadata in (("svg", {"Date": None}), ("pdf", {"CreationDate": None})):
                buffer = io.BytesIO()
                fig.savefig(buffer, format=extension, metadata=metadata)
                files[f"diagram.{extension}"] = buffer.getvalue()
            return files
        finally:
            plt.close(fig)


def build_bundle(spec_path, output_dir, *, preview=False):
    if output_dir.exists():
        raise ValueError("output directory already exists")
    raw = spec_path.read_bytes()
    width, height, nodes, edges, panels, caption = read_layout(raw)
    files = render_vector(width, height, nodes, edges, panels, preview=preview)
    if not preview:
        files["diagram.pptx"] = render_powerpoint(width, height, nodes, edges, panels, caption)
        files["diagram.json"] = raw
        files["sources.json"] = json_bytes({
            "rebuild": "python research_diagram.py diagram.json <new-output-dir>",
            **({"caption": caption} if caption else {}),
            "outputs": {name: sha256(contents) for name, contents in files.items()},
        })
    save_bundle(output_dir, files)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args(argv)
    try:
        build_bundle(args.spec, args.output_dir)
    except (OSError, ValueError, ImportError, OverflowError) as error:
        print(f"research_diagram: {error}", file=sys.stderr)
        return 2
    print(args.output_dir.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
