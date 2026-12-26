import json
from hashlib import sha256

import pytest

from galpi import storage
from galpi.editions import SCHEMA as MARKS
from galpi.onedit.checkpoints import SCHEMA as DESK
from galpi.backend.objects import draft_bytes, externalize
from galpi.backend.store import Store, now
from galpi.backend.materials import ingest
from galpi import sidebar, web_access


def populate(root):
    s = Store(root)
    (root / ".galpi").write_text("synthetic")
    source = ingest(
        s,
        "user",
        "file.txt",
        b"original preserved",
        defer_vectors=True,
        initial_approval=1,
    )
    data = b"legacy checkpoint"
    with s.db() as db:
        db.executescript(DESK + MARKS)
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
            (source, source, sha256(data).hexdigest(), data),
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
            == b"legacy checkpoint"
        )
        assert db.execute(
            "SELECT rowid FROM idx WHERE idx MATCH ?", ('preserved',)
        ).fetchone()
        assert (
            s.file_dir / db.execute("SELECT hash FROM sources WHERE name='file.txt'").fetchone()[0]
        ).read_bytes() == b"original preserved"


def test_aged_business_and_snapshot(tmp_path):
    s = populate(tmp_path / "original")
    s.prune(90)
    check(s)
    with s.db() as db:
        assert [r[0] for r in db.execute("SELECT kind FROM items")] == ["correction"]
    before = storage.usage(s.root)
    assert externalize(s) == 1 and externalize(s) == 0
    check(s)
    storage.relocate(s.root, tmp_path / "shared")
    s = Store(s.root)
    assert s.file_dir.parent == tmp_path / "shared"
    check(s)
    assert storage.usage(s.root, before)["growth_bytes"] > 0
    link = tmp_path / "link"
    link.mkdir()
    (link / "private.json").write_text("{}")
    (link / "room").write_bytes(b"one edit")
    snapshot = tmp_path / "snapshot"
    sig = storage.backup(s.root, snapshot, [link])["manifest_sha256"]
    recovered = tmp_path / "recovered"
    storage.restore(snapshot, recovered, sig)
    assert (recovered / "link/0/room").read_bytes() == b"one edit"
    restored = Store(recovered / "work")
    assert restored.objects == restored.root
    check(restored)
    (snapshot / "link/0/room").write_bytes(b"damaged")
    with pytest.raises(ValueError):
        storage.restore(snapshot, tmp_path / "invalid", sig)
    assert not (tmp_path / "invalid").exists()


def test_nav_upgrade_and_access(tmp_path):
    from galpi import sharing, workspace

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
        # The web app installs both catalogs before opening the legacy sidebar.
        db.executescript(workspace.SCHEMA + sharing.SCHEMA)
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
    from galpi import teams, team_link

    monkeypatch.setattr(
        team_link,
        "import_module",
        lambda name: SimpleNamespace(connect=None, WebSocketException=ConnectionError),
    )
    store = Store(tmp_path)
    site = SimpleNamespace(
        work=SimpleNamespace(state=SimpleNamespace(store=store)), config=None
    )
    with store.db() as db:
        db.executescript(teams.SCHEMA)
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
