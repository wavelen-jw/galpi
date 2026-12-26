"""Draft commands and revisions across Galpi accounts, conversations and providers."""
import pytest

from galpi.backend.request_models import conversation_draft
from galpi.backend.store import dump
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import EMAIL, SECOND, browsers, register
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_website import LUNA, _menus, _thread, site
from tests.galpi.test_writing import compose

COMMAND = "이대로 스킬로 만들어줘"
FIRST = "# 제목\n사용 시점: 인계할 때\n\n## 지침\nDRAFT_V1"
NEXT = FIRST.replace("V1", "V2")


@pytest.mark.parametrize("text", [COMMAND, "이걸 내 스킬로 만들어 주세요.", "이 대화를 스킬로 정리해 줘!"])
def test_command(text):
    assert conversation_draft(text)
    for ordinary in ('“' + text + '”로 끝내', text + "라고 요청했다", "어떻게 스킬을 만드나요?", "스킬 만들지 마"):
        assert not conversation_draft(ordinary)


def proof(c, path):
    records = c.get(path).json()["turns"][-1]["receipts"]
    return next(r["writingSkill"] for r in records if "writingSkill" in r)


def attempt(c, path, **spec):
    return c.post(path + "/send", json=dict(text="다듬기", approve=True, model="solar", auto_tools=True,
                  parent=c.get(path).json()["head"], onedit=compose(**spec)))


def test_dialogue_command_and_visible_draft_followup(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models[:2]
    menus = _menus(solar)
    path = _thread(c)
    assert c.put(LUNA + "/memories/new", json=dict(body="OTHER_MEMORY", scope="global", confirmed=True)).is_success
    say(c, _thread(c), "luna", "OTHER_QUESTION")
    luna.replies = ["WHOLE_DOCUMENT", "PARTIAL_FINAL"]
    say(c, path, "luna", "INITIAL_REQUEST")
    source = say(c, path, "luna", "ONLY_REVISE_SCHEDULE")
    solar.replies = [FIRST]
    draft = say(c, path, "solar", COMMAND, writing_mode="auto")
    assert proof(c, path) == dict(kind="draft", draft="conversation")
    data = dump(solar.inputs[-1])
    assert all(v in data for v in ("WHOLE_DOCUMENT", "ONLY_REVISE_SCHEDULE", "PARTIAL_FINAL"))
    assert "OTHER_MEMORY" not in data and "OTHER_QUESTION" not in data and not menus[-1]
    assert not act(c, "list").json()["items"]
    luna.replies = [NEXT]
    step = say(c, path, "luna", "항목 순서 변경", onedit=compose(draft="revise", turn=draft))
    assert proof(c, path) == dict(kind="draft", draft="revise", turn=draft)
    data = dump(luna.inputs[-1])
    assert "DRAFT_V1" in data and "WHOLE_DOCUMENT" not in data and "OTHER_MEMORY" not in data
    say(c, path, "solar", "분량 제한 삭제", onedit=compose(draft="revise", turn=step))
    data = dump(solar.inputs[-1])
    assert "DRAFT_V2" in data and "DRAFT_V1" not in data and not menus[-1]
    assert attempt(c, path, draft="revise", turn=source).status_code == 422
    assert attempt(c, _thread(c), draft="revise", turn=draft).status_code == 409
    assert not act(c, "list").json()["items"]
    say(c, path, "solar", COMMAND, writing_mode="off")
    assert not any("writingSkill" in r for r in c.get(path).json()["turns"][-1]["receipts"])


def test_owner_edit_pins_original_and_excludes_account_sources(browsers, site):
    c, reader = browsers(), browsers()
    register(c, EMAIL)
    register(reader, SECOND)
    path = _thread(c)
    solar = site.models[1]
    doc = upload(c, "private.txt", "PRIVATE_ATTACHMENT")
    old = act(c, "save", title="제목", description="인계할 때", prompt="ORIGINAL_PROMPT",
              attachments=[dict(role="knowledge", source=doc)], audience="people", emails=[SECOND]).json()
    version = pin(old)
    say(c, path, "luna", "UNRELATED_HISTORY")
    solar.replies = [FIRST]
    selected = say(c, path, "solar", "순서 수정", onedit=compose(draft="edit", **version))
    data = dump(solar.inputs[-1])
    assert proof(c, path) == dict(kind="draft", draft="edit", **version)
    assert "ORIGINAL_PROMPT" in data and all(k not in data for k in (SECOND, "PRIVATE_ATTACHMENT", "UNRELATED_HISTORY"))
    assert act(c, "get", key=old["key"]).json() == old
    next_id = say(c, path, "luna", "표 추가", onedit=compose(draft="revise", turn=selected))
    assert proof(c, path) == dict(kind="draft", draft="revise", turn=selected, **version)
    assert "DRAFT_V1" in dump(site.models[0].inputs[-1])
    count = len(solar.inputs)
    assert attempt(reader, _thread(reader), draft="edit", **version).status_code == 403
    assert attempt(c, path, draft="revise", turn=selected, **version).status_code == 422
    assert act(c, "save", title="바뀜", prompt="새 판본", **version).is_success
    assert attempt(c, path, draft="edit", **version).status_code == 409
    assert attempt(c, path, draft="revise", turn=next_id).status_code == 409
    assert len(solar.inputs) == count


def test_revoked_source_invalidates_revisions_and_only_current_files_are_read(browsers, site):
    c = browsers()
    register(c)
    path = _thread(c)
    luna, solar = site.models[:2]
    doc = upload(c, "notes.txt", "SOURCE_ONLY")
    luna.replies = [FIRST]
    first = say(c, path, "luna", "초안을 만들어 줘", files=[doc], onedit=compose(draft="example", source=doc))
    assert "SOURCE_ONLY" in dump(luna.inputs[-1])
    solar.replies = [NEXT]
    second = say(c, path, "solar", "순서 변경", onedit=compose(draft="revise", turn=first))
    assert "DRAFT_V1" in dump(solar.inputs[-1]) and "SOURCE_ONLY" not in dump(solar.inputs[-1])
    c.put(LUNA + "/files/" + doc + "/permission", json={"enabled": False}).raise_for_status()
    count = len(solar.inputs)
    for tid in (first, second):
        assert attempt(c, path, draft="revise", turn=tid).status_code == 409
    assert len(solar.inputs) == count


def test_new_draft_mode_is_never_inferred_from_prior_turns_or_an_explicit_scope(browsers, site):
    c = browsers()
    register(c)
    path = _thread(c)
    say(c, path, "luna", "이대로 스킬로 만들어줘라는 문구에 대해 설명해 줘.", writing_mode="auto")
    say(c, path, "luna", COMMAND, writing_mode="auto", current_only=True)
    for turn in c.get(path).json()["turns"]:
        assert not any(r.get("writingSkill", {}).get("kind") == "draft" for r in turn["receipts"])
