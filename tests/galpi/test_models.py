"""No provider clients, secrets or sockets. All three wires are local recorders."""
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tests.core.test_app import Recorder, send
from galpi.models import Destinations, Model, LUNA, SOLAR
from tests.galpi.test_website import HOST, UNLOCK, _thread, login, site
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
        dict(id="luna", name="GPT-6 Luna", service="OpenAI", web=True, webFirst=True),
        dict(id="solar", name="Solar Mini 4.5", service="Upstage", web=False, webFirst=False),
    ]
    thread = _thread(site)
    for model in ("solar", "luna", "solar"):
        send(site, thread, "목록 확인", model=model)
    assert [t["model"] for t in site.get(thread).json()["turns"]] == ["solar", "luna", "solar"]
    assert site.get(URL + "/me").status_code == 404


def test_restricted_inkling_account_can_switch_and_others_cannot(site,monkeypatch,tmp_path):
    from tests.galpi.test_accounts import EMAIL,SECOND,register
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES")
    ink = Model("inkling","Inkling 2 Small","OpenRouter","fixture/inkling",accounts=frozenset({EMAIL}))
    luna,solar,extra = wire(LUNA.destination),wire(SOLAR.destination+"fixture"),wire(ink.destination)
    original = [(LUNA,luna),(SOLAR,solar)]
    root = tmp_path/"restricted"
    def web(profile):
        return Site.members(site.web.legacy,private_models(root,original+[(profile,extra)]),site.web.archive)
    app = web(ink)
    with TestClient(app,base_url=HOST,headers={"Origin":HOST}) as allowed:
        denied = TestClient(app,base_url=HOST,headers={"Origin":HOST})
        allowed.invite = denied.invite = site.invite
        assert allowed.get("/work/session").json()["models"]==["luna","solar"]
        register(allowed,EMAIL)
        register(denied,SECOND)
        assert allowed.get("/work/session").json()["modelCatalog"][-1]==ink.public()
        assert denied.get("/work/session").json()["models"]==["luna","solar"]
        assert denied.get("/work/inkling/api/me").status_code==401
        assert denied.get("/work/inkling/api/chats").status_code==401
        assert allowed.get("/work/inkling/api/me").json()["commonModels"]==["solar","luna","inkling"]
        t = _thread(allowed)
        send(allowed,t,"첫 질문",model="solar")
        send(allowed,t,"잉클링으로 이어서",model="inkling")
        send(allowed,t,"루나로 이어서",model="luna")
        assert [r["model"] for r in allowed.get(t).json()["turns"]]==["solar","inkling","luna"]
        d = _thread(denied)
        assert denied.post(d+"/send",json=dict(text="직접 호출",approve=True,model="inkling")).status_code==403
        assert len(extra.inputs)==1
        assert denied.get(t).status_code==404
        denied.close()
        cookies = allowed.cookies
    with TestClient(web(replace(ink,accounts=frozenset())),base_url=HOST,headers={"Origin":HOST},cookies=cookies) as revoked:
        cfg = revoked.get("/work/session").json()
        assert cfg["models"]==["luna","solar"]
        revoked.headers["x-galpi-workspace"]=cfg["workspace"]
        assert revoked.get("/work/inkling/api/chats").status_code==401
        assert len(revoked.get(t).json()["turns"])==3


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
        for model in (luna, solar, extra):
            params = model.menus[0]["writing_method"]["parameters"]
            assert set(params["properties"]) == {"method"}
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


@pytest.mark.parametrize("custom", [False, True])
def test_first_call_contract_on_all_three_member_routes(site, monkeypatch, tmp_path, custom):
    from galpi.instruction_settings import registry, URL
    import json
    from galpi.backend.edit_guidance import COMMON_INSTRUCTIONS
    from galpi.backend.runtime import Luna
    from galpi.core.inkling import Inkling
    from galpi.core.solar import _Provider
    from galpi.writing.profiles import REPORT_DRAFT, FINISH, POLICY_SHAPE, PRESS_CONTENT
    from galpi.writing.stages import DRAFT_ROLE
    from tests.galpi.test_policy_stages import selected
    from tests.galpi.test_accounts import EMAIL, register
    from tests.galpi.test_application import action

    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES")
    monkeypatch.setenv("GALPI_WEB_SEARCH_URL", "https://gateway.invalid/")
    ink = Model("inkling", "Inkling", "OpenRouter", "fixture/inkling",
                scoped_writing=True, accounts=frozenset({EMAIL}))

    class Capture(Recorder):

        async def stream(self, inputs, tools, final, cap):
            self.trace.append((self.instructions, {t.get("name", t["type"]): t for t in tools}))
            async for event in super().stream(inputs, tools, final, cap):
                yield event

    providers = []
    for spec in (LUNA, SOLAR, ink):
        adapter = Capture()
        provider = {"luna": Luna, "solar": _Provider, "inkling": Inkling}[spec.id]
        adapter.instructions = provider.instructions
        adapter.instruction_suffix = getattr(provider, "instruction_suffix", "")
        adapter.trace = []
        adapter.key = spec.destination + ("fixture" if spec.destination.endswith("/") else "")
        providers.append((spec, adapter))
    app = Site.members(site.web.legacy, private_models(tmp_path / "shared", providers), site.web.archive)
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as client:
        client.invite = site.invite
        register(client, EMAIL)
        items = client.post("/work/luna/api/onedit/personal-list", json={}).json()["items"]
        keys = {i["title"]: i["key"] for i in items}
        settings = {k: v for entries in registry().values() for k, (_, v, _) in entries.items()}
        if custom:
            app.ops.enabled = True
            monkeypatch.setenv("GALPI_OPS_ADMINS", client.headers["X-Galpi-Workspace"])
            settings = {k: "custom-" + k for k in settings}
            assert client.post(URL, data=dict(settings, revision="", step="first")).status_code == 200
        assert all(m["webFirst"] for m in client.get("/work/session").json()["modelCatalog"])
        for spec, adapter in providers:
            path = _thread(client, f"/work/{spec.id}/api")
            opts = dict(model=spec.id, auto_tools=True, writing_mode="auto")
            adapter.replies = [action("writing_method", "report", method=keys["보고서"]),
                               "의견 수렴을 거쳐 결정할 사안입니다.", "## 보고\n\n○ 의견 수렴을 거쳐 결정"]
            question = "접수 사유는 120자 이내야. 부서별 보고서를 한 쪽으로 작성해 줘."
            send(client, path, question, **opts)
            first, draft, final = adapter.trace
            selection, author, editor = adapter.inputs
            for packet in (selection, author):
                user = next(i for i in reversed(packet) if i.get("role") == "user")
                assert user["content"][-1]["text"] == question
            assert editor[-3]["content"][-1]["text"] == question
            assert set(first[1]["writing_method"]["parameters"]["properties"]) == {"method"}
            assert "request_tools" in first[1] and "search_web" not in first[1]
            assert "personal_memory" not in first[1]
            base = settings["base"] + ("\n" + settings[spec.id] if settings[spec.id] else "")
            general = settings["base"] + "\n" + settings["wording"]
            if custom:
                general += "\n" + settings[spec.id]
            assert first[0] == general
            assert adapter.instructions == COMMON_INSTRUCTIONS + adapter.instruction_suffix
            assert draft[0] == base
            assert final[0] == settings["base"] + "\n" + settings["citation"]
            result = next(i for i in author if i.get("type") == "function_call_output")
            assert json.loads(result["output"])["guidance"] == REPORT_DRAFT
            direct = _thread(client, f"/work/{spec.id}/api")
            adapter.replies = ["직접 지정 초안", "## 보고\n\n○ 의견 수렴 후 결정"]
            send(client, direct, question, model=spec.id, auto_tools=True, onedit=selected())
            assert len(adapter.trace) == 5
            assert adapter.trace[-2][0] == draft[0]
            assert adapter.trace[-1][0] == final[0]
            manual, layout = adapter.inputs[-2:]
            assert manual[-1]["content"][-2]["text"] == REPORT_DRAFT
            for packet in (author, manual, editor, layout):
                assert DRAFT_ROLE not in str(packet)
            for packet in (editor, layout):
                assert packet[-1]["content"] == "\n".join((FINISH, POLICY_SHAPE))
            assert settings["select"] in first[1]["writing_method"]["description"]
            assert keys["보고서"] in first[1]["writing_method"]["parameters"]["properties"]["method"]["enum"]
            assert settings["request"] in first[1]["request_tools"]["description"]
            assert FINISH not in str(author)
            if custom:
                assert PRESS_CONTENT not in str(author)
                press = _thread(client, f"/work/{spec.id}/api")
                start = len(adapter.inputs)
                adapter.replies = [action("writing_method", "press", method=keys["보도자료"]),
                                   "## 보도자료\n\n행사를 열었다."]
                send(client, press, "보도자료를 작성해줘", **opts)
                assert len(adapter.inputs) == start + 2
                output = next(i["output"] for i in adapter.inputs[-1] if i.get("type") == "function_call_output")
                guide = json.loads(output)["guidance"]
                assert PRESS_CONTENT in guide and REPORT_DRAFT not in guide and FINISH not in guide
            else:
                spoken = next(i for i in items if i["title"] == "말씀자료")
                key = spoken["key"]
                prompt = "개관식에서 낭독할 90초 축사를 작성해 줘."
                answer = "여러분, 도서관 개관을 축하합니다."
                start = len(adapter.inputs)
                adapter.replies = [action("writing_method", "spoken", method=key), answer, answer]
                auto = _thread(client, f"/work/{spec.id}/api")
                send(client, auto, prompt, **opts)
                direct = _thread(client, f"/work/{spec.id}/api")
                send(client, direct, prompt, model=spec.id, auto_tools=True, onedit=dict(
                    mode="compose", writing=dict(key=key, sha256=spoken["sha256"])))
                select, automatic, manual = adapter.inputs[start:]
                assert "낭독 분량 안내" not in str(select)
                output = next(i["output"] for i in automatic if i.get("type") == "function_call_output")
                guide = json.loads(output)["guidance"]
                assert guide == manual[-1]["content"][-2]["text"]
                assert guide.count("375~412자") == 1
                for thread in (auto, direct):
                    turn = client.get(thread).json()["turns"][-1]
                    assert turn["answer"] == answer and not turn.get("initialDraft")
                    proof = turn["receipts"][-1]["writingSkill"]
                    assert proof["singlePass"] and proof["speechTarget"] == 90 and proof["speechTime"]
            adapter.replies = ["확인", "제한됨"]
            send(client, path, "공식 발표", web_first=True, **opts)
            assert "search_web" in adapter.trace[-1][1]
            assert REPORT_DRAFT not in str(adapter.inputs[-1])
            send(client, path, "이 질문만", web_first=True, current_only=True, **opts)
            assert not {"search", "search_web", "request_tools"} & adapter.trace[-1][1].keys()

            # Common follow-up guidance is visible only when the preceding
            # exchange survives packing. It never becomes a skill instruction.
            dialogue = _thread(client, f"/work/{spec.id}/api")
            adapter.replies = ["소나무", "소나무", "좋아요"]
            start = len(adapter.inputs)
            send(client, dialogue, "나무 이름 하나만 추천해줘", **opts)
            send(client, dialogue, "그 이름만 다시 적어줘", **opts)
            send(client, dialogue, "좋아", current_only=True, **opts)
            assert len(adapter.inputs) == start + 3
            first, follow, isolated = adapter.trace[start:]
            rule = settings["dialogue"]
            assert rule not in first[0] and rule not in isolated[0]
            assert first[0] == general and settings["wording"] not in isolated[0]
            assert follow[0].count(rule) == 1 and follow[0].replace("\n" + rule, "") == general
            assert rule not in str(adapter.inputs[start:])
            turns = [item for item in adapter.inputs[start + 1] if item.get("role") in ("user", "assistant")]
            assert [item["role"] for item in turns] == ["user", "assistant", "user"]
            assert turns[0]["content"][-1]["text"] == "나무 이름 하나만 추천해줘"
            assert "소나무" in str(turns[1]["content"])
            assert turns[2]["content"][-1]["text"] == "그 이름만 다시 적어줘"
            adapter.replies = [action("writing_method", "choose", method=keys["보고서"]),
                               "숲을 조성합니다.", "## 숲 조성\n\n○ 숲 조성"]
            send(client, dialogue, "나무 심기 보고서를 작성해 줘.", **opts)
            selection, draft, final = adapter.trace[-3:]
            assert rule in selection[0] and rule not in draft[0] and rule not in final[0]
            assert adapter.instructions == COMMON_INSTRUCTIONS + adapter.instruction_suffix
        monkeypatch.delenv("GALPI_WEB_SEARCH_URL")
        for spec, adapter in providers[1:]:
            assert not spec.public()["webFirst"]
            path = _thread(client, f"/work/{spec.id}/api")
            denied = client.post(path + "/send", json=dict(model=spec.id, auto_tools=True,
                                 writing_mode="auto", text="조회", approve=True, web_first=True))
            assert denied.status_code == 400


@pytest.mark.parametrize("model", ["solar", "inkling"])
def test_report_system_at_adapter_request(site, monkeypatch, tmp_path, model):
    from galpi.backend.edit_guidance import COMMON_INSTRUCTIONS
    from galpi.core.inkling import Inkling
    from galpi.core.solar import _Provider
    from galpi.writing.stages import DRAFT_ROLE
    from tests.galpi.test_accounts import EMAIL, register
    from tests.galpi.test_application import action
    from tests.galpi.test_policy_stages import selected

    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES")
    adapter = Inkling("fixture") if model == "inkling" else _Provider("fixture", None)
    spec = SOLAR if model == "solar" else Model(
        model, "Inkling", "OpenRouter", adapter.key, scoped_writing=True, accounts=frozenset({EMAIL}))
    sent = []
    async def capture(messages, tools, final, cap, **kwargs):
        sent.append(messages)
        reply = next(replies)
        if isinstance(reply, str):
            yield "delta", reply
            reply = dict(type="message", role="assistant", content=[dict(type="output_text", text=reply)])
        yield "response", dict(status="completed", output=[reply])

    monkeypatch.setattr(adapter, "request", capture)
    app = Site.members(site.web.legacy, private_models(tmp_path / "wire", [(spec, adapter)]), site.web.archive)
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as client:
        client.invite = site.invite
        register(client, EMAIL)
        items = client.post(f"/work/{model}/api/onedit/personal-list", json={}).json()["items"]
        keys = {i["title"]: i["key"] for i in items}
        replies = iter([action("writing_method", "pick", method=keys["보고서"]),
                        "자동 선택 초안", "## 보고서\n\n○ 개선 방안", "직접 지정 초안", "## 보고서\n\n○ 개선 방안"])
        upload = client.post(f"/work/{model}/api/files", headers={"X-Filename": "brief.txt"},
                             content="도서관 운영일은 화요일과 목요일이다.".encode())
        upload.raise_for_status()
        for opts in (dict(writing_mode="auto"), dict(onedit=selected())):
            send(client, _thread(client, f"/work/{model}/api"), "도서관 개선 보고서 작성해 줘.",
                 model=model, auto_tools=True, files=[upload.json()["id"]], use_attached=True, **opts)
    base = COMMON_INSTRUCTIONS + adapter.instruction_suffix
    assert ("분석한 내용을 종합하여" in base) == (model == "inkling")
    assert ("일반적인 개선 방향을 제시하는" in base) == (model == "solar")
    draft = base
    from galpi.instruction_settings import WORDING
    assert [batch[0]["content"] for batch in sent] == [
        COMMON_INSTRUCTIONS + "\n" + WORDING, draft, COMMON_INSTRUCTIONS, draft, COMMON_INSTRUCTIONS]
    for batch in sent:
        assert [m["role"] for m in batch].count("system") == 1
        assert batch[0]["role"] == "system" and DRAFT_ROLE not in str(batch[1:])
