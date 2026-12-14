"""Load the optional renderer module a domain pack ships.

The pack's manifest names the entry file; nothing under `research_session` names
a domain template. A module is loaded once per pack and reused afterwards.
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType

from research_session import domains

_CACHE: dict[str, ModuleType] = {}


def module(pack: domains.DomainPack) -> ModuleType | None:
    path = pack.renderer_path
    if path is None:
        return None
    return _load(pack, path)


def _load(pack: domains.DomainPack, path: Path) -> ModuleType:
    key = f"{path.resolve()}@{pack.manifest['version']}"
    if key in _CACHE:
        return _CACHE[key]
    # Relative imports share sys.modules, including across projects in a single process.
    name = f"research_session_domain_{hashlib.sha256(key.encode()).hexdigest()}"
    spec = importlib.util.spec_from_file_location(
        name, path, submodule_search_locations=[str(path.parent)])
    if spec is None or spec.loader is None:
        raise ValueError(f"domain {pack.name}: renderer cannot be loaded: {path}")
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[name] = loaded
    try:
        spec.loader.exec_module(loaded)
    except Exception:
        for imported in tuple(sys.modules):
            if imported == name or imported.startswith(name + "."):
                sys.modules.pop(imported, None)
        raise
    _CACHE[key] = loaded
    return loaded


def panel_module() -> ModuleType:
    # Legacy panel specs have no pack id. Never run project code implicitly for them.
    pack = domains.panel_owner(domains.discover().values())
    if pack is None:
        raise ValueError('no shipped panel renderer')
    return load_panels(pack)


def load_panels(pack: domains.DomainPack) -> ModuleType:
    if pack.panel_renderer_path is None:
        raise ValueError(f'domain {pack.name}: no panel renderer')
    loaded = _load(pack, pack.panel_renderer_path)
    for name in ('build_bundle', 'bundle_outputs', 'main'):
        if not callable(getattr(loaded, name, None)):
            raise ValueError(f'domain {pack.name}: panel renderer requires callable {name}')
    return loaded


def installed_packs() -> dict[str, domains.DomainPack]:
    """Read manifests afresh so that lists and dispatch see the same packs."""
    return domains.discover(roots=domains.roots_from_cwd())


def module_for(template: str) -> ModuleType | None:
    """Resolve ownership from indexes before importing the selected module."""
    if template in domains.core_template_names():
        return None
    owner = domains.template_owners(installed_packs().values()).get(template)
    return module(owner) if owner is not None else None


def call(template: str, spec, style, ctx):
    loaded = module_for(template)
    renderers = getattr(loaded, "RENDERERS", {}) if loaded is not None else {}
    if not isinstance(renderers, Mapping) or not callable(renderers.get(template)):
        raise ValueError(f"template: {template} has no renderer")
    return renderers[template](spec, style, ctx)


def _declares(template: str, attribute: str) -> bool:
    loaded = module_for(template)
    return loaded is not None and template in getattr(loaded, attribute, ())


def grid_check(template: str) -> bool:
    return _declares(template, "GRID_CHECK")


def plot_template(template: str) -> bool:
    return _declares(template, "PLOT_TEMPLATES")


def compact_fonts(template: str) -> bool:
    return _declares(template, "COMPACT_FONTS")


def name_fallback(template: str) -> bool:
    return _declares(template, "NAME_FALLBACK")


def input_paths(spec, template: str) -> list[str]:
    loaded = module_for(template)
    if loaded is None or not hasattr(loaded, "input_paths"):
        return []
    return list(loaded.input_paths(spec))
