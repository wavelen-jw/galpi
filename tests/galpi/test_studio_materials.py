"""Studio previews use the same attachment editions and selected text as manual use."""
from galpi.backend.store import dump
from galpi.writing import personal, semantic
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_skill_creation import RUN, completed, request
from tests.galpi.test_skill_passages import _encoder
from tests.galpi.test_website import LUNA, _thread, site
from tests.galpi.test_writing import compose

QUESTION = "얼마나 보상받나요?"
PROMPT = "근거를 밝히고 답합니다."


def preview(**links):
    return dict(request(text=QUESTION, model="solar"),
                onedit=compose(studio="test", prompt=PROMPT, **links))


def manual(c, item, files=()):
    path = _thread(c)
    say(c, path, "solar", QUESTION, onedit=compose(**pin(item)), files=list(files))
    return c.get(path).json()["turns"][-1]["receipts"][-1]["writingSkill"]["deliveredSha256"]


def test_linked_pending_preview_and_manual_share_guide_and_keep_test_files_separate(browsers, site, monkeypatch):
    c = browsers()
    register(c)
    registered = act(c, "list").json()["items"]
    text = "\n".join(f"머리말 {i}" for i in range(600)) + "\n" + "본문" * 3000 + "배상액은 38만원"
    doc = upload(c, "manual.txt", text)
    form = upload(c, "form.txt", "FORM_FIELD")
    sample = upload(c, "sample.txt", "EXAMPLE_STYLE")
    test = upload(c, "question.txt", "TEST_DOCUMENT")
    links = [dict(source=doc, role="knowledge"), dict(source=form, role="template"),
             dict(source=sample, role="example")]
    _encoder(monkeypatch, site, lambda *args: None)
    model = site.models[1]
    payload = dict(preview(attachments=links), files=[test])
    control = completed(c, dict(payload, onedit=compose(studio="control")))
    assert "materials" not in control["receipts"][-1]["writingSkill"]
    assert "TEST_DOCUMENT" in dump(model.inputs[-1])
    assert all(x not in dump(model.inputs[-1]) for x in (PROMPT, "FORM_FIELD", "EXAMPLE_STYLE", "배상액"))
    model.replies = [action("read", "outside", source=doc, start=1, count=1), "답"]
    turn = completed(c, payload)
    proof = turn["receipts"][-1]["writingSkill"]
    guide = model.inputs[-2][-1]["content"][-2]["text"]
    assert "TEST_DOCUMENT" in dump(model.inputs[-2])
    assert "배상액은 38만원" in guide and "머리말" not in guide
    assert result(model, "outside")["error"] == "current_attachments_only"
    assert {r["role"] for r in proof["materials"]} == {"knowledge", "template", "example"}
    assert all(r["name"] and r["location"] and r["excerpt"] in guide for r in proof["materials"])
    assert act(c, "list").json()["items"] == registered
    saved = act(c, "save", title="상담", prompt=PROMPT, attachments=links).json()
    assert manual(c, saved, [test]) == proof["deliveredSha256"]
    assert model.inputs[-1][-1]["content"][-2]["text"] == guide
    existing = completed(c, preview(existing=pin(saved)))["receipts"][-1]["writingSkill"]
    assert existing == proof


def test_preview_owned_copy_does_not_require_or_leak_the_original(browsers, site, monkeypatch):
    owner, c = browsers(), browsers()
    register(owner)
    register(c, SECOND)
    doc = upload(owner, "manual.txt", "공개 배상액 3만원")
    private = upload(owner, "private.txt", "PRIVATE 배상액 10만원")
    shared = act(owner, "save", title="상담", prompt="OLD", audience="people", emails=[SECOND],
                 attachments=[dict(source=doc, role="knowledge", share=True),
                              dict(source=private, role="knowledge")]).json()
    assert c.post(RUN, json=preview(existing=pin(shared))).status_code == 403
    assert c.post(RUN, json=preview(attachments=[dict(source=doc, role="knowledge")])).status_code == 403
    copy = act(c, "copy", **pin(shared)).json()
    owner.delete(LUNA + "/files/" + doc).raise_for_status()
    _encoder(monkeypatch, site, lambda *args: None)
    proof = completed(c, preview(existing=pin(copy)))["receipts"][-1]["writingSkill"]
    piece, = proof["materials"]
    assert piece["name"] == "manual.txt" and piece["location"].startswith("사본")
    assert "배상액 3만원" in piece["excerpt"]
    assert not any(x in dump([proof, site.models[1].inputs]) for x in ("PRIVATE", "OLD", doc, shared["key"]))
    asset, = copy["attachments"]
    edited = act(c, "save", **pin(copy), title="변경", prompt=PROMPT,
                 attachments=[dict(id=asset["id"], role=asset["role"])]).json()
    assert manual(c, edited) == proof["deliveredSha256"]
    assert c.post(RUN, json=preview(existing=pin(copy))).status_code == 409


def test_workspace_trial_allows_explicit_unscoped_links_but_not_another_workspace(browsers, site):
    c = browsers()
    register(c)
    root = upload(c, "root.txt", "ROOT_TEMPLATE")
    scoped = upload(c, "scoped.txt", "SCOPED_TEMPLATE")
    c.put(LUNA + "/files/" + scoped + "/workspace", json=dict(previous="", workspace="alpha")).raise_for_status()
    links = [dict(source=doc, role="template") for doc in (root, scoped)]
    payload = preview(attachments=links)
    assert c.post(RUN, json=dict(payload, workspace="beta")).status_code == 403
    proof = completed(c, dict(payload, workspace="alpha"))["receipts"][-1]["writingSkill"]
    assert [material["excerpt"] for material in proof["materials"]] == ["ROOT_TEMPLATE", "SCOPED_TEMPLATE"]


def test_review_contains_only_excerpts_that_fit_the_actual_guide(browsers, site, monkeypatch):
    c = browsers()
    register(c)
    example = upload(c, "example.txt", "가" * 500)
    unrelated = upload(c, "other.txt", "UNRELATED")
    links = [dict(source=example, role="example"), dict(source=unrelated, role="knowledge")]
    _encoder(monkeypatch, site, lambda *args: None)
    monkeypatch.setattr(personal, "GUIDE_LIMIT", personal.guide_cost(PROMPT, True) + 2048)
    proof = completed(c, preview(attachments=links))["receipts"][-1]["writingSkill"]
    part, = proof["materials"]
    assert part["name"] == "example.txt" and 0 < len(part["excerpt"]) < semantic.EXCERPT
    frame = site.models[1].inputs[-1][-1]["content"][-2]["text"]
    assert part["excerpt"] in frame and part["excerpt"] + "가" not in frame
    assert "UNRELATED" not in dump(site.models[1].inputs[-1])
    saved = act(c, "save", title="사례", prompt=PROMPT, attachments=links).json()
    assert manual(c, saved) == proof["deliveredSha256"]


def test_edit_trial_combines_preserved_and_new_links_in_publication_order(browsers, site):
    c = browsers()
    register(c)
    old = dict(source=upload(c, "form.txt", "FORM_FIELD"), role="template")
    new = dict(source=upload(c, "sample.txt", "EXAMPLE_STYLE"), role="example")
    item = act(c, "save", title="예시", prompt="original", attachments=[old]).json()
    trial = completed(c, preview(existing=pin(item), attachments=[new]))
    proof = trial["receipts"][-1]["writingSkill"]
    assert [p["excerpt"] for p in proof["materials"]] == ["FORM_FIELD", "EXAMPLE_STYLE"]
    retained = dict(id=item["attachments"][0]["id"], role=old["role"])
    saved = act(c, "save", **pin(item), title="예시", prompt=PROMPT, attachments=[retained, new]).json()
    assert manual(c, saved) == proof["deliveredSha256"]


def test_studio_materials_are_strict_and_rechecked_during_trial(browsers, site):
    c = browsers()
    register(c)
    doc = upload(c, "manual.txt", "PREVIEW_ONLY")
    link = dict(source=doc, role="template")
    item = act(c, "save", title="예시", prompt=PROMPT, attachments=[link]).json()
    for links in ([link, link], [dict(link, share=True)], [dict(link, role="other")], [dict(link, source="x\0")]):
        assert c.post(RUN, json=preview(attachments=links)).status_code == 422
    assert c.post(RUN, json=preview(existing=pin(item), attachments=[link])).status_code == 422
    model = site.models[1]
    assert not model.inputs
    original = model.stream

    async def withdraw(inputs, tools, final, cap):
        async for event in original(inputs, tools, final, cap):
            if event[0] == "response":
                with c.web.db() as db:
                    db.execute("UPDATE sources SET approved=0 WHERE id=?", (doc,))
            yield event

    model.stream = withdraw
    response = c.post(RUN, json=preview(attachments=[link]))
    response.raise_for_status()
    turn, = c.get(LUNA + "/chats/" + response.headers["X-Galpi-Chat"]).json()["turns"]
    assert len(model.inputs) == 1 and "PREVIEW_ONLY" in dump(model.inputs)
    assert turn["status"] == "cancelled" and "PREVIEW_ONLY" not in dump(turn["receipts"])
    assert c.post(RUN, json=preview(attachments=[link])).status_code == 403
    assert c.post(RUN, json=preview(existing=pin(item))).status_code == 403
