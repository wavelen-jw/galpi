from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pytest

from tests.galpi.test_accounts import (
    browsers,
    register,
    site,
    EMAIL,
    SECOND,
    LUNA,
    SOLAR,
)

API = LUNA + "/teams"
OTHER = SOLAR + "/teams"


def group(browsers):
    owner, editor, reader = browsers(), browsers(), browsers()
    for c, email in zip([owner, editor, reader], [EMAIL, SECOND, "reader@example.org"]):
        register(c, email)
    team = owner.post(API, json={"title": "민원팀"}).json()["id"]
    path = API + "/" + team
    for c, email, role in [
        (editor, SECOND, "edit"),
        (reader, "reader@example.org", "view"),
    ]:
        assert (
            owner.post(path + "/members", json=dict(email=email, role=role)).status_code
            == 200
        )
        assert c.get(path).status_code == 404
        grant = c.get(OTHER).json()[0]["grantId"]
        assert (
            c.put(path + "/members/" + grant, json=dict(action="accept")).status_code
            == 200
        )
    return owner, editor, reader, path


def upload(c, path, text, params=None):
    return c.post(
        path + "/upload",
        content=text.encode(),
        params=params,
        headers={"x-filename": quote("보고서.txt")},
    )


def test_invitation_badge_matches_visible_pending_grants(browsers):
    owner, invited, outsider = browsers(), browsers(), browsers()
    for client, email in [(owner, EMAIL), (invited, SECOND), (outsider, "other@example.org")]:
        register(client, email)
    def check(client, expected):
        directory = client.get(API).json()
        assert sum(not row["joined"] for row in directory) == expected
        r = client.get(OTHER+"?invitation_count=true")
        assert r.json() == {"count":expected, "received":any(row["joined"] and row["role"] != "owner" for row in directory)} and "no-store" in r.headers["cache-control"]
        return directory

    check(invited, 0)
    for role in ["view","edit"]:
        team = owner.post(API, json={"title": "검토 "+role}).json()["id"]
        assert owner.post(API+"/"+team+"/members",json={"email":SECOND,"role":role}).is_success
    check(outsider, 0)
    check(owner, 0)
    a,b = check(invited, 2)
    def grant(entry):
        return API+"/"+entry["id"]+"/members/"+entry["grantId"]
    assert invited.put(grant(a), json={"action":"accept"}).is_success
    check(invited, 1)
    assert owner.put(grant(b),json={"action":"remove"}).is_success
    check(invited, 0)


def test_published_version_and_revocation(browsers):
    a, b, c, path = group(browsers)
    file = a.post(
        LUNA + "/files",
        content=b"only shared text",
        headers={"x-filename": "saved.txt"},
    ).json()["id"]
    assert b.post(path + "/publish", json={"source": file}).status_code == 404
    result = a.post(path + "/publish", json={"source": file}).json()
    doc = path + "/docs/" + result["doc"]
    first = result["source"]
    raw = doc + "/" + first + "/download"
    assert c.get(raw).content == b"only shared text"
    assert b.get(LUNA + "/files/" + first + "/download").status_code == 404
    assert b.get(LUNA + "/files/" + file + "/download").status_code == 404
    assert a.delete(LUNA + "/files/" + file).is_success
    assert c.get(raw).content == b"only shared text"
    assert (
        b.get(path.replace(API, OTHER), params={"q": "shared"}).json()["docs"][0][
            "head"
        ]
        == first
    )
    assert not c.get(path, params={"q": "private"}).json()["docs"]
    assert upload(c, path, "차단").status_code == 403
    assert c.post(doc + "/notes", json=dict(source=first, body="근거 보완")).status_code == 403
    assert b.post(doc + "/notes", json=dict(source=first, body="근거 보완")).is_success
    note = b.get(doc).json()["notes"][0]
    assert b.put(doc + "/notes/" + note["id"] + "?done=true").is_success
    assert c.get(doc).json()["notes"][0]["done"]
    assert a.put(path, json=dict(title="새 이름")).is_success
    grant = b.get(API).json()[0]["grantId"]
    assert b.put(path + "/members/" + grant, json={"action": "edit"}).status_code == 403
    assert a.put(path + "/members/" + grant, json={"action": "remove"}).is_success
    assert all(b.get(x).status_code == 404 for x in (path, doc, raw))
    assert not b.get(OTHER).json()
    assert c.get(raw).is_success


def test_compare_and_swap(browsers):
    a, b, c, path = group(browsers)
    start = upload(b, path, "자료1").json()
    doc = path + "/docs/" + start["doc"]
    change = dict(
        base=start["source"], final=None, source=start["source"], action="confirm"
    )
    assert b.post(doc + "/versions", json=change).status_code == 403
    assert a.post(doc + "/versions", json=change).is_success
    assert a.post(doc + "/versions", json=change).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        jobs = [
            pool.submit(
                upload, client, path, t, dict(doc=start["doc"], base=start["source"])
            )
            for client, t in ((a, "신버전1"), (b, "신버전2"))
        ]
    assert sorted(j.result().status_code for j in jobs) == [200, 409]
    current = c.get(doc).json()
    assert current["final"] == start["source"] != current["head"]
    restored = a.post(
        doc + "/versions",
        json=dict(
            change, base=current["head"], final=current["final"], action="restore"
        ),
    )
    assert restored.is_success
    assert len(b.get(doc).json()["versions"]) == 3
    assert (
        c.get(doc + "/" + restored.json()["source"] + "/download").content
        == "자료1".encode()
    )
    assert b.put(
        path + "/members/" + b.get(API).json()[0]["grantId"], json={"action": "remove"}
    ).is_success
    assert c.get(doc).json()["versions"][0]["restored"] == start["source"]
    assert b.get(doc).status_code == 404


def test_view_only_transfer_and_cross_space_boundaries(browsers):
    a, b, c, path = group(browsers)
    original = upload(b, path, "기준 문서").json()
    doc = path + "/docs/" + original["doc"]
    text = doc + "/" + original["source"] + "/text"
    grant = c.get(API).json()[0]["grantId"]
    assert a.put(path + "/members/" + grant, json={"action": "view"}).is_success
    assert c.get(text).json()["blocks"][0]["body"] == "기준 문서"
    assert (
        c.post(
            doc + "/notes", json=dict(source=original["source"], body="의견")
        ).status_code
        == 403
    )
    assert c.get(path).json()["role"] == "view"
    assert c.get(path).json()["live"] is False
    alt = API + "/" + a.post(API, json={"title": "다른 업무"}).json()["id"]
    other = upload(a, alt, "다른 업무 문서").json()
    assert a.get(alt, params={"focus": original["doc"]}).status_code == 404
    assert a.get(doc + "/" + other["source"] + "/text").status_code == 404
    assert a.get(doc + "/" + other["source"] + "/download").status_code == 404
    assert (
        a.post(
            doc + "/notes", json=dict(source=other["source"], body="잘못된 대상")
        ).status_code
        == 404
    )
    editor = b.get(API).json()[0]["grantId"]
    old_admin = next(r for r in a.get(path).json()["members"] if r["role"] == "owner")
    assert a.put(path + "/members/" + editor, json={"action": "transfer"}).is_success
    assert b.get(path).json()["role"] == "owner"
    assert a.put(path, json={"title": "불가"}).status_code == 403
    assert b.put(
        path + "/members/" + old_admin["grantId"], json={"action": "remove"}
    ).is_success
    assert a.get(text).status_code == 404
    assert b.get(text).is_success


def test_version_replacement_locked_during_live_and_pending_invitation(browsers, site):
    a, b, c, path = group(browsers)
    initial = upload(b, path, "시작").json()
    doc = path + "/docs/" + initial["doc"]
    base = {"doc": initial["doc"], "base": initial["source"]}
    new = browsers()
    register(new, "invited@example.org")
    assert a.post(
        path + "/members", json=dict(role="edit", email="invited@example.org")
    ).is_success
    pending = new.get(API).json()[0]["grantId"]
    assert (
        b.put(path + "/members/" + pending, json=dict(action="accept")).status_code
        == 403
    )
    assert new.get(doc).status_code == 404
    assert a.put(path + "/members/" + pending, json=dict(action="remove")).is_success
    assert (
        new.put(path + "/members/" + pending, json=dict(action="accept")).status_code
        == 404
    )
    with site.web.work.state.store.db() as db:
        db.execute(
            "INSERT INTO team_rooms(doc,base,room,reservation) VALUES(?,?,?,?)",
            (initial["doc"], initial["source"], "room", "generation"),
        )
    assert upload(a, path, "덮어쓰기", base).status_code == 409
    assert (
        a.post(
            doc + "/versions",
            json=dict(
                base=initial["source"],
                source=initial["source"],
                final=None,
                action="restore",
            ),
        ).status_code
        == 409
    )
    assert len(c.get(doc).json()["versions"]) == 1


@pytest.fixture
def panel_host(browsers, site, monkeypatch):
    """Exercise Galpi over HTTP. Only the partner's private Link transport is simulated."""
    import json
    from pathlib import Path
    from types import SimpleNamespace
    import httpx
    from galpi import team_link, team_panel
    from galpi.backend.store import digest
    from galpi.onedit.policy import ms
    from tests.galpi.test_projection import package
    from tests.galpi.test_website import HOST

    html = b"<html><head></head></html>"
    a, b, c, path = group(browsers)
    first = package("<p><run><t>원문</t></run></p>")
    other = package("<p><run><t>새 글</t></run></p>")
    item = a.post(
        path + "/upload", headers={"X-Filename": "plan.hwpx"}, content=first
    ).json()
    doc = path + "/docs/" + item["doc"]
    room = "a" * 36
    state = dict(
        room=room,
        source=digest(first),
        generation=1,
        edition=2,
        revision=3,
        head=4,
        closed=False,
        lifetime="explicit-close-v1",
        hostOnly=True,
        expiresAt=None,
        recoverUntil=None,
        recoverable=False,
        extensions=[
            "explicit-close-v1",
            "refresh-session-v1",
            "resolve-approval-v1",
            "draft-version-v1",
        ],
    )
    calls = []
    failures = {"header": "room", "finish": True, "receipt": "unknown"}

    def partner(req):
        kind = req.url.path.split("/")[-1]
        calls.append(kind)
        if kind == "index.html":
            return httpx.Response(200, content=html)
        if kind == "apply":
            assert req.headers["authorization"] == "Bearer ws-key"
            if failures["delivery"] == "no_connection":
                raise httpx.ConnectError("offline")
            if failures["delivery"] == "receipt":
                return httpx.Response(200, json={"status": "committed", "revision": 4})
            return httpx.Response(failures["code"])
        if kind == "lookup":
            assert req.headers["authorization"] == "Bearer owner-key"
            if json.loads(req.content).get("finalize"):
                return httpx.Response(200, json={"status": "cancelled"})
            if failures["receipt"] == "committed":
                return httpx.Response(200, json={"status": "committed", "revision": 4})
            return httpx.Response(200, json={"status": "unknown"})
        if kind in ("rooms", "new"):
            assert req.method == "POST" and req.url.path == "/workspace/" + kind
            assert not req.content
            assert req.headers["authorization"] == "Bearer server-only"
            assert req.headers["x-onedit-room"] == "1"
            if kind == "rooms":
                headers = {"X-Onedit-Lifetime": "explicit-close-v1"}
                if failures.get("ttl_only"):
                    headers.clear()
                return httpx.Response(200, headers=headers)
            assert req.headers["x-onedit-mode"] == "host-only-v1"
            assert req.headers["x-onedit-lifetime"] == "explicit-close-v1"
            return httpx.Response(
                201,
                json=dict(
                    id=room, owner="owner-key", hostOnly=True, lifetime="explicit-close-v1"
                ),
            )
        if kind == "start":
            assert req.headers["authorization"] == "Bearer owner-key"
            assert req.content == first and req.headers["x-sha"] == digest(first)
            if "rejection" in failures:
                return httpx.Response(422, text=failures["rejection"])
            return httpx.Response(200, text="b" * 36)
        if kind == "redeem":
            return httpx.Response(
                200,
                content=first,
                headers={
                    "x-document": item["doc"],
                    "x-role": "editor",
                    "x-sha": digest(first),
                    "x-ticket": "ws-key",
                },
            )
        if kind == "preview":
            return httpx.Response(200, json={})
        assert req.headers["authorization"] == "Bearer owner-key"
        if kind == "status":
            return httpx.Response(200, json=state)
        if kind == "admit":
            assert json.loads(req.content)["origin"] == HOST
            return httpx.Response(
                200,
                json=dict(
                    sessionProof=room + ".embed",
                    expiresAt=ms() + 3500000,
                    joinUntil=ms() + 59999,
                ),
            )
        if kind == "approve":
            return httpx.Response(200, json={"proof": "yes"})
        if kind == "export":
            keys = {
                k: str(state[k])
                for k in ("room", "source", "generation", "edition", "revision", "head")
            }
            keys.update(sha=digest(other), original="1")
            if failures["header"]:
                keys[failures["header"]] = "wrong"
            return httpx.Response(
                200,
                content=other,
                headers={
                    "Content-Type": "application/octet-stream",
                    **{"X-" + k: v for k, v in keys.items()},
                },
            )
        if kind == "finish":
            if failures["finish"] == "lost":
                state.update(closed=True, reason="finished")
                raise httpx.ReadTimeout("lost finish acknowledgement")
            return httpx.Response(
                409 if failures["finish"] else 200, json={"closed": True}
            )
        if kind == "revoke":
            return httpx.Response(200, json={"revoked": 1})
        raise AssertionError(kind)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        team_link.httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(partner), **kw),
    )
    monkeypatch.setattr(
        team_link,
        "import_module",
        lambda name: SimpleNamespace(connect=None, WebSocketException=ConnectionError),
    )
    config = Path("test-private.json")
    config.write_text(
        json.dumps(
            dict(
                pin=dict(app=team_panel.APP_2100),
                port=1,
                token="server-only",
                listenHost="127.0.0.1",
                publicOrigin="",
                tls=False,
            )
        )
    )
    config.chmod(0o600)
    manifest = json.dumps({"index.html": digest(html)})
    Path("runtime-files.json").write_text(manifest)
    monkeypatch.setenv("GALPI_LINK_PRIVATE", str(config))
    monkeypatch.setenv("GALPI_LINK_RUNTIME", ".")
    monkeypatch.setattr(
        team_panel, "KITS", {(team_panel.APP_2100, digest(manifest.encode())): ("sdk", 3, "2.1.0")}
    )
    Path("dist/onedit-live.sha256").write_text("sdk")
    stamp = Path("dist/onedit-live.app")
    stamp.write_text("wrong")
    with pytest.raises(ValueError, match="link_panel_app_mismatch"):
        team_link.configured(a.web)
    stamp.write_text(team_panel.APP_2100)
    editor = Path("dist/onedit.json")
    editor.write_text(json.dumps({"version": "2.0.31"}))
    with pytest.raises(ValueError, match="link_personal_editor_mismatch"):
        team_link.configured(a.web)
    editor.write_text(json.dumps({"version": "2.1.0"}))
    link = team_link.configured(a.web)
    a.web.team_link = a.web.work.state.team_link = (
        a.web.work.state.onedit.team_panel
    ) = link

    def join(who, sid):
        return who.post(
            doc + "/panel/join", json=dict(sessionId=sid, base=item["source"])
        )

    return SimpleNamespace(
        a=a, b=b, c=c, path=path, doc=doc, item=item, room=room, link=link,
        join=join, calls=calls, failures=failures, state=state, first=first,
    )


def test_closing_before_ready_retires_only_own_unused_ticket(panel_host):
    from tests.galpi.test_website import FRAME

    host = panel_host
    first = host.join(host.a, "cancel").json()
    other = host.join(host.b, "other").json()
    assert host.a.post(host.doc + "/panel/leave", json={"sessionId": "cancel"}).is_success
    assert host.a.post(FRAME + "/link/open", data={"ticket": first["ticket"]}).status_code == 403
    assert host.b.post(FRAME + "/link/open", data={"ticket": other["ticket"]}).is_success
    replacement = host.join(host.a, "next").json()
    assert host.a.post(host.doc + "/panel/leave", json={"sessionId": "cancel"}).status_code == 403
    assert host.a.post(FRAME + "/link/open", data={"ticket": replacement["ticket"]}).is_success


def test_signed_link_hint_is_metadata_only_and_respects_viewer(panel_host):
    host = panel_host
    link = host.a.post(host.doc + "/guest-link", json={}).json()
    code = dict(doc=link["doc"], token=link["token"])
    path = "/work/guest"
    assert "panelTarget" not in host.c.post(path, json=code).json()
    assert host.join(host.a, "creator").is_success
    note = dict(source=host.item["source"], body="검토 전용 메모")
    assert host.a.post(host.doc + "/notes", json=note).is_success
    entry = host.c.post(path, json=dict(code, account=host.c.headers["X-Galpi-Workspace"]))
    hint = entry.json()["panelTarget"]
    assert hint["doc"]["id"] == code["doc"] and hint["doc"]["head"] == host.item["source"]
    assert hint["owner"] is False and hint["doc"]["canEnd"] is False
    assert hint["doc"]["notes"] == 1 and note["body"] not in entry.text
    assert not any(s in entry.text for s in (link["token"], host.room, "ticket", "members", "sessionProof"))
    assert host.join(host.c, "viewer").json()["role"] == "viewer"
    grant = host.c.get(API).json()[0]["grantId"]
    assert host.a.put(host.path + "/members/" + grant, json={"action":"remove"}).is_success
    assert not host.join(host.c, "removed").is_success


def test_same_worker_waiter_rechecks_room_after_cancel(panel_host, monkeypatch):
    import asyncio

    host = panel_host
    link = host.link
    team = host.path.rsplit("/", 1)[1]
    doc, source = host.item["doc"], host.item["source"]
    create = link.new_room

    async def scenario():
        opening = asyncio.Event()

        async def hold(node):
            if not opening.is_set():
                opening.set()
                await asyncio.Event().wait()
            return await create(node)

        monkeypatch.setattr(link, "new_room", hold)
        def start(c):
            return asyncio.create_task(link.start(
                team, doc, c.headers["X-Galpi-Workspace"], source
            ))
        first = start(host.a)
        await asyncio.wait_for(opening.wait(), 5)
        # The waiting entry must be notified even if the creator is cancelled.
        event = link._starting[asyncio.get_running_loop(), doc]
        waiting = asyncio.Event()
        wait = event.wait

        async def observed():
            waiting.set()
            return await wait()

        monkeypatch.setattr(event, "wait", observed)
        second = start(host.b)
        await asyncio.wait_for(waiting.wait(), 5)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        await asyncio.wait_for(second, 5)
        assert event.is_set() and not link._starting

    asyncio.run(scenario())
    assert host.calls.count("new") == host.calls.count("start") == 1


def test_join_race_ticket_and_removed_routes(panel_host):
    from tests.galpi.test_website import FRAME, HOST

    host = panel_host
    a, b, c = host.a, host.b, host.c
    join, calls = host.join, host.calls
    # A legacy service must never receive a room creation or the document.
    host.failures["ttl_only"] = True
    assert join(a, "old").status_code == 503
    assert calls == ["rooms"]
    del host.failures["ttl_only"]
    # Rejected files must not strand the reservation or leak upstream details.
    for code in ("OPEN_UNSUPPORTED_CONTENT", "OPEN_INVALID_XML", "internal-secret"):
        host.failures["rejection"] = code
        rejected = join(a, "reject")
        assert rejected.status_code == 422
        assert rejected.json()["detail"] == (
            "link_unavailable" if code == "internal-secret" else code
        )
        assert "secret" not in rejected.text
    del host.failures["rejection"]
    calls.clear()
    assert join(c, "view").status_code == 409
    with ThreadPoolExecutor(2) as pool:
        entries = [pool.submit(join, user, sid) for user, sid in [(a, "a"), (b, "b")]]
    results = [entry.result() for entry in entries]
    assert all(r.is_success and "owner-key" not in r.text for r in results)
    assert calls.count("rooms") == calls.count("new") == calls.count("start") == 1
    ticket = {"ticket": results[0].json()["ticket"]}
    assert a.post(FRAME + "/link/open", data=ticket).is_success
    assert a.post(FRAME + "/link/open", data=ticket).status_code == 403
    shared = FRAME + "/r/" + host.room + "/shared/"
    head = {"origin": FRAME, "X-Onedit-Room": "1", "authorization": "Bearer embed"}
    proof = dict(origin=HOST, sessionId="a")
    assert a.post(shared + "redeem", headers=head, json=proof).content == host.first
    assert a.post(shared + "redeem", headers=head, json=proof).status_code == 403
    for action in ("document", "save", "export"):
        assert a.post(shared + action, headers=head, json={}).status_code == 404
    assert a.get(FRAME + "/link/?room=" + host.room).status_code in (403, 404)
    host.link.inventory["index.html"] = "0" * 64
    assert a.get(FRAME + "/ai/live/").status_code == 502
    entry = b.get(API).json()[0]["grantId"]
    assert a.put(host.path + "/members/" + entry, json={"action": "remove"}).is_success
    revoked = {"ticket": results[1].json()["ticket"]}
    assert b.post(FRAME + "/link/open", data=revoked).status_code == 403
    assert a.get(host.doc).json()["head"] == host.item["source"]
    calls.clear()
    assert a.post(host.doc + "/live", params={"base": host.item["source"]}).status_code == 422
    for action in ("join", "status", "recover"):
        params = dict(base=host.item["source"], action=action)
        assert a.post(host.doc + "/live", params=params).status_code == 422
    assert not calls


def test_finish_ack_lost_is_reconciled_once(panel_host):
    h = panel_host
    h.failures["header"] = ""
    generation = h.join(h.a, "first").json()["generation"]
    h.failures["finish"] = "lost"
    result = h.a.post(h.doc + "/live", params=dict(
        action="end", base=h.item["source"], generation=generation))
    assert result.is_success and result.json()["number"] == 2
    assert not h.a.get(h.path).json()["docs"][0]["opened"]
    assert h.calls.count("finish") == h.calls.count("export") == 1


def test_resume_end_requires_exact_saved_point_and_finished_room(panel_host):
    h = panel_host
    h.failures["header"] = ""
    generation = h.join(h.a, "first").json()["generation"]
    params = dict(action="end", base=h.item["source"], generation=generation)
    assert h.a.post(h.doc + "/live", params=params).status_code == 409
    params["base"] = h.a.get(h.doc).json()["head"]
    h.calls.clear()
    h.state.update(closed=True, reason="expired")
    assert h.a.post(h.doc + "/live", params=params).status_code == 410
    h.state.update(reason="finished", revision=4)
    assert h.a.post(h.doc + "/live", params=params).status_code == 409
    assert h.a.get(h.path).json()["docs"][0]["opened"]
    h.state.update(revision=3)
    assert h.a.post(h.doc + "/live", params=params).json()["number"] == 2
    assert not h.a.get(h.path).json()["docs"][0]["opened"]
    assert set(h.calls) == {"status"}


def test_reentry_requires_explicit_close_room(panel_host):
    """A changed partner lifetime cannot cause re-admission or a silent restart."""
    host = panel_host
    generation = host.join(host.a, "first").json()["generation"]
    original = host.state.copy()
    host.calls.clear()
    for change in (
        {"hostOnly": False},
        {"lifetime": "ttl"},
        {"expiresAt": 9999999999999},
        {"recoverUntil": 9999999999999},
        {"recoverable": True},
        {"extensions": ["explicit-close-v1"]},
        {"extensions": ["refresh-session-v1"]},
    ):
        host.state.update(original | change)
        assert host.join(host.b, "next").status_code == 409
    assert set(host.calls) == {"status"}
    host.state.update(original)
    assert host.join(host.b, "next").json()["generation"] == generation
    assert "start" not in host.calls
    assert host.a.get(host.doc).json()["head"] == host.item["source"]


@pytest.mark.parametrize(
    "delivery,code,outcome,automatic",
    [
        ("no_connection", 503, "unknown", False),
        ("stale", 409, "rejected", False),
        ("receipt", 200, "committed", False),
        ("receipt", 200, "committed", True),
        ("lost_response", 502, "unknown", False),
    ],
)
def test_panel_account_edit_and_export_contract(panel_host, site, delivery, code, outcome, automatic):
    import json

    from galpi.backend.store import digest
    from galpi.onedit.policy import ms
    from tests.galpi.test_website import FRAME, HOST

    host = panel_host
    a, b, c, path = host.a, host.b, host.c, host.path
    doc, room, item = host.doc, host.room, host.item
    join, link, calls, failures = host.join, host.link, host.calls, host.failures
    failures.update(delivery=delivery, code=code)
    assert join(c, "view").status_code == 409
    session = join(b, "s").json()
    assert session["canCopySaved"] is True
    assert session["role"] == "editor" and "owner-key" not in json.dumps(session)
    view = join(c, "v").json()
    assert view["role"] == "viewer" and not view["canCopySaved"]
    checkpoint = doc + "/panel/checkpoint"
    assert b.post(checkpoint, json={"sessionId": "v"}).status_code == 403
    assert c.post(checkpoint, json={"sessionId": "v"}).json() == {}
    assert b.post(doc + "/panel/leave", json={"sessionId": "v"}).status_code == 403
    assert b.post(FRAME + "/link/open", data={"ticket": session["ticket"]}).is_success
    url = FRAME + "/r/" + room + "/shared/"
    head = {"origin": FRAME, "X-Onedit-Room": "1", "authorization": "Bearer embed"}
    assert b.post(
        url + "redeem", headers=head, json=dict(origin=HOST, sessionId="s")
    ).is_success
    page = b.get(FRAME + "/ai/live/")
    assert "onedit-host-origins" in page.text and "server-only" not in page.text
    assert "frame-ancestors " + HOST in page.headers["content-security-policy"]
    check_relay(b, link, room)
    head["authorization"] = "Bearer ws-key"
    assert b.post(url + "export", headers=head, json={}).status_code == 404
    snap = dict(
        targetId="t",
        formatDigest="d" * 64,
        sourceSha256=digest("원문".encode()),
        expiresAt=ms() + 200000,
    )
    payload = dict(
        text="수정",
        approve=True,
        model="luna",
        auto_tools=True,
        onedit=dict(mode="edit", panel="s", snapshot=snap, transfer=True, text="원문"),
    )
    assert a.post(LUNA + "/chats/new/send", json=payload).status_code == 403
    assert (
        c.post(
            LUNA + "/chats/new/send",
            json={**payload, "onedit": {**payload["onedit"], "panel": "v"}},
        ).status_code
        == 403
    )
    for invalid in ("가" * 4001, "줄\n\n추가", "문단\r분리"):
        selection = dict(
            payload["onedit"],
            text=invalid,
            snapshot=dict(snap, sourceSha256=digest(invalid.encode())),
        )
        assert (
            b.post(
                LUNA + "/chats/new/send", json=dict(payload, onedit=selection)
            ).status_code
            == 422
        )
    p = dict(
        **snap, proposalId="p", previewDigest="c" * 64, before="원문", after="기본 응답",
        layout={"beforePages": 1, "afterPages": 1},
    )
    if automatic:
        payload["onedit"]["autoSelection"] = True
        site.models[0].replies = ["기본 응답", '{"selectionReplacement":"기본 응답"}']
        question = b.post(LUNA + "/chats/new/send", json=dict(payload, text="무슨 뜻이야?"))
        assert question.is_success
        # Even an exact match to the recorded answer does not permit previewing a question.
        assert b.post(url + "preview", headers=head, json=p).status_code == 409
    response = b.post(LUNA + "/chats/new/send", json=payload)
    assert response.is_success, response.text[:150]
    with a.web.db() as db:
        turn = db.execute("SELECT turn FROM team_panels WHERE sid='s'").fetchone()[0]
    body = dict(sessionId="s", turn=turn, proposal=p)
    review = doc + "/panel/review"
    assert b.post(review, json=body).status_code == 409
    assert (
        b.post(
            url + "preview", headers=head, json={**p, "after": "틀린 문안"}
        ).status_code
        == 409
    )
    assert b.post(url + "preview", headers=head, json=p).is_success
    assert (
        b.post(
            review, json={**body, "proposal": {**p, "previewDigest": "d" * 64}}
        ).status_code
        == 409
    )
    wrong_layout = dict(p, layout={"beforePages": 1, "afterPages": 2})
    assert b.post(review, json=dict(body, proposal=wrong_layout)).status_code == 409
    choice = b.post(review, json=body).json()
    assert choice["operationId"] and "approve" not in calls
    approve = doc + "/panel/approve"
    assert (
        b.post(
            approve, json=dict(**choice, sessionId="s", previewDigest="e" * 64)
        ).status_code
        == 409
    )
    approval = dict(**choice, sessionId="s", previewDigest=p["previewDigest"])
    assert b.post(approve, json=approval).is_success
    assert b.post(approve, json=approval).status_code == 409
    assert calls.count("approve") == 1
    settle = doc + "/panel/reconcile"
    retired = {**choice, "sessionId": "s"}
    assert a.post(settle, json=retired).status_code == 403
    assert b.post(settle, json={**retired, "operationId": "bad"}).status_code == 409
    finalize = doc + "/panel/finalize"
    assert b.post(settle, json=retired).json()["status"] == "unknown"
    assert b.post(finalize, json=retired).json()["status"] == "cancelled"
    assert b.post(settle, json=retired).json()["status"] == "cancelled"
    late = {**choice, "proposalId": "p"}
    assert b.post(url + "apply", headers=head, json=late).status_code == 409
    assert b.post(approve, json=approval).status_code == 409
    new = {**p, "proposalId": "p2", "previewDigest": "a" * 64}
    assert b.post(url + "preview", headers=head, json=new).is_success
    choice = b.post(review, json={**body, "proposal": new}).json()
    assert choice["operationId"] != retired["operationId"]
    current = {**choice, "sessionId": "s"}
    edit = {**choice, "proposalId": "p2"}
    assert b.post(url + "apply", headers=head, json=edit).status_code == 409
    assert b.post(
        approve, json={**current, "previewDigest": new["previewDigest"]}
    ).is_success
    assert b.post(settle, json=retired).json()["status"] == "cancelled"
    assert b.post(url + "apply", headers=head, json=late).status_code == 409
    assert "apply" not in calls
    calls.clear()
    # An interrupted reply must be reconciled without re-applying the edit.
    assert b.post(url + "apply", headers=head, json=edit).status_code == code
    assert b.post(settle, json=current).json()["status"] == outcome
    assert b.post(url + "apply", headers=head, json=edit).status_code == 409
    assert calls.count("apply") == 1
    if outcome != "unknown":
        assert "lookup" not in calls
        return
    if delivery == "no_connection":
        assert b.post(finalize, json=current).json()["status"] == "cancelled"
        assert b.post(url + "apply", headers=head, json=edit).status_code == 409
        assert calls.count("apply") == 1
        return
    failures["receipt"] = "committed"
    assert join(b, "resume").json()["previousApply"] == "committed"
    lookup = b.post(doc + "/panel/lookup", json={**choice, "sessionId": "resume"})
    assert lookup.json() == {"status": "committed", "revision": 4}
    assert b.post(doc + "/panel/leave", json={"sessionId": "resume"}).is_success
    assert join(b, "next").json()["previousApply"] != "committed"
    assert calls.count("apply") == 1
    assert a.put(
        path + "/members/" + b.get(API).json()[0]["grantId"], json={"action": "view"}
    ).is_success
    assert "revoke" in calls
    assert b.post(url + "apply", headers=head, json=choice).status_code == 403
    generation = a.get(path).json()["docs"][0]["generation"]
    params = dict(action="end", base=item["source"], generation=generation)
    for key in [
        "room",
        "revision",
        "generation",
        "edition",
        "original",
        "head",
        "source",
        "sha",
    ]:
        failures["header"] = key
        assert a.post(doc + "/live", params=params).status_code == 502
    assert len(c.get(doc).json()["versions"]) == 1 and "finish" not in calls
    failures["header"] = ""
    assert a.post(doc + "/live", params=params).status_code == 409
    v2 = c.get(doc).json()
    assert len(v2["versions"]) == 2
    assert a.get(path).json()["docs"][0]["opened"]
    assert c.post(checkpoint, json={"sessionId": "v"}).json() == {
        "source": v2["head"], "number": 2, "point": 4, "revision": 3
    }
    # The older base is valid only for save in the same reservation. No
    # duplicate version and no automatic end or cross-room rebasing.
    save = {**params, "action": "save"}
    assert a.post(doc + "/live", params=save).json()["number"] == 2
    for invalid in (params, {**save, "generation": "other"}, {**save, "base": "unrelated"}):
        assert a.post(doc + "/live", params=invalid).status_code == 409
    assert b.post(doc + "/live", params=save).status_code == 403
    failures["finish"] = False
    assert a.post(doc + "/live", params={**params, "base": v2["head"]}).is_success
    assert c.post(checkpoint, json={"sessionId": "v"}).status_code == 403
    assert not a.get(path).json()["docs"][0]["opened"]
    assert len(c.get(doc).json()["versions"]) == 2


def test_live_rich_ranges_and_review_signature():
    from galpi.team_panel import live_text, preview_key
    from starlette.exceptions import HTTPException

    assert live_text("가\n나", True) and not live_text("가\n나")
    assert live_text("가" * 1024) and not live_text("가" * 1025)
    assert live_text("한😀" * 2000, True)
    assert live_text("\n".join(["한"] * 64), True)
    for raw in ["한" * 4001, "가\r\n나", "가\n \n나", "", "\n".join(["한"] * 65)]:
        assert not live_text(raw, True)
    p = dict(
        previewDigest="a" * 64,
        expiresAt=512,
        layout={"beforePages": 1, "afterPages": 2},
    )
    assert preview_key(p, False) == p["previewDigest"]
    assert preview_key(p, True) != preview_key(dict(p, expiresAt=513), True)
    assert preview_key(p, True) != preview_key(
        dict(p, layout=dict(beforePages=1, afterPages=1)), True
    )
    with pytest.raises(HTTPException):
        preview_key(dict(p, layout=dict(beforePages=1, afterPages=False)), True)


@pytest.mark.parametrize("change", ["unchanged", "leave", "replace"])
def test_parallel_transport_requires_completed_redemption(panel_host, change):
    from tests.galpi.test_website import FRAME, HOST

    host = panel_host
    host.link.parallel_redeem = True
    ticket = host.join(host.a, "early").json()["ticket"]
    assert host.a.post(FRAME + "/link/open", data={"ticket": ticket}).is_success

    def redeem():
        response = host.a.post(
            FRAME + "/r/" + host.room + "/shared/redeem",
            headers={"origin": FRAME, "X-Onedit-Room": "1", "Authorization": "Bearer embed"},
            json={"sessionId": "early", "origin": HOST},
        )
        assert response.content == host.first
        if change == "leave":
            assert host.a.post(host.doc + "/panel/leave", json={"sessionId": "early"}).is_success
        if change == "replace":
            replacement = host.join(host.a, "new").json()["ticket"]
            assert host.a.post(FRAME + "/link/open", data={"ticket": replacement}).is_success
            # Even with the same fake upstream credential, the old transport
            # must not pick up the replacement tab's approved seat.
            assert host.a.post(
                FRAME + "/r/" + host.room + "/shared/redeem",
                headers={"origin": FRAME, "X-Onedit-Room": "1", "Authorization": "Bearer embed"},
                json={"sessionId": "new", "origin": HOST},
            ).content == host.first

    check_relay(host.a, host.link, host.room, redeem, reject=change != "unchanged")


def check_relay(client, link, room, redeem=None, *, reject=False):
    """Exercise the actual browser relay and echo only the upstream transport."""
    import asyncio
    from contextlib import asynccontextmanager
    from galpi.team_link import COOKIE
    from tests.galpi.test_website import FRAME

    class Echo:
        def __init__(self):
            self.queue = asyncio.Queue()

        async def send(self, data):
            await self.queue.put(data)

        def __aiter__(self):
            return self

        async def __anext__(self):
            return await asyncio.wait_for(self.queue.get(), timeout=5)

    connected = []

    @asynccontextmanager
    async def socket(name):
        assert name == room
        connected.append(True)
        yield Echo()

    link.socket = socket
    url = FRAME.replace("https://", "wss://") + "/r/" + room + "/live"
    headers = {"origin": FRAME, "cookie": COOKIE + "=" + client.cookies.get(COOKIE)}
    with client.websocket_connect(url, headers=headers) as ws:
        ws.send_json({"type": "enter", "ticket": "ws-key" if redeem else "invalid"})
        assert ws.receive()["code"] == 4003
    assert not connected
    with client.websocket_connect(url, headers=headers) as ws:
        if redeem:
            redeem()
            assert not connected
        ws.send_json({"type": "enter", "ticket": "ws-key"})
        if reject:
            assert ws.receive()["code"] == 4003
            assert not connected
            return
        assert ws.receive_json()["type"] == "enter"
        assert len(connected) == 1
        ws.send_json({"type": "alias", "alias": "other"})
        ws.send_bytes(b"delta")
        assert ws.receive_bytes() == b"delta"
        ws.send_json({"type": "cursor"})
        assert ws.receive_json()["type"] == "cursor"
        ws.send_json([])
        assert ws.receive()["code"] == 4003


def test_team_blank_document_is_owned_by_team_and_isolated(browsers):
    from hashlib import sha256

    a, b, c, path = group(browsers)
    body = {"title": "우리팀.hwpx"}
    assert c.post(path + "/blank", json=body).status_code == 403
    for name in (" ", ".hwpx", "../새 문서"):
        assert a.post(path + "/blank", json={"title": name}).status_code == 422
    x = b.post(path + "/blank", json=body).json()
    y = a.post(path + "/blank", json=body).json()
    assert x["doc"] != y["doc"] and x["source"] != y["source"]
    download = path + "/docs/" + x["doc"] + "/" + x["source"] + "/download"
    assert sha256(c.get(download).content).hexdigest() == (
        "2ef577f1c10c0148af1cc9517d0aa72edfcdfe52011b7e499d086782a7ed5027"
    )
    assert b.get(LUNA + "/files").json() == []
    assert len(a.get(path).json()["docs"]) == 2


def test_closed_workspace_has_no_export_position():
    from fastapi import HTTPException
    from galpi.team_panel import position

    state = {
        "room": "a", "source": "doc", "closed": True,
        "lifetime": "explicit-close-v1", "expiresAt": None, "recoverUntil": None,
        "recoverable": False, "extensions": ["explicit-close-v1", "refresh-session-v1"],
    }
    with pytest.raises(HTTPException) as exc:
        position(state, "a", "doc")
    assert exc.value.status_code == 410
    with pytest.raises(HTTPException) as exc:
        position(state, "b", "doc")
    assert exc.value.status_code == 409


def test_panel_extensions_require_kit_and_capability():
    from galpi.team_panel import LIVE_KITS, KITS, Panel

    assert {"2.1.0", "2.1.1", "2.1.4", "2.1.5", "2.1.6", "2.1.7"} <= LIVE_KITS.keys()
    for version in ("2.1.7", "2.1.8"):
        assert LIVE_KITS[version]["coreCache"] == "shared-sha256-v1"
        assert LIVE_KITS[version]["transport"] == "parallel-redeem-v1"
    assert "entryMetrics" not in LIVE_KITS["2.1.7"]
    assert LIVE_KITS["2.1.8"]["entryMetrics"] == "timing-v1"
    assert {app for app, _ in KITS} == {pin["app"] for pin in LIVE_KITS.values()}
    panel = Panel.__new__(Panel)
    flags = ["resolve-approval-v1", "refresh-session-v1", "explicit-close-v1"]
    for flag in flags:
        assert not panel.supports({}, flag)
        assert not panel.supports({"extensions": flag}, flag)
        assert panel.supports({"extensions": flags}, flag)


def test_checkpoint_binding_requires_exact_origin_and_edition(tmp_path):
    from fastapi import HTTPException
    from galpi.backend.store import Store
    from galpi.team_panel import Panel

    with Store(tmp_path).db() as db:
        db.execute("INSERT INTO team_live_binding VALUES('room','original',1,2)")
        stamp = dict(source="original", generation=1, edition=2)
        assert Panel.bound(db, "room", stamp)["edition"] == 2
        for change in (dict(source="other"), dict(generation=2), dict(edition=1)):
            with pytest.raises(HTTPException) as exc:
                Panel.bound(db, "room", stamp | change)
            assert exc.value.status_code == 409


def test_joint_library_search_and_diff(browsers):
    owner, editor, reader, path = group(browsers)
    old = upload(owner, path, "반딧불이 축제 9월").json()
    doc = path + "/docs/" + old["doc"]
    start = dict(doc=old["doc"], base=old["source"])
    assert owner.post(doc+"/versions", json=dict(base=old["source"], source=old["source"],
                                                   final=None, action="confirm")).is_success
    head = upload(editor, path, "반딧불이 축제 10월", start).json()["source"]
    private = API + "/" + owner.post(API, json={"title":"별도"}).json()["id"]
    other = upload(owner, private, "반딧불이 축제 비공개").json()
    search = OTHER + "/search"
    params = {"q":"반딧불이 축제"}
    assert reader.get(search, params={"q":""}).json()["items"] == []
    hits = reader.get(search, params=params).json()["items"]
    assert {x["source"] for x in hits} == {head,old["source"]}
    assert all(x["head"] == head and x["final"] == old["source"] for x in hits)
    assert [x["source"] for x in reader.get(search, params=dict(params,latest=True)).json()["items"]] == [head]
    url = doc+"/"+old["source"]+"/compare?base="+head
    assert reader.get(url).json()["diff"] == [dict(before="반딧불이 축제 9월",after="반딧불이 축제 10월")]
    assert owner.get(url.replace(old["source"],other["source"])).status_code == 404
    assert reader.get(url.replace(head,old["source"])).status_code == 409
    grant = reader.get(API).json()[0]["grantId"]
    assert owner.put(path+"/members/"+grant,json=dict(action="remove")).is_success
    assert not reader.get(search,params=params).json()["items"]
    assert reader.get(url).status_code == 404


def test_team_copy_is_one_edition_not_a_live_private_link(browsers,site):
    from tests.galpi.test_editions import add, files
    from tests.galpi.test_account_continuity import say
    from tests.galpi.test_website import _thread

    owner, editor, reviewer, path = group(browsers)
    title="독서회.txt"
    v1=add(owner,title,"개인 초안 36명")
    v2=add(owner,title,"공동 검토 40명",base=files(owner)[v1])
    chat=_thread(owner)
    site.models[0].replies=["개인 검토 중"]
    say(owner,chat,"luna","개인메모 개관일",files=[v2])
    shared=owner.post(path+"/publish",json={"source":v2}).json()
    second=upload(owner,path,"추가 안건").json()
    v3=add(owner,title,"개인 변경 50명",base=files(owner)[v2])
    for user in (editor,reviewer):
        assert user.get(chat).status_code==404
        listing=user.get(path).json()
        assert {item['id'] for item in listing['docs']}=={shared['doc'],second['doc']}
        assert "개인메모" not in str(listing)
        for source in (v1,v2,v3):
            assert user.get(LUNA+"/files/"+source+"/download").status_code==404
        copy=user.get(f"{path}/docs/{shared['doc']}/{shared['source']}/download")
        assert copy.content=="공동 검토 40명".encode()

def test_shared_edge_spaces_and_roster(browsers):
    from io import BytesIO
    from zipfile import ZipFile

    owner, editor, reader, path = group(browsers)
    roster = editor.get(path + "?roster=true").json()
    assert set(roster) == {"role", "members"} and roster["role"] == "edit"
    assert not any(m["email"] for m in roster["members"])
    assert len(roster["members"]) == 3

    def publish(suffix, previous=None):
        data = BytesIO()
        with ZipFile(data, "w") as package:
            package.writestr("Contents/section0.xml", f"<section><p><run><t>제목{suffix}</t></run></p></section>")
        params = dict(doc=previous["doc"], base=previous["source"]) if previous else {}
        result = editor.post(path + "/upload", params=params, content=data.getvalue(),
                             headers={"X-Filename": "spacing.hwpx"})
        assert result.is_success
        return result.json()

    start = publish("")
    new = publish("    ", start)
    url = path + "/docs/" + start["doc"] + "/" + start["source"] + "/compare?base=" + new["source"]
    diff = reader.get(url).json()
    assert diff["diff"] == [] and diff["spacing"] == {"before": 0, "after": 4, "lines": 1}
    grant = reader.get(API).json()[0]["grantId"]
    assert owner.put(path + "/members/" + grant, json=dict(action="remove")).is_success
    assert reader.get(path + "?roster=true").status_code == 404
    assert reader.get(url).status_code == 404


def test_native_memo_discussion_by_saved_version(browsers):
    from tests.galpi.test_review import doc, memo, run

    owner, editor, reader, path = group(browsers)
    raw = doc(run("기존")+memo(run("일정 확인"), run("예산 검토")+memo(run("하위 의견")))+run("본문"))
    def put(data, **params):
        result = owner.post(path + "/upload", params=params, content=data,
                            headers={"x-filename":quote("계획.hwpx")})
        assert result.is_success, result.text
        return result.json()
    first = put(raw)
    base = path + "/docs/" + first["doc"]
    v1 = base + "/" + first["source"]
    saved = reader.get(v1 + "/text").json()
    assert saved["blocks"][0]["body"] == "기존본문"
    url = v1 + "/memos"
    page = reader.get(url).json()
    m, child = page["items"]
    assert not page["partial"] and "PRIVATE-AUTHOR" not in str(page)
    assert m["text"] == "일정 확인\n예산 검토" and child["parent"] == m["number"]
    target = url + "/" + m["key"]
    reply = dict(action="reply", body="일정 유지")
    assert reader.post(target, json=reply).status_code == 403
    assert editor.post(target, json=reply).is_success
    assert reader.post(target, json={"action":"resolve"}).status_code == 403
    assert editor.post(target, json={"action":"resolve"}).is_success
    assert editor.post(target, json={"action":"resolve"}).status_code == 409
    assert editor.post(target, json=reply).status_code == 409
    assert owner.post(target, json={"action":"reopen"}).is_success
    assert owner.get(v1+"/download").content == raw
    history = editor.get(url).json()["items"][0]
    assert not history["done"]
    assert [e["action"] for e in history["events"]] == ["reply","resolve","reopen"]
    second = put(doc(run("정정")+memo(run("일정 확인"))),doc=first["doc"],base=first["source"])
    v2 = base + "/" + second["source"] + "/memos"
    assert not owner.get(v2).json()["items"][0]["events"]
    assert editor.post(v2+"/"+m["key"], json=reply).status_code == 409
    assert owner.get(base).json()["notes"] == []
    assert editor.get(url).json()["items"][0] == history
    grant = reader.get(API).json()[0]["grantId"]
    assert owner.put(path + "/members/" + grant, json={"action":"view"}).is_success
    assert reader.post(target, json=reply).status_code == 403
    grant = reader.get(API).json()[0]["grantId"]
    assert owner.put(path + "/members/" + grant, json={"action":"remove"}).is_success
    assert reader.get(url).status_code == reader.post(target,json=reply).status_code == 404


def test_recent_coauthor_role_and_revocation(browsers):
    owner, editor, viewer, path = group(browsers)
    doc = owner.post(path + "/blank", json={"title": "소식.hwpx"}).json()["doc"]
    for client, role in [(owner, "owner"), (editor, "edit")]:
        recent = client.get(API + "/coauthor").json()
        assert [(row["doc"], row["role"]) for row in recent] == [(doc, role)]
    assert viewer.get(API + "/coauthor").json() == []
    grant = editor.get(API).json()[0]["grantId"]
    assert owner.put(path + "/members/" + grant, json={"action":"remove"}).is_success
    assert editor.get(API + "/coauthor").json() == []
    assert editor.get(path).status_code == 404


def test_saved_reader_is_bound_to_grant_and_version(browsers):
    from galpi.backend.store import digest
    from tests.galpi.test_projection import package

    owner, editor, viewer, path = group(browsers)
    raw = package("<p><run><t>보존</t></run></p>")
    item = owner.post(path + "/upload", headers={"X-Filename":"shared.hwpx"}, content=raw).json()
    team = viewer.get(API).json()[0]
    start = API + "/reader/start"
    data = dict(team=team["id"], grant=team["grantId"], doc=item["doc"],
                source=item["source"], sha256=digest(raw), size=len(raw))
    assert editor.post(start, json=data).status_code == 403
    assert viewer.post(start, json=dict(data,sha256="0"*64)).status_code == 403
    assert viewer.post(start, json=dict(data,source="other")).status_code == 404
    plan = viewer.post(start, json=data).json()
    assert plan["file"]["scope"] == "readonly" and plan["permissions"] == ["read","lifecycle"]
    proof = {k:plan[k] for k in ("sessionId","sessionProof")}
    check = API + "/reader/check"
    assert viewer.post(check, json=proof).is_success
    assert editor.post(check, json=proof).status_code == 403
    assert owner.put(path + "/members/" + data["grant"], json={"action":"remove"}).is_success
    assert viewer.post(check, json=proof).status_code == 404
    assert viewer.post(start, json=data).status_code == 404
    assert owner.post(path + "/members",json=dict(email="reader@example.org",role="view")).is_success
    grant = viewer.get(API).json()[0]["grantId"]
    assert viewer.put(path + "/members/" + grant, json={"action":"accept"}).is_success
    assert viewer.post(check, json=proof).status_code == 403
    assert viewer.post(start, json=dict(data,grant=grant)).is_success


def test_end_room_is_bound_to_the_current_starter_grant(browsers):
    from fastapi import HTTPException
    from galpi.team_access import end_authority

    a, b, c, path = group(browsers)
    team = path.split("/")[-1]
    saved = a.post(path + "/blank", json={"title":"test.hwpx"}).json()
    doc = saved["doc"]
    owner, editor, viewer = (client.headers["X-Galpi-Workspace"] for client in (a,b,c))
    with a.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO team_rooms(doc,base,room,opened,reservation) VALUES(?,?,?,1,?)",
                   (doc, saved["source"], "active", "generation"))
        db.execute("INSERT INTO team_room_access VALUES(?,?,?,?)", ("active", editor, "old", "starter"))
        end_authority(db, team, doc, owner)
        for account in (editor, viewer):
            with pytest.raises(HTTPException) as err:
                end_authority(db, team, doc, account)
            assert err.value.status_code == 403
    assert not b.get(path).json()["docs"][0]["canEnd"]
    with a.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""UPDATE team_room_access SET grant_id=(
                    SELECT grant_id FROM team_members WHERE team=? AND account=?) WHERE room='active'""",
                   (team, editor))
        end_authority(db, team, doc, editor)
    assert b.get(path).json()["docs"][0]["canEnd"]


def test_directory_creator_matches_visible_roster(browsers):
    owner, editor, reader, path = group(browsers)
    for client in (owner, editor, reader):
        item = client.get(API).json()[0]
        members = client.get(path).json()["members"]
        creator = next(m for m in members if m["role"] == "owner")
        assert item["creator"] == creator["name"] and "-" in item["creator"]
        assert "identity" not in item and "duplicate" not in item
