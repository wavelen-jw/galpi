"""Integration of discovered and administrator-reviewed operations. Never use the Internet."""
from copy import deepcopy
from pathlib import Path
import json

import httpx
import pytest

from galpi.connector_network import NetworkPolicy, operation_url
from galpi.connector_operations import InvalidInput, _map, validate, values
from galpi.connectors import Registry
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_website import site
from tests.galpi.test_connector_admin import FIRST, get_api, operator, post, save
from tests.galpi.test_connector_use import user


BASE = "https://catalog.example.org"
SEARCH = BASE+"/query"
READ = BASE+"/records/{record}"
KEY = dict(name="record", type="integer", **{"in":"path"}, required=True)
REQUEST = dict(term="자료", office="A", start="2026-01-23", include="false")
INPUTS = [
    {"name":"term","in":"body","type":"string","required":True},
    {"name":"office","in":"query","type":"string","required":True,"choices":["A","B"]},
    {"name":"start","in":"body","type":"date","required":True},
    {"name":"limit","in":"body","type":"integer","required":False,"default":10},
    {"name":"include","in":"body","type":"boolean","required":False,"default":True},
]
OPS = dict(search=dict(name="find",endpoint=SEARCH,method="POST",inputs=INPUTS,
                       fields=dict(list="payload.rows",id="uid",title="meta.name",body="description",url="href")),
           read=dict(name="original",endpoint=READ,method="GET",inputs=[KEY,INPUTS[1]],id_input="record",
                     fields=dict(id="doc.number",body="doc.content.text",title="doc.title",url="doc.link",
                                 version="doc.ver",updated="doc.date")))
CONFIG = get_api(kind="openapi",endpoint=SEARCH,auth="bearer",read_only=True,operations=OPS)


def api(calls):
    def remote(req):
        assert req.headers["authorization"]=="Bearer "+FIRST
        calls.append(req)
        assert req.url.params["office"]=="A"
        if req.method=="POST":
            assert req.url.path=="/query"
            assert json.loads(req.content)==dict(term="자료",start="2026-01-23",limit=10,include=False)
            return httpx.Response(200,json=dict(payload=dict(rows=[
                dict(uid=n,meta=dict(name=f"결과 {n}"),description="요약",href=BASE+f"/view/{n}") for n in (13,21)]),
                apiKey=FIRST))
        number = int(req.url.path.split("/")[-1])
        assert req.url.path==f"/records/{number}"
        return httpx.Response(200,json=dict(doc=dict(number=number,title="원문",content=dict(text=f"조회 {number}"),
            date="2026-03-04",link=BASE+f"/view/{number}",ver=7)))
    return httpx.MockTransport(remote)


def test_real_sample_correction_and_typed_selection(operator, browsers):
    c,other = operator,browsers()
    register(other, SECOND)
    calls = []
    c.web.connectors.transport=lambda address:api(calls)
    bad=deepcopy(CONFIG)
    bad["operations"]["search"]["fields"]["list"]="wrong.path"
    item=save(c,bad,FIRST)
    failed=post(c,"test",item,values=REQUEST)
    assert not failed["items"][0]["tested"] and "필드" in failed["items"][0]["error"]
    assert "apiKey" not in failed["result"]["sample"]
    assert failed["result"]["sample"]["payload"]["rows"][1]["uid"]==21
    assert not post(c,"list")["result"]
    post(c,"enable",item,status=400)
    fixed=save(c,dict(item,operations=OPS))
    result=post(c,"test",fixed,values=REQUEST)
    assert result["result"]["read_sample"]["doc"]["number"]==13
    assert result["result"]["read_record"]["body"]=="조회 13"
    assert len(calls)==3
    post(c,"enable",fixed)
    src,=user(other,"list")["items"]
    assert src["inputs"][3]["default"]==10 and src["inputs"][4]["default"] is True
    assert [i["name"] for i in src["read_inputs"]]==["office"] and "operations" not in src
    for invalid in (None,[],{},dict(REQUEST,org="no"),dict(REQUEST,office="C"),dict(REQUEST,include="yes"),
                    dict(REQUEST,start="2026-02-31"),dict(REQUEST,limit="1.5"),dict(REQUEST,term=["bad"])):
        user(other,"search",src,values=invalid,status=400)
    assert len(calls)==3
    hits=user(other,"search",src,values=REQUEST)["records"]
    token=hits[1]["token"]
    user(other,"read",src,token=token,values={"record":13,"office":"A"},status=400)
    user(c,"read",src,token=token,values={"office":"A"},status=409)
    assert len(calls)==4
    detail,=user(other,"read",src,token=token,values={"office":"A"})["records"]
    assert len(calls)==5 and detail["body"]=="조회 21" and detail["version"]=="7"
    assert detail["updated"]>0 and detail["url"]==BASE+"/view/21"
    with c.web.db() as db:
        saved=db.execute("SELECT config FROM galpi_connectors WHERE id=?", (fixed["id"],)).fetchone()[0]
        assert not any(s in saved for s in (FIRST,"조회 21","결과 13","apiKey"))


def test_admin_only_discovery_and_network_policy(operator,browsers):
    c,member=operator,browsers()
    register(member,SECOND)
    calls=[]
    def answer(req):
        assert str(req.url)==BASE+"/openapi" and req.headers["X-API-Key"]==FIRST
        calls.append(req)
        return httpx.Response(200,text="openapi: 3.1.0\npaths:\n  /search:\n    get:\n      operationId: listDocs")
    c.web.connectors.transport=lambda address:httpx.MockTransport(answer)
    req=dict(kind="openapi",endpoint=BASE+"/openapi",auth="header",header="X-API-Key",secret=FIRST)
    post(member,"discover",status=403,**req)
    post(c,"discover",status=400,**dict(req,endpoint="https://127.0.0.1/private"))
    spec=json.dumps(dict(openapi="3.0.3",servers=[dict(url="https://10.5.1.2")],paths={"/docs":{"get":{}}}))
    bad,=post(c,"discover",document=spec,**req)["operations"]
    assert bad["unavailable"] and not bad["endpoint"] and not calls
    entry,=post(c,"discover",**req)["operations"]
    assert entry["endpoint"]==BASE+"/search" and len(calls)==1
    assert not post(c,"list")["items"]
    c.web.connectors.transport=lambda address:httpx.MockTransport(lambda r:httpx.Response(302,headers={"Location":SEARCH}))
    post(c,"discover",status=400,**req)


def test_discovered_metadata_cannot_grant_arbitrary_execution(operator):
    c=operator
    for action,patch in (
        ("read",dict(endpoint="https://different.example.org/records/{record}")),
        ("read",dict(endpoint="https://127.0.0.1/{record}")),
        ("read",dict(id_input="unknown")),
        ("read",dict(method="DELETE")),
        ("read",dict(name="removeRecord")),
        ("search",dict(method="MCP",tool="unknown")),
        ("search",dict(inputs=[dict(INPUTS[0],name="api_key")])),
        ("search",dict(inputs=[dict(INPUTS[3],default=False)])),
        ("search",dict(inputs=[dict(INPUTS[0],type="object")])),
        ("search",dict(fields={"body":"$.*"})),
        ("search",dict(secret=FIRST)),
    ):
        config=deepcopy(CONFIG)
        config["operations"][action].update(patch)
        save(c,config,FIRST,status=400)
    save(c,dict(CONFIG,read_only=False),FIRST,status=400)
    assert not post(c,"list")["items"]


@pytest.mark.parametrize("segment",["../record","/path","..",".","%2f","?q=1","#other","other:443/path","a\\b",""])
def test_path_is_one_segment(segment):
    with pytest.raises(ValueError):
        operation_url(READ,{"record":segment})


def test_no_default_or_user_override_of_result_identifier():
    op=dict(OPS["read"],inputs=[dict(KEY,default=16)])
    for raw in ({"record":33},{}):
        with pytest.raises(InvalidInput):
            values(op,raw)
    assert values(op,{},locator="21")=={"record":21}


def test_closed_provision_and_missing_settings_cannot_reopen_network(operator,tmp_path,monkeypatch):
    calls=[]
    monkeypatch.setattr(NetworkPolicy,"transport",lambda _,address:api(calls))
    c=operator
    secret=tmp_path/"token"
    secret.write_text(FIRST)
    secret.chmod(0o600)
    entry=dict(CONFIG,key="office",secret_file="token",auto_enable=True,test_values=REQUEST)
    path=tmp_path/"connectors.json"
    def apply(ip):
        path.write_text(json.dumps(dict(allow_public=False,routes=[
            dict(endpoint=SEARCH,ip="10.2.1.1"),dict(endpoint=READ,ip=ip)],connectors=[entry])))
        path.chmod(0o600)
        monkeypatch.setenv("GALPI_CONNECTORS_FILE",str(path))
        c.web.connectors=Registry(c.web)
    apply("10.2.1.2")
    before,=user(c,"list")["items"]
    assert len(calls)==2
    apply("10.2.1.3")
    after,=user(c,"list")["items"]
    assert before["id"]==after["id"] and after["revision"]>before["revision"] and len(calls)==4
    monkeypatch.delenv("GALPI_CONNECTORS_FILE")
    c.web.connectors=Registry(c.web)
    assert not user(c,"list")["items"] and not post(c,"list")["allow_public"]
    monkeypatch.setenv("GALPI_CONNECTORS_MODE","closed")
    c.web.connectors=Registry(c.web)
    assert not user(c,"list")["items"] and not post(c,"list")["allow_public"]
    post(c,"discover",kind="mcp",endpoint=BASE,status=400)
    post(c,"test",after,values=REQUEST,status=403)
    assert len(calls)==4
    apply("10.2.1.3")
    assert user(c,"list")["items"]==[after]
    path.write_text('{"allow_public":true}')
    with pytest.raises(ValueError,match="invalid_GALPI_CONNECTORS_FILE"):
        Registry(c.web)
    monkeypatch.delenv("GALPI_CONNECTORS_FILE")
    monkeypatch.delenv("GALPI_CONNECTORS_MODE")
    monkeypatch.setenv("GALPI_AUTH_MODE","institution")
    c.web.connectors=Registry(c.web)
    assert not user(c,"list")["items"] and not post(c,"list")["allow_public"]


def test_edited_or_revoked_during_search_never_probes_original(operator, monkeypatch):
    c = operator
    item = save(c, CONFIG, FIRST)
    calls = []
    def revoke(req):
        calls.append(req.method)
        monkeypatch.delenv("GALPI_OPS_ADMINS")
        return httpx.Response(200,json=dict(payload=dict(rows=[
            dict(uid=72,meta=dict(name="결과"),description="요약",href=BASE+"/view/72")])))
    c.web.connectors.transport = lambda address:httpx.MockTransport(revoke)
    post(c,"test",item,status=403,values=REQUEST)
    assert calls == ["POST"]


def test_mapped_example_with_startup_probes_and_no_catalogue_access(operator, tmp_path, monkeypatch):
    cfg = json.loads((Path(__file__).parents[2]/"docs/connectors.mapped.example.json").read_text())
    doc, records = cfg["connectors"]
    doc.update(auto_enable=True,test_values=REQUEST)
    records.update(auto_enable=True,test_values=dict(phrase="공개 시험",year="2025"),
                   test_read_values=dict(language="en"))
    (tmp_path/"secrets").mkdir()
    for item in (doc,records):
        token = tmp_path/item["secret_file"]
        token.write_text(FIRST)
        token.chmod(0o600)
    path=tmp_path/"bundle.json"
    path.write_text(json.dumps(cfg))
    path.chmod(0o600)
    monkeypatch.setenv("GALPI_CONNECTORS_FILE",str(path))
    http, calls = [], []
    def reply(req):
        assert req.headers["x-api-key"]==FIRST
        rpc=json.loads(req.content)
        if rpc["method"]=="notifications/initialized":
            return httpx.Response(202)
        if rpc["method"]=="initialize":
            result=dict(protocolVersion="2025-03-26",capabilities={})
        else:
            assert rpc["method"]=="tools/call"
            params=rpc["params"]
            calls.append(params)
            if params["name"]=="records_search":
                data=dict(agency="기관A",items=[dict(ref="r10",label="시험 기록",note="간략 본문")])
            else:
                data=dict(name="원문",document=dict(text="자료"),version=2,link="https://records.internal/view/r10")
            result=dict(structuredContent=dict(data=data))
        return httpx.Response(200,json=dict(jsonrpc="2.0",id=rpc["id"],result=result))
    def build(_,addr):
        return httpx.MockTransport(reply) if addr==records["endpoint"] else api(http)
    monkeypatch.setattr(NetworkPolicy,"transport",build)
    for _ in range(2):
        operator.web.connectors=Registry(operator.web)
        assert len(user(operator,"list")["items"])==2
    assert len(http)==2
    assert calls==[dict(name="records_search",arguments=dict(phrase="공개 시험",year=2025)),
                   dict(name="record_get",arguments=dict(ref="r10",language="en"))]
    source, = user(operator,"list",model="solar")["items"]
    row, = user(operator,"search",source,model="solar",values=records["test_values"])["records"]
    assert row["body"]=="기관 | 기관A\n자료명 | 시험 기록\n\n간략 본문"


def test_selected_table_columns_share_the_preview_and_only_these_columns_reach_members(operator):
    c = operator
    def remote(req):
        return httpx.Response(200,json=[dict(lastupdated="2024-03-27",source="공개 통계"),
            [dict(indicator=dict(value="사업 수"),office="기관",date=2023,value=0,extra="선택하지 않음",
                  unrelated="노출 금지",unit=None,places=["서울"],apiKey=FIRST),
             dict(indicator=dict(value="사업 수"),office="기관",date=2022,value=5,extra="미포함",
                  unrelated="노출 금지",unit="건",places=["부산"]) ]])
    c.web.connectors.transport = lambda address:httpx.MockTransport(remote)
    fields = dict(list="1", title="date", body="$.value", version="@.0.lastupdated", updated="@.0.lastupdated")
    attrs = [dict(label=label,path=path) for label,path in (
        ("지표","indicator.value"),("기관","office"),("지역","places.0"),("기준시점","date"),
        ("사업 수(건)","value"),("단위","unit"),("출처","@.0.source"))]
    search = dict(endpoint=SEARCH, method="GET", inputs=[], fields=fields, attributes=attrs)
    item = save(c,dict(CONFIG,operations=dict(search=search)),FIRST)
    assert item["operations"]["search"]["attributes"]==attrs
    preview = post(c,"test",item)["result"]
    assert "apiKey" not in preview["sample"][1][0]
    post(c,"enable",item)
    src, = user(c,"list")["items"]
    hits = user(c,"search",src,values={})["records"]
    assert len(hits)==2
    assert [r["body"] for r in hits] == [r["body"] for r in preview["records"]]
    assert hits[0]["body"] == ("지표 | 사업 수\n기관 | 기관\n지역 | 서울\n기준시점 | 2023\n"
                               "사업 수(건) | 0\n단위 | 자료에 없음\n출처 | 공개 통계")
    assert hits[0]["version"]=="2024-03-27" and hits[0]["updated"]>0
    assert "사업 수(건) | 5" in hits[1]["body"] and "노출 금지" not in str(hits)
    assert "선택하지 않음" not in str(hits) and "미포함" not in str(hits)


def test_legacy_statistic_retains_dimensions_without_exposing_unmapped_siblings():
    data = [{"source":"공개"},[dict(indicator=dict(value="가구 수"),country=dict(value="한국"),date="2023",
                value=100,unit="가구",contact="비공개",extra=[1,2,3])]]
    op = dict(fields=dict(list="1",title="date",body="value"))
    def body(op):
        row, = _map(data,op,httpx.URL(SEARCH),None,False)
        return row["body"]
    assert body(op)=="지표 | 가구 수\n국가 | 한국\n기준시점 | 2023\n단위 | 가구\n값 | 100"
    selected = [dict(label="항목",path="indicator.value")]
    assert body(dict(op,attributes=selected))=="항목 | 가구 수\n값 | 100"
    assert body(dict(fields=dict(list="1"),attributes=selected))=="항목 | 가구 수"
    assert body(dict(fields=dict(list="1",body="country.value"),attributes=selected))=="항목 | 가구 수\n\n한국"
    for path in ("country","extra","missing"):
        with pytest.raises(ValueError,match="mapping"):
            body(dict(op,attributes=[dict(label="오류",path=path)]))


@pytest.mark.parametrize("attrs",[
    None, {}, [{"label":"본문","path":"$","unauthorized":1}], [{"label":"","path":"key"}],
    [{"label":"a"*81,"path":"number"}], [{"label":"출처","path":"@.metadata.api_key"}],
    [{"label":"항목","path":"extra..text"}], [{"label":"항목","path":"places[*]"}],
    [{"label":"표","path":"num"},{"label":"표","path":"qty"}],
    [{"label":"준비","path":"num"},{"label":"완료","path":"$.num"}],
    [dict(label=str(i),path=str(i)) for i in range(33)],
])
def test_attribute_contract_is_checked_before_saving(attrs,tmp_path):
    with pytest.raises(InvalidInput):
        validate(dict(endpoint=SEARCH,kind="openapi"),dict(CONFIG,
            operations=dict(search=dict(OPS["search"],attributes=attrs))),NetworkPolicy([],True,tmp_path))


def test_nested_json_and_csv_document_round_trip(operator, browsers):
    client = operator
    member = browsers()
    register(member, SECOND)
    schema = dict(type="object",required=["offices"],properties={
        "offices":dict(type="array",items=dict(type="string")),
        "period":dict(type="object",required=["year"],properties={"year":dict(type="integer")})})
    config = deepcopy(CONFIG)
    config["operations"]["search"].update(
        inputs=[dict(name="filter",label="조건",required=True,type="object",structure=schema,**{"in":"body"})],
        fields=dict(id="key",title="name",body="summary"))
    config["operations"]["read"].update(inputs=[KEY],fields={})
    calls=[]
    def remote(request):
        calls.append(request.method)
        if request.method=="POST":
            assert json.loads(request.content)=={"filter":{"offices":["가람","나래"],"period":{"year":2026}}}
            return httpx.Response(200,text="key,name,summary\n73,사업계획,요약",headers={"Content-Type":"text/csv"})
        assert request.url.path=="/records/73"
        return httpx.Response(200,text="본문 자료")
    client.web.connectors.transport=lambda address:httpx.MockTransport(remote)
    item=save(client,config,FIRST)
    args={"filter":'{"offices":["가람","나래"],"period":{"year":2026}}'}
    assert not post(client,"test",item,values=args)["items"][0]["error"]
    post(client,"enable",item)
    src,=user(member,"list")["items"]
    for bad in ('[]','{"offices":1}','{"offices":[],"secret":"x"}','{"offices":["a"],"period":{"year":false}}'):
        user(member,"search",src,values={"filter":bad},status=400)
    hit,=user(member,"search",src,values=args)["records"]
    assert hit["title"]=="사업계획"
    assert user(member,"read",src,token=hit["token"],values={})["records"][0]["body"]=="본문 자료"
    assert calls==["POST","GET","POST","GET"]


@pytest.mark.parametrize("kind", ["전자문서", "예산", "인사", "법령", "기록물"])
def test_office_documents(operator, browsers, kind):
    """Same admin settings, five internal response contracts, including file-only reads."""
    from base64 import b64decode
    from io import BytesIO
    from zipfile import ZipFile
    config=deepcopy(CONFIG)
    search=config["operations"]["search"]
    search["inputs"].append({"name":"cursor","type":"string","in":"body","required":False})
    search["fields"]["cursor"]="meta.next"
    config["operations"]["read"]["fields"]={}
    member=browsers()
    register(member,SECOND)
    binary=kind in ("전자문서","기록물")
    buf=BytesIO()
    with ZipFile(buf,"w") as doc:
        doc.writestr("Contents/content.hpf","<package/>")
        doc.writestr("Contents/section0.xml","<section/>")
    content=buf.getvalue() if kind=="기록물" else b"%PDF-1.4\nsynthetic\n%%EOF"
    def remote(req):
        assert req.headers["Authorization"]=="Bearer "+FIRST
        if req.method=="POST":
            body=json.loads(req.content)
            page=2 if body.get("cursor")=="next-22" else 1
            return httpx.Response(200,json={"payload":{"rows":[dict(uid=page,meta=dict(name=kind),description=kind+" 목록",href=BASE+"/view/"+str(page))]},
                                            "meta":dict(next="next-22" if page==1 else None)})
        if binary:
            return httpx.Response(200,content=content,headers={"content-type":"application/hwp+zip" if kind=="기록물" else "application/pdf"})
        mime={"예산":"text/plain; charset=euc-kr","법령":"text/markdown","인사":"text/plain"}[kind]
        return httpx.Response(200,content=(kind+" 조회").encode("cp949" if kind=="예산" else "utf8"),headers={"content-type":mime})
    operator.web.connectors.transport=lambda address:httpx.MockTransport(remote)
    item=save(operator,config,FIRST)
    tested=post(operator,"test",item,values=REQUEST)
    assert not tested["items"][0]["error"] and "base64" not in tested["result"]
    post(operator,"enable",item)
    src,=user(member,"list")["items"]
    first=user(member,"search",src,values=REQUEST)
    second=user(member,"search",src,values=dict(REQUEST,cursor=first["nextCursor"]))
    assert "nextCursor" not in second and second["records"][0]["title"]==kind
    token=second["records"][0]["token"]
    result=user(member,"read",src,token=token,values={"office":"A"})
    if binary:
        assert b64decode(result["file"]["base64"])==content
        assert "base64" not in str(result["records"])
    else:
        assert result["records"][0]["body"]==kind+" 조회"
    paused,=post(operator,"pause",src)["items"]
    user(member,"read",paused,token=token,values={"office":"A"},status=403)
    user(member,"read",src,token=token,values={"office":"A"},status=409)
