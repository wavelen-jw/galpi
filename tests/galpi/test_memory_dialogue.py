"""Synthetic member flow. No external calls."""
import json

from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_personal import change
from tests.galpi.test_website import site, _thread, LUNA


def test_private_change_receipt(browsers, site):
    c = browsers()
    register(c)
    path = _thread(c, LUNA)
    p = site.models[0]
    body = "회의록 첫머리에 참석 인원 표기"
    mid = c.put(LUNA + "/memories/new", json=dict(
        body="테스트: " + body, scope="global", confirmed=True)).json()["id"]

    def ask(text, *replies, **opts):
        p.replies = list(replies)
        return say(c, path, "luna", text, writing_mode="auto", **opts)

    def inputs():
        return json.dumps(p.inputs[-1], ensure_ascii=False)

    first = ask("안녕하세요", "첫인사")
    assert body not in inputs()
    ask("안녕하세요", "두번째", retry_of=first)
    assert body not in inputs() and "첫인사" not in inputs()
    menu = action("request_tools", "open", group="memory")
    q = "등록한 선호는?"
    ask(q, menu, change(q, "read", "S1"), body)
    assert result(p, "m")["memory"].endswith(body) and mid not in inputs()
    ask("삭제해", menu, change("삭제해", "forget", "S1"), "삭제 완료")
    assert c.get(LUNA + "/memories").json() == []
    ask("처리 결과는?", "완료")
    assert "last_memory_change" in inputs() and body not in inputs() and mid not in inputs()
    ask("다시 확인", menu, change("", "status"), "삭제됨")
    assert result(p, "m")["last_memory_change"] == ["forget"]
    assert body not in inputs() and mid not in inputs()
    path = _thread(c, LUNA)
    ask("처리 결과는?", menu, change("처리", "status"), "없음")
    assert result(p, "m")["last_memory_change"] is None
    ask("앞으로 " + body + " 기억해", menu, change(body, kind="preference_all_work"), "저장")
    assert [m["body"] for m in c.get(LUNA + "/memories").json()] == [body]


def test_staged_confirmation_waits_for_commit():
    import asyncio
    from types import SimpleNamespace
    from galpi.partial import stream

    async def deliver(status):
        sent = []

        async def emit(kind, value):
            sent.append(kind)

        run = SimpleNamespace(params=SimpleNamespace(onedit=None, web=False),
                              access=SimpleNamespace(changes=[object()]), emit=emit,
                              answer="삭제 완료", current_input_only=lambda: True)
        receive = stream(run)
        await receive("delta", run.answer)
        assert sent == []
        await receive("done", {"status": status})
        return sent

    assert asyncio.run(deliver("completed")) == ["delta", "done"]
    for status in ("failed", "cancelled", "incomplete"):
        assert asyncio.run(deliver(status)) == ["done"]
