"""SQLite storage and Fernet credential encryption for account hosting."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import threading
import time
from typing import Any, Iterator

from cryptography.fernet import Fernet

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_READ_ONLY_PROBE = os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK
_COMPACTION_TIMEOUT_SECONDS = 5.0
_COMPACTION_RETRY_SECONDS = 0.05
_COMPACTION_BUSY_TIMEOUT_MS = 100

_PATH_LOCKS: dict[str, threading.RLock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _lock_for_db_path(db_path: Path) -> threading.RLock:
    key = os.path.normpath(os.path.abspath(os.fspath(db_path)))
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[key] = lock
        return lock


def _is_busy_error(exc: BaseException) -> bool:
    message = str(exc).lower()
    return "locked" in message or "busy" in message


def normalize_account_key(username: str) -> str:
    """Normalize a username into a case-insensitive account key."""
    return username.strip().lower()


@dataclass
class HostedAccountRecord:
    id: str = ""
    account_key: str = ""
    username: str = ""
    display_name: str = ""
    enabled: bool = False
    reauth_required: bool = False
    score_min: int = 0
    score_max: int = 100
    next_run_at: str | None = None
    last_run_at: str | None = None
    last_run_status: str = ""
    last_run_message: str = ""
    last_run_total: int = 0
    last_run_succeeded: int = 0
    last_run_failed: int = 0
    last_run_skipped: int = 0
    credential_ciphertext: str = ""
    running_run_id: str | None = None
    created_at: str = ""
    updated_at: str = ""


@dataclass
class HostedRunRecord:
    id: str = ""
    account_id: str = ""
    started_at: str = ""
    finished_at: str | None = None
    status: str = ""
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    message: str = ""


_ACCOUNT_COLUMNS = (
    "id",
    "account_key",
    "username",
    "display_name",
    "enabled",
    "reauth_required",
    "score_min",
    "score_max",
    "next_run_at",
    "last_run_at",
    "last_run_status",
    "last_run_message",
    "last_run_total",
    "last_run_succeeded",
    "last_run_failed",
    "last_run_skipped",
    "credential_ciphertext",
    "running_run_id",
    "created_at",
    "updated_at",
)

_RUN_COLUMNS = (
    "id",
    "account_id",
    "started_at",
    "finished_at",
    "status",
    "total",
    "succeeded",
    "failed",
    "skipped",
    "message",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS hosted_accounts (
    id TEXT PRIMARY KEY,
    account_key TEXT NOT NULL UNIQUE,
    username TEXT NOT NULL,
    display_name TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    reauth_required INTEGER NOT NULL,
    score_min INTEGER NOT NULL,
    score_max INTEGER NOT NULL,
    next_run_at TEXT,
    last_run_at TEXT,
    last_run_status TEXT NOT NULL,
    last_run_message TEXT NOT NULL,
    last_run_total INTEGER NOT NULL,
    last_run_succeeded INTEGER NOT NULL,
    last_run_failed INTEGER NOT NULL,
    last_run_skipped INTEGER NOT NULL,
    credential_ciphertext TEXT NOT NULL,
    running_run_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hosted_runs (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES hosted_accounts(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    total INTEGER NOT NULL,
    succeeded INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    skipped INTEGER NOT NULL,
    message TEXT NOT NULL
);
"""


def _account_values(record: HostedAccountRecord) -> tuple[Any, ...]:
    return (
        record.id,
        record.account_key,
        record.username,
        record.display_name,
        int(bool(record.enabled)),
        int(bool(record.reauth_required)),
        record.score_min,
        record.score_max,
        record.next_run_at,
        record.last_run_at,
        record.last_run_status,
        record.last_run_message,
        record.last_run_total,
        record.last_run_succeeded,
        record.last_run_failed,
        record.last_run_skipped,
        record.credential_ciphertext,
        record.running_run_id,
        record.created_at,
        record.updated_at,
    )


def _row_to_account(row: sqlite3.Row) -> HostedAccountRecord:
    return HostedAccountRecord(
        id=row["id"],
        account_key=row["account_key"],
        username=row["username"],
        display_name=row["display_name"],
        enabled=bool(row["enabled"]),
        reauth_required=bool(row["reauth_required"]),
        score_min=row["score_min"],
        score_max=row["score_max"],
        next_run_at=row["next_run_at"],
        last_run_at=row["last_run_at"],
        last_run_status=row["last_run_status"],
        last_run_message=row["last_run_message"],
        last_run_total=row["last_run_total"],
        last_run_succeeded=row["last_run_succeeded"],
        last_run_failed=row["last_run_failed"],
        last_run_skipped=row["last_run_skipped"],
        credential_ciphertext=row["credential_ciphertext"],
        running_run_id=row["running_run_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _run_values(run: HostedRunRecord) -> tuple[Any, ...]:
    return (
        run.id,
        run.account_id,
        run.started_at,
        run.finished_at,
        run.status,
        run.total,
        run.succeeded,
        run.failed,
        run.skipped,
        run.message,
    )


def _row_to_run(row: sqlite3.Row) -> HostedRunRecord:
    return HostedRunRecord(
        id=row["id"],
        account_id=row["account_id"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        status=row["status"],
        total=row["total"],
        succeeded=row["succeeded"],
        failed=row["failed"],
        skipped=row["skipped"],
        message=row["message"],
    )


class HostingStore:
    """Persistent store for hosted accounts and their run history."""

    def __init__(
        self, db_path: Path | str, *, encryption_key: str | None = None
    ) -> None:
        self._db_path = Path(db_path)
        self._lock = _lock_for_db_path(self._db_path)
        with self._lock:
            self._ensure_data_dir()
            self._fernet = self._build_fernet(encryption_key)
            self._ensure_db_file()
            self._init_schema()

    def _ensure_data_dir(self) -> None:
        parent = self._db_path.parent
        missing: list[Path] = []
        current = parent
        while True:
            try:
                info = os.lstat(current)
            except FileNotFoundError:
                missing.append(current)
                if current.parent == current:
                    break
                current = current.parent
                continue
            except OSError as exc:
                raise ValueError(
                    f"Unable to inspect hosting data directory: {current}"
                ) from exc
            if stat.S_ISLNK(info.st_mode):
                raise ValueError(
                    f"Hosting data directory must not be a symlink: {current}"
                )
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(
                    f"Hosting data directory path is not a directory: {current}"
                )
            break

        for directory in reversed(missing):
            try:
                os.mkdir(directory, 0o700)
            except FileExistsError:
                continue
            except OSError as exc:
                raise ValueError(
                    f"Unable to create hosting data directory: {directory}"
                ) from exc
            try:
                os.chmod(directory, 0o700)
            except OSError as exc:
                raise ValueError(
                    f"Unable to restrict hosting data directory permissions: "
                    f"{directory}"
                ) from exc

        flags = os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK
        try:
            dir_fd = os.open(parent, flags)
        except OSError as exc:
            raise ValueError(f"Unsafe hosting data directory: {parent}") from exc
        try:
            info = os.fstat(dir_fd)
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(
                    f"Hosting data directory path is not a directory: {parent}"
                )
            if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                raise ValueError(
                    "Hosting data directory is not owned by the current user: "
                    f"{parent}"
                )
            if stat.S_IMODE(info.st_mode) != 0o700:
                try:
                    os.fchmod(dir_fd, 0o700)
                except OSError as exc:
                    raise ValueError(
                        "Unable to restrict hosting data directory permissions: "
                        f"{parent}"
                    ) from exc
        finally:
            os.close(dir_fd)

    def _key_path(self) -> Path:
        return self._db_path.parent / "hosting.key"

    @staticmethod
    def _write_all(fd: int, data: bytes) -> None:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]

    def _read_key_file(self, key_path: Path) -> Fernet:
        try:
            link_info = os.lstat(key_path)
        except OSError as exc:
            raise ValueError(
                f"Unsafe or unreadable hosting encryption key file: {key_path}"
            ) from exc
        if stat.S_ISLNK(link_info.st_mode) or not stat.S_ISREG(link_info.st_mode):
            raise ValueError(
                f"Hosting encryption key path is not a regular file: {key_path}"
            )
        try:
            fd = os.open(key_path, _READ_ONLY_PROBE)
        except OSError as exc:
            raise ValueError(
                f"Unsafe or unreadable hosting encryption key file: {key_path}"
            ) from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(
                    f"Hosting encryption key path is not a regular file: {key_path}"
                )
            if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                raise ValueError(
                    "Hosting encryption key file is not owned by the current user: "
                    f"{key_path}"
                )
            if info.st_mode & 0o077:
                raise ValueError(
                    "Hosting encryption key file has insecure permissions "
                    "(group/other access); the key may be compromised. Rotate "
                    f"hosting.key and re-enroll hosted accounts: {key_path}"
                )
            chunks: list[bytes] = []
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                chunks.append(chunk)
        finally:
            os.close(fd)

        key = b"".join(chunks).strip()
        try:
            return Fernet(key)
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"Invalid hosting encryption key file: {key_path}"
            ) from exc

    def _create_key_file(self, key_path: Path) -> bytes | None:
        """Atomically create the key file; return the key if we created it."""
        key = Fernet.generate_key()
        tmp_path = key_path.parent / (
            f".hosting.key.{os.getpid()}.{secrets.token_hex(8)}.tmp"
        )
        try:
            fd = os.open(
                tmp_path,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | _O_NOFOLLOW
                | _O_CLOEXEC,
                0o600,
            )
        except OSError as exc:
            raise ValueError(
                f"Unable to create hosting encryption key file: {key_path}"
            ) from exc
        try:
            try:
                os.fchmod(fd, 0o600)
                self._write_all(fd, key)
                os.fsync(fd)
            except BaseException:
                os.close(fd)
                raise
            os.close(fd)
            try:
                os.link(tmp_path, key_path)
            except FileExistsError:
                return None
            except OSError as exc:
                raise ValueError(
                    f"Unable to create hosting encryption key file: {key_path}"
                ) from exc
            return key
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    def _build_fernet(self, encryption_key: str | None) -> Fernet:
        if encryption_key is not None:
            key = encryption_key.strip().encode("utf-8")
            try:
                return Fernet(key)
            except (ValueError, TypeError) as exc:
                raise ValueError("Invalid hosting encryption key") from exc

        key_path = self._key_path()
        try:
            os.lstat(key_path)
        except FileNotFoundError:
            created_key = self._create_key_file(key_path)
            if created_key is not None:
                return Fernet(created_key)
        except OSError as exc:
            raise ValueError(
                f"Unable to inspect hosting encryption key file: {key_path}"
            ) from exc
        return self._read_key_file(key_path)

    def _ensure_db_file(self) -> None:
        try:
            fd = os.open(
                self._db_path,
                os.O_RDWR
                | os.O_CREAT
                | os.O_EXCL
                | _O_NOFOLLOW
                | _O_CLOEXEC,
                0o600,
            )
        except FileExistsError:
            self._validate_db_file()
            return
        except OSError as exc:
            raise ValueError(
                f"Unable to create hosting database file: {self._db_path}"
            ) from exc
        try:
            try:
                os.fchmod(fd, 0o600)
            except OSError as exc:
                raise ValueError(
                    f"Unable to restrict hosting database permissions: "
                    f"{self._db_path}"
                ) from exc
        finally:
            os.close(fd)

    def _restrict_regular_owned_file(self, path: Path, label: str) -> None:
        try:
            link_info = os.lstat(path)
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise ValueError(f"Unable to inspect {label} file: {path}") from exc
        if stat.S_ISLNK(link_info.st_mode) or not stat.S_ISREG(link_info.st_mode):
            raise ValueError(f"{label} path is not a regular file: {path}")
        if hasattr(os, "geteuid") and link_info.st_uid != os.geteuid():
            raise ValueError(
                f"{label} file is not owned by the current user: {path}"
            )

        try:
            fd = os.open(path, _READ_ONLY_PROBE)
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise ValueError(f"Unsafe or unreadable {label} file: {path}") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"{label} path is not a regular file: {path}")
            if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                raise ValueError(
                    f"{label} file is not owned by the current user: {path}"
                )
            if stat.S_IMODE(info.st_mode) != 0o600:
                try:
                    os.fchmod(fd, 0o600)
                except OSError as exc:
                    raise ValueError(
                        f"Unable to restrict {label} permissions: {path}"
                    ) from exc
        finally:
            os.close(fd)

    def _validate_db_file(self) -> None:
        try:
            self._restrict_regular_owned_file(
                self._db_path, "Hosting database"
            )
        except FileNotFoundError as exc:
            raise ValueError(
                f"Hosting database file is missing: {self._db_path}"
            ) from exc

    def _restrict_db_files(self) -> None:
        self._validate_db_file()
        base = str(self._db_path)
        for suffix, label in (
            ("-wal", "Hosting WAL"),
            ("-shm", "Hosting shared-memory"),
        ):
            try:
                self._restrict_regular_owned_file(
                    Path(base + suffix), label
                )
            except FileNotFoundError:
                continue

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._validate_db_file()
            conn = sqlite3.connect(self._db_path, timeout=5.0)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA busy_timeout = 5000")
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA secure_delete = ON")
                try:
                    yield conn
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
                finally:
                    self._restrict_db_files()
            finally:
                conn.close()

    def _init_schema(self) -> None:
        deadline = time.monotonic() + 5.0
        with self._lock:
            while True:
                self._validate_db_file()
                conn = sqlite3.connect(self._db_path, timeout=5.0)
                try:
                    conn.execute("PRAGMA busy_timeout = 5000")
                    conn.execute("PRAGMA journal_mode = WAL")
                    conn.execute("PRAGMA secure_delete = ON")
                    conn.execute("PRAGMA foreign_keys = ON")
                    conn.executescript(_SCHEMA)
                    conn.commit()
                    self._restrict_db_files()
                    break
                except sqlite3.Error as exc:
                    if not _is_busy_error(exc) or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
                finally:
                    conn.close()
            self._restrict_db_files()

    def _compact_after_delete(self) -> None:
        with self._lock:
            deadline = time.monotonic() + _COMPACTION_TIMEOUT_SECONDS
            vacuum_done = False
            last_problem = "unknown error"
            while True:
                self._validate_db_file()
                checkpoint_busy = True
                fatal_error: sqlite3.Error | None = None
                conn = sqlite3.connect(self._db_path, timeout=0.2)
                try:
                    conn.execute(
                        f"PRAGMA busy_timeout = {_COMPACTION_BUSY_TIMEOUT_MS}"
                    )
                    conn.execute("PRAGMA secure_delete = ON")
                    if not vacuum_done:
                        try:
                            conn.execute("VACUUM")
                            vacuum_done = True
                        except sqlite3.Error as exc:
                            if _is_busy_error(exc):
                                last_problem = f"VACUUM failed: {exc}"
                            else:
                                fatal_error = exc
                    # Always attempt the checkpoint, even if VACUUM failed.
                    try:
                        row = conn.execute(
                            "PRAGMA wal_checkpoint(TRUNCATE)"
                        ).fetchone()
                        busy = row[0] if row is not None else 1
                        if busy == 0:
                            checkpoint_busy = False
                        else:
                            last_problem = (
                                "WAL checkpoint is still busy; a reader may hold "
                                "an open snapshot"
                            )
                    except sqlite3.Error as exc:
                        if not _is_busy_error(exc):
                            fatal_error = fatal_error or exc
                        last_problem = f"WAL checkpoint failed: {exc}"
                    conn.commit()
                    self._restrict_db_files()
                except sqlite3.Error as exc:
                    if not _is_busy_error(exc):
                        fatal_error = fatal_error or exc
                    last_problem = str(exc)
                finally:
                    conn.close()

                if fatal_error is not None:
                    raise fatal_error
                if vacuum_done and not checkpoint_busy:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "Hosting account was deleted but credential erasure did "
                        f"not complete within {_COMPACTION_TIMEOUT_SECONDS:.1f}s: "
                        f"{last_problem}. Ensure no readers hold the database open "
                        "and run VACUUM manually."
                    )
                time.sleep(_COMPACTION_RETRY_SECONDS)
            self._restrict_db_files()

    def encrypt_json(self, payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return self._fernet.encrypt(raw).decode("ascii")

    def decrypt_json(self, ciphertext: str) -> dict[str, Any]:
        raw = self._fernet.decrypt(ciphertext.encode("utf-8"))
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Decrypted hosting credential must be a JSON object")
        return payload

    def get_account(self, account_key: str) -> HostedAccountRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM hosted_accounts WHERE account_key = ?",
                (account_key,),
            ).fetchone()
        return _row_to_account(row) if row is not None else None

    def list_accounts(self) -> list[HostedAccountRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM hosted_accounts ORDER BY account_key ASC"
            ).fetchall()
        return [_row_to_account(row) for row in rows]

    def list_due_accounts(self, now_iso: str) -> list[HostedAccountRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM hosted_accounts
                WHERE enabled = 1
                  AND reauth_required = 0
                  AND running_run_id IS NULL
                  AND next_run_at IS NOT NULL
                  AND next_run_at <= ?
                ORDER BY next_run_at ASC
                """,
                (now_iso,),
            ).fetchall()
        return [_row_to_account(row) for row in rows]

    def save_account(self, record: HostedAccountRecord) -> None:
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, created_at FROM hosted_accounts WHERE account_key = ?",
                (record.account_key,),
            ).fetchone()
            if existing is not None:
                values = list(_account_values(record))
                values[0] = existing["id"]
                values[-2] = existing["created_at"]
                assignments = ", ".join(
                    f"{column} = ?"
                    for column in _ACCOUNT_COLUMNS
                    if column not in ("id", "account_key", "created_at")
                )
                update_values = [
                    value
                    for column, value in zip(_ACCOUNT_COLUMNS, values)
                    if column not in ("id", "account_key", "created_at")
                ]
                conn.execute(
                    f"UPDATE hosted_accounts SET {assignments} WHERE account_key = ?",
                    (*update_values, record.account_key),
                )
            else:
                placeholders = ", ".join("?" for _ in _ACCOUNT_COLUMNS)
                columns = ", ".join(_ACCOUNT_COLUMNS)
                conn.execute(
                    f"INSERT INTO hosted_accounts ({columns}) VALUES ({placeholders})",
                    _account_values(record),
                )

    def delete_account(self, account_key: str) -> bool:
        """Delete an account and its runs, then erase credential data at rest.

        Raises RuntimeError if the post-delete VACUUM/WAL truncation cannot
        complete within the bounded retry window (for example, because a
        reader holds a snapshot), rather than silently leaving ciphertext on
        disk.
        """
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT id FROM hosted_accounts WHERE account_key = ?",
                    (account_key,),
                ).fetchone()
                if row is None:
                    return False
                conn.execute(
                    "DELETE FROM hosted_runs WHERE account_id = ?", (row["id"],)
                )
                conn.execute(
                    "DELETE FROM hosted_accounts WHERE id = ?", (row["id"],)
                )
            self._compact_after_delete()
        return True

    def create_run(self, run: HostedRunRecord) -> None:
        placeholders = ", ".join("?" for _ in _RUN_COLUMNS)
        columns = ", ".join(_RUN_COLUMNS)
        with self._connect() as conn:
            conn.execute(
                f"INSERT INTO hosted_runs ({columns}) VALUES ({placeholders})",
                _run_values(run),
            )

    def get_run(self, run_id: str) -> HostedRunRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM hosted_runs WHERE id = ?", (run_id,)
            ).fetchone()
        return _row_to_run(row) if row is not None else None

    def list_running_runs(self) -> list[HostedRunRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM hosted_runs
                WHERE status = 'running'
                ORDER BY started_at ASC
                """
            ).fetchall()
        return [_row_to_run(row) for row in rows]

    def finish_run(self, run: HostedRunRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE hosted_runs
                SET started_at = ?, finished_at = ?, status = ?, total = ?,
                    succeeded = ?, failed = ?, skipped = ?, message = ?
                WHERE id = ?
                """,
                (
                    run.started_at,
                    run.finished_at,
                    run.status,
                    run.total,
                    run.succeeded,
                    run.failed,
                    run.skipped,
                    run.message,
                    run.id,
                ),
            )

    def list_runs(self, account_id: str, limit: int = 20) -> list[HostedRunRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM hosted_runs
                WHERE account_id = ?
                ORDER BY started_at DESC
                LIMIT ?
                """,
                (account_id, limit),
            ).fetchall()
        return [_row_to_run(row) for row in rows]

    def delete_runs(self, account_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM hosted_runs WHERE account_id = ?", (account_id,)
            )
