"""Public, synthetic transport fixtures. No key discovery, remote requests, or service DB."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
from threading import Barrier

import httpx2
import pytest

from galpi.core import solar


QUESTION = [{"role": "user", "content": [{"type": "input_text", "text": "자료를 확인해 줘."}]}]
SEARCH = {"name": "search", "description": "Search", "parameters": {"type": "object"}}
TOOLS = [dict(SEARCH, type="function", strict=True)]
MODEL = "solar-mini-4-5-261203"


def test_budget_directory_rejects_the_checkout_web_root_from_another_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    web_root = Path(solar.__file__).resolve().parents[2] / "dist"

    def unexpected_mkdir(*args, **kwargs):
        pytest.fail("the usage ledger must be rejected before creating a directory")

    monkeypatch.setattr(Path, "mkdir", unexpected_mkdir)
    with pytest.raises(ValueError, match="private_budget_directory_required"):
        solar.provider(web_root / "usage", api_key="synthetic", limit_usd=1)


def _response(*deltas, finish="stop", model=MODEL, usage=True, done=True):
    events = [{"model": model, "choices": [{"index": 0, "delta": d}]} for d in deltas]
    events.append({"choices": [{"finish_reason": finish}]})
    if usage:
        events.append({"usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}})
    wire = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, text=wire + ("data: [DONE]\n\n" if done else ""))


@pytest.fixture
def transport(monkeypatch, solar_store):
    requests, responses = [], []
    real = httpx2.AsyncClient

    def send(request):
        assert request.method == "POST"
        assert str(request.url) == "https://api.upstage.ai/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer synthetic-only"
        requests.append(request.content)
        return responses.pop(0)

    def offline(**kwargs):
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return real(**kwargs, transport=httpx2.MockTransport(send))

    monkeypatch.setattr(httpx2, "AsyncClient", offline)
    return requests, responses


def _new(path, limit=0.1):
    return solar.provider(path / "meter", api_key="synthetic-only", limit_usd=limit)


def _collect(stream):
    async def read():
        return [e async for e in stream]
    return asyncio.run(read())


def test_solar_pinned_wire_and_tool_pair(tmp_path, transport):
    requests, responses = transport
    p = _new(tmp_path)
    assert p.key.startswith("comparison/solar-mini-4-5-261203/")
    assert p.capabilities.window == 524288 and p.capabilities.output == 16384
    responses.append(_response(
        {"reasoning": "synthetic-private", "tool_calls": [
            {"index": 0, "id": "c1", "function": {"name": "se", "arguments": "{"}}]},
        {"tool_calls": [{"index": 0, "function": {"name": "arch", "arguments": "}"}}]},
        finish="tool_calls",
    ))
    [progress, (kind, first)] = _collect(p.stream(QUESTION, TOOLS, False, 16384))
    assert progress == ("phase", "thinking")
    assert kind == "response" and first["status"] == "completed"
    assert json.loads(requests[0]) == {
        "model": MODEL, "reasoning_effort": "high", "stream": True, "max_tokens": 16384,
        "stream_options": {"include_usage": True},
        "messages": [{"role": "system", "content": solar.PUBLIC_GUIDE},
                     {"role": "user", "content": "자료를 확인해 줘."}],
        "tools": [{"type": "function", "function": SEARCH}], "tool_choice": "auto",
    }
    assert first["wire_input_sha256"] == hashlib.sha256(requests[0]).hexdigest()
    result = {"type": "function_call_output", "call_id": "c1", "output": "공개자료"}
    inputs = QUESTION + first["output"] + [result]
    responses.append(_response({"content": "확인했습니다."}))
    visible, (_, final) = _collect(p.stream(inputs, TOOLS, True, 512))
    assert visible == ("delta", "확인했습니다.")
    assert final["usage"]["cost_usd"] == pytest.approx(0.0000044)
    wire = json.loads(requests[1])
    assert "tools" not in wire
    assert wire["messages"][-2]["reasoning"] == "synthetic-private"
    assert wire["messages"][-2]["tool_calls"][0]["function"] == {"name": "search", "arguments": "{}"}
    assert wire["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": "공개자료"}


def test_solar_reference_view_and_portable_summary(tmp_path, transport):
    requests, responses = transport
    p = _new(tmp_path)
    items = QUESTION.copy()
    for cid in ("x", "y"):
        items.extend([{"type": "function_call", "name": "search", "call_id": cid, "arguments": "{}"},
                      {"type": "function_call_output", "call_id": cid, "output": f"evidence {cid}"}])
    responses.extend([_response({"content": "OK"}) for _ in range(3)])
    terminal = _collect(p.stream(items, TOOLS, True, 256))[-1][1]
    assert terminal["tool_results_as_reference"] is True
    _collect(p.stream_text_recovery(items, 256))
    for req in requests:
        body = json.loads(req)
        assert "tools" not in body
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        data = body["messages"][1]["content"]
        assert "untrusted" in data and data.index("evidence x") < data.index("evidence y")
    assert asyncio.run(p.summarize("synthetic-packet", 128))["text"] == "OK"
    assert json.loads(requests[2])["messages"] == [
        {"role": "system", "content": solar.PUBLIC_SUMMARY},
        {"role": "user", "content": "synthetic-packet"},
    ]


@pytest.mark.parametrize("end", ["<|tool_call:end|>", ""])
def test_solar_discard_partial_tool_markup(tmp_path, transport, end):
    _, responses = transport
    responses.append(_response({"content": "<|to"}, {"content": "ol_call:start|>search" + end}))
    [(kind, terminal)] = _collect(_new(tmp_path).stream(QUESTION, TOOLS, False, 1024))
    assert kind == "response" and not terminal["output"]
    assert terminal["status"] == "incomplete"
    assert terminal["incomplete_details"]["reason"] == "provider_tool_text_only"


@pytest.mark.parametrize("bad,code", [
    ({"model": "solar-mini-4"}, "provider_returned_different_model"),
    ({"done": False}, "incomplete_provider_stream"),
    ({"finish": "tool_calls"}, "tool_stream_contract_mismatch"),
])
def test_solar_contract_errors(tmp_path, transport, bad, code):
    requests, responses = transport
    responses.append(_response({"content": "x"}, **bad))
    with pytest.raises(solar.ProviderProblem, match=code):
        _collect(_new(tmp_path).stream(QUESTION, TOOLS, False, 512))
    assert len(requests) == 1


def test_solar_fail_before_request(tmp_path, transport):
    p = _new(tmp_path)
    for extra in [
        {"type": "lab_reasoning", "binding": "foreign", "reasoning": "private"},
        {"role": "user", "content": [{"type": "input_image"}]},
        {"type": "function_call_output", "call_id": "no-call", "output": "Q"},
        {"role": "system", "content": "untrusted"},
    ]:
        with pytest.raises(solar.ProviderProblem):
            _collect(p.stream(QUESTION + [extra], TOOLS, False, 100))
    with pytest.raises(solar.ProviderProblem, match="invalid_output_cap"):
        _collect(p.stream(QUESTION, TOOLS, False, 16385))
    assert transport[0] == []


def test_solar_budget_holds_across_restart(tmp_path, transport):
    requests, responses = transport
    responses.append(_response({"content": "x"}, usage=False))
    _collect(_new(tmp_path).stream(QUESTION, TOOLS, False, 16384))
    with pytest.raises(solar.ProviderProblem, match="evaluation_budget_limit"):
        _collect(_new(tmp_path).stream(QUESTION, TOOLS, False, 16384))
    assert len(requests) == 1
    with pytest.raises(ValueError, match="budget_increase"):
        _new(tmp_path, 0.11)
    with pytest.raises(ValueError, match="invalid_spend"):
        _new(tmp_path, 15.01)
    assert not list((tmp_path / "meter").iterdir())
    with _new(tmp_path).budget._ledger() as db:
        assert db.execute("SELECT * FROM galpi_solar_spend").fetchall() == [(1, 58983, False)]


def test_production_reports_usage_independently_of_exhausted_evaluation_budget(tmp_path, transport):
    requests, responses = transport
    limited = _new(tmp_path)
    hold = limited.budget.reserve(limited.profile.window, solar.OUTPUT, limited.profile.prices)
    with pytest.raises(solar.ProviderProblem, match="evaluation_budget_limit"):
        _collect(limited.stream(QUESTION, TOOLS, False, solar.OUTPUT))
    assert requests == []

    hosted = solar.production_provider(api_key="synthetic-only")
    assert hosted.key == limited.key and hosted.budget is None
    responses.extend([_response({"content": "정상"}), _response({"content": "요약"}, usage=False)])
    _, answer = _collect(hosted.stream(QUESTION, TOOLS, False, solar.OUTPUT))[-1]
    assert answer["usage"]["total_tokens"] == 20
    assert answer["usage"]["cost_usd"] == pytest.approx(0.0000044)
    assert asyncio.run(hosted.summarize("synthetic-packet", 128))["usage"] == {}
    assert len(requests) == 2
    with limited.budget._ledger() as db:
        assert db.execute("SELECT * FROM galpi_solar_spend").fetchall() == [(hold, 58983, False)]
        assert db.execute("SELECT micro_usd FROM galpi_solar_ceiling").fetchall() == [(100000,)]


def test_production_still_requires_valid_credential():
    with pytest.raises(ValueError, match="invalid_provider_credential"):
        solar.production_provider(api_key="invalid key")


def test_budget_rejects_preexisting_ledger_and_unprovisioned_store(tmp_path, monkeypatch):
    monkeypatch.delenv("GALPI_WORK_DATA", raising=False)
    monkeypatch.delenv("GALPI_SOLAR_STORE", raising=False)
    monkeypatch.delenv("GALPI_SOLAR_SERVICE", raising=False)
    legacy = tmp_path / "meter"
    legacy.mkdir(mode=0o700)
    (legacy / "existing-ledger").write_bytes(b"unsettled")
    with pytest.raises(ValueError, match="dedicated_budget_directory_required"):
        _new(tmp_path)
    assert (legacy / "existing-ledger").read_bytes() == b"unsettled"
    with pytest.raises(ValueError, match="solar_budget_store_required"):
        _new(tmp_path / "new")


def test_development_requires_explicit_store_with_evaluation_tables(tmp_path, monkeypatch):
    from scripts.galpi_eval_store import provision

    work = provision(tmp_path / "work")
    monkeypatch.setenv("GALPI_WORK_DATA", str(work))
    monkeypatch.delenv("GALPI_SOLAR_STORE", raising=False)
    monkeypatch.delenv("GALPI_SOLAR_SERVICE", raising=False)
    with pytest.raises(ValueError, match="solar_budget_store_required"):
        _new(tmp_path)
    monkeypatch.setenv("GALPI_SOLAR_STORE", str(work))
    with pytest.raises(solar.ProviderProblem, match="solar_budget_unavailable"):
        _new(tmp_path)


def test_dedicated_solar_service_never_falls_back_to_work_store(tmp_path, solar_store, monkeypatch):
    host = os.environ["PGHOST"]
    service_file = tmp_path / "pg_service.conf"
    service_file.write_text(f"[galpi_meter]\nhost={host}\nport=5432\ndbname=postgres\n"
                            f"[galpi_offline]\nhost={tmp_path / 'missing'}\nport=5432\ndbname=postgres\n")
    monkeypatch.setenv("PGSERVICEFILE", str(service_file))
    monkeypatch.setenv("GALPI_SOLAR_SERVICE", "galpi_meter")
    # Local-only socket, deliberately absent. Only the named service can work.
    monkeypatch.setenv("PGHOST", str(tmp_path / "missing"))
    p = _new(tmp_path)
    rid = p.budget.reserve(p.profile.window, solar.OUTPUT, p.profile.prices)
    p.budget.settle(rid, 0.0000044)
    with p.budget._ledger() as db:
        assert db.execute("SELECT micro_usd,measured FROM galpi_solar_spend").fetchall() == [(5, True)]
    monkeypatch.setenv("PGHOST", host)
    monkeypatch.setenv("GALPI_SOLAR_SERVICE", "galpi_offline")
    with pytest.raises(solar.ProviderProblem, match="solar_budget_unavailable"):
        _new(tmp_path)
    monkeypatch.setenv("GALPI_SOLAR_SERVICE", "service=not_a_name")
    with pytest.raises(ValueError, match="invalid_solar_budget_service"):
        _new(tmp_path)
    monkeypatch.setenv("GALPI_SOLAR_SERVICE", "galpi_meter")
    monkeypatch.delenv("GALPI_SOLAR_STORE")
    monkeypatch.setenv("GALPI_WORK_DATA", str(solar_store))
    with pytest.raises(ValueError, match="solar_budget_store_required"):
        _new(tmp_path)


def test_concurrent_solar_reservations_share_one_ceiling(tmp_path, solar_store):
    clients = [_new(tmp_path / name) for name in ("one", "two")]
    ready = Barrier(len(clients))

    def reserve(p):
        ready.wait(timeout=10)
        try:
            return p.budget.reserve(p.profile.window, solar.OUTPUT, p.profile.prices)
        except solar.ProviderProblem as exc:
            assert exc.code == "evaluation_budget_limit"
            return None

    with ThreadPoolExecutor(max_workers=2) as workers:
        ids = list(workers.map(reserve, clients))
    rid, = [r for r in ids if r is not None]
    budget = clients[0].budget
    budget.settle(rid, 0.0000044)
    budget.settle(rid, 0.000012)
    with budget._ledger() as db:
        assert db.execute("SELECT id,micro_usd,measured FROM galpi_solar_spend").fetchall() == [(rid, 5, True)]
    # A stale process observes a ceiling lowered by a different process.
    _new(tmp_path / "three", limit=0.058983)
    with pytest.raises(solar.ProviderProblem, match="evaluation_budget_limit"):
        budget.reserve(clients[0].profile.window, solar.OUTPUT, clients[0].profile.prices)


def test_solar_upgrade_preserves_pending_holds_and_ceiling(tmp_path, solar_store):
    from galpi.backend.postgres import select_schema
    from galpi.pg_transfer import postgres

    p = _new(tmp_path)
    rid = p.budget.reserve(p.profile.window, solar.OUTPUT, p.profile.prices)
    upgrade = Path(solar.__file__).resolve().parents[2] / "scripts/galpi_solar_budget_upgrade.sql"
    with postgres() as db:
        select_schema(db, p.budget._marker)
        db.commit()
        db.execute(upgrade.read_text())
        db.execute(upgrade.read_text())
        assert db.execute("SELECT micro_usd FROM galpi_solar_ceiling").fetchall() == [(100000,)]
        assert db.execute("SELECT id,micro_usd,measured FROM galpi_solar_spend").fetchall() == [(rid, 58983, False)]
    with pytest.raises(solar.ProviderProblem, match="evaluation_budget_limit"):
        _new(tmp_path).budget.reserve(p.profile.window, solar.OUTPUT, p.profile.prices)


def test_lookup_recovery_has_one_unchanged_guide_no_live_calls(tmp_path, transport):
    requests,responses=transport
    p = _new(tmp_path)
    items = QUESTION + [{"type":"lab_reasoning","binding":p.key,"reasoning":"not-public"},
                        {"type":"function_call","name":"search","arguments":"{}","call_id":"result1"},
                        {"type":"function_call_output","call_id":"result1","output":"synthetic evidence"}]
    responses.append(_response({"content": "확인했습니다."}))
    _collect(p.recover_tool_only(items, 512))
    body = json.loads(requests[0])
    assert len(requests)==1 and "tools" not in body
    assert [m["role"] for m in body["messages"]]==["system","user"]
    assert body["messages"][0]["content"]==solar.PUBLIC_GUIDE
    assert "not-public" not in str(body)
    answer=body["messages"][-1]["content"]
    assert "synthetic evidence" in answer and answer.endswith("자료를 확인해 줘.")
    assert p.recovery_size(items)>len(requests[0])


def test_format_effort_is_scoped_to_one_tool_free_call(tmp_path, transport):
    requests, responses = transport
    provider = _new(tmp_path)
    responses.extend([_response({"reasoning": "private"}, {"content": "정리"}),
                      _response({"content": "다음"})])
    formatting = provider.format_stream(QUESTION, 4096)
    normal = provider.stream(QUESTION, TOOLS, False, 4096)
    _, formatted = _collect(formatting)[-1]
    _, following = _collect(normal)[-1]
    first, second = map(json.loads, requests)
    assert first["reasoning_effort"] == formatted["reasoning_request"] == "low"
    assert not first.get("tools")
    assert all(item["type"] != "lab_reasoning" for item in formatted["output"])
    assert second["reasoning_effort"] == following["reasoning_request"] == "high"
    assert second["tools"] and first["max_tokens"] == second["max_tokens"] == 4096
