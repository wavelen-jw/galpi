"""Offline transport checks for revision guidance and existing provider identities."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from galpi.backend import runtime
from galpi.backend.edit_guidance import EDIT_GUIDANCE, EDIT_PURPOSE, REDESIGN_GUIDANCE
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
    assert adapter.instructions.count(REDESIGN_GUIDANCE) == int(current_inkling)
    assert adapter.instructions.count(EDIT_PURPOSE) == int(not current_inkling)
    if isinstance(adapter, solar._Provider):
        assert "Make joint actions explicitly joint" in adapter.instructions
        assert EDIT_GUIDANCE not in adapter.instructions
    elif not current_inkling:
        assert EDIT_GUIDANCE in adapter.instructions
    assert runtime.GUIDE not in adapter.instructions
    assert "원본 다운로드" not in adapter.instructions
    assert EDIT_PURPOSE not in adapter.summary_instructions
    assert REDESIGN_GUIDANCE not in adapter.summary_instructions


def test_luna_counts_and_sends_the_same_edit_guide(monkeypatch):
    sent, counted = [], []

    async def count(**kwargs):
        counted.append(kwargs)
        return SimpleNamespace(input_tokens=100)

    async def create(**kwargs):
        sent.append(kwargs)
        stream = MagicMock()
        stream.__aiter__.return_value = [SimpleNamespace(type="response.output_text.delta", delta="결과")]
        return stream

    @asynccontextmanager
    async def client(_):
        yield SimpleNamespace(responses=SimpleNamespace(create=create, input_tokens=SimpleNamespace(count=count)))

    monkeypatch.setattr(runtime, "client", client)
    inputs = [dict(role="user", content="기존 역할을 유지하고 간단히 정리해 줘.")]

    async def run():
        luna = runtime.Luna()
        assert await luna.count_input(inputs, []) == 100
        return [event async for event in luna.stream(inputs, [], False, 512)]

    assert asyncio.run(run()) == [("delta", "결과")]
    assert len(sent) == len(counted) == 1
    assert sent[0]["input"] == counted[0]["input"] == inputs
    assert sent[0]["instructions"] == counted[0]["instructions"] == runtime.GUIDE
    assert runtime.GUIDE.count(EDIT_GUIDANCE) == 1
    assert REDESIGN_GUIDANCE not in runtime.GUIDE
    assert EDIT_GUIDANCE not in runtime.compaction.SUMMARY_GUIDE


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
