"""Independent chats, deliberate recall and model switches on a single account."""
from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_website import site, LUNA, SOLAR, _thread


def test_new_assignment_and_followups_keep_only_intended_sources(browsers, site, monkeypatch):
    from galpi import recall
    c = browsers()
    register(c)
    luna, solar = site.models
    pref = "쉬운 우리말로 답변"
    assert c.put(LUNA + "/memories/new", json=dict(body=pref, scope="global", confirmed=True)).is_success
    old = upload(c, LUNA, "별무리 행사 기념품 872개", "stale.txt")
    solar.replies = ["별무리 행사 임시 제안 947개"]
    previous = say(c, _thread(c, SOLAR), "solar", "별무리 행사 계획을 제안해", files=[old])
    path = _thread(c, LUNA)
    # Proactive account search is unnecessary, including on generic edits.
    with monkeypatch.context() as mp:
        for name in ("_vector", "_documents", "_matches"):
            mp.setattr(recall, name, lambda *a: (_ for _ in ()).throw(AssertionError("account scan")))
        luna.replies = [action("read", "file", source=old, start=1, count=1),
                        action("read", "past", source=previous, start=1, count=1),
                        "현재 문안에는 15개만 포함"]
        say(c, path, "luna", "별무리 행사를 어떻게 설계할까?")
        assert all("error" in result(luna, k) for k in ("file", "past"))
        assert pref in str(luna.inputs[0]) and "872개" not in str(luna.inputs)
        assert "947개" not in str(luna.inputs)
        solar.replies = ["현재 행사 기념품은 15개"]
        say(c, path, "solar", "목차를 다시 작성해")
        assert "15개" in str(solar.inputs[-1]) and "947개" not in str(solar.inputs[-1])
    say(c, path, "luna", "업무공간의 별무리 행사 자료를 찾아줘")
    assert "872개" in str(luna.inputs[-1]) and "947개" not in str(luna.inputs[-1])


def test_history_decision_does_not_open_draft_via_tools(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    solar.replies = ["은설동 희망학교 임시 대안 943명"]
    t = say(c, _thread(c, SOLAR), "solar", "은설동 희망학교 정원을 28명으로 확정했어")
    luna.replies = [action("search_in", "s", collection="conversations", source=None, query="희망학교"),
                    action("read", "r", source=t, start=1, count=1),
                    action("related", "links", source=t), "정원은 28명"]
    say(c, _thread(c), "luna", "지난번 은설동 희망학교에서 내가 확정한 인원은?")
    assert "28명" in str(luna.inputs[0])
    assert "28명" in str(result(luna, "r"))
    assert "943명" not in str(luna.inputs)
    say(c, _thread(c), "luna", "지난번 은설동 희망학교 답변 원고를 복원해 줘")
    assert "943명" in str(luna.inputs[-1]) and "assistant_draft" in str(luna.inputs[-1])
    say(c, _thread(c), "luna", "지난번 자료는 제외하고 은설동 희망학교를 새롭게 설계해 줘")
    assert "943명" not in str(luna.inputs[-1]) and "28명" not in str(luna.inputs[-1])


def test_previous_source_links_use_separate_postgres_scope():
    from unittest.mock import Mock
    from galpi.backend.postgres import Session
    pg = Mock()
    session = Session(pg, "galpi_check")
    session.scope("CREATE TEMP VIEW sources AS SELECT * FROM main.sources s WHERE "
                  "in_thread(s.id) OR (s.approved=1 AND in_recall(s.id))",
                  {"attachment"}, set(), (), {"previous"})
    calls = pg.execute.call_args_list
    assert calls[0].args[1] == ("galpi.in_thread", '["attachment"]')
    assert calls[1].args[1] == ("galpi.in_recall", '["previous"]')
    view = calls[2].args[0]
    assert "s.approved=1 AND (current_setting('galpi.in_recall')" in view
    assert "previous" not in view and "attachment" not in view


def test_pasted_source_is_not_a_retrieval_instruction():
    from types import SimpleNamespace
    from galpi.reference_scope import references, self_contained

    q = "분량을 줄여줘.\n\n## 다음 달 계획\n○ 기존 자료 검색과 업무공간 통합"
    p = SimpleNamespace(text=q, parent=None, files=[], target=None, correction=False)
    scope = references(p, "", [])
    assert not scope.documents and not scope.history
    store = SimpleNamespace(files=set(), references=scope,
                            rows=[dict(access="raw", question="첫 질문", answer="직전 원문")])
    items = [dict(role="user", content=[dict(text="첫 질문")]),
             dict(role="assistant", content=[dict(text="직전 원문")])]
    assert self_contained(store, p, items)
    assert not self_contained(store, p, items[:1])
    p.text = "내 파일에서 지침을 찾아 " + q
    assert references(p, "", []).documents
    assert not self_contained(store, p, items)


def test_profession_survives_new_chat_without_job_details(browsers, site):
    from tests.galpi.test_personal import change
    from tests.galpi.test_account_continuity import references
    c = browsers()
    register(c)
    luna, solar = site.models
    role = "저는 공무원입니다."
    task = "나는 한들동 공원 조성을 담당하고 있어."
    for statement in (role, task):
        luna.replies = [change(statement, kind="role"), "기억했습니다."]
        say(c, _thread(c), "luna", statement + " 기억해 줘.")
    solar.replies = ["예시"]
    say(c, _thread(c, SOLAR), "solar", "업무 자동화 사례를 알려줘")
    assert role in str(references(solar))
    assert task not in str(references(solar))


def test_inline_noun_is_not_account_search():
    from types import SimpleNamespace
    from galpi.reference_scope import references
    p = SimpleNamespace(text="- 자료검색부터 공유까지 지원\n문장 간략하게", parent="T1", files=[])
    assert not references(p, "", []).documents
    p.text = "업무공간에서 관련 자료 검색해 줘"
    assert references(p, "", []).documents


def test_named_style_requires_its_document_title():
    from galpi.recurrence import same_subject
    rule = "제목이 ‘행사 준비표’인 문서에만 적용해. 번호를 제목보다 먼저 적어 줘."
    assert not same_subject(rule, "제목과 번호를 먼저 보여줘")
    assert same_subject(rule, "행사 준비표 제목과 번호를 정리해 줘")
