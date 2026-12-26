"""Offline transport checks for revision guidance and existing provider identities."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from galpi.backend import runtime
from galpi.backend.edit_guidance import EDIT_GUIDANCE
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
    assert adapter.instructions.count(EDIT_GUIDANCE) == 1
    assert runtime.GUIDE not in adapter.instructions
    assert "원본 다운로드" not in adapter.instructions
    assert EDIT_GUIDANCE not in adapter.summary_instructions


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
    assert EDIT_GUIDANCE not in runtime.compaction.SUMMARY_GUIDE
