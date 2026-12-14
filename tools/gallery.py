"""Read the shipped gallery tables without importing the rendering stack."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path

REPRO_SCHEMA = "research-session/gallery-repro/v1"
ROW = re.compile(
    r"\|\s*`([a-z0-9-]+)`\s*\|\s*!\[[^]]*\]\(([^)]+\.png)\)\s*\|"
    r"\s*\[[^]]+\]\(([^)]+\.json)\)\s*\|"
)


def gallery_rows(root: Path) -> Iterator[tuple[str, Path, Path]]:
    """Yield unique (output name, spec, preview) rows, including missing previews for rebuilds."""
    root = root.resolve()
    galleries = [root / "references/templates/gallery.md", *sorted(root.glob("domains/*/templates/gallery.md"))]
    seen: dict[str, Path] = {}
    for gallery in galleries:
        rows = 0
        for line in gallery.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line.startswith("|") or not any(token in line for token in ("`", "![", ".json)")):
                continue
            match = ROW.match(line)
            if not match:
                raise ValueError(f"invalid gallery row in {gallery}: {line}")
            name, image, source = match.groups()
            preview = (gallery.parent / image).resolve()
            spec = (gallery.parent / source).resolve()
            if name in seen:
                raise ValueError(f"duplicate gallery output {name}: {seen[name]} and {spec}")
            if not spec.is_relative_to(root) or not preview.is_relative_to(root) or preview.stem != name:
                raise ValueError(f"invalid gallery paths for {name}: {gallery}")
            data = json.loads(spec.read_bytes())
            if not isinstance(data, dict) or data.get("template") != name:
                raise ValueError(f"expected template {name} in {spec}")
            seen[name] = spec
            rows += 1
            yield name, spec, preview
        if not rows:
            raise ValueError(f"empty gallery: {gallery}")


def gallery_dirs(root: Path) -> list[Path]:
    """Preview directories holding a gallery plus its repro hash manifest."""
    root = root.resolve()
    return [root / "references/templates/previews", *sorted(root.glob("domains/*/previews"))]


def repro_manifest(directory: Path) -> dict[str, str]:
    """Read ``repro.json`` and return the recorded preview hashes."""
    path = directory / "repro.json"
    if not path.is_file():
        raise ValueError(f"missing repro manifest: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"invalid repro manifest: {path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema") != REPRO_SCHEMA:
        raise ValueError(f"invalid repro manifest: {path}")
    previews = payload.get("previews")
    if not isinstance(previews, dict) or not previews:
        raise ValueError(f"empty repro manifest: {path}")
    if not all(re.fullmatch(r"[a-z0-9][a-z0-9-]*\.png", name)
               and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
               for name, digest in previews.items()):
        raise ValueError(f"invalid repro entries: {path}")
    return previews


def preview_files(directory: Path) -> dict[str, Path]:
    """Inventory actual filenames, preserving case even on Windows."""
    return {path.relative_to(directory).as_posix(): path for path in sorted(directory.rglob("*"))
            if path.is_file() and path.suffix.casefold() == ".png"}


def write_repro_manifest(directory: Path) -> Path:
    """Record the SHA-256 of every preview PNG in ``directory``."""
    previews = {name: hashlib.sha256(path.read_bytes()).hexdigest()
                for name, path in preview_files(directory).items()}
    if not previews:
        raise ValueError(f"no previews to record: {directory}")
    if any(not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.png", name) for name in previews):
        raise ValueError(f"invalid preview filenames: {directory}")
    target = directory / "repro.json"
    payload = {"schema": REPRO_SCHEMA, "previews": previews}
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target
