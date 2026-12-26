import asyncio
import json

import httpx2
import pytest

from galpi.core.inkling import Inkling, configured
from galpi.core.solar import ProviderProblem


def test_configured_account_only(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY","fictional-key")
    monkeypatch.delenv("GALPI_INKLING_KEY_FILE",raising=False)
    monkeypatch.delenv("GALPI_INKLING_ACCOUNTS",raising=False)
    assert configured()==()
    monkeypatch.setenv("GALPI_INKLING_ACCOUNTS","Allowed@Example.org")
    ((spec,adapter),) = configured()
    assert spec.scoped_writing
    assert spec.accounts==frozenset({"allowed@example.org"})
    assert spec.matches(adapter.key) and "fictional-key" not in adapter.key
    monkeypatch.setenv("GALPI_INKLING_ROUTE","cloudflare")
    ((legacy,client),) = configured()
    assert not legacy.scoped_writing
    assert legacy.destination != spec.destination
    assert client.params()["provider"]["only"] == ["cloudflare"]
    assert client.summary_settings["route"] == "cloudflare"
    assert adapter.summary_settings["route"] == "primeintellect/fp4"
    monkeypatch.setenv("GALPI_INKLING_ROUTE","unknown")
    with pytest.raises(ValueError,match="invalid_inkling_route"):
        configured()
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert configured()==()


@pytest.mark.parametrize("provider",["PrimeIntellect","unexpected","overprice"])
def test_pinned_inkling_wire_and_tool_continuation(provider):
    seen = []
    model = Inkling.profile.model
    def handler(request):
        if request.url.path.endswith("endpoints/zdr"):
            assert "authorization" not in request.headers
            return httpx2.Response(200,json={"data":[{"model_id":model,"tag":"primeintellect/fp4","safety_retention":False}]})
        if request.url.path.endswith("/endpoints"):
            return httpx2.Response(200,json={"data":{"endpoints":[{"tag":"primeintellect/fp4",
                "supported_parameters":["reasoning","tools","tool_choice","max_tokens"],
                "supports_tool_choice":{"auto":True,"none":True},
                "pricing":{"prompt":"0.00000030" if provider=="overprice" else "0.00000015","completion":"0.00000050"},
                "context_length":1048576,"max_completion_tokens":16384}]}})
        body = json.loads(request.content)
        seen.append(body)
        # The receipt and budget use this guide for the initial request,
        # tool continuation and the isolated formatting request alike.
        assert [m for m in body["messages"] if m["role"] == "system"] == [
            {"role": "system", "content": adapter.instructions}
        ]
        assert body["model"]==model and body["provider"]["only"]==["primeintellect/fp4"]
        assert body["provider"]["allow_fallbacks"] is False
        if len(seen)==3:
            assert body["reasoning"]=={"effort":"low"} and "tools" not in body
            assert body["max_tokens"]==1024
            delta,finish = {"reasoning":"private","content":"정비 결과"},"stop"
        elif len(seen)==1:
            delta = {"reasoning_details":[{"type":"reasoning.text","index":0,"text":"lookup"}],
                     "tool_calls":[{"index":0,"id":"call1","function":{"name":"search","arguments":"{}"}}]}
            finish = "tool_calls"
        else:
            assert body["messages"][-2]["reasoning_details"][0]["text"]=="lookup"
            assert body["messages"][-1]["tool_call_id"]=="call1"
            delta,finish = {"content":"확인 결과"},"stop"
        if len(seen)!=3:
            assert body["reasoning"]=={"effort":"high"}
        event = {"model":model,"provider":provider,"id":"response1",
                 "choices":[{"index":0,"finish_reason":finish,"delta":delta}],
                 "usage":{"prompt_tokens":20,"completion_tokens":5,"total_tokens":25,"cost":0.001}}
        return httpx2.Response(200,content=("data: "+json.dumps(event)+"\n\ndata: [DONE]\n\n").encode())
    adapter = Inkling("fictional",transport=httpx2.MockTransport(handler))
    async def run():
        inputs = [{"role":"user","content":"질문"}]
        tools = [{"type":"function","name":"search","description":"search fixture","parameters":{"type":"object"}}]
        first = [v async for k,v in adapter.stream(inputs,tools,False,1024) if k=="response"][0]
        inputs += first["output"] + [{"type":"function_call_output","call_id":"call1","output":"근거"}]
        second = [v async for k,v in adapter.stream(inputs,tools,True,1024) if k=="response"][0]
        assert second["output"][0]["content"][0]["text"]=="확인 결과"
        assert second["usage"]["cost_usd"]==0.001
        formatted = [v async for k,v in adapter.format_stream(inputs[:1],1024) if k=="response"][0]
        assert formatted["reasoning_request"]=="low"
        assert [item["type"] for item in formatted["output"]]==["message"]
        assert adapter.params()["reasoning"]=={"effort":"high"}
    if provider=="overprice":
        with pytest.raises(ProviderProblem,match="provider_price_limit"):
            asyncio.run(run())
        assert not seen
    elif provider=="unexpected":
        with pytest.raises(ProviderProblem,match="provider_route_mismatch"):
            asyncio.run(run())
    else:
        asyncio.run(run())


@pytest.mark.parametrize("header,delay",[("7",7),("invalid",None)])
def test_inkling_http_rate_limit_keeps_safe_retry_after(header,delay):
    def handler(request):
        return httpx2.Response(429,headers={"Retry-After":header},json={"error":"private body"})
    adapter=Inkling("fictional",transport=httpx2.MockTransport(handler))
    adapter.route_checked=True
    async def run():
        with pytest.raises(ProviderProblem) as failure:
            async for _ in adapter.stream([{"role":"user","content":"synthetic"}],[],True,1024):
                pass
        assert failure.value.code=="provider_rate_limit"
        assert failure.value.http_status==429 and failure.value.retry_after==delay
        assert "private body" not in str(failure.value)
    asyncio.run(run())


def test_optional_inkling_rejects_bad_settings(monkeypatch):
    from galpi.core.inkling import optional
    monkeypatch.setenv("GALPI_INKLING_ACCOUNTS","broken")
    assert optional()==()
    monkeypatch.setenv("GALPI_INKLING_ACCOUNTS","user@example.org")
    monkeypatch.setenv("GALPI_INKLING_ROUTE","invalid")
    monkeypatch.setenv("OPENROUTER_API_KEY","fictional")
    assert optional()==()


def test_destination_change_disables_only_inkling(tmp_path):
    from galpi.models import Destinations, Model, LUNA
    from galpi.backend.store import Store
    from types import SimpleNamespace
    store=Store(tmp_path)
    luna=SimpleNamespace(key=LUNA.destination,stream=lambda:None)
    def load(key):
        extra=Model("inkling","Inkling","OpenRouter",key,accounts=frozenset({"user@example.org"}))
        models=Destinations([(LUNA,luna),(extra,SimpleNamespace(key=key,stream=lambda:None))])
        models.bind(store)
        return models
    a=load("test/first")
    a.failure("test/first","provider_price_limit")
    assert a.pause_reason("test/first")=="provider_price_limit" and not a.pause_reason(luna.key)
    b=load("test/second")
    assert list(b.available("user@example.org"))==["luna"]
    assert "inkling" in load("test/first").available("user@example.org")


def test_account_binding_survives_instruction_updates(monkeypatch):
    first = Inkling("fixture")
    monkeypatch.setattr(Inkling, "instructions", "updated guidance")
    second = Inkling("fixture")
    assert first.key == second.key != Inkling("other").key


@pytest.mark.parametrize("tools,final", [([], False), ([{"name": "search"}], True)])
def test_formatting_cannot_change_normal_or_tool_calls(tools, final):
    def unexpected(request):
        pytest.fail("invalid formatting must stop before contacting the provider")

    adapter = Inkling("fictional", transport=httpx2.MockTransport(unexpected))

    async def run():
        with pytest.raises(ValueError, match="format_requires_tool_free_call"):
            async for _ in adapter.request([], tools, final, 1024, formatting=True):
                pytest.fail("unexpected event")

    asyncio.run(run())
