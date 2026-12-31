import os
import stat
from pathlib import Path

import pytest

from app.hosting_store import (
    HostedAccountRecord,
    HostedRunRecord,
    HostingStore,
    normalize_account_key,
)


def _account(
    account_key: str = "alice",
    *,
    account_id: str | None = None,
    enabled: bool = True,
    reauth_required: bool = False,
    next_run_at: str | None = "2026-01-01T00:00:00+00:00",
    running_run_id: str | None = None,
    credential_ciphertext: str = "cipher",
    created_at: str = "2025-12-31T00:00:00+00:00",
    updated_at: str = "2025-12-31T00:00:00+00:00",
) -> HostedAccountRecord:
    return HostedAccountRecord(
        id=account_id or f"id-{account_key}",
        account_key=account_key,
        username=account_key.upper(),
        display_name=account_key.title(),
        enabled=enabled,
        reauth_required=reauth_required,
        score_min=70,
        score_max=90,
        next_run_at=next_run_at,
        credential_ciphertext=credential_ciphertext,
        running_run_id=running_run_id,
        created_at=created_at,
        updated_at=updated_at,
    )


def _run(run_id: str, account_id: str, started_at: str, **kwargs) -> HostedRunRecord:
    return HostedRunRecord(
        id=run_id,
        account_id=account_id,
        started_at=started_at,
        status=kwargs.pop("status", "completed"),
        **kwargs,
    )


def test_normalize_account_key():
    assert normalize_account_key("  Alice.User  ") == "alice.user"


def test_save_get_account_and_list_due_filters(tmp_path: Path):
    store = HostingStore(tmp_path / "hosting.db")
    due_early = _account(
        "due-early", next_run_at="2026-01-01T00:00:00+00:00"
    )
    due_late = _account("due-late", next_run_at="2026-01-01T01:00:00+00:00")
    disabled = _account(
        "disabled",
        enabled=False,
        next_run_at="2026-01-01T00:00:00+00:00",
    )
    reauth = _account(
        "reauth",
        reauth_required=True,
        next_run_at="2026-01-01T00:00:00+00:00",
    )
    running = _account(
        "running",
        running_run_id="run-1",
        next_run_at="2026-01-01T00:00:00+00:00",
    )
    future = _account("future", next_run_at="2026-01-02T00:00:00+00:00")
    no_schedule = _account("no-schedule", next_run_at=None)
    for record in [
        due_late,
        disabled,
        due_early,
        reauth,
        running,
        future,
        no_schedule,
    ]:
        store.save_account(record)

    loaded = store.get_account("due-early")
    assert loaded is not None
    assert loaded.id == "id-due-early"
    assert loaded.username == "DUE-EARLY"
    assert loaded.enabled is True
    assert loaded.reauth_required is False
    assert loaded.score_min == 70
    assert loaded.score_max == 90
    assert loaded.next_run_at == "2026-01-01T00:00:00+00:00"
    assert loaded.last_run_at is None
    assert loaded.last_run_status == ""
    assert loaded.last_run_total == 0
    assert loaded.credential_ciphertext == "cipher"
    assert loaded.created_at == "2025-12-31T00:00:00+00:00"
    assert store.get_account("missing") is None
    assert len(store.list_accounts()) == 7

    due = store.list_due_accounts("2026-01-01T00:30:00+00:00")
    assert [a.account_key for a in due] == ["due-early"]


def test_fernet_round_trip_and_no_plaintext_on_disk(tmp_path: Path):
    db_path = tmp_path / "hosting.db"
    store = HostingStore(db_path)
    payload = {"refresh_token": "secret-rt", "cookies": [{"name": "a"}]}

    ciphertext = store.encrypt_json(payload)
    assert "secret-rt" not in ciphertext
    assert store.decrypt_json(ciphertext) == payload

    store.save_account(
        _account("alice", credential_ciphertext=ciphertext)
    )
    raw = db_path.read_bytes()
    raw_wal = db_path.with_name(db_path.name + "-wal")
    if raw_wal.exists():
        raw += raw_wal.read_bytes()
    assert b"secret-rt" not in raw


def test_reopen_decrypts_existing_credential_and_key_file_mode(tmp_path: Path):
    db_path = tmp_path / "nested" / "hosting.db"
    store = HostingStore(db_path)
    token = store.encrypt_json({"refresh_token": "secret-rt"})
    store.save_account(_account("alice", credential_ciphertext=token))

    key_path = db_path.parent / "hosting.key"
    assert key_path.exists()
    assert stat.S_IMODE(os.stat(key_path).st_mode) == 0o600

    reopened = HostingStore(db_path)
    record = reopened.get_account("alice")
    assert record is not None
    assert reopened.decrypt_json(record.credential_ciphertext) == {
        "refresh_token": "secret-rt"
    }


def test_explicit_encryption_key_and_invalid_key(tmp_path: Path):
    # Generate a key through a separate store, then reuse explicitly.
    HostingStore(tmp_path / "a" / "h.db")
    key_bytes = (tmp_path / "a" / "hosting.key").read_bytes()
    store_b = HostingStore(
        tmp_path / "b" / "h.db",
        encryption_key="  " + key_bytes.decode() + "  ",
    )
    assert store_b.decrypt_json(
        store_b.encrypt_json({"refresh_token": "secret-rt"})
    ) == {"refresh_token": "secret-rt"}
    assert not (tmp_path / "b" / "hosting.key").exists()

    with pytest.raises(ValueError):
        HostingStore(tmp_path / "c" / "h.db", encryption_key="not-a-valid-key")


def test_delete_account_removes_runs_and_list_runs_limit_ordering(tmp_path: Path):
    store = HostingStore(tmp_path / "hosting.db")
    store.save_account(_account("alice", account_id="acct-1"))
    for i in range(25):
        store.create_run(
            _run(f"run-{i:02d}", "acct-1", f"2026-01-01T00:{i:02d}:00+00:00")
        )

    runs = store.list_runs("acct-1")
    assert len(runs) == 20
    assert [r.id for r in runs[:3]] == ["run-24", "run-23", "run-22"]
    assert len(store.list_runs("acct-1", limit=5)) == 5

    assert store.delete_account("alice") is True
    assert store.delete_account("alice") is False
    assert store.get_account("alice") is None
    assert store.list_runs("acct-1") == []


def test_create_get_finish_run_and_delete_runs(tmp_path: Path):
    store = HostingStore(tmp_path / "hosting.db")
    store.save_account(_account("alice", account_id="acct-1"))
    store.create_run(_run("run-1", "acct-1", "2026-01-01T00:00:00+00:00", status="running"))

    run = store.get_run("run-1")
    assert run is not None
    assert run.finished_at is None
    assert run.status == "running"
    assert run.total == 0
    assert run.message == ""
    assert store.get_run("missing") is None

    finished = HostedRunRecord(
        id="run-1",
        account_id="acct-1",
        started_at="2026-01-01T00:00:00+00:00",
        finished_at="2026-01-01T00:01:00+00:00",
        status="completed",
        total=3,
        succeeded=2,
        failed=1,
        skipped=0,
        message="done",
    )
    store.finish_run(finished)
    loaded = store.get_run("run-1")
    assert loaded == finished

    store.delete_runs("acct-1")
    assert store.get_run("run-1") is None


def test_update_existing_account_preserves_id_and_created_at(tmp_path: Path):
    store = HostingStore(tmp_path / "hosting.db")
    original = _account(
        "alice",
        account_id="original-id",
        created_at="2025-01-01T00:00:00+00:00",
    )
    store.save_account(original)

    updated = _account(
        "alice",
        account_id="replacement-id",
        created_at="2026-06-06T00:00:00+00:00",
        updated_at="2026-01-02T00:00:00+00:00",
        enabled=False,
    )
    updated.score_min = 10
    updated.score_max = 20
    store.save_account(updated)

    loaded = store.get_account("alice")
    assert loaded is not None
    assert loaded.id == "original-id"
    assert loaded.created_at == "2025-01-01T00:00:00+00:00"
    assert loaded.enabled is False
    assert loaded.score_min == 10
    assert loaded.score_max == 20
    assert loaded.updated_at == "2026-01-02T00:00:00+00:00"
    assert len(store.list_accounts()) == 1
