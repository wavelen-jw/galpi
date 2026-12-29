"""Member-only lookups, explicit selection and downstream source permissions."""
import json

import httpx
import pytest

from galpi import work_bin
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import FIRST, get_api, operator, post, save
from tests.galpi.test_website import LUNA, _thread, site

URL = "/work/connectors"


def user(c, action, item=None, *, status=200, model="luna", **kw):
    if item:
        kw.update(id=item["id"], revision=item["revision"])
    response = c.post(URL, json=dict(model=model, action=action, **kw))
    assert response.status_code == status, response.text[:300]
    assert "no-store" in response.headers["cache-control"]
    assert not any(k in response.text for k in (FIRST, "Authorization", "locator", "_secret", "private-error"))
    return response.json()


def setup(c, **kw):
    calls = []

    def remote(request):
        calls.append(request)
        if "lookup" in request.url.params:
            return httpx.Response(200, json=dict(title="선택 원문", id="returned", body="selected-payload",
                                                url="https://example.org/read", version="r2"))
        return httpx.Response(200, json=[dict(title="일부", key="returned", body="preview-only"),
                                         dict(title="나머지", key="second", body="other-payload")])

    c.web.connectors.transport = lambda endpoint: httpx.MockTransport(remote)
    item = save(c, get_api(auth="bearer", search_param="q", read_param="lookup", **kw), FIRST)
    post(c, "test", item, query="공개 시험")
    calls.clear()
    active, = post(c, "enable", item)["items"]
    return active, calls


def test_member_search_permission_and_scope_binding(operator, browsers, site):
    c, recipient = operator, browsers()
    assert recipient.post(URL, json={}).status_code == 403
    register(recipient, SECOND)
    uid = recipient.headers["X-Galpi-Workspace"]
    c.web.connectors.organizations[uid] = "수신 기관"
    item, calls = setup(c, audience="selected", orgs=["수신 기관"])
    assert not user(c, "list")["items"]
    user(c, "search", item, query="조회", status=403)
    assert not user(recipient, "list", model="solar")["items"]
    source, = user(recipient, "list")["items"]
    assert source["host"] == "example.org" and not {"users","orgs","endpoint","auth"} & source.keys()
    user(recipient, "search", item, model="solar", status=403)
    user(recipient, "read", item, token="f"*32, locator="forged", status=409)
    assert not calls
    token = user(recipient, "search", item, query="조회")["records"][0]["token"]
    c.web.connectors.organizations.clear()
    user(recipient, "read", item, token=token, status=403)
    assert len(calls) == 1
    path = _thread(recipient)
    rejected = recipient.post(path+"/send", json=dict(text="질문",approve=True,auto_tools=True,
                                                      model="luna",connector=token))
    assert rejected.status_code == 409 and not site.models[0].inputs


def test_no_selection_replay_or_arbitrary_read_and_revocation(operator, browsers, site):
    c, other = operator, browsers()
    register(other, SECOND)
    item, calls = setup(c)
    mob = site.models[0]
    path = _thread(c)
    say(c, path, "luna", "private-prior")
    assert not calls
    hit, _ = user(c, "search", item, query="공개 검색어", endpoint="https://ignored.example.org")["records"]
    assert len(calls) == 1 and dict(calls[0].url.params) == {"q":"공개 검색어"}
    assert calls[0].headers["Authorization"] == "Bearer " + FIRST and not calls[0].content
    user(other, "read", item, token=hit["token"], status=409)
    chosen, = user(c, "read", item, token=hit["token"], locator="forged", query="discard")["records"]
    assert not chosen["can_read"] and len(calls) == 2 and dict(calls[1].url.params) == {"lookup":"returned"}
    token = chosen["token"]
    user(c, "read", item, token=token, status=409)
    for client, model in ((other,"luna"), (c,"solar")):
        rejected = client.post(_thread(client)+"/send", json=dict(text="질문",approve=True,auto_tools=True,
                                                                   model=model,connector=token))
        assert rejected.status_code == 409
    assert len(mob.inputs) == 1 and not site.models[1].inputs
    mob.replies = ["derived-1 [S1]", "derived-2"]
    tid = say(c, path, "luna", "어떤 자료인가요", connector=token)
    inputs = str(mob.inputs[-1])
    assert inputs.count("selected-payload") == 1
    assert all(word not in inputs for word in (FIRST, "other-payload","preview-only",token,hit["token"]))
    assert c.get(path).json()["turns"][-1]["question"] == "어떤 자료인가요"
    citation = LUNA+"/turns/"+tid+"/references/1"
    reference = c.get(citation).json()
    assert reference["url"] == "https://example.org/read" and reference["version"] == "r2"
    assert reference["excerpt"] == "selected-payload"
    assert not other.get(citation).is_success
    child = say(c, path, "luna", "다시 설명")
    with c.web.db() as db:
        rows = db.execute("SELECT record FROM galpi_live_use WHERE connection LIKE 'C.%'").fetchall()
        assert {row[0] for row in rows} == {tid, child}
    assert "derived-1" in str(mob.inputs[-1])
    say(c, path, "solar", "다른 모델로 질문")
    assert "derived-" not in str(site.models[1].inputs)
    post(c, "pause", item)
    assert c.get(citation).status_code == 404
    say(c, path, "luna", "같은 모델로 질문")
    assert "derived-" not in str(mob.inputs[-1]) and "selected-payload" not in str(mob.inputs[-1])
    assert len(calls) == 2


@pytest.mark.parametrize("change", ["pause","expire","error"])
def test_authority_after_remote_and_expired_result_cleanup(operator, change):
    c = operator
    item, calls = setup(c)
    token = user(c, "search", item, query="자료")["records"][0]["token"]

    def remote(request):
        if change == "pause":
            post(c, "pause", item)
        elif change == "expire":
            with c.web.db() as db:
                db.execute("UPDATE galpi_connector_results SET expires=0")
        else:
            return httpx.Response(503, text="private-error")
        return httpx.Response(200, json=dict(id="returned", body="discard-late-reply"))

    c.web.connectors.transport = lambda endpoint: httpx.MockTransport(remote)
    error = user(c, "read", item, token=token, status=502 if change=="error" else 409)
    assert "discard-late-reply" not in str(error)
    if change == "error":
        assert "503" in post(c, "list")["items"][0]["error"]
    else:
        work_bin.purge(c.web.work.state.store)
        with c.web.db() as db:
            assert not db.execute("SELECT 1 FROM galpi_connector_results").fetchone()


def test_restore_excludes_secrets_and_previews_and_disables_auth(operator, tmp_path, monkeypatch):
    from tests.galpi.test_pg_backup import restored_store
    c = operator
    item, _ = setup(c)
    user(c, "search", item, query="자료")
    with restored_store(c.web.work.state.store.root, tmp_path, monkeypatch) as store:
        assert not (store.objects / "connector-secrets").exists()
        with store.db() as db:
            assert not db.execute("SELECT 1 FROM galpi_connector_results").fetchone()
            saved = json.loads(db.execute("SELECT config FROM galpi_connectors WHERE id=?", (item["id"],)).fetchone()[0])
            assert not saved["enabled"] and not saved["tested"] and not saved["has_secret"]
            assert "_secret" not in saved and saved["revision"] > item["revision"]


@pytest.mark.parametrize("inherited", [False, True])
def test_revoke_while_model_generates_cancels_direct_and_derived_replies(operator, site, inherited):
    import asyncio
    c = operator
    item, _ = setup(c)
    token = user(c, "search", item, query="자료")["records"][0]["token"]
    path = _thread(c)
    if inherited:
        say(c, path, "luna", "첫 답변", connector=token)
        token = None
    provider = site.models[0]
    previous = provider.stream

    async def paused(*args, **kwargs):
        await asyncio.to_thread(post, c, "pause", item)
        async for event in previous(*args, **kwargs):
            yield event

    provider.stream = paused
    reply = c.post(path+"/send", json=dict(text="후속 요청",approve=True,auto_tools=True,
                                          parent=c.get(path).json()["head"],model="luna",connector=token))
    reply.raise_for_status()
    events = [json.loads(line[6:]) for line in reply.text.splitlines() if line.startswith("data: ")]
    result = events[-1]["value"]
    assert result["status"] == "cancelled"
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_connector_citations WHERE turn=?", (result["turn"],)).fetchone()
        assert not db.execute("SELECT 1 FROM items WHERE turn=?", (result["turn"],)).fetchone()


def test_result_workspace_epoch_and_hidden_scope(operator):
    c = operator
    item, calls = setup(c)
    hit = user(c, "search", item, query="자료")["records"][0]
    user(c, "read", item, token=hit["token"], workspace="없는공간", status=404)
    with c.web.db() as db:
        db.execute("UPDATE galpi_connector_results SET workspace='other'")
    user(c, "read", item, token=hit["token"], status=409)
    with c.web.db() as db:
        db.execute("UPDATE galpi_connector_results SET workspace='',epoch=epoch+1")
    user(c, "read", item, token=hit["token"], status=409)
    assert len(calls)==1


def test_distinct_connections_revisions_and_inherited_claims(operator, site):
    from galpi import shared
    c = operator
    first, _ = setup(c)
    other = save(c, get_api(name="두 번째 자료원"))
    post(c, "test", other)
    active = post(c, "enable", other)["items"]
    second = next(r for r in active if r["id"] == other["id"])
    uid = c.headers["X-Galpi-Workspace"]
    owner = shared.principal(uid, "luna", c.web.models.allowed)
    one, two = [f"C.{x['id']}.{x['revision']}" for x in (first, second)]
    stale = f"C.{first['id']}.{first['revision']-1}"
    store = c.web.work.state.store
    with store.db() as db:
        db.executemany("INSERT INTO galpi_live_use VALUES(?,?,?)", [
            (owner,"a",one),(owner,"b",two),(owner,"both",one),(owner,"both",two),(owner,"old",stale)])
        grants = {}
        denied = shared.blocked_live(db, owner, store.live_sources, site.models[0].key,"",managed_into=grants)
        assert denied == {"old"} and grants == {one:{"a","both"}, two:{"b","both"}}
    post(c, "pause", first)
    with store.db() as db:
        assert shared.blocked_live(db, owner, store.live_sources, site.models[0].key,"") == {"a","both","old"}
