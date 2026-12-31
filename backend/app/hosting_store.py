"""SQLite storage and Fernet credential encryption for account hosting."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from cryptography.fernet import Fernet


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
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._fernet = self._build_fernet(encryption_key)
        self._init_schema()

    def _build_fernet(self, encryption_key: str | None) -> Fernet:
        if encryption_key is not None:
            key = encryption_key.strip().encode("utf-8")
            try:
                return Fernet(key)
            except (ValueError, TypeError) as exc:
                raise ValueError("Invalid hosting encryption key") from exc

        key_path = self._db_path.parent / "hosting.key"
        if key_path.exists():
            key = key_path.read_bytes().strip()
        else:
            key = Fernet.generate_key()
            key_path.write_bytes(key)
            os.chmod(key_path, 0o600)
        try:
            return Fernet(key)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Invalid hosting encryption key file: {key_path}") from exc

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.executescript(_SCHEMA)
            conn.commit()
        finally:
            conn.close()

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
