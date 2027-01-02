from tests.galpi.test_works_features import (
    tools, government, lab, notes_lab, site, browsers, settings, activate, MAIL, post)
from tests.galpi.test_clovanote_connector import connect, blocked
from tests.galpi.test_connector_use import user, setup, operator


def listing(c):
    return {row["name"]:row for row in user(c,"tools.list")["tools"]}


def call(c,tool,args,status=200,consent=True):
    return user(c,"tools.call",tool=tool["name"],revision=tool["revision"],
                arguments=args,consent=consent,status=status).get("result")


def test_member_contract(operator):
    c=operator
    item,requests=setup(c)
    available=[t for t in listing(c).values() if t["source"]==item["id"]]
    search,read=available
    call(c,search,dict(query="시험"),403,False)
    call(c,search,dict(query="시험",action="disconnect"),400)
    assert not requests
    hit=call(c,search,dict(query="시험"))["records"][0]
    assert call(c,read,dict(token=hit["token"]))["records"][0]["body"]=="selected-payload"
    call(c,dict(read,revision=0),dict(token=hit["token"]),409)


def test_note_preview_only(notes_lab):
    member,portal,model=notes_lab
    c=member()
    assert not listing(c)
    item=connect(c)
    search,read,attendees=[t for t in listing(c).values() if t["source"]==item["id"]]
    assert read["mode"]=="preview"
    hit=call(c,search,{})["records"][0]
    call(c,attendees,dict(token=hit["token"]),403,False)
    people=call(c,attendees,dict(token=hit["token"]))
    assert "attendee-only" in people["attendees"] and set(people)=={"title","attendees"}
    record=call(c,read,dict(token=hit["token"]))["records"][0]
    assert "attendee-only" not in str(record)
    call(c,attendees,dict(token=record["token"]),409)
    blocked(c,[record["token"]])
    user(c,"disconnect",item)
    call(c,read,dict(token=hit["token"]),403)


def test_works_contract(tools):
    g=tools
    activate(g)
    avail=listing(g.c)
    assert not any(t.startswith("works_") for t in listing(g.other))
    contact=call(g.c,avail["works_business_contact"],dict(query="김"))["rows"][0]
    assert contact["level"]=="사무관" and contact["position"]=="팀장"
    assert contact["telephone"]=="02-000-0000" and "private-number" not in str(contact)
    assert "telephone" not in str(call(g.c,avail["works_directory"],dict(query="김")))
    search=avail["works_mail_search"]
    assert "공개 금지" not in str(call(g.c,search,dict(query="검색")))
    call(g.c,search,dict(query="a",userId="other"),400)
    call(g.c,search,dict(query="a",folder="foreign"),400)
    assert call(g.c,avail["works_download"],dict(id="7",attachment="2"))["data"]=="YWJj"
    posts=avail["works_posts"]
    assert call(g.c,posts,dict(board="공지",query="공고"))["rows"][0]["id"]=="9"
    assert call(g.c,posts,dict(board="공지",id="9"))["body"]=="공고 내용"
    call(g.c,posts,dict(board="기밀"),400)
    assert call(g.c,avail["works_post_files"],dict(board="공지",id="9"))["rows"][0]["name"]=="test.txt"
    files=call(g.c,avail["works_body"],dict(id="7"))["files"]
    timed=next(f["id"] for f in files if f.get("timed"))
    assert call(g.c,avail["works_big_download"],dict(id="7",attachment=timed))["data"]=="YWJj"
    assert call(g.c,avail["works_post_download"],dict(board="공지",id="9",attachment="F1"))["data"]=="YWJj"
    for name,args in [("reply",dict(id="7",body="확인")),("forward",dict(id="7",to="friend@example.test")),
                      ("bot_file",dict(channel="관리")),("post_upload",dict(board="공지",id="9")),
                      ("event_delete",dict(id="meeting")),
                      ("event_update",dict(id="meeting",title="수정",start="2027-01-01T09:00",end="2027-01-01T11:00"))]:
        tool=avail["works_"+name]
        assert tool["mode"]=="draft"
        draft=call(g.c,tool,args)
        assert draft["status"]=="confirmation_required" and "proof" not in draft
        call(g.c,tool,dict(args,phase="confirm"),400)
    for name,fields in (("send",dict(to="friend@example.test",title="회의")),
                        ("board",dict(board="공지",title="회의")),("bot",dict(channel="관리")),
                        ("event",dict(title="회의",start="2027-01-01T10:00",end="2027-01-01T11:00"))):
        write=avail["works_"+name]
        draft=call(g.c,write,dict(fields,body="알림"))
        assert draft["status"]=="confirmation_required" and "proof" not in draft
        call(g.c,write,dict(fields,body="알림",phase="confirm"),400)
    assert not g.sent
    assert g.c.post(MAIL+"/works/disconnect").is_success
    call(g.c,search,dict(query="시험"),403)
    post(g.c,"works.pause",revision=1)
    call(g.c,posts,dict(board="공지"),403)


def test_default_contract(browsers,site,monkeypatch):
    import httpx
    import socket
    def block_dns(*args,**kwargs):
        raise AssertionError("external DNS blocked")
    monkeypatch.setattr(socket,"getaddrinfo",block_dns)
    from tests.galpi.test_accounts import register
    from tests.galpi.test_connector_datagokr import FORM, QUERY, card
    c=browsers()
    register(c)
    calls=[]
    def transport(address):
        calls.append(address)
        return httpx.MockTransport(lambda req:httpx.Response(200,text=FORM+card("/data/123/fileData.do")))
    monkeypatch.setattr(c.web.connectors,"transport",transport)
    items=user(c,"list")["items"]
    tools=listing(c)
    assert {t["source"] for t in tools.values()}=={i["id"] for i in items}
    assert len(items)==6 and not calls
    with c.web.db() as db:
        key=next(i["id"] for i in c.web.connectors.dashboard(db)["items"] if i["template"]=="public-data")
    public=next(t for t in tools.values() if t["operation"]=="search" and t["source"]==key)
    assert "query" in public["inputSchema"]["properties"]
    user(c,"tools.call",tool=public["name"],revision=public["revision"],arguments=dict(query=QUERY),
         model="solar",consent=True,status=409)
    assert not calls
    assert call(c,public,dict(query=QUERY))["records"] and len(calls)==1


def test_file_analysis(tools):
    from galpi import connector_metrics
    g=tools
    activate(g)
    avail=listing(g.c)
    timed=next(f["id"] for f in call(g.c,avail["works_body"],dict(id="7"))["files"] if f.get("timed"))
    for op,values in [("download",dict(id="7",attachment="2")),
                      ("big_download",dict(id="7",attachment=timed)),
                      ("post_download",dict(board="공지",id="9",attachment="F1"))]:
        tool=avail["works_analyze_"+op]
        call(g.c,tool,values,403,False)
        result=call(g.c,tool,values)
        assert result["excerpts"]==[dict(location="line 1",text="abc")] and not result["partial"]
        assert "data" not in result
        call(g.c,tool,dict(values,attachment="unknown"),422)
    labels={"works/download":"메일"}
    with g.c.web.db() as db:
        rows=connector_metrics.report(db,g.config["profiles"][0]["org"],labels)
        assert len(rows)==1 and rows[0]["calls"]==2 and rows[0]["success"]==1,rows
        assert not connector_metrics.report(db,"foreign",labels)
    assert g.c.post(MAIL+"/works/disconnect").is_success
    call(g.c,avail["works_analyze_download"],dict(id="7",attachment="2"),403)


def test_analysis_limits():
    import base64
    import pytest
    from fastapi import HTTPException
    from galpi.works_analysis import analyze
    def run(name,raw):
        return analyze(dict(filename=name,data=base64.b64encode(raw)))
    from io import BytesIO
    from openpyxl import Workbook
    book=Workbook()
    for row in [["area","total"],["A",42],["B",8]]:
        book.active.append(row)
    buffer=BytesIO()
    book.save(buffer)
    for name,raw in [("demo.csv",b"area,total\nA,42\nB,8"),("demo.xlsx",buffer.getvalue())]:
        result=analyze(dict(filename=name,data=base64.b64encode(raw)),{"numeric_column":"total"})
        assert "합계 50" in result["excerpts"][0]["text"]
    assert run("long.txt",b"x"*17000)["partial"]
    for name,raw in [("invalid.exe",b"x"),("bad.txt",b"\xff"),("big.txt",b"x"*(8*1024*1024+1))]:
        with pytest.raises(HTTPException):
            run(name,raw)


def test_metric_categories_and_isolation(operator):
    import httpx
    from galpi import connector_metrics
    c=operator
    item,_=setup(c)
    uid=c.headers["X-Galpi-Workspace"]
    c.web.connectors.organizations[uid]="synthetic-org"
    user(c,"search",item,query="do-not-log")
    c.web.connectors.transport=lambda endpoint:httpx.MockTransport(lambda req:httpx.Response(429))
    user(c,"search",item,query="do-not-log",status=502)
    with c.web.db() as db:
        labels={item["id"]:"test"}
        rows=connector_metrics.report(db,"synthetic-org",labels)
        assert len(rows)==1 and rows[0]["calls"]==2 and rows[0]["success"]==1
        assert rows[0]["errors"]=={"호출 제한":1}
        assert not connector_metrics.report(db,"other",labels)
        assert "do-not-log" not in str(db.execute("SELECT * FROM galpi_connector_metrics").fetchall())
