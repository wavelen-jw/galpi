"""An actual Galpi turn, no remote provider. Only a full planning report has a second pass."""
import asyncio
import json

import pytest

from astra_agent.tests.test_app import send
from chatnext.store import digest
from galpi import writing
from galpi.tests.test_application import action
from galpi.tests.test_onedit import api, isolated
from galpi.tests.test_writing import compose, doc
from galpi.tests.test_writing_lookup import last
from galpi.tests.test_writing_scope import luna
from galpi.writing.profiles import POLICY_CONTENT, POLICY_FORMAT, POLICY_GROUPING


def test_policy_draft_and_revision_are_pinned_separately():
    method = next(m for m in writing.catalog() if m["key"] == "policy-report")
    guide, receipt = writing.builtin(method, "auto")
    assert POLICY_CONTENT in guide and "### 장 제목" not in guide
    assert method["principles"] in POLICY_FORMAT and "### 장 제목" in POLICY_FORMAT
    assert "서식만" not in POLICY_FORMAT and "요약하지" not in POLICY_FORMAT
    assert POLICY_FORMAT.count(POLICY_GROUPING) == 1
    assert POLICY_GROUPING not in guide
    assert POLICY_GROUPING not in writing.builtin(method, "manual", single_pass=True)[0]
    assert receipt["sha256"] == digest((guide + "\0" + POLICY_FORMAT).encode())
    assert receipt["styleSha256"] == digest(method["principles"].encode())
    assert receipt["formatSha256"] == digest(POLICY_FORMAT.encode())
    assert "formatSha256" not in writing.builtin(method, "manual", single_pass=True)[1]


def selected(key="policy-report"):
    method = next(x for x in writing.catalog() if x["key"] == key)
    return compose(key=key, sha256=method["sha256"])


def events(client, text="신규 사업을 검토해 줘.", **data):
    resp = client.post(client.chat+"/send", json={
        "text": text, "parent": client.get(client.chat).json()["head"], "approve": True, **data})
    resp.raise_for_status()
    return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]


@pytest.mark.parametrize("automatic", [False, True])
def test_draft_and_final_are_one_turn_with_one_visible_answer(api, automatic):
    question = "두 대안을 비교하는 기획보고서를 써 줘."
    draft = "사고 조사팀은 A를 검토하고 B는 12월까지 보류한다."
    finished = "## 검토\n\n□ **대안**\n\n○ 사고 조사팀의 A 검토 및 12월까지 B 보류"
    file_id = doc(api, "source.hwpx", "첨부에만 있는 낱말")
    api.model.replies = [draft, finished]
    mode = {"onedit": selected()}
    if automatic:
        mode = {"writing_mode": "auto"}
        api.model.replies.insert(0, action("writing_method","method1",method="policy-report"))
    observed = events(api,question,files=[file_id],**mode)
    turn=last(api)
    assert turn["answer"]==finished and turn["status"]=="completed"
    assert [m["value"] for m in observed if m["type"]=="phase"]==["policy_content","policy_format"]
    assert "".join(m["value"] for m in observed if m["type"]=="delta")==finished
    assert draft not in str(observed)
    assert len(api.model.inputs)==2+automatic
    draft_input, formatted_input=api.model.inputs[-2:]
    assert POLICY_CONTENT in str(draft_input) and "첨부에만 있는 낱말" in str(draft_input)
    assert "연속 개수는" not in str(draft_input) and POLICY_GROUPING not in str(draft_input)
    assert formatted_input == [
        {"role":"user","content":[{"type":"input_text","text":question}]},
        {"role":"assistant","content":draft},
        {"role":"user","content":[{"type":"input_text","text":POLICY_FORMAT}]}]
    receipt=next(r for r in turn["receipts"] if r.get("operation")=="policy_format")
    assert receipt["result"]=="completed" and receipt["draftSha256"]==digest(draft.encode())
    assert receipt["finalSha256"]==digest(finished.encode())
    assert turn["receipts"][-1]["tool_choice"]=="none"
    with api.app.state.store.db() as db:
        rows=db.execute("select kind,body from items where turn=? order by seq",(turn["id"],)).fetchall()
    assert any(r[0]=="writing_draft" and draft in r[1] for r in rows)
    assert any(r[0]=="output" and "B 보류" in r[1] for r in rows)
    send(api,api.chat,"이 문장을 줄여 줘")
    assert draft not in str(api.model.inputs[-1]) and "B 보류" in str(api.model.inputs[-1])


def test_one_pass_for_a_pinned_revision_and_other_skills(api):
    old=send(api,api.chat,"초안")
    send(api,api.chat,"이 문장만 수정",target=old,onedit=selected())
    assert len(api.model.inputs)==2 and POLICY_CONTENT not in str(api.model.inputs[-1])
    for name in ("press-release","speaking-notes","event-plan"):
        send(api,api.chat,"자료를 참고해 작성",onedit=selected(name))
    assert len(api.model.inputs)==5


@pytest.mark.parametrize("scope", ["revision","multiple"])
def test_partial_or_multiple_never_get_a_formatter(luna,scope):
    luna.model.replies=[action("writing_method","call1",method="policy-report",scope=scope),"수정 결과"]
    send(luna,luna.chat,"선택 범위 수정",writing_mode="auto")
    assert len(luna.model.inputs)==2 and last(luna)["answer"]=="수정 결과"
    assert not last(luna)["receipts"][-1]["writingSkill"].get("formatSha256")


@pytest.mark.parametrize("mode",["empty","invalid_tool","failed","cancelled"])
def test_broken_or_cancelled_formatter_cannot_publish_a_fake_final(api,mode):
    stream=api.model.stream
    async def interrupted(items,tools,final,cap):
        if not final:
            async for pair in stream(items,tools,final,cap):
                yield pair
            return
        assert not tools
        if mode!="empty":
            yield "delta", "반쯤 바뀐 문안"
        if mode=="failed":
            raise RuntimeError("do not log the provider body")
        if mode=="cancelled":
            raise asyncio.CancelledError
        yield "response",dict(status="completed",output=[] if mode=="empty" else [action("read","x")])
    api.model.stream=interrupted
    api.model.replies=["기획 원안"]
    observed=events(api,onedit=selected())
    turn=last(api)
    assert not any(m["type"]=="delta" for m in observed)
    assert turn["status"]==("cancelled" if mode=="cancelled" else "incomplete")
    assert turn["answer"]==("" if mode=="cancelled" else "기획 원안")
    assert not any(r.get("writingSkill") or r.get("result")=="completed" for r in turn["receipts"])
    assert "반쯤 바뀐 문안" not in str(observed)
