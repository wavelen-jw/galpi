"""Account recall across models. All names, content and credentials are synthetic."""
import json

import pytest
from tests.core.test_context import store

from tests.galpi.test_account_continuity import references, say, upload
from tests.galpi.test_accounts import SECOND, SIDEBAR, browsers, login, register
from tests.galpi.test_website import LUNA, SOLAR, _thread, site


def work(model):
    from galpi.core.context import BOUNDARY
    request = next(msg for msg in reversed(model.inputs[-1]) if msg.get("role") == "user")
    return [item for p in request["content"] if p.get("text","").startswith(BOUNDARY)
            for record in json.loads(p["text"][len(BOUNDARY):]) for item in record.get("related_work", ())]


def decide(client, home, path, turn, quote, action="adopt", reason="", **kwargs):
    response = client.post(home + "/decisions", json=dict(
        chat=path.split("/")[-1], turn=turn, side="answer", quote=quote, action=action,
        confirmed=True, reusable=True, reason=reason, **kwargs))
    assert response.is_success
    return response.json()["id"]


@pytest.mark.parametrize("start,finish,first,second", [
    (SOLAR, LUNA, "solar", "luna"), (LUNA, SOLAR, "luna", "solar")])
def test_distinct_chats_approved_draft_new_decision_and_source(browsers, site, start, finish, first, second):
    pc, phone = browsers(), browsers()
    login(phone, register(pc))
    one, two = site.models if start == LUNA else reversed(site.models)
    other = browsers()
    register(other, SECOND)
    outsider_marker = "다른계정자료표식9917"
    unrelated_marker = "관계없는대화표식7192"
    outsider = upload(other, start, f"별마루 쉼터 운영계획 {outsider_marker}", "other.txt")
    assert other.put(start+f"/files/{outsider}/permission", json={"enabled": True}).is_success
    a = _thread(pc, start)
    b = _thread(phone, finish)
    one.replies = ["별마루 쉼터 방문 지원안\n공휴일은 예약제로 운영\n야간 연장 시범"]
    t = say(pc, a, first, "별마루 쉼터 운영계획 초안을 써줘")
    approved = decide(pc, start, a, t, "공휴일은 예약제로 운영", reason="안내 인력이 적음")
    # A second independent conversation carries a later correction. Its title
    # and location in the sidebar are not a link or a search filter.
    two.replies = ["전면 예약제 검토", "미채택 제안"]
    u = say(phone, b, second, "별마루 쉼터 운영계획 개관 일정 논의")
    rejected = decide(phone, finish, b, u, "전면 예약제", "exclude", "현장 신청 병행")
    v = say(phone, b, second, "개관일은 6월 14일로 정정하고 담당은 시설팀으로 유지해")
    version = pc.get(SIDEBAR).json()["version"]
    assert pc.post(SIDEBAR, json=dict(version=version, action="addProject",
                   id=a.split("/")[-1], title="자료 정리")).is_success
    original = upload(pc, start, "별마루 쉼터 운영계획 협력기관은 작은도서관", "data.txt")
    irrelevant = upload(pc, start, "푸른동 쉼터 운영계획 협력기관은 미술관", "unrelated.txt")
    for key in (original, irrelevant):
        assert pc.put(start+f"/files/{key}/permission", json={"enabled": True}).is_success
    say(pc, _thread(pc, start), first, f"푸른동 쉼터 운영계획 보강, {unrelated_marker}")
    query = "지난번 별마루 쉼터 운영계획에서 이용자 안내를 보강해 줘"
    path = _thread(phone, finish)
    answer = say(phone, path, second, query)
    records = work(two)
    assert {approved, rejected} <= {r.get("record") for r in records}
    assert {t, u, v} <= {r.get("turn") for r in records}
    assert {"adopt", "exclude"} <= {r.get("confirmed_action", {}).get("action") for r in records}
    for expected in ("6월 14일", "시설팀", "안내 인력이 적음", "작은도서관"):
        assert expected in str(records)
    # Bare digit sequences can also appear in randomly generated source IDs.
    assert all(s not in str(records) for s in (outsider_marker, unrelated_marker, outsider, irrelevant, "미술관"))
    assert two.inputs[-1][-1]["content"][-1]["text"] == query
    row = phone.get(path).json()["turns"][-1]
    nums = row["receipts"][-1]["contextReferences"]
    for n in nums:
        endpoint = f"/turns/{answer}/references/{n}"
        assert pc.get(start+endpoint).is_success
        assert other.get(start+endpoint).status_code == 404
    assert original in {row["refs"][n-1]["source"] for n in nums}
    # Short refinement after a model switch still gets the decisions.
    say(pc, path, first, "그중 안내 부분만 더 짧게 고쳐줘")
    assert "현장 신청 병행" in str(work(one))
    assert "6월 14일" in str(work(one))
    say(pc, path, first, "샌드위치를 만드는 방법을 설명해줘")
    assert not work(one)


def test_long_answer_and_new_attachment_do_not_hide_prior_sources(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    old = _thread(c, SOLAR)
    quote = "갈대숲 생태교실은 수요일에만 개방"
    solar.replies = ["시작 " * 900 + quote + " 뒤" * 900]
    t = say(c, old, "solar", "답변에 담아줘")
    new = upload(c, LUNA, "반영할 추가 조건 6319")
    current = _thread(c, LUNA)
    say(c, current, "luna", "갈대숲 생태교실 참여 방안을 보완해 줘", files=[new])
    assert quote not in str(luna.inputs[-1]) and "6319" in str(luna.inputs[-1])
    # A generic edit with a new attachment no longer retrieves earlier AI text.
    say(c, current, "luna", "지난번 갈대숲 생태교실 답변 원고를 찾아서 함께 보완해 줘", files=[new])
    rows = work(luna)
    draft = next(r for r in rows if r.get("turn") == t and r["role"] == "assistant_draft")
    assert quote in draft["excerpt"] and draft["range"][0] > 0
    assert all(r.get("source") != new for r in rows)
    assert "6319" in str(luna.inputs[-1])
    assert not any(r.get("confirmed_action") for r in rows)
    assert "_address" not in json.dumps(rows)


def test_short_follow_up_keeps_fact_from_weaker_topic_match(browsers, site):
    """A confirmed date may have lower lexical rank than the attached old draft."""
    from tests.galpi.test_personal import change
    c = browsers()
    register(c)
    luna, solar = site.models
    old = upload(c, SOLAR, "도담뜰 여름학교 공지 초안 반별 인원 25명, 담당 도담협회. 7월 6일 검토.")
    solar.replies = ["도담뜰 여름학교 개강 공지. 담당 도담협회, 반별 인원은 25명. 검토 중."]
    say(c, _thread(c, SOLAR), "solar", "도담뜰 여름학교 공지 초안", files=[old])
    confirmed = "도담뜰 여름학교 개강은 7월 20일로 정정해 확정했어."
    luna.replies = [change(confirmed,kind="fact"), "일정을 변경했어."]
    origin = say(c, _thread(c), "luna", confirmed)
    path = _thread(c, SOLAR)
    say(c, path, "solar", "지난번 도담뜰 여름학교 공지 초안에서 담당 도담협회, 반별 인원과 일정을 보강해줘")
    row = c.get(path).json()["turns"][-1]
    assert confirmed in str(references(solar))
    assert any(row["refs"][n-1]["source"].startswith("M")
               for n in row["receipts"][-1]["contextReferences"])
    say(c, path, "luna", "그중 안내만 두 문장으로 줄여줘")
    assert confirmed in str(references(luna))
    assert origin in str(work(luna)) and "25명" in str(work(luna))


def test_previous_reference_connects_an_unnamed_correction(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    solar.replies = ["보리밭 작은축제 운영안. 시작은 오후 3시."]
    one = say(c, _thread(c, SOLAR), "solar", "보리밭 작은축제 운영안을 준비해줘")
    luna.replies = ["정정했어."]
    later = say(c, _thread(c), "luna", "지난번 방안의 시작은 오후 5시로 바꿔 확정했어.")
    assert one in str(work(luna))
    say(c, _thread(c), "luna", "새 대화로 별개 자료. 어학 수업 시간표는 오후 2시.")
    say(c, _thread(c, SOLAR), "solar", "보리밭 작은축제 운영안을 다시 써줘")
    data = str(work(solar))
    assert later in data and "오후 5시" in data and "어학 수업" not in data


def test_new_chat_uses_adopted_draft_and_later_material_in_a_different_chat(browsers, site):
    """The same edition was used in two chats with different names and sections."""
    pc, phone = browsers(), browsers()
    login(phone, register(pc))
    luna, solar = site.models
    name = "notice.txt"
    original = upload(pc, SOLAR, "온AI 이용활성화 방안. 기존 교육 과정은 3회.", name)
    latest = upload(pc, LUNA, "지방정부 순회교육은 예산 변경으로 5회.", name)
    a = _thread(pc, SOLAR)
    b = _thread(phone)
    approved = "신청 접수와 교육 운영을 분리하여 실시"
    solar.replies = ["온AI 이용활성화 방안\n" + "세부 절차 " * 450 + "\n" + approved]
    first = say(pc, a, "solar", "온AI 이용활성화 방안 초안을 작성해줘", files=[original])
    decide(pc, SOLAR, a, first, approved, reason="접수 창구 일원화")
    luna.replies = ["1차 일정 삭제, 접수는 유지"]
    next_id = say(phone, b, "luna", "새 일정표야. 방문 일정은 지우고 온라인 접수는 유지해", files=[latest])
    query = "지난번 온AI 이용활성화 방안에서 지방정부 관련 내용을 보강해줘"
    # Repeating the exact question must not replace provenance with the
    # previous model's paraphrase, even when that is the best textual match.
    luna.replies = ["본문은 이쪽을 봐."]
    say(pc, _thread(pc), "luna", query)
    records = work(luna)
    assert next_id in str(records) and "온라인 접수는 유지" in str(records)
    assert approved in next(r["excerpt"] for r in records if r.get("turn")==first and r["role"]=="assistant_draft")
    files = [r for r in records if "passages" in r]
    assert [r["source"] for r in files] == [latest, original]
    assert "5회" in str(files[0]) and files[0]["latest_available"]
    assert not files[1]["latest_available"] and not any(r["confirmed_applied"] for r in files)
    say(phone, _thread(phone, SOLAR), "solar", query)
    again = work(solar)
    assert {r.get("turn") for r in again} >= {first, next_id}
    assert any(r.get("source")==latest and "5회" in str(r.get("passages")) for r in again)
    assert "온라인 접수는 유지" in str(again) and approved in str(again)
    # Revoking this edition also removes the bridge supplied by its file family.
    assert pc.put(SOLAR+f"/files/{latest}/permission",json={"enabled":False}).is_success
    say(phone, _thread(phone), "luna", query)
    assert "5회" not in str(work(luna))


def test_cached_semantic_batch_requires_matching_owner_text_and_encoder(store, monkeypatch):
    from types import SimpleNamespace
    import numpy as np
    from galpi.backend import materials

    cfg = SimpleNamespace(model="synthetic", dim=2, key="qa-1")
    monkeypatch.setattr(materials, "contract", lambda: cfg)
    monkeypatch.setattr(materials, "embed", lambda texts, role: [
        np.array([1.,0.],dtype=np.float32) for _ in texts])
    records = [dict(id="T1@question:0-3",turn="T1",title="question",body="개강일"),
               dict(id="T1@answer:0-2",turn="T1",title="answer",body="내일")]
    with store.db() as db:
        materials.record_vectors(db, "self", 1, records)
        monkeypatch.setattr(materials, "embed", lambda *_: pytest.fail("foreground indexing"))
        db.commit()
        db.pg.execute("BEGIN READ ONLY")
        def cached(owner="self"):
            return set(materials.record_vectors(db, owner, 1, records, cached_only=True))
        assert cached() == {r["id"] for r in records} and not cached("other")
        records[1]["body"] = "변경"
        assert cached() == {records[0]["id"]}
        cfg.key = "qa-2"
        assert not cached()
        assert db.pg.execute("SHOW transaction_read_only").fetchone() == ("on",)


def test_distinct_decision_spans_in_one_long_draft(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    chat = _thread(c, SOLAR)
    first = "신청 창구는 유지"
    second = "우편 신청 폐지"
    draft = ("바다뜰 체험교실 운영안\n대상은 읍면동 창구\n" + first + "\n" +
             "준비 사항 " * 690 + "\n시범 기간에만 적용\n" + second + "\n" + "참고 " * 310)
    solar.replies = [draft]
    origin = say(c, chat, "solar", "바다뜰 체험교실 운영안 작성")
    keep = decide(c, SOLAR, chat, origin, first, reason="대면 안내 유지")
    omit = decide(c, SOLAR, chat, origin, second, action="exclude", reason="접근성")
    query = "지난번 바다뜰 체험교실 운영안의 접수 부분을 보강해줘"
    say(c, _thread(c), "luna", query)
    data = work(luna)
    assert {keep, omit} <= {r.get("record") for r in data}
    choices = {r["record"]: r["confirmed_action"] for r in data if r.get("record") in (keep, omit)}
    assert "usage" not in choices[keep]
    assert "제외 명시" in choices[omit]["usage"]
    spans = [r for r in data if r.get("role") == "assistant_draft" and r["turn"] == origin]
    excerpts = [s["excerpt"] for s in spans]
    assert any("읍면동 창구" in e and first in e for e in excerpts)
    assert any("시범 기간에만 적용" in e and second in e for e in excerpts)
    for item in spans:
        a,b = item["range"]
        assert draft[a:b] == item["excerpt"]
        if a:
            assert item["read_before"] == f"{origin}@answer:{max(0,a-900)}-{a}"
        if b < len(draft):
            assert item["read_after"] == f"{origin}@answer:{b}-{min(b+900,len(draft))}"
    assert luna.inputs[-1][-1]["content"][-1]["text"] == query


def test_two_independent_corrections_to_same_source(store):
    from galpi.recall import _chosen

    with store.db() as db:
        choices = []
        for i in range(2):
            old, new = f"m{i}", f"n{i}"
            db.execute("INSERT INTO memories(id,owner,source,scope) VALUES(?,?,?,?)",
                       (old, "reader", "original", ""))
            db.execute("""INSERT INTO galpi_decisions(memory,root,action,side,quote,reason,ended,reusable)
                          VALUES(?,?,'adopt','answer','earlier','',3,1)""", (old, old))
            db.execute("""INSERT INTO galpi_decisions(memory,root,previous,action,side,quote,reason,reusable)
                          VALUES(?,?,?,'correct','answer','later','',1)""", (new, old, old))
            choices.append(dict(id=new,source=f"later{i}",decision={"supersedes":old},updated=i))
        items, refs = _chosen(db,"reader",choices,{"original"})
        assert {m["id"] for m in items} == {"n0","n1"} == refs["original"]
        assert _chosen(db,"other",choices,{"original"})[0] == []


def test_unapproved_repeated_answers_are_not_independent_sources(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    question = "숲길학교 자료에서 규모는 미정이야. 한 줄로 요약해."
    for _ in range(3):
        solar.replies = ["숲길학교는 해변 행사 7282를 준비 중입니다."]
        say(c, _thread(c, SOLAR), "solar", question)
    say(c, _thread(c, LUNA), "luna", question)
    assert "7282" not in str(luna.inputs[-1])
    say(c, _thread(c, LUNA), "luna", "숲길학교 규모를 한 줄로 답변해.")
    assert "7282" not in str(luna.inputs[-1])
    say(c, _thread(c, LUNA), "luna", "지난번 숲길학교 답변을 다시 써줘")
    assert "7282" in str(luna.inputs[-1])


def test_chat_scope_keeps_this_lineage_only(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    upload(c, SOLAR, "숲길학교 예산 9274", "not-here.txt")
    solar.replies = ["숲길학교 예산은 9274"]
    say(c, _thread(c, SOLAR), "solar", "숲길학교 예산 9274")
    path = _thread(c, LUNA)
    say(c, path, "luna", "이 대화에서만 숲길학교 예산은 1294로 해.")
    say(c, path, "luna", "이 대화에서만 앞선 예산을 요약해.")
    for packet in luna.inputs:
        assert "1294" in str(packet)
        assert "9274" not in str(packet) and "not-here.txt" not in str(packet)
