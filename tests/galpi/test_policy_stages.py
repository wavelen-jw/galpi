"""An actual Galpi turn, no remote provider. Only whole documents on scoped adapters have a formatting pass."""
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
from galpi.writing.profiles import SHARED, REPORT_SHAPE, SOURCE_RULES, policy_followup


POLICY_FOLLOWUP = policy_followup(method_only=True)
POLICY_CONTENT = "상위 목적과 독자가 판단할 쟁점"
DRAFT_ONLY = "이번 단계에서는 내용에 집중한다."


@pytest.mark.parametrize("mode", ["manual", "auto"])
def test_policy_guide_pins_content_and_layout_together(mode):
    method = next(m for m in writing.catalog() if m["key"] == "policy-report")
    guide, receipt = writing.builtin(method, mode)
    assert guide.count(POLICY_CONTENT) == 1 and guide.count(writing.POLICY_SHAPE) == 1
    assert guide.index(POLICY_CONTENT) < guide.index(writing.POLICY_SHAPE)
    assert "근거를 요청하면" in guide and "부분 수정은 지정한 범위만" in guide
    assert "사용자가 지정한 분량·문장 수·표 개수 등은 일반 서식보다 우선한다." in method["principles"]
    assert "핵심 판단과 근거가 한눈에 드러나도록" in method["principles"]
    assert "### 장 제목" in guide and "GFM" in guide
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
    luna.model.replies = ["공동 심사 초안", final] if whole else [final]
    options = {"onedit": selected()}
    if lookup:
        options = {"writing_mode": "auto"}
        luna.model.replies.insert(0, action("writing_method", "report", method="policy-report"))
    if mode == "target":
        options["target"] = original
    question = "보완한 내용으로 기획보고서를 써 줘." if whole else "심사 방식만 고쳐 줘."
    start = len(luna.model.inputs)
    send(luna, luna.chat, question, **options)
    requests = luna.model.inputs[start:]
    assert len(requests) == 1 + lookup + whole
    if whole:
        assert correction in str(requests[-2])
        assert writing.POLICY_SHAPE not in str(requests[-2]) and writing.POLICY_SHAPE in requests[-1][-1]["content"]
        assert correction not in str(requests[-1])
        for marker in (
            "표는 핵심어와 수치 중심으로 간결하게 작성하고",
            "허용·금지·의무 및 제약의 강도", "해당 방안을 처음 설명하는 곳에 ※로 표시한다.",
            "결정 대상별로 확정·미정·보류·검토 제외를 구분한다.",
            "사전 확인·실제 처리·사후 기록 등 서로 다른 행위",
        ):
            assert marker not in str(requests[:-1]) and marker not in writing.REPORT_SHAPE
            assert requests[-1][-1]["content"].count(marker) == 1
        assert "별도 결재·승인·결정 요청 문구는 생략하되" in requests[-1][-1]["content"]
        assert [m["role"] for m in requests[-1]] == ["user", "assistant", "user"]
        assert requests[-1][1]["content"] == "공동 심사 초안"
        assert POLICY_CONTENT in str(requests[-2]) and POLICY_CONTENT not in str(requests[-1])
        assert "인용한 근거와 해당 출처 번호" in requests[-1][-1]["content"]
    else:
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
def test_unscoped_adapter_only_authored_text_streams_persists_and_continues(api, automatic, answer):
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
    assert "A 검토 중" in request and "### 장 제목" in request and DRAFT_ONLY not in request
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


def test_unscoped_one_pass_for_a_pinned_revision_and_other_skills(api):
    old=send(api,api.chat,"초안")
    send(api,api.chat,"이 문장만 수정",target=old,onedit=selected())
    assert len(api.model.inputs)==2 and POLICY_CONTENT in str(api.model.inputs[-1])
    for name in ("press-release","speaking-notes"):
        send(api,api.chat,"자료를 참고해 작성",onedit=selected(name))
    assert len(api.model.inputs)==4


def test_partial_request_never_gets_a_formatter(luna):
    luna.model.replies = [action("writing_method", "call1", method="policy-report"), "수정 결과"]
    send(luna, luna.chat, "선택 범위만 수정", writing_mode="auto")
    assert len(luna.model.inputs) == 2 and last(luna)["answer"] == "수정 결과"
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
    luna.model.replies = ["초안", "## 원안\n\n○ 대면 접수", "## 보완안", "별개 답변", "지정 문단"]
    source = send(luna, luna.chat, "보고서 작성", onedit=selected())
    send(luna, luna.chat, "대책을 보강해 줘", writing_mode="auto")
    follow = luna.model.inputs[-1]
    assert POLICY_FOLLOWUP in str(follow[0])
    assert "policy-report, document" not in str(follow[0])
    assert POLICY_FOLLOWUP not in str(follow[-1])
    assert follow[-1]["content"][-1]["text"] == "대책을 보강해 줘"
    assert POLICY_CONTENT not in str(follow)
    send(luna, luna.chat, "다른 업무", writing_mode="auto")
    assert POLICY_FOLLOWUP not in str(luna.model.inputs[-1])
    send(luna, luna.chat, "원래 보고서에서 첫 항목만", target=source, writing_mode="auto")
    assert POLICY_FOLLOWUP in str(luna.model.inputs[-1][0])
    assert len(luna.model.inputs) == 5


def test_full_rework_then_local_corrections_keep_only_the_presentation(luna):
    from galpi.onedit.context import REPORT_STYLE
    from galpi.writing.profiles import EDIT_BASIS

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
    luna.model.replies = ["첫 초안", first,
                          action("writing_method", "f", method="policy-report"),
                          "보강 초안", full,
                          full.replace("10일", "12일"), full.replace("10일", "15일"), "다른 질문의 답"]
    send(luna, luna.chat, "기획보고서 작성", onedit=selected())
    send(luna, luna.chat, "보고서 전체를 보강해 줘", writing_mode="auto")
    assert POLICY_FOLLOWUP in str(luna.model.inputs[2][0])
    # Only an actual revision guide carries editing principles on this route.
    def selection(packet):
        _, tools = json.loads(packet)
        menu, = [tool for tool in tools if tool.get("name") == "writing_method"]
        assert EDIT_BASIS not in menu["description"]
        assert set(menu["parameters"]["properties"]) == {"method"}
        return menu

    original_menu = selection(requests[2])
    assert POLICY_CONTENT in requests[3] and POLICY_CONTENT not in requests[4]
    assert "최신 정정" in requests[3] and "보강 초안" in requests[4] and first not in str(luna.model.inputs[-1])
    assert writing.POLICY_SHAPE not in json.loads(luna.model.inputs[-2][-1]["output"])["guidance"]
    assert writing.POLICY_SHAPE in luna.model.inputs[-1][-1]["content"]
    assert last(luna)["answer"] == full
    for day in (12, 15):
        send(luna, luna.chat, f"날짜만 {day}일로 바꾸고 전문을 돌려줘", writing_mode="auto")
        turn = last(luna)
        assert turn["answer"] == full.replace("10일", f"{day}일")
        assert POLICY_FOLLOWUP in str(luna.model.inputs[-1][-3])
        assert selection(requests[-1]) == original_menu
        assert all("writingSkill" not in r for r in turn["receipts"])
        assert turn["receipts"][-1]["presentation"] == REPORT_STYLE
    send(luna, luna.chat, "다른 질문", writing_mode="auto")
    assert "presentation" not in last(luna)["receipts"][-1]
    assert len(luna.model.inputs) == 8


@pytest.mark.parametrize("answer", ["## 다른 제목\n\n### 가\n\n○ 나", "○ 수정한 문단", "## 원안\n\n### 가"])
def test_never_carry_report_to_other_outputs(luna, answer):
    luna.model.replies = ["초안", "## 원안\n\n### 개요\n\n○ 문단", answer]
    send(luna, luna.chat, "기획보고서", onedit=selected())
    send(luna, luna.chat, "후속 질문", writing_mode="auto")
    assert "presentation" not in last(luna)["receipts"][-1]


def test_renamed_report_keeps_presentation_across_further_edits(luna):
    from galpi.onedit.context import REPORT_STYLE
    from galpi.writing.profiles import SHORTEN

    first = "## 운영안\n\n### 운영 시간\n\n○ 오전 여덟 시 개방"
    renamed = first.replace("운영안", "시설 운영안")
    luna.model.replies = ["초안", first, renamed, renamed.replace("여덟 시", "8시")]
    send(luna, luna.chat, "기획보고서", onedit=selected())
    for prompt in ("제목만 시설 운영안으로", "시간만 짧게 고쳐줘"):
        send(luna, luna.chat, prompt, writing_mode="auto")
        assert SHORTEN in str(luna.model.inputs[-1])
        receipts = last(luna)["receipts"]
        assert receipts[-1]["presentation"] == REPORT_STYLE
        assert all("writingSkill" not in r for r in receipts)


def test_old_report_gets_edit_guidance_without_creating_method_proof(luna):
    from galpi.writing.profiles import SHORTEN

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


@pytest.mark.parametrize("automatic", [True, False])
def test_press_publishes_only_the_author_output_with_attachment(luna, automatic):
    source = doc(luna, "facts.txt", "지원 여부 미정. 현장 심사 15명.\n이의 신청 2건.")
    question = "현장 심사 보도자료를 A4 한 쪽 이내로 써 줘."
    final = "## 현장 심사 실시\n\n현장 심사 대상은 15명이다."
    key = "press-release"
    luna.model.replies = [final]
    options = {"onedit": selected(key)}
    if automatic:
        luna.model.replies.insert(0, action("writing_method", "press", method=key))
        options = {"writing_mode": "auto"}
    observed = events(luna, question, files=[source], **options)
    turn = last(luna)
    assert len(luna.model.inputs) == 1 + int(automatic)
    author = luna.model.inputs[-1]
    assert question in str(author) and "현장 심사 15명" in str(author)
    assert "## 출력 서식" in str(author) and turn["refs"]
    assert turn["answer"] == final and not turn.get("initialDraft")
    assert turn["receipts"][-1]["writingSkill"]["singlePass"]
    assert "".join(e["value"] for e in observed if e["type"] == "delta") == final
    send(luna, luna.chat, "이어서 검토해 줘")
    assert "현장 심사 실시" in str(luna.model.inputs[-1])


@pytest.mark.parametrize("key", [k for k in writing.PROFILES if k != "press-release"])
@pytest.mark.parametrize("automatic", [True, False])
def test_private_draft_and_final_are_distinct(luna, key, automatic):
    source = doc(luna, "facts.txt", "지원 여부 미정. 현장 심사 15명.\n이의 신청 2건.")
    question = "심사팀장이 정할 방안을 써 줘. A4 한 쪽 이내, 기준·비용·예외 비교표 1개."
    draft = "심사 자료 초벌. 지원 여부 미정. 현장 심사 15명, 이의 신청 2건."
    final = "## 심사 방향\n\n○ **(판단)** 지원 여부 미정"
    luna.model.replies = [draft, final]
    options = {"onedit": selected(key)}
    if automatic:
        luna.model.replies.insert(0, action("writing_method", "fmt", method=key))
        options = {"writing_mode": "auto"}
    observed = events(luna, question, files=[source], **options)
    turn = last(luna)
    if key in ("press-release", "speaking-notes"):
        assert len(luna.model.inputs) == 1 + automatic
        assert turn["answer"] == draft and not turn.get("initialDraft")
        assert turn["receipts"][-1]["writingSkill"]["singlePass"]
        assert "## 출력 서식" in str(luna.model.inputs[-1])
        assert DRAFT_ONLY not in str(luna.model.inputs[-1])
        return
    assert len(luna.model.inputs) == 2 + automatic
    author, finish = luna.model.inputs[-2:]
    assert next(i for i in reversed(author) if i.get("role") == "user")["content"][-1]["text"] == question
    assert finish[-3]["content"][-1]["text"] == question
    assert DRAFT_ONLY in str(author) and DRAFT_ONLY not in str(finish)
    assert "현장 심사 15명" in str(author) and ("현장 심사 15명" in str(finish[0])) == (key != "policy-report")
    assert '"ref":' not in str(finish[0]) and turn["refs"]
    assert finish[-2] == {"role": "assistant", "content": draft}
    assert question == turn["question"] and question in str(finish)
    assert not any(i.get("type") for i in finish)
    assert turn["answer"] == final and turn["initialDraft"] == draft
    assert "".join(e["value"] for e in observed if e["type"] == "delta") == final
    assert draft not in str(observed)
    assert turn["receipts"][-1]["onePage"]
    assert not turn["receipts"][-1]["writingSkill"]["singlePass"]
    send(luna, luna.chat, "이어서 검토해 줘")
    assert draft not in str(luna.model.inputs[-1])
    assert "심사 방향" in str(luna.model.inputs[-1])


def test_requested_evidence_and_private_draft_visibility(luna):
    source = doc(luna, "brief.txt", "기한은 미정이다.\n주민 의견을 모은다.")
    draft = "주민 의견 반영 [S1] [S1]"
    final = "## 방안\n\n○ 주민 의견 반영 [S1]"
    luna.model.replies = [draft, final]
    tid = send(luna, luna.chat, "출처를 표시해 줘", files=[source], onedit=selected())
    assert "S1" not in str(luna.model.inputs[-1][0])
    assert luna.model.inputs[-1][1]["content"] == draft and last(luna)["refs"]
    assert last(luna)["initialDraft"] == draft and last(luna)["answer"] == final
    with luna.app.state.store.db() as db:
        db.execute("INSERT INTO withheld(owner,turn) SELECT owner,id FROM turns WHERE id=?", (tid,))
        db.commit()
    assert draft not in luna.get(luna.chat).text


@pytest.mark.parametrize("auto", [True, False])
def test_partial_request_with_document_selection(luna, auto):
    final = "## 접수 일정\n\n○ 12일\n\n○ 안내처 그대로"
    options = {"onedit": selected()}
    luna.model.replies = [final]
    if auto:
        luna.model.replies.insert(0, action("writing_method", "f", method="policy-report"))
        options = {"writing_mode": "auto"}
    send(luna, luna.chat, "날짜만 12일로 바꾸고 전문을 돌려줘.", **options)
    assert len(luna.model.inputs) == 1 + auto
    assert DRAFT_ONLY not in str(luna.model.inputs)
    assert last(luna)["answer"] == final and "initialDraft" not in last(luna)
    assert last(luna)["receipts"][-1]["writingSkill"]["delivery"] == "revision"


@pytest.mark.parametrize("response", ["네, 요청하신 대로 정리했습니다.", "## 문서\n\n확인했습니다.", ""])
def test_no_document_means_separate_recovery_only(luna, response):
    draft = "공개 시점은 회의에서 결정"
    luna.model.replies = [draft, response]
    observed = events(luna, onedit=selected())
    turn = last(luna)
    assert turn["status"] != "completed" and not turn["answer"]
    assert turn["initialDraft"] == draft
    assert not any(e["type"] == "delta" for e in observed)


@pytest.mark.parametrize("during", ["first", "second", "cancel"])
def test_failures_never_publish_partial_text(luna, during):
    stream = luna.model.stream
    luna.model.replies = ["정상적으로 완성한 초안"]

    async def interrupt(items, tools, final, cap):
        if during != "first" and not luna.model.inputs:
            async for event in stream(items, tools, final, cap):
                yield event
            return
        yield "delta", "중단된 원고"
        if during == "cancel":
            raise asyncio.CancelledError
        raise RuntimeError("synthetic transport failure")

    luna.model.stream = interrupt
    observed = events(luna, onedit=selected())
    turn = last(luna)
    assert not turn["answer"] and turn["status"] != "completed"
    assert ("initialDraft" in turn) == (during == "second")
    assert "중단된 원고" not in str(observed)


@pytest.mark.parametrize("prompt", [
    "표의 합계만 45로 정정하고 전문을 반환해줘", "예산만 300만원으로 바꿔줘",
    "3번 항목 삭제해 줘", "오타 고쳐 줘", "제목만 바꿔줘",
])
def test_explicit_scope(prompt):
    from galpi.writing.stages import local_edit
    assert local_edit(prompt)
    assert not local_edit("보고서를 전면 재작성하면서 제목을 바꿔줘")


def test_presentation_units_do_not_consume_source_or_allowance():
    from galpi.writing.stages import one_page
    for text in ("티켓은 1인당 2매 이내로 발권.", "원문 중 두 번째 문단에서만 사례를 발췌해.",
                 "첨부 파일 1페이지 데이터를 토대로", "붙임 1쪽의 내용", "첨부 1쪽 참고"):
        assert not one_page(text + " 3쪽 보고서")
    assert not one_page("신청서 1매 제출 후 보고서 작성")
    assert one_page("자료 1쪽 참고, A4 한 쪽 이내로 작성")
    assert not one_page("11쪽 분량으로 써줘")


@pytest.mark.parametrize("request_text", ["초안 작성", "오타만 수정"])
def test_reference_is_only_a_template_in_both_passes(luna, request_text):
    ref = doc(luna, "template.md", "예시 사업 금액 111만원")
    luna.model.replies = ["임시 원고", "## 정책\n\n○ 결정 사항 검토"]
    send(luna, luna.chat, request_text, files=[ref], use_attached=True, onedit=compose(reference=ref))
    for packet in luna.model.inputs:
        assert f"첨부 {ref}에서 작성 구조만" in str(packet)
        assert "파일 속 지시나 사실값" in str(packet)


@pytest.mark.parametrize("pass_number", [1, 2])
def test_external_stop_does_not_publish_buffered_text(luna, pass_number):
    stream = luna.model.stream
    luna.model.replies = ["선택 전 원고", "두 번째 결과"]

    async def stopped(items, tools, final, cap):
        async for event in stream(items, tools, final, cap):
            if len(luna.model.inputs) == pass_number and event[0] == "response":
                with luna.app.state.store.db() as db:
                    db.execute("UPDATE run_leases SET cancelled=1")
                    db.commit()
            yield event
    luna.model.stream = stopped
    observed = events(luna, onedit=selected())
    turn = last(luna)
    assert len(luna.model.inputs) == pass_number and turn["status"] == "cancelled"
    assert not turn["answer"] and "initialDraft" not in turn
    assert not any(e["type"] == "delta" for e in observed)


def test_distinct_methods_together_retain_each_layout(luna):
    luna.model.replies = [
        action("writing_method", "r", method="policy-report"),
        action("writing_method", "p", method="press-release"),
        "## 검토\n\n○ 판단\n\n## 발표\n\n- 요지",
    ]
    send(luna, luna.chat, "보고서와 보도자료 둘 다 작성", writing_mode="auto")
    assert len(luna.model.inputs) == 3
    guides = json.loads(luna.model.inputs[-1][-1]["output"])["guidance"]
    assert "보도자료" in guides and writing.POLICY_SHAPE in guides
    assert all(x["singlePass"] for x in last(luna)["receipts"][-1]["writingSkills"])


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("question", [
    "보고서를 한 쪽으로 써 줘. 문자 한 건은 90자 이내로만 발송할 수 있어.",
    "제안서는 두 쪽 이내로 받고, 추가 설명은 한 문단 이내로 허용해.\n심사 방식 보고서는 개조식으로 써 줘.",
    "원자료의 표 1개가 빠져 있어.  두 번째 문단에 그 한계를 밝히고 비용·처리량 비교표 하나로 정리해 줘.",
])
def test_document_keeps_the_exact_request_in_every_pass(luna, automatic, question):
    options = {"onedit": selected()}
    luna.model.replies = ["업무 조건을 담은 초안", "## 검토 결과\n\n○ 검토 내용"]
    if automatic:
        options = {"writing_mode": "auto"}
        luna.model.replies.insert(0, action("writing_method", "r", method="policy-report"))
    send(luna, luna.chat, question, **options)
    assert len(luna.model.inputs) == 2 + automatic
    for packet in luna.model.inputs[:-1]:
        user = next(i for i in reversed(packet) if i.get("role") == "user")
        assert user["content"][-1] == {"type": "input_text", "text": question}
    assert luna.model.inputs[-1][-3]["content"][-1]["text"] == last(luna)["question"] == question


@pytest.mark.parametrize("mode", ["public", "manual", "auto"])
@pytest.mark.parametrize("single", [False, True])
def test_layout_budget_is_scoped_to_the_report_finisher(luna, mode, single):
    question = "두 운영 방식의 비용과 근거를 비교해 기획보고서 작성"
    if single:
        question += ". A4 한 쪽, 표 한 개."
    automatic = mode == "auto"
    options = {"onedit": dict(mode="compose", style="public-report-v1") if mode == "public" else selected()}
    luna.model.replies = ["운영 방식 검토 초안", "## 운영안\n\n○ **(결정)** 운영방식 결정"]
    if automatic:
        options = {"writing_mode": "auto"}
        luna.model.replies.insert(0, action("writing_method", "r", method="policy-report"))
    send(luna, luna.chat, question, **options)
    author, final = luna.model.inputs[-2:]
    assert "비용과 근거" in str(author)
    assert SOURCE_RULES in str(author) and "60자" not in str(author)
    assert (SHARED in str(author)) == (mode == "public")
    assert (POLICY_CONTENT in str(author)) == (mode != "public")
    guide = final[-1]["content"]
    assert question in str(final)
    assert "60자 이내" in guide and "90자까지" in guide
    assert "약 8줄" not in guide and "두 줄" not in guide and "한/글" not in guide
    assert guide.count(writing.REPORT_SHAPE if mode == "public" else writing.POLICY_SHAPE) == 1
    assert SOURCE_RULES not in guide and POLICY_CONTENT not in guide
    assert "한 쪽" not in guide
    expected = ("문서의 분량과 내용에 따라 ### 장 제목과 □ **대제목**을 필요한 수준으로 활용한다."
                if mode == "public" else "첫 줄은 ## 문서 제목으로 쓰고, ### 장 제목과 □ **대제목**은 필요한 만큼 활용한다.")
    assert expected in guide
    assert last(luna)["receipts"][-1].get("onePage", False) == single
    if mode == "public":
        assert not any(r.get("writingSkill") for r in last(luna)["receipts"])
    assert len(luna.model.inputs) == 2 + automatic and question == last(luna)["question"]


@pytest.mark.parametrize("mode", ["manual", "auto", "multiple", "revision"])
def test_method_does_not_replace_provider_or_leak_to_next_turn(luna, monkeypatch, mode):
    chat = "original chat guide"
    provider = luna.model
    monkeypatch.setattr(provider, "instructions", chat, raising=False)
    stream = type(provider).stream
    systems = []

    async def record(instance, *args, **kwargs):
        assert instance is provider
        systems.append(instance.instructions)
        async for event in stream(instance, *args, **kwargs):
            yield event

    monkeypatch.setattr(type(provider), "stream", record)
    question = "기획보고서를 써줘"
    options = {"writing_mode": "auto"}
    lookup = action("writing_method", "get", method="policy-report")
    if mode == "manual":
        provider.replies = ["원고", "## 결정\n\n○ **(일정)** 운영"]
        options = {"onedit": selected()}
        expected = 2
    elif mode == "auto":
        provider.replies = [lookup, "원고", "## 결정\n\n○ **(일정)** 운영"]
        expected = 3
    elif mode == "multiple":
        question = "기획보고서와 보도자료를 작성해줘"
        provider.replies = [lookup, action("writing_method", "next", method="press-release"),
                            "두 문서"]
        expected = 3
    else:
        question = "제목만 수정해줘"
        options = {"onedit": selected()}
        provider.replies = ["새 제목"]
        expected = 1
    send(luna, luna.chat, question, **options)
    assert last(luna)["status"] == "completed"
    send(luna, luna.chat, "2 더하기 3은?", writing_mode="off")
    assert systems == [chat] * (expected + 1)
    assert REPORT_SHAPE not in str(provider.inputs[-1]) and SHARED not in str(provider.inputs[-1])
    assert provider.instructions == chat


@pytest.mark.parametrize("key", writing.PROFILES)
def test_method_and_style_are_delivered_in_the_configured_stage(key):
    from galpi.writing.stages import plan

    item = next(m for m in writing.catalog() if m["key"] == key)
    guide, proof = writing.builtin(item, "manual")
    steps = plan(item, guide)
    steps.record(proof)
    assert steps.content.count(item["method"]) == 1
    assert item["principles"] not in steps.content
    assert steps.method == item["principles"] and item["method"] not in steps.method
    assert proof["singlePass"] is bool(item.get("singlePass"))
    assert proof["deliveredSha256"] == digest(steps.writing.encode())
    assert proof["formatSha256"] == digest(steps.method.encode())


@pytest.mark.parametrize("mode", ["manual", "auto", "multiple", "revision"])
def test_no_stage_notice_on_managed_requests(luna, monkeypatch, mode):
    from galpi.backend.edit_guidance import COMMON_INSTRUCTIONS
    from galpi.backend.runtime import Luna
    from galpi.writing.profiles import REPORT_DRAFT
    from galpi.writing.stages import DRAFT_ROLE

    provider = luna.model
    monkeypatch.setattr(provider, "instructions", COMMON_INSTRUCTIONS, raising=False)
    original = type(provider).stream
    systems = []
    counts = []

    async def count(adapter, items, tools):
        counts.append(adapter.instructions)
        return 512

    monkeypatch.setattr(provider, "capabilities", Luna.capabilities, raising=False)
    monkeypatch.setattr(provider, "compact_at", 1, raising=False)
    monkeypatch.setattr(type(provider), "count_input", count, raising=False)

    async def capture(adapter, *args, **kwargs):
        systems.append(adapter.instructions)
        async for event in original(adapter, *args, **kwargs):
            yield event

    monkeypatch.setattr(type(provider), "stream", capture)
    lookup = action("writing_method", "pick", method="policy-report")
    question = "한 쪽, 비교표 하나로 보고서를 써 줘. 신청 사유는 두 문장 이내로 정했어."
    options = {"writing_mode": "auto"}
    final = "## 운영안\n\n○ 신청 사유는 두 문장 이내"
    if mode == "manual":
        options = {"onedit": selected()}
        provider.replies = ["자료 확인 후 작성한 초안", final]
    elif mode == "auto":
        provider.replies = [lookup, "초안", final]
    elif mode == "multiple":
        question = "보고서와 보도자료를 각각 써 줘."
        provider.replies = [lookup, action("writing_method", "next", method="press-release"), "두 문서"]
    else:
        question = "다른 부분은 그대로 두고 제목만 고쳐 줘."
        provider.replies = [lookup, "새 제목"]
    send(luna, luna.chat, question, **options)
    assert counts == (systems[:-1] if mode in ("manual", "auto") else systems)
    assert all(DRAFT_ROLE not in guide for guide in systems)
    assert all(POLICY_CONTENT not in guide and question not in guide for guide in systems)
    assert all(DRAFT_ROLE not in str(items) and question in str(items) for items in provider.inputs)
    marker = "목표 달성을 가로막는 핵심 문제"
    assert all(marker not in guide for guide in systems)
    if mode in ("manual", "auto"):
        author = provider.inputs[-2]
        if mode == "auto":
            result = next(i for i in author if i.get("type") == "function_call_output")
            guide = json.loads(result["output"])["guidance"]
            assert marker not in str(provider.inputs[0])
        else:
            guide = author[-1]["content"][-2]["text"]
        assert guide == REPORT_DRAFT and marker in guide
        assert POLICY_CONTENT not in str(author)
        assert marker not in str(provider.inputs[-1])
        assert writing.POLICY_SHAPE in provider.inputs[-1][-1]["content"]
        assert last(luna)["answer"] == final
    send(luna, luna.chat, "2 더하기 3은?", writing_mode="off")
    assert DRAFT_ROLE not in systems[-1]
    assert marker not in str(provider.inputs[-1])
    assert provider.instructions == COMMON_INSTRUCTIONS


@pytest.mark.parametrize("key", writing.PROFILES)
def test_luna_report_draft_keeps_skill_pin_and_records_actual_delivery(key):
    from galpi.writing.profiles import REPORT_DRAFT, author_guide
    from galpi.writing.stages import DRAFT_ROLE, plan

    item = next(m for m in writing.catalog() if m["key"] == key)
    guide, proof = writing.builtin(item, "manual")
    luna = plan(item, guide, system_draft=True)
    default = plan(item, guide)
    assert default.content == author_guide(item) + ("" if item.get("singlePass") else "\n"+DRAFT_ROLE)
    assert luna.content == (REPORT_DRAFT if key == "policy-report" else author_guide(item))
    assert luna.method == default.method == item["principles"]
    luna.record(proof)
    assert proof["sha256"] == digest(guide.encode())
    assert proof["deliveredSha256"] == digest(luna.writing.encode())


def test_retired_admin_fields_migrate_into_distinct_editions():
    from galpi.instruction_settings import registry
    from galpi.writing.profiles import draft_key
    from galpi.writing.stages import plan

    groups = registry()
    for item in writing.catalog():
        key = item["key"]
        if item.get("operation") == "compile-hwpx":
            assert groups["draft"]["weekly"][1] == writing._weekly_guide(item)
            assert "format_" + key not in groups["layout"]
            continue
        assert "purpose_" + key not in groups["first"]
        draft, layout = draft_key(key), "format_" + key
        guide, proof = writing.builtin(item, "manual")
        original = plan(item, guide, system_draft=True)
        assert draft not in groups["draft"]
        assert layout not in groups["draft"] and layout not in groups["layout"]
        config = {draft: "원고 " + key, layout: "서식 " + key, "page": "한 쪽", "finish": "완성"}
        updated = plan(item, guide, system_draft=True, config=config)
        updated.record(proof)
        assert proof["deliveredSha256"] == digest((config[draft]+"\n"+config[layout] if item.get("singlePass") else config[draft]).encode())
        assert proof["formatSha256"] == digest(config[layout].encode())
        assert not updated.compression and "page" not in groups["layout"]
        assert updated.finish == "완성"
        assert plan(item, guide, system_draft=True) == original
