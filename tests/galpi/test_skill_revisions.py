"""Editing starts in the studio. Ordinary chat still uses saved skills."""
from galpi.backend.store import dump
from galpi.writing import DRAFT_FORMAT
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import EMAIL, SECOND, browsers, register
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_skill_creation import RUN, completed, request
from tests.galpi.test_studio_isolation import history
from tests.galpi.test_website import LUNA, _thread, site
from tests.galpi.test_writing import compose

COMMAND = "이대로 스킬로 만들어줘"
FIRST = "# 제목\n사용 시점: 인계할 때\n\n## 지침\n- DRAFT_V1 [P1]"


def test_chat_never_turns_create_edit_or_save_text_into_studio_actions(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    path = _thread(c)
    skill = act(c, "save", title="인계서", prompt="SAVED_METHOD").json()
    registered = act(c, "list").json()["items"]
    assert skill["key"] in {item["key"] for item in registered}
    luna.replies = ["WHOLE_DOCUMENT", "PARTIAL_FINAL"]
    say(c, path, "luna", "INITIAL_REQUEST")
    say(c, path, "luna", "ONLY_REVISE_SCHEDULE")
    # Even a response that looks like a draft must not arm the next turn.
    solar.replies = [FIRST]
    for text in (COMMAND, "이걸 내 스킬로 만들어 주세요.", "이 대화를 스킬로 정리해 줘!",
                 "내 인계서 스킬을 수정해 줘", "저장해 줘", "이대로 스킬로 만들어줘라는 문구에 대해 설명해 줘."):
        say(c, path, "solar", text, writing_mode="auto")
        assert solar.inputs[-1][-1]["content"][-1]["text"] == text
    say(c, path, "solar", COMMAND, writing_mode="off")
    say(c, path, "solar", COMMAND, writing_mode="auto", current_only=True)
    assert all(DRAFT_FORMAT not in dump(items) for items in solar.inputs)
    assert "WHOLE_DOCUMENT" in dump(solar.inputs[0]) and "PARTIAL_FINAL" in dump(solar.inputs[0])
    assert "WHOLE_DOCUMENT" not in dump(solar.inputs[-1])
    turns = c.get(path).json()["turns"]
    assert not any("writingSkill" in r or "requestedWriting" in r for t in turns for r in t["receipts"])
    assert act(c, "get", key=skill["key"]).json() == skill
    assert act(c, "list").json()["items"] == registered
    say(c, path, "solar", COMMAND, onedit=compose(**pin(skill)))
    receipt = c.get(path).json()["turns"][-1]["receipts"][-1]
    assert receipt["writingSkill"]["key"] == skill["key"]
    assert "SAVED_METHOD" in dump(solar.inputs[-1]) and DRAFT_FORMAT not in dump(solar.inputs[-1])


def test_chat_rejects_legacy_and_studio_entry_points_without_sending(browsers, site):
    c = browsers()
    register(c)
    path = _thread(c)
    version = pin(act(c, "save", title="제목", prompt="PRIVATE_PROMPT").json())
    site.models[0].replies = [FIRST]
    tid = say(c, path, "luna", COMMAND, writing_mode="off")
    for spec in (dict(draft="edit", **version), dict(draft="revise", turn=tid),
                 dict(draft="request", roles=""), dict(draft="conversation"),
                 dict(studio="create", turns=[], roles=[], skills=[version]),
                 dict(studio="test", prompt="test"), dict(studio="control")):
        response = c.post(path + "/send", json=dict(text="다듬기", approve=True, model="solar",
                          auto_tools=True, use_attached=True, parent=tid, onedit=compose(**spec)))
        assert response.status_code == (400 if "studio" in spec else 422)
    assert c.get(path).json()["head"] == tid and not site.models[1].inputs


def test_studio_revises_only_selected_edition_and_requires_review_before_save(browsers, site):
    c, reader = browsers(), browsers()
    register(c, EMAIL)
    register(reader, SECOND)
    doc = upload(c, "private.txt", "PRIVATE_ATTACHMENT")
    old = act(c, "save", title="제목", description="인계할 때", prompt="ORIGINAL_PROMPT",
              attachments=[dict(role="knowledge", source=doc)], audience="people", emails=[SECOND]).json()
    version = pin(old)
    say(c, _thread(c), "luna", "UNRELATED_HISTORY")
    solar = site.models[1]
    solar.replies = [FIRST]
    payload = request(text="순서 수정", model="solar", skills=[version])
    turn = completed(c, payload)
    data = dump(solar.inputs[-1])
    assert turn["answer"] == FIRST and "ORIGINAL_PROMPT" in data and "S1" in data
    assert all(k not in data for k in (SECOND, "PRIVATE_ATTACHMENT", "UNRELATED_HISTORY", old["key"], old["sha256"]))
    assert act(c, "get", key=old["key"]).json() == old
    assert act(reader, "save", title="수정 시도", prompt="덮어쓰기", **version).status_code == 403
    changed = act(c, "save", title="바뀜", prompt="직접 검토한 새 판본", **version).json()
    assert changed["audience"] == "private" and changed["sha256"] != version["sha256"]
    assert c.post(RUN, json=payload).status_code == 409
    assert reader.post(RUN, json=payload).status_code == 403
    assert len(solar.inputs) == 1


def test_attachment_revocation_also_invalidates_derived_draft_sources(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    doc = upload(c, "notes.txt", "SOURCE_ONLY")
    luna.replies = [FIRST]
    first = completed(c, request(files=[doc], roles=["example"]))
    assert "SOURCE_ONLY" in dump(luna.inputs[-1])
    chat = next(cid for cid, tid in history(c).items() if tid == first["id"])
    payload = request(text="순서 변경", model="solar",
                      turns=[dict(chat=chat, id=first["id"], role="final")])
    second = completed(c, payload)
    assert "DRAFT_V1" in dump(solar.inputs[-1]) and "SOURCE_ONLY" not in dump(solar.inputs[-1])
    c.put(LUNA + "/files/" + doc + "/permission", json={"enabled": False}).raise_for_status()
    for turn in (first, second):
        chat = next(cid for cid, tid in history(c).items() if tid == turn["id"])
        stale = request(text="수정", model="solar", turns=[dict(chat=chat, id=turn["id"], role="both")])
        assert c.post(RUN, json=stale).status_code == 409
    assert len(solar.inputs) == 1
