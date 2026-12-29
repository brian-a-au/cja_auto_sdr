"""Lock backend implementations.

Design principles:
- Ownership is defined by backend lock state (OS lock or lease ownership).
- Metadata is informational and must not be treated as lock truth.
- Metadata writes are best-effort observability and should never make
  a held lock appear free.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import math
import os
import socket
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol

from cja_auto_sdr.core.error_policies import RECOVERABLE_LOCK_METADATA_PARSE_EXCEPTIONS
from cja_auto_sdr.core.exceptions import error_text
from cja_auto_sdr.core.json_io import JsonObject, dumps_json, load_json

_logger = logging.getLogger(__name__)

if sys.platform == "win32":
    fcntl = None
else:
    try:
        import fcntl
    except ImportError:  # pragma: no cover - exercised on non-POSIX only
        fcntl = None  # type: ignore[assignment]  # the module or None

_FLOCK_UNSUPPORTED_ERRNOS = {
    err_no
    for err_no in (
        getattr(errno, "ENOTSUP", None),
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "ENOSYS", None),
    )
    if err_no is not None
}

_MISSING_METADATA_RECLAIM_MAX_AGE_SECONDS = 5.0


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def _write_all(fd: int, payload: bytes) -> None:
    """Write complete payload to fd, handling short writes."""
    total_written = 0
    while total_written < len(payload):
        written = os.write(fd, payload[total_written:])
        if written <= 0:
            raise OSError("short write while persisting lock metadata")
        total_written += written


def _metadata_path(lock_path: Path) -> Path:
    return lock_path.with_name(f"{lock_path.name}.info")


def _write_info_path(path: Path, info: LockInfo) -> None:
    """Atomically persist metadata to a sidecar file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(str(tmp_path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    try:
        payload = (dumps_json(info.to_dict(), sort_keys=True) + "\n").encode("utf-8")
        _write_all(fd, payload)
        os.fsync(fd)
    except (OSError, TypeError, ValueError):
        with contextlib.suppress(OSError):
            os.close(fd)
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise
    else:
        with contextlib.suppress(OSError):
            os.close(fd)
        try:
            os.replace(tmp_path, path)  # noqa: TID251 - only the lock metadata, with its own cleanup below
        except OSError:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise


def _read_info_path(path: Path) -> LockInfo | None:
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = load_json(f)
    except (OSError, ValueError, RecursionError):
        # ValueError covers invalid JSON, invalid UTF-8 and numbers with too many digits.
        return None
    if not isinstance(data, dict):
        return None
    return LockInfo.from_dict(data)


def _path_looks_like_json(path: Path) -> bool:
    """Best-effort hint for legacy metadata files."""
    try:
        with open(path, "rb") as f:
            chunk = f.read(64).lstrip()
    except OSError:
        return False
    if not chunk:
        return False
    return chunk[:1] in (b"{", b"[")


def _is_path_stale_by_mtime(path: Path, stale_threshold_seconds: int) -> bool:
    try:
        age_seconds = time.time() - path.stat().st_mtime  # noqa: TID251 - compared with a file time
    except OSError:
        return False
    return age_seconds > max(1, stale_threshold_seconds)


def _is_missing_metadata_stale(lock_path: Path, stale_threshold_seconds: int) -> bool:
    """Treat metadata-missing states as stale only after a bounded grace window."""
    try:
        age_seconds = time.time() - lock_path.stat().st_mtime  # noqa: TID251 - compared with a file time
    except OSError:
        return False
    reclaim_after_seconds = min(
        float(max(1, stale_threshold_seconds)),
        _MISSING_METADATA_RECLAIM_MAX_AGE_SECONDS,
    )
    return age_seconds >= reclaim_after_seconds


class AcquireStatus(StrEnum):
    """Explicit lock acquisition outcomes used by backend internals."""

    ACQUIRED = "acquired"
    CONTENDED = "contended"
    BACKEND_UNAVAILABLE = "backend_unavailable"
    METADATA_ERROR = "metadata_error"


@dataclass
class AcquireResult:
    status: AcquireStatus
    handle: LockHandle | None = None
    error: OSError | None = None


@dataclass
class _ReadInfoOutcome:
    info: LockInfo | None
    state: Literal["valid", "missing", "unreadable"]
    source_path: Path | None = None


class LockTakenOverError(OSError):
    """Another run took the lock between two steps of this run. No file call failed."""


class LockBackendUnavailableError(OSError):
    """Raised when a backend exists but is unusable for the target lock path."""


@dataclass
class LockInfo:
    """Serializable lock metadata for diagnostics."""

    lock_id: str
    pid: int
    host: str
    owner: str
    started_at: str
    updated_at: str
    backend: str
    version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def _parse_best_effort(
        cls,
        parser: Callable[[JsonObject], LockInfo | None],
        data: JsonObject,
        *,
        parser_name: str,
    ) -> LockInfo | None:
        try:
            return parser(data)
        except RECOVERABLE_LOCK_METADATA_PARSE_EXCEPTIONS as e:
            _logger.debug("%s lock info parse failed: %s", parser_name, error_text(e))
            return None

    @classmethod
    def from_dict(cls, data: JsonObject) -> LockInfo | None:
        modern = cls._parse_best_effort(cls._from_modern_dict, data, parser_name="Modern")
        if modern is not None:
            return modern
        return cls._parse_best_effort(cls._from_legacy_dict, data, parser_name="Legacy")

    @classmethod
    def _from_modern_dict(cls, data: JsonObject) -> LockInfo | None:
        try:
            pid = cls._coerce_pid(data["pid"])
            if pid is None:
                return None
            version = data.get("version", 1)
            if not isinstance(version, (int, float, str)):
                return None
            return cls(
                lock_id=str(data["lock_id"]),
                pid=pid,
                host=str(data["host"]),
                owner=str(data.get("owner") or ""),
                started_at=str(data["started_at"]),
                updated_at=str(data.get("updated_at", data["started_at"])),
                backend=str(data.get("backend", "")),
                version=int(version),
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

    @classmethod
    def _from_legacy_dict(cls, data: JsonObject) -> LockInfo | None:
        # Legacy format: {"pid": int, "timestamp": float, "started_at": str}
        # Keep compatibility for stale-lock recovery after upgrades.
        if "pid" not in data:
            return None

        pid = cls._coerce_pid(data["pid"])
        if pid is None:
            return None

        started_at = cls._coerce_legacy_time(data.get("started_at"), data.get("timestamp"))
        updated_at = cls._coerce_legacy_time(data.get("updated_at"), data.get("timestamp")) or started_at
        host = str(data.get("host") or socket.gethostname())
        backend = str(data.get("backend") or "legacy")
        lock_id = str(data.get("lock_id") or f"legacy-{pid}-{uuid.uuid4().hex}")
        version = cls._coerce_legacy_int(data.get("version"), default=0)

        return cls(
            lock_id=lock_id,
            pid=pid,
            host=host,
            owner=str(data.get("owner") or ""),
            started_at=started_at,
            updated_at=updated_at,
            backend=backend,
            version=version,
        )

    @staticmethod
    def _coerce_legacy_time(primary: object, fallback_epoch: object) -> str:
        if isinstance(primary, str) and primary:
            return primary
        for candidate in (primary, fallback_epoch):
            epoch = LockInfo._coerce_legacy_epoch(candidate)
            if epoch is None:
                continue
            try:
                return datetime.fromtimestamp(epoch, UTC).isoformat()
            except (OverflowError, OSError, ValueError):  # noqa: S112 - try the next time source
                continue
        return _utcnow_iso()

    @staticmethod
    def _coerce_legacy_epoch(value: object) -> float | None:
        if isinstance(value, bool):
            return None
        if not isinstance(value, (int, float)):
            return None
        try:
            epoch = float(value)
        except (TypeError, ValueError, OverflowError):  # pragma: no cover - value is already int|float
            return None
        if not math.isfinite(epoch):
            return None
        return epoch

    @staticmethod
    def _coerce_legacy_int(value: object, *, default: int) -> int:
        try:
            if value in (None, ""):
                return default
            return int(value) if isinstance(value, (int, float, str)) else default
        except (TypeError, ValueError, OverflowError):
            return default

    @staticmethod
    def _coerce_pid(value: object) -> int | None:
        # int() turns True and 1.5 into PID 1, which is always alive.
        if isinstance(value, (bool, float)):
            return None
        try:
            return int(value) if isinstance(value, (int, str)) else None
        except (TypeError, ValueError, OverflowError):
            return None


def _parse_iso(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


_IS_WINDOWS = os.name == "nt"
_WINDOWS_MAX_PID = 0xFFFFFFFF


def _is_windows_process_running(pid: int) -> bool:
    """Check whether ``pid`` is alive on Windows without signalling it.

    ``os.kill(pid, 0)`` is not a probe on Windows: signal 0 is ``CTRL_C_EVENT``,
    so it would send Ctrl+C to that process group. Query the process instead.
    """
    import ctypes  # Windows-only path; keep off the import-time path
    from ctypes import wintypes

    if pid > _WINDOWS_MAX_PID:
        return False

    process_query_limited_information = 0x1000
    still_active = 259
    error_access_denied = 5

    # unused-ignore: these two names exist only when mypy runs with --platform win32.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined, unused-ignore]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        # Access denied means the process exists but belongs to another user.
        last_error: int = ctypes.get_last_error()  # type: ignore[attr-defined, unused-ignore]
        return last_error == error_access_denied
    try:
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            # Unknown state: report alive so a live lock is never taken over.
            return True
        return exit_code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def is_process_running(pid: int) -> bool:
    # Metadata can be malformed; never probe process groups/special values.
    if isinstance(pid, bool):
        return False
    try:
        normalized_pid = int(pid)
    except (TypeError, ValueError, OverflowError):
        return False
    if normalized_pid <= 0:
        return False

    if _IS_WINDOWS:
        return _is_windows_process_running(normalized_pid)

    try:
        os.kill(normalized_pid, 0)  # noqa: TID251 - this is the helper, and Windows returned above
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OverflowError:
        return False
    except OSError as e:
        return e.errno == errno.EPERM


_is_process_running = is_process_running  # The old name, which tests import.


def _is_fcntl_lock_active(lock_path: Path) -> bool | None:
    """Return True if a flock holder is active, False if not, None if unknown."""
    if fcntl is None:
        return None
    try:
        probe_fd = os.open(str(lock_path), os.O_RDWR)
    except FileNotFoundError:
        return False
    except OSError:
        return None

    try:
        assert fcntl is not None  # For type checkers.
        fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError as e:
        if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):  # pragma: no cover - Python maps EAGAIN to BlockingIOError
            return True
        return None
    else:
        with contextlib.suppress(OSError):
            assert fcntl is not None
            fcntl.flock(probe_fd, fcntl.LOCK_UN)
        return False
    finally:
        with contextlib.suppress(OSError):
            os.close(probe_fd)


# Lock IDs of lease locks acquired (and not yet released) by this process. A
# same-host lease lock carrying our own PID but an unknown lock ID was left by a
# previous process that happened to have the same PID (for example after a
# container restart), so it can never be live.
_HELD_LEASE_LOCK_IDS: set[str] = set()
_HELD_LEASE_LOCK_IDS_GUARD = threading.Lock()


def _is_lease_lock_id_held(lock_id: str) -> bool:
    with _HELD_LEASE_LOCK_IDS_GUARD:
        return lock_id in _HELD_LEASE_LOCK_IDS


def _is_lock_info_stale(info: LockInfo, stale_threshold_seconds: int, *, lock_path: Path | None = None) -> bool:
    if info.backend == "fcntl":
        if lock_path is None:
            # Without lock path we cannot probe flock state. Fall back to pid-liveness
            # only for same-host metadata; otherwise be conservative.
            if info.host == socket.gethostname():
                return not is_process_running(info.pid)
            return False
        lock_active = _is_fcntl_lock_active(lock_path)
        if lock_active is None:
            # If we cannot determine lock state safely, do not force takeover.
            return False
        return not lock_active

    if info.host == socket.gethostname():
        if info.pid == os.getpid() and not _is_lease_lock_id_held(info.lock_id):
            # Our own PID but not a lock this process holds: left by a dead
            # previous process that had the same PID.
            return True
        # Never expire a same-host non-fcntl lock while its PID is still alive.
        return not is_process_running(info.pid)

    reference = _parse_iso(info.updated_at) or _parse_iso(info.started_at)
    if reference is None:
        return True

    now = datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)

    return (now - reference).total_seconds() > max(1, stale_threshold_seconds)


class LockHandle(Protocol):
    """Opaque backend-specific lock handle."""

    lock_path: Path
    fd: int
    lock_id: str
    closed: bool


class LockBackend(Protocol):
    """Backend abstraction for lock acquisition and metadata operations."""

    name: str
    requires_heartbeat: bool

    def acquire_result(self, lock_path: Path, stale_threshold_seconds: int) -> AcquireResult:
        """Try acquiring lock non-blocking and return explicit outcome."""

    def acquire(self, lock_path: Path, stale_threshold_seconds: int) -> LockHandle | None:
        """Try acquiring lock non-blocking. Returns handle if acquired."""

    def release(self, handle: LockHandle) -> None:
        """Release lock held by handle."""

    def write_info(self, handle: LockHandle, info: LockInfo) -> None:
        """Persist metadata for the currently held lock."""

    def read_info(self, lock_path: Path) -> LockInfo | None:
        """Read metadata for diagnostics, if available."""


@dataclass
class _FcntlLockHandle:
    lock_path: Path
    fd: int
    lock_id: str
    closed: bool = False


class FcntlFileLockBackend:
    """POSIX advisory locking backend backed by `fcntl.flock`."""

    name = "fcntl"
    requires_heartbeat = False
    acquire_attempts = 3
    metadata_read_retry_attempts = 3
    metadata_read_retry_sleep_seconds = 0.02

    @staticmethod
    def is_supported() -> bool:
        return fcntl is not None

    def acquire(self, lock_path: Path, stale_threshold_seconds: int) -> LockHandle | None:
        result = self.acquire_result(lock_path, stale_threshold_seconds)
        if result.status == AcquireStatus.ACQUIRED and result.handle is not None:
            return result.handle
        if result.error is not None:
            raise result.error
        return None

    def acquire_result(self, lock_path: Path, stale_threshold_seconds: int) -> AcquireResult:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(self.acquire_attempts):
            fd, created_exclusively = self._open_lock_file(lock_path)
            if fd is None:
                error = self._lock_file_problem(lock_path)
                if error is not None:
                    return AcquireResult(status=AcquireStatus.METADATA_ERROR, error=error)
                return AcquireResult(status=AcquireStatus.CONTENDED)

            try:
                assert fcntl is not None  # For type checkers.
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                return AcquireResult(status=AcquireStatus.CONTENDED)
            except OSError as e:
                os.close(fd)
                if e.errno in (
                    errno.EAGAIN,
                    errno.EWOULDBLOCK,
                ):  # pragma: no cover - Python maps EAGAIN to BlockingIOError
                    return AcquireResult(status=AcquireStatus.CONTENDED)
                if e.errno in _FLOCK_UNSUPPORTED_ERRNOS:
                    if created_exclusively:
                        with contextlib.suppress(OSError):
                            # cja-rule: allow CJA037 this call made the file, and no process can hold it without flock
                            lock_path.unlink()
                        # Do not unlink sidecar metadata here: a contender may
                        # acquire/recreate immediately after path unlink.
                    return AcquireResult(
                        status=AcquireStatus.BACKEND_UNAVAILABLE,
                        error=LockBackendUnavailableError(f"flock is unsupported for lock path '{lock_path}'"),
                    )
                return AcquireResult(status=AcquireStatus.METADATA_ERROR, error=e)

            # If lock path no longer points to this inode, reacquire from scratch.
            if not self._fd_matches_path(fd, lock_path):
                self._unlock_close_fd(fd)
                continue

            if not created_exclusively:
                info_outcome = self._read_info_with_retries(lock_path)
                if isinstance(info_outcome, tuple):  # Backward-compat for monkeypatched tests.
                    legacy_info, lock_file_exists = info_outcome
                    if legacy_info is not None:
                        info_outcome = _ReadInfoOutcome(info=legacy_info, state="valid", source_path=lock_path)
                    elif lock_file_exists:
                        info_outcome = _ReadInfoOutcome(info=None, state="unreadable", source_path=lock_path)
                    else:
                        info_outcome = _ReadInfoOutcome(info=None, state="missing", source_path=lock_path)
                if info_outcome.info is not None:
                    # Mixed-backend safeguard: honor active non-fcntl owner metadata.
                    if info_outcome.info.backend != self.name and not _is_lock_info_stale(
                        info_outcome.info,
                        stale_threshold_seconds,
                        lock_path=lock_path,
                    ):
                        self._unlock_close_fd(fd)
                        return AcquireResult(status=AcquireStatus.CONTENDED)
                elif info_outcome.state == "missing":
                    if info_outcome.source_path is not None or not os.path.exists(lock_path):
                        # Lock path disappeared during validation; retry acquisition.
                        self._unlock_close_fd(fd)
                        continue
                    if not _is_missing_metadata_stale(lock_path, stale_threshold_seconds):
                        # Fresh missing metadata is typically a bootstrap race; do not steal.
                        self._unlock_close_fd(fd)
                        return AcquireResult(status=AcquireStatus.CONTENDED)
                    # Stale missing metadata can be reclaimed by this fcntl holder.
                elif info_outcome.state == "unreadable":
                    stale_ref = info_outcome.source_path or _metadata_path(lock_path)
                    if not _is_path_stale_by_mtime(stale_ref, stale_threshold_seconds):
                        # Conservatively treat fresh unreadable metadata as active contention.
                        self._unlock_close_fd(fd)
                        return AcquireResult(status=AcquireStatus.CONTENDED)
                    # Stale unreadable metadata is reclaimed by current holder's sidecar write.

            # Re-check path identity after metadata read to catch replacement races.
            if not self._fd_matches_path(fd, lock_path):
                self._unlock_close_fd(fd)
                continue

            return AcquireResult(
                status=AcquireStatus.ACQUIRED,
                handle=_FcntlLockHandle(lock_path=lock_path, fd=fd, lock_id=str(uuid.uuid4())),
            )

        return AcquireResult(status=AcquireStatus.CONTENDED)

    @staticmethod
    def _open_lock_file(lock_path: Path) -> tuple[int | None, bool]:
        for _ in range(3):
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                return fd, True
            except FileExistsError:
                try:
                    fd = os.open(str(lock_path), os.O_RDWR)
                    return fd, False
                except FileNotFoundError:  # noqa: S112 - the file went away, so the loop creates it again
                    # File disappeared between checks; retry exclusive create.
                    continue
                except OSError:
                    return None, False
            except OSError:
                return None, False
        return None, False

    @staticmethod
    def _lock_file_problem(lock_path: Path) -> OSError | None:
        """Return the error that stops this process from using the lock file, or None when there is none.

        A file or folder without write access, or a full disk, is not a lock of another run.
        """
        tmp_probe = lock_path.with_name(f".{lock_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            if os.path.lexists(lock_path):
                os.close(os.open(str(lock_path), os.O_RDWR))
            os.close(os.open(str(tmp_probe), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
        except FileNotFoundError:
            return None
        except OSError as e:
            return e
        with contextlib.suppress(OSError):
            tmp_probe.unlink()
        return None

    @staticmethod
    def _fd_matches_path(fd: int, lock_path: Path) -> bool:
        try:
            fd_stat = os.fstat(fd)
        except OSError:
            return False
        if fd_stat.st_nlink == 0:
            return False
        try:
            path_stat = lock_path.stat()
        except OSError:
            return False
        return fd_stat.st_dev == path_stat.st_dev and fd_stat.st_ino == path_stat.st_ino

    @staticmethod
    def _unlock_close_fd(fd: int) -> None:
        with contextlib.suppress(OSError):
            assert fcntl is not None
            fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)

    def release(self, handle: LockHandle) -> None:
        if handle.closed:
            return
        try:
            assert fcntl is not None  # For type checkers.
            fcntl.flock(handle.fd, fcntl.LOCK_UN)
        except OSError:  # noqa: S110 - closing the file also releases the lock
            # Closing the file below also releases the lock, so a failed unlock
            # needs no action.
            pass
        finally:
            with contextlib.suppress(OSError):
                os.close(handle.fd)
            handle.closed = True

    def write_info(self, handle: LockHandle, info: LockInfo) -> None:
        if handle.closed:
            raise OSError("lock handle is closed")
        if not self._fd_matches_path(handle.fd, handle.lock_path):
            raise LockTakenOverError(errno.ESTALE, "lock path changed while writing metadata")
        _write_info_path(_metadata_path(handle.lock_path), info)

    def write_failure_tombstone(self, handle: LockHandle, info: LockInfo) -> None:
        if handle.closed or not self._fd_matches_path(handle.fd, handle.lock_path):
            return
        stale_info = LockInfo(
            lock_id=info.lock_id,
            pid=-1,
            host="released",
            owner="",
            started_at="1970-01-01T00:00:00+00:00",
            updated_at="1970-01-01T00:00:00+00:00",
            backend=self.name,
            version=1,
        )
        _write_info_path(_metadata_path(handle.lock_path), stale_info)

    def read_info(self, lock_path: Path) -> LockInfo | None:
        metadata = _read_info_path(_metadata_path(lock_path))
        if metadata is not None:
            return metadata
        # Compatibility path: pre-sidecar lock files embedded metadata directly in lock file.
        return _read_info_path(lock_path)

    def _read_info_with_retries(self, lock_path: Path) -> _ReadInfoOutcome:
        metadata_path = _metadata_path(lock_path)
        legacy_candidate = False
        for attempt in range(self.metadata_read_retry_attempts + 1):
            info = self.read_info(lock_path)
            if info is not None:
                source = metadata_path if _read_info_path(metadata_path) is not None else lock_path
                return _ReadInfoOutcome(info=info, state="valid", source_path=source)

            metadata_exists = os.path.exists(metadata_path)
            legacy_candidate = metadata_path != lock_path and _path_looks_like_json(lock_path)

            if not metadata_exists and not legacy_candidate:
                return _ReadInfoOutcome(info=None, state="missing", source_path=None)
            if attempt < self.metadata_read_retry_attempts:
                time.sleep(self.metadata_read_retry_sleep_seconds)
        unreadable = metadata_path if os.path.exists(metadata_path) else (lock_path if legacy_candidate else None)
        return _ReadInfoOutcome(info=None, state="unreadable", source_path=unreadable)


@dataclass
class _LeaseLockHandle:
    lock_path: Path
    fd: int
    lock_id: str
    closed: bool = False


class LeaseFileLockBackend:
    """File-lease fallback backend for environments without `fcntl`.

    The lock file itself acts as lease marker. Stale/corrupt lease files
    are reclaimed during acquisition attempts.
    """

    name = "lease"
    requires_heartbeat = True
    acquire_attempts = 3
    unreadable_retry_attempts = 10
    unreadable_retry_sleep_seconds = 0.05
    release_unlink_attempts = 5
    release_unlink_retry_sleep_seconds = 0.02

    def acquire(self, lock_path: Path, stale_threshold_seconds: int) -> LockHandle | None:
        result = self.acquire_result(lock_path, stale_threshold_seconds)
        if result.status == AcquireStatus.ACQUIRED and result.handle is not None:
            return result.handle
        if result.error is not None:
            raise result.error
        return None

    def acquire_result(self, lock_path: Path, stale_threshold_seconds: int) -> AcquireResult:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_id = str(uuid.uuid4())
        # Register before the lock file exists: the bootstrap sidecar carries our
        # PID, and a concurrent in-process contender must not treat it as stale.
        with _HELD_LEASE_LOCK_IDS_GUARD:
            _HELD_LEASE_LOCK_IDS.add(lock_id)
        acquired = False
        try:
            result = self._acquire_with_lock_id(lock_path, stale_threshold_seconds, lock_id)
            acquired = result.status == AcquireStatus.ACQUIRED
            return result
        finally:
            if not acquired:
                with _HELD_LEASE_LOCK_IDS_GUARD:
                    _HELD_LEASE_LOCK_IDS.discard(lock_id)

    def _acquire_with_lock_id(self, lock_path: Path, stale_threshold_seconds: int, lock_id: str) -> AcquireResult:
        for _ in range(self.acquire_attempts):
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                try:
                    self._write_lock_marker_fd(fd, lock_id)
                    _write_info_path(_metadata_path(lock_path), self._build_bootstrap_info(lock_id))
                except OSError as e:
                    with contextlib.suppress(OSError):
                        os.close(fd)
                    self._safe_unlink(lock_path)
                    self._safe_unlink_sidecar_if_owned(lock_path, expected_lock_id=lock_id)
                    return AcquireResult(status=AcquireStatus.METADATA_ERROR, error=e)
                held_inode = self._fstat_inode(fd)
                current_inode = self._stat_inode(lock_path)
                if held_inode is None or current_inode != held_inode:
                    with contextlib.suppress(OSError):
                        os.close(fd)
                    self._safe_unlink_sidecar_if_owned(lock_path, expected_lock_id=lock_id)
                    continue
                return AcquireResult(
                    status=AcquireStatus.ACQUIRED,
                    handle=_LeaseLockHandle(lock_path=lock_path, fd=fd, lock_id=lock_id),
                )
            except FileExistsError:
                with self._pinned_inode(lock_path) as path_inode:
                    if path_inode is None:
                        continue

                    info_outcome = self._read_info_with_retries(lock_path)
                    if info_outcome.info is not None:
                        if _is_lock_info_stale(
                            info_outcome.info,
                            stale_threshold_seconds,
                            lock_path=lock_path,
                        ):
                            if not self._remove_lock_files(lock_path, path_inode, info_outcome.info.lock_id):
                                return AcquireResult(status=AcquireStatus.CONTENDED)
                            continue
                        return AcquireResult(status=AcquireStatus.CONTENDED)

                    lock_active = _is_fcntl_lock_active(lock_path)
                    if lock_active is True:
                        return AcquireResult(status=AcquireStatus.CONTENDED)
                    if info_outcome.state == "missing" and not _is_missing_metadata_stale(
                        lock_path,
                        stale_threshold_seconds,
                    ):
                        # Fresh missing metadata is usually a transient bootstrap window.
                        return AcquireResult(status=AcquireStatus.CONTENDED)

                    if info_outcome.state == "unreadable":
                        stale_ref = info_outcome.source_path or _metadata_path(lock_path)
                        if (
                            stale_ref == lock_path
                            and _path_looks_like_json(lock_path)
                            and not os.path.exists(_metadata_path(lock_path))
                        ):
                            pass
                        elif not _is_path_stale_by_mtime(stale_ref, stale_threshold_seconds):
                            return AcquireResult(status=AcquireStatus.CONTENDED)

                    if not self._remove_lock_files(lock_path, path_inode, None):
                        return AcquireResult(status=AcquireStatus.CONTENDED)
                    # For missing/unreadable metadata we cannot prove ownership, so
                    # sidecar cleanup is intentionally skipped to avoid deleting a
                    # just-acquired contender's metadata.
                    continue
            except OSError as e:
                return AcquireResult(status=AcquireStatus.METADATA_ERROR, error=e)

        return AcquireResult(status=AcquireStatus.CONTENDED)

    @staticmethod
    def _build_bootstrap_info(lock_id: str) -> LockInfo:
        now = _utcnow_iso()
        return LockInfo(
            lock_id=lock_id,
            pid=os.getpid(),
            host=socket.gethostname(),
            owner="",
            started_at=now,
            updated_at=now,
            backend="lease",
            version=1,
        )

    @staticmethod
    def _write_lock_marker_fd(fd: int, lock_id: str) -> None:
        # The primitive lock file tracks ownership at filesystem level.
        # A small marker avoids ambiguous empty-file state across mixed backends.
        payload = f"{lock_id}\n".encode()
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        _write_all(fd, payload)
        os.fsync(fd)

    def _read_info_with_retries(self, lock_path: Path) -> _ReadInfoOutcome:
        metadata_path = _metadata_path(lock_path)
        legacy_candidate = False
        for attempt in range(self.unreadable_retry_attempts + 1):
            info = self.read_info(lock_path)
            if info is not None:
                source = metadata_path if _read_info_path(metadata_path) is not None else lock_path
                return _ReadInfoOutcome(info=info, state="valid", source_path=source)

            metadata_exists = os.path.exists(metadata_path)
            legacy_candidate = metadata_path != lock_path and _path_looks_like_json(lock_path)
            if not metadata_exists and not legacy_candidate:
                return _ReadInfoOutcome(info=None, state="missing", source_path=None)
            if attempt < self.unreadable_retry_attempts:
                time.sleep(self.unreadable_retry_sleep_seconds)
        unreadable = metadata_path if os.path.exists(metadata_path) else (lock_path if legacy_candidate else None)
        return _ReadInfoOutcome(info=None, state="unreadable", source_path=unreadable)

    def release(self, handle: LockHandle) -> None:
        if handle.closed:
            return

        try:
            self._remove_own_files(handle)
        finally:
            # Only now: a contender in this process treats an ID that is not held as stale,
            # and it could take the lock file that this release is about to remove.
            with _HELD_LEASE_LOCK_IDS_GUARD:
                _HELD_LEASE_LOCK_IDS.discard(handle.lock_id)

    def _remove_own_files(self, handle: LockHandle) -> None:
        held_inode = self._fstat_inode(handle.fd)
        with self._pinned_inode(handle.lock_path):
            with contextlib.suppress(OSError):
                os.close(handle.fd)
            handle.closed = True
            if held_inode is not None:
                self._remove_held_files(handle, held_inode)

    def _remove_held_files(self, handle: LockHandle, held_inode: tuple[int, int]) -> None:
        for attempt in range(self.release_unlink_attempts):
            path_inode = self._stat_inode(handle.lock_path)
            if path_inode is None or path_inode != held_inode:
                return

            lock_info = self.read_info(handle.lock_path)
            if lock_info is not None and lock_info.lock_id != handle.lock_id:
                return

            if self._remove_lock_files(handle.lock_path, held_inode, handle.lock_id):
                return
            if attempt < self.release_unlink_attempts - 1:
                time.sleep(self.release_unlink_retry_sleep_seconds)

        # Last-resort fallback: if unlink consistently fails (e.g. platform-specific
        # file-handle contention), write stale metadata so contenders can recover.
        self._write_stale_tombstone(handle.lock_path, handle.lock_id, held_inode)

    def write_info(self, handle: LockHandle, info: LockInfo) -> None:
        if handle.closed:
            raise OSError("lock handle is closed")
        held_inode = self._fstat_inode(handle.fd)
        if held_inode is None:
            raise OSError(errno.ESTALE, "lock handle is no longer valid")
        current_inode = self._stat_inode(handle.lock_path)
        if current_inode != held_inode:
            raise LockTakenOverError(errno.ESTALE, "lock path changed while writing metadata")
        existing = self.read_info(handle.lock_path)
        if existing is not None and existing.lock_id != handle.lock_id:
            raise LockTakenOverError(errno.EPERM, "lock metadata ownership changed")
        _write_info_path(_metadata_path(handle.lock_path), info)

    def read_info(self, lock_path: Path) -> LockInfo | None:
        metadata = _read_info_path(_metadata_path(lock_path))
        if metadata is not None:
            return metadata
        # Compatibility path: pre-sidecar lock files embedded metadata directly in lock file.
        return _read_info_path(lock_path)

    @staticmethod
    def _safe_unlink(lock_path: Path) -> bool:
        try:
            # cja-rule: allow CJA037 the caller has checked that this process owns the lock
            lock_path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            return False

    def _safe_unlink_if_inode(self, lock_path: Path, expected_inode: tuple[int, int]) -> bool:
        current = self._stat_inode(lock_path)
        if current is None:
            return True
        if current != expected_inode:
            return False
        return self._safe_unlink(lock_path)

    def _remove_lock_files(self, lock_path: Path, expected_inode: tuple[int, int], lock_id: str | None) -> bool:
        """Remove a stale or released lock file, and before it the metadata if they belong to *lock_id*.

        The flock keeps other runs away in between. Without it, a run that takes the lock after a check
        and before the unlink keeps a lock on a removed file, and two runs hold the lock. The metadata go
        first, because the next run can write its own as soon as the lock file is gone.
        """

        def remove() -> bool:
            no_metadata = (
                lock_id is not None
                and self._stat_inode(lock_path) == expected_inode
                and self._safe_unlink_sidecar_if_owned(lock_path, expected_lock_id=lock_id)
            )
            removed = self._safe_unlink_if_inode(lock_path, expected_inode)
            if not removed and no_metadata and lock_id is not None:
                # A lock file without metadata looks like a run that starts, so say that it is free.
                self._write_stale_tombstone(lock_path, lock_id, expected_inode)
            return removed

        if fcntl is None:
            return remove()
        try:
            fd = os.open(str(lock_path), os.O_RDWR)
        except OSError:
            return remove()
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        except OSError:
            # A file system without flock has only the inode check.
            return remove()
        else:
            return remove()
        finally:
            with contextlib.suppress(OSError):
                os.close(fd)

    def _safe_unlink_sidecar_if_owned(self, lock_path: Path, *, expected_lock_id: str) -> bool:
        """Best-effort sidecar cleanup guarded against new-owner races."""
        metadata_path = _metadata_path(lock_path)
        inode_before = self._stat_inode(metadata_path)
        if inode_before is None:
            return True

        metadata = _read_info_path(metadata_path)
        if metadata is None or metadata.lock_id != expected_lock_id:
            return False

        inode_after = self._stat_inode(metadata_path)
        if inode_after is None:
            return True
        if inode_after != inode_before:
            return False

        return self._safe_unlink_if_inode(metadata_path, inode_after)

    @contextlib.contextmanager
    def _pinned_inode(self, lock_path: Path) -> Iterator[tuple[int, int] | None]:
        """Give the inode of the lock file, or None if there is no file. No other file gets it inside the block.

        Linux gives the number of a removed file to the next new file. A run that looked at a stale lock could
        then take the new lock of another run for the stale one and remove it. An open file keeps its number.
        """
        fd = None
        if fcntl is not None:  # Windows does not use a number twice, and it cannot remove an open file.
            with contextlib.suppress(OSError):
                fd = os.open(str(lock_path), os.O_RDONLY)
        try:
            yield self._stat_inode(lock_path) if fd is None else self._fstat_inode(fd)
        finally:
            if fd is not None:
                with contextlib.suppress(OSError):
                    os.close(fd)

    @staticmethod
    def _fstat_inode(fd: int) -> tuple[int, int] | None:
        try:
            stat_result = os.fstat(fd)
            return stat_result.st_dev, stat_result.st_ino
        except OSError:
            return None

    @staticmethod
    def _stat_inode(lock_path: Path) -> tuple[int, int] | None:
        try:
            stat_result = lock_path.stat()
            return stat_result.st_dev, stat_result.st_ino
        except OSError:
            return None

    def _write_stale_tombstone(self, lock_path: Path, lock_id: str, held_inode: tuple[int, int]) -> None:
        current_inode = self._stat_inode(lock_path)
        if current_inode != held_inode:
            return
        stale_info = LockInfo(
            lock_id=lock_id,
            pid=-1,
            host="released",
            owner="",
            started_at="1970-01-01T00:00:00+00:00",
            updated_at="1970-01-01T00:00:00+00:00",
            backend=self.name,
            version=1,
        )
        with contextlib.suppress(OSError):
            _write_info_path(_metadata_path(lock_path), stale_info)
