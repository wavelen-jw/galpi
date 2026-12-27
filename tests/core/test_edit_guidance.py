"""Offline transport checks for revision guidance and existing provider identities."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from galpi.backend import runtime
from galpi.backend.edit_guidance import COMMON_INSTRUCTIONS, EDIT_GUIDANCE, EDIT_PURPOSE, INKLING_EDIT_GUIDANCE
from galpi.core import inkling, solar


def test_solar_v1_destination_is_independent_of_runtime_guidance(monkeypatch):
    # Recorded before the guide change with the synthetic credential below.
    original = "comparison/solar-mini-4-5-261203/a4f7aff9a11c1be3591cddc4"
    assert solar._Provider("fixture", None).key == original
    monkeypatch.setattr(solar._Provider, "instructions", "revised")
    assert solar._Provider("fixture", None).key == original
    assert solar._Provider("different", None).key != original
    with monkeypatch.context() as changed:
        changed.setattr(solar._Provider, "effort", "low")
        assert solar._Provider("fixture", None).key != original
    for change in (dict(model="different"), dict(platform="different")):
        monkeypatch.setattr(solar._Provider, "profile", replace(solar._Solar(), **change))
        assert solar._Provider("fixture", None).key != original


@pytest.mark.parametrize("factory", [
    pytest.param(lambda: solar._Provider("fixture", None), id="solar"),
    pytest.param(lambda: inkling.Inkling("fixture"), id="inkling"),
    pytest.param(lambda: inkling.LegacyInkling("fixture"), id="inkling-legacy"),
])
def test_first_edit_uses_one_public_guide_and_preserves_original(factory, monkeypatch):
    adapter = factory()
    sent = []

    async def capture(messages, tools, final, cap):
        sent.append(messages)
        yield "delta", "결과"

    monkeypatch.setattr(adapter, "request", capture)
    question = "도서관 예약 개선안에서 소재는 두고 방향을 바꿔 줘."

    async def run():
        inputs = [dict(role="user", content=question)]
        return [event async for event in adapter.stream(inputs, [], False, 512)]

    assert asyncio.run(run()) == [("delta", "결과")]
    assert sent == [[dict(role="system", content=adapter.instructions), dict(role="user", content=question)]]
    current_inkling = type(adapter) is inkling.Inkling
    assert adapter.instructions.count(INKLING_EDIT_GUIDANCE) == int(current_inkling)
    assert COMMON_INSTRUCTIONS not in adapter.instructions
    assert adapter.instructions.count(EDIT_PURPOSE) == int(not current_inkling)
    if isinstance(adapter, solar._Provider):
        assert "Make joint actions explicitly joint" in adapter.instructions
        assert EDIT_GUIDANCE not in adapter.instructions
    elif not current_inkling:
        assert EDIT_GUIDANCE in adapter.instructions
    assert runtime.GUIDE not in adapter.instructions
    assert "원본 다운로드" not in adapter.instructions
    assert EDIT_PURPOSE not in adapter.summary_instructions
    assert COMMON_INSTRUCTIONS not in adapter.summary_instructions
    assert INKLING_EDIT_GUIDANCE not in adapter.summary_instructions


def test_luna_counts_and_sends_the_same_common_instructions(monkeypatch):
    sent, counted, compacted = [], [], []

    async def count(**kwargs):
        counted.append(kwargs)
        return SimpleNamespace(input_tokens=100)

    async def compact(**kwargs):
        compacted.append(kwargs)
        return SimpleNamespace(output=[], usage=SimpleNamespace(model_dump=lambda **kw: {}))

    async def create(**kwargs):
        sent.append(kwargs)
        stream = MagicMock()
        stream.__aiter__.return_value = [SimpleNamespace(type="response.output_text.delta", delta="결과")]
        return stream

    @asynccontextmanager
    async def client(_):
        endpoints = SimpleNamespace(create=create, compact=compact, input_tokens=SimpleNamespace(count=count))
        yield SimpleNamespace(responses=endpoints)

    monkeypatch.setattr(runtime, "client", client)
    inputs = [dict(role="user", content="기존 역할을 유지하고 간단히 정리해 줘.")]

    async def run():
        luna = runtime.Luna()
        assert await luna.count_input(inputs, []) == 100
        await luna.compact(inputs)
        return [event async for event in luna.stream(inputs, [], False, 512)]

    assert asyncio.run(run()) == [("delta", "결과")]
    assert len(sent) == len(counted) == len(compacted) == 1
    assert sent[0]["input"] == counted[0]["input"] == compacted[0]["input"] == inputs
    guide = runtime.Luna.instructions
    assert sent[0]["instructions"] == counted[0]["instructions"] == compacted[0]["instructions"] == guide
    assert guide == COMMON_INSTRUCTIONS
    assert "최신 정정" in guide and "접근 권한" in guide and "[S#]" in guide
    assert EDIT_GUIDANCE not in guide
    assert INKLING_EDIT_GUIDANCE not in guide
    assert INKLING_EDIT_GUIDANCE not in runtime.GUIDE
    assert INKLING_EDIT_GUIDANCE not in runtime.compaction.SUMMARY_GUIDE
    assert runtime.GUIDE.count(EDIT_GUIDANCE) == 1
    assert COMMON_INSTRUCTIONS not in runtime.GUIDE
    assert COMMON_INSTRUCTIONS not in runtime.compaction.SUMMARY_GUIDE
    assert EDIT_GUIDANCE not in runtime.compaction.SUMMARY_GUIDE


_SHORTEN = "운영 방법만 두 문장으로 줄여 줘. 접수 경로와 한도, 승인권은 남기고 검토 중인 안은 빼 줘."


@pytest.mark.parametrize(("question", "use_revision"), [
    ("추진 목적에 맞게 운영 방법만 다시 써 줘.", False),
    ("이용자 의견이 실제 결정으로 이어지게 운영 방법을 바꿔 줘. 승인권과 확정된 조건은 유지해.", False),
    ("운영 방법은 확정됐어. 매년 실시한다는 조건을 지키고 표현만 다듬어 줘.", False),
    (_SHORTEN, False),
    (_SHORTEN, True),
], ids=["redesign", "handoff", "wording-only", "shorten", "shorten-with-revision"])
def test_registered_inkling_offers_revision_with_the_same_first_turn_guide(tmp_path, monkeypatch, question, use_revision):
    """A bare adapter lacks the hosted model's writing scope menu."""
    from fastapi.testclient import TestClient

    from galpi import create_app
    from galpi.backend.store import digest, dump
    from galpi.core.context import BOUNDARY
    from galpi.models import Destinations
    from galpi.writing.profiles import REVISION
    from tests.core.test_app import send
    from tests.galpi.test_onedit import Config, FRAME, HOST, RELEASE

    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    monkeypatch.setenv("GALPI_ONEDIT_HOST_ORIGIN", HOST)
    monkeypatch.setenv("GALPI_ONEDIT_EDITOR_ORIGIN", FRAME)
    monkeypatch.setattr(Config, "assets", lambda self: (RELEASE, {"/ai/editor/": b"<html></html>"}))
    monkeypatch.setenv("GALPI_INKLING_ACCOUNTS", "writer@example.org")
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.delenv("GALPI_INKLING_ROUTE", raising=False)
    monkeypatch.delenv("GALPI_INKLING_KEY_FILE", raising=False)
    (profile, adapter), = inkling.configured()
    sent = []

    async def capture(messages, tools, final, cap):
        sent.append((messages, tools))
        if use_revision and len(sent) == 1:
            yield "response", dict(status="completed", output=[dict(
                type="function_call", name="writing_method", call_id="revision",
                arguments=dump(dict(method="policy-report", scope="revision")))])
            return
        yield "delta", "원고"
        yield "response", dict(status="completed", output=[dict(
            type="message", role="assistant", content=[dict(type="output_text", text="원고")])])

    monkeypatch.setattr(adapter, "request", capture)
    app = create_app(tmp_path / "work", adapter)
    Destinations([(profile, adapter)]).bind(app.state.store)
    source = "\n".join([
        "이용자가 직접 운영하는 도서관", "확정 사항",
        "○ 도서관 누리집에서 제안을 받는다.",
        "○ 1인당 월 2건, 도서관 전체 월 30건까지 접수한다.",
        "○ 최종 승인권자는 관장이다.",
        "운영 방법", "○ 매년 설문을 실시한다.", "○ 담당자가 설문 응답을 취합한다.",
        "검토 중", "○ 월 50건으로 확대하는 방안은 미정이다.",
    ])
    with TestClient(app, base_url=HOST, headers={"Origin": HOST}) as client:
        client.headers["Authorization"] = "Bearer " + app.state.store.identity("writer")
        sid = client.post("/api/files", headers={"X-Filename": "brief.txt"}, content=source.encode()).json()["id"]
        path = "/api/chats/" + client.post("/api/chats").json()["id"]
        send(client, path, question, files=[sid], current_only=True, use_attached=True, writing_mode="auto")
        receipts = client.get(path).json()["turns"][-1]["receipts"]
    assert len(sent) == (2 if use_revision else 1)
    messages, tools = sent[0]
    system, user = messages
    assert system == dict(role="system", content=adapter.instructions)
    assert system["content"].count(INKLING_EDIT_GUIDANCE) == 1
    assert user["role"] == "user"
    assert user["content"].startswith(BOUNDARY) and user["content"].endswith(question)
    assert user["content"].count(question) == 1
    # A short output request must not trim source conditions outside the edit span.
    remaining = user["content"]
    for line in source.splitlines():
        _, found, remaining = remaining.partition(line)
        assert found, line
    assert INKLING_EDIT_GUIDANCE not in user["content"]
    if use_revision:
        follow, _ = sent[1]
        assert follow[:2] == messages
        assert follow[-1]["role"] == "tool" and REVISION in follow[-1]["content"]
    settings = [digest(dump([batch[0]["content"], menu, adapter.key]).encode()) for batch, menu in sent]
    assert [r["settings_sha256"] for r in receipts if "settings_sha256" in r] == settings
    menu, = [tool for tool in tools if tool["name"] == "writing_method"]
    assert "revision" in menu["parameters"]["properties"]["scope"]["enum"]


@pytest.mark.parametrize("factory", [
    pytest.param(lambda: solar._Provider("fixture", None), id="solar"),
    pytest.param(lambda: inkling.Inkling("fixture"), id="inkling"),
])
def test_revision_preserves_user_roles_and_keeps_a_mistaken_draft_on_its_branch(factory, tmp_path, monkeypatch):
    """Exercise the real adapter up to its network boundary, without judging generated prose."""
    from fastapi.testclient import TestClient

    from galpi import create_app
    from tests.core.test_app import send

    adapter = factory()
    sent = []
    instruction = "기록 담당이 후보를 추천하고 선정은 위원회가 맡아. 현장팀과 결과를 함께 확인해 줘."
    wrong = "기록 담당이 선정하고 위원회가 결과를 단독 확인한다."
    update = "선정만 총회로 바꿔 줘."
    follow = "이제 한 문장으로 줄여 줘."
    replies = iter(["임시 원고", wrong, "다음 초안", "최종 문안", "별도 초안"])

    async def capture(messages, tools, final, cap):
        sent.append(messages)
        answer = next(replies)
        yield "delta", answer
        yield "response", dict(status="completed", output=[dict(
            type="message", role="assistant", content=[dict(type="output_text", text=answer)])])

    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    monkeypatch.setattr(adapter, "request", capture)
    app = create_app(tmp_path / "private", adapter)
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + app.state.store.identity("author")
        path = "/api/chats/" + client.post("/api/chats").json()["id"]
        send(client, path, "선정 방법을 써 줘.")
        correction = send(client, path, instruction)
        send(client, path, update)
        send(client, path, follow)
        branch = client.post(path + "/branch", json={"before": correction, "explicit": True})
        branch.raise_for_status()
        send(client, "/api/chats/" + branch.json()["id"], follow)

    assert len(sent) == 5
    assert all(batch[0] == dict(role="system", content=adapter.instructions) for batch in sent)
    assert update not in str(sent[:2])
    assert [m["role"] for m in sent[3]] == ["system", "user", "assistant", "user", "assistant",
                                          "user", "assistant", "user"]
    assert sent[3][3]["content"].endswith(instruction)
    assert sent[3][4]["content"] == wrong
    assert sent[3][5]["content"].endswith(update)
    assert sent[3][-1]["content"].endswith(follow)
    assert all(text not in str(sent[4]) for text in (instruction, wrong, update))
