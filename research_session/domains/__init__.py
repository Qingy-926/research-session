"""Optional domain packs.

The core never imports a domain. A project profile selects one pack, and the
pack supplies domain review criteria, templates, examples and optional checks.

Packs are discovered from two roots, project first:

1. ``<project>/<profile.domains_dir>`` (default ``domains``), so a project can
   accumulate its own domain capability without touching the plugin tree;
2. the plugin's shipped ``domains/`` directory.

A project pack with the same name shadows the shipped one; the resolved
``source`` keeps that visible instead of hiding it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DOMAIN_SCHEMA = "research-session/domain/v1"
DEFAULT_PROJECT_DOMAINS = "domains"
PROJECT_PROFILE = ".research-session.json"
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_REQUIRES = re.compile(r"^(?:(>=|==)\s*)?(\d+\.\d+\.\d+)$")
SOURCE_PLUGIN = "plugin"
SOURCE_PROJECT = "project"


@dataclass(frozen=True)
class DomainPack:
    name: str
    root: Path
    manifest: Mapping[str, Any]
    source: str = SOURCE_PLUGIN

    @property
    def review_path(self) -> Path:
        return self.root / str(self.manifest["review"])

    @property
    def templates(self) -> tuple[Path, ...]:
        return tuple(self.root / item for item in self.manifest.get("templates", []))

    @property
    def examples(self) -> tuple[Path, ...]:
        return tuple(self.root / item for item in self.manifest.get("examples", []))

    @property
    def checks(self) -> tuple[Path, ...]:
        return tuple(self.root / item for item in self.manifest.get("checks", []))

    @property
    def renderer_path(self) -> Path | None:
        if "renderer" not in self.manifest:
            return None
        return self.root / str(self.manifest["renderer"])

    @property
    def panel_renderer_path(self) -> Path | None:
        if 'panel_renderer' not in self.manifest:
            return None
        return self.root / str(self.manifest['panel_renderer'])

    @property
    def requires(self) -> str | None:
        value = self.manifest.get("requires")
        return value if isinstance(value, str) else None

    @property
    def codeowners(self) -> tuple[str, ...]:
        return tuple(self.manifest.get("codeowners", ()))

    @property
    def documentation(self) -> str | None:
        value = self.manifest.get("documentation")
        return value if isinstance(value, str) else None

    @property
    def template_names(self) -> tuple[str, ...]:
        """Template names declared by the pack's indexes, in declaration order."""
        names: list[str] = []
        for index in self.templates:
            for entry in _index_entries(index):
                name = entry.get("name")
                if isinstance(name, str):
                    names.append(name)
        return tuple(names)


def _index_entries(index: Path) -> list[dict[str, Any]]:
    payload = json.loads(index.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("templates"), list):
        raise ValueError(f"template index must hold a templates list: {index}")
    entries = payload["templates"]
    if not all(isinstance(entry, dict) for entry in entries):
        raise ValueError(f"template index entries must be objects: {index}")
    return entries


def plugin_root() -> Path:
    return Path(__file__).resolve().parents[2]


def domains_root(root: str | Path | None = None) -> Path:
    """The plugin's shipped domain directory."""
    if root is not None:
        return Path(root).resolve()
    return plugin_root() / "domains"


def search_roots(project_dir: str | Path | None = None) -> tuple[Path, ...]:
    """Project-local domain directory first, then the shipped one."""
    roots: list[Path] = []
    if project_dir is not None:
        roots.append(Path(project_dir).resolve())
    shipped = domains_root()
    roots.append(shipped)
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return tuple(unique)


def project_directory(root: Path, profile: Mapping[str, Any]) -> Path:
    """Resolve the profile's domain directory using the same rules on both hosts."""
    value = profile.get("domains_dir", DEFAULT_PROJECT_DOMAINS)
    if not isinstance(value, str) or not value.strip() or re.match(r"^[A-Za-z]:", value):
        raise ValueError(f"profile domains_dir must be a project-relative path: {value!r}")
    parts = re.split(r"[/\\]", value)
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"profile domains_dir must be a project-relative path: {value!r}")
    directory = root.joinpath(*parts).resolve()
    if not directory.is_relative_to(root.resolve()):
        raise ValueError(f"profile domains_dir must resolve inside the project: {value!r}")
    return directory


def roots_from_cwd(start: str | Path | None = None) -> tuple[Path, ...]:
    """Resolve search roots by walking up to the nearest project profile.

    A project profile names ``domains_dir``; a project without one still counts
    when its ``domains/`` directory holds at least one pack manifest.
    """
    current = Path(start or Path.cwd()).resolve()
    candidates = (current, *current.parents)
    for candidate in candidates:
        profile = candidate / PROJECT_PROFILE
        if profile.is_file():
            try:
                data = json.loads(profile.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ValueError(f"unreadable profile {profile}: {exc}") from exc
            if not isinstance(data, dict):
                raise ValueError(f"profile must be an object: {profile}")
            return search_roots(project_directory(candidate, data))
    for candidate in candidates:
        local = candidate / DEFAULT_PROJECT_DOMAINS
        if any(local.glob("*/manifest.json")):
            return search_roots(local)
    return search_roots()


def _relative(value: Any, field: str, root: Path) -> str:
    if (not isinstance(value, str) or not value.strip() or re.match(r"^[A-Za-z]:|^[/\\]", value)
            or ".." in re.split(r"[/\\]", value)):
        raise ValueError(f"domain {field} must be a project-relative path")
    target = root / value
    if not target.resolve().is_relative_to(root.resolve()) or not target.is_file():
        raise ValueError(f"domain {field} does not exist as a local file: {value}")
    return value


def _version_tuple(text: str) -> tuple[int, int, int]:
    major, minor, patch = (int(part) for part in text.split("."))
    return major, minor, patch


def core_version() -> str:
    from research_session import __version__

    return __version__


def requires_ok(requires: str, current: str | None = None) -> bool:
    """Accept ``>=x.y.z`` and bare ``x.y.z`` (treated as a minimum)."""
    match = _REQUIRES.fullmatch(requires.strip())
    if match is None:
        raise ValueError(f"domain requires must look like >=9.0.0: {requires!r}")
    operator, wanted = match.group(1) or ">=", match.group(2)
    have = _version_tuple(current or core_version())
    need = _version_tuple(wanted)
    return have == need if operator == "==" else have >= need


def _load_at(pack_root: Path, name: str, source: str) -> DomainPack:
    path = pack_root / name / "manifest.json"
    if not path.resolve().is_relative_to(pack_root.resolve()):
        raise ValueError(f"domain manifest must be inside its root: {path}")
    if not path.is_file():
        raise ValueError(f"unknown domain pack: {name}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"domain manifest is unreadable: {path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError(f"domain manifest must be an object: {path}")
    if manifest.get("schema") != DOMAIN_SCHEMA:
        raise ValueError(f"unsupported domain schema: {manifest.get('schema')!r}")
    declared = manifest.get("name")
    if not isinstance(declared, str) or declared != name or _NAME.fullmatch(name) is None:
        raise ValueError(f"domain name mismatch or invalid: {declared!r}")
    if not isinstance(manifest.get("description"), str) or not manifest["description"].strip():
        raise ValueError("domain description is required")
    version = manifest.get("version")
    if not isinstance(version, str) or _VERSION.fullmatch(version) is None:
        raise ValueError(f"domain version must look like 1.0.0: {version!r}")
    owners = manifest.get("codeowners", [])
    if not isinstance(owners, list) or not all(isinstance(owner, str) and owner.strip() for owner in owners):
        raise ValueError("domain codeowners must be a list of nonempty strings")
    if "documentation" in manifest:
        document = manifest["documentation"]
        if not isinstance(document, str) or not document.strip():
            raise ValueError("domain documentation must be nonempty text")
        if not re.fullmatch(r"https?://[^\s/]+(?:/\S*)?", document):
            _relative(document, "documentation", path.parent)
    if "requires" in manifest:
        requires = manifest["requires"]
        if not isinstance(requires, str) or not requires_ok(requires):
            raise ValueError(f"domain {name} requires {requires!r}; core is {core_version()}")
    pack_root_path = path.parent
    _relative(manifest.get("review"), "review", pack_root_path)
    for field in ("templates", "examples", "checks"):
        values = manifest.get(field, [])
        if not isinstance(values, list):
            raise ValueError(f"domain {field} must be a list")
        for value in values:
            _relative(value, field, pack_root_path)
    if "renderer" in manifest:
        _relative(manifest.get("renderer"), "renderer", pack_root_path)
    if 'panel_renderer' in manifest:
        entry = _relative(manifest['panel_renderer'], 'panel_renderer', pack_root_path)
        if not entry.endswith('.py'):
            raise ValueError('domain panel_renderer must be a Python file')
        if source != SOURCE_PLUGIN:
            raise ValueError('domain panel_renderer is reserved for shipped packs')
    return DomainPack(name=name, root=pack_root_path, manifest=manifest, source=source)


def load(name: str, root: str | Path | None = None, *, roots: Iterable[str | Path] | None = None) -> DomainPack:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError(f"unknown domain pack: {name}")
    for base in (domains_root(root),) if roots is None else roots:
        base_path = Path(base).resolve()
        if (base_path / name / "manifest.json").is_file():
            source = SOURCE_PROJECT if base_path != domains_root() else SOURCE_PLUGIN
            return _load_at(base_path, name, source)
    raise ValueError(f"unknown domain pack: {name}")


def discover(
    root: str | Path | None = None,
    *,
    roots: Iterable[str | Path] | None = None,
) -> dict[str, DomainPack]:
    """Discover packs across roots; the first root that declares a name wins."""
    if roots is None:
        bases: tuple[Path, ...] = (domains_root(root),)
    else:
        bases = tuple(Path(base).resolve() for base in roots)
    found: dict[str, DomainPack] = {}
    for base in bases:
        if not base.is_dir():
            continue
        for manifest in sorted(base.glob("*/manifest.json")):
            name = manifest.parent.name
            if name in found:
                continue
            source = SOURCE_PROJECT if base != domains_root() else SOURCE_PLUGIN
            found[name] = _load_at(base, name, source)
    return found


def for_profile(
    profile: Mapping[str, Any] | None,
    root: str | Path | None = None,
    *,
    project_root: str | Path | None = None,
) -> DomainPack | None:
    if not profile:
        return None
    name = profile.get("domain")
    if not name:
        return None
    if not isinstance(name, str):
        raise ValueError("profile domain must be a string")
    if project_root is None:
        return load(name, root)
    roots = search_roots(project_directory(Path(project_root), profile))
    return load(name, roots=roots)


def panel_owner(packs: Iterable[DomainPack]) -> DomainPack | None:
    owners = [pack for pack in packs if pack.panel_renderer_path is not None]
    if len(owners) > 1:
        raise ValueError('duplicate panel renderer: ' + ', '.join(pack.name for pack in owners))
    return owners[0] if owners else None


def core_template_names() -> set[str]:
    return {entry["name"] for entry in _index_entries(plugin_root() / "references/templates/index.json")}


def template_owners(packs: Iterable[DomainPack]) -> dict[str, DomainPack]:
    """Resolve unique template owners without loading any renderer."""
    reserved = core_template_names()
    owners: dict[str, DomainPack] = {}
    for pack in packs:
        for name in pack.template_names:
            if name in reserved or name in owners:
                previous = "core" if name in reserved else owners[name].name
                raise ValueError(f"duplicate template {name}: {previous} and {pack.name}")
            owners[name] = pack
    return owners


def audit(pack: DomainPack) -> list[str]:
    """Static checks that need no domain code execution.

    Returns human-readable problems; an empty list means the pack is coherent.
    Dynamic checks (loading the renderer, running declared checks) live in
    ``tools/check_domains.py`` so the core never imports domain code.
    """
    problems: list[str] = []
    names: list[str] = []
    for index in pack.templates:
        try:
            entries = _index_entries(index)
        except (OSError, ValueError) as exc:
            problems.append(f"template index unreadable: {index.name}: {exc}")
            continue
        for entry in entries:
            name = entry.get("name")
            definition = entry.get("definition")
            if not isinstance(name, str) or _NAME.fullmatch(name) is None:
                problems.append(f"invalid template name in {index.name}: {name!r}")
                continue
            if name in names:
                problems.append(f"duplicate template name across indexes: {name}")
            names.append(name)
            if not isinstance(entry.get("label"), str) or not entry["label"].strip():
                problems.append(f"template label missing: {name}")
            try:
                filename = _relative(definition, "definition", index.parent)
                data = json.loads((index.parent / filename).read_bytes())
                if not isinstance(data, dict) or data.get("name") != name or not isinstance(data.get("defaults"), dict):
                    raise ValueError(f"expected name {name!r} and a defaults object")
            except (OSError, ValueError) as exc:
                problems.append(f"template definition missing or invalid: {name} -> {definition!r}: {exc}")
    if pack.renderer_path is not None and not names:
        problems.append("pack declares a renderer but no template index")
    if pack.renderer_path is None and names:
        problems.append("pack declares templates but no renderer")
    if pack.requires and not requires_ok(pack.requires):
        problems.append(f"requires {pack.requires} but core is {core_version()}")
    return problems
