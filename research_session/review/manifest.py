"""Create a local --inputs manifest from explicitly selected review material."""

import argparse
import json
import os
import sys
from pathlib import Path

from research_session.core.fs import sha256_file
from research_session.core.jsonio import emit_json

from .evidence import publish_pack


def build_manifest(review_id, inputs, subject=None):
    files, seen = [], set()
    for name in inputs:
        path = os.path.realpath(name)
        identity = os.path.normcase(path)
        if identity in seen:
            raise ValueError("duplicate input path: " + path)
        if not os.path.isfile(path):
            raise ValueError("input must be a regular file: " + path)
        seen.add(identity)
        files.append({"path": path, "sha256": sha256_file(path)})
    result = {"review_id": review_id, "files": sorted(files, key=lambda row: row["path"])}
    if subject is not None:
        subject = os.path.realpath(subject)
        if os.path.normcase(subject) not in seen:
            raise ValueError("review subject must be one of the selected inputs")
        result["review_subject"] = subject
    return result


def manifest_bytes(value):
    return (json.dumps(value, indent=2) + "\n").encode("utf-8")


def publish_manifest(path, value):
    publish_pack(path, manifest_bytes(value))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-id", required=True, help="stable review object identifier")
    parser.add_argument("--input", action="append", required=True, help="exact input file; repeat for each file")
    parser.add_argument("--subject", help="primary input path identifying the review object across packages")
    parser.add_argument("--output", type=Path, required=True, help="new manifest path")
    args = parser.parse_args(argv)
    if not args.review_id.strip():
        parser.error("--review-id must not be empty")
    try:
        publish_manifest(args.output.absolute(), build_manifest(args.review_id, args.input, args.subject))
    except (OSError, ValueError) as exc:
        emit_json({"error": str(exc)}, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
