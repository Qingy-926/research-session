"""Build an editable PowerPoint and vector diagram from an explicit layout."""

import argparse
import io
import json
import re
import sys
from pathlib import Path

from figure_bundle import (
    EAST_ASIAN_FONTS, LATIN_FONTS, installed_font_families, json_bytes,
    object_at, print_style, real_at, save_bundle, sha256, text_at,
)


PALETTE = {
    "input": ("#e8f3f6", "#206678"),
    "process": ("#f0f2f7", "#4b5c85"),
    "decision": ("#fff3e2", "#915624"),
    "output": ("#edf5ec", "#416443"),
}
SIDES = {"top": 0, "left": 1, "bottom": 2, "right": 3}
EDGE_COLOR = "#485364"
NODE_SIZE = 9.5
CAPTION_SIZE = 8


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
        box = node.get("box")
        if not isinstance(box, list) or len(box) != 4:
            raise ValueError(f"{loc}.box: expected left, top, width, height")
        x, y, w, h = (real_at(value, f"{loc}.box") for value in box)
        if not (0 <= x <= width - w and 0 <= y <= height - h and w >= 0.4 and h >= 0.25):
            raise ValueError(f"{loc}.box: node lies outside the canvas or has no room for text")
        for previous in nodes.values():
            px, py, pw, ph = previous["box"]
            if max(x, px) < min(x + w, px + pw) and max(y, py) < min(y + h, py + ph):
                raise ValueError(f"{loc}.box: overlaps {previous['id']}")
        nodes[name] = node
    edges = []
    shape_names = set(nodes)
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
        edge_id = f"{edge['from']}-to-{edge['to']}-{index}"
        if {edge_id, f"{edge_id}-label"} & shape_names:
            raise ValueError(f"{loc}: derived connector name conflicts with a node")
        shape_names.update((edge_id, f"{edge_id}-label"))
        edges.append((edge_id, edge))
    return width, height, nodes, edges


def anchor(node, side):
    x, y, width, height = node["box"]
    points = {
        "top": (x + width / 2, y), "left": (x, y + height / 2),
        "bottom": (x + width / 2, y + height), "right": (x + width, y + height / 2),
    }
    return points[side]


def label_center(start, end):
    return ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2 - 0.12)


def node_label(node):
    if node.get("status") == "uncertain":
        return node["label"] + "\n[UNCERTAIN]"
    return node["label"]


def render_powerpoint(width, height, nodes, edges):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Inches, Pt

    installed = installed_font_families()
    latin = next((family for family in LATIN_FONTS if family in installed), "DejaVu Sans")
    east_asian = next((family for family in EAST_ASIAN_FONTS if family in installed), "Noto Sans SC")

    def format_text(paragraph, size, color):
        paragraph.alignment = PP_ALIGN.CENTER
        paragraph.font.name = latin
        paragraph.font.size = Pt(size)
        paragraph.font.bold = False
        paragraph.font.color.rgb = RGBColor.from_string(color)
        fallback = OxmlElement("a:ea")
        fallback.set("typeface", east_asian)
        paragraph.font._element.append(fallback)

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(width), Inches(height)
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    shapes = {}
    for name, node in nodes.items():
        fill, stroke = PALETTE[node["role"]]
        shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *(Inches(value) for value in node["box"]))
        shape.name = name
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
        start = anchor(nodes[edge["from"]], edge["from_side"])
        end = anchor(nodes[edge["to"]], edge["to_side"])
        arrow = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *(Inches(pos) for pos in (*start, *end)))
        arrow.name = name
        arrow.begin_connect(shapes[edge["from"]], SIDES[edge["from_side"]])
        arrow.end_connect(shapes[edge["to"]], SIDES[edge["to_side"]])
        arrow.line.width = Pt(0.9)
        arrow.line.color.rgb = RGBColor.from_string(EDGE_COLOR[1:])
        element = OxmlElement("a:tailEnd")
        element.set("type", "triangle")
        arrow.line._get_or_add_ln().append(element)
        if edge.get("label"):
            cx, cy = label_center(start, end)
            caption = slide.shapes.add_textbox(Inches(cx - 0.45), Inches(cy - 0.08),
                                               Inches(0.9), Inches(0.16))
            caption.name = f"{name}-label"
            frame = caption.text_frame
            frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
            p = frame.paragraphs[0]
            p.text = edge["label"]
            format_text(p, CAPTION_SIZE, EDGE_COLOR[1:])
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def render_vector(width, height, nodes, edges):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.patches import FancyArrowPatch, Rectangle

    with plt.rc_context(print_style()):
        fig = plt.figure(figsize=(width, height))
        try:
            ax = fig.add_axes([0, 0, 1, 1], xlim=(0, width), ylim=(height, 0))
            ax.set_axis_off()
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
                start = anchor(nodes[edge["from"]], edge["from_side"])
                end = anchor(nodes[edge["to"]], edge["to_side"])
                arrow = FancyArrowPatch(start, end, arrowstyle="-|>", shrinkA=0, shrinkB=0,
                                        mutation_scale=9, color=EDGE_COLOR, linewidth=0.9, zorder=2)
                arrow.set_gid(f"connector-{name}")
                ax.add_patch(arrow)
                if edge.get("label"):
                    caption = ax.text(*label_center(start, end), edge["label"], ha="center", va="center",
                                      fontsize=CAPTION_SIZE, color=EDGE_COLOR, zorder=3)
                    caption.set_gid(f"label-{name}")
            files = {}
            for extension, metadata in (("svg", {"Date": None}), ("pdf", {"CreationDate": None})):
                buffer = io.BytesIO()
                fig.savefig(buffer, format=extension, metadata=metadata)
                files[f"diagram.{extension}"] = buffer.getvalue()
            return files
        finally:
            plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.output_dir.exists():
            raise ValueError("output directory already exists")
        raw = args.spec.read_bytes()
        width, height, nodes, edges = read_layout(raw)
        files = render_vector(width, height, nodes, edges)
        files["diagram.pptx"] = render_powerpoint(width, height, nodes, edges)
        files["diagram.json"] = raw
        files["sources.json"] = json_bytes({
            "rebuild": "python research_diagram.py diagram.json <new-output-dir>",
            "outputs": {name: sha256(contents) for name, contents in files.items()},
        })
        save_bundle(args.output_dir, files)
    except (OSError, ValueError, ImportError, OverflowError) as error:
        print(f"research_diagram: {error}", file=sys.stderr)
        return 2
    print(args.output_dir.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
