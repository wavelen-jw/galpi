"""No provider clients, secrets or sockets. All three wires are local recorders."""
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from astra_agent.tests.test_app import Recorder, send
from galpi.models import Destinations, Model, LUNA, SOLAR
from galpi.tests.test_website import HOST, UNLOCK, _thread, login, site
from galpi.website import Site, private_models


EXTRA = Model("example_v1", "테스트 모델", "내부", "fixture/generated-v1")
URL = "/work/example_v1/api"


def wire(key):
    adapter = Recorder()
    adapter.key = key
    adapter.menus = []
    stream = adapter.stream

    async def record(inputs, tools, final, cap):
        adapter.menus.append({t.get("name", t["type"]): t for t in tools})
        async for event in stream(inputs, tools, final, cap):
            yield event

    adapter.stream = record
    return adapter


def test_default_catalog_and_switch_contract(site):
    assert site.get("/work/session").json()["modelCatalog"] == []
    login(site)
    session = site.get("/work/session").json()
    assert session["models"] == ["luna", "solar"]
    assert session["modelCatalog"] == [
        dict(id="luna", name="GPT-6 Luna", service="OpenAI", web=True),
        dict(id="solar", name="Solar Mini 4.5", service="Upstage", web=False),
    ]
    thread = _thread(site)
    for model in ("solar", "luna", "solar"):
        send(site, thread, "목록 확인", model=model)
    assert [t["model"] for t in site.get(thread).json()["turns"]] == ["solar", "luna", "solar"]
    assert site.get(URL + "/me").status_code == 404


def test_provider_rebinding_cannot_redirect_a_pending_send(site):
    login(site)
    thread = _thread(site)
    site.models[1].key = SOLAR.destination + "different_account"
    r = site.post(thread + "/send", json=dict(text="초안", model="solar", approve=True))
    assert r.status_code == 409 and not any(m.inputs for m in site.models)
    assert site.get(thread).json()["turns"] == []


@pytest.mark.parametrize("bad", ["", "session", "assets", "api", "two-parts", "a/b", "../", "UPPER"])
def test_reject_invalid_or_reserved_id(bad):
    with pytest.raises(ValueError):
        Destinations([(replace(EXTRA, id=bad), wire(EXTRA.destination))])


def test_no_implicit_destination_or_duplicate_binding():
    for bindings in (
        [], [(EXTRA, wire("fixture/wrong"))], [(SOLAR, wire(SOLAR.destination))],
        [(SOLAR, wire(SOLAR.destination+"other/endpoint"))],
        [(EXTRA, wire(EXTRA.destination)), (EXTRA, wire(EXTRA.destination))],
        [(replace(EXTRA, id="solar"), wire(EXTRA.destination))],
        [(replace(EXTRA, destination=LUNA.destination), wire(LUNA.destination))],
        [(replace(EXTRA, destination="fixture/"), wire("fixture/any"))],
        [(EXTRA, wire(EXTRA.destination)), (replace(EXTRA, id="alias"), wire(EXTRA.destination))],
    ):
        with pytest.raises(ValueError):
            Destinations(bindings)


def test_extend_and_remove_on_an_existing_workspace(site, monkeypatch, tmp_path):
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES")
    root = tmp_path / "isolated"
    luna, solar = wire(LUNA.destination), wire(SOLAR.destination + "fixture")
    original = [(LUNA, luna), (SOLAR, solar)]
    extra = wire(EXTRA.destination)
    expanded = original + [(EXTRA, extra)]

    def open_site(entries, cookies=None):
        app = Site(site.web.legacy, private_models(root, entries), site.web.archive)
        return TestClient(app, base_url=HOST, headers={"Origin": HOST}, cookies=cookies)

    with open_site(original) as a:
        a.code = site.code
        uid = login(a)
        thread = _thread(a)
        send(a, thread, "같은 대화 첫 문장", model="luna", writing_mode="auto")
        send(a, _thread(a), "별도 대화 내용", model="luna")
        marker = (root / ".galpi").read_bytes()

    with open_site(expanded, a.cookies) as b:
        assert b.get(URL + "/me").status_code == 401
        assert b.get(URL + "/me", headers={"x-galpi-workspace":uid}).status_code == 401
        info = b.get("/work/session").json()
        assert info["workspace"] == uid and info["modelCatalog"][-1] == EXTRA.public()
        assert (root / ".galpi").read_bytes() == marker
        b.headers["x-galpi-workspace"] = uid
        for path in ["/files", "/chats", "/memories"]:
            assert b.get(URL + path).json() == []
        assert b.get(URL + "/chats/" + thread.split("/")[-1]).status_code == 404
        assert not extra.inputs
        send(b, thread, "둘째", model=EXTRA.id, writing_mode="auto")
        send(b, thread, "셋째", model="solar", writing_mode="auto")
        assert "같은 대화 첫 문장" in str(extra.inputs) and "별도 대화 내용" not in str(extra.inputs)
        assert [t["model"] for t in b.get(thread).json()["turns"]] == ["luna", EXTRA.id, "solar"]
        for model, scoped in [(luna, True), (solar, False), (extra, False)]:
            params = model.menus[0]["writing_method"]["parameters"]
            assert ("scope" in params["properties"]) == scoped
        own = _thread(b, URL)
        assert b.post(own + "/send", json=dict(text="공개", model=EXTRA.id,
                                               approve=True, web=True)).status_code == 400
        send(b, own, "가상 업무", model=EXTRA.id, auto_tools=True)
        assert "web_search" not in extra.menus[-1]
        assert "같은 대화 첫 문장" not in str(extra.inputs[-1])
        assert not b.get(URL + "/chats/" + thread.split("/")[-1]).is_success

    with open_site(original, b.cookies) as c:
        assert c.get("/work/session").json()["workspace"] == uid
        c.headers["x-galpi-workspace"] = uid
        assert c.get(own).status_code == 404
        saved = c.get(thread).json()
        assert [t["model"] for t in saved["turns"]] == ["luna", None, "solar"]
        before = [len(m.inputs) for m in (luna, solar, extra)]
        r = c.post(thread + "/send", json=dict(model=EXTRA.id, approve=True, text="취소", parent=saved["head"]))
        assert r.status_code == 422 and c.get(thread).json() == saved
        assert before == [len(m.inputs) for m in (luna, solar, extra)]
    changed = replace(EXTRA, destination="fixture/generated-v2")
    with pytest.raises(ValueError, match="changed_work_destination"):
        private_models(root, original + [(changed, wire(changed.destination))])
    with open_site(expanded, b.cookies) as d:
        d.headers["x-galpi-workspace"] = uid
        assert d.get(own).json()["turns"][0]["question"] == "가상 업무"


def test_one_custom_adapter_needs_no_cloud_adapter(site, monkeypatch, tmp_path):
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES")
    model = replace(EXTRA, scoped_writing=True)
    extra = wire(model.destination)
    work = private_models(tmp_path / "only", [(model, extra)])
    with TestClient(Site(site.web.legacy, work, site.web.archive), base_url=HOST, headers={"Origin": HOST}) as c:
        c.post(UNLOCK, json={"code": site.code}).raise_for_status()
        cfg = c.get("/work/session").json()
        assert cfg["models"] == [EXTRA.id]
        c.headers["x-galpi-workspace"] = cfg["workspace"]
        assert c.get("/work/luna/api/me").status_code == 404
        assert c.get("/work/solar/api/me").status_code == 404
        assert c.get("/work/example_v1/", follow_redirects=False).headers["location"] == "/?model=example_v1"
        send(c, _thread(c, URL), "제목을 줄여줘", model=EXTRA.id, writing_mode="auto")
        assert "scope" in extra.menus[0]["writing_method"]["parameters"]["properties"]
