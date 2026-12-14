# pyright: basic
"""Compact, four-stage paired workflow layout for the flow template."""

from matplotlib import pyplot as plt
from matplotlib.artist import Artist
from matplotlib.offsetbox import AnnotationBbox, HPacker, TextArea
from matplotlib.patches import PathPatch, Polygon, Rectangle
from matplotlib.path import Path

CANVAS = (1200, 320)
COLUMNS = ((24, 282), (312, 583), (657, 914), (957, 1176))
VIEWS, BASELINE, DROP = (0, 0), (1, 0), (1, 1)
ARMS, EVALUATIONS = ((2, 0), (2, 1)), ((3, 0), (3, 1))
SLOT_TYPES = {VIEWS: "image-grid", BASELINE: "box", DROP: "diamond",
              **{slot: "box" for slot in (*ARMS, *EVALUATIONS)}}
ROUTES = {
    (VIEWS, BASELINE): (((282, 145), (312, 145)), None),
    (BASELINE, DROP): (((448, 177), (448, 190)), None),
    (DROP, ARMS[0]): (((526, 219.4), (555, 218), (588, 211), (596, 186),
                      (603, 163), (604, 145), (622, 145), (657, 145)), (636, 132)),
    (DROP, ARMS[1]): (((578, 239), (657, 239)), (620, 226)),
    (ARMS[0], EVALUATIONS[0]): (((914, 145), (957, 145)), None),
    (ARMS[1], EVALUATIONS[1]): (((914, 239), (957, 239)), None),
}


def _validate_layout(columns, nodes, edges, notes):
    slots = {(node["column"], node["row"]): node for node in nodes}
    if len(columns) != 4 or slots.keys() != SLOT_TYPES.keys() or any(
        slots[slot].get("type", "box") != expected for slot, expected in SLOT_TYPES.items()
    ):
        raise ValueError("compact flow: expected a two-view plate, baseline and decision, "
                         "two training rows, and two evaluation rows across four stages")
    if len(slots[VIEWS]["items"]) != 2:
        raise ValueError("compact flow: expected exactly two development views")
    for slot in (BASELINE, *ARMS, *EVALUATIONS):
        if not 1 <= len(slots[slot]["text"].splitlines()) <= 2:
            raise ValueError(f"compact flow: node {slots[slot]['id']} needs one or two lines")
    if any(len(note.splitlines()) > (2 if column == 0 else 1) for column, note in notes.items()):
        raise ValueError("compact flow: only the development note may span two lines")
    if "\n" in slots[DROP]["text"] or any("\n" in edge.get("label", "") for edge in edges):
        raise ValueError("compact flow: decision and edge labels must be single lines")
    id_to_slot = {node["id"]: slot for slot, node in slots.items()}
    seen = set()
    for edge in edges:
        source, target = edge["from"], edge["to"]
        route = (id_to_slot[source], id_to_slot[target])
        if route not in ROUTES or route in seen or (edge.get("label") and not ROUTES[route][1]):
            raise ValueError(f"compact flow: unsupported edge {source} -> {target}")
        seen.add(route)
    return slots, id_to_slot


def render_compact_flow(columns, nodes, edges, notes, style, width, footnote) -> tuple:
    """Render the validated paired-stage spec without relying on example node IDs."""
    slots, id_to_slot = _validate_layout(columns, nodes, edges, notes)
    if width < style["canvas"]["width_in"]:
        raise ValueError("compact flow: width_in must be at least 7.16 to preserve type clearance")
    if footnote:
        raise ValueError("compact flow: use stage notes instead of a figure footnote")
    height = width * CANVAS[1] / CANVAS[0]
    fig = plt.figure(figsize=(width, height))
    ax = fig.add_axes((0, 0, 1, 1), xlim=(0, CANVAS[0]), ylim=(CANVAS[1], 0))
    ax.set_axis_off()
    colors, font, lines = style["colors"], style["font"], style["line"]
    ink, accent = colors["ink"], colors["accent"][0]

    def label(x, y, value, size, *, align="left", bold=False, color=ink, gid=None, family=None):
        item = ax.text(x, y, value, ha=align, va="baseline", fontsize=font[size], color=color,
                       fontweight="bold" if bold else "normal", fontfamily=family, parse_math=False)
        item.set_gid(gid)

    def rule(points, *, color=colors["rule"], weight="rule", alpha: float = 1):
        ax.plot(*zip(*points, strict=False), color=color, linewidth=lines[weight], alpha=alpha,
                solid_capstyle="butt", zorder=2)

    def pair(node, x, y, align="left"):
        for i, value in enumerate(node["text"].splitlines()):
            label(x, y + 23 * i, value, "small" if i else "size", align=align,
                  bold=not i, color=colors["muted"] if i else ink, gid=f"label-{node['id']}-{i}")

    for i, ((left, right), column) in enumerate(zip(COLUMNS, columns, strict=True)):
        label(left, 38, column["title"], "panel", bold=True, family=style["_panel_font"],
              gid=f"panel-title-{i}")
        rule(((left, 51), (right, 51)), color=colors["panel_rule"], weight="panel")

    views = slots[VIEWS]
    rule(((274, 99), (282, 99), (282, 249), (274, 249)))
    label(270, 86, "8 \u00d7 8", "note", align="right", color=colors["muted"], gid="grid-size")
    for i, (x, item) in enumerate(zip((34, 158), views["items"], strict=True)):
        for row, row_values in enumerate(item["values"]):
            for col, value in enumerate(row_values):
                shade = max(0, round(250 - 234 * value / 15)) / 255
                cell = Rectangle((x + 14 * col, 102 + 14 * row), 14, 14,
                                 facecolor=(shade,) * 3, linewidth=0, antialiased=False)
                cell.set_gid(f"node-{views['id']}-{i}-cell-{row}-{col}")
                ax.add_patch(cell)
        for division in range(1, 8):
            offset = 14 * division
            rule(((x + offset, 102), (x + offset, 214)), color=colors["grid"], weight="grid", alpha=0.34)
            rule(((x, 102 + offset), (x + 112, 102 + offset)), color=colors["grid"], weight="grid", alpha=0.34)
        ax.add_patch(Rectangle((x, 102), 112, 112, fill=False, edgecolor=ink, linewidth=lines["node"], zorder=2))
        label(x + 56, 238, item["label"], "size", align="center", bold=True,
              gid=f"label-{views['id']}-{i}")

    baseline = Rectangle((312, 113), 272, 64, fill=False, edgecolor=ink, linewidth=lines["node"])
    baseline.set_gid(f"node-{slots[BASELINE]['id']}")
    ax.add_patch(baseline)
    pair(slots[BASELINE], 448, 142, "center")
    drop = slots[DROP]
    diamond = Polygon(((448, 190), (578, 239), (448, 288), (318, 239)), closed=True,
                      fill=False, edgecolor=accent, linewidth=lines["decision"])
    diamond.set_gid(f"node-{drop['id']}")
    ax.add_patch(diamond)
    label(448, 245, drop["text"], "size", align="center", bold=True, gid=f"label-{drop['id']}")

    for y, arm, evaluation in zip((145, 239), ARMS, EVALUATIONS, strict=True):
        for port in (657, 914, 957):
            rule(((port, y - 8), (port, y + 8)), color=ink, weight="node")
        for left, right in COLUMNS[2:]:
            rule(((left, y + 37), (right, y + 37)))
        pair(slots[arm], 675, y - 3)
        pair(slots[evaluation], 975, y - 3)

    for edge in edges:
        source, target = edge["from"], edge["to"]
        points, label_pos = ROUTES[id_to_slot[source], id_to_slot[target]]
        codes = [Path.MOVETO, *([Path.CURVE4] * 6 if len(points) == 8 else []), Path.LINETO]
        connector = PathPatch(Path(points, codes), fill=False, edgecolor=colors["edge"],
                              linewidth=lines["arrow"], zorder=2)
        connector.set_gid(f"connector-{source}-{target}")
        ax.add_patch(connector)
        x, y = points[-1]
        head = ((x, y), (x - 8, y - 3.5), (x - 8, y + 3.5)) if points[-2][1] == y else (
            (x, y), (x - 3.5, y - 8), (x + 3.5, y - 8))
        ax.add_patch(Polygon(head, color=colors["edge"], linewidth=0, zorder=2))
        if label_pos and edge.get("label"):
            label(label_pos[0], label_pos[1], edge["label"], "small", align="center", bold=True,
                  gid=f"edge-label-{source}-{target}")

    for i, content in enumerate(notes.get(0, "").splitlines()):
        label(152, 270 + i * 19, content, "note", align="center", color=colors["note"], gid=f"note-0-{i}")
    if 1 in notes:
        lead, delimiter, value = notes[1].partition(": ")
        if delimiter and value:
            props = {"fontsize": font["note"], "parse_math": False}
            pieces: list[Artist] = [TextArea(lead + delimiter, textprops={**props, "color": colors["note"]}),
                      TextArea(value, textprops={**props, "color": accent, "fontweight": "bold"})]
            note = AnnotationBbox(HPacker(children=pieces, align="baseline", pad=0, sep=0),
                                  (448, 307), box_alignment=(0.5, 0.5), frameon=False, pad=0)
            note.set_gid("note-1")
            ax.add_artist(note)
        else:
            label(448, 310, notes[1], "note", align="center", color=colors["note"], gid="note-1")
    for column in (2, 3):
        if column in notes:
            label(COLUMNS[column][0], 83, notes[column], "note", color=colors["note"], gid=f"note-{column}")
    return fig, {"width_in": width, "height_in": height, "fonts": {
        "stage": style["_panel_font"], "body": style["_fonts"][0],
    }}
