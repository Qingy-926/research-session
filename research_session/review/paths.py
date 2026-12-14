"""Project identity, canonical paths and file/process snapshots."""
from __future__ import annotations

import datetime
import json
import math
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any

from research_session import domains
from research_session.core.fs import long_path
from research_session.core.fs import sha256_file as sha256_file
from research_session.core.jsonio import read_json
from research_session.core.jsonio import read_json_snapshot as read_json_snapshot

LEDGER_ENV = "RESEARCH_SESSION_LEDGER_DIR"
LEDGER_NAME = "ledger.jsonl"
PROFILE_NAME = ".research-session.json"
PROFILE_SCHEMA = "research-session/project/v1"
DEFAULT_REVIEWS_DIR = os.path.join(".research-session", "reviews")
PRUNE_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".idea", ".mypy_cache", ".ruff_cache",
}
TEST_PRUNE_DIRS = {".pytest_tmp", "pytest-regression"}
OFFLINE_FIXTURE_DIR = "project-999-fixture"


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


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def strip_long_prefix(path: str | os.PathLike[str]) -> str:
    value = os.fspath(path)
    if value.startswith("\\\\?\\UNC\\"):
        return "\\\\" + value[8:]
    if value.startswith("\\\\?\\"):
        return value[4:]
    return value


def norm_path(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(strip_long_prefix(path))))


def publish_json_link(path, pending, value, *, ensure_ascii=True):
    """Publish a ledger control file using its caller-selected pending path."""
    stream = open(pending, "x", encoding="utf-8")
    try:
        with stream:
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
    for value in (os.path.abspath(strip_long_prefix(path)), norm_path(path)):
        if OFFLINE_FIXTURE_DIR in re.split(r"[/\\]", value.casefold()):
            return True
    return False


def project_profile(root: str) -> dict[str, Any] | None:
    """Read the optional project profile; explicit paths win over legacy layout."""
    path = os.path.join(root, PROFILE_NAME)
    if not os.path.isfile(path):
        return None
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        raise ValueError("项目 profile 不可读: %s: %s" % (path, exc)) from exc
    if not isinstance(data, dict):
        raise ValueError("项目 profile 必须是 JSON 对象: %s" % path)
    schema = data.get("schema", PROFILE_SCHEMA)
    if schema != PROFILE_SCHEMA:
        raise ValueError("项目 profile schema 不受支持: %s" % schema)
    project_id = data.get("project_id")
    if not isinstance(project_id, str) or not project_id.strip():
        raise ValueError("项目 profile 缺少 project_id: %s" % path)
    reviews_dir = data.get("reviews_dir", DEFAULT_REVIEWS_DIR)
    if not isinstance(reviews_dir, str) or not reviews_dir.strip():
        raise ValueError("项目 profile 的 reviews_dir 必须是非空相对路径: %s" % path)
    domain = data.get("domain")
    if domain is not None and (not isinstance(domain, str)
                               or re.fullmatch(r"[a-z0-9][a-z0-9-]*", domain) is None):
        raise ValueError("项目 profile 的 domain 无效: %s" % path)
    domains.project_directory(Path(root), data)
    return {
        "path": path,
        "schema": schema,
        "project_id": project_id.strip().casefold(),
        "reviews_dir": reviews_dir,
        "domain": domain,
        "domains_dir": data.get("domains_dir", domains.DEFAULT_PROJECT_DOMAINS),
        "archive_dir": data.get("archive_dir"),
        "validation_dir": data.get("validation_dir"),
    }


def is_project_dir(path: str) -> bool:
    if os.path.isfile(os.path.join(path, PROFILE_NAME)):
        return True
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


def review_marker(root: str) -> dict[str, Any] | None:
    """Read the legacy project marker once and reject a malformed shape here."""
    path = os.path.join(root, ".review-project.json")
    if not os.path.isfile(path):
        return None
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        raise ValueError("项目标识文件不可读: %s: %s" % (path, exc)) from exc
    if not isinstance(data, dict):
        raise ValueError("项目标识文件必须是 JSON 对象: %s" % path)
    return data


def project_identity(root: str) -> str:
    """Stable identity: explicit profile, then legacy marker, then directory name."""
    profile = project_profile(root)
    if profile is not None:
        return profile["project_id"]
    marker = review_marker(root)
    if marker is not None:
        value = marker.get("project_id")
        if not isinstance(value, str) or not value.strip():
            raise ValueError("项目标识文件缺少 project_id: %s" % os.path.join(root, ".review-project.json"))
        return value.strip().casefold()
    category = os.path.basename(os.path.dirname(root)) or "root"
    base = os.path.basename(root)
    match = re.match(r"^(project-\d+)(?:-|$)", base, re.IGNORECASE)
    return ("%s/%s" % (category, match.group(1) if match else base)).casefold()


def canonical_reviews(root: str) -> str:
    profile = project_profile(root)
    marker = None if profile is not None else review_marker(root)
    if profile is not None:
        relative = profile["reviews_dir"]
    else:
        relative = os.path.join("01-资料", "reviews")
        if marker is not None:
            relative = marker.get("reviews_dir", relative)
    if (not isinstance(relative, str) or not relative.strip() or os.path.isabs(relative)
            or re.match(r"^[A-Za-z]:", relative)
            or any(part == ".." or pruned_dir(part) or part.casefold() == OFFLINE_FIXTURE_DIR
                   for part in re.split(r"[/\\]", relative))):
        raise ValueError("reviews_dir must be a project-relative, scanned authoritative directory")
    absolute = os.path.abspath(os.path.join(root, relative))
    current = absolute
    root_norm = norm_path(root)
    while norm_path(current) != root_norm:
        if os.path.lexists(current) and is_link(current):
            raise ValueError("reviews_dir cannot contain a symlink or directory junction")
        parent = os.path.dirname(current)
        if parent == current:
            raise ValueError("reviews_dir escaped project root")
        current = parent
    resolved = norm_path(absolute)
    if resolved == root_norm or os.path.commonpath([root_norm, resolved]) != root_norm:
        raise ValueError("reviews_dir must be below the project root")
    return resolved


def is_link(path):
    info = os.lstat(path)
    return os.path.islink(path) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def same_project_file(row: object, root: str) -> bool:
    if not isinstance(row, dict) or not isinstance(row.get("path"), str):
        return False
    candidate = project_root_for_path(row["path"])
    return candidate is not None and norm_path(candidate) == root


def validate_scope(pack_path: str, inputs: dict[str, Any]) -> dict[str, str]:
    """Require the project's single authoritative reviews directory."""
    root = project_root_for_path(pack_path)
    if root is None:
        raise ValueError("无法确定项目根目录；复核包须位于含 .research-session.json 的项目、"
                         "project-<编号>-* 项目，或含 AGENTS.md 与 01-资料 的项目内")
    canonical = canonical_reviews(root)
    try:
        common = os.path.commonpath([root, canonical])
    except ValueError:
        raise ValueError("权威 reviews 目录指向项目之外") from None
    if os.path.normcase(common) != os.path.normcase(root):
        raise ValueError("权威 reviews 目录指向项目之外")
    if norm_path(os.path.dirname(os.path.abspath(pack_path))) != canonical:
        raise ValueError("复核包须放在项目 profile 指定的 reviews 目录"
                         "（旧布局为 01-资料/reviews），不能从其他目录、备份或迁移副本送审")
    files = inputs.get("files") if isinstance(inputs, dict) else None
    if not isinstance(files, list) or not files:
        raise ValueError("输入清单缺少 files")
    if not any(same_project_file(row, root) for row in files):
        raise ValueError("输入清单至少须包含同一项目的受控原件，不能仅依靠包位置确定项目")
    return {"project_root": root, "canonical": canonical, "project_id": project_identity(root)}


def ordinary_unlinked_file(path: str) -> bool:
    current = long_path(os.path.abspath(path))
    info = os.lstat(current)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return False
    while True:
        if is_link(current):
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
        raise ValueError("cannot inspect owner process: /proc is unavailable") from None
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


def pid_started_at(pid: object) -> float | None:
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


def aware_time(value: str) -> datetime.datetime:
    if not isinstance(value, str):
        raise ValueError("recovery timestamps require a timezone")
    moment = datetime.datetime.fromisoformat(re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", value.replace("Z", "+00:00")))
    if moment.tzinfo is None:
        raise ValueError("recovery timestamps require a timezone")
    return moment


def aware_epoch(value: str) -> float:
    return aware_time(value).timestamp()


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
            aware_time(value)
    except ValueError:
        return None
    return value


def host_timing(pack, binding) -> dict[str, Any]:
    timing: dict[str, Any] = dict.fromkeys(_TIMING_FIELDS)
    path = os.fspath(pack) + ".diagnostics"
    try:
        if not ordinary_unlinked_file(path):
            return timing
        with Path(long_path(path)).open("rb") as stream:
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
