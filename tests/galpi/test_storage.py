import json
import os
from hashlib import sha256

import pytest

from galpi import storage
from galpi.backend.objects import draft_bytes
from galpi.backend.store import Store, now
from galpi.backend.materials import ingest
from galpi import sidebar, web_access


pytestmark = pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="disposable PostgreSQL only")


def populate(root):
    s = Store(root)
    source = ingest(
        s,
        "user",
        "file.txt",
        b"original preserved",
        defer_vectors=True,
        initial_approval=1,
    )
    data = b"saved checkpoint"
    key = sha256(data).hexdigest()
    (s.objects / "drafts" / key).write_bytes(data)
    with s.db() as db:
        db.execute("INSERT INTO users(id,org,token) VALUES ('user','test','test')")
        db.execute("UPDATE sources SET created=1")
        db.execute("INSERT INTO galpi_edition_marks VALUES (?,1,NULL)", (source,))
        db.execute(
            "INSERT INTO chats VALUES ('active','user','old','recent',?)", (now(),)
        )
        db.execute("INSERT INTO chats VALUES ('archived','user','old','old',1)")
        for turn, parent, stamp in [("old", None, 1), ("recent", "old", now())]:
            db.execute(
                """INSERT INTO turns(id,owner,parent,created,status,attachments,question,answer)
                          VALUES(?,'user',?,?,'completed',?,'sample','answer')""",
                (turn, parent, stamp, json.dumps([source])),
            )
        db.execute(
            "INSERT INTO items VALUES('old',1,'correction','{}'),('old',2,'incomplete_output','{}')"
        )
        db.execute(
            "INSERT INTO memories VALUES('m','user','keep','all','old',1,1,1,'decision')"
        )
        db.execute(
            """INSERT INTO galpi_desk(slot,owner,chat,source,base,turn,name,touched,head,sha,content)
                      VALUES('slot','user','active',?,?,'old','test',1,'revision',?,?)""",
            (source, source, key, len(data)),
        )
    return s


def check(s):
    with s.db() as db:
        assert len(s.history(db, "user", "recent")) == 2
        assert db.execute("SELECT count(*) FROM memories").fetchone()[0] == 1
        assert db.execute("SELECT is_final FROM galpi_edition_marks").fetchone()[0] == 1
        assert (
            draft_bytes(
                db, *db.execute("SELECT content,sha FROM galpi_desk").fetchone()
            )
            == b"saved checkpoint"
        )
        assert db.execute(
            "SELECT id FROM blocks WHERE body ILIKE ?", ('%preserved%',)
        ).fetchone()
        assert (
            s.file_dir / db.execute("SELECT hash FROM sources WHERE name='file.txt'").fetchone()[0]
        ).read_bytes() == b"original preserved"


def test_aged_business_and_relocation(tmp_path):
    s = populate(tmp_path / "original")
    s.prune(90)
    check(s)
    with s.db() as db:
        assert [r[0] for r in db.execute("SELECT kind FROM items")] == ["correction"]
    before = storage.usage(s.root)
    assert before["postgres_bytes"] > 0
    assert before["owners"]["user"]["original_bytes"] == len(b"original preserved")
    assert before["owners"]["user"]["draft_bytes"] == len(b"saved checkpoint")
    assert before["owners"]["user"]["text_bytes"] == len(b"original preserved")
    with pytest.raises(ValueError, match="separate_directory"):
        storage.relocate(s.root, s.root / "nested")
    check(s)
    storage.relocate(s.root, tmp_path / "shared")
    s = Store(s.root)
    assert s.file_dir.parent == tmp_path / "shared"
    check(s)
    after = storage.usage(s.root, before)
    assert after["growth_bytes"] == after["total_bytes"] - before["total_bytes"]
    assert after["object_bytes"] == before["object_bytes"]
    assert (tmp_path / "original" / "files" / sha256(b"original preserved").hexdigest()).is_file()


def test_relocation_rejects_damaged_objects_before_switch(tmp_path):
    store = populate(tmp_path / "work")
    draft = store.objects / "drafts" / sha256(b"saved checkpoint").hexdigest()
    draft.write_bytes(b"corrupt")
    target = tmp_path / "objects"
    with pytest.raises(ValueError, match="object_hash_mismatch"):
        storage.relocate(store.root, target)
    assert not target.exists()
    assert Store(store.root).objects == store.objects


def test_nav_upgrade_and_access(tmp_path):
    from galpi import workspace

    s = Store(tmp_path)
    u = "a" * 32
    session = "work.account-session.test"
    with s.db() as db:
        db.executemany(
            "INSERT INTO settings VALUES (?,?)",
            [
                (session, f"{u}:{now() + 60}"),
                (
                    web_access.key("sidebar", u),
                    json.dumps(
                        dict(
                            projects=[dict(id="p", title="folder")],
                            members={"c": "p"},
                            pinned=["b"],
                            order={"recent": ["d", "a"]},
                            version=2,
                        )
                    ),
                ),
            ],
        )
        db.executemany(
            "INSERT INTO chats VALUES (?,?,'test',NULL,1)",
            [(k, "@account-" + u) for k in "abcd"],
        )
    from types import SimpleNamespace

    def read(op=None):
        return sidebar.sidebar(
            s.db,
            session,
            "",
            u,
            {"solar": SimpleNamespace(key="test")},
            op=op,
            pages="1",
        )

    upgraded = read()
    rows = upgraded["chats"]
    assert [c["id"] for c in rows] == ["b", "d", "a", "c"]
    (folder,) = upgraded["projects"]
    assert folder["title"] == "folder"
    assert rows[0]["pinned"]
    assert rows[-1]["project"] == folder["id"] == workspace.bucket(folder["space"])
    assert (
        read(dict(action="move", version=2, id="a", to="recent", anchor="d"))["chats"][
            1
        ]["id"]
        == "a"
    )
    reopened = read()
    assert reopened["version"] == 3
    assert reopened["projects"] == [folder]
    assert [c["id"] for c in reopened["chats"]] == ["b", "a", "d", "c"]
    assert reopened["chats"][-1]["project"] == folder["id"]


def test_workers_reclaim_and_fence_stale_acks(tmp_path, monkeypatch):
    from galpi.core import worker
    from galpi.backend import runs
    from types import SimpleNamespace

    monkeypatch.setattr(worker.materials, "contract", lambda: SimpleNamespace(dim=2048))
    store = Store(tmp_path)
    first = worker.Jobs(store)
    for owner, document in [("u", "a"), ("u", "b"), ("v", "c")]:
        first.submit_file(owner, document)
    token, job = first.claim(1)
    assert job.key == "a"
    second = worker.Jobs(Store(tmp_path))
    t2, job2 = second.claim(2)
    assert job2.key == "c"
    second.finish(t2)
    last, _ = second.claim(3)
    second.finish(last)
    assert second.claim(300) is None
    recovered, job = second.claim(301)
    assert job.key == "a"
    first.finish(token)
    assert second.claim(302) is None
    with store.db() as db:
        assert db.execute("SELECT lease FROM index_jobs").fetchone()[0] == recovered
        db.execute(
            "INSERT INTO turns(id,status) VALUES ('alive','running'),('lost','running')"
        )
        runs.start(db, "alive", "node1")
        runs.start(db, "lost", "node2")
        db.execute("UPDATE run_leases SET expires=0 WHERE turn='lost'")
    second.finish(recovered)
    assert not runs.heartbeat(store, "node3")
    with store.db() as db:
        assert dict(db.execute("SELECT id,status FROM turns")) == dict(
            alive="running", lost="interrupted"
        )
        db.execute("UPDATE run_leases SET cancelled=1 WHERE turn='alive'")
    assert runs.heartbeat(store, "node1") == ["alive"]


def test_link_route_reopen_and_missing_peer(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from starlette.exceptions import HTTPException
    from galpi import team_link

    monkeypatch.setattr(
        team_link,
        "import_module",
        lambda name: SimpleNamespace(connect=None, WebSocketException=ConnectionError),
    )
    store = Store(tmp_path)
    site = SimpleNamespace(
        work=SimpleNamespace(state=SimpleNamespace(store=store)), config=None
    )
    link = team_link.Link(site, 1, "a")
    node = link.add_node(2, "b")
    with store.db() as db:
        db.execute(
            "INSERT INTO team_rooms(doc,base,room,reservation) VALUES('doc','base','room','r')"
        )
        db.execute("INSERT INTO team_routes VALUES('room',?)", (node,))
    assert link.endpoint("room") == "http://127.0.0.1:2"
    reopened = team_link.Link(site, 1, "a")
    with pytest.raises(HTTPException) as error:
        reopened.endpoint("room")
    assert error.value.status_code == 503
    reopened.add_node(3, "b")
    assert reopened.endpoint("room") == "http://127.0.0.1:3"
