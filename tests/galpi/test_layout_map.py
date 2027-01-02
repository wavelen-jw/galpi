from io import BytesIO
from zipfile import ZipFile

from galpi.onedit.template_fill import render
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_website import LUNA, site
from tests.galpi.test_studio_notebook import PUBLIC, act, checkpoint, notebook, snapshot
from tests.galpi.test_projection import package
from tests.galpi.test_onedit import api, isolated, post, start, LOCAL
from tests.core.test_app import send
from galpi.backend.store import digest


def form():
    return package('<p><run><t>고정 문구</t></run></p><p><run><t>지난 제목</t></run></p>'
                   '<p><run><t>지난 내용</t></run></p><p><run><t>지난 전화번호</t></run></p>')


def test_private_link_saved_only_after_review(browsers,site):
    c, other = browsers(), browsers()
    register(c)
    register(other, SECOND)
    def call(client, op, **kw):
        return client.post(LUNA+"/onedit/"+op, json=kw)
    source = c.post(LUNA+"/files",content=form(),headers={"x-filename":"case.hwpx"}).json()["id"]
    pin = call(c,"template-add",source=source,method="document",workspace="").json()
    handle = pin["handle"]
    scan = call(c,"template-scan",handle=handle).json()
    assert call(other,"template-scan",handle=handle).status_code == 409
    page = dict(handle=handle, sha256=scan["sha256"], page=0)
    assert call(other, "template-preview", **page).status_code == 409
    assert call(c, "template-preview", **dict(page, sha256="0"*64)).status_code == 409
    assert call(c, "template-preview", **dict(page, page=-1)).status_code == 422
    assert call(c, "template-preview", **page, slots={}).status_code == 422
    assert scan["items"][1]["sample"]=="지난 제목"
    layout = dict(handle=handle,sha256=scan["sha256"],slots={"P0_1":"제목","P0_2":"본문","P0_3":"비우기"})
    state = dict(snapshot(),layoutMap=dict(layout,slots={"P0_999":"본문"}))
    rev=checkpoint(c,state)
    assert act(c,"save",studioRevision=rev,**PUBLIC).status_code == 422
    layout["properties"] = {"P0_2": {"size": "auto", "next": "split", "duplicate": "keep"}}
    state.update(layoutMap=layout)
    rev=checkpoint(c,state,revision=rev)
    saved=act(c,"save",studioRevision=rev,**PUBLIC,audience="people",emails=[SECOND])
    saved.raise_for_status()
    key=saved.json()["key"]
    assert notebook(c,"load",key=key).json()["saved"]["layoutMap"] == layout
    assert call(c,"templates",workspace="").json()[0]["bindings"][key]==layout
    assert call(other,"templates",workspace="").json()==[]
    assert handle not in act(other,"get",key=key).text
    source_pin = dict(key=key, sha256=saved.json()["sha256"])
    assert notebook(c, "load", **source_pin).json()["layoutMap"] == layout
    assert notebook(other, "load", **source_pin).status_code == 403
    call(c,"template-remove",handle=handle).raise_for_status()
    seed = notebook(c, "load", **source_pin)
    assert seed.json()["layoutUnavailable"] and handle not in seed.text
    assert call(c,"templates",workspace="").json()==[]
    status = act(c, "get", key=key).json()["layoutStatus"]
    assert not status["connected"] and status["edition"]["version"] == 1


def test_map_reuse_does_not_touch_source(api):
    raw=form()
    source=api.post("/api/files",content=raw,headers={"x-filename":"test.hwpx"}).json()["id"]
    handle=post(api,"template-add",source=source,workspace="",method="document").json()["handle"]
    layout=dict(handle=handle,sha256=digest(raw),slots={"P0_1":"제목","P0_2":"본문","P0_3":"연락처"})
    for label in ("가", "나"):
        text=f"## {label} 제목\n\n{label} 본문\n\n세부 안내"
        api.model.replies=[text]
        tid=send(api,api.chat,"문안 작성")
        sid,_=start(api)
        args=dict(sessionId=sid,kind="open",binding=LOCAL,workspace="",source=source,template=handle,
                  turn=tid,hash=digest(text.encode()),fill=True)
        assert post(api,"plan",**args,layoutMap=dict(layout,sha256="0"*64)).status_code==409
        for bad in ({"P0_4": {}}, {"P0_1": {"missing":"keep"}}, {"P0_1":{"prefix":"a\n"}}, {"P0_1":{"repeated":"force"}}, {"P0_1":{"endMark":"x"*33}}):
            assert post(api,"plan",**args,layoutMap=dict(layout,properties=bad)).status_code == 422
        layout["properties"] = {"P0_1":{"prefix":"[시험] "}}
        plan=post(api,"plan",**args,layoutMap=layout).json()
        assert plan["mapping"]["pending"] == ["연락처"]
        result=post(api,"template-open",sessionId=sid,operationId=plan["operationId"])
        xml=ZipFile(BytesIO(result.content)).read("Contents/section0.xml").decode()
        assert all(t in xml for t in ("고정 문구","[시험] "+label+" 제목",label+" 본문","세부 안내"))
        assert "지난" not in xml
    assert api.get("/api/files/"+source+"/download").content==raw


def test_body_fields_and_subtitles_not_carried_over():
    raw=package('<p><run><t>예전 제목</t></run></p><p><run><t>- 부제</t></run></p>'
                '<p><run charPrIDRef="2"><t>기사</t></run></p>'
                '<p><run charPrIDRef="3"><t>&gt;&gt; 이전 강조</t></run></p>'
                '<p><run><t>이전 부서</t></run></p>')
    slots={f"P0_{i}":v for i,v in enumerate(("제목","부제","본문","본문","담당부서"))}
    new, summary = render(raw, "## 행사\n- 소개\n\n첫 문단\n\n둘째 문단\n\n담당부서: 공방팀", slots=slots)
    xml=ZipFile(BytesIO(new)).read("Contents/section0.xml").decode()
    assert "이전" not in xml and "- 소개" in xml and xml.count("공방팀")==1
    assert '<run charPrIDRef="2"><t>둘째 문단' in xml
    assert summary["mapped"] and not summary["pending"]


def test_native_preview_member_pages_with_repeated_cell_text(browsers, site, tmp_path, monkeypatch):
    """Render a fresh synthetic two-page template on the local Onedit build."""
    from pathlib import Path
    from shutil import which
    import subprocess
    import pytest
    from galpi.onedit import weekly

    runtime = Path(__file__).resolve().parents[2]/".onedit/current/runtime/assets"
    if not runtime.is_dir() or not which("node") or not which("prlimit"):
        pytest.skip("Requires the local Onedit engine and Node worker")
    assets = {"/"+p.name:p.read_bytes() for p in runtime.glob("*-rhwp*") if p.is_file()}
    install = weekly._engine
    monkeypatch.setattr(weekly, "_engine", lambda _, root: install(assets, root))
    install(assets, tmp_path)
    subprocess.run([which("node"), "--input-type=module", "-e", """
        import {readFileSync,writeFileSync} from "node:fs";
        import {HwpDocument,initSync} from "./engine.mjs";
        initSync({module:readFileSync("engine.wasm")});
        const d=HwpDocument.createEmpty();
        d.createBlankDocument();
        d.insertText(0,0,0,"표 테스트");
        d.splitParagraph(0,0,d.getParagraphLength(0,0));
        d.createTable(0,1,0,1,2);
        for(const col of [0,1]) d.insertTextInCell(0,1,0,col,0,0,"같은 문구");
        d.splitParagraph(0,1,d.getParagraphLength(0,1));
        d.insertText(0,2,0,"다음 쪽");
        d.markExplicitPageBreak(0,2);
        writeFileSync("seed.hwpx",d.exportHwpx());
        d.free();
    """], cwd=tmp_path, check=True, timeout=20)
    raw = (tmp_path/"seed.hwpx").read_bytes()
    c = browsers()
    register(c)
    source = c.post(LUNA+"/files",content=raw,headers={"x-filename":"case.hwpx"}).json()["id"]
    def post(op, **args):
        result = c.post(LUNA+"/onedit/template-"+op, json=args)
        result.raise_for_status()
        return result
    handle = post("add",source=source,workspace="",method="document").json()["handle"]
    items = post("scan",handle=handle).json()["items"]
    cells = [x["id"] for x in items if x["sample"]=="같은 문구"]
    assert len(cells)==2
    for page in [0,1]:
        response = post("preview",handle=handle,sha256=digest(raw),page=page)
        assert "no-store" in response.headers["cache-control"]
        data = response.json()
        assert data["count"]==2 and data["page"]==page and data["svg"]
        boxes = {line["id"]:line for line in data["lines"]}
        if page==0:
            assert boxes[cells[0]]["x"] < boxes[cells[1]]["x"]
        else:
            assert not set(cells).intersection(boxes)
            assert items[-1]["id"] in boxes
    assert c.get(LUNA+"/files/"+source+"/download").content==raw


def test_repeated_cell_releases_only_removed_line_height():
    from lxml import etree
    raw = package('<p><run><tbl colCnt="1"><sz heightRelTo="ABSOLUTE" height="5000" protect="0"/>'
                  '<tr><tc><cellAddr rowAddr="0" colAddr="0"/><cellSpan rowSpan="1"/><cellSz height="5000"/>'
                  '<subList><p><run><t>첫째</t></run></p><p><run><t>둘째</t></run>'
                  '<linesegarray><lineseg vertsize="1000" spacing="300"/></linesegarray></p></subList>'
                  '</tc></tr></tbl></run><linesegarray/></p>')
    for body, height in (("새 안내","3700"), ("새 안내\n추가","5000"), ("첫 줄\n두 줄\n세 줄","5000")):
        data, _ = render(raw, "## 공지\n\n"+body, slots={"P0_1":"본문","P0_2":"본문"})
        root = etree.fromstring(ZipFile(BytesIO(data)).read("Contents/section0.xml"))
        assert root.find(".//sz").get("height")==root.find(".//cellSz").get("height")==height
        assert [x.text for x in root.findall(".//t")]==body.splitlines()


def test_shrinking_field_keeps_paired_marker_and_explicit_breaks():
    from lxml import etree
    for attrs, ref, count in [("", "1", 1), ('columnBreak="1"', "1", 2),
                              ('pageBreak="1"', "1", 2), ("", "2", 2)]:
        raw = package('<p><run><ctrl><fieldBegin type="CLICK_HERE" editable="1" id="1"/></ctrl>'
                      '<t>첫째</t></run></p><p '+attrs+'><run><t>둘째</t><ctrl>'
                      '<fieldEnd beginIDRef="'+ref+'"/></ctrl></run></p>')
        data, _ = render(raw,"## 공지\n\n안내",slots={"P0_0":"본문","P0_1":"본문"})
        root = etree.fromstring(ZipFile(BytesIO(data)).read("Contents/section0.xml"))
        assert len(root.findall("p"))==count
        assert len(root.findall(".//fieldEnd"))==len(root.findall(".//fieldBegin"))==1
        assert "".join(root.itertext())=="안내"


def test_contact_wrapper_follows_original_slot():
    for old, new, expected in [("(000-000-0000)", "000-123-1234", "(000-123-1234)"),
                               ("000-000-0000", "000-123-1234", "000-123-1234"),
                               ("(000-000-0000)", "(000-123-1234)", "(000-123-1234)")]:
        raw = package("<p><run><t>"+old+"</t></run></p>")
        data, _ = render(raw,"문의: "+new,slots={"P0_0":"문의"})
        assert "<t>"+expected+"</t>" in ZipFile(BytesIO(data)).read("Contents/section0.xml").decode()


def test_footer_group_only_for_adjacent_short_mapped_tables():
    from lxml import etree
    from galpi.onedit.footer_group import link_footer
    header = (b'<header><paraProperties itemCnt="1"><paraPr id="0"><breakSetting keepWithNext="0"/>'
              b'</paraPr></paraProperties></header>')
    def block(content):
        return ('<p paraPrIDRef="0"><run><tbl><pos treatAsChar="1"/><sz width="45000" height="3000" '
                'widthRelTo="ABSOLUTE" heightRelTo="ABSOLUTE"/><outMargin/><tr><tc>'
                '<subList><p><run>'+content+'</run></p></subList></tc></tr></tbl></run></p>')
    for case in ("normal","unmapped","explicit","floating","large","text","missing-style","already-linked","style-break"):
        root = etree.fromstring('<sec xmlns="urn:fixture"><pagePr height="80000"><margin/></pagePr>'
                                +block('<t>선택한 값</t>')+block('<pic/>')+'</sec>')
        info, art = root.findall("{*}p")
        if case=="explicit":
            art.set("pageBreak","1")
        if case=="floating":
            art.find(".//{*}pos").set("treatAsChar","0")
        if case=="large":
            info.find(".//{*}sz").set("height","40000")
        if case=="text":
            etree.SubElement(art.find(".//{*}pic").getparent(),"{urn:fixture}t").text="본문"
        old = etree.tostring(root)
        source = {"missing-style": b"<header/>",
                  "already-linked": header.replace(b'keepWithNext="0"',b'keepWithNext="1"'),
                  "style-break": header.replace(b'keepWithNext="0"',b'pageBreakBefore="1"')}.get(case, header)
        updated = link_footer(root, set() if case=="unmapped" else {info.find(".//{*}p")}, source)
        if case!="normal":
            assert updated is None and etree.tostring(root)==old
            continue
        assert root.findall("{*}p")==[info,art]
        assert len(root.findall(".//{*}tbl"))==2
        assert info.get("paraPrIDRef")=="1" and art.get("paraPrIDRef")=="0"
        props = etree.fromstring(updated).find("paraProperties")
        assert props.get("itemCnt")=="2"
        assert [x.get("keepWithNext") for x in props.iter("breakSetting")]==["0","1"]
        assert link_footer(root, {info.find(".//{*}p")}, updated) is None


def test_event_form_properties_preserve_prose_and_partial_duplicates():
    from lxml import etree
    raw = form()
    slots = {"P0_1":"제목", "P0_2":"본문", "P0_3":"장소"}
    text = "## 제목: 설명회\n\n장소 정보\n참석 전 장소 정보 확인\n\n장소 정보\n장소: 시민관"
    rules = {"P0_1":{"label":"hide", "prefix":"[", "suffix":"]"},
             "P0_2":{"size":"fixed"}, "P0_3":{"label":"show", "headings":"장소 정보, 위치"}}

    def paragraphs():
        output, _ = render(raw, text, slots=slots, properties=rules)
        xml = etree.fromstring(ZipFile(BytesIO(output)).read("Contents/section0.xml"))
        return ["".join(p.itertext()) for p in xml.iter("{*}p")]

    assert paragraphs()[1:] == ["[설명회]", "장소 정보 참석 전 장소 정보 확인", "장소: 시민관"]
    rules["P0_3"]["duplicate"] = "keep"
    assert paragraphs()[2].endswith("장소 정보 장소: 시민관")
    rules["P0_2"]["size"] = "auto"
    assert paragraphs()[1:-1] == ["[설명회]", "장소 정보", "참석 전 장소 정보 확인", "장소 정보", "장소: 시민관"]
    slots["P0_1"] = "일시"
    text = "## 일정\n\n내용\n위치\n일시: 5월\n장소: 시민관"
    rules["P0_1"]["headings"] = "위치"
    assert "일시: 5월" not in paragraphs()[2:-1]
    assert paragraphs()[2:-1] == ["내용","위치","장소: 시민관"]


def test_optional_field_explicit_retention_and_safe_removal():
    from lxml import etree
    for mode, count, old in (("blank",4,False), ("original",4,True), ("remove",3,False)):
        output, info = render(form(), "## 행사", slots={"P0_1":"제목","P0_3":"문의"},
                              properties={"P0_3":{"missing":mode}})
        xml = etree.fromstring(ZipFile(BytesIO(output)).read("Contents/section0.xml"))
        assert len(xml.findall("{*}p")) == count
        assert ("지난 전화번호" in "".join(xml.itertext())) == old
        assert info.get("retained", []) == (["문의"] if old else [])


def test_explicit_native_link_and_unlink_respect_breaks():
    from lxml import etree
    from galpi.onedit.footer_group import apply_links
    header = b'<header><paraProperties itemCnt="1"><paraPr id="0"><breakSetting keepWithNext="0"/></paraPr></paraProperties></header>'
    root = etree.fromstring('<sec><p paraPrIDRef="0"/><p paraPrIDRef="0"/><p paraPrIDRef="0" pageBreak="1"/></sec>')
    first, second, third = root
    linked = apply_links(root, set(), header, {first:"link", second:"link"}, False)
    assert [p.get("paraPrIDRef") for p in root] == ["1","0","0"]
    assert etree.fromstring(linked).findall(".//breakSetting")[-1].get("keepWithNext") == "1"
    split = apply_links(root, set(), linked, {first:"split"}, False)
    assert etree.fromstring(split).findall(".//breakSetting")[-1].get("keepWithNext") == "0"


def test_custom_symbol_and_literal_override():
    raw = package('<p><run><t>【기존 사업】</t></run></p>')
    for rule, expected in (({"label":"hide"}, "【도서 지원】"),
                           ({"prefix":"", "suffix":""}, "도서 지원")):
        data, _ = render(raw, "사업명: 도서 지원", slots={"P0_0":"사업명"}, properties={"P0_0":rule})
        assert "<t>"+expected+"</t>" in ZipFile(BytesIO(data)).read("Contents/section0.xml").decode()


def test_generic_tagged_dates_and_qualified_footer():
    from lxml import etree
    slots = {"P0_1": "오전", "P0_2": "본문", "P0_3": "내선"}
    text = "(오전) 10:30\n## 행사\n\n회의 진행\n총괄: 가온\n총괄 내선: 0123"
    slots["P0_0"] = "총괄"
    new, info = render(form(), text, slots=slots)
    xml = etree.fromstring(ZipFile(BytesIO(new)).read("Contents/section0.xml"))
    assert not info["pending"]
    assert ["".join(p.itertext()) for p in xml.iter("{*}p")] == ["가온", "10:30", "회의 진행", "0123"]


def test_ambiguous_fields_do_not_borrow_values():
    from galpi.onedit.layout_map import named_values
    from galpi.onedit.template_fill import fields
    slots = dict(enumerate(["오전일정", "오전장소", "총괄", "진행", "번호"]))
    sample = {"오전일정": [(None, {"sample": "(오전) 08:30"})]}
    data = fields("(오전) 10:30\n## 행사")
    assert named_values(data, slots, sample)[0]["오전일정"] == "10:30"
    sample["오전장소"] = [(None, {"sample": "(오전) 광장"})]
    assert "오전일정" not in named_values(data, slots, sample)[0]
    for text in ("(오전) 10:30\n## 행사", "## 행사\n(오전) 10:30"):
        values, _ = named_values(fields(text), slots)
        assert not {"오전일정", "오전장소"} & values.keys()
    text = "총괄 번호: A\n진행 번호: B"
    assert "번호" not in named_values(fields(text), slots)[0]
    assert named_values(fields(text+"\n번호: C"), slots)[0]["번호"] == "C"
    assert "번호" not in named_values(fields("미등록 번호: X"), slots)[0]


def test_template_is_not_an_implicit_source(browsers, site):
    from tests.galpi.test_account_continuity import say, upload
    from tests.galpi.test_application import action, result
    from tests.galpi.test_website import _thread
    c = browsers()
    register(c)
    model = site.models[0]
    raw = package("<p><run><t>별무리 행사 기념품 872개</t></run></p>")
    source = c.post(LUNA+"/files", content=raw, headers={"x-filename":"shape.hwpx"}).json()["id"]
    question = "별무리 행사 기념품 관련 자료를 찾아줘"
    def ask(**options):
        say(c, _thread(c), "luna", question, **options)
        return str(model.inputs[-1])
    assert "872개" in ask()
    pin = c.post(LUNA+"/onedit/template-add", json=dict(source=source, method="document", workspace="")).json()
    upload(c, LUNA, "별무리 행사 기념품 312개")
    model.replies = [action("read", "hidden", source=source, start=1, count=1), "답변"]
    prompt = ask()
    assert "872개" not in prompt and "312개" in prompt
    assert "error" in result(model, "hidden")
    assert "872개" in ask(files=[source])
    c.post(LUNA+"/onedit/template-remove", json=dict(handle=pin["handle"])).raise_for_status()
    assert "872개" in ask()
