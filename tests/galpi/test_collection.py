"""Synthetic manager, link and immutable submission boundary checks."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import os
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from galpi import collection, guest_edit
from galpi.backend.store import digest
from tests.galpi.test_accounts import register, SECOND, LUNA
from tests.galpi.test_teams import API, browsers, site, panel_host
from tests.galpi.test_website import FRAME, HOST

ROOT = Path(__file__).resolve().parents[2]
FORM = (ROOT / "galpi/onedit/blank-1.8.0.hwpx").read_bytes()
JOBS = API + "/collections"
GUEST = "/work/guest/submission"


def start(owner, key="job", names=(" 가람시 ", "", "누리군", "가람시", " 다온구 "), source=None):
    fields = dict(requestId=key, title="상반기 / 하반기", deadline=(collection.today()+timedelta(days=7)).isoformat(), names=json.dumps(names))
    if source:
        fields["source"] = source
        return owner.post(JOBS, data=fields)
    return owner.post(JOBS, data=fields, files={"file": ("form.hwpx", FORM)})


def invitation(row):
    return dict(doc=row["doc"], token=row["token"])


@pytest.fixture
def manager(browsers, monkeypatch):
    # These fixtures include letters sent on 2026-12-21 with early January deadlines.
    monkeypatch.setattr(collection, "today", lambda: date(2026, 12, 28))
    a = browsers()
    register(a)
    link = SimpleNamespace(panel={"origin": FRAME, "phase": 3}, store=a.web.work.state.store)
    monkeypatch.setattr(a.web, "team_link", link)
    monkeypatch.setattr(a.web.work.state, "team_link", link)
    return a


def test_deadline_rejects_new_past_jobs_but_not_retries(manager, monkeypatch):
    def submit(day):
        return manager.post(JOBS, data=dict(requestId="same", title="자료", deadline=day, names='["가"]'),
                            files={"file": ("교육.hwpx", FORM)})
    past = submit("2026-12-01")
    assert past.status_code == 422 and past.json()["detail"] == "collection_deadline"
    assert manager.get(JOBS).json() == []
    result = submit("2026-12-28")
    assert result.is_success
    monkeypatch.setattr(collection, "today", lambda: date(2026, 12, 29))
    assert submit("2026-12-28").json()["id"] == result.json()["id"]
    assert len(manager.get(JOBS).json()) == 1


def test_retry_only_missing_target_and_explicit_reissue(manager, browsers, monkeypatch):
    other, guest = browsers(), browsers()
    register(other, SECOND)
    issue = guest_edit.issue
    calls = []

    def fail_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("unavailable")
        return issue(*args, **kwargs)

    monkeypatch.setattr(guest_edit, "issue", fail_second)
    result = start(manager)
    assert result.is_success
    job = result.json()
    path = JOBS + "/" + job["id"]
    first, failed, last = job["targets"]
    assert not failed["doc"] and not failed["token"]
    assert [t["name"] for t in job["targets"]] == ["가람시", "누리군", "다온구"]
    assert manager.get(path).json() == job
    assert guest.get(path).status_code == 401
    assert other.get(JOBS).json() == [] and other.get(path).status_code == 404
    retry = path + "/" + failed["id"] + "/retry"
    assert other.post(retry).status_code == 404
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: manager.post(retry).json(), range(2)))
    assert len(calls) == 4 and results[0] == results[1] == start(manager).json()
    one, two, three = results[0]["targets"]
    assert (one, three) == (first, last)
    assert all(t["token"] for t in (one, two, three))
    assert start(manager, names=["가람시"]).status_code == 409
    assert len(manager.get(JOBS).json()) == 1
    with manager.web.db() as db:
        assert db.execute("SELECT count(*) FROM team_docs").fetchone()[0] == 3
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0] == 4
        assert one["token"] not in db.execute(
            "SELECT value FROM settings WHERE name=?", ("galpi.guest." + one["doc"],)
        ).fetchone()[0]
    change = path + "/" + two["id"] + "/reissue"
    body = dict(previous=two["token"])
    assert other.post(change, json=body).status_code == 404
    fresh = manager.post(change, json=body).json()["targets"]
    assert fresh[0] == one and fresh[2] == three
    assert fresh[1]["doc"] == two["doc"] and fresh[1]["token"] != two["token"]
    assert manager.post(change, json=body).status_code == 409
    assert guest.post("/work/guest", json=invitation(two)).status_code == 410
    assert guest.post("/work/guest", json=invitation(fresh[1])).json()["collection"]
    assert guest.post("/work/guest", json=dict(doc=one["doc"], token=two["token"])).status_code == 410
    assert start(manager).json()["targets"] == fresh
    previous = fresh[1]["token"]
    protected = manager.post(change, json=dict(previous=previous, password=uuid4().hex)).json()["targets"][1]
    assert protected["protected"] and protected["doc"] == two["doc"]
    assert guest.post("/work/guest", json=invitation(fresh[1])).status_code == 410
    assert guest.post("/work/guest", json=invitation(protected)).json()["password"]
    assert manager.post(change, json=dict(previous=previous, stop=True)).status_code == 409
    stopped = manager.post(change, json=dict(previous=protected["token"], stop=True)).json()["targets"][1]
    assert stopped["token"] is None and stopped["doc"] == two["doc"]
    assert guest.post("/work/guest", json=invitation(protected)).status_code == 410

    # Generic link management can revoke access without destroying the
    # collection's version chain. An explicit reissue reuses the same doc.
    team = API + "/" + one["team"]
    assert manager.delete(team + "/binding").is_success
    assert guest.post("/work/guest", json=invitation(one)).status_code == 410
    assert manager.get(path).json()["targets"][0]["token"] is None
    doc = team + "/docs/" + one["doc"]
    assert len(manager.get(doc).json()["versions"]) == 1
    rotated = manager.post(doc + "/guest-link", json={"password": uuid4().hex}).json()
    assert invitation(manager.get(path).json()["targets"][0]) == invitation(rotated)
    replaced = manager.post(path + "/" + one["id"] + "/reissue", json={"previous": rotated["token"]})
    assert guest.post("/work/guest", json=invitation(replaced.json()["targets"][0])).json()["password"]


def test_workspace_isolation_same_filename_independent_rounds(manager, browsers):
    other = browsers()
    register(other, SECOND)
    files = LUNA + "/files"
    source = manager.post(files, content=FORM, headers={"x-filename": "form.hwpx"}).json()["id"]
    assert start(other, source=source).status_code == 404
    from galpi.backend.materials import file_version_key
    with manager.web.db() as db:
        owner = db.execute("SELECT owner FROM sources WHERE id=?", (source,)).fetchone()[0]
        db.execute("INSERT INTO settings VALUES(?,?)", (file_version_key(owner, "가람시 - 상반기 _ 하반기.hwpx"), "5"))
    first = start(manager, source=source).json()
    assert first["targets"][0]["status"] == "waiting"
    again = start(manager, "second", source=source).json()
    assert first["id"] != again["id"]
    assert manager.delete(files + "/" + source).is_success
    for field in ("id", "doc", "team", "token"):
        assert len({r[field] for r in first["targets"] + again["targets"]}) == 6
    for job in (first, again):
        assert manager.get(JOBS + "/" + job["id"]).json() == job
        target = job["targets"][0]
        team = API + "/" + target["team"]
        doc = manager.get(team).json()["docs"][0]
        download = team + "/docs/" + doc["id"] + "/" + doc["head"] + "/download"
        assert manager.get(download).content == FORM and other.get(download).status_code == 404
    assert start(manager, "empty", names=[" \t"]).status_code == 422
    invalid = manager.post(JOBS, data=dict(title="자료", names='["가"]', deadline="2027-01-01", requestId="bad"),
                           files={"file": ("form.hwpx", b"wrong")})
    assert invalid.status_code == 422 and invalid.json()["detail"] == "collection_template"


def replay_during_receipt_lookup(guest, revise, doc, monkeypatch):
    """A peer commits between reading an agency's applied ID and looking up its receipt."""
    from galpi import collection_submit

    authorize = collection_submit.authorize
    paused, resume = Event(), Event()

    def pause_after_save(db, data, *args):
        target = authorize(db, data, *args)
        if not paused.is_set() and db.execute(
            "SELECT 1 FROM team_versions WHERE room=? AND point=? AND doc=?",
            (data.room, data.head, doc),
        ).fetchone():
            paused.set()
            assert resume.wait(30)
        return target

    with monkeypatch.context() as patch, ThreadPoolExecutor(1) as pool:
        patch.setattr(collection_submit, "authorize", pause_after_save)
        first = pool.submit(guest.post, GUEST, json=revise)
        try:
            assert paused.wait(30)
            peer = guest.post(GUEST, json=revise)
        finally:
            resume.set()
        return first.result(), peer


@pytest.mark.parametrize("interleave", [False, True], ids=["parallel", "receipt-lookup"])
def test_guest_submission_replay_version_order_and_revocation(panel_host, browsers, monkeypatch, interleave):
    # Keep the existing team fixture's Link emulator, giving its room the
    # target's actual blank-form source instead of the generic team source.
    h = panel_host
    guest = browsers()
    result = start(h.a).json()
    row = result["targets"][0]
    job = JOBS + "/" + result["id"]
    path = API + "/" + row["team"] + "/docs/" + row["doc"]
    h.state.update(source=digest(FORM), revision=0, head=0)
    upstream = h.link.post

    async def partner(url, token, data=b"", **kwargs):
        if url.endswith("/start"):
            assert data == FORM
            return httpx.Response(200)
        if url.endswith("/redeem"):
            return httpx.Response(200, content=FORM, headers={
                "x-document": row["doc"], "x-role": "editor", "x-ticket": "ws-key", "x-sha": digest(FORM),
            })
        return await upstream(url, token, data, **kwargs)

    monkeypatch.setattr(h.link, "post", partner)
    entry = guest.post("/work/guest", json=dict(**invitation(row), name="가람")).json()
    assert entry["collection"]["current"] is None
    access = dict(sessionId=entry["sessionId"], room=h.room, credential=entry["collection"]["credential"])
    assert guest.post(GUEST, json=access).status_code == 403
    reply = guest.post(FRAME + "/r/" + h.room + "/shared/redeem",
                       headers={"Origin": FRAME, "X-Onedit-Room": "1", "Authorization": "Bearer embed"},
                       json=dict(origin=HOST, sessionId=entry["sessionId"]))
    assert reply.content == FORM
    assert guest.post(GUEST, json=access).json() == {"current": None}
    assert guest.post(GUEST, json=dict(access, credential="bad")).status_code == 403
    assert guest.post(GUEST, json=dict(access, room="b"*36)).status_code == 403
    assert h.b.post(path + "/submission", json=access).status_code == 403
    assert guest.post(path + "/live", params={"action": "save", "base": "d"}).status_code == 401
    assert h.a.get(job).json()["targets"][0]["status"] == "waiting"
    h.state.update(head=1, revision=1)
    assert h.a.get(job).json()["targets"][0]["status"] == "editing"
    send = dict(access, generation=1, edition=2, head=1, revision=1, requestId="first", previous=None)
    assert guest.post(GUEST, json=send).status_code == 502  # wrong export headers
    assert h.a.get(job).json()["applied"] == 0
    h.failures["header"] = ""
    result = guest.post(GUEST, json=send).json()
    assert result["number"] == 2 and guest.post(GUEST, json=send).json() == result
    assert guest.post(GUEST, json=dict(send, requestId="again")).json() == result
    old = h.a.get(path + "/" + result["source"] + "/download").content
    assert old != FORM
    # Removing a market entry must not revoke an active guest or alter submissions.
    from tests.galpi.test_tool_market import find, market
    snapshot = h.a.get(job).json()
    market(h.a, "agentRegistration", find(h.a, "collection"), enabled=False)
    assert h.a.get(job).json() == snapshot
    assert h.a.get(path).json()["versions"][0]["author"] == "게스트"
    h.state.update(head=2, revision=2)
    revise = dict(send, head=2, revision=2, requestId="new", previous=result["current"]["id"])
    assert guest.post(GUEST, json=dict(revise, previous=None)).status_code == 409
    before = h.a.get(job).json()
    assert before["targets"][0]["revising"] and before["applied"] == 1
    h.failures["header"] = "sha"
    assert guest.post(GUEST, json=revise).status_code == 502
    assert h.a.get(job).json() == before
    h.failures["header"] = ""
    if interleave:
        duplicates = replay_during_receipt_lookup(guest, revise, row["doc"], monkeypatch)
    else:
        with ThreadPoolExecutor(2) as pool:
            duplicates = list(pool.map(lambda _: guest.post(GUEST, json=revise), range(2)))
    assert [r.status_code for r in duplicates] == [200, 200]
    assert duplicates[0].json() == duplicates[1].json()
    assert guest.post(GUEST, json=send).status_code == 409
    assert guest.post(GUEST, json=dict(send, requestId="late", previous=result["current"]["id"])).status_code == 409
    board = h.a.get(job).json()
    assert board["applied"] == 1 and board["total"] == 3
    assert [r["number"] for r in board["targets"][0]["history"]] == [3, 2]
    market(h.a, "agentRegistration", find(h.a, "collection"), enabled=True)
    assert h.a.get(job).json() == board
    assert h.a.get(path + "/" + result["source"] + "/download").content == old
    # A peer can advance the room after the export. Keep the draft save
    # visible to already connected members, but don't apply it to the job.
    h.state.update(head=3, revision=3)
    async def advance(url, token, data=b"", **kwargs):
        result = await partner(url, token, data, **kwargs)
        if url.endswith("/export"):
            h.state.update(head=4, revision=4)
        return result

    monkeypatch.setattr(h.link, "post", advance)
    pending = dict(revise, head=3, revision=3, requestId="race", previous=duplicates[0].json()["current"]["id"])
    # An open guest tab sees the closure. A lost acknowledgement may still
    # be retrieved, while a new checkpoint must wait for the manager to reopen.
    with h.a.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO collection_closures(job,closed,receipt) VALUES(?,?,?)",
                   (board["id"], 123, '{"id":"seal"}'))
    assert guest.post(GUEST, json=access).json()["closed"]
    assert guest.post(GUEST, json=revise).json() == duplicates[0].json()
    assert guest.post(GUEST, json=pending).status_code == 423
    assert h.a.post(job + "/closing", json=dict(action="reopen", receipt="seal")).is_success
    assert guest.post(GUEST, json=pending).status_code == 409
    after = h.a.get(job).json()["targets"][0]
    assert after["revising"] and after["history"] == board["targets"][0]["history"]
    with h.a.web.db() as db:
        assert db.execute(
            """SELECT b.head FROM team_live_binding b JOIN team_rooms r ON r.room=b.room
               JOIN team_docs d ON d.id=r.doc WHERE d.head=b.saved AND d.id=?""", (row["doc"],)
        ).fetchone()[0] == 3
    assert h.a.post(job + "/" + row["id"] + "/reissue", json=dict(previous=row["token"])).is_success
    assert guest.post(GUEST, json=revise).status_code == 403


def test_regular_room_has_no_submission_permission(panel_host):
    h = panel_host
    entry = h.join(h.a, "regular").json()
    assert "collection" not in entry
    assert h.a.post(FRAME + "/link/open", data={"ticket": entry["ticket"]}).is_success
    assert h.a.post(FRAME + "/r/" + h.room + "/shared/redeem",
                    headers={"origin": FRAME, "X-Onedit-Room": "1", "authorization": "Bearer embed"},
                    json=dict(origin=HOST, sessionId="regular")).is_success
    payload = dict(room=h.room, sessionId="regular", generation=1, edition=2,
                   head=4, revision=3, requestId="regular", previous=None)
    assert h.a.post(h.doc + "/submission", json=payload).status_code == 403
    assert h.a.post(GUEST, json=payload).status_code == 403
    assert h.a.get(JOBS).json() == [] and "export" not in h.calls


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="requires isolated PostgreSQL")
def test_collection_upgrade_matches_new_install():
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    upgrade = (ROOT / "scripts/galpi_collections_upgrade.sql").read_text()
    ddl = upgrade.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0]
    assert ddl and ddl in SCHEMA_FILE.read_text(encoding="utf-8")
    ns = "galpi_collection_" + uuid4().hex
    with postgres() as pg:
        pg.autocommit = True
        pg.execute(statement("CREATE SCHEMA {}", ns))
        try:
            pg.execute(statement("SET search_path TO {},pg_temp", ns))
            pg.execute(upgrade)
            close_ddl = (ROOT / "scripts/galpi_collection_close_upgrade.sql").read_text()
            assert close_ddl.replace("IF NOT EXISTS ", "") in SCHEMA_FILE.read_text()
            pg.execute(close_ddl)
            pg.execute(close_ddl)
            assert pg.execute("SELECT count(*) FROM collection_closures").fetchone()[0] == 0
            assert pg.execute("SELECT count(*) FROM hwpx_collections").fetchone()[0] == 0
        finally:
            pg.rollback()
            pg.execute(statement("DROP SCHEMA {} CASCADE", ns))


def test_collection_library_roles_and_team_summary(manager, browsers):
    other = browsers()
    register(other, SECOND)
    def upload(name):
        return manager.post(LUNA+"/files", content=FORM, headers={"x-filename": name}).json()["id"]
    source, duplicate = upload("first.hwpx"), upload("duplicate.hwpx")
    result = start(manager, source=source).json()
    target = result["targets"][0]
    url = API + "/" + target["team"]
    info = manager.get(url).json()
    head = info["docs"][0]["head"]
    query = {"ids":[source,duplicate,head]}
    lookup = LUNA+"/account/library/lookup"
    docs = {d["id"]:d.get("collectionRoles") for d in manager.post(lookup,json=query).json()}
    assert docs == {source:["template"], duplicate:None, head:["template"]}
    assert other.post(lookup,json=query).json()==[]
    assert other.get(url).status_code==404
    assert info["collectionInfo"]["title"]==result["title"]
    assert info["collectionInfo"]["agency"]==target["name"]
    assert info["collectionInfo"]["applied"] is None
    hit = manager.post(LUNA+"/account/library/page",json={"query":target["name"],"hancom":True}).json()
    assert next(d for d in hit["docs"] if d["id"]==head)["collectionRoles"]==["template"]


def test_archive_only_changes_owners_list(manager, browsers):
    other = browsers()
    register(other, SECOND)
    board = start(manager).json()
    job = JOBS + "/" + board["id"]
    archive = job + "/archive"
    initial = manager.get(JOBS).json()
    assert other.post(archive, json={"archived": True}).status_code == 404
    assert manager.post(archive, json={"archived": "false"}).status_code == 422
    for _ in range(2):
        assert manager.post(archive, json={"archived": True}).is_success
    assert manager.get(JOBS).json() == [dict(initial[0], archived=True)]
    assert manager.get(job).json() == board
    assert other.get(JOBS).json() == []
    assert other.post(archive, json={"archived": False}).status_code == 404
    assert manager.post(archive, json={"archived": False}).is_success
    assert manager.get(JOBS).json() == initial
