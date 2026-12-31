"""Member conversations. Synthetic users, no external provider."""
from galpi.backend.store import dump
from galpi.core.context import Exchange
from galpi.reference_scope import defer_attachments
from galpi.writing.lookup import shortlist
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_application import action
from tests.galpi.test_personal import change
from tests.galpi.test_website import site, _thread, LUNA


def test_weak_description_hit_requires_corroboration():
    methods = {"x": dict(title="홍보 문안", description="신입 직원에게 절차를 설명", tags=["소개글"])}
    assert not shortlist(methods, "직원 명단 찾아줘", None)
    for text in ("홍보 문안 부탁해", "신입 직원 안내", "소개글 써줘"):
        assert shortlist(methods, text, None) == methods
    assert shortlist(methods, "고쳐줘", "x") == methods
    assert shortlist(methods, "다른 말", None, {"x": .9}) == methods


def test_nearby_small_sources_share_one_budget():
    def attached(n):
        return Exchange("t", "원문", "요약", [
            dict(source="f", name="test", ref="S1", version=1, blocks=1, passages=[{"body": "x" * n}])])

    frames = [attached(10), attached(1100), attached(1100), Exchange("q", "얼마야?", None)]
    assert defer_attachments(frames)
    assert "passages" in frames[2].records[0]
    assert all(f.records[0]["access"] == "search/read" for f in frames[:2])
    small = [attached(50), attached(50), frames[-1]]
    assert not defer_attachments(small)


def test_restricted_request_receives_only_relevant_skills(browsers, site):
    c = browsers()
    register(c)
    p = site.models[0]
    p.replies = ["알겠습니다."]
    say(c, _thread(c), "luna", "오늘 도서관은 쉬어.", current_only=True, writing_mode="auto")
    assert "writing_candidates" not in dump(p.inputs[-1])


def test_memory_context_follows_its_source_and_forget_is_content_free(browsers, site):
    c = browsers()
    register(c)
    p = site.models[0]
    path = _thread(c)
    body = "모든 대화에서 호칭은 푸른바다님"
    menu = action("request_tools", "open", group="memory")

    def ask(text, *answers, **extra):
        p.replies = list(answers)
        return say(c, path, "luna", text, writing_mode="auto", **extra)

    ask(body + "으로 기억해.", menu, change(body, kind="preference_all_work"), "저장했어요.")
    mid = c.get(LUNA + "/memories").json()[0]["id"]
    ask("3 더하기 5는?", "8")
    ask("맞아?", "맞아요.")
    assert "푸른바다" not in dump(p.inputs[-1][-1])
    assert body in dump(p.inputs[-1][0]) and mid not in dump(p.inputs[-1])
    ask("저장한 선호는?", "모든 대화에서 호칭은 푸른바다님 [S1]")
    assert body in dump(p.inputs[-1][-1])
    forget = ask("그 선호 삭제", menu, change("그 선호 삭제", "forget", "S1"), "삭제했어요.")
    assert c.get(LUNA + "/memories").json() == []
    ask("처리했어?", "완료")
    view = dump(p.inputs[-1])
    assert "last_memory_change" in view and "forget" in view
    assert "푸른바다" not in view and mid not in view
    ask("그 선호 삭제", menu, change("그 선호 삭제", "forget", "S1"), "기존 삭제", retry_of=forget)
    assert "기존 처리 이력" in dump(p.inputs[-1])
    path = _thread(c)
    ask("기억을 삭제했어?", "새 대화")
    assert "last_memory_change" not in dump(p.inputs[-1])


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
