"""Append-only ledger storage, writer leases and row encoding."""
from __future__ import annotations
import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from typing import Any
from review_evidence import _file_index
from review_paths import (
    HistoryReconciliationError, LEDGER_NAME, _aware_epoch, _file_sha256, _long_path, _ordinary_unlinked_file,
    _host_timing, _pid_started_at, _publish_json_link, _read_json, _read_json_snapshot, _strip_long_prefix, canonical_reviews,
    default_ledger_home, is_offline_fixture_path, ledger_path, norm_path, utc_now, verify_ledger_scope,
)
from review_receipt import identity


SCHEMA = "research-session/review-ledger/v1"
LOCK_WAIT_SECONDS = 5.0
KINDS = {"send_intent", "receipt", "attempt", "lock", "coverage", "unreadable", "resolution"}
OWN_SEND_GUARDS: dict[str, str] = {}
OWN_SEND_FILES: dict[str, tuple[str, int]] = {}
LEDGER_LEASES: dict[str, Any] = {}


def _authority_identity(home, scope):
    verify_ledger_scope(home, scope["project_root"])
    if is_offline_fixture_path(scope["project_root"]):
        return None, None
    authority_dir = os.path.join(default_ledger_home(), "authorities")
    key = hashlib.sha256(scope["project_id"].encode("utf-8")).hexdigest()
    return os.path.join(authority_dir, key + ".json"), {
        "project_id": scope["project_id"], "ledger": norm_path(ledger_path(home))}


def check_authoritative_ledger(home, scope):
    identity_path, expected = _authority_identity(home, scope)
    if identity_path is not None and os.path.exists(identity_path) and _read_json(identity_path) != expected:
        raise HistoryReconciliationError("project is bound to a different authoritative review ledger")


def bind_authoritative_ledger(home, scope):
    """Persist the selected history location across project copies on this user account."""
    identity_path, expected = _authority_identity(home, scope)
    if identity_path is None:
        return
    os.makedirs(os.path.dirname(identity_path), exist_ok=True)
    with _locked(identity_path):
        check_authoritative_ledger(home, scope)
        if os.path.exists(identity_path):
            return
        default_home = default_ledger_home()
        default_path = norm_path(os.path.join(default_home, LEDGER_NAME))
        if expected["ledger"] != default_path and any(row["project_id"] == scope["project_id"]
                                                     for row in read_entries(default_home)):
            raise HistoryReconciliationError("project already has history in the default review ledger")
        pending = identity_path + "." + uuid.uuid4().hex + ".pending"
        _publish_json_link(identity_path, pending, expected)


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
                raise ValueError("复核台账损坏（%s 第 %d 行）：%s" % (path, number, exc))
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


def _fingerprint(value: dict[str, Any]) -> str:
    keys = (
        "kind", "project_id", "project_root", "review_id", "point", "pack", "pack_sha256",
        "revision", "version_parent_sha256", "canonical",
        "receipt", "receipt_sha256", "round", "cycle", "decision",
        "intent_id", "attempt", "failure_kind", "lock", "complete", "review_complete",
        "failed_paths", "skipped_paths", "unreadable_paths", "link_exclusions", "resolves", "note", "path", "error", "scan_id", "occurrence_id", "scan_version", "resolution_type", "evidence_source", "evidence_sha256", "attestation", "attestation_sha256",
        "guard_id", "lock_sha256", "lock_mtime_ns", "lock_size", "attempt_sha256",
        "recovery_id", "prepared_id", "archive", "pack_archive",
        "request_type", "source_receipt_sha256", "task_approval_sha256", "task_ancestors", "task_version_branch",
        "correction_sha256", "task_id", "task_started_at", "replaces_unknown_intent",
        "prior_outcome", "recovery_request", "fault_sha256", "review_subject",
    )
    semantic = {key: value.get(key) for key in keys if key in value}
    raw = json.dumps(semantic, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _acquire(path: str, timeout: float = LOCK_WAIT_SECONDS) -> str:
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
                raise ValueError("复核台账正被另一个会话写入；核查后重试，不自动删除锁: %s" % lock)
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
        if not _ordinary_unlinked_file(lock):
            raise ValueError("ledger sentinel is not an ordinary unlinked file")
        try:
            owner = json.load(lease)
            started = _pid_started_at(owner["pid"])
            recorded = owner.get("owner_started_at")
            return (started is None or started > _aware_epoch(owner["created_at"]) + 0.001
                    or isinstance(recorded, (int, float)) and started > recorded + 0.001)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("cannot verify legacy ledger owner; preserve sentinel") from exc

    while True:
        handle = kernel.CreateFileW(_long_path(lock), 0xC0010000, 0, None, 1, 0x04000000, None)
        if handle != invalid:
            lease = os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY), "w+b")
            try:
                lease.write(json.dumps({"pid": os.getpid(), "created_at": utc_now(),
                                        "owner_started_at": _pid_started_at(os.getpid())}).encode("ascii"))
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
        # The first inspection permits legacy cleanup. Only a dead-owner candidate
        # is opened exclusively, then rechecked against that precise file instance.
        handle = kernel.CreateFileW(_long_path(lock), 0x80000000, 7, None, 3, 0, None)
        dead = False
        if handle != invalid:
            with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb") as prior:
                try:
                    dead = owner_exited(prior)
                except FileNotFoundError:
                    # Released and unlinked between open and inspection: retry the lease.
                    dead = False
        if dead:
            handle = kernel.CreateFileW(_long_path(lock), 0x80010000, 0, None, 3, 0, None)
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


def _release_ledger(lock: str) -> None:
    if os.name == "nt":
        lease = LEDGER_LEASES.pop(lock, None)
        if lease is None:
            raise ValueError("ledger lease is not owned by this process")
        lease.close()
    else:
        os.unlink(lock)


@contextmanager
def _locked(path, *, missing_ok=False):
    lock = _acquire(path)
    try:
        yield
    finally:
        try:
            _release_ledger(lock)
        except FileNotFoundError:
            if not missing_ok:
                raise


def _new_rows(existing, values):
    known = {row["entry_id"] for row in existing}
    for value in values:
        entry_id = _fingerprint(value)
        if entry_id not in known:
            known.add(entry_id)
            yield dict(value, entry_id=entry_id)


def _append_locked(home: str | None, path: str, values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return append_snapshot(path, read_entries(home), values)


def append_snapshot(path, existing, values):
    """Caller owns the write lease continuously from snapshot read through append."""
    added: list[dict[str, Any]] = []
    with open(path, "ab") as fh:
        for payload in _new_rows(existing, values):
            payload.setdefault("schema", SCHEMA)
            payload.setdefault("created_at", utc_now())
            line = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n"
            fh.write(line.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
            added.append(payload)
    return added


def _writable_ledger(home):
    path = ledger_path(home)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def append_entries(home: str | None, values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    path = _writable_ledger(home)
    with _locked(path, missing_ok=True):
        return _append_locked(home, path, values)


def subject_key(scope, binding):
    subject = binding.get("review_subject")
    if subject:
        return os.path.relpath(norm_path(subject), norm_path(scope["project_root"]))
    return None


def _base(kind: str, scope: dict[str, str], review_id: str | None = None,
          point: int | None = None, **extra: Any) -> dict[str, Any]:
    optional = dict(review_id=review_id, point=point, **extra)
    return {"kind": kind, "project_id": scope["project_id"], "project_root": scope["project_root"],
            **{key: item for key, item in optional.items() if item is not None}}


def send_intent(scope: dict[str, str], binding: dict[str, Any], pack: str, cycle: int, *,
                revision: int | None = None) -> dict[str, Any]:
    return _base("send_intent", scope, binding["review_id"], binding["point"], pack=os.path.abspath(pack),
                 pack_sha256=binding["pack_sha256"], cycle=cycle, intent_id=uuid.uuid4().hex,
                 review_subject=subject_key(scope, binding),
                 review_binding_sha256=review_binding_sha256(binding),
                 revision=revision,
                 version_parent_sha256=(binding.get("version") or {}).get("parent", {}).get("sha256"))


def _progress_rows(binding):
    rows = binding.get("remediation_progress", [])
    if not rows:
        return []
    files = _file_index(binding["files"])
    result = []
    for row in rows:
        kind = row.get("kind")
        result.append({
            "finding_id": row["finding_id"],
            "kind": kind if isinstance(kind, str) and kind.strip() else "unspecified",
            "assertion_present": "assertion" in row,
            "result_present": "result" in row,
            "source_path": os.path.realpath(row["path"]),
            "source_sha256": files.get(identity(row["path"]), {}).get("sha256"),
            "verification_path": os.path.realpath(row["verification"]),
            "verification_sha256": files.get(identity(row["verification"]), {}).get("sha256"),
        })
    return result


def _send_diagnostics(pack, binding, round_number):
    return {
        "round": round_number,
        "decision": None,
        "finding_count": None,
        "blocking_count": None,
        "closed_count": None,
        "new_finding_ids": None,
        "repeated_finding_ids": None,
        "progress_rows": _progress_rows(binding),
        **_host_timing(pack, binding),
    }


def review_binding_sha256(binding):
    if "review_checklist_count" not in binding:
        return None
    return hashlib.sha256(json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def receipt_entry(scope: dict[str, str], binding: dict[str, Any], path: str,
                  receipt: dict[str, Any], cycle: int) -> dict[str, Any]:
    raw, data = _read_json_snapshot(path)
    if data != receipt:
        raise ValueError("published receipt bytes differ from the receipt being registered")
    receipt_sha = hashlib.sha256(raw).hexdigest()
    return _base("receipt", scope, binding["review_id"], binding["point"],
                 pack=os.path.abspath(receipt["pack"]["path"]),
                 pack_sha256=binding["pack_sha256"], receipt=os.path.abspath(path),
                 receipt_sha256=receipt_sha,
                 round=receipt.get("round"), cycle=cycle,
                 review_subject=subject_key(scope, binding),
                 decision=(receipt.get("report") or {}).get("decision", "未完成"),
                 model=binding.get("model"), intent_id=receipt.get("intent_id"),
                 guard_id=receipt.get("guard_id"), classification="canonical_receipt",
                 **({"revision": receipt["revision"],
                     "version_parent_sha256": receipt["version_parent"]["sha256"]}
                    if receipt.get("schema") == "research-session/review/v2" else {}))


def attempt_entry(scope: dict[str, str], binding: dict[str, Any], path: str,
                  failure_kind: str, cycle: int) -> dict[str, Any]:
    raw, data = _read_json_snapshot(path)
    return _base("attempt", scope, binding["review_id"], binding["point"], pack_sha256=binding["pack_sha256"],
                 attempt=os.path.abspath(_strip_long_prefix(path)), attempt_sha256=hashlib.sha256(raw).hexdigest(),
                 intent_id=data.get("intent_id"), guard_id=data.get("guard_id"),
                 failure_kind=failure_kind, cycle=cycle, revision=data.get("revision"),
                 version_parent_sha256=(binding.get("version") or {}).get("parent", {}).get("sha256"))


def coverage_entry(scope: dict[str, str], failed_paths: list[dict[str, str]],
                   skipped_paths: list[dict[str, str]] | None = None,
                   unreadable_paths: list[dict[str, str]] | None = None,
                   link_exclusions: list[dict[str, str]] | None = None) -> dict[str, Any]:
    review_complete = not (failed_paths or skipped_paths or unreadable_paths)
    return _base("coverage", scope, canonical=scope.get("canonical") or canonical_reviews(scope["project_root"]),
                 scan_version=2, complete=review_complete, review_complete=review_complete,
                 failed_paths=failed_paths, skipped_paths=skipped_paths or [],
                 unreadable_paths=unreadable_paths or [], link_exclusions=link_exclusions or [])


def _owns_send_guard(lock_path: str, guard_id: str | None) -> bool:
    try:
        key = norm_path(lock_path)
        return (bool(guard_id) and OWN_SEND_GUARDS.get(key) == guard_id and
                OWN_SEND_FILES.get(key) == (_file_sha256(lock_path), os.stat(lock_path).st_mtime_ns))
    except OSError:
        return False
