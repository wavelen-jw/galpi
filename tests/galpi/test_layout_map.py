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
    assert scan["items"][1]["sample"]=="지난 제목"
    layout = dict(handle=handle,sha256=scan["sha256"],slots={"P0_1":"제목","P0_2":"본문","P0_3":"비우기"})
    state = dict(snapshot(),layoutMap=dict(layout,slots={"P0_999":"본문"}))
    rev=checkpoint(c,state)
    assert act(c,"save",studioRevision=rev,**PUBLIC).status_code == 422
    state.update(layoutMap=layout)
    rev=checkpoint(c,state,revision=rev)
    saved=act(c,"save",studioRevision=rev,**PUBLIC,audience="people",emails=[SECOND])
    saved.raise_for_status()
    key=saved.json()["key"]
    assert notebook(c,"load",key=key).json()["saved"]["layoutMap"] == layout
    assert call(c,"templates",workspace="").json()[0]["bindings"][key]==layout
    assert call(other,"templates",workspace="").json()==[]
    assert handle not in act(other,"get",key=key).text
    call(c,"template-remove",handle=handle).raise_for_status()
    assert call(c,"templates",workspace="").json()==[]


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
        plan=post(api,"plan",**args,layoutMap=layout).json()
        assert plan["mapping"]["pending"] == ["연락처"]
        result=post(api,"template-open",sessionId=sid,operationId=plan["operationId"])
        xml=ZipFile(BytesIO(result.content)).read("Contents/section0.xml").decode()
        assert all(t in xml for t in ("고정 문구",label+" 제목",label+" 본문","세부 안내"))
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
