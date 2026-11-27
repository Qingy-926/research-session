#!/usr/bin/env python3
"""Build the offline research-session-modes candidate package under dist/.

Copies the renderer, backend and manifest byte-for-byte, then
writes a host write-request descriptor and a manifest of SHA-256 digests.
Deterministic: fixed JSON formatting, LF endings, no timestamps. No network
access and no host configuration is touched.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DIST = ROOT / "dist" / "desktop" / "research-session-modes"
EXTENSION_ID = "research-session-modes"
REQUEST_NAME = "extension-write-request.json"
SUMS_NAME = "SHA256SUMS.json"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, payload: dict) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path.write_bytes(text.encode("utf-8"))


def build() -> dict[str, str]:
    renderer_src = SRC / "renderer.js"
    meta_src = SRC / "codexpp.json"
    backend_src = SRC / "backend" / "main.mjs"
    if not renderer_src.is_file() or not meta_src.is_file() or not backend_src.is_file():
        raise SystemExit(f"missing source files under {SRC}")

    renderer_bytes = renderer_src.read_bytes()
    meta_bytes = meta_src.read_bytes()
    backend_bytes = backend_src.read_bytes()
    meta = json.loads(meta_bytes.decode("utf-8"))
    if meta.get("id") != EXTENSION_ID:
        raise SystemExit(f"unexpected extension id: {meta.get('id')!r}")
    if meta.get("backend", {}).get("script") != "backend/main.mjs":
        raise SystemExit("unexpected backend declaration")

    (DIST / "backend").mkdir(parents=True, exist_ok=True)
    (DIST / "renderer.js").write_bytes(renderer_bytes)
    (DIST / "codexpp.json").write_bytes(meta_bytes)
    (DIST / "backend" / "main.mjs").write_bytes(backend_bytes)

    request = {
        "id": EXTENSION_ID,
        "name": meta.get("name", "Research Session"),
        "version": meta["version"],
        "description": meta.get("description", ""),
        "backend": meta["backend"],
        "files": [
            {
                "path": "renderer.js",
                "content": renderer_bytes.decode("utf-8"),
            },
            {
                "path": "backend/main.mjs",
                "content": backend_bytes.decode("utf-8"),
            },
        ],
    }
    write_json(DIST / REQUEST_NAME, request)

    names = ("renderer.js", "codexpp.json", "backend/main.mjs", REQUEST_NAME)
    sums = {name: sha256((DIST / name).read_bytes()) for name in names}
    write_json(DIST / SUMS_NAME, sums)
    return sums


def main() -> None:
    sums = build()
    print(f"packaged {EXTENSION_ID} -> {DIST}")
    for name, digest in sorted(sums.items()):
        print(f"{digest}  {name}")


if __name__ == "__main__":
    main()
