"""Member throughput changes must preserve revocation, stop and replay."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident

import pytest

from galpi import file_access, personal, runtime, web_access
from galpi.backend import runs
from galpi.backend.postgres import Session
from tests.galpi.test_accounts import LUNA, browsers as browsers, register, site as site
from tests.galpi.test_first_send_recovery import key


def test_one_lookup_per_request_rechecks_session_and_grants(browsers, monkeypatch):
    c = browsers()
    register(c)
    web = c.web
    uid = c.headers["X-Galpi-Workspace"]
    with web.db() as db:
        token = db.execute("SELECT name FROM settings WHERE starts_with(name,?) AND starts_with(value,?)",
                           ("work.account-session.", uid+":")).fetchone()[0]
    count = 0
    caller = get_ident()
    execute = Session.execute

    def counted(self, statement, params=()):
        nonlocal count
        if get_ident() == caller:
            count += 1
        return execute(self, statement, params)

    with monkeypatch.context() as patch:
        patch.setattr(Session, "execute", counted)
        assert web.who(token, "", uid, "luna")
        assert count == 1

    def grant(value):
        with web.db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("work.models."+uid, value))

    grant("solar")
    assert not web.who(token, "", uid, "luna")
    assert web.who(token, "", uid, "solar")
    grant("")
    assert not web.who(token, "", uid, "solar")
    grant("luna")
    assert web.who(token, "", uid, "luna")
    with web.db() as db:
        db.execute("UPDATE settings SET value=? WHERE name=?", (uid+":0", token))
    assert not web.who(token, "", uid, "luna")


def test_revision_snapshot_is_per_owner_and_per_guard(browsers):
    c = browsers()
    register(c)
    owner = "@account-"+c.headers["X-Galpi-Workspace"]
    with c.web.db() as db:
        for name in ("galpi.memory.", "galpi.manual.", "galpi.files."):
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (name+owner, name))
            snapshot = web_access.turn_revisions(db, owner)
            assert snapshot == (personal.revision(db, owner), personal.manual_revision(db, owner),
                                file_access.revision(db, owner))
            assert web_access.turn_revisions(db, owner+"x") == (None, None, None)
        db.execute("DELETE FROM settings WHERE name=?", ("galpi.files."+owner,))
        assert web_access.turn_revisions(db, owner)[2] is None


@pytest.mark.parametrize("action", ["complete", "stop", "remote_stop", "ended", "revoke"])
def test_slow_member_setup_allows_replay_and_stop_on_same_loop(browsers, site, monkeypatch, action):
    c = browsers()
    # Without a shared portal Starlette can give each request its own loop.
    assert site.portal is not None
    monkeypatch.setattr(c, "portal", site.portal)
    if action in ("remote_stop", "ended"):
        monkeypatch.setattr(runs, "heartbeat", lambda *args: [])
    register(c)
    entered, release = Event(), Event()
    original = runtime.Run._prepare_tools

    def slow_menu(run, *args):
        entered.set()
        assert release.wait(12)
        return original(run, *args)

    monkeypatch.setattr(runtime.Run, "_prepare_tools", slow_menu)
    headers = key()
    body = dict(text="처리 확인", model="luna", approve=True)
    url = LUNA+"/chats/new/once/send"
    with ThreadPoolExecutor(2) as clients:
        first = clients.submit(c.post, url, headers=headers, json=body)
        try:
            assert entered.wait(5)
            replay = clients.submit(c.post, url, headers=headers, json=body).result(timeout=4)
            assert replay.is_success
            rid = replay.headers["x-galpi-turn"]
            assert not first.done() and not site.models[0].inputs
            if action == "stop":
                stop = clients.submit(c.post, LUNA+"/runs/"+rid+"/stop").result(timeout=4)
                assert stop.is_success
            elif action == "remote_stop":
                # Another server has persisted stop before the heartbeat can
                # signal this process. There is no local task.cancel() yet.
                with c.web.db() as db:
                    db.execute("UPDATE run_leases SET cancelled=1 WHERE turn=?", (rid,))
            elif action == "ended":
                with c.web.db() as db:
                    db.execute("UPDATE turns SET status='interrupted' WHERE id=?", (rid,))
            elif action == "revoke":
                with c.web.db() as db:
                    db.execute("UPDATE users SET epoch=epoch+1 WHERE id=(SELECT owner FROM turns WHERE id=?)",
                               (rid,))
        finally:
            release.set()
        assert first.result(timeout=8).headers["x-galpi-turn"] == rid
    with c.web.db() as db:
        rows = db.execute("SELECT id,status FROM turns").fetchall()
        assert len(rows) == 1 and rows[0][0] == rid
        expected = {"complete": "completed", "ended": "interrupted"}
        assert rows[0][1] == expected.get(action, "cancelled")
    assert len(site.models[0].inputs) == int(action == "complete")
