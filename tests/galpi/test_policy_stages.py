"""An actual Galpi turn, no remote provider. A completed manuscript is never input to a second author."""
import asyncio
import json

import pytest

from tests.core.test_app import send
from galpi.backend.store import digest
from galpi import writing
from tests.galpi.test_application import action
from tests.galpi.test_onedit import api, isolated
from tests.galpi.test_writing import compose, doc
from tests.galpi.test_writing_lookup import last
from tests.galpi.test_writing_scope import luna
from galpi.writing.profiles import POLICY_CONTENT, POLICY_LAYOUT


@pytest.mark.parametrize("mode", ["manual", "auto"])
def test_policy_guide_pins_content_and_layout_together(mode):
    method = next(m for m in writing.catalog() if m["key"] == "policy-report")
    guide, receipt = writing.builtin(method, mode)
    assert guide.count(POLICY_CONTENT) == 1 and guide.count(POLICY_LAYOUT) == 1
    assert guide.index(POLICY_CONTENT) < guide.index(POLICY_LAYOUT)
    assert "근거를 요청하면" in guide and "방향을 바꾸면" in guide
    assert "번호·기호·항목 수와 인용 방식" in guide
    assert "지정하지 않은 부분에만" in method["principles"]
    assert "### 장 제목" in guide and "표는 GFM으로" in guide
    assert receipt["sha256"] == receipt["deliveredSha256"] == digest(guide.encode())
    assert receipt["styleSha256"] == digest(method["principles"].encode())
    assert receipt["singlePass"] and "formatSha256" not in receipt


def selected(key="policy-report"):
    method = next(x for x in writing.catalog() if x["key"] == key)
    return compose(key=key, sha256=method["sha256"])


def assert_edit_basis(items):
    for rule in ("그대로 복원할 때는 지정 시점", "최신 정정을 우선", "제안·결정·수행·확인", "공동·단독"):
        assert str(items).count(rule) == 1


@pytest.mark.parametrize("mode", ["manual", "document", "target", "revision"])
def test_author_sees_latest_correction_and_requested_scope(luna, mode):
    correction = "현장팀도 기록팀과 함께 심사해. 문자 안내는 승인하되 자동 배차는 제외해."
    luna.model.replies = ["기록팀이 심사한다.", "알겠습니다."]
    original = send(luna, luna.chat, "접수 절차를 써 줘.")
    send(luna, luna.chat, correction)
    final = "## 접수 절차\n\n### 심사\n\n○ **(방법)** 현장팀과 기록팀의 공동 심사 후 문자 안내"
    whole = mode in ("manual", "document")
    lookup = mode in ("document", "revision")
    luna.model.replies = [final]
    options = {"onedit": selected()}
    if lookup:
        options = {"writing_mode": "auto"}
        luna.model.replies.insert(0, action("writing_method", "report", method="policy-report", scope=mode))
    if mode == "target":
        options["target"] = original
    question = "보완한 내용으로 기획보고서를 써 줘." if whole else "심사 방식만 고쳐 줘."
    start = len(luna.model.inputs)
    send(luna, luna.chat, question, **options)
    requests = luna.model.inputs[start:]
    assert len(requests) == 1 + lookup
    assert correction in str(requests[-1])
    assert_edit_basis(requests[-1])
    assert last(luna)["answer"] == final


def events(client, text="신규 사업을 검토해 줘.", **data):
    resp = client.post(client.chat+"/send", json={
        "text": text, "parent": client.get(client.chat).json()["head"], "approve": True, **data})
    resp.raise_for_status()
    return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("answer", [
    "## 검토\n\n### 대안\n\n○ 사고 조사팀의 A 검토 및 12월까지 B 보류 [S1]\n\n○ 예산 미정 [S1]",
    "여러분께\n\nA는 검토 중입니다. B는 12월까지 보류합니다.\n\n조사팀 드림",
    "| 안 | 상태 |\n| --- | --- |\n| A | 검토 |\n| B | 12월까지 보류 |",
    "A 검토, B 보류",
])
def test_only_authored_text_streams_persists_and_continues(api, automatic, answer):
    source = doc(api, "review.txt", "A 검토 중. B 12월까지 보류.\n예산 미정.")
    replacement = "확인했습니다."
    api.model.replies = [answer, replacement]
    options = {"onedit": selected()}
    if automatic:
        options = {"writing_mode": "auto"}
        api.model.replies.insert(0, action("writing_method", "m", method="policy-report"))
    observed = events(api, "첨부 내용으로 작성해 줘", files=[source], **options)
    turn = last(api)
    assert turn["status"] == "completed" and len(turn["refs"]) >= 2
    assert "".join(e["value"] for e in observed if e["type"] == "delta") == turn["answer"] == answer
    assert len(api.model.inputs) == 1 + automatic
    request = json.dumps(api.model.inputs[-1], ensure_ascii=False)
    assert "A 검토 중" in request and "### 장 제목" in request
    assert not any(r.get("operation") == "policy_format" for r in turn["receipts"])
    assert turn["receipts"][-1]["writingSkill"]["singlePass"]
    assert api.model.replies == [replacement]
    with api.app.state.store.db() as db:
        rows = db.execute("select kind,body from items where turn=? order by seq", (turn["id"],)).fetchall()
    assert not any(k == "writing_draft" for k, _ in rows)
    assert any(k == "output" and answer in str(json.loads(v)).replace("\\n", "\n") for k, v in rows)
    api.model.replies = ["다음 답변"]
    send(api, api.chat, "이 문안을 줄여 줘")
    history = json.dumps(api.model.inputs[-1], ensure_ascii=False)
    assert json.dumps(answer, ensure_ascii=False)[1:-1] in history and replacement not in history


def test_one_pass_for_a_pinned_revision_and_other_skills(api):
    old=send(api,api.chat,"초안")
    send(api,api.chat,"이 문장만 수정",target=old,onedit=selected())
    assert len(api.model.inputs)==2 and POLICY_CONTENT in str(api.model.inputs[-1])
    for name in ("press-release","speaking-notes","event-plan"):
        send(api,api.chat,"자료를 참고해 작성",onedit=selected(name))
    assert len(api.model.inputs)==5


@pytest.mark.parametrize("scope", ["revision","multiple"])
def test_partial_or_multiple_never_get_a_formatter(luna,scope):
    luna.model.replies=[action("writing_method","call1",method="policy-report",scope=scope),"수정 결과"]
    send(luna,luna.chat,"선택 범위 수정",writing_mode="auto")
    assert len(luna.model.inputs)==2 and last(luna)["answer"]=="수정 결과"
    assert not last(luna)["receipts"][-1]["writingSkill"].get("formatSha256")


@pytest.mark.parametrize("mode", ["failed", "cancelled"])
def test_interrupted_authoring_never_completes(api, mode):
    async def interrupted(items, tools, final, cap):
        yield "delta", "일부 문안"
        if mode == "failed":
            raise RuntimeError("do not log the provider body")
        raise asyncio.CancelledError

    api.model.stream = interrupted
    observed = events(api, onedit=selected())
    assert last(api)["status"] != "completed"
    assert "do not log" not in str(observed)
    assert not any(r.get("writingSkill") for r in last(api)["receipts"])


def test_report_convention_follows_only_the_source_turn(luna):
    from galpi.writing.profiles import POLICY_FOLLOWUP

    luna.model.replies = ["## 원안\n\n○ 대면 접수", "## 보완안", "별개 답변", "지정 문단"]
    source = send(luna, luna.chat, "보고서 작성", onedit=selected())
    send(luna, luna.chat, "대책을 보강해 줘", writing_mode="auto")
    follow = luna.model.inputs[-1]
    assert POLICY_FOLLOWUP in str(follow[0])
    assert POLICY_FOLLOWUP not in str(follow[-1])
    assert follow[-1]["content"][-1]["text"] == "대책을 보강해 줘"
    assert POLICY_CONTENT not in str(follow)
    send(luna, luna.chat, "다른 업무", writing_mode="auto")
    assert POLICY_FOLLOWUP not in str(luna.model.inputs[-1])
    send(luna, luna.chat, "원래 보고서에서 첫 항목만", target=source, writing_mode="auto")
    assert POLICY_FOLLOWUP in str(luna.model.inputs[-1][0])
    assert len(luna.model.inputs) == 4


def test_full_rework_then_local_corrections_keep_only_the_presentation(luna):
    from galpi.onedit.context import REPORT_STYLE
    from galpi.writing.profiles import POLICY_FOLLOWUP, POLICY_LAYOUT

    requests = []
    stream = luna.model.stream

    async def record(items, tools, final, cap):
        # The engine appends subsequent tool results to the same input list.
        requests.append(json.dumps([items, tools], ensure_ascii=False))
        async for event in stream(items, tools, final, cap):
            yield event

    luna.model.stream = record
    first = "## 운영 계획\n\n### 일정\n\n□ **개방**\n\n○ **(시작)** 10일"
    full = first + "\n\n  - **(안내)** 전주에 공지"
    luna.model.replies = [first,
                          action("writing_method", "f", method="policy-report", scope="document"),
                          full,
                          full.replace("10일", "12일"), full.replace("10일", "15일"), "다른 질문의 답"]
    send(luna, luna.chat, "기획보고서 작성", onedit=selected())
    send(luna, luna.chat, "보고서 전체를 보강해 줘", writing_mode="auto")
    assert POLICY_FOLLOWUP in str(luna.model.inputs[1][0])
    for request in requests[1:]:
        assert_edit_basis(request)
    assert POLICY_LAYOUT in json.loads(luna.model.inputs[-1][-1]["output"])["guidance"]
    assert last(luna)["answer"] == full
    for day in (12, 15):
        send(luna, luna.chat, f"날짜만 {day}일로 바꾸고 전문을 돌려줘", writing_mode="auto")
        turn = last(luna)
        assert turn["answer"] == full.replace("10일", f"{day}일")
        assert POLICY_FOLLOWUP in str(luna.model.inputs[-1][-3])
        assert_edit_basis(requests[-1])
        assert all("writingSkill" not in r for r in turn["receipts"])
        assert turn["receipts"][-1]["presentation"] == REPORT_STYLE
    send(luna, luna.chat, "다른 질문", writing_mode="auto")
    assert "presentation" not in last(luna)["receipts"][-1]
    assert len(luna.model.inputs) == 6


@pytest.mark.parametrize("answer", ["## 다른 제목\n\n### 가\n\n○ 나", "○ 수정한 문단", "## 원안\n\n### 가"])
def test_never_carry_report_to_other_outputs(luna, answer):
    luna.model.replies = ["## 원안\n\n### 개요\n\n○ 문단", answer]
    send(luna, luna.chat, "기획보고서", onedit=selected())
    send(luna, luna.chat, "후속 질문", writing_mode="auto")
    assert "presentation" not in last(luna)["receipts"][-1]


def test_renamed_report_keeps_presentation_across_further_edits(luna):
    from galpi.onedit.context import REPORT_STYLE
    from galpi.writing.profiles import SHORTEN

    first = "## 운영안\n\n### 운영 시간\n\n○ 오전 여덟 시 개방"
    renamed = first.replace("운영안", "시설 운영안")
    luna.model.replies = [first, renamed, renamed.replace("여덟 시", "8시")]
    send(luna, luna.chat, "기획보고서", onedit=selected())
    for prompt in ("제목만 시설 운영안으로", "시간만 짧게 고쳐줘"):
        send(luna, luna.chat, prompt, writing_mode="auto")
        assert SHORTEN in str(luna.model.inputs[-1])
        receipts = last(luna)["receipts"]
        assert receipts[-1]["presentation"] == REPORT_STYLE
        assert all("writingSkill" not in r for r in receipts)


def test_old_report_gets_edit_guidance_without_creating_method_proof(luna):
    from galpi.writing.profiles import POLICY_FOLLOWUP, SHORTEN

    prior = "## 신청 안내\n\n### 접수\n\n○ 오전 중 방문 접수"
    luna.model.replies = [prior, prior.replace("오전 중", "오전"), "짧은 답", "다른 답"]
    send(luna, luna.chat, "안내문 작성", writing_mode="auto")
    send(luna, luna.chat, "줄여줘", writing_mode="auto")
    assert SHORTEN in str(luna.model.inputs[-1])
    assert POLICY_FOLLOWUP not in str(luna.model.inputs[-1])
    assert not any(r.keys() & {"writingSkill", "presentation", "reportMethodSha256"}
                   for r in last(luna)["receipts"])
    send(luna, luna.chat, "일반 질문", writing_mode="auto")
    send(luna, luna.chat, "후속 질문", writing_mode="auto")
    assert SHORTEN not in str(luna.model.inputs[-1])
