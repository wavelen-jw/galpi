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
    ask("기억 처리 결과는?", menu, change("처리", "status"), "없음")
    # An unrelated question in a fresh thread must not offer memory changes.
    assert result(p, "m")["last_memory_change"] is None
    ask("처리 결과는?", menu, change("처리", "status"), "없음")
    assert result(p, "m").get("error") and body not in inputs()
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


def test_scoped_memory_edit_and_retry(browsers, site):
    c = browsers()
    register(c)
    p = site.models[0]
    path = _thread(c, LUNA)
    body = "문서 본문은 13포인트, 주석은 10포인트"
    url = LUNA + "/memories"
    c.put(url + "/new", json=dict(body=body, scope="global", confirmed=True)).raise_for_status()

    def ask(q, op, quote, original, **opts):
        p.replies = [action("request_tools", "ask", group="memory"),
                     action("personal_memory", "edit", action=op, record="S1", kind="preference_all_work",
                            quote=quote, original=original), "확인했습니다."]
        return say(c, path, "luna", q, writing_mode="auto", **opts)

    def stored():
        return [x["body"] for x in c.get(url).json()]

    ask("앞으로 14포인트로 바꿔줘.", "update", "14포인트", "12포인트")
    assert result(p, "edit")["error"] and stored() == [body]
    ask("본문만 14포인트로 바꿔줘.", "update", "14포인트", "13포인트")
    assert stored() == ["문서 본문은 14포인트, 주석은 10포인트"]
    path = _thread(c, LUNA)
    ask("본문 조건은 지워", "keep", "본문 조건은 지워", "주석은 10포인트")
    assert stored() == ["주석은 10포인트"], result(p, "edit")
    path = _thread(c, LUNA)
    tid = ask("남은 선호 삭제", "forget", "삭제", None)
    assert not stored()
    # Re-running the earlier deletion must not remove a newly added preference.
    c.put(url + "/new", json=dict(body="표는 왼쪽 정렬", scope="global", confirmed=True)).raise_for_status()
    replay = ask("남은 선호 삭제", "forget", "삭제", None, retry_of=tid)
    assert stored() == ["표는 왼쪽 정렬"]
    assert result(p, "edit")["last_memory_change"] == ["forget"]
    # Repeat the retry itself. The previous reply is not a new mutation.
    ask("남은 선호 삭제", "forget", "삭제", None, retry_of=replay)
    assert stored() == ["표는 왼쪽 정렬"]
    assert result(p, "edit")["last_memory_change"] == ["forget"]
    assert all(not r.get("memoryActions") for t in c.get(path).json()["turns"][-2:] for r in t["receipts"])
    assert result(p, "ask")["처리 결과"] == ["삭제 완료"]
    p.replies = ["확인했습니다.", "4", "맞아요.", "처리되었습니다."]
    say(c, path, "luna", "처리됐나요?")
    assert "last_memory_change" in str(p.inputs[-1])
    say(c, path, "luna", "2+2")
    say(c, path, "luna", "맞아?")
    assert "last_memory_change" not in str(p.inputs[-1])
    say(c, path, "luna", "이전에 기억 삭제 처리는 끝났나요?")
    assert "last_memory_change" in str(p.inputs[-1])


def test_mixed_request_scope():
    from galpi.recurrence import durable
    base = "앞으로 모든 자료에 요일을 넣도록 기억해."
    assert durable(base + " 단 이번 답변만 짧게.") == base
    assert not durable(base + " 단 이번 답변만 기억해.")
    assert not durable(base + " 저장하지 마.")


def test_preference_splice_uses_only_selected_spans():
    from galpi.personal import _edit_preference
    prior = "표 단위는 천원, 주석은 하단"
    request = "위로 옮겨서 기억해."
    assert not _edit_preference(prior, "update", prior, request, request)
    assert not _edit_preference(prior, "update", "하단", request, request)
    assert not _edit_preference(prior, "update", None, "위", request)
    assert not _edit_preference(prior, "keep", "없는 문구", request, request)
    assert _edit_preference(prior, "update", "하단", "위", request) == "표 단위는 천원, 주석은 위"
    assert _edit_preference(prior, "update", prior, "표 생략", "“표 생략”으로 교체") == "표 생략"


def test_conflicting_edit_cancels_pending_removal(browsers, site):
    c = browsers()
    register(c)
    p = site.models[0]
    path = _thread(c, LUNA)
    text = "제품명은 왼쪽에, 날짜는 오른쪽에 표시"
    url = LUNA + "/memories"
    c.put(url + "/new", json=dict(body=text, scope="global", confirmed=True)).raise_for_status()
    q = "제품명만 지워 줘."
    p.replies = [action("request_tools", "open", group="memory"),
                 change(q, "forget", "S1", "preference_all_work"),
                 action("personal_memory", "again", action="update", record="S1",
                        kind="preference_all_work", original=text, quote="원문에 없는 나머지 조건"),
                 "설정을 수정하지 못했습니다."]
    say(c, path, "luna", q, writing_mode="auto")
    assert result(p, "again")["error"] == "literal_current_user_quote_required"
    assert [m["body"] for m in c.get(url).json()] == [text]


def test_narrow_pending_edit():
    from galpi.personal import _narrow_edit
    old = "회의 기록은 오전에 정리"
    staged = "회의 기록은 앞으로는 오후로 바꿔 줘에 정리"
    q = "앞으로는 오후로 바꿔 줘."
    assert _narrow_edit(old, staged, "오전", "오후", q) == "회의 기록은 오후에 정리"
    assert _narrow_edit(old, staged, "회의", "오후", q) is None
    assert _narrow_edit(old, staged, "오전", "다음 주", q) is None
    assert _narrow_edit(old, "회의 기록은 오후로에 정리", "오후로에", "오후로", q) == "회의 기록은 오후로 정리"
