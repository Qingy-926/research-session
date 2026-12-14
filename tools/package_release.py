#!/usr/bin/env python3
"""Build a deterministic research-session release archive.

Standard library only; runs on Windows and Ubuntu. The same source tree always
produces byte-identical output: entries are sorted by POSIX relative path, the
timestamp and file mode are fixed, and deflate uses a fixed compression level.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

if __name__ == "__main__" and not __package__:
    from gallery import gallery_dirs, gallery_rows, preview_files, repro_manifest
else:
    from tools.gallery import gallery_dirs, gallery_rows, preview_files, repro_manifest

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "dist"
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o100644
COMPRESS_LEVEL = 9
WORKFLOW_IDS = ("idea-to-prereg", "run-to-ledger", "repro-audit")
ROLE_IDS = ("lead", "executor", "reviewer")
EXPECTED_SKILLS = 24

INCLUDE_DIRS = (".codex-plugin", ".claude-plugin", "skills", "workflows", "roles", "scripts",
                "research_session", "domains", "references", "contracts", "assets", "hooks", "docs", ".github",
                "tests", "tools", "evals")
INCLUDE_FILES = ("LICENSE", "README.md", "CHANGELOG.md", "CONTRIBUTING.md",
                 "SECURITY.md", "THIRD_PARTY_NOTICES.md", ".gitignore", "pytest.ini", "pyproject.toml")
REQUIRED_PATHS = INCLUDE_DIRS + INCLUDE_FILES + (
    ".claude-plugin/marketplace.json", "hooks/hooks.json", "evals/run.py", "evals/cases/skill-triggers.json",
    "references/templates/gallery.md", "references/templates/examples/build_gallery_previews.py", "tools/gallery.py",
)

EXCLUDE_DIR_NAMES = {".git", "dist", "__pycache__", ".pytest_cache", ".venv", "venv",
                     "env", ".research-session-runs"}
EXCLUDE_FILE_NAMES = {"provider-config.local.json", ".DS_Store", "Thumbs.db"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".log")
PRIVATE_EVIDENCE_PREFIX = "04-验证"


class PackageError(RuntimeError):
    pass


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def artifact_version(root):
    codex = read_json(root / ".codex-plugin" / "plugin.json")["version"]
    claude = read_json(root / ".claude-plugin" / "plugin.json")["version"]
    if codex != claude:
        raise PackageError("manifest versions disagree: codex=%s claude=%s" % (codex, claude))
    tree = ast.parse((root / 'research_session/__init__.py').read_bytes())
    versions = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == '__version__' for t in node.targets)]
    if versions != [codex]:
        raise PackageError("package and manifest versions disagree")
    return codex


def contract_versions(root):
    versions = {}
    for path in sorted((root / "contracts").glob("*.json")):
        payload = read_json(path)
        versions[path.name] = payload.get("contract_version", "unknown")
    if not versions:
        raise PackageError("no contract files found under contracts/")
    return versions


def exclusion_reason(relative):
    for part in relative.parts[:-1]:
        if part in EXCLUDE_DIR_NAMES:
            return "directory " + part
        if part.startswith(PRIVATE_EVIDENCE_PREFIX):
            return "private evidence " + part
    name = relative.name
    if name in EXCLUDE_FILE_NAMES:
        return "file name " + name
    if name.endswith(EXCLUDE_SUFFIXES):
        return "file suffix"
    if ".bak" in name:
        return "backup file"
    return None


def collect_files(root):
    files = set()
    for name in INCLUDE_FILES:
        path = root / name
        if not path.is_file():
            raise PackageError("missing required file: " + name)
        files.add(PurePosixPath(name))
    for name in INCLUDE_DIRS:
        base = root / name
        if not base.is_dir():
            raise PackageError("missing required directory: " + name)
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            relative = PurePosixPath(path.relative_to(root).as_posix())
            if exclusion_reason(relative):
                continue
            files.add(relative)
    return sorted(files, key=lambda item: item.as_posix())


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def build_archive(root, files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=COMPRESS_LEVEL) as archive:
        for relative in files:
            info = zipfile.ZipInfo(relative.as_posix(), date_time=ZIP_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 0
            info.external_attr = FILE_MODE << 16
            info.internal_attr = 0
            archive.writestr(info, (root / relative.as_posix()).read_bytes(),
                             compress_type=zipfile.ZIP_DEFLATED,
                             compresslevel=COMPRESS_LEVEL)
    return buffer.getvalue()


def verify_layered_payload(root: Path) -> None:
    """Check that each discovered entry points at its canonical shipped body."""
    root = root.resolve()
    workflows = {name: f"workflows/{name}/WORKFLOW.md" for name in WORKFLOW_IDS}
    adapters = {f"roles/adapters/claude/{name}.md": f"roles/{name}/ROLE.md" for name in ROLE_IDS}
    targets = {**workflows, "research-scout": workflows["idea-to-prereg"],
               "research-run": workflows["run-to-ledger"], "research-copilot": "roles/lead/ROLE.md",
               "research-reviewer": "roles/reviewer/ROLE.md",
               "research-session": "references/entry/research-session.md"}
    if read_json(root / ".claude-plugin/plugin.json").get("agents") != [f"./{name}" for name in adapters]:
        raise PackageError("Claude manifest does not declare the three role adapters")
    skills = {entry.parent.name: entry for entry in root.glob("skills/*/SKILL.md")}
    if len(skills) != EXPECTED_SKILLS or not targets.keys() <= skills.keys():
        raise PackageError(f"expected {EXPECTED_SKILLS} skills including all named entries")
    entries = {path: targets.get(name, f"references/methods/{name}.md") for name, path in skills.items()}
    entries.update({root / path: target for path, target in adapters.items()})
    for path, expected in entries.items():
        relative = path.relative_to(root)
        if not path.is_file():
            raise PackageError(f"missing entry: {relative.as_posix()}")
        header, delimiter, body = path.read_text(encoding="utf-8").partition("\n---\n")
        name = path.parent.name if path.name == "SKILL.md" else path.stem
        if not delimiter or not header.startswith("---\n") or f"name: {name}" not in header.splitlines():
            raise PackageError(f"invalid entry metadata: {relative.as_posix()}")
        links = re.findall(r"\[[^\]\n]+\]\(([^)\s]+)\)", body)
        if len(links) != 1 or Path(links[0]).anchor:
            raise PackageError(f"entry must reference one relative body: {relative.as_posix()}")
        target = (path.parent / links[0]).resolve()
        if not target.is_relative_to(root) or target.relative_to(root).as_posix() != expected:
            raise PackageError(f"invalid entry target: {relative.as_posix()} -> {links[0]}")
        if not target.is_file():
            raise PackageError(f"missing entry target: {expected}")


def verify_galleries(root: Path) -> None:
    """Require gallery previews whose bytes match the shipped repro manifest."""
    root = root.resolve()
    try:
        grouped: dict[Path, list[Path]] = {}
        for _, _, image in gallery_rows(root):
            if not image.is_file():
                raise PackageError(f"missing gallery preview: {image.relative_to(root).as_posix()}")
            grouped.setdefault(image.parent, []).append(image)
    except (ValueError, OSError) as exc:
        raise PackageError(f"invalid gallery: {exc}") from exc
    directories = set(gallery_dirs(root))
    if set(grouped) != directories:
        unmatched = sorted(path.relative_to(root).as_posix() for path in directories.symmetric_difference(grouped))
        raise PackageError(f"unmatched gallery preview directories: {unmatched}")
    for directory, previews in grouped.items():
        relative = directory.relative_to(root).as_posix()
        try:
            recorded = repro_manifest(directory)
        except ValueError as exc:
            raise PackageError(str(exc)) from exc
        actual = {path.name for path in previews}
        disk = set(preview_files(directory))
        if disk != actual:
            raise PackageError(f"{relative}: missing {sorted(actual - disk)}, extra {sorted(disk - actual)}")
        if set(recorded) != actual:
            raise PackageError(
                "%s/repro.json does not match its previews: missing %s, extra %s"
                % (relative, sorted(actual - set(recorded)), sorted(set(recorded) - actual)))
        for path in previews:
            if digest_bytes(path.read_bytes()) != recorded[path.name]:
                raise PackageError(f"gallery preview hash mismatch: {path.relative_to(root).as_posix()}")


def verify_archive(payload, version, expected_names):
    with tempfile.TemporaryDirectory(prefix="research-session-verify-") as tmp:
        target = Path(tmp)
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            if archive.testzip() is not None:
                raise PackageError("archive failed its internal CRC check")
            names = archive.namelist()
            archive.extractall(target)
        if names != expected_names:
            raise PackageError("archive entries do not match the sorted source list")
        runtime = {p.relative_to(ROOT).as_posix() for p in (ROOT / 'research_session').rglob('*.py')}
        if missing := runtime.difference(names):
            raise PackageError(f"missing runtime files: {sorted(missing)}")
        for source in ROOT.glob("domains/*/templates/gallery.md"):
            if source.relative_to(ROOT).as_posix() not in names:
                raise PackageError(f"missing domain gallery: {source.relative_to(ROOT)}")
        for name in names:
            relative = PurePosixPath(name)
            reason = exclusion_reason(relative)
            if reason:
                raise PackageError("excluded path leaked into archive: %s (%s)" % (name, reason))
        for name in REQUIRED_PATHS:
            if not (target / name).exists():
                raise PackageError("required path missing after extraction: " + name)
        extracted_version = artifact_version(target)
        if extracted_version != version:
            raise PackageError("extracted manifest version %s differs from %s"
                               % (extracted_version, version))
        verify_layered_payload(target)
        verify_galleries(target)
        for relative in expected_names:
            extracted = target / relative
            if digest_bytes(extracted.read_bytes()) != digest_bytes(
                    (ROOT / relative).read_bytes()):
                raise PackageError("content mismatch after extraction: " + relative)


def build_manifest(root, version, files, payload):
    entries = []
    for relative in files:
        data = (root / relative.as_posix()).read_bytes()
        entries.append({"path": relative.as_posix(), "sha256": digest_bytes(data),
                        "bytes": len(data)})
    return {
        "schema": "research-session-release/v1",
        "name": "research-session",
        "version": version,
        "contract_versions": contract_versions(root),
        "archive": {"filename": "research-session-%s.zip" % version,
                    "sha256": digest_bytes(payload), "bytes": len(payload)},
        "file_count": len(entries),
        "total_bytes": sum(entry["bytes"] for entry in entries),
        "files": entries,
        "exclusion_rules": {
            "directories": sorted(EXCLUDE_DIR_NAMES),
            "file_names": sorted(EXCLUDE_FILE_NAMES),
            "suffixes": list(EXCLUDE_SUFFIXES),
            "private_evidence_prefix": PRIVATE_EVIDENCE_PREFIX,
            "root_allowlist_dirs": list(INCLUDE_DIRS),
            "root_allowlist_files": list(INCLUDE_FILES),
        },
    }


def run(check_only, out_dir):
    version = artifact_version(ROOT)
    files = collect_files(ROOT)
    payload = build_archive(ROOT, files)
    verify_archive(payload, version, [item.as_posix() for item in files])
    manifest = build_manifest(ROOT, version, files, payload)
    digest = manifest["archive"]["sha256"]

    if check_only:
        print(json.dumps({"check-only": "ok", "version": version,
                          "files": manifest["file_count"], "sha256": digest},
                         ensure_ascii=False))
        return

    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / manifest["archive"]["filename"]
    zip_path.write_bytes(payload)
    if hashlib.sha256(zip_path.read_bytes()).hexdigest() != digest:
        raise PackageError("written archive does not match its computed digest")

    sha_path = out_dir / (zip_path.name + ".sha256")
    sha_path.write_text("%s  %s\n" % (digest, zip_path.name), encoding="utf-8")

    manifest_path = out_dir / ("%s.manifest.json" % version)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")

    verify_archive(zip_path.read_bytes(), version, [item.as_posix() for item in files])
    print("%s  %s" % (digest, zip_path.name))
    print("package: %s" % zip_path)
    print("manifest: %s" % manifest_path)
    print("files: %d; skills: %d" % (manifest["file_count"], EXPECTED_SKILLS))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build a deterministic release zip.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="output directory (default: <repo>/dist)")
    parser.add_argument("--check-only", action="store_true",
                        help="build and verify in memory without writing dist")
    args = parser.parse_args(argv)
    try:
        run(args.check_only, args.out.resolve())
    except PackageError as error:
        print("package_release: %s" % error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
