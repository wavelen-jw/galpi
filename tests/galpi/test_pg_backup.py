import os
from uuid import uuid4

import pytest

from galpi import pg_backup
from galpi.backend.objects import externalize
from galpi.backend.store import Store
from galpi.pg_primary import promote
from galpi.pg_transfer import postgres, statement
from tests.galpi.test_storage import populate, check

pytestmark = pytest.mark.skipif(
    os.getenv("GALPI_TEST_PG") != "1", reason="disposable PostgreSQL only"
)


def test_restore_native_database_and_reconnect(tmp_path, monkeypatch):
    src = tmp_path / "work"
    assert externalize(populate(src)) == 1
    ns = "galpi_backup" + uuid4().hex
    target = "restore_" + uuid4().hex
    link = tmp_path / "link"
    link.mkdir()
    (link / "private.json").write_text('{"token":"fixture"}')
    backup = tmp_path / "snapshot"
    with postgres() as admin:
        promote(src, admin, ns)
        admin.autocommit = True
        admin.execute(statement("CREATE DATABASE {}", target))
        try:
            store = Store(src)
            with store.db() as db:
                pid = db.execute("SELECT pg_backend_pid()").fetchone()[0]
            assert admin.execute(
                "SELECT pg_terminate_backend(%s, 3000)", (pid,)
            ).fetchone()[0]
            check(store)
            with pytest.raises(ValueError, match="stop_web"):
                pg_backup.backup(src, backup, [link])
            digest = pg_backup.backup(src, backup, [link], quiesced=True)
            with pytest.raises(ValueError, match="unused_schema"):
                pg_backup.restore(backup, tmp_path / "conflict", digest)
            with pytest.raises(ValueError, match="snapshot_mismatch"):
                pg_backup.restore(backup, tmp_path / "corrupt", "wrong")
            monkeypatch.setenv("PGDATABASE", target)
            with postgres() as fresh:
                fresh.execute("CREATE EXTENSION pg_trgm")
            dest = tmp_path / "restored"
            pg_backup.restore(backup, dest, digest)
            assert (dest / "link/0/private.json").read_bytes() == (
                link / "private.json"
            ).read_bytes()
            restored = Store(dest / "work")
            assert restored.objects == dest / "work"
            assert not (restored.root / "chat.sqlite").exists()
            check(restored)
        finally:
            admin.execute(statement("DROP DATABASE {} WITH (FORCE)", target))
            admin.execute(statement("DROP SCHEMA {} CASCADE", ns))


def test_online_snapshot_keeps_saved_data_without_reactivating_rooms(
    tmp_path, monkeypatch
):
    import json
    from galpi import pg_search

    src = tmp_path / "work"
    assert externalize(populate(src)) == 1
    ns = "galpi_online" + uuid4().hex
    target = "restore_" + uuid4().hex
    backup = tmp_path / "saved"
    with postgres() as admin:
        promote(src, admin, ns)
        admin.autocommit = True
        admin.execute(statement("CREATE DATABASE {}", target))
        try:
            store = Store(src)
            pg_search.install(store)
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
