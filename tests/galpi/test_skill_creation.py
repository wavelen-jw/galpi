"""Explicit, private studio runs using temporary accounts and model recorders."""
import pytest

from galpi.backend.store import dump
from galpi.writing import DRAFT_FORMAT
from galpi.writing.personal import MAX_MATERIALS
from galpi.writing.studio import DEFAULT_REQUEST
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_personal_skills import act, upload
from tests.galpi.test_projection import package
from tests.galpi.test_website import LUNA, _menus, _thread, site
from tests.galpi.test_writing import compose

RUN = LUNA + "/skill-studio/run"


def request(*, text=DEFAULT_REQUEST, model="luna", files=(), roles=(), turns=(), skills=()):
    spec = compose(studio="create", turns=turns, roles=roles, skills=skills)
    return dict(text=text, files=files, model=model, auto_tools=True, approve=True, use_attached=True, onedit=spec)


def completed(c, payload):
    response = c.post(RUN, json=payload)
    response.raise_for_status()
    chat = c.get(LUNA + "/chats/" + response.headers["X-Galpi-Chat"]).json()
    turn, = chat["turns"]
    assert turn["status"] == "completed" and not turn["parent"]
    return turn


def test_create_preserves_only_explicit_sources_and_roles(browsers, site):
    c = browsers()
    register(c)
    model = site.models[0]
    menus = _menus(model)
    prior = upload(c, "private.txt", "PRIOR_DOCUMENT")
    say(c, _thread(c), "luna", "PRIOR_QUESTION", files=[prior])
    c.put(LUNA + "/memories/new", json=dict(body="OTHER_MEMORY", scope="global", confirmed=True)).raise_for_status()
    act(c, "save", title="작업 정리", prompt="UNRELATED_SKILL").raise_for_status()

    def document(name, text):
        data = package(f"<p><run><t>{text}</t></run></p>")
        return c.post(LUNA + "/files", content=data, headers={"x-filename": name}).json()["id"]

    example = document("done.hwpx", "EXAMPLE_TEXT")
    reference = upload(c, "reference.txt", "REFERENCE_TEXT")
    template = document("form.hwpx", "TEMPLATE_TEXT")
    payload = request(text="작업 정리 방법을 스킬로 만들어 줘.", files=[example, reference, template],
                      roles=["example", "knowledge", "template"])
    model.replies = [action("read", "outside", source=prior, start=1, count=1), "검토용 초안"]
    turn = completed(c, payload)
    text = dump(model.inputs[-2:])
    assert not any(s in text for s in ("PRIOR_DOCUMENT", "PRIOR_QUESTION", "OTHER_MEMORY", "UNRELATED_SKILL"))
    assert all(s in text for s in ("EXAMPLE_TEXT", "REFERENCE_TEXT", "TEMPLATE_TEXT"))
    assert result(model, "outside")["error"] == "current_attachments_only"
    assert menus[-2] == ["read"]
    guide = model.inputs[-2][-1]["content"][-2]["text"]
    assert DRAFT_FORMAT in guide and "P1" in guide
    for i, role in enumerate(["모범 사례", "지식 자료", "출력 서식"], 1):
        assert f"D{i} · 첨부 {i}번 · {role}" in guide
    assert turn["receipts"][-1]["writingSkill"] == dict(kind="studio", studio="create")
    assert sum(x["owned"] for x in act(c, "list").json()["items"]) == 1
    c.put(LUNA + "/files/" + reference + "/permission", json={"enabled": False}).raise_for_status()
    assert c.post(RUN, json=payload).status_code == 403


def test_studio_validates_materials_before_model_access(browsers, site):
    c, other = browsers(), browsers()
    register(c)
    register(other, SECOND)
    files = [upload(c, f"sample-{i}.txt", f"material {i}") for i in range(MAX_MATERIALS)]
    for ids, roles in [
        ([], []), ([], ["template"]), (files[:1], []), (files[:1], ["unknown"]),
        (files[:1], ["template", "knowledge"]), (files[:1], "template"), (files[:2], ["template"]),
    ]:
        assert c.post(RUN, json=request(files=ids, roles=roles)).status_code == 422
    foreign = upload(other, "other.txt", "other")
    assert c.post(RUN, json=request(files=[foreign], roles=["knowledge"])).status_code == 404
    assert not c.get(LUNA + "/chats").json() and not site.models[0].inputs
    completed(c, request(files=files, roles=["knowledge"] * len(files)))
    assert len(site.models[0].inputs) == 1


@pytest.mark.parametrize("model", ["luna", "solar"])
def test_repeated_generation_starts_fresh_and_save_is_explicit(browsers, site, model):
    c = browsers()
    register(c)
    provider = site.models[0 if model == "luna" else 1]
    menus = _menus(provider)
    say(c, _thread(c), model, "PRIOR_REQUEST")
    c.put(LUNA + "/memories/new", json=dict(body="ACCOUNT_MEMORY", scope="global", confirmed=True)).raise_for_status()
    provider.replies = ["# 제안\n사용 시점: 업무 설명\n\n## 지침\n- 확인할 초안 [P1]", "다음 제안"]
    payload = request(model=model, text="의견을 쟁점별로 정리해 줘.")
    first, second = completed(c, payload), completed(c, payload)
    assert first["id"] != second["id"]
    for turn in (first, second):
        receipt = turn["receipts"][-1]
        assert receipt["currentOnly"] and receipt["writingSkill"] == dict(kind="studio", studio="create")
    assert not any(x["owned"] for x in act(c, "list").json()["items"])
    for items, menu in zip(provider.inputs[-2:], menus[-2:], strict=True):
        assert len(items) == 1 and not menu
        assert DRAFT_FORMAT in items[0]["content"][-2]["text"]
        assert not any(s in dump(items) for s in ("PRIOR_REQUEST", "ACCOUNT_MEMORY", "확인할 초안"))
    saved = act(c, "save", title="검토한 스킬", prompt="확인 후 저장").json()
    assert saved["audience"] == "private" and not saved["attachments"]
    assert first["id"] not in dump(saved) and "확인할 초안" not in dump(saved)


def test_studio_requires_fresh_approved_transfer_and_correct_scope(browsers, site):
    c = browsers()
    register(c)
    doc = upload(c, "template.txt", "TEMPLATE_ONLY")
    payload = request(files=[doc], roles=["template"])
    for patch, status in [
        (dict(approve=False), 403), (dict(auto_tools=False), 400), (dict(use_attached=False), 400),
        (dict(parent="T1"), 400), (dict(retry_of="T1"), 400), (dict(target="T1"), 400),
        (dict(web=True), 400), (dict(history=True), 400), (dict(correction=True), 400),
        (dict(writing_mode="auto"), 400), (dict(writing_mode="off"), 400),
        (dict(onedit=compose(draft="request", roles="template")), 400),
        (dict(onedit=compose(studio="control", turns=[])), 422),
        (dict(onedit=compose(studio="test", prompt="내용", skills=[])), 422),
        (dict(onedit=compose(studio="save")), 422),
    ]:
        assert c.post(RUN, json=payload | patch).status_code == status, patch
    c.put(f"{LUNA}/files/{doc}/permission", json={"enabled": False}).raise_for_status()
    assert c.post(RUN, json=payload).status_code == 403
    assert not site.models[0].inputs and not c.get(LUNA + "/chats").json()
    c.put(f"{LUNA}/files/{doc}/permission", json={"enabled": True}).raise_for_status()
    completed(c, payload)
    assert "TEMPLATE_ONLY" in dump(site.models[0].inputs[-1])
