"""Closed-network ClovaNote proof. Disposable PostgreSQL, fake issuer/API and Recorder only."""
import asyncio
import json
import os
from pathlib import Path

import certifi
import httpx
import pytest

from galpi.clovanote_source import routes
from galpi.connector_network import NetworkPolicy
from galpi.institution_oidc import CALLBACK
from galpi.website import Site
from tests.galpi.clovanote_mock import AUDIENCE, ClovaPortal
from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import get_api
from tests.galpi.test_connector_config import settings
from tests.galpi.test_connector_use import user
from tests.galpi.test_institution_oauth import start, expire
from tests.galpi.test_website import LUNA, SOLAR, _thread, site


@pytest.fixture
def notes_lab(browsers, site, tmp_path, monkeypatch, settings, request):
    portal = ClovaPortal()
    members = {}
    for subject, email in (("staff", "staff@example.org"), ("other", SECOND)):
        c = browsers()
        register(c, email)
        members[subject] = c.headers["X-Galpi-Workspace"]
    links = tmp_path / "links.json"
    links.write_text(json.dumps(dict(issuer=portal.issuer, links=[
        dict(subject=sub, workspace=uid) for sub, uid in members.items()])))
    paths = list(routes(AUDIENCE).values())
    (tmp_path / "institution-ca.pem").write_bytes(Path(certifi.where()).read_bytes())
    monkeypatch.setenv("GALPI_AUTH_MODE", "institution")
    monkeypatch.setenv("GALPI_CONNECTORS_MODE", "closed")
    monkeypatch.setenv("GALPI_INSTITUTION_LINKS", str(links))
    monkeypatch.setenv("GALPI_OIDC_FILE", portal.config(tmp_path, paths))
    monkeypatch.setenv("GALPI_OPS_ADMINS", members["staff"])
    settings(get_api(key="clovanote", name="클로바노트", endpoint=paths[0], auth="bearer",
                     clovanote_workspace="org-A", personal=True, oauth="records", auto_enable=True,
                     audience="selected", orgs=[portal.issuer], **getattr(request, "param", {})),
             routes=[dict(endpoint=p, ip="10.246.144.11") for p in paths])

    def transport(self, url):
        assert not self.allow_public and url in paths
        return httpx.MockTransport(portal.notes)

    monkeypatch.setattr(NetworkPolicy, "transport", transport)
    app = Site.members(site.web.legacy, site.web.work, site.web.archive)
    app.connectors.provider.transport = lambda url: httpx.MockTransport(portal.handle)
    assert not app.connectors.network.allow_public and not portal.calls

    def member(subject="staff"):
        client = browsers(app)
        client.issuer_lab = portal
        client.headers["X-Galpi-Workspace"] = members[subject]
        login(client, subject=subject)
        return client

    return member, portal, site.models[0]


def login(c, item=None, subject="staff"):
    start(c, item, subject)
    assert c.post(CALLBACK).is_success


def connect(c, subject="staff"):
    item, = user(c, "list")["items"]
    assert item["clovanote"] and item["personal"] and item["oauth"] == "클로바노트"
    login(c, item, subject=subject)
    return item


def stages(c, item):
    hit, _ = user(c, "search", item, query="")["records"]
    preview, = user(c, "read", item, token=hit["token"])["records"]
    chosen, = user(c, "select", item, token=preview["token"])["records"]
    return hit, preview, chosen


def blocked(c, tokens, status=409, **options):
    data = dict(text="녹취 확인", approve=True, model="luna", auto_tools=True, connectors=tokens)
    resp = c.post(_thread(c) + "/send", json={**data, **options})
    assert resp.status_code == status, resp.text[:120]


def test_explicit_transcript_only(notes_lab):
    member, portal, model = notes_lab
    c = member()
    item, = user(c, "list")["items"]
    user(c, "search", item, query="", status=403)
    user(c, "credential", item, secret="manual", status=403)
    start(c, item, "other")
    assert c.post(CALLBACK).status_code == 403
    assert not portal.calls
    item = connect(c)
    hit, preview, chosen = stages(c, item)
    assert len(portal.calls) == 3
    assert "김진행" not in hit["body"] and preview["body"] == chosen["body"]
    assert len({r["token"] for r in (hit, preview, chosen)}) == 3
    assert user(c, "list", tokens=[r["token"] for r in (hit, preview, chosen)])["valid"] == [chosen["token"]]
    user(c, "select", item, token=hit["token"], status=409)
    for row in (hit, preview):
        blocked(c, [row["token"]])
    blocked(c, [chosen["token"]], approve=False, status=403)
    assert not model.inputs and len(portal.calls) == 3
    model.replies = ["확인 [S1]"]
    turn = say(c, _thread(c), "luna", "이 회의의 발언 확인", connectors=[chosen["token"]])
    assert len(model.inputs) == 1 and len(portal.calls) == 5
    serialized = json.dumps(model.inputs[0], ensure_ascii=False)
    payload, = json.loads(model.inputs[0][0]["content"][0]["text"].split("\n", 1)[1])
    assert payload["title"] == "시범 운영 회의"
    assert payload["source_name"] == "클로바노트"
    assert payload["body"] == preview["body"]
    for block in portal.data["staff"]["note-1"]["scripts"]:
        assert block["text"] in payload["body"]
    for text in ("김진행", "이검토", "화자 미상", "00:00:00.123", "00:00:02.345", "00:00:08.123"):
        assert serialized.count(text) == 1
    assert all(k not in serialized for k in ("note-1", "attendee-only", "block-only", "summary-only",
        "시설 점검", "미선택 녹취록", "다른 사용자 전용", "org-A", chosen["token"], *portal.tokens, *portal.refresh))
    citation = LUNA + "/turns/" + turn + "/references/1"
    cited = c.get(citation).json()
    assert cited["excerpt"] == preview["body"]
    assert cited["title"] == "클로바노트 · 시범 운영 회의"
    user(c, "disconnect", item)
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_connector_results WHERE connector=?", (item["id"],)).fetchone()
    assert c.get(citation).status_code == 404
    assert "revoke" in portal.oauth_calls
    assert not any(v["aud"] == AUDIENCE for v in portal.tokens.values())
    blocked(c, [chosen["token"]])
    connect(c)
    blocked(c, [chosen["token"]])
    assert len(model.inputs) == 1


def test_account_tenant_cursor_and_same_note_id(notes_lab):
    member, portal, model = notes_lab
    a, b = member(), member("other")
    item = connect(a)
    connect(b, "other")
    portal.page_size = 1
    first = user(a, "search", item, query="", userId="other", workspaceId="org-B")
    cursor = first["nextCursor"]
    assert cursor != "cursor-1" and len(first["records"]) == 1
    assert portal.calls == ["/v1.0/users/staff/ainote/notes"]
    user(b, "search", item, query="", cursor=cursor, status=409)
    user(a, "search", item, query="changed", cursor=cursor, status=409)
    assert "시설 점검" in user(a, "search", item, query="", cursor=cursor)["records"][0]["title"]
    assert "시범 운영" in user(a, "search", item, query="검토")["records"][0]["title"]
    assert portal.calls[-1].endswith("/ainote/search")
    assert user(a, "search", item, query="zzzzz")["records"] == []
    portal.page_size = 20
    hit, preview, chosen = stages(a, item)
    user(b, "read", item, token=hit["token"], status=409)
    user(b, "select", item, token=preview["token"], status=409)
    blocked(b, [chosen["token"]])
    blocked(a, [chosen["token"]], model="solar")
    own = stages(b, item)[2]
    assert "다른 사용자 전용" in own["body"] and "전체 확대" not in own["body"]
    uid = a.headers["X-Galpi-Workspace"]
    a.web.connectors.organizations[uid] = "different-organization"
    assert not user(a, "list")["items"]
    user(a, "search", item, query="", status=403)
    blocked(a, [chosen["token"]])
    assert not model.inputs


def test_stale_or_cross_tenant_response_never_replaces_preview(notes_lab):
    member, portal, model = notes_lab
    c = member()
    item = connect(c)
    _, preview, chosen = stages(c, item)
    raw = portal.data["staff"]["note-1"]
    raw["scripts"][0]["text"] = "표시한 뒤에 바뀐 녹취록"
    user(c, "select", item, token=preview["token"], status=409)
    blocked(c, [chosen["token"]])
    for key, forged in (("workspaceId", "org-B"), ("userId", "other"), ("noteId", "note-2")):
        original, raw[key] = raw[key], forged
        blocked(c, [chosen["token"]])
        raw[key] = original
    raw["workspaceId"] = "org-B"
    user(c, "search", item, query="", status=502)
    assert not model.inputs


def test_refresh_revocation_and_no_partial_admission(notes_lab):
    member, portal, model = notes_lab
    c = member()
    item = connect(c)
    expire(c)
    _, _, chosen = stages(c, item)
    assert portal.rotations == 1
    first, second = user(c, "search", item, query="")["records"]
    detail, = user(c, "read", item, token=second["token"])["records"]
    chosen2, = user(c, "select", item, token=detail["token"])["records"]
    del portal.data["staff"]["note-2"]
    blocked(c, [chosen["token"], chosen2["token"]])
    assert not model.inputs
    grant, = [v for v in portal.tokens.values() if v["aud"] == AUDIENCE]
    grant["active"] = False
    blocked(c, [chosen["token"]])
    user(c, "read", item, token=first["token"], status=403)
    assert not user(c, "list", tokens=[chosen["token"]])["valid"]
    assert not model.inputs


def test_503_does_not_silently_use_cache_and_file_is_explicit(notes_lab):
    member, portal, model = notes_lab
    c = member()
    item = connect(c)
    _, _, chosen = stages(c, item)
    portal.status = 503
    user(c, "search", item, query="", status=502)
    blocked(c, [chosen["token"]])
    assert not model.inputs
    calls = list(portal.calls)
    document = upload(c, LUNA, "[00:03:01.007] 기록자  수동 녹취 파일 확인", "meeting.txt")
    assert not model.inputs
    say(c, _thread(c), "luna", "첨부 문서에서 발언을 확인해 줘", files=[document])
    assert len(model.inputs) == 1
    text = str(model.inputs[0])
    assert "수동 녹취 파일 확인" in text and "00:03:01.007" in text and "전체 확대" not in text
    assert portal.calls == calls


@pytest.mark.parametrize("status", [401, 403])
def test_access_failure_ends_grant(notes_lab, status):
    member, portal, model = notes_lab
    c = member()
    item = connect(c)
    _, _, selected = stages(c, item)
    portal.status = status
    user(c, "search", item, query="", status=401)
    portal.status = 200
    blocked(c, [selected["token"]])
    user(c, "search", item, query="", status=403)
    assert not model.inputs


def test_reopening_source_checks_provider_even_after_successful_send(notes_lab):
    member, portal, model = notes_lab
    c = member()
    item = connect(c)
    chosen = stages(c, item)[2]
    model.replies = ["모의 수신 [S1]"]
    turn = say(c, _thread(c), "luna", "확인해 줘", connector=chosen["token"])
    citation = LUNA + "/turns/" + turn + "/references/1"
    before = len(portal.calls)
    response = c.get(citation)
    assert response.json()["excerpt"] == chosen["body"] and len(portal.calls) == before + 1
    assert "_note" not in response.text and "note-1" not in response.text
    portal.status = 503
    assert c.get(citation).status_code == 404
    portal.status = 200
    portal.data["staff"]["note-1"]["scripts"][0]["text"] = "새로 수정된 원문"
    assert c.get(citation).status_code == 404
    portal.status = 403
    assert c.get(citation).status_code == 404
    assert not user(c, "list", tokens=[chosen["token"]])["valid"]
    assert len(model.inputs) == 1


@pytest.mark.parametrize("scope", ["openid", "ainote", "openid ainote.read audit.read"])
def test_grant_must_match_read_only_scope(notes_lab, scope):
    member, portal, model = notes_lab
    c = member()
    item, = user(c, "list")["items"]
    start(c, item)
    regular = portal.handle

    def wrong_scope(request):
        result = regular(request)
        if request.url.path.endswith("/token"):
            result = httpx.Response(200, json=dict(result.json(), scope=scope))
        return result

    c.web.connectors.provider.transport = lambda url: httpx.MockTransport(wrong_scope)
    assert c.post(CALLBACK).status_code == 403
    user(c, "search", item, query="", status=403)
    assert not portal.calls and not model.inputs


def test_disconnect_during_final_read_prevents_dispatch(notes_lab):
    member, portal, model = notes_lab
    c = member()
    item = connect(c)
    selected = stages(c, item)[2]
    before = portal.notes

    def revoke_on_read(request):
        result = before(request)
        user(c, "disconnect", item)
        return result

    portal.notes = revoke_on_read
    blocked(c, [selected["token"]])
    assert not model.inputs and not user(c, "list", tokens=[selected["token"]])["valid"]


def test_expired_choice(notes_lab):
    member, portal, model = notes_lab
    c = member()
    item = connect(c)
    chosen = stages(c, item)[2]
    with c.web.db() as db:
        db.execute("UPDATE galpi_connector_results SET expires=0 WHERE token=?", (chosen["token"],))
    before = len(portal.calls)
    blocked(c, [chosen["token"]])
    assert len(portal.calls) == before and not model.inputs


def test_previous_transcript_is_not_automatically_replayed(notes_lab):
    member, portal, model = notes_lab
    c = member()
    item = connect(c)
    path = _thread(c)
    model.replies = ["선택한 녹취에서 파생된 비공개 응답", "일반 답변"]
    say(c, path, "luna", "첫 번째 발언을 알려줘", connector=stages(c, item)[2]["token"])
    count = len(portal.calls)
    say(c, path, "luna", "다음 질문")
    assert "파생된 비공개" not in str(model.inputs[1]) and "전체 확대" not in str(model.inputs[1])
    assert len(portal.calls) == count


@pytest.mark.parametrize("case", ["valid", "refresh", "revoked", "expired", "unavailable",
                                  "updated", "replaced", "late_denial", "refresh_denied",
                                  "refresh_unavailable", "second_removed", "disconnect_final"])
def test_delayed_note(notes_lab, monkeypatch, case):
    member, portal, model = notes_lab
    c = member()
    item = connect(c)
    _, _, chosen = stages(c, item)
    tokens = [chosen["token"]]
    if case == "second_removed":
        _, hit = user(c, "search", item, query="")["records"]
        detail, = user(c, "read", item, token=hit["token"])["records"]
        extra, = user(c, "select", item, token=detail["token"])["records"]
        tokens.append(extra["token"])
    path = _thread(c)
    stream = model.stream
    secret = "검증 전에는 공개 금지"
    model.replies = [secret]
    completed = []

    async def delayed(*args, **kwargs):
        # Optional real-time run without touching the 30s lease.
        delay = float(os.environ.get("CLOVA_TEST_DELAY", "0")) if case == "valid" else 0
        await asyncio.sleep(delay or .01)
        if case in ("refresh", "refresh_denied", "refresh_unavailable"):
            expire(c)
            if case == "refresh_denied":
                portal.refresh.clear()
            if case == "refresh_unavailable":
                portal.fault = "token"
        elif case == "replaced":
            await asyncio.to_thread(user, c, "disconnect", item)
            await asyncio.to_thread(connect, c)
        elif case not in ("late_denial", "disconnect_final"):
            with c.web.db() as db:
                if delay:
                    from galpi.backend.store import now
                    assert db.execute("SELECT checked_until FROM galpi_oauth WHERE connector<>''").fetchone()[0] <= now()
                else:
                    db.execute("UPDATE galpi_oauth SET checked_until=0 WHERE connector<>'' AND checked_until>0")
                if case == "expired":
                    db.execute("UPDATE galpi_oauth SET expires=0 WHERE connector<>''")
        async for event in stream(*args, **kwargs):
            yield event
            if event[0] == "delta":
                with c.web.db() as db:
                    assert not db.execute("SELECT answer FROM turns WHERE status='running'").fetchone()[0]
                if case in ("revoked", "late_denial"):
                    portal.status = 403
                if case == "unavailable":
                    portal.status = 503
                if case == "second_removed":
                    del portal.data["staff"]["note-2"]
                if case == "disconnect_final":
                    original = portal.notes

                    def disconnect_after_read(request):
                        result = original(request)
                        user(c, "disconnect", item)
                        return result

                    portal.notes = disconnect_after_read
                if case == "updated":
                    portal.data["staff"]["note-1"]["scripts"][0]["text"] = "수정됨"
            if event[0] == "response":
                completed.append(event[1]["status"])

    monkeypatch.setattr(model, "stream", delayed)
    response = c.post(path + "/send", json=dict(text="회의 정리", approve=True, model="luna",
                      auto_tools=True, use_attached=True, connectors=tokens))
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert completed == ["completed"] and len(model.inputs) == 1
    assert events[-1]["type"] == "done"
    result = events[-1]["value"]
    with c.web.db() as db:
        turn = (result["turn"],)
        answer, refs = db.execute("SELECT answer,refs FROM turns WHERE id=?", turn).fetchone()
        if case in ("valid", "refresh"):
            assert result["status"] == "completed" and answer == secret
            assert [e["value"] for e in events if e["type"] == "delta"] == [secret]
            assert len(portal.calls) == 6 and portal.rotations == int(case == "refresh")
        else:
            assert result["status"] == "cancelled" and result["error"] == "permissions_changed"
            assert secret not in response.text and not answer and not json.loads(refs)
            assert not db.execute("SELECT 1 FROM items WHERE turn=?", turn).fetchone()
            assert not db.execute("SELECT 1 FROM galpi_connector_citations WHERE turn=?", turn).fetchone()


@pytest.mark.parametrize("notes_lab", [{"models": ["luna", "solar"]}], indirect=True)
def test_solar_model_receives_original_title(notes_lab, site):
    member, _, _ = notes_lab
    c = member()
    item = connect(c)
    hit, _ = user(c, "search", item, model="solar", query="")["records"]
    preview, = user(c, "read", item, model="solar", token=hit["token"])["records"]
    chosen, = user(c, "select", item, model="solar", token=preview["token"])["records"]
    say(c, _thread(c, SOLAR), "solar", "회의결과를 정리해 줘", connectors=[chosen["token"]])
    inputs, = site.models[1].inputs
    payload, = json.loads(inputs[0]["content"][0]["text"].split("\n", 1)[1])
    assert payload["title"] == "시범 운영 회의" and payload["source_name"] == "클로바노트"
    assert payload["body"] == preview["body"] and "미선택 녹취록" not in str(inputs)
