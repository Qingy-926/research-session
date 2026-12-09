"""Validate one or more drafts against bound input manifests, then publish locally."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from audit_dispatch import _verify_inputs
from review_evidence import identity, lint_pack, publish_pack, sha, validate_pack_draft
from review_manifest import build_manifest, manifest_bytes


def _jobs(rows, directory: Path, reserved: set[str]) -> list[tuple[Path, Path, Path]]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("recipe must be a nonempty array of jobs")
    fields = ("draft", "inputs", "output")
    jobs = []
    for row in rows:
        if (not isinstance(row, dict) or set(row) != set(fields)
                or not all(isinstance(row[key], str) and row[key].strip() for key in fields)):
            raise ValueError("each job requires draft, inputs and output paths")
        draft, inputs, output = (directory / row[key] for key in fields)
        draft = draft.resolve(strict=True)
        # Relative evidence paths are anchored to the supplied manifest path, even for a link.
        output = output.parent.resolve(strict=True) / output.name
        reserved.update((identity(draft), identity(inputs)))
        jobs.append((draft, inputs, output))
    for _, _, output in jobs:
        key = identity(output)
        if key in reserved or output.is_symlink():
            raise ValueError(f"output must be distinct from inputs and other outputs: {output}")
        reserved.add(key)
    return jobs


def _matches_existing(output: Path, raw: bytes, *, cleanup: bool = False) -> tuple[bool, str | None]:
    try:
        info = output.lstat()
    except FileNotFoundError:
        return False, None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"output must be a regular file: {output}")
    if info.st_size != len(raw) or output.read_bytes() != raw:
        raise ValueError(f"output exists with different bytes: {output}")
    if info.st_nlink == 1:
        return True, None
    if info.st_nlink == 2:
        for alias in output.parent.glob(".review-pack-*.pending"):
            if alias == output:
                continue
            try:
                alias_info = alias.lstat()
                if not stat.S_ISREG(alias_info.st_mode) or not os.path.samestat(info, alias_info):
                    continue
                if cleanup:
                    alias.unlink(missing_ok=True)
                    return True, None
                return True, str(alias)
            except FileNotFoundError:
                continue
            except OSError:
                if cleanup and alias.exists() and output.samefile(alias):
                    return True, str(alias)
                raise
    if output.stat().st_nlink == 1:
        return True, None
    raise ValueError(f"output has unverified hard links: {output}")


def _prepare(jobs: list[tuple[Path, Path, Path]], new_inputs: bytes | None = None):
    drafts, manifests, linted = {}, {}, set()
    bound_paths, staged = set(), []
    for draft, manifest, output in jobs:
        if draft not in drafts:
            raw = draft.read_bytes()
            validate_pack_draft(raw)
            drafts[draft] = raw, sha(raw)
        raw, pack_sha = drafts[draft]
        if manifest not in manifests:
            data = manifest.read_bytes() if new_inputs is None else new_inputs
            inputs = _verify_inputs(manifest, json.loads(data.decode("utf-8")))
            manifests[manifest] = inputs, sha(data)
            bound_paths.update(os.path.normcase(row["path"]) for row in inputs["files"])
        inputs, inputs_sha = manifests[manifest]
        key = (manifest, pack_sha)
        if key not in linted:
            lint_pack(raw, inputs)
            linted.add(key)
        staged.append((output, raw, {"output": str(output), "pack_sha256": pack_sha,
                                     "inputs": str(manifest), "inputs_sha256": inputs_sha}))
    if new_inputs is not None:
        draft, manifest, _ = jobs[0]
        if identity(manifest) == identity(draft) or identity(manifest) in bound_paths:
            raise ValueError(f"new manifest must be distinct from draft and bound evidence: {manifest}")
        staged.insert(0, (manifest, new_inputs, None))
    for output, raw, _ in staged:
        if identity(output) in bound_paths:
            raise ValueError(f"output must be distinct from bound evidence: {output}")
        _matches_existing(output, raw)
    return staged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("recipe", nargs="?", type=Path, help="JSON array with draft, inputs and output paths")
    for name in ("draft", "inputs", "output"):
        parser.add_argument(f"--{name}", help=f"{name} path for single-pack preparation")
    parser.add_argument("--review-id", help="stable object ID for a new --inputs manifest")
    parser.add_argument("--input", action="append", help="selected input for a new manifest; repeat for each file")
    parser.add_argument("--subject", help="primary input in the new manifest")
    args = parser.parse_args(argv)
    direct = {key: getattr(args, key) for key in ("draft", "inputs", "output")}
    given = sum(value is not None for value in direct.values())
    if given != (0 if args.recipe else len(direct)):
        parser.error("provide either a recipe or all of --draft, --inputs and --output")
    new_manifest = any(value is not None for value in (args.review_id, args.input, args.subject))
    if new_manifest and (args.recipe or not (args.review_id or "").strip() or not args.input):
        parser.error("new manifest requires a single draft, nonempty --review-id and at least one --input")
    result = {"ok": False, "local_only": True, "gate_passed": False,
              "request_started": False, "packs": []}
    try:
        if args.recipe:
            recipe = args.recipe.absolute()
            jobs = _jobs(json.loads(recipe.read_text(encoding="utf-8")), recipe.parent, {identity(recipe)})
        else:
            jobs = _jobs([direct], Path.cwd(), set())
        new_inputs = manifest_bytes(build_manifest(args.review_id, args.input, args.subject)) if new_manifest else None
        for output, raw, metadata in _prepare(jobs, new_inputs):
            reused, pending = _matches_existing(output, raw, cleanup=True)
            if not reused:
                pending = publish_pack(output, raw)
            if metadata is not None:
                result["packs"].append({**metadata, "published": True, "reused": reused})
            if pending:
                result.setdefault("cleanup_pending", []).append(pending)
                if metadata is not None:
                    result["packs"][-1]["cleanup_pending"] = pending
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({**result, "error": str(exc)}, ensure_ascii=True))
        return 2
    print(json.dumps({**result, "ok": True}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
