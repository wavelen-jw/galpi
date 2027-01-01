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


def test_short_tag_fragment_cannot_corroborate_an_incidental_word():
    methods = {"x": dict(title="소식지", description="우리 이웃의 이야기", tags=["생활수기", "기고"])}
    assert not shortlist(methods, "우리 생활 일정을 정리해 줘", None)
    for query in ("생활수기 부탁해", "기고 내용 써 줘", "이웃 이야기 써 줘"):
        assert shortlist(methods, query, None) == methods
    assert shortlist(methods, "우리 생활", "x") == methods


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


def test_new_length_is_not_an_edit_of_existing_text():
    from galpi.writing.stages import local_edit

    for request in ("공연 인사말을 네 문장만.", "새 소식지 2문단만 써줘", "두 문장만 작성해 줘."):
        assert not local_edit(request)
    for request in ("첫 문장만", "기존 두 문장만 새로 써 줘", "문장 한 개만 고쳐 줘", "세 문장만 삭제",
                    "선택한 문단만 더 짧게 다듬어", "마지막 두 문장만", "제목만", "첫 문장만 바꿔 줘"):
        assert local_edit(request)


def test_short_fragment_of_skill_name_is_not_a_title():
    for label, fragment in (("보고서", "보고"), ("분리수거", "분리")):
        methods = {"x": dict(title=label, description="정책 개선")}
        assert not shortlist(methods, f"이거 {fragment} 결과 알려줘", None)
        assert shortlist(methods, f"{label} 작성해", None) == methods
        assert shortlist(methods, fragment, "x") == methods
        assert shortlist(methods, fragment, None, {"x": .95}) == methods


def test_complete_chat_hides_only_redundant_addresses(browsers, site):
    from tests.galpi.test_website import _menus
    c = browsers()
    register(c)
    p = site.models[0]
    menu = _menus(p)
    path = _thread(c)
    p.replies = ["바람", "바람", "선택한 이름은 바람", "확인"]
    tid = say(c, path, "luna", "모임 이름 하나 추천해줘", writing_mode="auto")
    say(c, path, "luna", "그 이름만 반복해", writing_mode="auto")
    assert not {"search", "search_in", "read", "related"}.intersection(menu[-1])
    assert tid not in dump(p.inputs[-1])
    assert "모임 이름" in dump(p.inputs[-1]) and "바람" in dump(p.inputs[-1])
    say(c, path, "luna", "선택한 답변을 써줘", target=tid, writing_mode="auto")
    assert tid in dump(p.inputs[-1]) and "search" in menu[-1]
    say(c, _thread(c), "luna", "어떤 이름이었지?", writing_mode="auto")
    assert "search" in menu[-1]


def test_other_authorized_chat_keeps_search_on_followup(browsers, site):
    from tests.galpi.test_website import _menus
    c = browsers()
    register(c)
    p = site.models[0]
    menu = _menus(p)
    p.replies = ["별", "안녕", "확인"]
    say(c, _thread(c), "luna", "소설 이름은 별", writing_mode="auto")
    path = _thread(c)
    say(c, path, "luna", "안녕", writing_mode="auto")
    say(c, path, "luna", "소설 이름이 뭐지?", writing_mode="auto")
    assert "search" in menu[-1]


def test_memory_scope_filters_only_unsolicited_document_styles(browsers, site):
    c = browsers()
    register(c)
    p = site.models[0]
    p.replies = ["민들레", "소개", "확인"]
    style = "월간 회의록에는 늘 발언자별 소제목을 붙여 주세요."
    general = "항상 정중하게 말해 주세요."
    for text in [style, general]:
        assert c.put(LUNA + "/memories/new", json=dict(body=text, scope="global", confirmed=True)).is_success
    path = _thread(c)
    say(c, path, "luna", "꽃 이름 하나 말해줘", writing_mode="auto")
    assert general in dump(p.inputs[-1]) and style not in dump(p.inputs[-1])
    say(c, path, "luna", "회의록 정리해줘", writing_mode="auto")
    assert style in dump(p.inputs[-1])
    say(c, _thread(c), "luna", "내 선호를 알려줘", writing_mode="auto")
    assert style in dump(p.inputs[-1])


def test_direct_compose_keeps_style_even_without_document_name(browsers, site):
    from tests.galpi.test_policy_stages import selected
    c = browsers()
    register(c)
    p = site.models[0]
    style = "보고서에는 늘 제목을 짧게 씁니다."
    assert c.put(LUNA + "/memories/new", json=dict(body=style, scope="global", confirmed=True)).is_success
    p.replies = ["공원 벤치에 그늘이 필요합니다.", "## 공원 이용 개선\n\n○ 그늘 조성"]
    say(c, _thread(c), "luna", "공원 그늘을 늘릴 방법을 써줘", onedit=selected())
    assert style in dump(p.inputs[0])


def test_search_can_be_opened_for_original_after_plain_followup(browsers, site):
    from tests.galpi.test_website import _menus
    from tests.galpi.test_application import result
    c = browsers()
    register(c)
    p = site.models[0]
    menu = _menus(p)
    path = _thread(c)
    p.replies = ["확인", "별하늘", action("request_tools", "open", group="sources"),
                 action("search", "check", query="별하늘"), "별하늘"]
    tid = say(c, path, "luna", "이름은 별하늘", writing_mode="auto")
    say(c, path, "luna", "이름을 다시 알려줘", writing_mode="auto")
    assert "search" not in menu[1] and tid not in dump(p.inputs[1])
    say(c, path, "luna", "그 이름을 처음 쓴 원문을 검색해 줘", writing_mode="auto")
    assert "search" in menu[2] and "request_tools" in menu[2]
    assert "search" in menu[3] and "별하늘" in dump(result(p, "check"))


def test_temporary_facts_do_not_enable_writes_but_reads_still_work(browsers, site):
    from tests.galpi.test_website import _menus
    c = browsers()
    register(c)
    p = site.models[0]
    menus = _menus(p)
    path = _thread(c)
    p.replies = ["아침", "미정", "기록"]
    say(c, path, "luna", "오늘 담당은 아침이야. 시간대만.", writing_mode="auto")
    say(c, path, "luna", "변경을 고민 중이야. 변경이 확정됐어?", writing_mode="auto")
    assert "search" not in menus[1]
    assert not {"read", "search_in", "related"}.intersection(menus[1])
    say(c, path, "luna", "그 발언 원문 찾아줘", target=c.get(path).json()["head"], writing_mode="auto")
    assert "search" in menus[-1]


def test_member_write_enforces_literal_scope_even_with_full_quote(browsers, site):
    from tests.galpi.test_application import result
    c = browsers()
    register(c)
    p = site.models[0]
    path = _thread(c)
    save = "내가 선호하는 꽃은 장미라고 기억해 줘."
    q = save + " 3 곱하기 4는? 숫자만."
    p.replies = [action("request_tools", "open", group="memory"), change(q), "12"]
    say(c, path, "luna", q, writing_mode="auto")
    saved, = c.get(LUNA + "/memories").json()
    assert saved["body"] == save
    assert result(p, "m")["반영"][0]["내용"] == save


def test_write_scope_excludes_one_off_input_without_blocking_management():
    from galpi.recurrence import memory_text, offer_change
    for q in ("오늘 내 자리는 복도 쪽이야. 위치만.", "내 책은 빨강이야. 무슨 색이야?",
              "이번 점심은 국수로 정했어.", "저장하지 마. 내 취미는 등산이야."):
        assert not offer_change(q) and not memory_text(q)
    for q in ("내 취미는 등산이야.", "나는 매번 표로 정리해 줘.", "다음부터 영문으로 해. 기억해 줘.",
              "저장한 사무실 위치를 3층으로 정정해 줘.", "그 기록을 지워 줄래?"):
        assert offer_change(q)


def test_server_delete_status_is_local_and_contains_no_user_text(browsers, site, monkeypatch):
    from galpi.backend.edit_guidance import COMMON_INSTRUCTIONS
    from galpi.runtime import _DELETION_STATUS
    c = browsers()
    register(c)
    p = site.models[0]
    path = _thread(c)
    p.instructions = COMMON_INSTRUCTIONS
    packets = []
    original = type(p).stream

    async def capture(self, inputs, tools, final, cap):
        packets.append((self.instructions, dump(inputs), dump(tools)))
        async for event in original(self, inputs, tools, final, cap):
            yield event

    monkeypatch.setattr(type(p), "stream", capture)
    menu = action("request_tools", "open", group="memory")
    q = "내 호칭은 단풍길로 기억해 줘."
    p.replies = [menu, change(q), "저장", menu, change("그 호칭 삭제", "forget", "S1"),
                 "삭제", "완료", "기록 없음"]
    for text in (q, "그 호칭 삭제", "제대로 처리했는지 확인해 줘."):
        say(c, path, "luna", text, writing_mode="auto")
    system, inputs, tools = packets[-1]
    assert _DELETION_STATUS in system and "last_memory_change" not in inputs
    assert "단풍길" not in system + inputs and '"memory"' not in tools
    assert c.get(LUNA + "/memories").json() == []
    say(c, _thread(c), "luna", _DELETION_STATUS.strip(), writing_mode="auto")
    assert _DELETION_STATUS not in packets[-1][0]


def test_receipt_filters_superseded_refs_without_renumbering():
    from types import SimpleNamespace
    from galpi.personal import _delivery
    refs = [dict(source=k, location="record") for k in ("old", "active", "other")]
    changes = [("active", "forget", "global", "preference", "삭제", None)]
    packet = _delivery(SimpleNamespace(evidence=SimpleNamespace(refs=refs), changes=changes),
                       [{"id": "active"}, {"id": "other"}])
    assert packet["반영"] == [{"작업": "삭제", "ref": "S2"}]
    assert packet["변경하지 않은 참조"] == ["S3"]


def test_complete_branch_hides_source_group_but_preserves_other_tools_and_metadata(browsers, site):
    from tests.galpi.test_writing_budget import trace
    c = browsers()
    register(c)
    p = site.models[0]
    calls = trace(p)
    path = _thread(c)
    p.replies = ["월·화 모두 수업", "없음", "확인", "확인"]
    tid = say(c, path, "luna", "월요일과 화요일에 수업이 있어.", writing_mode="auto")
    say(c, path, "luna", "수업 취소를 검토 중이야. 확정된 취소는?", writing_mode="auto")
    say(c, path, "luna", "앞으로 나를 별님으로 불러 줘.", writing_mode="auto")
    for _, _, tools in calls[1:]:
        assert not {"search", "search_in", "related", "read"}.intersection(t.get("name") for t in tools)
        for t in tools:
            if t.get("name") == "request_tools":
                assert "sources" not in t["parameters"]["properties"]["group"]["enum"]
    request = next(t for t in calls[-1][2] if t.get("name") == "request_tools")
    assert "memory" in request["parameters"]["properties"]["group"]["enum"]
    say(c, path, "luna", "첫 질문을 보낸 시각은?", writing_mode="auto")
    assert not any(t.get("name") == "search" for t in calls[-1][2])
    assert tid in dump(p.inputs[-1]) and '"at"' in p.inputs[-1][0]['content'][0]['text']


def test_event_time_and_message_time_have_different_lookup_needs():
    from galpi.reference_scope import address_requested

    for question in ("내일은 몇 시에 도착해?", "지금 정한 출발 시각", "언제까지야?", "몇 시간 걸려?",
                     "What time does it end?", "When is the concert?"):
        assert not address_requested(question)
    for question in ("첫 질문을 몇 시에 보냈어?", "내가 언제 물어봤지?", "방금 보낸 메시지의 날짜",
                     "When did I send this message?", "What time did I ask?"):
        assert address_requested(question)
        assert not address_requested(question, timestamps_visible=True)
    for question in ("답변 시간", "When did you reply?", "마지막 메시지 ID", "대화 메타데이터", "출처도 인용해", "원문을 찾아서 시간도 알려줘"):
        assert address_requested(question, timestamps_visible=True)


def test_visible_schedule_does_not_reopen_search(browsers, site):
    from tests.galpi.test_writing_budget import trace
    c = browsers()
    register(c)
    p = site.models[0]
    calls = trace(p)
    path = _thread(c)
    p.replies = ["화요일", "아직 미정"]
    tid = say(c, path, "luna", "화요일 만날지는 아직 정하지 않았어.", writing_mode="auto")
    say(c, path, "luna", "언제 만나기로 했어?", writing_mode="auto")
    assert tid not in dump(p.inputs[-1])
    assert "아직 정하지 않았어" in dump(p.inputs[-1])
    assert not {"search", "search_in", "read", "related"}.intersection(t.get("name") for t in calls[-1][2])
    assert '"sources"' not in dump(calls[-1][2])


def test_current_message_time_lookup_stops_only_after_evidence(browsers, site, monkeypatch):
    # Simulate an intact transcript without inline timestamps.
    from galpi import reference_scope
    monkeypatch.setattr(reference_scope, "plain_history", lambda *args, **kw: None)
    from tests.galpi.test_website import _menus
    c = browsers()
    register(c)
    p = site.models[0]
    menus = _menus(p)
    path = _thread(c)
    p.replies = ["알겠어요", action("search", "f", query="참새둥지"), "확인"]
    tid = say(c, path, "luna", "정한 이름은 참새둥지", writing_mode="auto")
    say(c, path, "luna", "내가 몇 시에 질문했어?", writing_mode="auto")
    assert "search" in menus[-2]
    assert tid in dump(p.inputs[-2])
    assert tid in dump(p.inputs[-1][-1]) and "created" in dump(p.inputs[-1][-1])
    assert not {"search", "search_in", "read", "related"}.intersection(menus[-1])


def test_explicit_lookup_keeps_access_after_time_hit(browsers, site):
    from tests.galpi.test_website import _menus
    c = browsers()
    register(c)
    p = site.models[0]
    menus = _menus(p)
    path = _thread(c)
    p.replies = ["알겠어요", action("search", "f", query="참새둥지"), "확인"]
    say(c, path, "luna", "정한 이름은 참새둥지", writing_mode="auto")
    say(c, path, "luna", "첫 질문의 원문을 인용하고 몇 시에 보냈는지 알려 줘.", writing_mode="auto")
    assert "search" in menus[-2] and "read" in menus[-1]


def test_inline_message_time_requires_intact_raw_history():
    from types import SimpleNamespace
    from galpi.core.context import Exchange
    from galpi.reference_scope import References, plain_history

    params = SimpleNamespace(text="첫 질문을 보낸 시각은?", target=None, correction=False, onedit=None)
    row = dict(id="T1", created=1000, access="raw", refs="[]", status="completed")
    store = SimpleNamespace(files={}, rows=[row], references=References(False, False, False))
    for override in (dict(access="shared"), dict(status="incomplete"), dict(id="T2"), dict(refs='["S1"]')):
        store.rows = [row | override]
        frame = Exchange("T1", "질문", "답변", records=[{"turn": "T1"}])
        plain_history(store, params, [frame, Exchange("T2", params.text, None)], branch_only=True)
        assert frame.records == [{"turn": "T1"}]


def test_unmatched_lookup_keeps_sources_available(browsers, site, monkeypatch):
    from galpi import reference_scope
    from tests.galpi.test_website import _menus
    monkeypatch.setattr(reference_scope, "plain_history", lambda *args, **kw: None)
    c = browsers()
    register(c)
    p = site.models[0]
    menus = _menus(p)
    path = _thread(c)
    p.replies = ["알겠어요", action("search", "f", query="zzzNoMatch777"), "확인"]
    say(c, path, "luna", "정한 이름은 참새둥지", writing_mode="auto")
    say(c, path, "luna", "내가 몇 시에 질문했어?", writing_mode="auto")
    assert "search" in menus[-2] and "search" in menus[-1]


def test_writing_intent_uses_whole_words_but_not_fragments_or_pasted_examples():
    methods = {"a": dict(title="안내장", description="신청 대상과 혜택", tags=["현장 배부"]),
               "b": dict(title="분석서", description="지표의 변화와 전망을 제시")}
    assert list(shortlist(methods, "참가자에게 배부할 문안을 작성해 줘", None)) == ["a"]
    assert list(shortlist(methods, "전망을 중심으로 간부에게 올릴 초안을 부탁해", None)) == ["b"]
    assert not shortlist(methods, "지표 찾아줘", None)
    assert not shortlist(methods, "현장으로 가는 길 알려 줘", None)
    assert not shortlist(methods, "지표면 온도에 대해 써 줘", None)
    assert not shortlist(methods, "문장을 줄여 줘.\n## 원문\n전망을 작성해 줘", None)


def test_compose_with_attachment_keeps_applicable_style_and_explicit_recall(browsers, site):
    from tests.galpi.test_account_continuity import upload
    from tests.galpi.test_policy_stages import selected

    c = browsers()
    register(c)
    p = site.models[0]
    general, matching, other = "항상 우리말로 답해 줘.", "보고서에는 짧은 제목을 씀.", "작업 일지에는 장소를 먼저 씀."
    for text in (general, matching, other):
        assert c.put(LUNA + "/memories/new", json=dict(body=text, scope="global", confirmed=True)).is_success
    f = upload(c, LUNA, "이번 회의에서 일지에는 시간을 적기로 함")
    p.replies = ["개선안", "## 개선안\n\n○ 처리기간", "확인", "확인"]
    say(c, _thread(c), "luna", "담당자와 일정을 정정해 작성해 줘", files=[f], onedit=selected())
    assert all(t in dump(p.inputs[0]) for t in (general, matching))
    assert other not in dump(p.inputs[0])
    say(c, _thread(c), "luna", "담당자 보고서에 쓸 내용을 정리해 줘", files=[f], writing_mode="auto")
    assert matching in dump(p.inputs[-1]) and other not in dump(p.inputs[-1])
    say(c, _thread(c), "luna", "내 문서별 선호는 뭐지?", files=[f], writing_mode="auto")
    assert all(t in dump(p.inputs[-1]) for t in (general, matching, other))


def test_attachment_discovery_preserves_explicit_comparison_and_source_access(browsers, site):
    from tests.galpi.test_account_continuity import upload
    from tests.galpi.test_application import result
    from tests.galpi.test_website import _menus

    c = browsers()
    register(c)
    p = site.models[0]
    menus = _menus(p)
    upload(c, LUNA, "다솔동 광장 면적 993제곱미터", "shared.txt")
    new = upload(c, LUNA, "다솔동 광장 면적 250제곱미터", "shared.txt")
    other = upload(c, LUNA, "다솔동 서편 121제곱미터", "west.txt")
    p.replies = ["비교 결과", action("search", "local", query="다솔동"), "원문 확인"]
    say(c, _thread(c), "luna", "두 첨부의 면적을 비교한 보고서를 작성해 줘", files=[new, other], writing_mode="auto")
    assert "writing_method" in menus[0] and "search" not in menus[0] and "search_in" not in menus[0]
    say(c, _thread(c), "luna", "두 첨부의 원문에서 면적을 검색해 줘", files=[new, other], writing_mode="auto")
    assert "search" in menus[1]
    assert "993제곱미터" not in dump(p.inputs)
    assert "250제곱미터" in dump(result(p, "local")) and "121제곱미터" in dump(result(p, "local"))
    p.replies = [action("search", "prior", query="다솔동"), "이전 수치와 비교"]
    say(c, _thread(c), "luna", "첨부와 이전 자료에서 다솔동 면적을 찾아 비교해 줘", files=[new], writing_mode="auto")
    assert "993제곱미터" in dump(result(p, "prior"))


def test_attachment_menu_follows_delivery_not_just_file_presence(browsers, site, monkeypatch):
    from galpi.core import context
    from tests.galpi.test_account_continuity import upload

    c = browsers()
    register(c)
    p = site.models[0]
    doc = upload(c, LUNA, "본문 안내\n별지 사용조건")
    p.replies = ["짧은 답변", "다른 답변"]
    original = context.attachment
    stream = p.stream
    seen = []

    def excerpt(*args, **kwargs):
        info, media = original(*args, **kwargs)
        info["passages"] = []
        return info, media

    async def record(inputs, tools, final, cap):
        seen.append({t.get("name"): t for t in tools})
        async for event in stream(inputs, tools, final, cap):
            yield event

    monkeypatch.setattr(p, "stream", record)
    for clipped in (False, True):
        monkeypatch.setattr(context, "attachment", excerpt if clipped else original)
        say(c, _thread(c), "luna", "첨부로 보고서를 작성해 줘", files=[doc], writing_mode="auto")
    assert not {"read", "search", "search_in", "related"}.intersection(seen[0])
    assert "sources" not in seen[0]["request_tools"]["parameters"]["properties"]["group"]["enum"]
    assert {"read", "search"} <= seen[1].keys()
