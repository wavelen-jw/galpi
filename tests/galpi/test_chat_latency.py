"""Isolated timing, optional recall and permissions on the signed-in /send path."""
import json
from types import SimpleNamespace

import pytest

from galpi import personal, recall
from galpi.backend.chat_timing import ChatTiming
from galpi.core import nemotron
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_website import site, _thread, LUNA, SOLAR
from tests.galpi.test_application import action


def samples(capsys):
    return [json.loads(line) for line in capsys.readouterr().err.splitlines()
            if line.startswith('{"event":"galpi.chat.timing"')]


def test_greeting_keeps_profile_and_current_context_but_no_archive_scan(browsers, site, monkeypatch, capsys):
    client = browsers()
    register(client)
    monkeypatch.setenv("GALPI_CHAT_TIMING", "1")
    for kind, body in (("preference", "공통선호-a42"), ("fact", "별숲교육관 예산은 55만원")):
        assert client.put(LUNA + "/memories/new",
                          json=dict(body=body, scope="global", kind=kind, confirmed=True)).is_success
    path = _thread(client)
    say(client, path, "luna", "현재 대화 문맥-p63")
    samples(capsys)
    solar = site.models[1]
    with monkeypatch.context() as patch:
        def must_skip(*args, **kw):
            pytest.fail("no topic to retrieve")
        for name in ("_vector", "_documents", "_matches"):
            patch.setattr(recall, name, must_skip)
        patch.setattr(personal, "record_order", must_skip)
        solar.replies = ["비공개응답-b78"]
        say(client, path, "solar", "안녕!", writing_mode="auto")
    sent = str(solar.inputs[-1])
    assert "공통선호-a42" in sent and "현재 대화 문맥-p63" in sent and "별숲" not in sent
    row, = samples(capsys)
    assert row["model"] == "solar" and row["status"] == "completed"
    assert row["calls"] == 1 and row["firstTextMs"] <= row["totalMs"]
    assert row["vectorMs"] is None and row["searchMs"] is None
    assert row["profileMs"] is not None and row["memoryReadMs"] is not None
    assert all(x not in str(row) for x in ("a42", "p63", "b78", "별숲", "안녕", "example.org"))
    # A short work name or mixed greeting can match a saved fact. Since
    # scoped recall, a new chat needs a source cue to search the library.
    doc = upload(client, SOLAR, "별숲교육관은 서관 2층", "destination.txt")
    for question in ("안녕하세요, 별숲교육관 예산과 위치는?", "별숲교육관", "별숲"):
        say(client, _thread(client, SOLAR), "solar", question)
        assert "55만원" in str(solar.inputs[-1])
        assert "서관 2층" not in str(solar.inputs[-1])
        assert samples(capsys)[0]["historyMs"] is None
        say(client, _thread(client, SOLAR), "solar", "업무공간에서 찾아줘. " + question)
        if question != "별숲":
            assert "서관 2층" in str(solar.inputs[-1])
        assert samples(capsys)[0]["historyMs"] is not None
    say(client, _thread(client, SOLAR), "solar", "고맙습니다", files=[doc])
    assert "서관 2층" in str(solar.inputs[-1])


def test_call_and_failure_timing(browsers, site, monkeypatch, capsys):
    client = browsers()
    register(client)
    monkeypatch.setenv("GALPI_CHAT_TIMING", "1")
    model = site.models[0]
    doc = upload(client, LUNA, "PRIVATE-42")
    model.replies = [action("read", "source", source=doc, start=1, count=1), "done"]
    say(client, _thread(client), "luna", "무료 모의 읽기", files=[doc])
    row, = samples(capsys)
    assert row["calls"] == 2 and row["interruptedCalls"] == 0
    assert row["modelFirstTextMs"] is None and row["firstTextMs"] is not None
    assert doc not in str(row) and "PRIVATE-42" not in str(row)

    async def broken(*args):
        yield "phase", "thinking"
        raise RuntimeError("PRIVATE-error-detail")

    monkeypatch.setattr(model, "stream", broken)
    response = client.post(_thread(client) + "/send", json=dict(
        text="PRIVATE-prompt", approve=True, model="luna", auto_tools=True))
    assert response.is_success
    row, = samples(capsys)
    assert row["status"] == "failed" and row["calls"] == row["interruptedCalls"] == 1
    assert row["firstTextMs"] is None and row["modelMs"] is not None
    assert "PRIVATE" not in str(row)


def test_usage_checkout_wait_is_not_provider_latency(browsers, site, monkeypatch, capsys):
    import time
    from galpi.core import engine

    client = browsers()
    register(client)
    monkeypatch.setenv("GALPI_CHAT_TIMING", "1")
    attempts = client.web.usage.attempts
    complete = attempts.complete
    start = clock = time.monotonic()

    def delayed(token, usage):
        nonlocal clock
        complete(token, usage)
        clock += 3

    # Only the simulated accounting wait advances the model clock.
    monkeypatch.setattr(engine, "time", SimpleNamespace(monotonic=lambda: clock))
    monkeypatch.setattr(attempts, "complete", delayed)
    say(client, _thread(client), "luna", "모의 시간 확인")
    row, = samples(capsys)
    assert clock == start + 3 and row["calls"] == 1
    assert row["modelMs"] == row["streamCloseMs"] == 0


def test_clock_allowlist_and_opt_out(monkeypatch, capsys):
    monkeypatch.setenv("GALPI_CHAT_TIMING", "1")
    clock = ChatTiming("PRIVATE-email")
    clock.admit()
    clock.event("delta", " ", True)
    clock.event("done", dict(status="PRIVATE", error="PRIVATE", receipts=[{"key": "PRIVATE"}]), False)
    clock.event("done", {}, False)
    row, = samples(capsys)
    assert "PRIVATE" not in str(row) and row["detached"] and row["firstTextMs"] is None
    monkeypatch.setenv("GALPI_CHAT_TIMING", "0")
    clock = ChatTiming("solar")
    clock.admit()
    clock.event("done", dict(status="completed"), True)
    assert not samples(capsys)


def test_preload_same_model_and_lexical_is_untouched(monkeypatch):
    called = []
    def encode(texts, role):
        called.append((texts, role, nemotron.embeddings.contract()))
        raise nemotron.embeddings.EmbeddingError("synthetic error")
    monkeypatch.setattr(nemotron.embeddings, "encode", encode)
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    nemotron.prepare_queries()
    assert called == []
    monkeypatch.delenv("CHATNEXT_EMBEDDING")
    nemotron.prepare_queries()
    assert called == [([""], "query", nemotron.CONTRACT)]


@pytest.mark.parametrize("query", ["네", "계속", "안녕 사업", "thanks, revise this", "안녕? 3월은?", "온AI", "보강해"])
def test_short_or_mixed_request_is_not_a_standalone_salutation(query):
    assert not personal.no_topic(SimpleNamespace(current_files=()), query)


def test_stats_ignore_unrelated_lines_and_keep_detached_separate():
    from scripts.chat_latency import summary
    first = dict(event="galpi.chat.timing", model="solar", status="completed",
                 firstTextMs=10, totalMs=12, private="never emit")
    rows = list(summary(["unrelated", "galpi.chat.timing incomplete", json.dumps(first),
                         json.dumps(dict(first, firstTextMs=20)), json.dumps(dict(first, detached=True)),
                         json.dumps(dict(first, status="failed", searchMs=10)),
                         json.dumps(dict(first, searchMs=0)), json.dumps(dict(first, firstTextMs=None))]))
    groups = {r["group"]: r for r in rows}
    assert set(groups) == {"no_search", "search", "no_text_event", "detached", "unfinished"}
    assert groups["no_search"]["times"]["firstTextMs"] == dict(n=2, median=15, p95=20)
    assert "never emit" not in str(rows)


def test_worker_query_preload_runs_off_request_path(tmp_path, monkeypatch):
    from threading import Event
    from tests.core.test_app import Recorder, send
    from tests.galpi.test_application import opened
    from galpi import create_app
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES", raising=False)
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    monkeypatch.setenv("GALPI_INDEX_MODE", "worker")
    monkeypatch.setenv("GALPI_QUERY_PRELOAD", "1")
    started, release, expired = Event(), Event(), Event()

    def hold_encoder():
        started.set()
        if not release.wait(12):
            expired.set()

    monkeypatch.setattr(nemotron, "prepare_queries", hold_encoder)
    with opened(create_app(tmp_path/"a", Recorder())) as (c, _, _, path):
        try:
            assert started.wait(5)
            send(c, path, "안녕하세요!")
            assert not expired.is_set()
        finally:
            release.set()
    started.clear()
    monkeypatch.setenv("GALPI_QUERY_PRELOAD", "0")
    with opened(create_app(tmp_path/"b", Recorder())) as (c, _, _, path):
        send(c, path, "안녕하세요!")
    assert not started.is_set()


@pytest.mark.parametrize("status", ["completed", "incomplete", "failed"])
def test_luna_stops_only_on_terminal_event_and_closes(monkeypatch, status):
    import asyncio
    from contextlib import asynccontextmanager
    from galpi.backend import runtime

    exits = []
    final = dict(status=status, output=[{"type": "message"}], usage={"total_tokens": 77})

    class Events:
        response = SimpleNamespace(headers={"x-request-id": "test-only"})

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            exits.append("stream")

        async def __aiter__(self):
            yield SimpleNamespace(type="response.output_text.delta", delta="검토")
            yield SimpleNamespace(type="response.output_text.done")
            yield SimpleNamespace(type="response.output_text.delta", delta=" 결과")
            response = SimpleNamespace(usage=final["usage"]) if status=="failed" else final
            yield SimpleNamespace(type=f"response.{status}", response=response)
            pytest.fail("waited for redundant trailer")

    sent = []
    async def create(**kw):
        sent.append(kw)
        return Events()

    @asynccontextmanager
    async def fake_client(_):
        try:
            yield SimpleNamespace(responses=SimpleNamespace(create=create))
        finally:
            exits.append("client")

    monkeypatch.setattr(runtime, "client", fake_client)
    monkeypatch.setattr(runtime, "original", lambda e: e)

    async def collect():
        return [event async for event in runtime.Luna().stream([], [], False, 1000)]

    if status == "failed":
        with pytest.raises(runtime.ProviderFailure) as exc:
            asyncio.run(collect())
        assert exc.value.usage == {"total_tokens":77}
        assert exits == ["stream","client"]
        return
    assert asyncio.run(collect()) == [
        ("delta", "검토"), ("delta", " 결과"), ("response", final | {"request_id": "test-only"})]
    assert exits == ["stream", "client"]

    async def format_only():
        return [event async for event in runtime.Luna().format_stream([], 1000)]

    assert asyncio.run(format_only())[-1][1]["reasoning_request"] == "low"
    assert sent[0]["reasoning"]["effort"] == runtime.OPTIONS["reasoning"]["effort"] == "xhigh"
    assert sent[1]["reasoning"]["effort"] == "low"
    assert sent[1]["tools"] == [] and sent[1]["tool_choice"] == "none"
    assert sent[1]["max_output_tokens"] == sent[0]["max_output_tokens"]


def test_last_call_timing_does_not_mix_tool_wait_and_answer():
    clock = ChatTiming("luna")
    clock.admit()
    row = clock.sample(dict(status="completed", receipts=[
        dict(modelStartSeconds=.1, seconds=1, stream_close_seconds=.2),
        dict(modelStartSeconds=2, seconds=3, terminal_wait_seconds=.0123,
             stream_close_seconds=.0005, queryCacheHit=True, queryQueueSeconds=.004)]), True)
    assert row["calls"] == 2 and row["modelMs"] == 4000
    assert row["terminalWaitMs"] == 12.3 and row["streamCloseMs"] == .5
    assert row["vectorReused"] and row["vectorQueueMs"] == 4 and row["vectorEncodeMs"] is None


def test_exact_vector_reuse_scope_expiry_and_retry(monkeypatch):
    from contextlib import nullcontext
    from dataclasses import replace
    from galpi.core import query_vectors
    from galpi.skills import Scope
    import numpy as np

    calls = []
    now = [0]
    cache = query_vectors.QueryVectors()
    scope = Scope("owner", "space", "luna", 5, True, True)
    index = SimpleNamespace(foreground=lambda _: nullcontext(), cold_encoder=False, query_vectors=cache)
    store = SimpleNamespace(history_index=index)
    admitted = [True]
    db = SimpleNamespace(execute=lambda *args: SimpleNamespace(fetchone=lambda: admitted[0]))

    def encode(texts, role):
        assert role == "query"
        calls.extend(texts)
        if texts[0] == "retry" and calls.count("retry") == 1:
            raise nemotron.embeddings.EmbeddingError("offline")
        return [np.array([len(calls)], dtype="float32")]

    def get(s=scope, query="private question"):
        ev = SimpleNamespace(store=store, scope=s, owner=s.owner, recall_timings={}, query_cache={})
        v = recall._vector(ev, db, query)
        if v is not None:
            assert recall.materials._query_embedding(query, ev.query_cache) is v
        return v

    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    monkeypatch.setattr(query_vectors, "monotonic", lambda: now[0])
    monkeypatch.setattr(recall.materials, "embed", encode)
    with nemotron.selected():
        get()[0] = 50
        assert get()[0] == 1 and len(calls) == 1
        assert "private question" not in repr(cache._entries)
        admitted[0] = False
        assert get() is None
        admitted[0] = True
        for change in (dict(owner="other"), dict(workspace="new"), dict(destination="solar"),
                       dict(epoch=6), dict(history=False), dict(personal=False)):
            assert get(replace(scope, **change))[0] > 1
        assert len(calls) == 7 and get(query="private QUESTION")[0] == 8
        now[0] += cache.lifetime
        assert get()[0] == 9 and len(cache._entries) == 1
        assert get(query="retry") is None and get(query="retry")[0] == 11
        for i in range(cache.limit + 2):
            get(query=f"new {i}")
        assert len(cache._entries) == cache.limit


def test_concurrent_duplicate_shares_only_inference(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import nullcontext
    from threading import Barrier
    from galpi.core.query_vectors import QueryVectors

    cache = QueryVectors()
    calls = []
    barrier = Barrier(4)
    def enter(_):
        barrier.wait(5)
        return nullcontext()
    def query(i):
        timing = {}
        with nemotron.selected():
            v = cache.get("scope", "동일 질문", timing, SimpleNamespace(foreground=enter))
        assert v == [1]
        return timing["queryCacheHit"]
    def encode(q, role):
        calls.append(role)
        return [[1]]

    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    monkeypatch.setattr(recall.materials, "embed", encode)
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(query, range(4))) == 3
    assert calls == ["query"]


def test_only_matching_notes_attached_to_same_edition_with_spare_budget(monkeypatch):
    def snippet(n, text):
        return dict(n=n, body=text, loc=f"page {n}", structure="{}")
    def excerpt(db, key, start, limit, model_view):
        assert key == "current" and model_view and limit == 9
        return [snippet(2, "※ 대상 지역은 세 곳"), snippet(3, "※ 관계 없는 주의사항"),
                snippet(6, "신청자* 집계 결과"), snippet(7, "* 접수 마감 전 등록자"),
                snippet(8, "※ 대상 지역은 세 곳으로 동일")]
    monkeypatch.setattr(recall, "excerpt", excerpt)
    doc = dict(source="current", title="경과", passages=[
        snippet(1, "모집 대상 지역별 집계 보고서"), snippet(6, "신청자* 집계 결과")])
    words = ("모집", "대상", "지역", "신청자", "집계")
    recall._supporting_notes(None, doc, words, 100)
    assert len(doc["passages"]) == 2
    recall._supporting_notes(None, doc, words, 2000)
    assert [p["n"] for p in doc["passages"]] == [1, 6, 7, 8]
    assert all(p["_address"][0] == "current" for p in doc["passages"][2:])


def test_report_timing_separates_stages_without_counting_progress_as_answer():
    clock = ChatTiming("luna")
    clock.event("phase","policy_content",True)
    clock.event("writing_progress",{"stage":"draft","chars":100},True)
    clock.event("phase","policy_format",True)
    row = clock.sample({"status":"completed"}, True)
    assert row["draftMs"] >= 0 and row["formatMs"] >= 0
    assert row["firstTextMs"] is None


@pytest.mark.parametrize("failure,reason", [
    (None,"upstream_eof"), (TimeoutError(),"upstream_timeout"),
    (ConnectionResetError(),"upstream_disconnect"),
])
def test_interruption_code(browsers, site, monkeypatch, capsys, failure, reason):
    c = browsers()
    register(c)
    async def broken(*args):
        yield "delta", "PRIVATE content"
        if failure:
            raise failure
    monkeypatch.setattr(site.models[0], "stream", broken)
    c.post(_thread(c)+"/send",json=dict(text="검증", approve=True, model="luna")).raise_for_status()
    row, = samples(capsys)
    assert row["termination"] == reason and row["missingUsage"] == 1
    assert row["usageReports"] == 0 and "PRIVATE" not in str(row)


def test_skill_finalization_failure_keeps_provider_accounting(browsers,site,monkeypatch,capsys):
    from galpi import runtime
    from tests.galpi.test_policy_stages import selected
    c=browsers()
    register(c)
    async def success(*args):
        yield "delta", "가상 교육 안내"
        yield "response", dict(status="completed", output=[], usage=dict(input_tokens=20, output_tokens=7))
    def broken(*args):
        raise RuntimeError("PRIVATE-postprocess")
    monkeypatch.setattr(site.models[0],"stream",success)
    monkeypatch.setattr(runtime.speech,"record",broken)
    c.post(_thread(c)+"/send", json=dict(text="가상의 교육 안내 보도자료",model="luna",
           approve=True, auto_tools=True,onedit=selected("press-release"))).raise_for_status()
    row,=samples(capsys)
    assert row["termination"]=="skill_postprocess" and row["status"]=="interrupted"
    assert row["usageReports"]==1 and row["inputTokens"]==20 and row["outputTokens"]==7
    assert "PRIVATE" not in str(row)
    with c.web.db() as db:
        assert tuple(db.execute("SELECT calls,total_tokens,missing_usage FROM galpi_model_usage").fetchone())==(1,27,0)


def test_classify_failed_requests():
    from galpi.backend.chat_timing import outcome_status
    for reason,code in (("provider_price_limit",503),("provider_incomplete",502),("upstream_timeout",504),
                        ("generation_error",500),("permissions_changed",403)):
        assert outcome_status(dict(status="failed",termination=reason)) == code
        assert outcome_status(dict(status="cancelled",termination=reason)) == 499


@pytest.mark.parametrize("error,reason", [
    ("approved_zdr_route_or_capability_unavailable","provider_route"),
    ("invalid_editor_input","editor_pre_dispatch"),
    ("content_filter","content_filter"),
    ("max_output_tokens","max_output_tokens"),
])
def test_edit_failure_distinguishes_preflight_from_remote(error,reason):
    clock=ChatTiming("solar")
    receipts=[dict(modelStartSeconds=0,usage=dict(input_tokens=5,output_tokens=3)),
              dict(operation="policy_format",httpStatus=503)]
    row=clock.sample(dict(status="incomplete",receipts=receipts,error=error),True)
    assert row["termination"]==reason and row["formatCalls"]==0 and row["formatHttp"]==503
    receipts.append(dict(modelStartSeconds=1,operation="stream_interrupted",failureReason="upstream_disconnect"))
    row=clock.sample(dict(status="incomplete",receipts=receipts,error="unknown"),False)
    assert row["termination"]=="upstream_disconnect" and row["formatCalls"]==1
    assert row["usageReports"]==1 and row["missingUsage"]==1
