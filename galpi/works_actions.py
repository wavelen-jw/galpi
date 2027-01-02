"""Member-initiated WORKS reads and one-use, human-confirmed mutations."""
import base64
from datetime import datetime
from html import escape
import json
import secrets
from urllib.parse import quote

from fastapi import HTTPException, Request, Response
from typing import Annotated

from . import works_auth as auth, works_features as api, works_government as gov
from .backend.store import digest, dump, now
from .connector_control import _audit
from . import works_extended as ext, works_transfer

WRITE = {"event", "send", "bot", "board"}
READ = {"business_contact","posts","post_files","mail_search","organization","directory", "calendar", "executive", "inbox", "body", "download"}
READ.update(ext.READ)
WRITE.update(ext.WRITE)
MAIL_OPS={"mail_search","inbox","body","download","send","big_download"} | ext.MAIL
SECURITY = {"General","Restricted","Confidential","Non-business"}


def field(data, name, limit, optional=False):
    text = data.get(name,"")
    api.require(isinstance(text,str) and (optional or text.strip()) and len(text)<=limit and "\0" not in text)
    return text.strip()


def bot(p, content, address, channel=""):
    root=api.base(p)+"/bots/"+p.options["bot_id"]
    if channel:
        url=root+"/channels/"+p.options["channels"][channel]
    else:
        api.require(api.permitted_email(p,address))
        url=root+"/users/"+quote(address,safe="")
    return url+"/messages",dict(content=content)


def message(p, op, data) -> tuple[str,dict]:
    body=field(data,"body",5000 if op=="event" else 2000 if op=="bot" else 50000,op=="event")
    if op=="bot":
        channel=field(data,"channel",80,True)
        to=field(data,"to",254,True)
        api.require(bool(to)!=bool(channel))
        return bot(p,dict(type="text",text=body),to,channel)
    title=field(data,"title",180 if op=="send" else 200)
    api.require(title.isprintable())
    if op=="event":
        def at(name):
            value=datetime.strptime(field(data,name,16),"%Y-%m-%dT%H:%M")
            return dict(dateTime=value.isoformat(),timeZone="Asia/Seoul")
        start,end=at("start"),at("end")
        api.require(start["dateTime"]<end["dateTime"])
        return p.mail_url.removesuffix("/mail")+"/calendar/events",dict(
            eventComponents=[dict(summary=title,description=body,start=start,end=end,
                                  location=field(data,"location",100,True),visibility="PRIVATE")],
            sendNotification=False)
    if op=="board":
        board=p.options["boards"][field(data,"board",80)]
        return api.base(p)+"/boards/"+board+"/posts",dict(
            title=title,body="<p>"+escape(body).replace("\n","<br>")+"</p>",isNotice=True,
            sendNotifications=False)
    api.require(op=="send")
    addresses=[x.strip() for x in field(data,"to",4000).split(";")]
    api.require(len(set(a.casefold() for a in addresses))==len(addresses)<=50 and all(api.valid_email(x) for x in addresses))
    level=data.get("level","General")
    api.require(level in SECURITY)
    payload: dict=dict(to=";".join(addresses),subject=title,body=body,contentType="text",
                 isSaveSentMail=True,isSendSeparately=True,securityLevel=level)
    if data.get("file"):
        file=data["file"]
        name=field(file,"name",250)
        api.require(name.isprintable() and "/" not in name and "\\" not in name)
        value=field(file,"data",12*1024*1024)
        api.require(0<len(base64.b64decode(value,validate=True))<=8*1024*1024)
        payload["attachments"]=[dict(filename=name,fileType="application/octet-stream",data=value)]
    return p.mail_url,payload


def read(p, op, data, access):
    if op=="big_download":
        return works_transfer.big_download(p,access,data["id"],field(data,"attachment",128))
    if op=="post_download":
        return works_transfer.post_download(p,access,field(data,"board",80),data["id"],
                                            field(data,"attachment",256),field(data,"cursor",2048,True))
    if op in ("organization","directory","business_contact"):
        return api.people(p,access,field(data,"query",100),field(data,"cursor",2048,True),
                          op=="organization",business=op=="business_contact")
    if op in ("calendar","executive"):
        label=field(data,"executive",80) if op=="executive" else ""
        return api.calendar(p,access,field(data,"day",10),label)
    if op=="mail_search":
        return api.search_mail(p,access,field(data,"query",100),field(data,"cursor",2048,True),data.get("folder","inbox"))
    if op in ("posts","post_files"):
        return api.board_read(p,access,field(data,"board",80),number=data.get("id",""),
                              query=field(data,"query",100,True),cursor=field(data,"cursor",2048,True),
                              files=op=="post_files")
    if op=="inbox":
        return api.inbox(p,access,field(data,"cursor",2048,True))
    if op=="body":
        return api.detail(p,access,data["id"])
    return api.attachment(p,access,data["id"],data["attachment"])


def check(store,user,login,p,db,session):
    if auth.identify(db,login)!=user or gov.resolve(store,user,db=db)!=p:
        raise HTTPException(403,"works_changed")
    if session:
        session.check(db)


def act(store,user,login,request,*,expected=None):
    if not gov.enabled():
        raise HTTPException(403)
    p=gov.resolve(store,user)
    if not isinstance(p,gov.Government) or (expected is not None and p!=expected):
        raise HTTPException(403)
    op=request["feature"]
    if op not in p.features or op not in READ|WRITE or request.get("consent") is not True:
        raise HTTPException(403,"works_denied")
    from . import connector_metrics
    with connector_metrics.measure(store,p.org,"works/"+op) as outcome:
        try:
            result=_perform(store,user,login,request,p,op)
        except (ValueError,KeyError,TypeError,StopIteration):
            outcome[0]="입력·응답 형식"
            raise
        except auth.Limited:
            outcome[0]="호출 제한"
            raise
        except auth.WorksError:
            outcome[0]="연결 실패"
            raise
        if result.get("state")=="결과 확인 필요":
            outcome[0]="실행 결과 미확인"
        return result


def _perform(store,user,login,request,p,op):
    data=request["data"]
    api.require(isinstance(data,dict))
    session=None
    if op in MAIL_OPS:
        session=auth.Session(store,user)
        if session.generation!=request.get("generation") or session.config!=p:
            raise HTTPException(409,"works_changed")
    with store.db() as db:
        check(store,user,login,p,db,session)
        if session and op in {"send","reply","forward"} and "mail" not in auth.scopes(p.unseal(user,session.check(db)["sealed"])["scope"]):
            raise HTTPException(403,"works_denied")
    if op in READ:
        token=session.access() if session else api.token(p,op)
        result=read(p,op,data,token)
        if request.get("analyze") is True:
            from .works_analysis import DOWNLOADS, analyze
            api.require(op in DOWNLOADS)
            with store.db() as db:
                check(store,user,login,p,db,session)
            options={k:data[k] for k in ("numeric_column","group_by") if data.get(k)}
            result=analyze(result,options)
        with store.db() as db:
            check(store,user,login,p,db,session)
        return result
    preview={}
    access=None
    if op in ext.WRITE:
        access=session.access() if session else api.token(p,op)
        url,payload,preview=ext.plan(p,op,data,access)
    else:
        url,payload=message(p,op,data)
    signature=digest(json.dumps([user,p.stamp,op,url,payload,preview,data.get("id"),request.get("generation")],sort_keys=True).encode())
    owner="works-member:"+digest(dump([login,user]).encode())
    item=dict(name=api.LABELS[op],id=op)
    if request.get("phase")=="preview":
        proof="work:"+secrets.token_hex(24)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            check(store,user,login,p,db,session)
            db.execute("DELETE FROM galpi_connector_results WHERE owner=? AND connector=?",(owner,op))
            db.execute("""INSERT INTO galpi_connector_results
                (token,connector,revision,owner,workspace,model,epoch,expires,payload)
                VALUES(?,?,0,?,'','',0,?,?)""",(proof,op,owner,now()+300,signature))
        return dict(proof=proof,preview={k:v for k,v in preview.items() if not k.startswith("_")})
    api.require(request.get("phase")=="confirm")
    access=access or (session.access() if session else api.token(p,op))
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        check(store,user,login,p,db,session)
        if not db.execute("""DELETE FROM galpi_connector_results WHERE token=? AND connector=?
            AND owner=? AND expires>? AND payload=? RETURNING token""",
            (field(request,"proof",128),op,owner,now(),signature)).fetchone():
            raise HTTPException(409,"works_preview")
        _audit(db,user,p.org,"실행 요청",item,"사용자 확인")
    state={"event_update":"수정","event_delete":"삭제","post_upload":"첨부","bot_file":"발송 요청"}.get(
        op,"접수" if session else "등록" if op in ("board","event") else "발송 요청")
    def recheck():
        with store.db() as db:
            check(store,user,login,p,db,session)
    try:
        if op in ext.FILES|ext.EVENTS:
            ext.execute(p,op,url,payload,access,recheck)
        elif op=="send" or op in ext.MAIL:
            auth.request(p,url,mail=payload,token=access)
        else:
            auth.request(p,url,payload=payload,token=access,statuses=(200,201,202,204))
    except (auth.WorksError,ValueError,KeyError,TypeError,HTTPException):
        state="결과 확인 필요"
    with store.db() as db:
        _audit(db,user,p.org,"실행 결과",item,state)
    return dict(state=state)


def install(app,routes,user_auth):
    store=app.state.store

    @routes.get("/teams/works")
    def options(user: Annotated[str,user_auth], response: Response):
        response.headers["Cache-Control"]="no-store"
        if gov.enabled():
            try:
                p=gov.resolve(store,user)
                if not isinstance(p,gov.Government) or p.options is None:
                    return dict(features={})
                menu={k:api.LABELS[k] for k in p.features if k in READ|WRITE|{"remind"}}
                if "dispatch" in p.features:
                    menu["remind"]="미제출 기관 재안내"
                return dict(features=menu,
                    boards=list(p.options.get("boards",{})) if {"board","posts"} & set(p.features) else [],
                    executives=list(p.options.get("executives",{})) if "executive" in p.features else [],
                    channels=list(p.options.get("channels",{})) if "bot" in p.features else [])
            except auth.Interrupted:
                pass
        return dict(features={})

    @routes.post("/teams/works")
    def execute(data: dict, request: Request, response: Response, user: Annotated[str,user_auth]):
        response.headers["Cache-Control"]="no-store"
        try:
            return act(store,user,request.scope["galpi.session"],data)
        except auth.Limited:
            raise HTTPException(429,"works_rate_limit") from None
        except auth.WorksError:
            raise HTTPException(503,"works_unavailable") from None
        except (KeyError,TypeError,ValueError,AttributeError,OverflowError,StopIteration):
            raise HTTPException(422,"works_data") from None
