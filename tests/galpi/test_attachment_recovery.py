"""Attachment outage boundaries using synthetic inputs in isolated_postgres.sh."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4

import pytest

from tests.galpi.test_accounts import browsers, register, login, site, SECOND, LUNA
from galpi.backend.store import now

FILES = LUNA + "/files"
SEND = LUNA + "/chats/new/once/send"
DATA = b"synthetic check"
HEADERS = {"X-Filename":"check.txt", "X-Reuse-Identical":"1", "X-Library-Delta":"1"}


def put(client, data=DATA):
    return client.post(FILES, headers=HEADERS, content=data)


def send(client, sid, key):
    return client.post(SEND, headers=key, json=dict(text="자료 확인", model="luna", files=[sid],
                                                  approve=True, use_attached=True, auto_tools=True))


def receipt():
    return {"X-Galpi-Request": f"{now()}-{uuid4().hex}"}


@contextmanager
def offline(store):
    folder = store.file_dir
    alternate = folder.with_name("detached")
    folder.rename(alternate)
    try:
        yield
        assert not folder.exists()
    finally:
        alternate.rename(folder)


def test_down_store_refuses_admission_but_preserves_accepted_receipt(browsers, site):
    c, other = browsers(), browsers()
    register(c)
    register(other, SECOND)
    sid = put(c).json()["id"]
    key, new = receipt(), receipt()
    original = send(c, sid, key)
    original.raise_for_status()
    assert len(site.models[0].inputs) == 1
    with offline(c.web.work.state.store):
        assert send(other, sid, receipt()).status_code == 404
        assert send(c, sid, key).headers["X-Galpi-Chat"] == original.headers["X-Galpi-Chat"]
        assert send(c, sid, new).status_code == 503
        assert len(c.get(LUNA + "/chats").json()) == 1
        assert len(site.models[0].inputs) == 1
    accepted = send(c, sid, new)
    accepted.raise_for_status()
    assert send(c, sid, new).headers["X-Galpi-Turn"] == accepted.headers["X-Galpi-Turn"]
    assert len(site.models[0].inputs) == len(c.get(LUNA+"/chats").json()) == 2


def test_unavailable_upload_no_revision_or_partial_write(browsers):
    c = browsers()
    register(c)
    original = put(c).json()["id"]
    store = c.web.work.state.store
    with offline(store):
        for data in (DATA, DATA+b"new"):
            r = put(c, data)
            assert r.status_code == 503
            assert r.json()["detail"] == "attachment_storage_unavailable"
        assert [doc["id"] for doc in c.get(FILES).json()] == [original]
    assert put(c).json()["id"] == original
    assert put(c, DATA+b"new").json()["doc"]["version"] == 2


@pytest.mark.parametrize("size", [15, 131072])
@pytest.mark.parametrize("damage", ["missing", "truncated", "changed"])
def test_retry_repairs_exact_bytes_without_new_version_or_approval(browsers, size, damage):
    c, peer, other = browsers(), browsers(), browsers()
    login(peer, register(c))
    register(other, SECOND)
    data = DATA.ljust(size, b" ")
    sid = put(c, data).json()["id"]
    path = c.web.work.state.store.file_dir / sha256(data).hexdigest()
    url = FILES + "/" + sid
    c.put(url+"/permission", json={"enabled":False}).raise_for_status()
    if damage == "missing":
        path.unlink()
    else:
        path.write_bytes(data[:-1] if damage == "truncated" else b"x"+data[1:])
    assert other.get(url+"/download").status_code == 404
    assert send(c, sid, receipt()).status_code == 403
    for headers in ({}, {"Range":"bytes=0-2"}):
        result = c.get(url + "/download", headers=headers)
        assert result.status_code == 503
        assert not result.content
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda client: put(client, data).json(), (c, peer)))
    assert [(row["id"] == sid, row["added"]) for row in responses] == [(True, False)]*2
    row, = c.get(FILES).json()
    assert row["id"] == sid and row["version"] == 1 and not row["approved"]
    assert path.read_bytes() == c.get(url+"/download").content == data
    assert send(c, sid, receipt()).status_code == 403
    assert other.get(url+"/download").status_code == 404


def test_corrupted_original_is_not_sent_to_provider(browsers, site):
    c = browsers()
    register(c)
    sid = put(c).json()["id"]
    path = c.web.work.state.store.file_dir / sha256(DATA).hexdigest()
    path.write_bytes(b"x"+DATA[1:])
    key = receipt()
    response = send(c, sid, key)
    assert response.status_code == 503
    assert not site.models[0].inputs
    assert not c.get(LUNA+"/chats").json()
    assert put(c).json()["id"] == sid
    send(c, sid, key).raise_for_status()
    assert len(site.models[0].inputs) == 1


def test_failed_delete_keeps_committed_bytes_until_retirement(browsers, monkeypatch):
    from galpi.backend.objects import collect
    from galpi.backend.postgres import Session, StorageUnavailable

    c = browsers()
    register(c)
    sid = put(c).json()["id"]
    store = c.web.work.state.store
    url = FILES + "/" + sid
    h = sha256(DATA).hexdigest()
    obj = store.file_dir / h
    execute = Session.execute

    def stop():
        raise StorageUnavailable("postgres_unavailable")

    def disconnect(db, statement, params=()):
        result = execute(db, statement, params)
        if statement.lower().startswith("delete from sources where id="):
            db.before_commit.append(stop)
        return result

    with monkeypatch.context() as m:
        m.setattr(Session, "execute", disconnect)
        assert c.delete(url).status_code == 503
    assert c.get(url+"/download").content == DATA
    with offline(store):
        assert c.delete(url).is_success
        collect(store)
        assert c.get(url+"/download").status_code == 404
        with store.db() as db:
            assert db.execute("SELECT 1 FROM retired_objects WHERE area='files' AND key=?", (h,)).fetchone()
    assert obj.read_bytes() == DATA
    collect(store)
    assert not obj.exists()


def test_replaced_download_path_does_not_change_verified_stream(tmp_path):
    import asyncio
    from starlette.requests import Request
    from galpi.backend.download import attachment_response

    original = DATA*10000
    path = tmp_path / "bytes"
    path.write_bytes(original)
    changed = tmp_path / "changed"
    changed.write_bytes(b"?"*len(original))
    scope = dict(type="http", method="GET", headers=[], asgi={"spec_version":"2.4"},
                 extensions={"http.response.pathsend":{}})
    result = attachment_response(Request(scope),path,"memory.txt",sha256(original).hexdigest())
    changed.replace(path)
    frames = []

    async def sent(message):
        frames.append(message)

    asyncio.run(result(scope,None,sent))
    assert frames[0]["status"] == 200
    assert b"".join(row["body"] for row in frames[1:]) == original
    assert result.stream.closed


@pytest.mark.parametrize("stage",["before_publish","after_publish"])
def test_upload_publication_fault_is_recoverable(browsers, monkeypatch, stage):
    from galpi.backend import objects

    c = browsers()
    register(c)
    initial = put(c)
    initial.raise_for_status()
    sid = initial.json()["id"]
    store = c.web.work.state.store
    update = DATA+b" changed"
    destination = store.file_dir / sha256(update).hexdigest()
    replace = objects.os.replace

    def crash(source, target, *args, **kwargs):
        if target != destination:
            return replace(source, target, *args, **kwargs)
        if stage == "after_publish":
            replace(source, target)
        raise OSError("simulated object write error")

    with monkeypatch.context() as m:
        m.setattr(objects.os, "replace", crash)
        assert put(c, update).status_code == 503
    assert [doc["id"] for doc in c.get(FILES).json()] == [sid]
    assert c.get(FILES+"/"+sid+"/download").content == DATA
    assert not list((store.file_dir/".pending").glob("write-*"))
    result = put(c, update).json()
    assert result["doc"]["version"] == 2 and result["added"]
    assert put(c, update).json()["id"] == result["id"]
    assert len(c.get(FILES).json()) == 2 and destination.read_bytes() == update


def test_empty_directory_in_place_of_mounted_volume_must_not_accept_writes(browsers):
    c = browsers()
    register(c)
    original = put(c).json()["id"]
    store = c.web.work.state.store
    folder = store.file_dir
    saved = folder.with_name("originals")
    folder.rename(saved)
    folder.mkdir(mode=0o700)
    try:
        status = put(c, DATA+b" change").status_code
    finally:
        folder.rename(folder.with_name("unmounted"))
        saved.rename(folder)
    assert status == 503
    assert [row["id"] for row in c.get(FILES).json()] == [original]
    assert c.get(FILES+"/"+original+"/download").content == DATA
    assert put(c, DATA+b" change").json()["doc"]["version"] == 2


def test_replacement_web_rejects_mismatched_volume_and_legacy_pins_its_folder(browsers):
    from galpi.backend.objects import VOLUME_FILE, VOLUME_KEY
    from galpi.backend.store import Store
    from galpi.backend.materials import ingest

    c = browsers()
    register(c)
    original = put(c).json()["id"]
    store = c.web.work.state.store
    folder = store.file_dir
    volume = folder / VOLUME_FILE
    marker = volume.read_bytes()
    volume.write_bytes(b"0"*32 if marker != b"0"*32 else b"1"*32)
    with pytest.raises(RuntimeError, match="object_storage_unavailable"):
        Store(store.root)
    assert put(c, DATA+b"v2").status_code == 503
    volume.write_bytes(marker)
    assert Store(store.root).file_volume == marker.decode()
    assert c.get(FILES+"/"+original+"/download").content == DATA
    # Unmarked stores remain readable, without silently claiming an empty mount.
    with store.db() as db:
        db.execute("DELETE FROM settings WHERE name=?", (VOLUME_KEY,))
    volume.unlink()
    legacy = Store(store.root)
    original_folder = folder.with_name("originals")
    folder.rename(original_folder)
    folder.mkdir()
    try:
        with pytest.raises(OSError, match="object_storage_changed"):
            ingest(legacy, "local", "copy.txt", DATA, defer_vectors=True)
    finally:
        folder.rmdir()
        original_folder.rename(folder)
    assert ingest(legacy, "local", "copy.txt", DATA, defer_vectors=True)


def test_retirement_after_detach_preserves_new_reference_to_same_bytes(browsers):
    from galpi.backend.objects import collect

    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    store = a.web.work.state.store
    first = put(a).json()["id"]
    original = store.file_dir / sha256(DATA).hexdigest()
    with offline(store):
        a.delete(FILES + "/" + first).raise_for_status()
        collect(store)
    second = put(b).json()["id"]
    assert first != second
    collect(store)
    assert original.read_bytes() == DATA
    assert a.get(FILES + "/" + second + "/download").status_code == 404
    assert b.get(FILES + "/" + second + "/download").content == DATA
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM retired_objects WHERE area='files'").fetchone()
    b.delete(FILES + "/" + second).raise_for_status()
    assert not original.exists()
