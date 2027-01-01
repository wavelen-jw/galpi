"""Shared Galpi storage, readiness and scheduler election in the disposable PG cluster."""

import shutil

import pytest

from galpi import pg_backup, storage
from galpi.backend.materials import ingest
from galpi.backend.objects import VOLUME_FILE, VOLUME_KEY, collect, draft_bytes, root_for
from galpi.backend.postgres import Primary, StorageUnavailable
from galpi.backend.store import Store, digest
from tests.galpi.test_checkpoints import browsers, draft, meta, put, site, transport
from tests.galpi.test_storage import populate


def test_shared_mount_for_separate_web_roots_and_snapshot(tmp_path, monkeypatch):
    local = tmp_path / "work"
    populate(local)
    (local / ".galpi").write_text("test-work-identity")
    mount = tmp_path / "mounted"
    mount.mkdir()
    for area in ("files", "drafts"):
        (local / area).rename(mount / area)
    peer = tmp_path / "peer"
    peer.mkdir()
    shutil.copyfile(local / ".galpi-primary", peer / ".galpi-primary")
    monkeypatch.setenv("GALPI_OBJECT_ROOT", str(mount))
    first, second = Store(local), Store(peer)
    first.check_ready()
    second.check_ready()
    assert first.objects == second.objects == mount
    assert storage.usage(local)["owners"]["user"]["original_bytes"] > 0
    with pytest.raises(ValueError, match="unset_object_root"):
        storage.relocate(local, tmp_path / "new")
    with pytest.raises(ValueError, match="unset_object_root"):
        pg_backup.restore(tmp_path / "unused", tmp_path / "new", "")
    backup = tmp_path / "snapshot"
    pg_backup.backup(local, backup, saved_only=True)
    assert (backup / "work/files" / digest(b"original preserved")).read_bytes() == b"original preserved"
    monkeypatch.delenv("GALPI_OBJECT_ROOT")
    with pytest.raises(RuntimeError, match="object_storage_unavailable"):
        Store(local)
    with first.file_db() as db:
        assert root_for(db) == mount
        assert draft_bytes(db, 16, digest(b"saved checkpoint")) == b"saved checkpoint"
    data = b"shared file"
    ingest(second, "user", "shared.txt", data, defer_vectors=True)
    assert (first.file_dir / digest(data)).read_bytes() == data


def test_no_fallback_or_automatic_provisioning(tmp_path, monkeypatch):
    store = Store(tmp_path / "work")
    other = Store(tmp_path / "unrelated")
    for path in (tmp_path / "missing", other.objects):
        monkeypatch.setenv("GALPI_OBJECT_ROOT", str(path))
        with pytest.raises(RuntimeError, match="object_storage_unavailable"):
            Store(store.root)
    assert not (tmp_path / "missing").exists()
    link = tmp_path / "linked"
    link.symlink_to(store.objects)
    for name in ("", "relative", str(link)):
        monkeypatch.setenv("GALPI_OBJECT_ROOT", name)
        with pytest.raises(RuntimeError, match="invalid_object_root"):
            Store(store.root)
    public = tmp_path / "dist" / "public"
    public.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GALPI_OBJECT_ROOT", str(public))
    with pytest.raises(RuntimeError, match="invalid_object_root"):
        Store(store.root)
    monkeypatch.setenv("GALPI_OBJECT_ROOT", str(store.objects))
    with store.db() as db:
        db.execute("DELETE FROM settings WHERE name=?", (VOLUME_KEY,))
    with pytest.raises(RuntimeError, match="object_volume_marker_required"):
        Store(store.root)
    with pytest.raises(StorageUnavailable):
        store.check_ready()
    monkeypatch.delenv("GALPI_OBJECT_ROOT")
    Store(store.root).check_ready()


def test_ready_rejects_missing_volume_and_recovers(tmp_path):
    store = Store(tmp_path / "work")
    store.check_ready()
    marker = store.file_dir / VOLUME_FILE
    saved = marker.read_bytes()
    marker.unlink()
    with pytest.raises(StorageUnavailable):
        store.check_ready()
    marker.write_bytes(saved)
    store.check_ready()
    path = store.objects / "drafts"
    path.rename(tmp_path / "drafts")
    with pytest.raises(StorageUnavailable):
        store.check_ready()
    (tmp_path / "drafts").rename(path)
    store.check_ready()
    with store.db() as db:
        db.pg.execute("SET default_transaction_read_only=on")
    with pytest.raises(StorageUnavailable):
        store.check_ready()


def test_detached_mount_blocks_draft_publication_and_cleanup(draft, monkeypatch):
    client, bridge, session = draft
    monkeypatch.setenv("GALPI_OBJECT_ROOT", str(bridge.store.objects))
    store = Store(bridge.store.root)
    monkeypatch.setattr(bridge, "store", store)
    blob = transport("shared checkpoint")
    session.released = session.current
    request = meta(session, blob)
    drafts = store.objects / "drafts"
    old = drafts / digest(b"retired checkpoint")
    old.write_bytes(b"retired checkpoint")
    with store.db() as db:
        db.execute("INSERT INTO retired_objects(area,key) VALUES ('drafts',?)", (old.name,))
    marker = store.file_dir / VOLUME_FILE
    saved = marker.read_bytes()
    marker.unlink()
    rejected = put(client, request, blob)
    assert rejected.status_code == 503 and rejected.json()["detail"] == "storage_unavailable"
    collect(store)
    assert old.exists() and not (drafts / digest(blob)).exists()
    with store.db() as db:
        assert db.execute("SELECT head FROM galpi_desk WHERE slot=?", (request["slot"],)).fetchone()[0] is None
        assert db.execute("SELECT 1 FROM retired_objects WHERE key=?", (old.name,)).fetchone()
    marker.write_bytes(saved)
    result = put(client, request, blob)
    assert result.json()["version"] and (drafts / digest(blob)).read_bytes() == blob
    collect(store)
    assert not old.exists()


def test_scheduler_election_releases_on_disconnect_and_is_schema_scoped(tmp_path):
    first, second = Store(tmp_path / "work"), Store(tmp_path / "work")
    other = Store(tmp_path / "separate")
    with first.scheduler_lock() as leader, other.scheduler_lock() as unrelated:
        assert leader is not None and unrelated is not None
        with second.scheduler_lock() as blocked:
            assert blocked is None
        with first.db() as db:
            assert db.pg is not leader
        leader.close()
        with second.scheduler_lock() as replacement:
            assert replacement is not None
    with first.scheduler_lock() as after:
        assert after is not None


def test_reject_misconfigured_pool_budget(monkeypatch):
    monkeypatch.setenv("GALPI_PG_POOL", "8")
    assert Primary({}).capacity == 8
    monkeypatch.setenv("GALPI_PG_PROCESSES", "4")
    with pytest.raises(ValueError, match="invalid_pg_pool_budget"):
        Primary({})
    monkeypatch.setenv("GALPI_PG_BUDGET", "32")
    assert Primary({}).capacity == 8
    monkeypatch.setenv("GALPI_PG_BUDGET", "31")
    with pytest.raises(ValueError, match="pg_pool_budget_exceeded"):
        Primary({})
    monkeypatch.setenv("GALPI_PG_PROCESSES", "0")
    with pytest.raises(ValueError, match="invalid_pg_pool_budget"):
        Primary({})


def test_preview_excludes_work_mount_and_counts_both_pools(tmp_path, monkeypatch):
    member, archive = tmp_path / "work", tmp_path / "preview"
    Store(member)
    Store(archive)
    monkeypatch.setenv("CHATNEXT_DATA", str(archive))
    monkeypatch.setenv("GALPI_WORK_DATA", str(member))
    monkeypatch.setenv("GALPI_OBJECT_ROOT", str(member))
    monkeypatch.setenv("GALPI_PG_POOL", "8")
    monkeypatch.setenv("GALPI_PG_PROCESSES", "2")
    monkeypatch.setenv("GALPI_PG_BUDGET", "31")
    with pytest.raises(ValueError, match="pg_pool_budget_exceeded"):
        Store(member)
    monkeypatch.setenv("GALPI_PG_BUDGET", "32")
    work, preview = Store(member), Store(archive)
    assert work.objects == member and preview.objects == archive
    assert work.file_volume != preview.file_volume
    work.check_ready()
    preview.check_ready()
