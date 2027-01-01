"""Connected editor leases are separate from the collaboration and its invitation."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from starlette.exceptions import HTTPException

from galpi import guest_edit, team_panel, teams
from galpi.backend.store import Store, digest, now
from galpi.onedit.policy import ms


@pytest.fixture
def live(tmp_path):
    with Store(tmp_path).db() as db:
        db.execute("INSERT INTO sources(id,hash) VALUES('original','source')")
        db.execute("INSERT INTO team_docs VALUES('doc','team','sample.hwpx','original',NULL)")
        db.execute("INSERT INTO team_versions(source,doc,number) VALUES('original','doc',1)")
        db.execute("""INSERT INTO team_rooms(doc,base,room,owner_key,reservation)
                      VALUES('doc','original','room','host','reservation')""")
        db.execute("""INSERT INTO team_live_binding(room,source,generation,edition)
                      VALUES('room','source',2,3)""")
        db.execute("INSERT INTO team_members VALUES('team','owner','owner',1,'owner-grant')")
        account = "a" * 32
        db.execute("INSERT INTO settings VALUES('login',?)", (f"{account}:{now()+7200}",))
        db.execute("INSERT INTO team_members VALUES('team',?,'edit',1,'grant')", (account,))
        db.execute("INSERT INTO team_seats VALUES('seat','room','grant','identity')")
        db.execute("INSERT INTO team_connections VALUES('browser','seat','login','credential')")
        expiry = ms() + 120000
        db.execute("""INSERT INTO team_panels(seat,sid,login,expires,edition,generation,until)
                      VALUES('seat','sid','login',?,3,2,17)""", (expiry,))
        record = dict(grant="owner-grant", hash="fixture", expires=None, sessions={"guest-id": dict(
            room="room", until=expiry, expiry=expiry, browser="guest-browser",
            ticket="guest-ticket", identity="guest-user", generation=2, edition=3,
        )})
        db.execute("INSERT INTO settings VALUES('galpi.guest.doc',?)", (json.dumps(record),))
        db.commit()
        panel = team_panel.Panel.__new__(team_panel.Panel)
        panel.store = SimpleNamespace(db=lambda: db)
        panel.config = SimpleNamespace(host="https://host.example.org")
        panel.extended = True
        calls = []
        status = dict(room="room", source="source", generation=2, edition=3, head=0,
                      revision=0, closed=False, hostOnly=True, lifetime="explicit-close-v1",
                      expiresAt=None, recoverUntil=None, recoverable=False,
                      extensions=["explicit-close-v1", "refresh-session-v1"])

        async def rpc(host, action, **payload):
            assert host["owner_key"] == "host"
            if action == "status":
                return httpx.Response(200, json=status)
            assert action == "refresh"
            calls.append(payload)
            return httpx.Response(200, json={"expiresAt":payload["expiresAt"]})

        panel.rpc = rpc
        member = dict(account=account, seat="seat", session="login", sid="sid", room="room",
                      expires=expiry, credential="credential", browser="browser")
        guest = dict(session="guest-id", sid="guest-id", room="room", seat="guest-browser",
                     credential="guest-ticket", expires=expiry)
        yield panel, db, member, guest, status, calls


def test_one_connected_session_only(live):
    panel, db, member, guest, status, calls = live
    asyncio.run(panel.refresh_session(member, guest=False))
    sent = calls.pop()
    deadline = sent.pop("expiresAt")
    assert sent == dict(room="room", documentId="doc", userId="identity", sessionId="sid",
                        role="editor", origin=panel.config.host, source="source",
                        generation=2, edition=3)
    assert member["expires"] < deadline <= ms() + 3600000
    assert tuple(db.execute("SELECT expires,until FROM team_panels").fetchone()) == (deadline, 17)
    assert guest_edit.session(db, "room", "guest-browser")["expires"] == guest["expires"]
    asyncio.run(panel.refresh_session(guest, guest=True))
    sent = calls.pop()
    assert sent["userId"] == "guest-user" and sent["sessionId"] == "guest-id"
    assert guest_edit.session(db, "room", "guest-browser")["expires"] == sent["expiresAt"]
    assert db.execute("SELECT expires FROM team_panels").fetchone()[0] == deadline


def test_login_cap_and_missing_ack(live):
    panel, db, member, guest, status, calls = live
    cutoff = now() + 300
    with db:
        db.execute("UPDATE settings SET value=? WHERE name='login'",
                   (f"{member['account']}:{cutoff}",))
    rpc = panel.rpc

    async def lose_reply(host, action, **payload):
        response = await rpc(host, action, **payload)
        if action == "refresh":
            raise httpx.ReadTimeout("synthetic")
        return response

    panel.rpc = lose_reply
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(panel.refresh_session(member, guest=False))
    assert db.execute("SELECT expires FROM team_panels").fetchone()[0] == member["expires"]
    panel.rpc = rpc
    asyncio.run(panel.refresh_session(member, guest=False))
    assert len(calls) == 2 and all(call["expiresAt"] == cutoff * 1000 for call in calls)
    assert db.execute("SELECT expires FROM team_panels").fetchone()[0] == cutoff * 1000


def switch_to_link_participant(db, member):
    # Use a different account. Removing the original editor must prevent
    # that account from obtaining a new link grant in this room.
    db.execute("DELETE FROM team_members WHERE grant_id='grant'")
    member["account"] = "b" * 32
    db.execute("UPDATE settings SET value=? WHERE name='login'",
               (f"{member['account']}:{now()+7200}",))
    db.execute("INSERT INTO team_room_access VALUES('room',?,'room-grant','participant')",
               (member["account"],))
    db.execute("INSERT INTO team_seats VALUES('seat','room','room-grant','identity')")


def test_room_member_renewal_never_upgrades_a_workspace_viewer(live):
    panel, db, member, guest, status, calls = live
    with db:
        switch_to_link_participant(db, member)
        db.execute("INSERT INTO team_connections VALUES('browser','seat','login','credential')")
        db.execute("""INSERT INTO team_panels(seat,sid,login,expires,edition,generation)
                      VALUES('seat','sid','login',?,3,2)""", (member["expires"],))
    asyncio.run(panel.refresh_session(member, guest=False))
    assert calls[0]["role"] == "editor"
    member["expires"] = calls[0]["expiresAt"]
    with db:
        db.execute("INSERT INTO team_members VALUES('team',?,'view',1,'direct-grant')",
                   (member["account"],))
    with pytest.raises(HTTPException):
        asyncio.run(panel.refresh_session(member, guest=False))
    assert len(calls) == 1


def test_room_ticket_bound_to_current_account_and_grant(live):
    panel, db, member, guest, status, calls = live

    async def body():
        return b"ticket=example"

    req = SimpleNamespace(body=body, cookies={}, method="POST",
                          headers={"origin":panel.config.host, "content-length":"14"})
    with db:
        switch_to_link_participant(db, member)
        db.execute("INSERT INTO team_entries VALUES(?,'seat','login',?)",
                   (digest(b"example"), now() + 60))
    response = asyncio.run(panel.admit(req))
    assert response.status_code == 200 and json.loads(response.body) == {"path": "/ai/live/"}
    with pytest.raises(HTTPException):
        asyncio.run(panel.admit(req))
    with db:
        db.execute("INSERT INTO team_entries VALUES(?,'seat','login',?)",
                   (digest(b"example"), now() + 60))
        db.execute("UPDATE team_room_access SET grant_id='new-grant' WHERE kind='participant'")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(panel.admit(req))
    assert exc.value.status_code == 403


@pytest.mark.parametrize("guest", [False, True])
def test_revocation_during_rpc_wins(live, guest):
    panel, db, member, visitor, status, calls = live
    rpc = panel.rpc

    async def revoke(host, action, **payload):
        result = await rpc(host, action, **payload)
        if action == "refresh":
            with db:
                if guest:
                    db.execute("DELETE FROM settings WHERE name='galpi.guest.doc'")
                else:
                    db.execute("DELETE FROM team_members WHERE grant_id='grant'")
        return result

    panel.rpc = revoke
    with pytest.raises(HTTPException):
        asyncio.run(panel.refresh_session(visitor if guest else member, guest=guest))
    assert len(calls) == 1
    if guest:
        assert not db.execute("SELECT 1 FROM settings WHERE name='galpi.guest.doc'").fetchone()
    else:
        assert not db.execute("SELECT 1 FROM team_panels").fetchone()


def test_no_refresh_on_stale_or_unsupported_admission(live):
    panel, db, member, guest, status, calls = live
    status["extensions"] = []
    asyncio.run(panel.refresh_session(member, guest=False))
    status["extensions"] = ["explicit-close-v1", "refresh-session-v1"]
    for change in [dict(edition=4), dict(generation=7), dict(source="changed"), dict(closed=True),
                   dict(lifetime="finite"), dict(expiresAt=ms() + 10000), dict(recoverable=True),
                   dict(recoverUntil=ms()), dict(extensions=["refresh-session-v1"])]:
        previous = status.copy()
        status.update(change)
        for grant in [guest, member]:
            with pytest.raises(HTTPException):
                asyncio.run(panel.refresh_session(grant, guest=grant is guest))
        status.update(previous)
    with db:
        db.execute("DELETE FROM settings WHERE name='login'")
    with pytest.raises(HTTPException):
        asyncio.run(panel.refresh_session(member, guest=False))
    assert not calls


def test_member_link_does_not_share_siblings_or_survive_removal(live):
    _, db, member, _, _, _ = live
    user = "b" * 32
    with db:
        db.execute("INSERT INTO team_docs VALUES('other','team','private.hwpx','other-src',NULL)")
        db.execute("INSERT INTO settings VALUES('other-session',?)", (f"{user}:{now()+7200}",))
        link = guest_edit.issue(db, "team", "doc", "owner", None)
        key = digest(link["token"].encode())
        assert now()+604790 <= link["expires"] <= now()+604800
        for login, room in (("login", "room"), ("other-session", "other-room")):
            with pytest.raises(HTTPException):
                guest_edit.register(db, "doc", key, login, user, room)
        for _ in range(2):
            guest_edit.register(db, "doc", key, "other-session", user, "room")
        assert teams.panel_member(db, "team", "doc", user)["role"] == "edit"
        with pytest.raises(HTTPException):
            teams.panel_member(db, "team", "other", user)
        with pytest.raises(HTTPException):
            teams.member(db, "team", user)
        with pytest.raises(HTTPException):
            teams.end_authority(db, "team", "doc", user)
        db.execute("INSERT INTO team_members VALUES('team',?,'view',1,'direct-viewer')", (user,))
        assert teams.panel_member(db, "team", "doc", user)["role"] == "view"
        db.execute("DELETE FROM team_members WHERE grant_id='direct-viewer'")
        with pytest.raises(HTTPException):
            teams.panel_member(db, "team", "doc", user)
        with pytest.raises(HTTPException):
            guest_edit.register(db, "doc", key, "other-session", user, "room")
        assert teams.panel_member(db, "team", "doc", member["account"])["role"] == "edit"


def test_existing_finite_link_is_not_reactivated(live, monkeypatch):
    _, db, *_ = live
    with db:
        link = guest_edit.issue(db, "team", "doc", "owner", None, days=0)
        key = digest(link["token"].encode())
        _, record = guest_edit.read(db, "doc", key)
        future = now() + 365 * 86400
        monkeypatch.setattr(guest_edit, "now", lambda: future)
        assert guest_edit.read(db, "doc", key)[1]["expires"] is None
        del record["version"]
        del record["expires"]
        for old in (record, dict(record, expires=future-1), dict(record, expires=future+86400)):
            guest_edit.write(db, "doc", old)
            with pytest.raises(HTTPException) as error:
                guest_edit.read(db, "doc", key)
            assert error.value.status_code == 410


def test_incompatible_room_service_cannot_silently_create_finite_room(live):
    panel, *_ = live
    panel.nodes = {"node": ("localhost", "example")}
    requests = []

    async def post(path, *args, **kw):
        requests.append(path)
        return httpx.Response(200, json={})

    panel.post = post
    with pytest.raises(HTTPException) as error:
        asyncio.run(panel.new_room("node"))
    assert error.value.status_code == 503
    assert requests == ["/workspace/rooms"]


def test_separate_view_and_edit_expiry_and_renewal(live, monkeypatch):
    _, db, *_ = live
    start = now()
    monkeypatch.setattr(guest_edit, "now", lambda: start)
    with db:
        edit = guest_edit.issue(db, "team", "doc", "owner", None)
        view = guest_edit.issue(db, "team", "doc", "owner", None, role="view", download=False)
        editor, viewer = (digest(link["token"].encode()) for link in (edit, view))
        assert edit["expires"] == view["expires"] == start + 7 * 86400
        guest_edit.manage(db, "team", "doc", "owner", "view", days=30)
        start += 7 * 86400
        with pytest.raises(HTTPException) as error:
            guest_edit.read(db, "doc", editor)
        assert error.value.status_code == 410
        _, record = guest_edit.read(db, "doc", viewer)
        assert record["role"] == "view" and not record["download"]
        assert record["expires"] == start + 23 * 86400
        guest_edit.issue(db, "team", "doc", "owner", None)
        guest_edit.manage(db, "team", "doc", "owner", "edit", remove=True)
        assert guest_edit.read(db, "doc", viewer)[1] == record


def test_link_capabilities_checked_again_after_redeem(live, monkeypatch):
    from galpi.guest_actions import GuestCheckpoint
    _, db, *_ = live
    start = now()
    monkeypatch.setattr(guest_edit, "now", lambda: start)
    with db:
        record = guest_edit.records(db, "doc")
        record.update(version=2, expires=start+1, download=False)
        seat = record["sessions"]["guest-id"]
        seat.update(actions=digest(b"synthetic"), viewer=True, alias="열람")
        guest_edit.write(db, "doc", record)
        data = SimpleNamespace(room="room", sessionId="guest-id", credential="synthetic",
                               generation=2, edition=3)
        checkpoint = GuestCheckpoint(data, None)
        for op in ("save", "comment", "download"):
            data.operation = op
            with pytest.raises(HTTPException) as denied:
                checkpoint.check(db, "team", "doc", "room")
            assert denied.value.status_code == 403
        record.update(download=True)
        guest_edit.write(db, "doc", record)
        assert checkpoint.check(db, "team", "doc", "room") == "@guest:열람"
        start += 1
        with pytest.raises(HTTPException) as expired:
            checkpoint.check(db, "team", "doc", "room")
        assert expired.value.status_code == 403
