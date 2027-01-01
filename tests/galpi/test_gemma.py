"""Exercise the actual member/store boundary and the pinned, tool-free editor wire."""
import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from galpi.backend.edit_guidance import COMMON_INSTRUCTIONS
from galpi.core.gemma import GemmaEditor, configured
from galpi.core.inkling import Inkling
from galpi.models import LUNA, SOLAR, Destinations, Model
from galpi.website import Site, private_models
from tests.core.test_app import Recorder, send
from tests.galpi.test_accounts import EMAIL, register
from tests.galpi.test_application import action
from tests.galpi.test_policy_stages import selected
from tests.galpi.test_website import HOST, _thread, site

FINAL = "## 도서관 개선안\n\n○ 주말 개방 여부는 미정"
DRAFT = "자료 검토 결과 주말 개방 여부는 미정입니다."


def editor(posts, text_only=True):
    profile = GemmaEditor.profile
    def handle(request):
        if request.method == "GET":
            assert "authorization" not in request.headers
            if request.url.path.endswith("endpoints/zdr"):
                return httpx2.Response(200, json={"data":[dict(model_id=profile.model, tag=profile.route,
                                                                 safety_retention=False)]})
            return httpx2.Response(200, json={"data":{"endpoints":[dict(tag=profile.route,
                pricing=dict(prompt="0.00000012",completion="0.00000034"),
                **(dict(supported_parameters=["reasoning","max_tokens"]) if text_only else
                   dict(supported_parameters=["reasoning","max_tokens","tools","tool_choice"],
                        supports_tool_choice=dict(auto=True,none=True))),
                context_length=262144,
                max_completion_tokens=16384)]}})
        posts.append(json.loads(request.content))
        event = dict(model=profile.model, provider="PrimeIntellect", id="editor",
                     choices=[dict(index=0, finish_reason="stop", delta=dict(content=FINAL, reasoning="private-state"))],
                     usage=dict(prompt_tokens=600, completion_tokens=100, total_tokens=700))
        return httpx2.Response(200,content=("data: "+json.dumps(event)+"\n\ndata: [DONE]\n\n").encode())
    return GemmaEditor("fixture", transport=httpx2.MockTransport(handle))


def test_editor_cannot_be_registered_as_an_author():
    author = Inkling("fixture")
    assert callable(author.stream) and callable(author.summarize)
    second = editor([])
    assert callable(second.format_stream)
    assert second.capabilities.output == 16384
    assert second.stream is None and second.summarize is None
    spec = Model("gemma", "Gemma", "OpenRouter", second.key)
    with pytest.raises(ValueError, match="invalid_work_destination"):
        Destinations([(spec, second)])


def test_editor_configuration(monkeypatch, tmp_path):
    monkeypatch.setenv("GALPI_GEMMA_KEY_FILE", str(tmp_path/"missing"))
    monkeypatch.setenv("OPENROUTER_API_KEY","other")
    assert configured() is None
    monkeypatch.delenv("GALPI_GEMMA_KEY_FILE")
    assert configured().profile.model == "google/gemma-4-31b-it"


@pytest.mark.parametrize("text_only", [True,False])
def test_member_editor_routes(site, monkeypatch, tmp_path, text_only):
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES")
    posts = []
    ink = Model("inkling","Inkling","OpenRouter","fixture/inkling",scoped_writing=True,
                accounts=frozenset({EMAIL}))
    bindings = []
    for spec in (LUNA,SOLAR,ink):
        author = Recorder()
        author.key = spec.destination + ("fixture" if spec.destination.endswith("/") else "")
        author.instructions = COMMON_INSTRUCTIONS
        bindings.append((spec,author))
    work = private_models(tmp_path/"app", bindings, editor=editor(posts,text_only))
    app = Site.members(site.web.legacy, work, site.web.archive)
    with TestClient(app,base_url=HOST,headers={"Origin":HOST}) as client:
        client.invite = site.invite
        register(client, EMAIL)
        catalog = client.post("/work/luna/api/onedit/personal-list", json={}).json()["items"]
        keys = {i["title"]: i["key"] for i in catalog}
        for spec, author in bindings:
            api = f"/work/{spec.id}/api"
            question = "도서관 운영 개선 보고서 작성해 줘."
            for auto in (False,True):
                path = _thread(client,api)
                author.replies = ([action("writing_method","pick",method=keys["보고서"])] if auto else [])+[DRAFT]
                opts = dict(writing_mode="auto") if auto else dict(onedit=selected())
                send(client,path,question,model=spec.id,auto_tools=True,**opts)
                t = client.get(path).json()["turns"][-1]
                assert t["initialDraft"] == DRAFT and t["answer"] == FINAL
                assert t["model"] == spec.id and t["receipts"][-1]["model"] == GemmaEditor.profile.model
                assert [r.get("editorModel") for r in t["receipts"] if "usage" in r] == [None] * (1 + auto) + ["gemma"]
                req = posts[-1]
                guide = req["messages"][-1]["content"]
                assert guide.count("표를 제외하라고 한 경우 항목과 수치를 본문이나 목록에 보존한다.") == 1
                assert "명백히 확인되는 오류는 바로잡고" not in guide
                for rule in ("세부 내역, 부수적인 설명 및 중요도가 낮은 정보는 생략할 수 있다.",
                             "허용과 금지, 확정과 검토, 원칙과 예외, 조건과 적용 범위를 명확히 구분한다.",
                             "새로운 사실·요건·판단을 임의로 추가하거나 수정하지 않는다.",
                             "소제목은 구체적으로 쓰고", "하위 불릿에는 필요한 근거와 세부 조건을 둔다.",
                             "제목·소제목·핵심 판단·주요 수치만 선택적으로 **굵게** 표시한다.",
                             "결정 대상별로 확정·미정·보류·검토 제외를 구분한다."):
                    assert guide.count(rule) == 1 and rule not in str(author.inputs)
                assert req["reasoning"] == {"enabled":True} and "tools" not in req
                assert req["provider"]["only"] == ["primeintellect/fp8"] and req["provider"]["zdr"]
                assert not req["provider"]["allow_fallbacks"]
                assert [v["role"] for v in req["messages"]] == ["system","user","assistant","user"]
                assert [v["content"] for v in req["messages"][:3]] == [COMMON_INSTRUCTIONS,question,DRAFT]
            author.replies = ["안녕하세요."]
            send(client,path,"안녕",model=spec.id,auto_tools=True,writing_mode="off")
            author.replies = [action("writing_method","edit",method=keys["보고서"]),"수정 결과"]
            send(client,path,"선택 범위만 수정",model=spec.id,auto_tools=True,writing_mode="auto")
            assert client.get(path).json()["turns"][-1]["answer"] == "수정 결과"
            assert "private-state" not in str(author.inputs)
            for auto in (False, True):
                path = _thread(client, api)
                before = len(author.inputs)
                author.replies = ([action("writing_method","press",method=keys["보도자료"])] if auto else []) + ["## 새 소식\n\n발표 내용"]
                opts = dict(writing_mode="auto") if auto else dict(onedit=selected("press-release"))
                send(client,path,"보도자료 작성",model=spec.id,auto_tools=True,**opts)
                result = client.get(path).json()["turns"][-1]
                assert result["answer"] == "## 새 소식\n\n발표 내용" and not result.get("initialDraft")
                assert result["receipts"][-1]["writingSkill"]["singlePass"]
                assert len(author.inputs) - before == 1 + int(auto)
                assert "## 출력 서식" in str(author.inputs[-1])
        assert len(posts) == 6
        with work.state.store.db() as db:
            usage = dict(db.pg.execute("SELECT model, sum(calls) FROM galpi_model_usage GROUP BY model"))
            assert usage == {**{spec.id: len(author.inputs) for spec, author in bindings}, "gemma": len(posts)}
            assert not db.execute("SELECT 1 FROM settings WHERE name LIKE 'usage.attempt.%'").fetchone()
        work.state.store.document_editor = False
        author.replies = [DRAFT,"must not fall back"]
        path = _thread(client,api)
        res = client.post(path+"/send",json=dict(text=question,approve=True,model=spec.id,
                                                  auto_tools=True,onedit=selected()))
        res.raise_for_status()
        t = client.get(path).json()["turns"][-1]
        assert t["initialDraft"] == DRAFT and not t["answer"] and t["status"] == "incomplete"
        assert len(posts) == 6 and len(author.replies) == 1


def test_editor_rejects_history_and_unbound_execution_items():
    from galpi.core.solar import ProviderProblem
    from galpi.writing.stages import Plan

    plan = Plan("press-release","draft","format")
    prior = [dict(role="user",content="private history"),dict(role="user",content="raw file")]
    inputs = plan.compose(prior,"request",DRAFT,{},isolated=True)
    assert "private history" not in str(inputs) and "raw file" not in str(inputs)
    gemma = editor([])
    for extra in (prior, [dict(type="lab_reasoning",binding="author")]):
        with pytest.raises(ProviderProblem,match="invalid_editor_input"):
            gemma.format_stream(extra+inputs,1024)
