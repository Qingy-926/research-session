"""Render byte-bound source and record explicit local verification commands.

CLI: --source PATH [--lines START END], or --verify RECORD --input PATH
     [--cwd DIR] -- COMMAND ARG ... . Linting never executes supplied commands.
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from research_session.core.fs import sha256_file
from research_session.core.jsonio import emit_json

from .reader import check_reproduction, check_status, identity
from .reader import sha256_hex as sha

RESULT_PATTERN = re.compile(r"\b(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b")
TASK_V2_SCHEMA = "research-session/task-approval/v2"
CACHE_MAX_BYTES = 8 * 1024 * 1024
CACHE_ENTRY_BYTES = 2 * 1024 * 1024


class EvidenceCache:
    """Reuse evidence bytes within one lint without unbounded growth."""

    def __init__(self, max_bytes=CACHE_MAX_BYTES, max_entry_bytes=CACHE_ENTRY_BYTES):
        self._entries = {}
        self._bytes = 0
        self._max_bytes = max_bytes
        self._max_entry_bytes = max_entry_bytes

    def get(self, key):
        return self._entries.get(key)

    def put(self, key, raw, digest):
        size = len(raw)
        if size > self._max_entry_bytes or self._bytes + size > self._max_bytes:
            return
        self._entries[key] = (raw, digest)
        self._bytes += size


def approval_version(data):
    if not isinstance(data, dict):
        raise ValueError("task approval must be a JSON object")
    if data.get("schema") == TASK_V2_SCHEMA:
        return 2
    if data.get("schema") == "research-session/review-task/v1":
        return 1
    raise ValueError("unknown task approval schema")


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp must be an ISO timestamp with timezone")
    value = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", value)
    parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp timezone is required")
    return parsed


def receipt_send_time(receipt):
    """Use the dispatch timestamp when present, with the legacy receipt-time fallback."""
    return timestamp(receipt["sent_at"] if "sent_at" in receipt else receipt["created_at"])


def validate_metadata(data, files=None):
    for key in ("timeline", "closures"):
        rows = data.get(key, [])
        if not isinstance(rows, list):
            raise ValueError("%s must be an array" % key)
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"] or row["id"] in seen:
                raise ValueError("%s requires unique nonempty IDs" % key)
            seen.add(row["id"])
            check_status(row)
            if not isinstance(row.get("evidence"), str) or not row["evidence"].strip():
                raise ValueError("%s requires evidence or an explicit missing-record explanation" % key)
            if key == "timeline":
                if not isinstance(row.get("event"), str) or not row["event"].strip():
                    raise ValueError("timeline.event is required")
                if row.get("timestamp") is not None:
                    timestamp(row["timestamp"])
                if row["verification_status"] == "absent" and row.get("timestamp") is not None:
                    raise ValueError("absent timeline records cannot invent a timestamp")
    disputes = data.get("disputes", [])
    if not isinstance(disputes, list):
        raise ValueError("disputes must be an array")
    seen = set()
    for row in disputes:
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k].strip()
                                            for k in ("id", "finding_id", "claim")) or row["id"] in seen:
            raise ValueError("disputes require unique id, finding_id and claim")
        seen.add(row["id"])
        check_reproduction(row.get("reproduction"), files)


def _source_excerpt(raw, start, end):
    raw.decode("utf-8")
    if start is None and end is None:
        return raw
    lines = raw.splitlines(keepends=True)
    if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines):
        raise ValueError("invalid source line range")
    return b"".join(lines[start - 1:end])


def source_bytes(path, start=None, end=None):
    raw = Path(path).read_bytes()
    return raw, _source_excerpt(raw, start, end)


def render_source(path, start=None, end=None):
    path = Path(path).resolve()
    raw, excerpt = source_bytes(path, start, end)
    return _render_source(path, raw, excerpt, start, end)


def _render_source(path, raw, excerpt, start=None, end=None):
    metadata = {"path": str(path), "sha256": sha(raw), "bytes": len(excerpt),
                "mode": "full" if start is None else "lines", "start_line": start, "end_line": end}
    runs = re.findall(rb"`+", excerpt)
    fence = "`" * max(3, 1 + max((len(v) for v in runs), default=0))
    language = {".py": "python", ".json": "json", ".md": "markdown"}.get(path.suffix, "text")
    return ("<!-- research-source " + json.dumps(metadata, ensure_ascii=True) + " -->\n" + fence + language + "\n"
            + excerpt.decode("utf-8") + "\n" + fence + "\n")


def result_counts(text):
    result = {}
    for count, kind in RESULT_PATTERN.findall(text):
        kind = "errors" if kind == "error" else kind
        if kind in result and result[kind] != int(count):
            raise ValueError("contradictory result counts on one summary line")
        result[kind] = int(count)
    return result


def pytest_summary(text):
    summaries = [result_counts(line) for line in text.splitlines()
                 if RESULT_PATTERN.search(line) and re.search(r"\bin \d+(?:\.\d+)?s\b", line)]
    return summaries[-1] if summaries else {}


def run_verification(output, command, inputs, cwd):
    """Execute only the explicit CLI argv; never run commands read from a pack."""
    output = Path(output).resolve()
    log_path = output.with_suffix(".log")
    if output.exists() or log_path.exists() or not inputs or not command:
        raise ValueError("verification needs new output/log paths, inputs and an explicit command")
    rows = [{"path": str(Path(p).resolve()), "sha256": sha256_file(p)} for p in inputs]
    started = datetime.datetime.now(datetime.timezone.utc)
    with log_path.open("xb") as log:
        run = subprocess.run(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=False)
    finished = datetime.datetime.now(datetime.timezone.utc)
    for row in rows:
        row["after_sha256"] = sha256_file(row["path"])
    value = {"schema": "research-session/verification/v1", "command": list(command), "cwd": str(Path(cwd).resolve()),
             "started_at": started.isoformat(), "finished_at": finished.isoformat(), "exit_code": run.returncode,
             "inputs": rows, "log": str(log_path),
             "artifacts": [{"path": str(log_path), "sha256": sha256_file(log_path)}],
             "pytest_summary": pytest_summary(log_path.read_text(encoding="utf-8", errors="replace"))}
    with output.open("x", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=True, indent=2)
        fh.write("\n")
    return value


def same_file_proof(left, right):
    """Compare two path/sha256 records by path identity, not by path spelling."""
    if not (isinstance(left, dict) and isinstance(right, dict)):
        return False
    paths = (left.get("path"), right.get("path"))
    if not all(isinstance(value, str) and value for value in paths):
        return False
    return identity(paths[0]) == identity(paths[1]) and left.get("sha256") == right.get("sha256")


def file_index(rows):
    """Index bound rows by path identity; an existing index is returned unchanged."""
    return rows if isinstance(rows, dict) else {identity(row["path"]): row for row in rows}


def bound_file(path, files, expected=None, *, cache=None):
    key = identity(path)
    row = files.get(key)
    if row is None:
        raise ValueError("evidence file is not bound in inputs: %s" % path)
    cached = cache.get(key) if cache is not None else None
    if cached is not None:
        raw, actual = cached
    else:
        raw = Path(path).read_bytes()
        actual = sha(raw)
        if cache is not None:
            cache.put(key, raw, actual)
    if actual != row["sha256"] or (expected is not None and actual != expected):
        raise ValueError("evidence SHA256 mismatch: %s" % path)
    return raw


def validate_verification(path, files, *, cache=None) -> dict:
    record, _ = verification_record(path, files, cache=cache)
    return {key: record[key] for key in ("path", "sha256", "command", "cwd", "exit_code", "started_at", "finished_at",
                                         "pytest_summary", "verification_status")}


def verification_record(path, files, *, cache=None):
    raw = bound_file(path, files, cache=cache)
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("schema") != "research-session/verification/v1":
        raise ValueError("invalid verification schema")
    if (not isinstance(value.get("command"), list) or not value["command"]
            or not all(isinstance(v, str) and v for v in value["command"])
            or not isinstance(value.get("cwd"), str) or not value["cwd"] or type(value.get("exit_code")) is not int):
        raise ValueError("verification requires command, cwd and integer exit_code")
    started, finished = timestamp(value.get("started_at")), timestamp(value.get("finished_at"))
    if finished < started or finished > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=1):
        raise ValueError("invalid verification time interval")
    # The serialized start time has microsecond precision, unlike file mtimes.
    since_epoch = started - datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
    started_us = (since_epoch.days * 86400 + since_epoch.seconds) * 1_000_000 + since_epoch.microseconds
    if not isinstance(value.get("inputs"), list) or not value["inputs"]:
        raise ValueError("verification.inputs cannot be empty")
    for row in value["inputs"]:
        if (not isinstance(row, dict) or not isinstance(row.get("sha256"), str)
                or row.get("after_sha256") != row["sha256"]):
            raise ValueError("verification inputs changed during the run")
        bound_file(row["path"], files, row["sha256"], cache=cache)
        if Path(row["path"]).stat().st_mtime_ns // 1000 > started_us:
            raise ValueError("verification is older than a current input modification")
    if not isinstance(value.get("artifacts"), list) or not value["artifacts"]:
        raise ValueError("verification.artifacts cannot be empty")
    log_path = identity(value["log"])
    log = None
    for row in value["artifacts"]:
        if not isinstance(row, dict) or not isinstance(row.get("sha256"), str):
            raise ValueError("verification artifacts require a SHA-256 digest")
        content = bound_file(row["path"], files, row["sha256"], cache=cache)
        if identity(row["path"]) == log_path:
            log = content
    if log is None:
        raise ValueError("verification log is not in artifacts")
    log = log.decode("utf-8", errors="replace")
    summary = pytest_summary(log)
    if value.get("pytest_summary", {}) != summary:
        raise ValueError("verification summary contradicts its log")
    if value["exit_code"] == 0 and (summary.get("failed", 0) or summary.get("errors", 0)):
        raise ValueError("successful exit contradicts failed tests in the log")
    return dict(value, path=str(path), sha256=sha(raw), pytest_summary=summary,
                verification_status="verified_local"), log


def lint_pack(raw, inputs, *, pack_path=None, expanded=None):
    if not raw.strip():
        raise ValueError("复核包为空")
    files = file_index(inputs["files"])
    cache = EvidenceCache()
    source_blocks, example_blocks, offset, narrative = 0, 0, 0, []
    # Parse fences by byte offsets: CRLF and missing final newline are evidence, not formatting.
    opening = re.compile(rb"(?m)^ {0,3}([`]{3,}|[~]{3,})[^\r\n]*\r?\n")
    while True:
        match = opening.search(raw, offset)
        if match is None:
            narrative.append(raw[offset:])
            break
        narrative.append(raw[offset:match.start()])
        # 只读标记行，保留原 splitlines 对 CR 的处理。
        marker_end = max(0, match.start() - 1)
        if raw[marker_end - 1:marker_end] == b"\r":
            marker_end -= 1
        marker_start = raw.rfind(b"\n", 0, marker_end) + 1
        marker = raw[marker_start:marker_end].rsplit(b"\r", 1)[-1]
        if marker.startswith(b"<!-- research-source ") and marker.endswith(b" -->"):
            metadata = json.loads(marker[len(b"<!-- research-source "):-4])
            original = bound_file(metadata["path"], files, metadata["sha256"], cache=cache)
            if metadata.get("mode") == "full":
                expected = original
            elif metadata.get("mode") == "lines":
                expected = _source_excerpt(original, metadata.get("start_line"), metadata.get("end_line"))
            else:
                raise ValueError("source block must declare mode full or lines")
            if type(metadata.get("bytes")) is not int or metadata["bytes"] != len(expected):
                raise ValueError("source block length mismatch")
            end = match.end() + len(expected)
            closing = b"\n" + match.group(1) + b"\n"
            if raw[match.end():end] != expected or raw[end:end + len(closing)] != closing:
                raise ValueError("source block does not match the bound file bytes")
            offset = end + len(closing)
            source_blocks += 1
        else:
            if marker != b"<!-- research-example -->":
                raise ValueError("unbound code block: render source, or label a non-evidence example research-example")
            close = re.compile(rb"(?m)^ {0,3}" + re.escape(match.group(1)) + rb"[ \t]*\r?(?:\n|$)").search(raw, match.end())
            if close is None:
                raise ValueError("unclosed example fence")
            offset = close.end()
            example_blocks += 1
    paths = inputs.get("verifications", [])
    if not isinstance(paths, list) or not all(isinstance(p, str) and p for p in paths):
        raise ValueError("verifications must be an array of bound record paths")
    verified = [validate_verification(path, files, cache=cache) for path in paths]
    lines = b"".join(narrative).decode("utf-8").splitlines()
    for line in lines:
        counts = result_counts(line)
        if counts and not any(all(v["pytest_summary"].get(k) == n for k, n in counts.items()) for v in verified):
            raise ValueError("unbound or contradictory pytest result claim; attach current verification.json")
    validate_metadata(inputs, inputs["files"])
    return {"valid": True, "source_blocks": source_blocks, "example_blocks": example_blocks,
            "verifications": verified, "coverage": "marked source bytes and declared verification only; not semantic completeness"}


def validate_pack_draft(raw: bytes) -> None:
    """Require a nonempty UTF-8 draft before publication."""
    if not raw.decode("utf-8").strip():
        raise ValueError("review package draft is empty")


def publish_pack(target: Path, raw: bytes) -> str | None:
    """Publish without replacement and return any temporary alias needing cleanup."""
    fd, pending = tempfile.mkstemp(prefix=".review-pack-", suffix=".pending", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        if os.name == "nt":
            # Windows rename fails if the destination already exists.
            os.rename(pending, target)
            pending = None
        else:
            os.link(pending, target)
    except BaseException:
        if pending is not None:
            try:
                os.unlink(pending)
            except OSError:
                pass
        raise
    if pending is not None:
        try:
            os.unlink(pending)
        except FileNotFoundError:
            pass
        except OSError:
            if not target.samefile(pending) or target.read_bytes() != raw:
                raise ValueError("published review package changed before temporary alias cleanup") from None
            return pending
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source")
    mode.add_argument("--verify")
    mode.add_argument("--prepare-pack", metavar="DRAFT")
    parser.add_argument("--lines", nargs=2, type=int)
    parser.add_argument("--output", help="new UTF-8 source-block file; avoids shell redirection changing bytes")
    parser.add_argument("--input", action="append", default=[])
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        if args.prepare_pack:
            if not args.output:
                raise ValueError("--prepare-pack requires a new --output path")
            raw = Path(args.prepare_pack).read_bytes()
            validate_pack_draft(raw)
            pending = publish_pack(Path(args.output).absolute(), raw)
            if pending:
                emit_json({"published": True, "cleanup_pending": pending}, ensure_ascii=True)
        elif args.source:
            text = render_source(args.source, *(args.lines or (None, None)))
            if args.output:
                with Path(args.output).open("xb") as fh:
                    fh.write(text.encode("utf-8"))
            else:
                sys.stdout.buffer.write(text.encode("utf-8"))
        else:
            command = args.command[1:] if args.command[:1] == ["--"] else args.command
            value = run_verification(args.verify, command, args.input, args.cwd)
            emit_json(value, ensure_ascii=True)
            return 0 if value["exit_code"] == 0 else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        emit_json({"error": str(exc), "gate_passed": False}, ensure_ascii=True, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
