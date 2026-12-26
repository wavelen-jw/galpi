"""End-to-end skill selection through authenticated sends. No real provider or data."""
import json

import pytest

from galpi.backend.store import dump
from tests.core.test_app import send
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_onedit import api, isolated, post
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_website import site, _thread, _menus
from tests.galpi.test_writing import compose, doc
from tests.galpi.test_writing_lookup import last


def capture(model):
    seen = []
    original = model.stream

    async def stream(inputs, tools, final, cap):
        seen.append(next((t for t in tools if t.get("name") == "writing_method"), None))
        async for event in original(inputs, tools, final, cap):
            yield event

    model.stream = stream
    return seen


def test_shortlist_and_live_selection(api):
    methods = capture(api.model)
    unrelated = post(api, "personal-save", title="재난훈련 훈시", prompt="OTHER_PROMPT").json()
    for i in range(6):
        post(api, "personal-save", title=f"여권 발급 {i}", prompt=f"UNUSED_{i}").raise_for_status()
    first = post(api, "personal-save", title="여권 안내", description="여권 창구 방문",
                 prompt="PRIVATE_PROMPT").json()
    api.model.replies = [action("writing_method", "pick", method=first["key"]), "선택한 문안"]
    tid = send(api, api.chat, "여권 안내를 부탁해", writing_mode="auto")
    choices = methods[0]["parameters"]["properties"]["method"]["enum"]
    assert choices[0] == first["key"] and len([k for k in choices if k.startswith("personal-")]) == 3
    assert unrelated["key"] not in choices
    assert not any(word in dump([api.model.inputs[0], methods]) for word in
                   ("PRIVATE_PROMPT", "OTHER_PROMPT", "UNUSED_", "재난훈련", first["sha256"]))
    assert "여권 안내" in dump(api.model.inputs[0]) and "여권 안내" not in dump(methods)
    assert "PRIVATE_PROMPT" in result(api.model, "pick")["guidance"]
    assert "UNUSED_" not in dump(api.model.inputs)
    assert "PRIVATE_PROMPT" not in dump(last(api)["receipts"])
    send(api, api.chat, "여권 안내", writing_mode="off")
    assert methods[-1] is None and first["key"] not in dump(api.model.inputs[-1])
    for opts in ({"current_only": True}, {"text": "이 대화에서만 여권 안내"}):
        text = opts.pop("text", "여권 안내")
        send(api, api.chat, text, writing_mode="auto", **opts)
        assert first["key"] not in dump([methods[-1], api.model.inputs[-1]])
    changed = post(api, "personal-save", **pin(first), title="여권 안내", prompt="NEW_BODY").json()
    send(api, api.chat, "첫 줄만 수정", target=tid, writing_mode="auto")
    assert changed["key"] not in dump([methods[-1], api.model.inputs[-1]])
    for more, status in (({}, 409), ({"current_only": True}, 400)):
        response = api.post(api.chat + "/send", json=dict(
            text="작성", parent=last(api)["id"], approve=True, onedit=compose(**pin(first)), **more))
        assert response.status_code == status


def test_account_model_change_and_revision_read_fresh_guidance(browsers, site):
    author, reader = browsers(), browsers()
    register(author)
    register(reader, SECOND)
    source = upload(author, "library.txt", "여권 신청 창구는 별관 2층")
    public = act(author, "save", title="여권 창구", prompt="첫 문단에 장소부터 적는다.",
                 audience="all", attachments=[dict(source=source, role="knowledge", share=True)]).json()
    key = public["key"]
    luna, solar = site.models
    menus, follow = capture(luna), capture(solar)
    path = _thread(reader)
    say(reader, path, "luna", "여권 창구", writing_mode="auto")
    assert key not in dump([luna.inputs, menus])
    act(reader, "add", **pin(public), added=True).raise_for_status()
    luna.replies = [action("writing_method", "pick", method=key, scope="document"), "별관 2층에 방문하세요."]
    tid = say(reader, path, "luna", "여권 창구 안내", writing_mode="auto")
    assert key in dump(menus[-2]) and "별관 2층" not in dump(luna.inputs[-2])
    assert "별관 2층" in result(luna, "pick")["guidance"]
    with site.web.db() as db:
        site.web.work.state.store.add_items(db, tid, "output", [dict(type="reasoning", encrypted_content="NO_OPAQUE")])
    solar.replies = [action("writing_method", "edit", method=key, scope="revision"), "별관 2층을 찾아주세요."]
    say(reader, path, "solar", "서술어만 바꿔 줘", target=tid, writing_mode="auto")
    assert key in dump(follow[0]) and "별관 2층에 방문하세요." in dump(solar.inputs[0])
    assert "NO_OPAQUE" not in dump(solar.inputs) and "첫 문단에" not in dump(solar.inputs[0])
    assert "첫 문단에" in result(solar, "edit")["guidance"]
    assert "신청 창구는 별관 2층" in result(solar, "edit")["guidance"]
    assert key == reader.get(path).json()["turns"][-1]["receipts"][-1]["writingSkill"]["key"]
    act(author, "save", **pin(public), title="여권 창구", prompt="unreviewed", audience="all").raise_for_status()
    say(reader, path, "solar", "여권 창구 이어서", writing_mode="auto")
    assert key not in dump([follow[-1], solar.inputs[-1]])
    assert "unreviewed" not in dump(solar.inputs)


def test_revocation_while_model_chooses_prevents_delivery(browsers, site):
    author, reader = browsers(), browsers()
    register(author)
    register(reader, SECOND)
    item = act(author, "save", title="자료실", prompt="DO_NOT_SEND", audience="all").json()
    act(reader, "add", **pin(item), added=True).raise_for_status()
    path = _thread(reader)
    model = site.models[0]
    original = model.stream

    async def revoke(inputs, tools, final, cap):
        assert item["key"] in dump(tools)
        act(author, "delete", **pin(item)).raise_for_status()
        async for event in original(inputs, tools, final, cap):
            yield event

    model.stream = revoke
    model.replies = [action("writing_method", "pick", method=item["key"], scope="document")]
    r = reader.post(path + "/send", json=dict(text="자료실 안내", model="luna", auto_tools=True,
                                             approve=True, writing_mode="auto"))
    done = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")][-1]
    assert done["value"]["status"] == "cancelled"
    assert len(model.inputs) == 1 and "DO_NOT_SEND" not in dump(model.inputs)


@pytest.mark.parametrize("kind", ["conversation", "template", "example"])
def test_draft_review_is_explicit_and_scope_limited(api, kind):
    menus = _menus(api.model)
    f = doc(api, "form.txt", "SINGLE_SOURCE")
    if kind == "conversation":
        denied = api.post(api.chat + "/send", json=dict(text="초안", approve=True, onedit=compose(draft=kind)))
        assert denied.status_code == 409
    send(api, api.chat, "CURRENT_THREAD")
    api.put("/api/memories/new", json=dict(body="PRIVATE_MEMORY", scope="global", confirmed=True)).raise_for_status()
    spec = {"draft": kind} if kind == "conversation" else {"draft": kind, "source": f}
    files = [] if kind == "conversation" else [f]
    api.model.replies = ["# 초안\n\n검토 전 내용"]
    tid = send(api, api.chat, "재사용할 지침을 제안해 줘", files=files, onedit=compose(**spec))
    packet = dump(api.model.inputs[-1])
    assert ("CURRENT_THREAD" in packet) == (kind == "conversation")
    assert ("SINGLE_SOURCE" in packet) == (kind != "conversation")
    assert "PRIVATE_MEMORY" not in packet and set(menus[-1]) <= {"read"}
    assert last(api)["receipts"][-1]["writingSkill"] == dict(kind="draft", **spec)
    assert post(api, "personal-list").json()["items"] == []
    saved = post(api, "personal-save", title="검토한 버전", prompt="확인한 지침만").json()
    assert saved["audience"] == "private" and saved["attachments"] == []
    assert all(x not in dump(saved) for x in (f, tid, "검토 전", "CURRENT_THREAD"))
    post(api, "writing-save", turn=tid, markdown="확인한 지침만").raise_for_status()


def test_end_of_pasted_text_and_compound_spacing(api):
    source = doc(api, "guide.txt", "중간 자료 " * 92 + "주민 강좌는 달빛홀에서 열립니다.")
    skill = post(api, "personal-save", title="신청인 회신", description="주민 강좌 관련 문의",
                 prompt="장소를 먼저 알립니다.", attachments=[dict(source=source, role="knowledge")]).json()
    key = skill["key"]
    menus = capture(api.model)
    api.model.replies = [action("writing_method", "guide", method=key), "달빛홀입니다."]
    records = "\n".join(f"{i} 항목 점검" for i in range(130))
    send(api, api.chat, records + "\n주민강좌 장소를 묻는 분께 답장을 써 줘.", writing_mode="auto")
    assert key in dump(menus[0]) and "달빛홀" not in dump(api.model.inputs[0])
    assert "주민 강좌는 달빛홀" in result(api.model, "guide")["guidance"]


@pytest.mark.parametrize("explicit,repeat", [(False, False), (True, False), (False, True)])
def test_original_passage_survives_edit_and_is_rechecked(browsers, site, explicit, repeat):
    author, reader = browsers(), browsers()
    register(author)
    register(reader, SECOND)
    source = upload(author, "one.txt", "나래길 대여소의 분실물은 북쪽 보관함으로 보냅니다.")
    skill = act(author, "save", title="장비 대여", prompt="두 줄로 씁니다.", audience="all",
                attachments=[dict(source=source, role="knowledge", share=True)]).json()
    key = skill["key"]
    act(reader, "add", **pin(skill), added=True).raise_for_status()
    path = _thread(reader)
    luna, solar = site.models
    menus = capture(solar)
    luna.replies = [action("writing_method", "pick", method=key, scope="document"), "수량 3대\n시간 11시"]
    first = say(reader, path, "luna", "나래길 장비 대여 공지", writing_mode="auto")
    solar.replies = ["수량 2대\n시간 11시"]
    if repeat:
        # Even a provider that reads the same method as a new document
        # may still return just the requested literal substitution.
        solar.replies.insert(0, action("writing_method", "repeat", method=key, scope="document"))
    say(reader, path, "solar", "3대만 2대로", writing_mode="auto", **({"target": first} if explicit else {}))
    receipt = reader.get(path).json()["turns"][-1]["receipts"][-1]
    assert receipt["writingSource"] == first and ("writingSkill" in receipt) == repeat
    assert "북쪽 보관함" not in dump(solar.inputs)
    luna.replies = [action("writing_method", "again", method=key, scope="revision"), "수량 2대\n시간 11시\n북쪽 보관함"]
    say(reader, path, "luna", "기존 자료에서 빠뜨린 안내도 덧붙여 줘.", writing_mode="auto")
    assert "북쪽 보관함" in result(luna, "again")["guidance"]
    assert reader.get(path).json()["turns"][-1]["receipts"][-1]["writingSource"] == first
    # The receipt is only a pointer. Even if the source turn remains visible,
    # the removed shared skill is no longer available to the next model.
    act(reader, "add", **pin(skill), added=False).raise_for_status()
    say(reader, path, "solar", "첫 줄만 고쳐 줘.", writing_mode="auto")
    assert key not in dump(menus[-1]) and "두 줄로 씁니다." not in dump(solar.inputs[-1])
    assert "writingSource" not in reader.get(path).json()["turns"][-1]["receipts"][-1]


def test_common_signoff_does_not_carry_an_unrelated_skill(api):
    menus = capture(api.model)
    item = post(api, "personal-save", title="경로 문의", prompt="길을 알립니다.").json()
    api.model.replies = [action("writing_method", "pick", method=item["key"]),
                         "주차장은 동쪽입니다.\n감사합니다.", "주말에는 쉽니다.\n감사합니다."]
    send(api, api.chat, "경로 문의", writing_mode="auto")
    send(api, api.chat, "휴일 운영 여부를 안내해 줘", writing_mode="auto")
    assert "writingSource" not in last(api)["receipts"][-1]
    send(api, api.chat, "첫 줄만 다듬어 줘", writing_mode="auto")
    assert item["key"] not in dump(menus[-1])
