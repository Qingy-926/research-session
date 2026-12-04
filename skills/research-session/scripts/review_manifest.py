"""Create a local --inputs manifest from explicitly selected review material."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path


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
        digest = hashlib.sha256()
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        files.append({"path": path, "sha256": digest.hexdigest()})
    result = {"review_id": review_id, "files": sorted(files, key=lambda row: row["path"])}
    if subject is not None:
        subject = os.path.realpath(subject)
        if os.path.normcase(subject) not in seen:
            raise ValueError("review subject must be one of the selected inputs")
        result["review_subject"] = subject
    return result


def publish_manifest(path, value):
    # Publish a complete file without replacing a concurrent writer's output.
    fd, pending = tempfile.mkstemp(prefix=".review-inputs-", suffix=".pending", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(pending, path)
    finally:
        os.unlink(pending)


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
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
