"""Append-only ledger storage and writer leases."""
from __future__ import annotations

import json
import os
import time
from contextlib import ExitStack, contextmanager
from typing import Any

from research_session.core.fs import sha256_bytes

from .paths import (
    aware_epoch,
    ledger_path,
    long_path,
    norm_path,
    ordinary_unlinked_file,
    pid_started_at,
    read_json_snapshot,
    utc_now,
)
from .reader import comparable_receipt, legacy_receipt

SCHEMA = "research-session/review-ledger/v1"
LOCK_WAIT_SECONDS = 5.0
KINDS = {"send_intent", "receipt", "attempt", "lock", "coverage", "unreadable", "resolution"}
LEDGER_LEASES: dict[str, Any] = {}


def _require(entry: dict[str, Any], key: str, number: int) -> None:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("复核台账第 %d 行缺少 %s" % (number, key))


def read_entries(home: str | None = None) -> list[dict[str, Any]]:
    path = ledger_path(home)
    if not os.path.isfile(path):
        return []
    entries: list[dict[str, Any]] = []
    entry_ids: set[str] = set()
    with open(path, encoding="utf-8") as fh:
        for number, line in enumerate(fh, 1):
            text = line.strip()
            if not text:
                continue
            try:
                entry = json.loads(text)
            except ValueError as exc:
                raise ValueError("复核台账损坏（%s 第 %d 行）：%s" % (path, number, exc)) from exc
            if not isinstance(entry, dict) or entry.get("schema") != SCHEMA:
                raise ValueError("复核台账第 %d 行 schema 无效" % number)
            for key in ("entry_id", "kind", "created_at", "project_id", "project_root"):
                _require(entry, key, number)
            if entry["kind"] not in KINDS:
                raise ValueError("复核台账第 %d 行 kind 无效: %s" % (number, entry["kind"]))
            if entry["entry_id"] in entry_ids:
                raise ValueError("复核台账第 %d 行 entry_id 重复" % number)
            entry_ids.add(entry["entry_id"])
            entries.append(entry)
    return entries


def row_fingerprint(value: dict[str, Any]) -> str:
    keys = (
        "kind", "project_id", "project_root", "review_id", "point", "pack", "pack_sha256",
        "revision", "version_parent_sha256", "canonical",
        "receipt", "receipt_sha256", "round", "cycle", "decision", "review_counted",
        "intent_id", "attempt", "failure_kind", "lock", "complete", "review_complete",
        "failed_paths", "skipped_paths", "unreadable_paths", "link_exclusions", "resolves", "note",
        "path", "error", "scan_id", "occurrence_id", "scan_version", "resolution_type",
        "evidence_source", "evidence_sha256", "attestation", "attestation_sha256",
        "guard_id", "lock_sha256", "lock_mtime_ns", "lock_size", "attempt_sha256",
        "recovery_id", "prepared_id", "archive", "pack_archive",
        "request_type", "source_receipt_sha256", "task_approval_sha256", "task_ancestors",
        "task_version_branch", "correction_sha256", "task_id", "task_started_at",
        "replaces_unknown_intent", "replaces_intent", "prior_outcome", "recovery_request",
        "fault_sha256", "review_subject",
    )
    semantic = {key: value.get(key) for key in keys if key in value}
    raw = json.dumps(semantic, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(raw.encode("utf-8"))[:32]


def acquire_ledger(path: str, timeout: float = LOCK_WAIT_SECONDS) -> str:
    lock = path + ".lock"
    deadline = time.monotonic() + timeout
    if os.name == "nt":
        return _acquire_windows_ledger(lock, deadline)
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, json.dumps({"pid": os.getpid(), "created_at": utc_now()}).encode("ascii"))
            finally:
                os.close(fd)
            return lock
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise ValueError("复核台账正被另一个会话写入；核查后重试，不自动删除锁: %s" % lock) from None
            time.sleep(0.05)


def _acquire_windows_ledger(lock: str, deadline: float) -> str:
    """Hold an exclusive kernel file lease; only a verified legacy owner is reclaimed."""
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.SetFileInformationByHandle.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    invalid = ctypes.c_void_p(-1).value

    def owner_exited(lease: Any) -> bool:
        if not ordinary_unlinked_file(lock):
            raise ValueError("ledger sentinel is not an ordinary unlinked file")
        try:
            owner = json.load(lease)
            started = pid_started_at(owner["pid"])
            recorded = owner.get("owner_started_at")
            return (started is None or started > aware_epoch(owner["created_at"]) + 0.001
                    or isinstance(recorded, int | float) and started > recorded + 0.001)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("cannot verify legacy ledger owner; preserve sentinel") from exc

    while True:
        handle = kernel.CreateFileW(long_path(lock), 0xC0010000, 0, None, 1, 0x04000000, None)
        if handle != invalid:
            lease = os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY), "w+b")
            try:
                lease.write(json.dumps({"pid": os.getpid(), "created_at": utc_now(),
                                        "owner_started_at": pid_started_at(os.getpid())}).encode("ascii"))
                lease.flush()
                os.fsync(lease.fileno())
                LEDGER_LEASES[lock] = lease
                return lock
            except BaseException:
                lease.close()
                raise
        error = ctypes.get_last_error()
        if error not in (5, 32, 80, 183):
            raise OSError(error, "cannot acquire ledger lease", lock)
        handle = kernel.CreateFileW(long_path(lock), 0x80000000, 7, None, 3, 0, None)
        dead = False
        if handle != invalid:
            with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb") as prior:
                try:
                    dead = owner_exited(prior)
                except FileNotFoundError:
                    dead = False
        if dead:
            handle = kernel.CreateFileW(long_path(lock), 0x80010000, 0, None, 3, 0, None)
            if handle != invalid:
                with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb") as prior:
                    try:
                        confirmed = owner_exited(prior)
                    except FileNotFoundError:
                        continue
                    if not confirmed:
                        raise ValueError("legacy ledger owner changed; preserve sentinel")
                    disposition = wintypes.BOOL(True)
                    if not kernel.SetFileInformationByHandle(handle, 4, ctypes.byref(disposition),
                                                            ctypes.sizeof(disposition)):
                        raise OSError(ctypes.get_last_error(), "cannot retire verified ledger sentinel")
                    continue
        if time.monotonic() >= deadline:
            raise ValueError("ledger lease is active or inaccessible; preserve sentinel: %s" % lock)
        time.sleep(0.05)


def release_ledger(lock: str) -> None:
    if os.name == "nt":
        lease = LEDGER_LEASES.pop(lock, None)
        if lease is None:
            raise ValueError("ledger lease is not owned by this process")
        lease.close()
    else:
        os.unlink(lock)


@contextmanager
def ledger_lock(path, *, missing_ok=False):
    lock = acquire_ledger(path)
    try:
        yield
    finally:
        try:
            release_ledger(lock)
        except FileNotFoundError:
            if not missing_ok:
                raise


@contextmanager
def review_lock(home, scope, review_id, point, pack):
    """Protect the review point and its package through local closeout."""
    key = json.dumps([scope["project_id"], review_id, point], ensure_ascii=True)
    project_lock = norm_path(writable_ledger(home)) + ".review-" + sha256_bytes(key.encode("ascii"))
    pack_key = sha256_bytes(norm_path(pack).encode("utf-8"))
    pack_lock = os.path.join(os.path.dirname(norm_path(pack)), ".review-send-" + pack_key)
    with ExitStack() as locks:
        locks.enter_context(_exclusive_review_lock(project_lock))
        locks.enter_context(_exclusive_review_lock(pack_lock))
        yield


@contextmanager
def _exclusive_review_lock(path):
    if os.name == "nt":
        lock = acquire_ledger(path, timeout=0)
        try:
            yield
        finally:
            release_ledger(lock)
    else:
        import fcntl

        # Keep the inode so a concurrent opener always contends on the same lock.
        with open(path + ".lock", "ab") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("该复核点正在由另一会话处理") from exc
            yield


def new_rows(existing, values):
    known = {row["entry_id"] for row in existing}
    for value in values:
        entry_id = row_fingerprint(value)
        if entry_id not in known:
            known.add(entry_id)
            yield dict(value, entry_id=entry_id)


def append_locked(home: str | None, path: str, values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return append_snapshot(path, read_entries(home), values)


def append_snapshot(path, existing, values):
    """Caller owns the write lease continuously from snapshot read through append."""
    added: list[dict[str, Any]] = []
    with open(path, "ab") as fh:
        for payload in new_rows(existing, values):
            payload.setdefault("schema", SCHEMA)
            payload.setdefault("created_at", utc_now())
            line = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n"
            fh.write(line.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
            added.append(payload)
    return added


def writable_ledger(home):
    path = ledger_path(home)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def append_entries(home: str | None, values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    path = writable_ledger(home)
    with ledger_lock(path, missing_ok=True):
        return append_locked(home, path, values)


def subject_key(scope, binding):
    subject = binding.get("review_subject")
    if subject:
        return os.path.relpath(norm_path(subject), norm_path(scope["project_root"]))
    return None


def ledger_row(kind: str, scope: dict[str, str], review_id: str | None = None,
               point: int | None = None, **extra: Any) -> dict[str, Any]:
    optional = dict(review_id=review_id, point=point, **extra)
    return {"kind": kind, "project_id": scope["project_id"], "project_root": scope["project_root"],
            **{key: item for key, item in optional.items() if item is not None}}


def send_diagnostics(pack, binding, round_number):
    from .paths import host_timing
    return {"round": round_number, "decision": None, "finding_count": None,
            "blocking_count": None, "closed_count": None, "new_finding_ids": None,
            "repeated_finding_ids": None, **host_timing(pack, binding)}


def receipt_entry(scope: dict[str, str], binding: dict[str, Any], path: str,
                  receipt: dict[str, Any], cycle: int) -> dict[str, Any]:
    raw, data = read_json_snapshot(path)
    receipt = legacy_receipt(receipt)
    if comparable_receipt(data) != comparable_receipt(receipt):
        raise ValueError("published receipt bytes differ from the receipt being registered")
    return ledger_row("receipt", scope, binding["review_id"], binding["point"],
                      pack=os.path.abspath(receipt["pack"]["path"]),
                      pack_sha256=binding["pack_sha256"], receipt=os.path.abspath(path),
                      receipt_sha256=sha256_bytes(raw), round=receipt.get("round"), cycle=cycle,
                      review_subject=subject_key(scope, binding),
                      decision=(receipt.get("report") or {}).get("decision", "未完成"),
                      review_counted=receipt.get("review_counted", receipt.get("report") is not None),
                      intent_id=receipt.get("intent_id"),
                      classification="canonical_receipt",
                      **({"revision": receipt["revision"],
                          "version_parent_sha256": receipt["version_parent"]["sha256"]}
                         if receipt.get("schema") == "research-session/review/v2" else {}))
