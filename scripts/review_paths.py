"""Project identity, canonical paths and file/process snapshots."""
from __future__ import annotations
import datetime
import hashlib
import json
import math
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any


LEDGER_ENV = "RESEARCH_SESSION_LEDGER_DIR"
LEDGER_NAME = "ledger.jsonl"
PRUNE_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".idea", ".mypy_cache", ".ruff_cache",
}
TEST_PRUNE_DIRS = {".pytest_tmp", "pytest-regression"}


def test_artifact_dir(name: str) -> bool:
    folded = name.casefold()
    # pytest 的 --basetemp 常写成 .pytest_tmp_<场景>，只匹配精确名会漏掉整棵树，
    # 使测试夹具被登记成历史记录且永久阻塞发送。
    return (folded in TEST_PRUNE_DIRS or folded.startswith(".rs-")
            or folded.startswith(".pytest_tmp"))


def pruned_dir(name: str) -> bool:
    return name.casefold() in PRUNE_DIRS or test_artifact_dir(name)


class HistoryReconciliationError(ValueError):
    """A changed project identity, root or authority needs explicit migration."""


def guard_path(directory, review_id, point):
    key = hashlib.sha256(json.dumps([review_id, point], ensure_ascii=False).encode()).hexdigest()
    return os.path.join(directory, ".review-send-" + key + ".lock")


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _strip_long_prefix(path: str | os.PathLike[str]) -> str:
    value = os.fspath(path)
    if value.startswith("\\\\?\\UNC\\"):
        return "\\\\" + value[8:]
    if value.startswith("\\\\?\\"):
        return value[4:]
    return value


def _long_path(path: str | os.PathLike[str]) -> str:
    value = os.fspath(path)
    if os.name != "nt" or value.startswith("\\\\?\\"):
        return value
    absolute = os.path.abspath(value)
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute


def norm_path(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(_strip_long_prefix(path))))


def _publish_bytes(path, raw, prefix, suffix, *, long_paths=True):
    """Publish a flushed file without replacing an existing destination."""
    directory = _long_path(os.path.dirname(path)) if long_paths else Path(path).parent
    fd, pending = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        if long_paths:
            os.link(_long_path(pending), _long_path(path))
        else:
            os.link(pending, path)
    finally:
        os.unlink(pending)


def _publish_json_link(path, pending, value, *, ensure_ascii=True):
    """Publish a ledger control file using its caller-selected pending path."""
    try:
        with open(pending, "x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=ensure_ascii)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(pending, path)
    finally:
        if os.path.exists(pending):
            os.unlink(pending)


def default_ledger_home() -> str:
    return os.path.join(os.path.expanduser("~"), ".agents", "state", "research-review")


def ledger_path(home: str | None = None) -> str:
    root = home or os.environ.get(LEDGER_ENV) or default_ledger_home()
    return os.path.join(os.path.abspath(os.path.expanduser(root)), LEDGER_NAME)


def is_offline_fixture_path(path: str) -> bool:
    for value in (os.path.abspath(_strip_long_prefix(path)), norm_path(path)):
        if "project-999-fixture" in re.split(r"[/\\]", value.casefold()):
            return True
    return False


def verify_ledger_scope(home: str | None, project_root: str) -> None:
    if is_offline_fixture_path(project_root):
        expected = os.path.join(project_root, "runs", "run-001", "fixture-ledger", LEDGER_NAME)
        if home is None or norm_path(ledger_path(home)) != norm_path(expected):
            raise ValueError("offline fixture review requires its dedicated test ledger")
    elif is_offline_fixture_path(ledger_path(home)):
        raise ValueError("ordinary review cannot use an offline fixture ledger")


def is_project_dir(path: str) -> bool:
    if re.match(r"^project-\d+(?:-|$)", os.path.basename(path), re.IGNORECASE):
        return True
    if os.path.isfile(os.path.join(path, ".review-project.json")):
        return True
    return os.path.isfile(os.path.join(path, "AGENTS.md")) and os.path.isdir(os.path.join(path, "01-资料"))


def project_root_for_path(path: str) -> str | None:
    """Return the outermost enclosing research project, never a nested backup."""
    current = norm_path(path)
    if not os.path.isdir(current):
        current = os.path.dirname(current)
    found = None
    while True:
        if is_project_dir(current):
            found = current
        parent = os.path.dirname(current)
        if parent == current:
            return found
        current = parent


def project_identity(root: str) -> str:
    """Stable identity: category + project number; explicit marker wins."""
    marker = os.path.join(root, ".review-project.json")
    if os.path.isfile(marker):
        try:
            data = _read_json(marker)
        except (OSError, ValueError) as exc:
            raise ValueError("项目标识文件不可读: %s: %s" % (marker, exc))
        value = data.get("project_id") if isinstance(data, dict) else None
        if not isinstance(value, str) or not value.strip():
            raise ValueError("项目标识文件缺少 project_id: %s" % marker)
        return value.strip().casefold()
    category = os.path.basename(os.path.dirname(root)) or "root"
    base = os.path.basename(root)
    match = re.match(r"^(project-\d+)(?:-|$)", base, re.IGNORECASE)
    return ("%s/%s" % (category, match.group(1) if match else base)).casefold()


def canonical_reviews(root: str) -> str:
    marker = os.path.join(root, ".review-project.json")
    relative = os.path.join("01-资料", "reviews")
    if os.path.isfile(marker):
        relative = _read_json(marker).get("reviews_dir", relative)
    if (not isinstance(relative, str) or not relative.strip() or os.path.isabs(relative)
            or re.match(r"^[A-Za-z]:", relative)
            or any(part == ".." or pruned_dir(part) or part.casefold() == "project-999-fixture"
                   for part in re.split(r"[/\\]", relative))):
        raise ValueError("reviews_dir must be a project-relative, scanned authoritative directory")
    absolute = os.path.abspath(os.path.join(root, relative))
    current = absolute
    root_norm = norm_path(root)
    while norm_path(current) != root_norm:
        if os.path.lexists(current) and _is_link(current):
            raise ValueError("reviews_dir cannot contain a symlink or directory junction")
        parent = os.path.dirname(current)
        if parent == current:
            raise ValueError("reviews_dir escaped project root")
        current = parent
    resolved = norm_path(absolute)
    if resolved == root_norm or os.path.commonpath([root_norm, resolved]) != root_norm:
        raise ValueError("reviews_dir must be below the project root")
    return resolved


def _is_link(path):
    info = os.lstat(path)
    return os.path.islink(path) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _same_project_file(row: object, root: str) -> bool:
    if not isinstance(row, dict) or not isinstance(row.get("path"), str):
        return False
    candidate = project_root_for_path(row["path"])
    return candidate is not None and norm_path(candidate) == root


def validate_scope(pack_path: str, inputs: dict[str, Any]) -> dict[str, str]:
    """Require the project's single authoritative reviews directory."""
    root = project_root_for_path(pack_path)
    if root is None:
        raise ValueError("无法确定项目根目录；复核包须位于 project-<编号>-* 项目或含 AGENTS.md 与 01-资料 的项目内")
    canonical = canonical_reviews(root)
    try:
        common = os.path.commonpath([root, canonical])
    except ValueError:
        raise ValueError("权威 reviews 目录指向项目之外")
    if os.path.normcase(common) != os.path.normcase(root):
        raise ValueError("权威 reviews 目录指向项目之外")
    if norm_path(os.path.dirname(os.path.abspath(pack_path))) != canonical:
        raise ValueError("复核包须放在项目权威 01-资料/reviews 目录，不能从其他目录、备份或迁移副本送审")
    files = inputs.get("files") if isinstance(inputs, dict) else None
    if not isinstance(files, list) or not files:
        raise ValueError("输入清单缺少 files")
    if not any(_same_project_file(row, root) for row in files):
        raise ValueError("输入清单至少须包含同一项目的受控原件，不能仅依靠包位置确定项目")
    return {"project_root": root, "canonical": canonical, "project_id": project_identity(root)}


def _lexists_long(path: str) -> bool:
    candidate = path
    if os.name == "nt" and not candidate.startswith("\\\\?\\"):
        candidate = "\\\\?\\" + os.path.abspath(candidate)
    return os.path.lexists(candidate)


def _review_related_failure(path: str) -> bool:
    """A failed path only blocks coverage when it could hold review artifacts."""
    name = os.path.basename(path).casefold()
    if name == "reviews" or name.endswith(".review.json") or ".attempt-" in name or name.startswith(".review-send-"):
        return True
    return _lexists_long(os.path.join(path, "01-资料", "reviews")) or _lexists_long(os.path.join(path, "reviews"))


def _read_json(path: str) -> Any:
    with open(_long_path(path), encoding="utf-8") as fh:
        return json.load(fh)


def _read_json_snapshot(path: str) -> tuple[bytes, Any]:
    raw = Path(_long_path(path)).read_bytes()
    return raw, json.loads(raw.decode("utf-8"))


def _file_sha256(path: str) -> str:
    return hashlib.sha256(Path(_long_path(path)).read_bytes()).hexdigest()


def _ordinary_unlinked_file(path: str) -> bool:
    current = _long_path(os.path.abspath(path))
    info = os.lstat(current)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return False
    while True:
        if _is_link(current):
            return False
        parent = os.path.dirname(current)
        if parent == current:
            return True
        current = parent


def _linux_pid_started_at(pid: int) -> float | None:
    """Start time in epoch seconds from /proc; absence is provable, errors are not."""
    try:
        with open("/proc/%d/stat" % pid, encoding="ascii") as fh:
            text = fh.read()
    except FileNotFoundError:
        if os.path.exists("/proc/self/stat"):
            return None
        raise ValueError("cannot inspect owner process: /proc is unavailable")
    except OSError as exc:
        raise ValueError("cannot inspect owner process: %s" % exc) from exc
    # Field 2 (comm) may contain spaces and parentheses, so split after the last ')'.
    fields = text.rpartition(")")[2].split()
    if len(fields) < 20:
        raise ValueError("cannot read owner process creation time")
    try:
        ticks = int(fields[19])
        with open("/proc/stat", encoding="ascii") as fh:
            boot = next(int(line.split()[1]) for line in fh if line.startswith("btime "))
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except (StopIteration, OSError, ValueError) as exc:
        raise ValueError("cannot read owner process creation time") from exc


def _pid_started_at(pid: int) -> float | None:
    """None proves absence; access failures never mean that the owner exited."""
    if type(pid) is not int or pid <= 0:
        raise ValueError("invalid owner PID")
    if os.name != "nt":
        if sys.platform.startswith("linux"):
            return _linux_pid_started_at(pid)
        try:
            os.kill(pid, 0)
        except (ProcessLookupError, OverflowError):
            return None
        raise ValueError("live owner; creation-time verification unavailable on this platform")
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000 | 0x100000, False, pid)  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    if not handle:
        error = ctypes.get_last_error()
        if error == 87:  # ERROR_INVALID_PARAMETER: the PID no longer exists.
            return None
        raise ValueError("cannot inspect owner process: %s" % error)
    try:
        wait = kernel.WaitForSingleObject(handle, 0)
        if wait == 0:  # An exited process may still have open handles.
            return None
        if wait != 258:  # WAIT_TIMEOUT means the process is running.
            raise ValueError("cannot determine owner process state")
        created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(handle, created, exited, kernel_time, user_time):
            raise ValueError("cannot inspect owner creation time")
        return ((created.dwHighDateTime << 32) | created.dwLowDateTime) / 10000000 - 11644473600
    finally:
        kernel.CloseHandle(handle)


def _aware_time(value: str) -> datetime.datetime:
    if not isinstance(value, str):
        raise ValueError("recovery timestamps require a timezone")
    moment = datetime.datetime.fromisoformat(re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", value.replace("Z", "+00:00")))
    if moment.tzinfo is None:
        raise ValueError("recovery timestamps require a timezone")
    return moment


def _aware_epoch(value: str) -> float:
    return _aware_time(value).timestamp()


_TIMING_FIELDS = ("paused_at", "resumed_at", "blocked_seconds", "blocked_reason", "waiting_on")
_MAX_TIMING_BYTES = 16 * 1024


def _timing_value(key, value):
    if key == "blocked_seconds":
        if type(value) is int and value >= 0:
            return value
        return value if type(value) is float and math.isfinite(value) and value >= 0 else None
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        value.encode("utf-8")
        if key in ("paused_at", "resumed_at"):
            _aware_time(value)
    except ValueError:
        return None
    return value


def _host_timing(pack, binding):
    timing = dict.fromkeys(_TIMING_FIELDS)
    path = os.fspath(pack) + ".diagnostics"
    try:
        if not _ordinary_unlinked_file(path):
            return timing
        with Path(_long_path(path)).open("rb") as stream:
            raw = stream.read(_MAX_TIMING_BYTES + 1)
        if len(raw) > _MAX_TIMING_BYTES:
            return timing
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return timing
    if (isinstance(data, dict) and type(data.get("point")) is int
            and all(data.get(key) == binding[key] for key in ("review_id", "point", "pack_sha256"))):
        return {key: _timing_value(key, data.get(key)) for key in _TIMING_FIELDS}
    return timing


def _bound_file(path: str) -> dict[str, str]:
    if not os.path.isabs(path) or not _ordinary_unlinked_file(path):
        raise ValueError("recovery evidence must be an ordinary, unlinked absolute file: %s" % path)
    return {"path": path, "sha256": _file_sha256(path)}


def _bound_snapshot(path: str, sha256: str) -> bytes:
    if not os.path.isabs(path) or not _ordinary_unlinked_file(path):
        raise ValueError("recovery authorization and evidence must be ordinary, unlinked absolute files")
    raw = Path(_long_path(path)).read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError("recovery authorization or evidence changed")
    return raw
