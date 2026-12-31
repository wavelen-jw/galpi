from contextlib import contextmanager
import os
from uuid import uuid4

import pytest

from galpi import model_usage, pg_backup
from galpi.backend.store import Store
from galpi.pg_primary import initialize
from galpi.pg_transfer import postgres, statement
from tests.galpi.test_storage import populate, check

pytestmark = pytest.mark.skipif(
    os.getenv("GALPI_TEST_PG") != "1", reason="disposable PostgreSQL only"
)


@contextmanager
def restored_store(root, tmp_path, monkeypatch):
    """Restore into a fresh test database. Retain the same isolated server."""
    backup = tmp_path / "snapshot"
    receipt = pg_backup.backup(root, backup, saved_only=True)
    target = "restore_" + uuid4().hex
    with postgres() as admin, monkeypatch.context() as patch:
        admin.autocommit = True
        admin.execute(statement("CREATE DATABASE {}", target))
        try:
            patch.setenv("PGDATABASE", target)
            with postgres() as fresh:
                fresh.execute("CREATE EXTENSION pg_trgm")
            dest = tmp_path / "restored"
            pg_backup.restore(backup, dest, receipt)
            yield Store(dest / "work")
        finally:
            admin.execute(statement("DROP DATABASE {} WITH (FORCE)", target))


def test_restore_native_database_and_reconnect(tmp_path, monkeypatch):
    src = tmp_path / "work"
    ns = "galpi_backup" + uuid4().hex
    target = "restore_" + uuid4().hex
    link = tmp_path / "link"
    link.mkdir()
    (link / "private.json").write_text('{"token":"fixture"}')
    (link / "room").write_bytes(b"one edit")
    backup = tmp_path / "snapshot"
    with postgres() as admin:
        initialize(src, admin, ns)
        populate(src)
        admin.autocommit = True
        admin.execute(statement("CREATE DATABASE {}", target))
        try:
            store = Store(src)
            with store.db() as db:
                row = model_usage.Settings().row("2026-12", "a"*32, "solar", dict(input_tokens=5, output_tokens=3))
                db.pg.execute(model_usage.UPSERT, row)
                pid = db.execute("SELECT pg_backend_pid()").fetchone()[0]
            assert admin.execute(
                "SELECT pg_terminate_backend(%s, 3000)", (pid,)
            ).fetchone()[0]
            check(store)
            with pytest.raises(ValueError, match="stop_web"):
                pg_backup.backup(src, backup, [link])
            with stalled_client(monkeypatch, tmp_path, "pg_dump"):
                with pytest.raises(TimeoutError, match="pg_dump"):
                    pg_backup.backup(src, backup, [link], quiesced=True)
            assert not backup.exists()
            digest = pg_backup.backup(src, backup, [link], quiesced=True)
            with pytest.raises(ValueError, match="unused_schema"):
                pg_backup.restore(backup, tmp_path / "conflict", digest)
            with pytest.raises(ValueError, match="snapshot_mismatch"):
                pg_backup.restore(backup, tmp_path / "corrupt", "wrong")
            monkeypatch.setenv("PGDATABASE", target)
            with postgres() as fresh:
                fresh.execute("CREATE EXTENSION pg_trgm")
            dest = tmp_path / "restored"
            with stalled_client(monkeypatch, tmp_path, "pg_restore"):
                with pytest.raises(TimeoutError, match="pg_restore"):
                    pg_backup.restore(backup, dest, digest)
            assert not dest.exists()
            assert pg_backup.checksum(backup / "manifest.json") == digest
            pg_backup.restore(backup, dest, digest)
            assert (dest / "link/0/private.json").read_bytes() == (
                link / "private.json"
            ).read_bytes()
            restored = Store(dest / "work")
            assert restored.objects == dest / "work"
            assert restored.connections.marker["schema"] == ns
            assert (restored.root / ".galpi-primary").is_file()
            check(restored)
            with restored.db() as db:
                assert db.execute("SELECT month,model,calls,total_tokens FROM galpi_model_usage").fetchall() == [
                    ("2026-12", "solar", 1, 8)]
                assert not db.execute("SELECT 1 FROM settings WHERE name='galpi.solar.reconcile'").fetchone()
            assert (dest / "link/0/room").read_bytes() == b"one edit"
            (backup / "link/0/room").write_bytes(b"invalid")
            with pytest.raises(ValueError, match="snapshot_mismatch"):
                pg_backup.restore(backup, tmp_path / "invalid", digest)
            assert not (tmp_path / "invalid").exists()
        finally:
            admin.execute(statement("DROP DATABASE {} WITH (FORCE)", target))
            admin.execute(statement("DROP SCHEMA {} CASCADE", ns))


def test_online_snapshot_keeps_saved_data_without_reactivating_rooms(
    tmp_path, monkeypatch
):
    import json
    from galpi import pg_search

    src = tmp_path / "work"
    ns = "galpi_online" + uuid4().hex
    target = "restore_" + uuid4().hex
    backup = tmp_path / "saved"
    with postgres() as admin:
        initialize(src, admin, ns)
        populate(src)
        admin.autocommit = True
        admin.execute(statement("CREATE DATABASE {}", target))
        try:
            store = Store(src)
            pg_search.install(store)
            with store.db() as db:
                db.execute("INSERT INTO turns(id,status) VALUES('stopped','running')")
                db.execute("INSERT INTO run_leases(turn,worker,expires,cancelled) VALUES('stopped','web',1,1)")
            with store.db() as db:
                db.execute(
                    "INSERT INTO settings VALUES('work.account-session.old','test')"
                )
                db.execute(
                    "INSERT INTO team_rooms(doc,base,room,reservation) VALUES('test','saved','live','one')"
                )
                db.execute("INSERT INTO team_panels(seat,sid) VALUES('member','panel')")
                db.execute("INSERT INTO team_room_access VALUES('live','member','grant','participant')")
                db.execute("INSERT INTO settings VALUES('galpi.guest.test','example')")
            with pytest.raises(ValueError, match="missing_link"):
                pg_backup.backup(src, backup)
            with pytest.raises(ValueError, match="choose_one"):
                pg_backup.backup(src, backup, [src], saved_only=True)
            receipt = pg_backup.backup(src, backup, saved_only=True)
            assert json.loads((backup / "scope.json").read_text())["scope"] == "saved"
            with store.db() as db:
                assert db.execute("SELECT room FROM team_rooms").fetchone()[0] == "live"
            monkeypatch.setenv("PGDATABASE", target)
            with postgres() as fresh:
                fresh.execute("CREATE EXTENSION pg_trgm")
                fresh.execute("CREATE EXTENSION vector")
            dest = tmp_path / "restored"
            pg_backup.restore(backup, dest, receipt)
            restored = Store(dest / "work")
            check(restored)
            with restored.db() as db:
                assert db.execute("SELECT status FROM turns WHERE id='stopped'").fetchone()[0] == "cancelled"
                assert not db.execute("SELECT * FROM team_rooms").fetchone()
                assert not db.execute("SELECT * FROM team_room_access").fetchone()
                assert not db.execute("SELECT value FROM settings WHERE name='galpi.guest.test'").fetchone()
                assert not db.execute("SELECT * FROM team_panels").fetchone()
                assert not db.execute(
                    "SELECT 1 FROM settings WHERE name='work.account-session.old'"
                ).fetchone()
                assert db.execute("SELECT contract FROM vector_meta").fetchone()
        finally:
            admin.execute(statement("DROP DATABASE {} WITH (FORCE)", target))
            admin.execute(statement("DROP SCHEMA {} CASCADE", ns))

def test_restoring_solar_ledger_preserves_holds_but_requires_reconciliation(tmp_path, monkeypatch, solar_store):
    from galpi.core.solar import _Budget, ProviderProblem

    src = solar_store
    original = _Budget(tmp_path / "meter", 0.1)
    hold = original.reserve(200, 300, (2, 4))
    with restored_store(src, tmp_path, monkeypatch) as store:
        monkeypatch.setenv("GALPI_SOLAR_STORE", str(store.root))
        with pytest.raises(ProviderProblem, match="solar_budget_reconciliation_required"):
            _Budget(tmp_path / "restored-meter", 0.1)
        with store.db() as db:
            assert db.execute("SELECT micro_usd FROM galpi_solar_ceiling").fetchone()[0] == 100000
            assert tuple(db.execute("SELECT id,micro_usd,measured FROM galpi_solar_spend").fetchone()) == (hold, 1600, False)
    # The source continues to use its own current accounting.
    assert original.reserve(1, 1, (2, 4)) > hold


@pytest.mark.parametrize("name", ["pg_dump", "pg_restore"])
def test_client_uses_configured_directory_and_only_database_settings(name, monkeypatch, tmp_path):
    from unittest.mock import Mock

    run = Mock()
    monkeypatch.setattr(pg_backup.subprocess, "run", run)
    monkeypatch.delenv("GALPI_TEST_PG")
    monkeypatch.setenv("GALPI_PG_BIN", str(tmp_path))
    monkeypatch.setenv("PATH", ".")
    monkeypatch.setenv("GALPI_WORK_DATA", "unrelated")
    monkeypatch.setenv("PG_UNRELATED", "unrelated")
    monkeypatch.setenv("PGSERVICEFILE", str(tmp_path / "service"))
    monkeypatch.setenv("PGSSLMODE", "verify-full")
    pg_backup._run_client(name, ["-w"])
    run.assert_called_once()
    assert run.call_args.args == ([str(tmp_path / name), "-w"],)
    assert run.call_args.kwargs["check"] is True
    env = run.call_args.kwargs["env"]
    assert env["PATH"] == "/usr/bin:/bin"
    for key in ("PGHOST", "PGDATABASE", "PGSERVICEFILE", "PGSSLMODE"):
        assert env[key] == os.environ[key]
    assert "GALPI_WORK_DATA" not in env and "PG_UNRELATED" not in env


@pytest.mark.parametrize("directory", ["", ".", "relative/bin"])
def test_client_rejects_relative_installation(directory, monkeypatch):
    monkeypatch.setenv("GALPI_TEST_PG_BIN", directory)
    with pytest.raises(ValueError, match="absolute_pg_bin_required"):
        pg_backup._run_client("pg_dump", ["-w"])


@contextmanager
def stalled_client(monkeypatch, tmp_path, name):
    client = tmp_path / name
    client.write_text("#!/bin/sh\nexec /bin/sleep 20\n")
    client.chmod(0o700)
    with monkeypatch.context() as patch:
        patch.setenv("GALPI_TEST_PG_BIN", str(tmp_path))
        patch.setenv("GALPI_" + name.upper() + "_TIMEOUT", "1")
        yield


@pytest.mark.parametrize("limit", ["0", "-1", "604801", "nan"])
def test_no_unbounded_client(monkeypatch, limit):
    monkeypatch.setenv("GALPI_PG_DUMP_TIMEOUT", limit)
    with pytest.raises(ValueError):
        pg_backup._run_client("pg_dump", ["-w"])
