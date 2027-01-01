"""Independent chats, deliberate recall and model switches on a single account."""
import json
from types import SimpleNamespace
from urllib.parse import quote

import pytest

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


@pytest.mark.parametrize("model", ["solar", "luna"])
def test_original_after_correction_is_exact_and_not_a_library_grant(browsers, site, model):
    c = browsers()
    register(c)
    name = "강좌_참여일정표.txt"
    line = "신청 일시: 9월 7일 10시"
    active = upload(c, SOLAR, "참여일정표\n강좌 참여일정표\n담당\n이음팀\n" + line, quote(name))
    other = upload(c, SOLAR, "다른 행사 18일", "other.txt")
    sibling = say(c, _thread(c, SOLAR), "solar", "다른 대화의 독립 요청")
    thread = _thread(c, SOLAR)
    model_api = site.models[model == "solar"]
    solar = site.models[1]
    solar.replies = [action("read", "lookup", source=active, start=5, count=1), "자료 확인"]
    say(c, thread, "solar", name + " 파일에서 신청 일시를 확인해 줘")
    assert line in str(result(solar, "lookup"))
    change = "원본 파일은 두고 현재 일시만 10일로 정정해."
    turn = say(c, thread, "solar", change)
    newer = upload(c, SOLAR, "다른 판본 23일", quote(name))
    model_api.replies = [action("read", "original", source=active, start=5, count=1),
                         action("read", "newer", source=newer, start=1, count=1),
                         action("read", "other", source=other, start=1, count=1),
                         action("read", "sibling", source=sibling, start=1, count=1), "결과"]
    start = len(model_api.inputs)
    reply = say(c, thread, model, "원본 참여일정표에 적힌 일시와 지금 일시를 구분해 줘.")
    first = str(model_api.inputs[start])
    assert change in first and turn in first and line in first and active in first
    assert line in str(result(model_api, "original"))
    for call in ("other", "newer", "sibling"):
        assert "error" in result(model_api, call)
    saved = c.get(thread).json()["turns"][-1]
    refs = saved["refs"]
    n = next(i for i, r in enumerate(refs, 1) if r["source"] == active and r["location"] == "line 5")
    pair = saved["receipts"][-1]["sourceComparison"]
    assert pair["original"] == n and n in saved["receipts"][-1]["contextReferences"]
    assert saved["answer"] == "결과"
    correction = c.get(f"{SOLAR}/turns/{reply}/references/{pair['correction']}").json()
    assert correction["source"] == turn and correction["excerpt"] == change
    assert correction["location"].startswith("question:")
    assert f"S{pair['correction']}" in first
    url = f"{SOLAR}/turns/{reply}/references/{n}"
    reference = c.get(url).json()
    assert reference["version"] == 1 and reference["excerpt"] == line
    c.put(f"{SOLAR}/files/{active}/permission", json={"enabled": False}).raise_for_status()
    assert c.get(url).status_code == 404
    model_api.replies = [action("read", "denied", source=active, start=5, count=1), "사용 불가"]
    say(c, thread, model, "원본 참여일정표에 적힌 일시를 알려 줘.")
    assert "error" in result(model_api, "denied")


def test_file_followup_requires_unambiguous_authorized_continuity():
    from galpi.reference_scope import references

    first = dict(access="shared", id="T1", parent=None, question="A_선정결과표.txt에서 업체를 알려줘",
                 answer="다음과 같습니다 [S1].", attachments="[]", receipts="[]",
                 refs=json.dumps([dict(source="D1", location="line 1", title="A_선정결과표.txt")]))
    correction = dict(first, id="T2", parent="T1", question="반영 업체만 정정했어.", answer="확인했습니다.")
    params = dict(text="원본 선정결과표에 기재된 업체는?", parent="T2", files=[])

    def links(rows=(first, correction), **overrides):
        scope = references(SimpleNamespace(**(params | overrides)), "", rows)
        assert not scope.history and not scope.documents
        return scope.linked

    assert links() == {"D1"}
    assert not links(text="원본 선정결과표는 제외하고 설명해 줘")
    assert not links(text="현재 업체는 어디야?")
    assert not links(text="원본 정산내역서에서 보낸 값은?")
    assert not links(files=["D4"])
    assert not links(target="T1")
    assert not links(parent="T9")
    assert not links((dict(first, access="question"), correction))
    assert not links((dict(first, answer="인용 없음"), correction))
    assert not links((first, dict(correction, question="오늘 별자리 알려 줘")))
    assert not links((first, dict(correction, parent="T9")))
    assert not links((first, dict(correction, attachments='["D3"]')))
    both = dict(first, answer="확인 [S1, S2]", refs=json.dumps(
        json.loads(first["refs"]) + [dict(source="D2", location="line 1", title="A_선정결과표.txt")]))
    assert not links((both, correction))
    assert not links((dict(first, question="BA_선정결과표.txt를 봐 줘"), correction))
    assert not links((dict(first, attachments='["D1"]'), correction))
    assert not links((first, dict(correction, question="B_선정결과표.txt 기준으로 변경")))
    assert not links((first, dict(correction, question="이번 대화만 고려해서 변경")))
    assert not links((first, dict(correction, question="기존 파일은 사용하지 마. 업체명만 정정.")))
    assert not links((first, dict(correction, question="다른 사업 정정")))
    assert not links((first, dict(correction, receipts='[{"currentOnly":true}]')))
    assert not links((first, dict(correction, receipts='[{"documentMode":"edit"}]')))
    assert not links((dict(first, refs=None), correction))
    assert not links((dict(first, receipts="[", refs=[]), correction))
    assert not links((dict(first, refs=[None, {}], receipts=[None]), correction))
    assert links((dict(first, refs=json.loads(first["refs"]), receipts=[]), correction)) == {"D1"}
    assert not links(text="원본 선정결과표와 원본 채점결과표 대조")
    # An unparseable assistant citation never grants access. Only a delivered
    # context reference plus the user's exact filename can anchor such a turn.
    bad = dict(first, answer="확인 [S1, 3행]")
    assert not links((bad, correction))
    assert links((dict(bad, receipts='[{"contextReferences":[1]}]'), correction)) == {"D1"}
    assert not links((dict(bad, receipts='[{"contextReferences":[1]}]', question="표에서 확인"), correction))


def test_repeated_filename_prioritizes_the_field_inside_its_edition(browsers, site):
    c = browsers()
    register(c)
    name = "강좌_참여일정표.txt"
    line = "신청 일시: 9월 7일 10시"
    doc = upload(c, SOLAR, "참여일정표\n참여일정표\n" + line + "\n비고" * 8, quote(name))
    thread = _thread(c, SOLAR)
    say(c, thread, "solar", name + " 파일에서 신청 일시를 확인해 줘")
    say(c, thread, "solar", "현재 일시만 10일로 정정해.")
    say(c, thread, "luna", name + " 원본 참여일정표에 적힌 일시와 지금 일시를 구분해 줘.")
    first = str(site.models[0].inputs[-1])
    assert line in first and doc in first


@pytest.mark.parametrize("name,padding", [
    ("푸른마을_교육신청_확정결과.txt", 0),
    ("확정결과.txt", 0),
    ("푸른마을_교육신청_확정결과.txt", 90),
    ("푸른마을_교육신청_확정결과_" + "모집공고" * 12 + ".txt", 12),
])
def test_named_file_supplies_fields_without_its_co_uploaded_draft(browsers, site, name, padding):
    from tests.galpi.test_linked_work import work

    c = browsers()
    register(c)
    fields = ["교육 일시 8월 15일", "장소 강당", "주관 부서 배움팀", "등록 정원 37명", "비용은 무료"]
    lines = ["푸른마을 교육신청", "변경 내역", "변경 기준", "접수 안내",
             *fields[:2], *["부속자료"] * padding, *fields[2:], "교육 일시와 장소는 이 문서로 확정"]
    final = upload(c, SOLAR, "\n".join(lines), quote(name))
    draft = upload(c, SOLAR, "교육 일시 7월 3일\n장소 별동\n등록 정원 19명", quote("푸른마을_교육신청_초안.txt"))
    say(c, _thread(c, SOLAR), "solar", "푸른마을 교육신청 초안과 확정결과를 첨부합니다.", files=[draft, final])
    model = site.models[1]
    before = len(model.inputs)
    thread = _thread(c, SOLAR)
    reply = say(c, thread, "solar", name + "에서 교육 일시, 장소, 주관 부서, 등록 정원, 비용을 알려줘.")
    assert len(model.inputs) == before + 1
    docs = [r for r in work(model) if r.get("passages")]
    assert [d["source"] for d in docs] == [final]
    assert docs[0]["version"] == 1
    parts = docs[0]["passages"]
    assert set(fields) <= {p["body"] for p in parts}
    if padding <= 12:
        assert [p["body"] for p in parts] == lines
    else:
        assert "부속자료" not in str(parts)
    for p in parts:
        if p["body"] not in fields:
            continue
        source = c.get(f"{SOLAR}/turns/{reply}/references/{p['ref'][1:]}").json()
        assert source["source"] == final and source["version"] == 1
        assert source["location"] == f"line {p['n']}" and source["excerpt"] == p["body"]
    say(c, _thread(c), "luna", name + "와 푸른마을_교육신청_초안.txt를 비교해 줘.")
    assert {d["source"] for d in work(site.models[0]) if d.get("passages")} == {draft, final}


def test_tight_file_budget_preserves_requested_evidence_and_bounds():
    from galpi.recall import _fit_file

    def sample():
        return dict(title="파일이름.txt", source="D123", passages=[
            dict(n=n, loc=f"line {n}", body=text, _address=("D123", f"line {n}", "파일이름.txt"))
            for n, text in enumerate(("파일이름", "부록 " * 80, "대관료 면제"), 1)])

    doc = sample()
    assert 0 < _fit_file(doc, 184, "파일이름.txt에서 대관료는?") <= 184
    assert [p["n"] for p in doc["passages"]] == [3]
    assert not _fit_file(sample(), 80, "대관료는?")


@pytest.mark.parametrize("length", [28, 900, 901])
def test_comparison_requires_the_sent_change_and_correct_edition(length):
    from galpi.core.context import BOUNDARY, Exchange, flatten
    from galpi.recall import comparison_receipt, prepare_comparison, receipt
    from galpi.reference_scope import OriginalFile

    question = "신청 기한 정정".ljust(length, "가")
    row = dict(id="T2", access="shared", question=question)
    original = OriginalFile("D1", "신청안내문", row["id"])
    store = SimpleNamespace(references=SimpleNamespace(original_file=original), rows=[row])
    refs = [dict(source="D1", location="line 1"), dict(source="D1", location="line 2"),
            dict(source="D9", location="line 2")]
    def cite(source, location, title):
        refs.append(dict(source=source, location=location, title=title))
        return f"S{len(refs)}"

    ev = SimpleNamespace(store=store, refs=refs, cite=cite)
    change = Exchange("T2", question, "확인", records=[dict(turn="T2")])
    doc = dict(source="D1", passages=[dict(ref="S1", body="신청안내문"),
                                     dict(ref="S2", cells=["기한", "6일"])])
    current = Exchange("T3", "원본 신청안내문 기한", None, records=[dict(related_work=[doc])])
    frames = [change, current]
    prepare_comparison(ev, frames)
    assert refs[-1]["location"] == (f"question:0-{length}" if length <= 900 else "question")

    def pair():
        items = flatten(frames)
        return comparison_receipt(ev, items, receipt(items[-1]))

    assert pair() == dict(original=2, correction=4)
    assert not comparison_receipt(ev, flatten(frames)[-1:], [1, 2])
    assert not comparison_receipt(ev, flatten(frames), [])
    for wrong in ("S2", "S999", "n/a"):
        change.records[0]["question_ref"] = wrong
        assert not pair()
    change.records[0]["question_ref"] = "S4"
    refs[-1]["source"] = "T9"
    assert not pair()
    refs[-1]["source"] = "T2"
    change.question = "생략된 일부"
    assert not pair()
    change.question = question
    doc["source"] = "D9"
    assert not pair()
    doc["source"] = "D1"
    row["access"] = "question"
    assert not pair()
    row["access"] = "shared"
    current.question = BOUNDARY + json.dumps(current.records)
    current.records.clear()
    assert not pair()


@pytest.mark.parametrize("model", ["luna", "solar"])
def test_explicit_workspace_filename_precedes_similar_titles(browsers, site, model):
    c = browsers()
    register(c)
    home = LUNA if model == "luna" else SOLAR
    recorder = site.models[0 if model == "luna" else 1]
    name = "course_B.txt"
    target = upload(c, home, "최종 결정\n교육 장소 누리관\n주관 교육과", name)
    for other in ("course_B.md", "course-B.txt", "course B.txt"):
        upload(c, home, "미승인별관 교육 장소 담당 부서 원문 검색", quote(other))
    recorder.replies = ["가상 응답"]
    say(c, _thread(c, home), model, f"내 업무공간의 미분류 파일 {name} 원문을 검색해서 교육 장소와 담당 부서를 알려줘.")
    from tests.galpi.test_linked_work import work
    assert [d["source"] for d in work(recorder) if d.get("passages")] == [target]
    payload = json.dumps(recorder.inputs, ensure_ascii=False)
    assert "누리관" in payload and "교육과" in payload
    assert "미승인별관" not in payload


def test_literal_filename_with_spaces_keeps_distinct_explicit_requests():
    from galpi.recall import _named_files

    files = {"a": {"name": "교육 계획.txt"}, "b": {"name": "계획.txt"}}
    assert _named_files(files, {}, (), "교육 계획.txt에서 찾아줘")[0] == {"a"}
    assert _named_files(files, {}, (), "교육 계획.txt와 계획.txt 비교")[0] == {"a", "b"}


def test_literal_filename_is_not_a_permission_grant(browsers, site):
    c = browsers()
    register(c)
    model = site.models[0]
    file_id = upload(c, LUNA, "비공개장소 산들관", "one.txt")
    for route, enabled in [("/personalize", False), (f"/files/{file_id}/permission", False)]:
        assert c.put(LUNA + route, json={"enabled": enabled}).is_success
        if route != "/personalize":
            assert c.put(LUNA + "/personalize", json={"enabled": True}).is_success
        model.replies = ["자료를 확인할 수 없음"]
        say(c, _thread(c, LUNA), "luna", "업무공간 one.txt에서 교육 장소를 알려줘.")
        assert "산들관" not in str(model.inputs[-1])


def test_two_attached_items_do_not_imply_a_library_request():
    from galpi.reference_scope import references

    def library(text):
        return references(SimpleNamespace(text=text, parent=None, files=["D1", "D2"]), "", []).documents

    assert not library("붙임 문서 두 개를 비교해 줘")
    assert not library("기존 자료는 제외하고 각 파일을 대조해 줘")
    assert not library("첨부를 요약해 줘.\n## 원문\n기존 자료도 찾아줘")
    for q in ("내 파일의 최종본과 비교", "첨부와 저장한 계획서를 비교", "이전 보고서를 찾아 대조해 줘",
              "자료함도 찾아봐", "지난 대화와 비교해 줘"):
        assert library(q)
