"""End-to-end multiple explicit selections on a disposable member store."""
import json

import pytest

from galpi.core.context import BOUNDARY
from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import FIRST, get_api, operator, post, save
from tests.galpi.test_connector_use import setup, user
from tests.galpi.test_website import LUNA, _thread, site


def selections(c):
    first, calls = setup(c)
    second = save(c, get_api(name="별도 자료원", search_param="q", read_param="lookup"))
    post(c, "test", second)
    second = next(i for i in post(c, "enable", second)["items"] if i["id"] == second["id"])
    a, b = user(c, "search", first, query="두 건")["records"]
    another = user(c, "search", first, query="반복")["records"][0]
    same = user(c, "search", second, query="다른 자료원")["records"][0]
    original, = user(c, "read", second, token=same["token"])["records"]
    assert a["selection_id"] == another["selection_id"] != same["selection_id"]
    assert b["selection_id"] != a["selection_id"] and a["token"] != another["token"]
    calls.clear()
    return first, second, calls, [b, a, original, another, b]


def test_file_and_several_results_have_independent_exact_citations(operator, site, browsers):
    c, other = operator, browsers()
    register(other, SECOND)
    first, second, calls, records = selections(c)
    path = _thread(c)
    doc = upload(c, LUNA, "file-marker-101")
    tokens = [row["token"] for row in records]
    assert user(c, "list", tokens=tokens)["valid"] == tokens[:4]
    assert user(other, "list", tokens=tokens)["valid"] == []
    assert user(c, "list", tokens=tokens, model="solar")["valid"] == []
    site.models[0].replies = ["multi-derived", "child"]
    tid = say(c, path, "luna", "첨부한 자료만 활용해 비교해 줘", files=[doc], connectors=tokens)
    received = site.models[0].inputs[-1]
    assert "file-marker-101" in str(received)
    assert all(value not in str(received) for value in [FIRST, *tokens, records[1]["selection_id"]])
    batch = [r for entry in received if entry.get("role") == "user"
             for part in entry["content"] if part["text"].startswith(BOUNDARY)
             for r in json.loads(part["text"][len(BOUNDARY):]) if "body" in r and r.get("ref")]
    assert [r["body"] for r in batch] == [r["body"] for r in records[:3]]
    assert [r["source_name"] for r in batch] == [first["name"], first["name"], second["name"]]
    assert len({r["ref"] for r in batch}) == 3
    urls = []
    for response, hit in zip(batch, records):
        url = LUNA+"/turns/"+tid+"/references/"+response["ref"][1:]
        urls.append(url)
        data = c.get(url).json()
        assert data["excerpt"] == response["body"] == hit["body"]
        assert response["title"] == hit["title"]
        assert data["title"] == response["source_name"] + " · " + hit["title"]
        for field in ("version", "url", "updated"):
            assert data[field] == response[field] == hit[field]
        assert not other.get(url).is_success
    child = say(c, path, "luna", "요약해 줘")
    with c.web.db() as db:
        rows = list(db.execute("SELECT record,connection FROM galpi_live_use WHERE connection LIKE 'C.%'"))
        assert {tuple(r) for r in rows} == {
            (turn, f"C.{item['id']}.{item['revision']}") for turn in (tid, child) for item in (first,second)}
        db.execute("DELETE FROM galpi_connector_results")
    assert user(c, "list", tokens=tokens)["valid"] == []
    assert all(c.get(u).status_code == 200 for u in urls)
    post(c, "pause", second)
    assert [c.get(u).status_code for u in urls] == [200, 200, 404]
    say(c, path, "luna", "다시 확인해 줘")
    assert "multi-derived" not in str(site.models[0].inputs[-1])
    assert not calls


@pytest.mark.parametrize("change", ["expired", "revoked", "wrong_owner", "wrong_model"])
def test_mixed_invalid_grants_fail_as_a_unit(operator, browsers, site, change):
    c = operator
    first, second, calls, records = selections(c)
    a, b = records[0]["token"], records[2]["token"]
    if change == "expired":
        with c.web.db() as db:
            db.execute("UPDATE galpi_connector_results SET expires=0 WHERE token=?", (b,))
    elif change == "revoked":
        post(c, "pause", second)
    elif change == "wrong_owner":
        other = browsers()
        register(other, SECOND)
        b = user(other, "search", second, query="공개")["records"][0]["token"]
    else:
        with c.web.db() as db:
            db.execute("UPDATE galpi_connector_results SET model='solar' WHERE token=?", (b,))
    calls.clear()
    assert user(c, "list", tokens=[a,b])["valid"] == [a]
    path = _thread(c)
    request = dict(text="확인", approve=True, auto_tools=True, model="luna", connectors=[a,b])
    assert c.post(path+"/send", json=request).status_code == 409
    assert c.post(path+"/send", json=dict(request,connector=a)).status_code == 400
    assert c.post(path+"/send", json=dict(request,connectors=[a]*21)).status_code >= 400
    assert c.post(path+"/send", json=dict(request,connectors=[a,"bad"])).status_code >= 400
    user(c, "list", tokens=[a]*21, status=400)
    assert not c.get(path).json()["turns"] and not site.models[0].inputs and not calls


def test_revoke_one_of_several_during_generation(operator, site):
    import asyncio
    c = operator
    _, second, calls, records = selections(c)
    previous = site.models[0].stream
    async def interrupt(*args, **kwargs):
        await asyncio.to_thread(post, c, "pause", second)
        async for event in previous(*args, **kwargs):
            yield event
    site.models[0].stream = interrupt
    response = c.post(_thread(c)+"/send", json=dict(text="비교", approve=True, auto_tools=True,
                       model="luna", connectors=[r["token"] for r in records]))
    response.raise_for_status()
    result = [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")][-1]["value"]
    assert result["status"] == "cancelled" and not calls
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_connector_citations WHERE turn=?", (result["turn"],)).fetchone()
        assert not db.execute("SELECT 1 FROM items WHERE turn=?", (result["turn"],)).fetchone()
