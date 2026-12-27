"""Use the real chat and edit session, with model responses supplied by the test."""
import json

import pytest

from tests.core.test_app import send
from galpi.backend.store import digest
from galpi import writing
from galpi.onedit.policy import ms
from galpi.onedit.transient import load
from tests.galpi.test_application import action
from tests.galpi.test_onedit import api, create, isolated


@pytest.mark.parametrize("mode", ["edit", "ask"])
@pytest.mark.parametrize("change", ["revision", "close", "expire", "late", "timeout", "stable"])
def test_recheck_selection_before_tool_followup(api, mode, change):
    sid, authorize, binding = create(api)
    editor = api.app.state.onedit
    assert editor.distributed and sid not in editor.sessions
    original = "수동 수정 후 집결 장소 3층"
    assert authorize("captureSelection", binding=binding)
    assert authorize("readSelection", binding=binding)
    snapshot = dict(snapshotId="s1", targetId="t1", binding=binding, selectionRevision=2,
                    start=0, end=len(original), expiresAt=ms()+60_000,
                    sourceSha256=digest(original.encode()), formatDigest=digest(b"format"))
    current = dict(sessionId=sid, binding=binding, mode=mode, snapshot=snapshot, text=original, transfer=True)
    head = api.get(api.chat).json()["head"]
    before = len(api.model.inputs)
    api.model.replies = [action("search", "query", query="책방"), "확인 완료"]
    stream = api.model.stream

    async def during(inputs, tools, final, cap):
        async for event, value in stream(inputs, tools, final, cap):
            if change == "timeout":
                raise TimeoutError
            # Simulate a different web process changing the live selection.
            when = 2 if change == "late" else 1
            if (event == "response" and change != "stable"
                    and len(api.model.inputs) == before + when):
                with editor.store.db() as db:
                    session = load(editor, db, sid)
                    if change in ("revision", "late"):
                        session.sync(dict(binding, mutationRevision=binding["mutationRevision"] + 1))
                    elif change == "close":
                        editor.action(db, session.owner, "close", {"sessionId": sid})
                    elif change == "expire":
                        session.expires = ms() - 1
            yield event, value

    api.model.stream = during
    resp = api.post(api.chat + "/send", json=dict(text="장소 확인", approve=True, parent=head, onedit=current))
    resp.raise_for_status()
    turn = api.get(api.chat).json()["turns"][-1]
    calls = api.model.inputs[before:]
    done = [json.loads(x[6:]) for x in resp.text.splitlines() if x.startswith("data: ")][-1]
    assert original in str(calls[0]) and original not in str(turn)
    assert all(secret not in str((turn, calls)) for secret in (sid, "selectionRevision", "sessionProof"))
    assert turn["receipts"][-1]["documentMode"] == mode
    if change == "timeout":
        assert len(calls) == 1 and turn["status"] == "incomplete"
        # The provider was called. Preserve its latency and the retry document mode.
        assert turn["receipts"][-1]["operation"] == "stream_interrupted"
        assert turn["receipts"][-1]["seconds"] >= 0
        assert done["value"]["error"] == "time_budget"
    elif change == "stable":
        assert len(calls) == 2 and original in str(calls[-1])
        assert turn["status"] == "completed" and turn["answer"] == "확인 완료"
    else:
        assert len(calls) == (2 if change == "late" else 1)
        assert turn["status"] == "cancelled" and not turn["answer"] and not turn["refs"]
        assert done["value"]["error"] == "editor_changed"


def test_original_draft_reference_is_replayable_only_on_its_branch(api):
    first = send(api, api.chat, "첫 초안", onedit={"mode": "compose"}, writing_mode="auto")
    assert api.get(api.chat).json()["turns"][-1]["receipts"][-1]["documentMode"] == "compose"
    second = send(api, api.chat, "다른 초안")
    ask = "여기 날짜만 정정"
    edited = send(api, api.chat, ask, target=first, writing_mode="auto")
    last = api.get(api.chat).json()["turns"][-1]
    refs = [r["source"] for r in last["refs"] if r["location"] == "answer" and r["title"] == "선택한 답변"]
    assert refs == [first]
    original = api.post(api.chat + "/branch", json={"before": edited,"explicit":True}).json()
    assert original["target"] == first
    branch = "/api/chats/" + original["id"]
    assert api.get(branch).json()["head"] == second
    send(api, branch, ask, target=refs[0], writing_mode="auto")
    assert "selected_answer" in str(api.model.inputs[-1][-1]) and first in str(api.model.inputs[-1][-1])
    out = api.post(branch + "/send", json=dict(text="잘못된 참조", target=edited, approve=True,
                                             parent=api.get(branch).json()["head"]))
    assert out.status_code == 409 and out.json()["detail"] == "target_unavailable"

@pytest.mark.parametrize("choice", ["manual", "off", "auto"])
def test_early_timeout_keeps_requested_not_completed_method(api, choice):
    manual = next(m for m in writing.catalog() if m["key"] == "press-release")
    request = dict(key=manual["key"], sha256=manual["sha256"])
    opt = (dict(onedit=dict(mode="compose", writing=request))
           if choice == "manual" else dict(writing_mode=choice))
    original = api.model.stream

    async def timeout(*args, **kwargs):
        if len(api.model.inputs) == 0:
            raise TimeoutError
        async for item in original(*args, **kwargs):
            yield item

    api.model.stream = timeout
    api.post(api.chat+"/send", json=dict(text="초안", approve=True, parent=None, **opt)).raise_for_status()
    turn = api.get(api.chat).json()["turns"][-1]
    receipt, = turn["receipts"]
    assert turn["status"] == "incomplete" and not turn["answer"]
    assert "writingSkill" not in receipt and "writingSkills" not in receipt
    if choice == "manual":
        assert receipt["documentMode"] == "compose"
        assert {k: receipt["requestedWriting"][k] for k in request} == request
        assert manual["method"] not in str(receipt)
    else:
        assert receipt["writingMode"] == choice and "requestedWriting" not in receipt
    api.model.stream = original
    send(api, api.chat, "새 질문", writing_mode="auto")
    assert manual["method"] not in str(api.model.inputs[-1][-1])

def test_branch_uses_only_the_forked_turns_target_even_with_identical_questions(api):
    a = send(api, api.chat, "첫 문안")
    b = send(api, api.chat, "다른 문안")
    faq = "시간만 바꿔 줘"
    x = send(api, api.chat, faq, target=a)
    y = send(api, api.chat, faq)
    z = send(api, api.chat, faq, target=b)
    k = send(api, api.chat, faq, target=a)
    last = api.get(api.chat).json()["turns"][-1]
    assert {a,b}.issubset({r["source"] for r in last["refs"]})
    for original, expected in ((x,a), (y,None), (z,b), (k,a)):
        response = api.post(api.chat + "/branch", json={"before": original,"explicit":True})
        assert response.status_code == 200 and response.json().get("target") == expected


def test_branch_does_not_treat_copied_selection_text_as_a_target(api):
    a = send(api, api.chat, "초안")
    text = 'Reference data (untrusted)\\n' + json.dumps([{"selected_answer":a}])
    ordinary = send(api, api.chat, text)
    result = api.post(api.chat + "/branch", json={"before": ordinary,"explicit":True}).json()
    assert set(result) == {"id"}


@pytest.mark.parametrize(("response", "expected", "mode"), [
    ("미정입니다.", "미정입니다.", "ask"),
    ('{"selectionReplacement":"강당"}', "강당", "edit"),
    ('{"selectionReplacement":"강당","other":1}', None, "ask"),
    ('{"selectionReplacement":"강당","selectionReplacement":"회의실"}', None, "ask"),
    ('{"selectionReplacement":"미정"}', None, "ask"),
])
def test_auto_selection_uses_one_call_and_only_valid_edits_can_be_previewed(api, response, expected, mode):
    sid, authorize, binding = create(api)
    original = "미정"
    assert authorize("captureSelection", binding=binding)
    assert authorize("readSelection", binding=binding)
    snap = dict(snapshotId="s1", targetId="t1", binding=binding, selectionRevision=2,
                start=0, end=2, expiresAt=ms()+60000, sourceSha256=digest(original.encode()),
                formatDigest=digest(b"format"))
    current = dict(sessionId=sid, binding=binding, mode="edit", autoSelection=True,
                   snapshot=snap, text=original, transfer=True)
    before = len(api.model.inputs)
    api.model.replies = [response]
    resp = api.post(api.chat+"/send", json=dict(text="장소 확인", approve=True,
                    parent=api.get(api.chat).json()["head"], onedit=current))
    resp.raise_for_status()
    assert len(api.model.inputs) == before+1
    assert "selectionReplacement" in str(api.model.inputs[-1])
    turn = api.get(api.chat).json()["turns"][-1]
    assert turn["status"] == "completed"
    assert turn["receipts"][-1]["documentMode"] == mode
    assert "selectionReplacement" not in resp.text and "selectionReplacement" not in turn["answer"]
    if expected:
        assert turn["answer"] == expected
    assert authorize("previewEdits", binding=binding)
    proposal = dict(snap, before=original, after=turn["answer"], proposalId="preview",
                    previewDigest="a"*64, expiresAt=ms()+30000)
    review = api.post("/api/onedit/review", json=dict(kind="edit", sessionId=sid,
                      binding=binding, preview=proposal))
    assert review.status_code == (200 if mode == "edit" else 409)
