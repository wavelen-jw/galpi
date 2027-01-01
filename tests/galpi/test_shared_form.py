"""Explicit output forms use the skill grant, never the creator's source grant."""
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi import HTTPException

from galpi.backend.store import digest
from galpi.onedit import skill_form, reading, review, share_form, template_fill
from galpi.onedit.policy import Session
from tests.core.test_app import send
from tests.galpi.test_accounts import SECOND, browsers
from tests.galpi.test_onedit import LOCAL
from tests.galpi.test_personal_skills import act, member, pin
from tests.galpi.test_projection import package
from tests.galpi.test_studio_notebook import PUBLIC, checkpoint, snapshot
from tests.galpi.test_tool_market import account, four, find, market, publish
from tests.galpi.test_website import LUNA, site
from tests.galpi.test_writing import compose


def call(c, name, **fields):
    return c.post(LUNA+"/onedit/"+name, json=fields)


def prepare(c):
    data = reading.render("고정 문구\n이전 제목\n담당자 old@example.org")
    source = c.post(LUNA+"/files",content=data,headers={"x-filename":"private.hwpx"}).json()["id"]
    template = call(c,"template-add",source=source,method="document",workspace="").json()
    layout = dict(handle=template["handle"],sha256=digest(data),slots={"P0_1":"제목","P0_2":"본문"},
                  properties={"P0_2":{"missing":"original","prefix":"· "}})
    revision = checkpoint(c, dict(snapshot(),layoutMap=layout))
    original = act(c, "save", studioRevision=revision, **PUBLIC).json()
    assert original["hasLayout"] and not original.get("sharedForm")
    check = call(c,"template-share-review",**pin(original))
    assert check.status_code == 200, check.text[:300]
    assert "이전 제목" not in check.text and "old@example.org" not in check.text
    assert check.json()["fixed"] == "고정 문구"
    return original, check.json()["meta"], template


def run(reader, site, skill):
    cid = reader.post(LUNA+"/chats").json()["id"]
    answer = "# 새 제목\n\n새 문구"
    site.models[0].replies = [answer]
    turn = send(reader, LUNA+"/chats/"+cid, "현장 업무 안내", onedit=compose(**pin(skill)))
    assert "고정 문구" not in str(site.models[0].inputs[-1])
    owner = member(reader)
    owner.organizations = reader.web.connectors.organizations
    owner.organization = owner.organizations[account(reader)]
    s = Session(owner, cid, 0, "", "", connected=True, current=LOCAL)
    store = reader.web.work.state.store
    args = dict(sessionId=s.sid, kind="open", sharedForm=True, title="새 안내", binding=LOCAL, turn=turn,
                hash=digest(answer.encode()))
    with store.db() as db:
        plan = review.plan(store, db, s, args)
        assert plan["mapping"]["filled"] == ["제목", "본문"]
        out = template_fill.download(store, db, s, plan)
        text = ZipFile(BytesIO(out.body)).read("Contents/section0.xml").decode()
        assert all(t in text for t in ("고정 문구", "새 제목", "· 새 문구"))
        assert "이전 제목" not in text and "old@example.org" not in text
    return s, plan


def test_direct_requires_review_and_grant_until_open(four, site):
    owner, reader, outside, admin = four
    original, form, template = prepare(owner)
    args = dict(PUBLIC, **pin(original), audience="people", emails=[SECOND])
    assert act(owner,"save",**args,sharedFormId="0"*64).status_code == 409
    shared = act(owner,"save",**args,sharedFormId=form["id"]).json()
    assert shared["sharedForm"] == form
    assert call(reader, "template-share-review",**pin(shared)).status_code == 403
    assert not find(outside, shared["key"])
    assert "sharedForm" not in act(reader,"copy",**pin(shared)).json()
    call(owner, "template-remove",handle=template["handle"]).raise_for_status()
    s, plan = run(reader, site, shared)
    private = act(owner,"save",**pin(shared),**PUBLIC)
    private.raise_for_status()
    with reader.web.db() as db:
        with pytest.raises(HTTPException):
            template_fill.download(reader.web.work.state.store, db, s, plan)
        assert not db.execute("SELECT * FROM galpi_skill_forms WHERE skill=?", (shared["key"],)).fetchone()


def test_prune_does_not_parse_other_account_settings_as_json(four):
    owner, *_ = four
    original, form, _ = prepare(owner)
    key = original["key"]
    with owner.web.db() as db:
        db.execute("INSERT INTO settings(name,value) VALUES (?,?)",
                   ("galpi.skill.market.unrelated", "plain text"))
        db.execute("INSERT INTO settings(name,value) VALUES (?,?)", ("locale-test", "ko-KR"))
    shared = act(owner, "save", **pin(original), **PUBLIC, sharedFormId=form["id"]).json()
    assert shared["sharedForm"] == form
    with owner.web.db() as db:
        db.execute("SET LOCAL enable_indexscan=off")
        db.execute("SET LOCAL enable_bitmapscan=off")
        skill_form.prune(db, key)
        assert db.execute("SELECT id FROM galpi_skill_forms WHERE skill=?", (key,)).fetchone()[0] == form["id"]
        db.execute("DELETE FROM settings WHERE name=?", ("galpi.skill.market." + key,))
        skill_form.prune(db, key)
        assert not db.execute("SELECT 1 FROM galpi_skill_forms WHERE skill=?", (key,)).fetchone()
        assert db.execute("SELECT value FROM settings WHERE name='locale-test'").fetchone()[0] == "ko-KR"


def test_market_grant_only_for_inspected_pin(four, site):
    owner, reader, outside, admin = four
    original, form, template = prepare(owner)
    shared = act(owner,"save",**pin(original),**PUBLIC,sharedFormId=form["id"]).json()
    key = shared["key"]
    market(admin, "approval", approval=True, ops=True)
    item = find(owner, key)
    assert item["sharedForm"] == form
    publish(owner, item, status=409)
    publish(owner, item, sharedFormId=form["id"])
    assert not find(reader, key)
    pending = find(admin, key, ops=True)
    result = market(admin, "inspect", pending, ops=True)
    assert result["sharedForm"]["fixed"] == "고정 문구"
    for secret in ("old@example.org", "private.hwpx", template["handle"], "이전 제목"):
        assert secret not in str(result)
    market(admin, "approve", pending, ops=True, reviewToken=result["reviewToken"])
    assert not find(outside, key)
    # Editing the original cannot change or remove the approved form.
    latest = act(owner,"save",**pin(shared),**PUBLIC).json()
    assert not latest.get("sharedForm")
    publish(owner, find(owner,key))
    pending = find(admin, key, ops=True)
    assert "sharedForm" not in market(admin, "inspect", pending, ops=True)
    assert find(reader,key)["sharedForm"] == form
    s, plan = run(reader, site, shared)
    market(admin, "reject", pending, ops=True)
    assert find(reader,key)["sharedForm"] == form
    market(owner, "stop", find(owner,key))
    with reader.web.db() as db:
        with pytest.raises(HTTPException):
            template_fill.download(reader.web.work.state.store, db, s, plan)
        assert not db.execute("SELECT * FROM galpi_skill_forms WHERE skill=?", (key,)).fetchone()


@pytest.mark.parametrize("unsafe", ["<memo/>", "<hiddenComment/>", "<trackChange/>",
                                      '<pic href="https://example.org/image"/>',
                                      '<img binaryItemIDRef="file:///private.png"/>', "<t>test@example.org</t>"])
def test_risky_static_content_is_not_packaged(unsafe):
    raw = package("<p><run><t>수정 대상</t></run></p><p><run>"+unsafe+"</run></p>")
    with pytest.raises(HTTPException):
        share_form.prepare(raw, dict(slots={"P0_0":"본문"}))


def test_rdf_class_identifiers_do_not_enable_file_links():
    classes = '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">' \
              '<rdf:type rdf:resource="http://www.hancom.co.kr/hwpml/2016/meta/pkg#HeaderFile"/></rdf:RDF>'

    def clean(value):
        return share_form._clean_xml("META-INF/container.rdf", value.encode(), {}, [], set())

    assert b"#HeaderFile" in clean(classes)
    for unsafe in (classes.replace("www.hancom.co.kr", "example.org"),
                   classes.replace("rdf:type", "rdf:hasPart"), classes.replace("rdf:resource", "href")):
        with pytest.raises(HTTPException):
            clean(unsafe)


def test_static_copy_has_only_reviewed_text_and_images():
    from PIL import Image, PngImagePlugin
    image = BytesIO()
    notes = PngImagePlugin.PngInfo()
    notes.add_text("Creator", "private image metadata")
    Image.new("RGB", (32, 16), "green").save(image, format="PNG", pnginfo=notes)
    raw = BytesIO()
    with ZipFile(raw, "w") as z:
        z.comment = b"private archive note"
        z.writestr("Contents/header.xml", "<header/>")
        z.writestr("Contents/content.hpf", '<package><meta>private creator</meta>'
                   '<manifest><item id="logo" href="BinData/image01.png"/></manifest></package>')
        z.writestr("Preview/PrvText.txt", "private thumbnail")
        z.writestr("Contents/section0.xml", "<section><!--private annotation-->"
                   "<p><run><t>공통 제목</t></run></p><p><run><t>private input</t></run></p>"
                   '<p><run><pic><img binaryItemIDRef="logo"/></pic></run></p></section>')
        z.writestr("BinData/image01.png", image.getvalue())
    data, layout, checked = share_form.prepare(raw.getvalue(), {"slots":{"P0_1":"본문"}})
    assert [s.startswith("data:image/png;base64,") for s in checked["images"]] == [True]
    assert skill_form.review_copy(data, layout) == {k:v for k,v in checked.items() if k != "meta"}
    with ZipFile(BytesIO(data)) as z:
        assert not z.comment
        assert not any(b"private" in z.read(n) for n in z.namelist())
        assert "Preview/PrvText.txt" not in z.namelist()
    # Only permitted, already reviewed fields survive generation.
    generated, summary = template_fill.render(data, "# 공통 제목\n\n공개 본문", **layout)
    assert summary["filled"] == ["본문"]
    with ZipFile(BytesIO(generated)) as z:
        assert "공개 본문" in z.read("Contents/section0.xml").decode()


def test_first_position_preserves_section_settings_and_visible_text_style():
    import lxml.etree as etree
    from galpi.onedit import layout_map

    raw = package('<p><run charPrIDRef="1"><secPr/><ctrl><colPr colCount="1"/></ctrl></run>'
                  '<run charPrIDRef="2"><t>지난 문구</t></run></p>'
                  '<p><run><t>기타</t></run></p>')
    layout = dict(slots={"P0_0":"본문"})
    raw, mapping, info = share_form.prepare(raw, layout)
    assert info["fixed"] == "기타"
    out, _ = template_fill.render(raw, "# 제목\n\n내용1\n내용2", **mapping)
    root = etree.fromstring(ZipFile(BytesIO(out)).read("Contents/section0.xml"))
    for tag in ("secPr", "colPr"):
        assert len(root.findall(".//"+tag)) == 1
    assert [(t.text,t.getparent().get("charPrIDRef")) for t in root.iter("t")][:2] == [("내용1","2"),("내용2","2")]
    # Missing values may clear the text, never remove the section.
    raw, _ = template_fill.render(raw, "# 새 제목", slots={"P0_0":"본문","P0_1":"제목"},
                                   properties={"P0_0":{"missing":"remove"}})
    assert b"<secPr" in ZipFile(BytesIO(raw)).read("Contents/section0.xml")
    for other in ("<ctrl><fieldBegin type='HYPERLINK'/></ctrl>", "<pic/>", "<tbl/>"):
        doc = etree.fromstring("<section><p><run><secPr/>"+other+"<t>실명</t></run></p></section>")
        assert not list(layout_map.targets(doc, 0))


def test_transfer_approved_form_without_source_or_private_map(four, site):
    from tests.galpi.test_market_governance import transfer
    owner, successor, _, admin = four
    original, form, template = prepare(owner)
    shared = act(owner, "save", **pin(original), **PUBLIC, sharedFormId=form["id"]).json()
    key = shared["key"]
    publish(owner, find(owner, key), sharedFormId=form["id"])
    assert call(successor, "template-share-current", **pin(shared)).status_code == 403
    with owner.web.db() as db:
        db.execute("INSERT INTO settings VALUES(?,?)", ("work.suspended."+account(owner), "1"))
    transfer(admin, successor, key)
    assigned = act(successor, "get", key=key).json()
    assert assigned["owned"] and not assigned.get("hasLayout")
    assert assigned["sharedForm"] == form
    check = call(successor,"template-share-current", **pin(assigned))
    assert check.json()["fixed"] == "고정 문구"
    assert template["handle"] not in check.text
    run(successor, site, assigned)
    with owner.web.db() as db:
        db.execute("DELETE FROM settings WHERE name=?", ("work.suspended."+account(owner),))
    retained = next(k for k in act(owner,"list").json()["items"] if k["owned"])
    assert retained["key"] != key and retained["sharedForm"] == form
    assert retained["key"] in call(owner,"templates",workspace="").json()[0]["bindings"]


def test_excluded_picture_consent_is_bound_to_the_actual_shared_copy(four, site, monkeypatch):
    from tests.galpi.test_shared_form_privacy import package as pictures, LAYOUT
    from base64 import b64decode
    from PIL import Image

    owner, reader, outside, _ = four
    data = pictures()
    source = owner.post(LUNA+"/files", content=data, headers={"x-filename": "private.hwpx"})
    source.raise_for_status()
    template = call(owner, "template-add", source=source.json()["id"], method="document", workspace="").json()
    layout = dict(LAYOUT, handle=template["handle"], sha256=digest(data))
    rev = checkpoint(owner, dict(snapshot(), layoutMap=layout))
    original = act(owner, "save", studioRevision=rev, **PUBLIC).json()
    monkeypatch.setattr("galpi.onedit.share_form.EDITOR_TOTAL_PIXELS", 601)
    full = call(owner, "template-share-review", **pin(original)).json()
    assert full["overLimitPixels"] == [600, 600]
    assert act(owner, "save", **PUBLIC, **pin(original), sharedFormId=full["meta"]["id"]).status_code == 413
    redacted = call(owner, "template-share-review", **pin(original), exclude=[0]).json()
    assert "overLimitPixels" not in redacted
    assert full["meta"] != redacted["meta"] and redacted["excluded"] == [0]
    args = dict(PUBLIC, **pin(original), audience="people", emails=[SECOND], sharedFormId=redacted["meta"]["id"])
    assert act(owner, "save", **args).status_code == 409
    assert act(owner, "save", **args, sharedFormExclude=[1]).status_code == 409
    assert act(owner, "save", **args, sharedFormExclude=[True]).status_code == 422
    saved = act(owner, "save", **args, sharedFormExclude=[0])
    saved.raise_for_status()
    approved = saved.json()
    review_copy = call(owner, "template-share-current", **pin(approved)).json()
    assert "excluded" not in review_copy and review_copy["images"] == redacted["images"]
    with Image.open(BytesIO(b64decode(review_copy["images"][0].split(",")[1]))) as image:
        assert image.getchannel("A").getbbox() is None
    result = act(reader, "get", key=approved["key"])
    result.raise_for_status()
    assert result.json()["sharedForm"] == redacted["meta"]
    assert all(key not in result.text for key in ("sharedFormExclude", "Private", "private.hwpx", template["handle"]))
    assert call(reader, "template-share-current", **pin(approved)).status_code == 403
    assert act(outside, "get", key=approved["key"]).status_code == 403
    view = dict(**pin(approved), index=0, formId=redacted["meta"]["id"], exclude=None)
    for who in (reader, outside):
        assert call(who, "template-share-picture", **view).status_code == 403
    for excluded in (None, [0]):
        shot = call(owner, "template-share-picture", **dict(view, exclude=excluded))
        assert shot.headers["content-type"] == "image/png" and "no-store" in shot.headers["cache-control"]
        assert Image.open(BytesIO(shot.content)).getchannel("A").getbbox() is None
    assert call(owner, "template-share-picture", **dict(view, exclude=[])).status_code == 409
    assert call(owner, "template-share-picture", **dict(view, index=-1)).status_code == 422
    assert call(owner, "template-share-picture", **dict(view, index=2)).status_code == 422
