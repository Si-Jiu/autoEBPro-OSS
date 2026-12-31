import concurrent.futures
import os
import sqlite3
import stat
import threading
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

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


def _raw_db_bytes(db_path: Path) -> bytes:
    raw = b""
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(db_path) + suffix)
        if path.exists():
            raw += path.read_bytes()
    return raw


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
    assert [r.id for r in store.list_running_runs()] == ["run-1"]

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
    assert store.list_running_runs() == []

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


def test_existing_loose_key_file_rejected_and_unsafe_key_paths_rejected(
    tmp_path: Path,
):
    data_dir = tmp_path / "weak"
    data_dir.mkdir(mode=0o700)
    key_path = data_dir / "hosting.key"
    key = Fernet.generate_key()
    key_path.write_bytes(key)
    for weak_mode in (0o640, 0o604, 0o644):
        os.chmod(key_path, weak_mode)
        with pytest.raises(ValueError, match="insecure permissions"):
            HostingStore(data_dir / "hosting.db")
        assert stat.S_IMODE(os.stat(key_path).st_mode) == weak_mode

    os.chmod(key_path, 0o600)
    store = HostingStore(data_dir / "hosting.db")
    token = store.encrypt_json({"refresh_token": "secret-rt"})
    assert HostingStore(data_dir / "hosting.db").decrypt_json(token) == {
        "refresh_token": "secret-rt"
    }

    target = tmp_path / "real.key"
    target.write_bytes(Fernet.generate_key())
    os.chmod(target, 0o600)
    link_dir = tmp_path / "symlink"
    link_dir.mkdir(mode=0o700)
    (link_dir / "hosting.key").symlink_to(target)
    with pytest.raises(ValueError):
        HostingStore(link_dir / "hosting.db")

    bad_dir = tmp_path / "bad"
    bad_dir.mkdir(mode=0o700)
    bad_key = bad_dir / "hosting.key"
    bad_key.write_bytes(b"not-a-key")
    os.chmod(bad_key, 0o600)
    with pytest.raises(ValueError):
        HostingStore(bad_dir / "hosting.db")


def test_data_dir_db_sidecar_permissions_and_unrelated_files_untouched(
    tmp_path: Path,
):
    data_dir = tmp_path / "data"
    db_path = data_dir / "hosting.db"
    store = HostingStore(db_path)
    assert stat.S_IMODE(os.stat(data_dir).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(db_path).st_mode) == 0o600

    other = data_dir / "unrelated.txt"
    other.write_text("keep me")
    os.chmod(other, 0o644)

    ext = sqlite3.connect(db_path)
    try:
        ext.execute("CREATE TABLE IF NOT EXISTS external_marker (x INTEGER)")
        ext.commit()
        sidecars = [
            Path(str(db_path) + suffix) for suffix in ("-wal", "-shm")
        ]
        for sidecar in sidecars:
            assert sidecar.exists()
            os.chmod(sidecar, 0o644)
        store.save_account(_account("alice"))
        for sidecar in sidecars:
            assert stat.S_IMODE(os.stat(sidecar).st_mode) == 0o600
    finally:
        ext.close()

    os.chmod(db_path, 0o644)
    HostingStore(db_path)
    assert stat.S_IMODE(os.stat(db_path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(other).st_mode) == 0o644


def test_delete_account_erases_deleted_credentials_from_disk(tmp_path: Path):
    db_path = tmp_path / "hosting.db"
    store = HostingStore(db_path)
    ciphertext = store.encrypt_json({"refresh_token": "secret-rt"})
    marker = "DELETE-MARKER-credential-12345"
    store.save_account(
        _account("alice", account_id="acct-1", credential_ciphertext=ciphertext)
    )
    store.save_account(
        _account("bob", account_id="acct-2", credential_ciphertext=marker)
    )

    before = _raw_db_bytes(db_path)
    assert ciphertext.encode() in before
    assert marker.encode() in before
    assert b"secret-rt" not in before

    assert store.delete_account("alice") is True
    assert store.delete_account("bob") is True
    after = _raw_db_bytes(db_path)
    assert ciphertext.encode() not in after
    assert marker.encode() not in after
    assert b"secret-rt" not in after
    assert store.list_accounts() == []


def test_concurrent_initialization_converges_on_one_key(tmp_path: Path):
    db_path = tmp_path / "data" / "hosting.db"
    workers = 6
    barrier = threading.Barrier(workers)

    def make_token(index: int) -> tuple[int, str]:
        barrier.wait()
        store = HostingStore(db_path)
        return index, store.encrypt_json({"worker": index})

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(make_token, range(workers)))

    key_path = db_path.parent / "hosting.key"
    assert stat.S_IMODE(os.stat(key_path).st_mode) == 0o600
    store = HostingStore(db_path)
    for index, token in results:
        assert store.decrypt_json(token) == {"worker": index}
    assert not [
        path for path in db_path.parent.iterdir() if path.name.endswith(".tmp")
    ]


def test_preexisting_data_dir_tightened_and_unsafe_dirs_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    base = tmp_path / "base"
    base.mkdir()
    os.chmod(base, 0o755)
    data_dir = base / "pre"
    data_dir.mkdir()
    os.chmod(data_dir, 0o755)

    HostingStore(data_dir / "hosting.db")
    assert stat.S_IMODE(os.stat(data_dir).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(base).st_mode) == 0o755

    nested = base / "a" / "b"
    HostingStore(nested / "hosting.db")
    assert stat.S_IMODE(os.stat(base / "a").st_mode) == 0o700
    assert stat.S_IMODE(os.stat(nested).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(base).st_mode) == 0o755

    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        HostingStore(link / "hosting.db")

    file_parent = tmp_path / "notadir"
    file_parent.write_text("x")
    with pytest.raises(ValueError):
        HostingStore(file_parent / "hosting.db")

    other_dir = tmp_path / "other-owned"
    other_dir.mkdir()
    real_geteuid = os.geteuid
    monkeypatch.setattr(os, "geteuid", lambda: real_geteuid() + 1)
    with pytest.raises(ValueError, match="owned"):
        HostingStore(other_dir / "hosting.db")


def test_symlink_db_path_rejected(tmp_path: Path):
    target = tmp_path / "target.db"
    target.write_bytes(b"")
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)
    link = data_dir / "hosting.db"
    link.symlink_to(target)
    with pytest.raises(ValueError, match="not a regular file"):
        HostingStore(link)


def test_delete_account_retries_through_concurrent_reader_and_erases(
    tmp_path: Path,
):
    db_path = tmp_path / "hosting.db"
    store = HostingStore(db_path)
    ciphertext = store.encrypt_json({"refresh_token": "secret-rt"})
    marker = "CONCURRENT-DELETE-MARKER-98765"
    store.save_account(_account("alice", credential_ciphertext=ciphertext))
    store.save_account(_account("bob", credential_ciphertext=marker))

    snapshot_ready = threading.Event()

    def hold_reader() -> None:
        reader = sqlite3.connect(db_path, timeout=5.0)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM hosted_accounts").fetchone()
            snapshot_ready.set()
            time.sleep(0.3)
            reader.commit()
        finally:
            reader.close()

    thread = threading.Thread(target=hold_reader)
    thread.start()
    assert snapshot_ready.wait(2.0)
    started = time.monotonic()
    try:
        assert store.delete_account("alice") is True
    finally:
        thread.join()
    assert time.monotonic() - started >= 0.2
    assert store.delete_account("bob") is True

    raw = _raw_db_bytes(db_path)
    assert ciphertext.encode() not in raw
    assert marker.encode() not in raw
    assert b"secret-rt" not in raw


def test_delete_account_raises_when_erasure_times_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import app.hosting_store as hosting_store_module

    monkeypatch.setattr(hosting_store_module, "_COMPACTION_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(hosting_store_module, "_COMPACTION_RETRY_SECONDS", 0.02)

    db_path = tmp_path / "hosting.db"
    store = HostingStore(db_path)
    store.save_account(
        _account("alice", credential_ciphertext="STUBBORN-DELETE-MARKER")
    )

    snapshot_ready = threading.Event()
    release_reader = threading.Event()

    def hold_reader() -> None:
        reader = sqlite3.connect(db_path, timeout=5.0)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM hosted_accounts").fetchone()
            snapshot_ready.set()
            release_reader.wait(5.0)
            reader.commit()
        finally:
            reader.close()

    thread = threading.Thread(target=hold_reader)
    thread.start()
    assert snapshot_ready.wait(2.0)
    try:
        with pytest.raises(RuntimeError, match="did not complete"):
            store.delete_account("alice")
    finally:
        release_reader.set()
        thread.join()
    assert store.get_account("alice") is None


def test_same_process_store_readers_do_not_block_erasure(tmp_path: Path):
    db_path = tmp_path / "hosting.db"
    store = HostingStore(db_path)
    marker = "SAME-PROCESS-READER-DELETE-MARKER"
    store.save_account(_account("alice", credential_ciphertext=marker))
    reader_store = HostingStore(db_path)
    stop = threading.Event()

    def reader_loop() -> None:
        while not stop.is_set():
            reader_store.list_accounts()
            time.sleep(0.001)

    thread = threading.Thread(target=reader_loop)
    thread.start()
    try:
        assert store.delete_account("alice") is True
    finally:
        stop.set()
        thread.join(timeout=5.0)
    assert marker.encode() not in _raw_db_bytes(db_path)


def test_unsafe_sidecar_files_rejected(tmp_path: Path):
    db_path = tmp_path / "hosting.db"
    store = HostingStore(db_path)
    target = tmp_path / "target"
    target.write_text("")
    os.chmod(target, 0o600)

    wal_path = Path(str(db_path) + "-wal")
    wal_path.symlink_to(target)
    with pytest.raises(ValueError, match="WAL"):
        store._restrict_db_files()
    wal_path.unlink()

    if hasattr(os, "mkfifo"):
        os.mkfifo(wal_path)
        with pytest.raises(ValueError, match="WAL"):
            store._restrict_db_files()
