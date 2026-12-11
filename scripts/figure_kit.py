# pyright: basic
"""Style, template and quality checks for the research-session figure skill."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.patches import Circle, FancyArrowPatch, Polygon, Rectangle
from matplotlib.path import Path as VectorPath
from matplotlib.legend import Legend
from matplotlib.text import Annotation, Text
from matplotlib.transforms import Bbox

from figure_bundle import installed_font_families, json_bytes, list_templates, preview_png, save_bundle, sha256

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
STYLES_DIR = PLUGIN_ROOT / "references/styles"
TEMPLATES_DIR = PLUGIN_ROOT / "references/templates"
ASSETS_DIR = PLUGIN_ROOT / "assets/research-session"
STEMS = {"flow": "workflow", "ecg-waveform": "ecg-waveform", "roc": "roc"}
ECG_PANEL_TEMPLATES = {"ecg-stacked", "ecg-fiducials", "ecg-baseline"}
ECG_TABLE_TEMPLATES = {"eer-series", "eer-bars"}
ECG_DIAGRAM_TEMPLATES = {"matrix", "auth-flow", "cnn-2d"}
SIDES = ("top", "left", "bottom", "right")


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(f"missing file: {path.name}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"{path.name}: invalid JSON at line {error.lineno}") from error


def _object(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field}: expected an object")
    return value


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: expected nonempty text")
    return value


def _real(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field}: expected a finite number")
    return float(value)


def _integer(value, field):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field}: expected an integer")
    return value


def _choice(value, choices, field):
    if value not in choices:
        raise ValueError(f"{field}: expected one of {', '.join(choices)}")
    return value


def _sha(path: Path) -> str:
    return sha256(path.read_bytes())


def load_style(name: str):
    path = STYLES_DIR / f"{name}.json"
    if not path.exists():
        raise ValueError(f"unknown style: {name}")
    style = _object(_read_json(path), "style")
    style["_name"] = name
    style["_sha256"] = _sha(path)
    installed = installed_font_families()
    stack = [family for family in style["font"]["stack"] if family in installed]
    style["_fonts"] = stack or ["DejaVu Sans"]
    if "panel_stack" in style["font"]:
        style["_panel_font"] = next(
            (family for family in style["font"]["panel_stack"] if family in installed), "DejaVu Serif"
        )
    if style["font"]["family"] not in ("sans-serif", "serif"):
        raise ValueError("style.font.family: expected sans-serif or serif")
    if not isinstance(style.get("formats"), list) or not set(style["formats"]) <= {"pdf", "svg", "png"}:
        raise ValueError("style.formats: expected pdf, svg or png")
    for key in ("ink", "muted", "panel", "panel_rule", "grid", "note", "edge"):
        _text(style["colors"].get(key), f"style.colors.{key}")
    for name, role in style["roles"].items():
        _text(role.get("fill"), f"style.roles.{name}.fill")
        _text(role.get("stroke"), f"style.roles.{name}.stroke")
    return style


def load_template_defaults(name: str):
    definition = _object(_read_json(TEMPLATES_DIR / f"{name}.json"), "template")
    defaults = _object(definition.get("defaults"), "template.defaults")
    return definition, defaults


def _rc(style):
    font = style["font"]
    family = font["family"]
    return {
        "font.family": family,
        "font.sans-serif": style["_fonts"],
        "font.serif": style["_fonts"],
        "font.size": font["size"],
        "axes.labelsize": font["size"],
        "axes.titlesize": font["title"],
        "xtick.labelsize": font["small"],
        "ytick.labelsize": font["small"],
        "axes.linewidth": style["line"]["axis"],
        "axes.spines.top": style["spines"]["top"],
        "axes.spines.right": style["spines"]["right"],
        "axes.labelcolor": style["colors"]["ink"],
        "axes.edgecolor": style["colors"]["muted"],
        "xtick.color": style["colors"]["muted"],
        "ytick.color": style["colors"]["muted"],
        "text.color": style["colors"]["ink"],
        "axes.unicode_minus": False,
        "axes.axisbelow": True,
        "pdf.fonttype": 42,
        "svg.fonttype": "none",
        "svg.hashsalt": "research-session-figures-v1",
        "figure.facecolor": "white",
        "savefig.facecolor": "white",
    }


def _text_width(text: str, style):
    key = (style["_fonts"][0], float(style["font"]["size"]), text)
    cached = _TEXT_WIDTH_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        from matplotlib.font_manager import FontProperties
        from matplotlib.textpath import TextPath

        prop = FontProperties(family=style["_fonts"][0], size=style["font"]["size"])
        width = TextPath((0, 0), text, prop=prop).get_extents().width / 72.0
    except (ImportError, OSError, RuntimeError, ValueError):
        width = len(text) * 0.006 * style["font"]["size"]
    _TEXT_WIDTH_CACHE[key] = width
    return width


def _wrap_to_width(value: str, max_width: float, style):
    lines = []
    for paragraph in value.split("\n"):
        current = ""
        for word in paragraph.split():
            candidate = word if not current else f"{current} {word}"
            if not current or _text_width(candidate, style) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return "\n".join(lines)


_TEXT_WIDTH_CACHE = {}


def _icon_library():
    return _object(_read_json(ASSETS_DIR / "icons.json"), "icons")


def _draw_icon(ax, name: str, x: float, y: float, size: float, color: str, line_width: float):
    library = _icon_library()
    icon = _object(library["icons"].get(name), f"icons.{name}")
    view_width, view_height = library["view"]
    scale = size / max(view_width, view_height)
    for stroke in icon.get("strokes", []):
        points = [(x + px * scale, y + py * scale) for px, py in stroke]
        ax.plot([point[0] for point in points], [point[1] for point in points],
                color=color, linewidth=line_width, solid_capstyle="round", zorder=4)
    for cx, cy, radius in icon.get("circles", []):
        ax.add_patch(Circle((x + cx * scale, y + cy * scale), radius * scale,
                            fill=False, edgecolor=color, linewidth=line_width, zorder=4))
    for rx, ry, width, height in icon.get("rects", []):
        ax.add_patch(Rectangle((x + rx * scale, y + ry * scale), width * scale, height * scale,
                               fill=False, edgecolor=color, linewidth=line_width, zorder=4))
    for cx, cy, rx, ry in icon.get("ellipses", []):
        from matplotlib.patches import Ellipse

        ax.add_patch(Ellipse((x + cx * scale, y + cy * scale), 2 * rx * scale, 2 * ry * scale,
                             fill=False, edgecolor=color, linewidth=line_width, zorder=4))


def _anchor(box, side):
    x, y, width, height = box
    points = {
        "top": (x + width / 2, y),
        "left": (x, y + height / 2),
        "bottom": (x + width / 2, y + height),
        "right": (x + width, y + height / 2),
    }
    return points[side]


def _default_sides(source, target):
    if target["column"] > source["column"]:
        return "right", "left"
    if target["column"] < source["column"]:
        return "left", "right"
    if target["row"] > source["row"]:
        return "bottom", "top"
    return "top", "bottom"


def _edge_sides(source, target, edge):
    from_side = edge.get("from_side")
    to_side = edge.get("to_side")
    if from_side is None or to_side is None:
        default_from, default_to = _default_sides(source, target)
        from_side = from_side or default_from
        to_side = to_side or default_to
    _choice(from_side, SIDES, "edge.from_side")
    _choice(to_side, SIDES, "edge.to_side")
    return from_side, to_side


def _edge_points(boxes, source, target, edge):
    from_side, to_side = _edge_sides(source, target, edge)
    start = _anchor(boxes[source["id"]], from_side)
    end = _anchor(boxes[target["id"]], to_side)
    if edge.get("route") == "straight":
        return [start, end]
    if abs(start[0] - end[0]) < 0.02 or abs(start[1] - end[1]) < 0.02:
        return [start, end]
    if from_side in ("left", "right"):
        middle = (start[0] + end[0]) / 2
        return [start, (middle, start[1]), (middle, end[1]), end]
    middle = (start[1] + end[1]) / 2
    return [start, (start[0], middle), (end[0], middle), end]


def _edge_label_position(points):
    if len(points) == 4:
        first, second = points[1], points[2]
        middle = ((first[0] + second[0]) / 2, (first[1] + second[1]) / 2)
        if abs(first[0] - second[0]) < 1e-6:
            return middle[0] + 0.10, middle[1]
        return middle[0], middle[1] - 0.10
    start, end = points[0], points[-1]
    return (start[0] + end[0]) / 2, (start[1] + end[1]) / 2 - 0.10


def _validate_flow(spec, defaults):
    columns = spec.get("columns")
    if not isinstance(columns, list) or not columns:
        raise ValueError("columns: expected a nonempty list")
    for index, column in enumerate(columns):
        _text(_object(column, f"columns[{index}]").get("title"), f"columns[{index}].title")
        weight = column.get("weight", 1)
        if _real(weight, f"columns[{index}].weight") <= 0:
            raise ValueError(f"columns[{index}].weight: expected a positive number")
    nodes = spec.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("nodes: expected a nonempty list")
    seen = set()
    slots = set()
    for index, raw in enumerate(nodes):
        loc = f"nodes[{index}]"
        node = _object(raw, loc)
        name = _text(node.get("id"), f"{loc}.id")
        if not re.fullmatch("[A-Za-z][A-Za-z0-9_-]*", name):
            raise ValueError(f"{loc}.id: expected a slug")
        if name in seen:
            raise ValueError(f"{loc}.id: duplicate {name}")
        seen.add(name)
        column = _integer(node.get("column"), f"{loc}.column")
        row = _integer(node.get("row"), f"{loc}.row")
        if not 0 <= column < len(columns) or row < 0:
            raise ValueError(f"{loc}: column or row outside the layout")
        if (column, row) in slots:
            raise ValueError(f"{loc}: two nodes occupy column {column}, row {row}")
        slots.add((column, row))
        kind = node.get("type", "box")
        _choice(kind, ("box", "diamond", "image-grid", "text"), f"{loc}.type")
        if kind in ("box", "diamond", "text"):
            _text(node.get("text"), f"{loc}.text")
        if kind == "box":
            if node.get("role") not in ("input", "process", "decision", "output"):
                raise ValueError(f"{loc}.role: expected input, process, decision or output")
        if kind == "diamond" and node.get("role", "decision") != "decision":
            raise ValueError(f"{loc}.role: diamond nodes use decision")
        if kind == "image-grid":
            items = node.get("items")
            if not isinstance(items, list) or not items:
                raise ValueError(f"{loc}.items: expected a nonempty list")
            for item_index, item in enumerate(items):
                item = _object(item, f"{loc}.items[{item_index}]")
                _text(item.get("label"), f"{loc}.items[{item_index}].label")
                values = item.get("values")
                if not isinstance(values, list) or len(values) != 8 or any(
                    not isinstance(row_values, list) or len(row_values) != 8 for row_values in values
                ):
                    raise ValueError(f"{loc}.items[{item_index}].values: expected an 8 by 8 grid")
                for row_values in values:
                    for value in row_values:
                        number = _real(value, f"{loc}.items[{item_index}].values")
                        if not 0 <= number <= 16:
                            raise ValueError(f"{loc}.items[{item_index}].values: expected values from 0 to 16")
        if "icon" in node:
            _text(node["icon"], f"{loc}.icon")
    edges = spec.get("edges", [])
    if not isinstance(edges, list):
        raise ValueError("edges: expected a list")
    for index, raw in enumerate(edges):
        loc = f"edges[{index}]"
        edge = _object(raw, loc)
        for endpoint in ("from", "to"):
            if edge.get(endpoint) not in seen:
                raise ValueError(f"{loc}.{endpoint}: unknown node")
        if edge["from"] == edge["to"]:
            raise ValueError(f"{loc}: self edges are not supported")
        if "label" in edge:
            _text(edge["label"], f"{loc}.label")
    rows = max(node["row"] for node in nodes) + 1
    return columns, nodes, edges, rows


def _render_flow(spec, style):
    _, defaults = load_template_defaults("flow")
    defaults = {**defaults, **style.get("template_defaults", {}).get("flow", {})}
    columns, nodes, edges, rows = _validate_flow(spec, defaults)
    width = _real(spec.get("width_in", style["canvas"]["width_in"]), "width_in")
    height = _real(spec.get("height_in", style["canvas"]["height_in"]), "height_in")
    margin = defaults["margin_in"]
    gap = defaults["panel_gap_in"]
    panel_top = defaults["panel_top_in"]
    panel_bottom = height - defaults["panel_bottom_in"]
    weights = [float(column.get("weight", 1)) for column in columns]
    usable = width - 2 * margin - gap * (len(columns) - 1)
    widths = [usable * weight / sum(weights) for weight in weights]
    xs = []
    cursor = margin
    for panel_width in widths:
        xs.append(cursor)
        cursor += panel_width + gap
    raw_notes = spec.get("notes", [])
    if not isinstance(raw_notes, list):
        raise ValueError("notes: expected a list")
    notes = {}
    for index, item in enumerate(raw_notes):
        item = _object(item, f"notes[{index}]")
        column = _integer(item.get("column"), f"notes[{index}].column")
        notes[column] = _text(item.get("text"), f"notes[{index}].text")
    if defaults.get("layout") == "compact":
        from figure_compact_flow import render_compact_flow

        if any(not 0 <= column < len(columns) for column in notes) or len(raw_notes) != len(notes):
            raise ValueError("compact flow: notes must identify distinct stages in the layout")
        return render_compact_flow(columns, nodes, edges, notes, style, width, spec.get("footnote"))
    content_top = panel_top + defaults["content_top_offset_in"]
    content_bottom = panel_bottom - (0.30 if notes else 0.10)
    row_height = (content_bottom - content_top) / rows
    boxes = {}
    layout = {
        "width_in": width, "height_in": height,
        "panels": [], "nodes": [], "edges": [], "notes": [], "footnote": spec.get("footnote"),
    }

    fig = plt.figure(figsize=(width, height))
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, width), ylim=(height, 0))
    ax.set_axis_off()
    colors = style["colors"]
    for index, column in enumerate(columns):
        x = xs[index]
        panel_width = widths[index]
        panel = Rectangle((x, panel_top), panel_width, panel_bottom - panel_top,
                          facecolor=colors["panel"], edgecolor="none", zorder=1)
        panel.set_gid(f"panel-{index}")
        ax.add_patch(panel)
        layout["panels"].append({
            "id": index, "box": (x, panel_top, panel_width, panel_bottom - panel_top),
            "title": column["title"], "title_x": x + 0.08,
            "title_y": panel_top + defaults["panel_title_offset_in"],
            "fill": colors["panel"], "rule": colors["panel_rule"],
        })
        ax.plot([x, x + panel_width], [panel_top + 0.04, panel_top + 0.04],
                color=colors["panel_rule"], linewidth=style["line"]["panel"], zorder=2)
        title = ax.text(x + 0.08, panel_top + defaults["panel_title_offset_in"], column["title"],
                        ha="left", va="center", fontsize=style["font"]["panel"],
                        fontweight="bold", color=colors["ink"], zorder=3)
        title.set_gid(f"panel-title-{index}")

    for raw in nodes:
        node = _object(raw, "node")
        column = node["column"]
        row = node["row"]
        kind = node.get("type", "box")
        center_y = content_top + (row + 0.5) * row_height
        inner_width = widths[column] - 2 * defaults["node_inset_in"]
        if kind == "image-grid":
            items = node["items"]
            item_gap = defaults["grid_gap_in"]
            grid_width = (inner_width - item_gap * (len(items) - 1)) / len(items)
            cell = min(grid_width, row_height * 0.66) / 8
            grid_size = cell * 8
            total_width = grid_size * len(items) + item_gap * (len(items) - 1)
            x0 = xs[column] + (widths[column] - total_width) / 2
            y0 = center_y - (grid_size + 0.22) / 2
            cells = []
            labels = []
            for item_index, item in enumerate(items):
                item_x = x0 + item_index * (grid_size + item_gap)
                for row_index, row_values in enumerate(item["values"]):
                    for column_index, value in enumerate(row_values):
                        shade = 1 - float(value) / 16
                        cell_patch = Rectangle(
                            (item_x + column_index * cell, y0 + row_index * cell),
                            cell, cell, facecolor=str(shade), edgecolor="none", zorder=2,
                        )
                        cell_patch.set_gid(f"node-{node['id']}-{item_index}-cell-{row_index}-{column_index}")
                        ax.add_patch(cell_patch)
                        cells.append({"box": (item_x + column_index * cell, y0 + row_index * cell,
                                              cell, cell), "shade": shade})
                label = ax.text(item_x + grid_size / 2, y0 + grid_size + defaults["grid_label_gap_in"],
                                item["label"], ha="center", va="center",
                                fontsize=style["font"]["small"], color=colors["ink"], zorder=3)
                label.set_gid(f"node-{node['id']}-{item_index}-label")
                labels.append({"x": item_x + grid_size / 2,
                               "y": y0 + grid_size + defaults["grid_label_gap_in"],
                               "text": item["label"]})
            layout["nodes"].append({
                "kind": "image-grid", "id": node["id"], "cells": cells, "labels": labels,
                "fill": colors["ink"],
            })
            boxes[node["id"]] = (x0, y0, total_width, grid_size + 0.22)
            layout["nodes"][-1]["box"] = boxes[node["id"]]
            continue
        if kind == "text":
            wrapped = _wrap_to_width(node["text"], widths[column] - 0.20, style)
            value = ax.text(xs[column] + widths[column] / 2, center_y,
                            wrapped,
                            ha="center", va="center",
                            fontsize=style["font"]["size"], color=colors["ink"], zorder=3)
            value.set_gid(f"label-{node['id']}")
            boxes[node["id"]] = (xs[column], center_y, 0, 0)
            layout["nodes"].append({
                "kind": "text", "id": node["id"], "text": wrapped,
                "x": xs[column] + widths[column] / 2, "y": center_y,
                "width": widths[column] - 0.20, "color": colors["ink"],
            })
            continue
        if kind == "diamond":
            box_width = min(inner_width, defaults["diamond_max_width_in"])
            box_height = min(defaults["diamond_height_in"], row_height * 0.92)
            x = xs[column] + (widths[column] - box_width) / 2
            y = center_y - box_height / 2
            role = style["roles"]["decision"]
            diamond = Polygon(
                [(x + box_width / 2, y), (x + box_width, y + box_height / 2),
                 (x + box_width / 2, y + box_height), (x, y + box_height / 2)],
                closed=True, facecolor=role["fill"], edgecolor=role["stroke"],
                linewidth=style["line"]["node"], zorder=2,
            )
            diamond.set_gid(f"node-{node['id']}")
            ax.add_patch(diamond)
            wrapped = _wrap_to_width(node["text"], box_width * 0.74, style)
            value = ax.text(x + box_width / 2, y + box_height / 2,
                            wrapped,
                            ha="center", va="center",
                            fontsize=style["font"]["size"], color=colors["ink"], zorder=3)
            value.set_gid(f"label-{node['id']}")
            boxes[node["id"]] = (x, y, box_width, box_height)
            layout["nodes"].append({
                "kind": "diamond", "id": node["id"], "box": (x, y, box_width, box_height),
                "corners": [(x + box_width / 2, y), (x + box_width, y + box_height / 2),
                            (x + box_width / 2, y + box_height), (x, y + box_height / 2)],
                "text": wrapped,
                "text_box": (x + box_width * 0.13, y + box_height * 0.15,
                             box_width * 0.74, box_height * 0.70),
                "fill": role["fill"], "stroke": role["stroke"], "color": colors["ink"],
            })
            continue
        box_width = min(inner_width, defaults["box_max_width_in"])
        box_height = min(defaults["box_height_in"], row_height * 0.62)
        x = xs[column] + (widths[column] - box_width) / 2
        y = center_y - box_height / 2
        role = style["roles"][node["role"]]
        stroke = role["stroke"]
        if "accent" in node:
            accent = node["accent"]
            if not isinstance(accent, int) or not 0 <= accent < len(colors["accent"]):
                raise ValueError(f"nodes.{node['id']}.accent: outside the style palette")
            stroke = colors["accent"][accent]
        box = Rectangle((x, y), box_width, box_height, facecolor=role["fill"], edgecolor=stroke,
                        linewidth=style["line"]["node"], zorder=2)
        box.set_gid(f"node-{node['id']}")
        ax.add_patch(box)
        text_center = x + box_width / 2
        text_align = "center"
        text_width = box_width - 0.12
        if "icon" in node:
            icon_size = min(0.30, box_height * 0.48)
            _draw_icon(ax, node["icon"], x + 0.10, center_y - icon_size / 2,
                       icon_size, stroke, style["line"]["node"])
            icon_offset = 0.44
            text_center = x + icon_offset
            text_align = "left"
            text_width = box_width - icon_offset - 0.08
        wrapped = _wrap_to_width(node["text"], text_width, style)
        value = ax.text(text_center, center_y, wrapped,
                        ha=text_align, va="center", fontsize=style["font"]["size"],
                        color=colors["ink"], linespacing=1.18, zorder=3)
        value.set_gid(f"label-{node['id']}")
        boxes[node["id"]] = (x, y, box_width, box_height)
        layout["nodes"].append({
            "kind": "box", "id": node["id"], "box": (x, y, box_width, box_height),
            "fill": role["fill"], "stroke": stroke, "text": wrapped,
            "text_box": (text_center if text_align == "left" else text_center - text_width / 2,
                         center_y - box_height / 2, text_width, box_height),
            "text_align": text_align, "color": colors["ink"],
            "icon": node.get("icon"), "icon_x": x + 0.10,
            "icon_y": center_y - (min(0.30, box_height * 0.48)) / 2,
            "icon_size": min(0.30, box_height * 0.48),
        })

    node_by_id = {node["id"]: node for node in nodes}
    for index, edge in enumerate(edges):
        source = node_by_id[edge["from"]]
        target = node_by_id[edge["to"]]
        points = _edge_points(boxes, source, target, edge)
        if len(points) > 2:
            geometry = {"path": VectorPath(points)}
        else:
            geometry = {"posA": points[0], "posB": points[-1]}
        arrow = FancyArrowPatch(**geometry, arrowstyle="-|>", shrinkA=0, shrinkB=0,
                                mutation_scale=style["arrow"]["scale"], color=colors["edge"],
                                linewidth=style["line"]["arrow"], zorder=2)
        arrow.set_gid(f"connector-{index}")
        ax.add_patch(arrow)
        from_side, to_side = _edge_sides(source, target, edge)
        record = {"id": index, "points": points, "label": edge.get("label"), "color": colors["edge"],
                  "source": (source["id"], from_side), "target": (target["id"], to_side)}
        if edge.get("label"):
            label_x, label_y = _edge_label_position(points)
            value = ax.text(label_x, label_y, edge["label"], ha="center", va="center",
                            fontsize=style["font"]["small"], color=colors["edge"],
                            bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.6}, zorder=4)
            value.set_gid(f"edge-label-{index}")
            record["label_x"], record["label_y"] = label_x, label_y
        layout["edges"].append(record)

    for item in spec.get("notes", []):
        column = _integer(item.get("column"), "notes.column")
        if not 0 <= column < len(columns):
            raise ValueError("notes.column: outside the layout")
        note = ax.text(xs[column] + widths[column] / 2, panel_bottom - defaults["note_offset_in"],
                       item["text"], ha="center", va="center", fontsize=style["font"]["small"],
                       color=colors["note"], linespacing=1.18, zorder=3)
        note.set_gid(f"note-{column}")
        layout["notes"].append({
            "column": column, "text": item["text"], "color": colors["note"],
            "x": xs[column] + widths[column] / 2,
            "y": panel_bottom - defaults["note_offset_in"],
            "width": widths[column] - 0.10,
        })

    if spec.get("footnote"):
        footer = ax.text(width / 2, height - 0.04, spec["footnote"], ha="center", va="bottom",
                         fontsize=style["font"]["small"], color=colors["muted"], zorder=3)
        footer.set_gid("footnote")
        layout["footnote"] = {"text": spec["footnote"], "color": colors["muted"],
                              "x": width / 2, "y": height - 0.04}
    return fig, {"width_in": width, "height_in": height, "flow_layout": layout}


def _read_csv(path: Path, fields):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = [field for field in fields if field not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path.name}: missing columns {', '.join(missing)}")
        return list(reader)


def _series_values(rows, field):
    values = []
    for index, row in enumerate(rows, 2):
        try:
            values.append(float(row[field]))
        except (TypeError, ValueError) as error:
            raise ValueError(f"line {index}: {field} must be numeric") from error
    return values


def _compact_plot(style, template):
    return style.get("template_defaults", {}).get(template, {}).get("layout") == "compact"


def _compact_data_axes(fig, style):
    for ax in fig.axes:
        for side, spine in ax.spines.items():
            spine.set_visible(True)
            spine.set_color(style["colors"]["rule" if side == "right" else "panel_rule"])
            spine.set_linewidth(style["line"]["axis" if side in ("bottom", "left") else "rule"])
        ax.tick_params(length=2.5, width=style["line"]["rule"], pad=3)


def _render_ecg(spec, style):
    if spec.get("mode") in ("stacked", "stages"):
        from figure_ecg_panels import render_panels

        return render_panels(spec, style, read_csv=_read_csv, series_values=_series_values,
                             real=_real, text=_text, obj=_object)
    _, defaults = load_template_defaults("ecg-waveform")
    base = Path(spec["_base"])
    signal_spec = _object(spec.get("signal"), "signal")
    csv_path = base / _text(signal_spec.get("csv"), "signal.csv")
    if not csv_path.exists():
        raise ValueError(f"signal.csv: missing {csv_path.name}")
    time_field = signal_spec.get("time", "time_s")
    amplitude_field = signal_spec.get("amplitude", "amplitude_mV")
    peak_field = signal_spec.get("peak")
    rows = _read_csv(csv_path, [time_field, amplitude_field] + ([peak_field] if peak_field else []))
    times = _series_values(rows, time_field)
    amplitudes = _series_values(rows, amplitude_field)
    if len(times) < 3 or any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("signal.csv: time must be strictly increasing")
    if not spec.get("unit"):
        raise ValueError("unit: a calibrated amplitude unit is required")
    unit = _text(spec["unit"], "unit")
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
    _choice(mode, ("both", "raw", "aligned"), "mode")
    width = _real(spec.get("width_in", style["canvas"]["width_in"]), "width_in")
    columns = min(len(windows), 3 if width >= 6 else 2 if width >= 4.5 else 1)
    rows = (len(windows) + columns - 1) // columns if mode != "raw" else 0
    height = _real(spec.get("height_in", (3.1 if mode == "both" else 1.9)
                            + 1.2 * max(0, rows - 1)), "height_in")
    compact = _compact_plot(style, "ecg-waveform")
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
        first.set_xlim(-before, after)
        fig.supxlabel("Time from R peak (s)", fontsize=style["font"]["size"], color=colors["ink"])
    if compact:
        _compact_data_axes(fig, style)
    for ax in fig.axes:
        ax.tick_params(labelsize=max(8, style["font"]["small"]))
    if spec.get("title"):
        title_position = {"x": 0.02, "ha": "left", "fontweight": "bold"} if compact else {}
        fig.suptitle(spec["title"], fontsize=style["font"]["title"], color=colors["ink"],
                     **heading, **title_position)
    return fig, {"width_in": width, "height_in": height}


def _render_roc(spec, style, *, threshold=False):
    _, defaults = load_template_defaults("roc")
    base = Path(spec["_base"])
    series = spec.get("series")
    if not isinstance(series, list) or not series:
        raise ValueError("series: expected a nonempty list")
    width = _real(spec.get("width_in", 3.45), "width_in")
    height = _real(spec.get("height_in", 3.05), "height_in")
    compact = _compact_plot(style, "roc")
    heading = {"fontfamily": style["_panel_font"]} if compact else {}
    fig = plt.figure(figsize=(width, height), layout="constrained")
    ax = fig.add_subplot(1, 1, 1)
    colors = style["colors"]["accent"]
    curve_colors = [colors[0], style["colors"]["ink"]] if compact else colors
    drawstyle = _choice(spec.get("drawstyle", "default"), ("default", "steps-post"), "drawstyle")
    for index, raw in enumerate(series):
        item = _object(raw, f"series[{index}]")
        csv_path = base / _text(item.get("csv"), f"series[{index}].csv")
        if not csv_path.exists():
            raise ValueError(f"series[{index}].csv: missing {csv_path.name}")
        rows = _read_csv(csv_path, ["fpr", "tpr"])
        fpr = _series_values(rows, "fpr")
        tpr = _series_values(rows, "tpr")
        if any(value < 0 or value > 1 for value in fpr + tpr):
            raise ValueError(f"{csv_path.name}: fpr and tpr must lie in [0, 1]")
        if any(b < a for a, b in zip(fpr, fpr[1:])):
            raise ValueError(f"{csv_path.name}: fpr must be nondecreasing")
        if threshold and (len(fpr) < 2 or not all(map(math.isfinite, fpr + tpr))
                          or any(b < a for a, b in zip(tpr, tpr[1:]))):
            raise ValueError(f"{csv_path.name}: threshold sweep needs at least two finite, nondecreasing points")
        label = _text(item.get("label"), f"series[{index}].label")
        if spec.get("show_auc", defaults["show_auc"]):
            pairs = list(zip(fpr, tpr)) if drawstyle == "steps-post" else sorted(zip(fpr, tpr))
            area = sum((b[0] - a[0]) * (a[1] if drawstyle == "steps-post" else (a[1] + b[1]) / 2)
                       for a, b in zip(pairs, pairs[1:]))
            label = f"{label} (AUC {area:.3f})"
        ax.plot(fpr, tpr, color=curve_colors[index % len(curve_colors)],
                linestyle=style["linestyles"][index % len(style["linestyles"])],
                marker=style["markers"][index % len(style["markers"])] if spec.get("markers", True) else None,
                drawstyle=drawstyle,
                markevery=int(spec.get("markevery", defaults["markevery"])),
                markersize=3.2, linewidth=style["line"]["axis"] + 0.25, label=label)
    if spec.get("diagonal", defaults["diagonal"]):
        ax.plot([0, 1], [0, 1], color=style["colors"]["rule" if compact else "muted"],
                linestyle=":" if compact else "--", zorder=1 if compact else 2,
                linewidth=style["line"]["grid"] + 0.2, label="Chance")
    point = spec.get("operating_point")
    if point:
        point = _object(point, "operating_point")
        x = _real(point.get("fpr"), "operating_point.fpr")
        y = _real(point.get("tpr"), "operating_point.tpr")
        label = point.get("label", "operating point")
        ax.scatter([x], [y],
                   s=28, facecolor="white", edgecolor=style["colors"]["ink"],
                   linewidth=0.9, zorder=4, label=label)
    eer = spec.get("eer")
    if eer:
        eer = _object(eer, "eer")
        value = _real(eer.get("value"), "eer.value")
        label = eer.get("label", f"EER {value:.3f}")
        ax.scatter([value], [1 - value], s=24, marker="D", color=colors[1 % len(colors)],
                   zorder=4, label=label)
    labels = spec.get("labels", {})
    ax.set_xlim(*spec.get("xlim", [0, 1]))
    ax.set_ylim(*spec.get("ylim", [0, 1]))
    ax.set_xlabel(labels.get("x", "False positive rate"))
    ax.set_ylabel(labels.get("y", "True positive rate"))
    if spec.get("equal_aspect", defaults["equal_aspect"]):
        ax.set_aspect("equal")
    ax.grid(axis="y", color="#eeeae9" if compact else style["colors"]["grid"],
            linewidth=style["line"]["grid"])
    ax.set_axisbelow(True)
    if compact:
        _compact_data_axes(fig, style)
    ax.tick_params(labelsize=max(8, style["font"]["small"]))
    fig.legend(loc="outside lower center", frameon=False, fontsize=max(8, style["font"]["small"]))
    if spec.get("title"):
        ax.set_title(spec["title"], loc="left", fontweight="bold",
                     fontsize=style["font"]["title"], color=style["colors"]["ink"], **heading)
    return fig, {"width_in": width, "height_in": height}


def _tick_lookup(fig):
    lookup = {}
    for axes in fig.axes:
        if not axes.axison:
            continue
        for labels, axis, position_index in (
            (axes.get_xticklabels(), axes.xaxis, 0),
            (axes.get_yticklabels(), axes.yaxis, 1),
        ):
            low, high = axis.get_view_interval()
            for label in labels:
                lookup[id(label)] = (low, high, position_index, label.get_position()[position_index])
    return lookup


def _hidden_tick(text, lookup):
    entry = lookup.get(id(text))
    if entry is None:
        return False
    low, high, _, position = entry
    return not (min(low, high) - 1e-9 <= position <= max(low, high) + 1e-9)


def _text_checks(fig):
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    figure_box = fig.bbox
    tick_lookup = _tick_lookup(fig)
    items = []
    minimum = None
    for text in fig.findobj(Text):
        if not text.get_visible() or not text.get_text().strip() or _hidden_tick(text, tick_lookup):
            continue
        box = text.get_window_extent(renderer)
        if box.width <= 0 or box.height <= 0:
            continue
        size = float(text.get_fontsize())
        minimum = size if minimum is None else min(minimum, size)
        outside = (box.x0 < figure_box.x0 - 2 or box.y0 < figure_box.y0 - 2
                   or box.x1 > figure_box.x1 + 2 or box.y1 > figure_box.y1 + 2)
        items.append((text.get_text().strip(), box, outside))
    overlaps = []
    for index, (left_text, left_box, _) in enumerate(items):
        for right_text, right_box, _ in items[index + 1:]:
            overlap_x = min(left_box.x1, right_box.x1) - max(left_box.x0, right_box.x0)
            overlap_y = min(left_box.y1, right_box.y1) - max(left_box.y0, right_box.y0)
            if overlap_x <= 2 or overlap_y <= 2:
                continue
            ratio = overlap_x * overlap_y / min(left_box.width * left_box.height,
                                                right_box.width * right_box.height)
            if ratio > 0.25:
                overlaps.append(f"{left_text!r} / {right_text!r}")
    return minimum, [item[0] for item in items if item[2]], overlaps


def _hex_luminance(value: str):
    value = value.lstrip("#")
    if len(value) != 6:
        raise ValueError(f"color: expected #rrggbb, got {value}")
    channels = [int(value[index:index + 2], 16) / 255 for index in (0, 2, 4)]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _palette_check(style):
    colors = [color.lower() for color in style["colors"]["accent"]]
    unique = sorted(set(colors))
    luminances = [_hex_luminance(color) for color in unique]
    minimum = min(abs(a - b) for index, a in enumerate(luminances) for b in luminances[index + 1:]) if len(luminances) > 1 else 1.0
    threshold = float(style.get("grayscale_min_delta", 0.10))
    redundant = (len(set(style.get("markers", []))) >= 2
                 and len(set(style.get("linestyles", []))) >= 2)
    return minimum, threshold, redundant, unique


def _palette_entry(style):
    delta, threshold, redundant, unique = _palette_check(style)
    if len(unique) == 1:
        accent = unique[0]
        ink_delta = abs(_hex_luminance(accent) - _hex_luminance(style["colors"]["ink"]))
        muted_delta = abs(_hex_luminance(accent) - _hex_luminance(style["colors"]["muted"]))
        return {
            "name": "grayscale_palette",
            "status": "pass",
            "detail": (f"single accent; luminance delta vs ink {ink_delta:.3f}, "
                       f"vs muted {muted_delta:.3f}"),
        }
    return {
        "name": "grayscale_palette",
        "status": "pass" if delta >= threshold or redundant else "warn",
        "detail": (f"minimum accent luminance delta {delta:.3f} (threshold {threshold:.3f}); "
                   "markers and line styles provide redundant encoding" if delta < threshold and redundant
                   else f"minimum accent luminance delta {delta:.3f} (threshold {threshold:.3f})"),
    }


def _svg_checks(data: bytes):
    root = ET.fromstring(data)
    texts = root.findall(".//{http://www.w3.org/2000/svg}text")
    sizes = []
    for element in texts:
        size = element.get("font-size")
        if size is None:
            # Matplotlib writes CSS font shorthand in SVG user units (the viewBox is in points).
            match = re.search(r"(?:^|;)\s*font(?:-size)?\s*:[^;]*?([\d.]+)(?:px|pt)\b",
                              element.get("style", ""))
            size = match[1] if match else None
        else:
            size = re.sub(r"(?:px|pt)$", "", size)
        if size is not None:
            sizes.append(float(size))
    return min(sizes) if sizes else None, len(texts)


def _pdf_checks(data: bytes):
    if not data.startswith(b"%PDF"):
        raise ValueError("pdf: missing %PDF header")
    return data.count(b"/FontFile")


def _png_width(data: bytes):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("png: missing signature")
    return int.from_bytes(data[16:20], "big")


def _file_checks(files, style, width_in):
    checks = []
    svg = next((data for name, data in files.items() if name.endswith(".svg")), None)
    if svg is not None:
        minimum, text_count = _svg_checks(svg)
        status = "pass" if minimum is None or minimum >= style["font"]["min"] else "fail"
        checks.append({"name": "svg_font_size", "status": status,
                       "detail": f"min {minimum:.2f} pt, {text_count} text nodes" if minimum else "no text nodes"})
    pdf = next((data for name, data in files.items() if name.endswith(".pdf")), None)
    if pdf is not None:
        embedded = _pdf_checks(pdf)
        checks.append({"name": "pdf_fonts", "status": "pass" if embedded else "fail",
                       "detail": f"{embedded} embedded font programs"})
    png = next((data for name, data in files.items() if name.endswith(".png")), None)
    if png is not None:
        pixels = _png_width(png)
        effective = pixels / width_in
        status = "pass" if effective >= style["dpi"] * 0.99 else "fail"
        checks.append({"name": "png_dpi", "status": status,
                       "detail": f"{pixels} px / {width_in:.2f} in = {effective:.0f} dpi"})
    return checks


def _grid_text_check(fig):
    """Treat visible grid strokes as high contrast, as Office grayscale can."""
    renderer = fig.canvas.get_renderer()
    texts = [text for legend in fig.findobj(Legend) if legend.get_visible()
             for text in legend.get_texts() if text.get_visible() and text.get_text().strip()]
    texts.extend(text for ax in fig.axes for text in ax.texts
                 if isinstance(text, Annotation) and text.get_visible() and text.get_text().strip())
    boxes = [(text.get_text(), Text.get_window_extent(text, renderer)) for text in texts]
    hits = set()
    for ax in fig.axes:
        if not (ax.get_visible() and ax.axison):
            continue
        for axis in (ax.xaxis, ax.yaxis):
            if not axis.get_visible():
                continue
            low, high = sorted(axis.get_view_interval())
            for tick in (*axis.get_major_ticks(), *axis.get_minor_ticks()):
                line = tick.gridline
                if not line.get_visible() or not low <= tick.get_loc() <= high:
                    continue
                points = line.get_transform().transform(line.get_xydata())
                pad = line.get_linewidth() * fig.dpi / 144
                grid_box = Bbox.from_extents(*(points.min(axis=0) - pad), *(points.max(axis=0) + pad))
                for label, box in boxes:
                    if grid_box.overlaps(box):
                        hits.add(label)
    return {"name": "grayscale_grid_text", "status": "fail" if hits else "pass",
            "detail": ("Grid crosses label bounds: " + ", ".join(sorted(hits)) if hits else
                       f"No grid crosses the bounds of {len(boxes)} legend or annotation labels")}


def _figure_checks(fig, style, template):
    minimum, outside, overlaps = _text_checks(fig)
    checks = [{
        "name": "text_font_size",
        "status": "pass" if minimum is None or minimum >= style["font"]["min"] else "fail",
        "detail": f"min {minimum:.2f} pt" if minimum is not None else "no text",
    }, {
        "name": "text_bounds",
        "status": "fail" if outside else "pass",
        "detail": f"{len(outside)} outside the canvas" + (f": {', '.join(outside[:3])}" if outside else ""),
    }, {
        "name": "text_overlap",
        "status": "fail" if overlaps else "pass",
        "detail": f"{len(overlaps)} overlapping pairs" + (f": {', '.join(overlaps[:3])}" if overlaps else ""),
    }]
    checks.append(_palette_entry(style))
    if template in ECG_PANEL_TEMPLATES | ECG_TABLE_TEMPLATES | {"ecg-waveform", "roc", "threshold-sweep"}:
        checks.append(_grid_text_check(fig))
    return checks


def _status(checks):
    if any(check["status"] == "fail" for check in checks):
        return "fail"
    if any(check["status"] == "warn" for check in checks):
        return "warn"
    return "pass"


def _input_hashes(spec, base: Path):
    hashes = {}
    candidates = []
    if spec.get("csv") and spec["template"] in ECG_TABLE_TEMPLATES:
        candidates.append(spec["csv"])
    if isinstance(spec.get("signal"), dict) and spec["signal"].get("csv"):
        candidates.append(spec["signal"]["csv"])
    has_panels = spec["template"] in ECG_PANEL_TEMPLATES or spec.get("mode") in ("stacked", "stages")
    for panel in spec["panels"] if has_panels else ():
        candidates.extend(panel[key] for key in ("csv", "annotations") if panel.get(key))
    for series in spec.get("series", []):
        if isinstance(series, dict) and series.get("csv"):
            candidates.append(series["csv"])
    if spec["template"] == "auth-flow":
        candidates.extend(stage["csv"] for stage in spec["stages"] if "csv" in stage)
    for raw in candidates:
        path = (base / raw).resolve()
        try:
            key = path.relative_to(base.resolve()).as_posix()
        except ValueError:
            key = path.name if spec["template"] in STEMS else str(raw)
        hashes[key] = _sha(path)
    return hashes


def _save_figure(fig, style, stem):
    files = {}
    for extension in style["formats"]:
        buffer = io.BytesIO()
        metadata = {"Date": None} if extension == "svg" else {"CreationDate": None} if extension == "pdf" else {}
        fig.savefig(buffer, format=extension, dpi=style["dpi"], metadata=metadata)
        files[f"{stem}.{extension}"] = buffer.getvalue()
    return files


def _output_integrity(files, expected):
    problems = [f"missing {name}" if name not in files else f"changed {name}"
                for name, digest in sorted(expected.items())
                if name not in files or sha256(files[name]) != digest]
    problems.extend(f"unexpected {name}" for name in sorted(files.keys() - expected.keys()))
    return {"name": "output_integrity", "status": "fail" if problems else "pass",
            "detail": "; ".join(problems) if problems else f"{len(expected)} SHA-256 hashes match"}


def _render_catalog_template(template, spec, style):
    _, defaults = load_template_defaults(template)
    if template == "matrix" and "kernel" in spec:
        defaults = {**defaults, "width_in": 7.16, "height_in": 1.62}
    elif template == "matrix" and "signal" in spec:
        defaults = {**defaults, "width_in": 7.16, "height_in": 2.05}
    if template == "auth-flow" and spec.get("normalize") is False:
        defaults = {**defaults, "height_in": 1.5}
    spec = {**defaults, **spec}
    if template in ECG_PANEL_TEMPLATES:
        if spec["mode"] != defaults["mode"]:
            raise ValueError(f"{template}: expected mode {defaults['mode']}")
        return _render_ecg(spec, style)
    if template == "threshold-sweep":
        for key in ("eer", "show_auc", "diagonal"):
            if spec.get(key):
                raise ValueError(f"threshold-sweep: {key} is not supported for open-set sweeps")
        spec["drawstyle"] = "steps-post"
        spec["labels"] = {**defaults["labels"], **_object(spec["labels"], "labels")}
        return _render_roc(spec, style, threshold=True)
    if template in ECG_TABLE_TEMPLATES or template in ECG_DIAGRAM_TEMPLATES:
        from figure_ecg_catalog import render_diagram, render_eer

        readers = {"read_csv": _read_csv, "series_values": _series_values, "text": _text,
                   "real": _real, "obj": _object}
        if template in ECG_TABLE_TEMPLATES:
            return render_eer(spec, style, **readers)
        return render_diagram(spec, style, **readers)
    raise ValueError(f"template: {template} has no renderer")


def render(spec_path: Path, output_dir: Path, style_name=None, *, preview=False, pptx=False):
    if output_dir.exists():
        raise ValueError("output directory already exists")
    spec_path = spec_path.resolve()
    raw_spec = _object(_read_json(spec_path), "figure")
    template = _text(raw_spec.get("template"), "template")
    definitions = {item["name"]: item for item in list_templates()}
    if template not in definitions:
        raise ValueError(f"unknown template: {template}")
    chosen = style_name or raw_spec.get("style")
    if not chosen:
        raise ValueError("style: choose a style or set it in the spec")
    style = load_style(chosen)
    if "templates" in style and template not in style["templates"]:
        raise ValueError(f"style {chosen}: not available for template {template}")
    spec = dict(raw_spec)
    spec["_base"] = str(spec_path.parent)
    parity = None
    with plt.rc_context(_rc(style)):
        if template == "flow":
            fig, meta = _render_flow(spec, style)
        elif template == "ecg-waveform":
            fig, meta = _render_ecg(spec, style)
        elif template == "roc":
            fig, meta = _render_roc(spec, style)
        else:
            fig, meta = _render_catalog_template(template, spec, style)
        if _compact_plot(style, template) and template in ("ecg-waveform", "roc"):
            meta["fonts"] = {"panel": style["_panel_font"], "body": style["_fonts"][0]}
        try:
            stem = spec.get("stem", STEMS.get(template, template))
            if template not in STEMS and (not isinstance(stem, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", stem)):
                raise ValueError("stem: expected a file stem without directory components")
            if preview:
                save_bundle(output_dir, preview_png(fig))
                return None
            checks = _figure_checks(fig, style, template)
            files = _save_figure(fig, style, stem)
            if pptx:
                fig.canvas.draw()
                deck, parity = _render_powerpoint(fig, meta, template, style, spec_path.name)
                files[f"{stem}.pptx"] = deck
        finally:
            plt.close(fig)
    checks.extend(_file_checks(files, style, meta["width_in"]))
    if pptx:
        checks.extend(_pptx_checks(files[f"{stem}.pptx"], meta["width_in"], meta["height_in"], parity, style))
    output_hashes = {name: sha256(data) for name, data in sorted(files.items())}
    checks.append(_output_integrity(files, output_hashes))
    report = {
        "status": _status(checks),
        "template": template,
        "style": style["_name"],
        "width_in": meta["width_in"],
        "height_in": meta["height_in"],
        "checks": checks,
    }
    resolved = {
        "template": template,
        "style": style["_name"],
        "width_in": meta["width_in"],
        "height_in": meta["height_in"],
        "stem": stem,
        "spec_sha256": _sha(spec_path),
        "style_sha256": style["_sha256"],
        "input_sha256": _input_hashes(spec, spec_path.parent),
        "outputs": sorted(files),
        "command": (f"python figure.py render {spec_path.name} <new-output-dir> --style {style['_name']}"
                    + (" --pptx" if pptx else "")),
    }
    if "fonts" in meta:
        report["fonts"] = resolved["fonts"] = meta["fonts"]
    if parity is not None:
        resolved["pptx_parity"] = parity
        report["pptx_exceptions"] = _pptx_exceptions(parity)
    resolved["output_sha256"] = output_hashes
    files["figure-spec.json"] = json_bytes(resolved)
    files["figure-check.json"] = json_bytes(report)
    save_bundle(output_dir, files)
    return report


def _render_powerpoint(fig, meta, template, style, source):
    from figure_pptx import flow_deck, matrix_deck, stages_deck
    from figure_pptx_parity import legacy_contract
    from figure_pptx_plot import PLOT_TEMPLATES, axis_strokes, plot_contract, plot_deck, resolved_labels

    if template in PLOT_TEMPLATES:
        model = plot_contract(fig, template)
        parity = {"charts": [{key: chart[key] for key in ("box", "xlim", "ylim", "categories")}
                             | {"series": [{key: row[key] for key in ("name", "x", "y") if key in row}
                                           for row in chart["series"]]} for chart in model["charts"]],
                  "texts": [item["text"] for item in model["labels"]],
                  "exceptions": ["font_metrics", "native_chart_paint", "plot_labels"]}
        return plot_deck(model, style, meta["width_in"], meta["height_in"], source), parity
    catalog = meta.get("catalog_layout")
    if catalog and catalog.get("kind") == "stages":
        deck = stages_deck(catalog, style)
    elif catalog and catalog.get("kind") == "matrix_kernel":
        context, _, response = fig.axes
        labels, _ = resolved_labels(fig, [context, response])
        for label in labels:
            if label["text"] == context.get_xlabel():
                label["box"][1] -= 1.5 / 72
        labels.extend(resolved_labels(fig, [])[0])
        strokes = [stroke for ax in (context, response) for stroke in axis_strokes(fig, ax)]
        deck = matrix_deck(catalog, style, [context.get_ylim(), response.get_xlim()], labels, strokes)
        all_labels, _ = resolved_labels(fig)
        return deck, legacy_contract(fig, template, meta, [item["text"] for item in all_labels])
    elif meta.get("flow_layout"):
        deck = flow_deck(meta["flow_layout"], style)
    elif template == "matrix":
        raise ValueError("pptx: matrix requires the kernel layout; omit --pptx for the legacy layout")
    else:
        raise ValueError("pptx: this layout is not supported yet; use a general style")
    ticks = {id(label) for ax in fig.axes for axis in (ax.xaxis, ax.yaxis)
             for tick in (*axis.get_major_ticks(), *axis.get_minor_ticks())
             for label in (tick.label1, tick.label2)}
    labels = [obj.get_text() for obj in fig.findobj(Text)
              if obj.get_visible() and obj.get_text().strip() and id(obj) not in ticks]
    return deck, legacy_contract(fig, template, meta, labels)


def _pptx_exceptions(parity):
    from figure_pptx_parity import EXCEPTIONS

    return {key: EXCEPTIONS[key] for key in parity["exceptions"]}


def _check_renderer_bundle(output_dir: Path):
    manifest = _object(_read_json(output_dir / "sources.json"), "sources.json")
    renderers = {
        "medical_figure.py": ("medical_figure", {"figure.pdf", "figure.svg"}),
        "research_diagram.py": ("research_diagram", {"diagram.pdf", "diagram.svg", "diagram.pptx", "diagram.json"}),
    }
    rebuild = _text(manifest.get("rebuild"), "sources.json.rebuild").split()
    if len(rebuild) < 2 or rebuild[0] != "python" or rebuild[1] not in renderers:
        raise ValueError("sources.json: expected a medical figure or editable diagram bundle")
    renderer, required = renderers[rebuild[1]]
    expected = _object(manifest.get("outputs"), "sources.json.outputs")
    if not required <= expected.keys() or any(
        not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
        or (name not in required and not (renderer == "medical_figure" and re.fullmatch(r"panel-[1-8]\.csv", name)))
        for name, digest in expected.items()
    ):
        raise ValueError("sources.json.outputs: invalid file names, missing required files or invalid SHA-256")
    files = {path.name: path.read_bytes() for path in output_dir.iterdir()
             if path.is_file() and (path.name in expected or path.suffix in {".pdf", ".svg", ".pptx", ".csv"})}
    checks = [_output_integrity(files, expected)]
    if checks[0]["status"] == "pass":
        svg = next(data for name, data in files.items() if name.endswith(".svg"))
        minimum, text_count = _svg_checks(svg)
        detail = f"{text_count} editable text elements"
        if minimum is not None:
            detail += f", min {minimum:.2f} pt"
        checks.append({"name": "svg_text", "status": "pass" if text_count else "warn", "detail": detail})
        pdf = next(data for name, data in files.items() if name.endswith(".pdf"))
        embedded = _pdf_checks(pdf)
        checks.append({"name": "pdf_fonts", "status": "pass" if embedded else "fail",
                       "detail": f"{embedded} embedded font programs"})
    return {"status": _status(checks), "renderer": renderer, "checks": checks,
            "scope": "Export integrity and vector text only. Inspect layout and editor behavior separately."}


def _pptx_checks(data: bytes, width_in: float, height_in: float, parity=None, style=None):
    from zipfile import BadZipFile

    from pptx import Presentation
    from pptx.exc import PackageNotFoundError
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def descendants(shapes):
        for shape in shapes:
            yield shape
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from descendants(shape.shapes)

    try:
        deck = Presentation(io.BytesIO(data))
    except (BadZipFile, PackageNotFoundError, KeyError, ValueError) as error:
        return [{"name": "pptx_structure", "status": "fail", "detail": str(error)}]
    problems = []
    if len(deck.slides) != 1:
        problems.append(f"{len(deck.slides)} slides")
    slide_width = deck.slide_width / 914400
    slide_height = deck.slide_height / 914400
    if abs(slide_width - width_in) > 0.02 or abs(slide_height - height_in) > 0.02:
        problems.append(f"slide {slide_width:.2f} x {slide_height:.2f} in")
    shapes = list(descendants(deck.slides[0].shapes)) if deck.slides else []
    text = sum(len(shape.text_frame.text) for shape in shapes if shape.has_text_frame)
    named = sum(1 for shape in shapes if shape.name and not shape.name.startswith("Shape"))
    if text == 0:
        problems.append("no editable text")
    detail = (f"{len(shapes)} shapes, {text} text characters, {named} named objects, "
              f"slide {slide_width:.2f} x {slide_height:.2f} in")
    if problems:
        detail += "; " + "; ".join(problems)
    checks = [{"name": "pptx_structure", "status": "fail" if problems else "pass", "detail": detail}]
    if parity is not None:
        from figure_pptx_parity import check_parity

        checks.extend(check_parity(deck, parity, style, width_in, height_in))
    return checks


def _delivery_check(output_dir, resolved, files, checks, review_path):
    from figure_pptx_plot import PLOT_TEMPLATES

    required = {"pptx_data", "pptx_text", "pptx_geometry", "output_integrity",
                "text_font_size", "text_bounds", "text_overlap", "svg_font_size", "pdf_fonts", "png_dpi"}
    if resolved["template"] in PLOT_TEMPLATES:
        required.add("grayscale_grid_text")
    statuses = {check["name"]: check["status"] for check in checks}
    problems = sorted(name for name in required if statuses.get(name) != "pass")
    if not resolved.get("pptx_parity"):
        problems.append("missing source PPTX parity baseline")
    hashes = resolved.get("output_sha256")
    if sorted(Path(name).suffix for name in files) != [".pdf", ".png", ".pptx", ".svg"]:
        problems.append("expected PDF, PNG, PPTX and SVG")
    try:
        review = _object(_read_json(review_path), "delivery review")
        if review.get("status") != "pass":
            problems.append("visual review did not pass")
        for field in ("reviewer", "environment"):
            _text(review.get(field), f"delivery review {field}")
        if not hashes or review.get("output_sha256") != hashes:
            problems.append("visual review hashes do not match this bundle")
        capture = review_path.parent / _text(review.get("capture"), "delivery review capture")
        if _sha(capture) != review.get("capture_sha256"):
            problems.append("visual review capture hash does not match")
        baseline_hashes = {name: _sha(output_dir / name) for name in ("figure-spec.json", "figure-check.json")}
        if baseline_hashes != review.get("baseline_sha256"):
            problems.append("visual review baseline hashes do not match")
    except (OSError, ValueError) as error:
        problems.append(str(error))
    return {"name": "delivery_review", "status": "fail" if problems else "pass",
            "detail": "; ".join(problems) if problems else "required checks and visual sign-off match"}


def check_outputs(output_dir: Path, *, delivery_review: Path | None = None):
    spec_path = output_dir / "figure-spec.json"
    if not spec_path.exists():
        if delivery_review is not None:
            raise ValueError("strict PPTX delivery requires a template figure-spec.json")
        if (output_dir / "sources.json").is_file():
            return _check_renderer_bundle(output_dir)
        raise ValueError("figure-spec.json: missing; run figure.py render first")
    resolved = _object(_read_json(spec_path), "figure-spec")
    style = load_style(resolved["style"])
    files = {
        path.name: path.read_bytes()
        for path in output_dir.iterdir()
        if path.suffix in (".pdf", ".svg", ".png", ".pptx")
    }
    expected = resolved.get("output_sha256")
    if not files and expected is None:
        raise ValueError("no PDF, SVG or PNG outputs were found")
    previous = {}
    report_path = output_dir / "figure-check.json"
    if report_path.exists():
        previous = {
            check["name"]: check
            for check in _object(_read_json(report_path), "figure-check").get("checks", [])
        }
    checks = [previous[name] for name in ("text_font_size", "text_bounds", "text_overlap")
              if name in previous]
    integrity = _output_integrity(files, expected) if expected is not None else None
    if expected is None:
        missing = sorted(set(resolved.get("outputs", [])) - files.keys())
        if missing:
            checks.append({"name": "output_integrity", "status": "fail",
                           "detail": "; ".join(f"missing {name}" for name in missing)})
    if integrity is None or integrity["status"] == "pass":
        checks.extend(_file_checks(files, style, float(resolved["width_in"])))
    if integrity is not None and integrity["status"] == "pass" and "grayscale_grid_text" in previous:
        checks.append(previous["grayscale_grid_text"])
    deck = files.get(f"{resolved['stem']}.pptx") if "stem" in resolved else None
    parity = resolved.get("pptx_parity")
    if deck is not None:
        checks.extend(_pptx_checks(deck, float(resolved["width_in"]), float(resolved["height_in"]), parity, style))
        if parity is None:
            checks.append({"name": "pptx_parity", "status": "warn",
                           "detail": "Legacy bundle has no source baseline; rerender to check parity."})
    elif parity is not None:
        checks.append({"name": "pptx_structure", "status": "fail", "detail": "missing declared PPTX"})
    if integrity is not None:
        checks.append(integrity)
    checks.append(_palette_entry(style))
    if delivery_review is not None:
        checks.append(_delivery_check(output_dir, resolved, files, checks, delivery_review))
        checks = [check for check in checks if check["name"] != "pptx_render_review"]
    status = _status(checks)
    if delivery_review is not None and any(check["status"] == "warn" and check["name"] != "grayscale_palette"
                                           for check in checks):
        status = "fail"
    result = {"status": status, "template": resolved["template"],
              "style": resolved["style"], "checks": checks}
    if "fonts" in resolved:
        result.update({key: resolved[key] for key in ("width_in", "height_in", "fonts")})
    if parity is not None:
        result["pptx_exceptions"] = _pptx_exceptions(parity)
    return result
