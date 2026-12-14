"""Local rendering helpers for figure exporters."""

import io
import json
import math
from pathlib import Path

from research_session import domains


def list_styles():
    directory = Path(__file__).resolve().parents[2] / "references/styles"
    entries = []
    for path in sorted(directory.glob("*.json")):
        style = json.loads(path.read_text(encoding="utf-8"))
        entries.append({"name": style.get("name", path.stem), "label": style.get("label", path.stem)})
    return entries


PLUGIN_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = PLUGIN_ROOT / "references/templates"


def _index_entries(index: Path):
    return list(object_at(json.loads(index.read_bytes()), "index")["templates"])


def list_templates(include_domains=False, domain=None, roots=None):
    """List core templates, optionally merged with installed domain packs.

    ``domain`` restricts the result to one pack; ``roots`` overrides discovery so
    a caller can pass project-local roots resolved from the current directory.
    """
    entries = [] if domain is not None else _index_entries(TEMPLATES_DIR / "index.json")
    if not include_domains and domain is None:
        return entries
    selected = domains.discover(roots=roots if roots is not None else domains.roots_from_cwd())
    if domain is not None and domain not in selected:
        raise ValueError(f"unknown domain pack: {domain}")
    domains.template_owners(selected.values())
    for pack in selected.values():
        if domain is not None and pack.name != domain:
            continue
        for index in pack.templates:
            for entry in _index_entries(index):
                entries.append({**entry, "domain": pack.name, "_root": str(index.parent)})
    return entries


def domain_template_names(roots=None):
    """Template names declared by installed packs, without importing their code.

    A broken pack must not stop core rendering; ``tools/check_domains.py``
    reports pack-level problems separately.
    """
    try:
        packs = domains.discover(roots=roots if roots is not None else domains.roots_from_cwd())
    except ValueError:
        return set()
    return set(domains.template_owners(packs.values()))


def template_definition(name: str):
    core = _index_entries(TEMPLATES_DIR / "index.json")
    for entry in core:
        if entry.get("name") == name:
            path = TEMPLATES_DIR / str(entry.get("definition", ""))
            if path.is_file():
                return path
    roots = domains.roots_from_cwd()
    for entry in list_templates(include_domains=True, roots=roots):
        if entry.get("name") != name:
            continue
        root = Path(entry["_root"]) if "_root" in entry else TEMPLATES_DIR
        path = root / str(entry.get("definition", ""))
        if path.is_file():
            return path
    raise ValueError(f"unknown template: {name}")


def object_at(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field}: expected an object")
    return value


def text_at(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: expected nonempty text")
    return value


def real_at(value, field):
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"{field}: expected a finite number")
    return value


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def preview_png(fig):
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=144)
    return {"preview.png": buffer.getvalue()}


def save_bundle(output, files):
    output.mkdir(parents=True, exist_ok=False)
    created = []
    try:
        for name, contents in files.items():
            path = output / name
            with path.open("xb") as handle:
                created.append(path)
                handle.write(contents)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        if not any(output.iterdir()):
            output.rmdir()
        raise


LATIN_FONTS = ("Calibri", "Carlito", "Arial", "Liberation Sans")
EAST_ASIAN_FONTS = ("Noto Sans SC", "Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC")


def installed_font_families():
    from matplotlib.font_manager import fontManager

    return {entry.name for entry in fontManager.ttflist}


def print_style():
    installed = installed_font_families()
    # Explicit families let the vector backends fall back glyph by glyph.
    families = [family for family in (*LATIN_FONTS, *EAST_ASIAN_FONTS) if family in installed]
    return {**PRINT_STYLE, "font.family": [*families, "DejaVu Sans"]}


PRINT_STYLE = {
    "font.size": 8.5, "axes.labelsize": 8.5, "axes.titlesize": 9.5,
    "axes.linewidth": 0.65, "axes.spines.top": False, "axes.spines.right": False,
    "axes.labelcolor": "#1d2939", "text.color": "#1d2939",
    "xtick.labelsize": 7.5, "ytick.labelsize": 7.5,
    "pdf.fonttype": 42, "svg.fonttype": "none", "svg.hashsalt": "research-session",
    "text.parse_math": False,
}
