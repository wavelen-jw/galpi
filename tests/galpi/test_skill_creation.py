"""End-to-end draft generation with synthetic input and recording providers."""
import pytest

from galpi.backend.store import dump
from galpi.writing import DRAFT_FORMAT
from galpi.writing.personal import MAX_MATERIALS
from tests.core.test_app import send
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_onedit import api, isolated, post
from tests.galpi.test_personal_skills import act, upload
from tests.galpi.test_website import LUNA, _menus, _thread, site
from tests.galpi.test_writing import compose, doc


def test_request_draft_preserves_only_explicit_sources_and_roles(api):
    menus = _menus(api.model)
    prior = doc(api, "private.txt", "PRIOR_DOCUMENT")
    send(api, api.chat, "PRIOR_QUESTION", files=[prior])
    api.put("/api/memories/new", json=dict(body="OTHER_MEMORY", scope="global", confirmed=True)).raise_for_status()
    post(api, "personal-save", title="작업 정리", prompt="UNRELATED_SKILL").raise_for_status()
    example = doc(api, "example.txt", "EXAMPLE_TEXT")
    reference = doc(api, "reference.txt", "REFERENCE_TEXT")
    template = doc(api, "template.txt", "TEMPLATE_TEXT")
    files = [example, reference, template]
    spec = dict(draft="request", roles="example,knowledge,template")
    api.model.replies = [action("read", "outside", source=prior, start=1, count=1), "검토용 초안"]
    tid = send(api, api.chat, "작업 정리 방법을 스킬로 만들어 줘.", files=files, onedit=compose(**spec))
    text = dump(api.model.inputs[-2:])
    assert not any(s in text for s in ("PRIOR_DOCUMENT", "PRIOR_QUESTION", "OTHER_MEMORY", "UNRELATED_SKILL"))
    assert all(s in text for s in ("EXAMPLE_TEXT", "REFERENCE_TEXT", "TEMPLATE_TEXT"))
    assert result(api.model, "outside")["error"] == "current_attachments_only"
    assert menus[-2] == ["read"]
    guide = api.model.inputs[-2][-1]["content"][-2]["text"]
    assert DRAFT_FORMAT in guide
    for sid, role in zip(files, ["모범 사례", "지식 자료", "출력 서식"], strict=True):
        assert f"{sid} · {role}" in guide
    turn = api.get(api.chat).json()["turns"][-1]
    assert turn["receipts"][-1]["writingSkill"] == dict(kind="draft", **spec)
    assert len(post(api, "personal-list").json()["items"]) == 1
    api.put("/api/files/" + reference + "/permission", json={"enabled": False}).raise_for_status()
    assert post(api, "writing-save", turn=tid, markdown="검토한 내용").status_code == 403
    assert api.post(api.chat + "/send", json=dict(approve=True, text="초안", parent=tid, files=files,
                                                    onedit=compose(**spec))).status_code == 403


def test_request_draft_validates_materials_before_model_access(api):
    files = [doc(api, f"sample-{i}.txt", f"material {i}") for i in range(MAX_MATERIALS + 1)]
    for ids, spec in [
        ([], dict(roles="template")),
        (files[:1], {}),
        (files[:1], dict(roles="unknown")),
        (files[:1], dict(roles="template,knowledge")),
        (files[:1], dict(roles="template", source=files[1])),
        (files[:2], dict(roles="template")),
        (files[:2], dict(roles=["template", "example"])),
        (files, dict(roles=",".join(["template"] * len(files)))),
    ]:
        request = dict(approve=True, text="초안", files=ids, onedit=compose(draft="request", **spec))
        assert api.post(api.chat + "/send", json=request).status_code == 422
    foreign = api.post("/api/files", content=b"other",
                       headers={"x-filename":"other.txt", "Authorization":api.other}).json()["id"]
    request = dict(approve=True, text="초안", files=[foreign], onedit=compose(draft="request", roles="knowledge"))
    assert api.post(api.chat + "/send", json=request).status_code == 404
    assert not api.get(api.chat).json()["turns"] and not api.model.inputs
    send(api, api.chat, "초안", files=files[:-1],
         onedit=compose(draft="request", roles=",".join(["knowledge"] * MAX_MATERIALS)))
    assert len(api.model.inputs) == 1


@pytest.mark.parametrize("model", ["luna", "solar"])
def test_member_draft_with_no_files_and_retry_stay_private(browsers, site, model):
    c = browsers()
    register(c)
    path = _thread(c)
    provider = site.models[0 if model == "luna" else 1]
    menus = _menus(provider)
    say(c, path, model, "PRIOR_REQUEST")
    assert c.put(LUNA+"/memories/new", json=dict(body="ACCOUNT_MEMORY", scope="global", confirmed=True)).is_success
    provider.replies = ["# 제안\n사용 시점: 업무 설명\n\n## 지침\n확인할 초안"]
    spec = compose(draft="request")
    text = "반복하는 업무에 쓸 지침을 만들어 줘."
    tid = say(c, path, model, text, onedit=spec)
    receipt = c.get(path).json()["turns"][-1]["receipts"][-1]
    assert receipt["currentOnly"] and receipt["writingSkill"] == dict(kind="draft", draft="request")
    assert not act(c, "list").json()["items"]
    say(c, path, model, text, retry_of=tid, current_only=True, onedit=spec)
    for items, menu in zip(provider.inputs[-2:], menus[-2:], strict=True):
        assert len(items) == 1 and not menu
        assert DRAFT_FORMAT in items[0]["content"][-2]["text"]
        assert "PRIOR_REQUEST" not in dump(items) and "ACCOUNT_MEMORY" not in dump(items)
    saved = act(c, "save", title="검토한 스킬", prompt="확인 후 저장").json()
    assert saved["audience"] == "private" and not saved["attachments"]
    assert tid not in dump(saved) and "확인할 초안" not in dump(saved)


def test_member_request_draft_keeps_attachment_consent_and_order(browsers, site):
    c = browsers()
    register(c)
    path = _thread(c)
    prompt = "이번 첨부 파일만 사용해 초안을 만들어 줘."
    template = upload(c, "template.txt", "TEMPLATE_ONLY")
    example = upload(c, "done.txt", "EXAMPLE_ONLY")
    upload(c, "unused.txt", "OTHER_SOURCE")
    args = dict(files=[example, template], onedit=compose(draft="request", roles="example,template"))
    request = dict(**args, model="luna", text=prompt, auto_tools=True, use_attached=True)
    assert c.post(path + "/send", json=request).status_code == 403
    assert c.put(f"{LUNA}/files/{example}/permission", json={"enabled": False}).is_success
    assert c.post(path + "/send", json=dict(**request, approve=True)).status_code == 403
    assert not site.models[0].inputs
    assert c.put(f"{LUNA}/files/{example}/permission", json={"enabled": True}).is_success
    say(c, path, "luna", prompt, **args)
    items = site.models[0].inputs[-1]
    guide = items[-1]["content"][-2]["text"]
    assert f"{example} · 모범 사례" in guide and f"{template} · 출력 서식" in guide
    assert "OTHER_SOURCE" not in dump(items)
    assert c.get(path).json()["turns"][-1]["receipts"][-1]["currentOnly"]
