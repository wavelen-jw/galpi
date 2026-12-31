"""Opt-in, short lived exercises. No workspaces, sources, team grants or login cookies."""
import asyncio
import base64
import json
import secrets
from fastapi import HTTPException
from starlette.responses import JSONResponse
from .backend.extraction import valid_empty_hwpx
from .backend.store import digest, dump, now, uid
from .team_access import require
from . import form_receipts, form_links, form_agent, form_writer, weekly_handoff

COOKIE="__Host-galpi-exercise"

def clean(store):
    with store.db() as db:
        db.execute("DELETE FROM galpi_form_packets WHERE expires>0 AND expires<=?",(now(),))

def get(db,key,kind):
    r=db.execute("""SELECT * FROM galpi_form_packets WHERE id=? AND kind=? AND expires>?""",
                 (key,kind,now())).fetchone()
    require(r,410)
    return dict(r,meta=json.loads(r["metadata"]))

def save(db,key,parent,kind,expires,data,file=None):
    db.execute("INSERT INTO galpi_form_packets(id,parent,kind,expires,metadata,content) VALUES(?,?,?,?,?,?)",
               (key,parent,kind,expires,dump(data),file))

def options(db):
    rules=form_links.rules(db)
    require(rules["trial"],403)
    return rules

def recipient(db,link):
    options(db)
    key=digest(link.token.encode())
    row=get(db,link.doc,"recipient")
    require(row["meta"].get("key")==key,410)
    job=get(db,row["parent"],"exercise")
    return row,job

def stamp(row):
    return digest(dump([row["id"],row["meta"]]).encode())

def scope(db,data):
    link=form_agent.Link.model_validate(data)
    row,job=recipient(db,link)
    require(link.version==stamp(row),409)
    return dict(trial=row["id"],stamp=link.version)

def verify(db,ref):
    options(db)
    row=get(db,ref["trial"],"recipient")
    get(db,row["parent"],"exercise")
    require(stamp(row)==ref["stamp"],409)

def operate(store,owner,action,data,raw=None,filename=""):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        policy=options(db)
        if raw is not None:
            require(0<len(raw)<=policy["mib"]*1024**2 and valid_empty_hwpx(raw),422)
        if action=="create":
            title,names=data["title"],data["names"]
            require(isinstance(title,str) and title.strip() and title.isprintable() and len(title)<=120 and raw
                    and type(names) is list and 0<len(names)<=policy["people"] and all(isinstance(n,str) and
                    n.strip() and n.isprintable() and len(n)<=80 for n in names),422)
            token=data["request"]
            require(isinstance(token,str) and len(token)==36,422)
            job=digest((owner+token).encode())
            if not db.execute("SELECT 1 FROM galpi_form_packets WHERE id=?",(job,)).fetchone():
                require(db.execute("SELECT count(*) FROM galpi_form_packets WHERE kind='exercise' AND expires>?",(now(),)).fetchone()[0]<64,429)
                until=now()+policy["minutes"]*60
                save(db,job,owner,"exercise",until,dict(title=title),raw)
                for n in dict.fromkeys(names):
                    key=secrets.token_hex(32)
                    save(db,uid("T"),job,"recipient",until,dict(key=digest(key.encode()),token=key,name=n,number=0))
        elif action in ("submit","receive","status"):
            link=form_agent.Delivery.model_validate(data)
            r,j=recipient(db,link)
            meta=r["meta"]
            latest=form_receipts.state(meta.get("latest"),meta.get("proof"),"",link)
            if action=="status":
                return dict(version=stamp(r),latest=latest)
            if action=="receive":
                return dict(file=base64.b64encode(j["content"]).decode(),portable=False,name=meta["name"],title=j["meta"]["title"],
                            model=policy["model"],latest=latest,previous=bool(meta["number"]),version=stamp(r),expires=j["expires"])
            if raw and latest and latest.get("confirmed"):
                require(digest(raw)==latest["hash"],409)
                return dict(number=latest["number"],receipt=latest["receipt"])
            require(raw and stamp(r)==link.version,409)
            meta["number"]+=1
            meta["latest"]=dict(hash=digest(raw),number=meta["number"])
            receipt=form_receipts.issue(dict(id=uid("S"),number=meta["number"],time=now()),meta["name"],filename)
            meta["proof"]=form_receipts.record(receipt,"",link)
            db.execute("UPDATE galpi_form_packets SET content=?,metadata=? WHERE id=?",(raw,dump(meta),r["id"]))
            return dict(number=meta["number"],receipt=receipt)
        elif action in ("delete","revoke","download"):
            j=get(db,data["job"],"exercise")
            require(j["parent"]==owner,403)
            if action=="delete":
                db.execute("DELETE FROM galpi_form_packets WHERE parent=? OR id=?",(j["id"],j["id"]))
            else:
                r=get(db,data["target"],"recipient")
                require(r["parent"]==j["id"],403)
                if action=="download":
                    require(r["content"],404)
                    return dict(file=base64.b64encode(r["content"]).decode())
                meta=r["meta"];meta.pop("key",None);meta.pop("token",None)
                db.execute("UPDATE galpi_form_packets SET metadata=? WHERE id=?",(dump(meta),r["id"]))
        else:
            require(action=="list",404)
        jobs=[]
        for row in db.execute("SELECT id,metadata,expires FROM galpi_form_packets WHERE kind='exercise' AND parent=? AND expires>?",(owner,now())):
            targets=[dict(doc=t["id"],**{k:v for k,v in json.loads(t["metadata"]).items() if k in ("name","number","token")})
                     for t in db.execute("SELECT id,metadata FROM galpi_form_packets WHERE parent=? AND kind='recipient' ORDER BY rowid",(row["id"],))]
            jobs.append(dict(id=row["id"],title=json.loads(row["metadata"])["title"],expires=row["expires"],targets=targets))
        return dict(jobs=jobs,policy=policy)

async def handle(site,req,action):
    store=site.work.state.store
    if action=="available":
        with store.db() as db:
            return JSONResponse({"enabled":form_links.rules(db)["trial"]},headers={"Cache-Control":"no-store"})
    cookie=req.cookies.get(COOKIE,"")
    if not cookie:
        require(action=="list",403)
        cookie=secrets.token_hex(32)
    owner=digest(cookie.encode())
    try:
        raw=None
        filename=""
        if action in ("create","submit"):
            async with req.form(max_files=1,max_fields=1) as f:
                filename=f["file"].filename or ""
                raw=await f["file"].read(8*1024**2+1)
                data=json.loads(str(f["link"]))
        else:
            data=await req.json()
        if action.startswith("editor/"):
            from .form_editor import command
            if action=="editor/start":
                data["trial"]=data.pop("link")
            result=await asyncio.to_thread(command,site.work.state.onedit,"","",action[7:],data,exercise=True)
        elif action.startswith("write/"):
            result=await draft(site,req,data,action[6:],owner)
        else:
            result=await asyncio.to_thread(operate,store,owner,action,data,raw,filename)
        response=JSONResponse(result)
        if action=="list":
            response.set_cookie(COOKIE,cookie,secure=True,httponly=True,samesite="strict",max_age=86400)
        return response
    except (KeyError,ValueError,TypeError,RecursionError,AttributeError):
        raise HTTPException(422) from None

def approved(models,db,model):
    if models.closed:
        from .closed_models import Internal, state
        provider=models.allowed.get(model)
        require(isinstance(provider,Internal) and provider.slot==model and
                state(db)["active"].get(model)==provider.key,403)
    else:
        require(model in models.available(),403)
        provider=models.resolve(model)
    require(not models.pause_reason(provider.key),403)
    return provider


def reserve_cost(provider,model,report):
    # Conservative reservation: charge every possible stage and output retry for an
    # entire context at the highest configured rate. Never assume unpriced API use is free.
    if provider.key.startswith("closed/"):
        return 0
    from .model_usage import Settings, _month
    from .backend.compaction import policy
    from math import ceil
    rates=Settings().rate(model,_month(),long=True)
    if not rates:
        raise HTTPException(403)
    return ceil(max(rates.values())*policy(provider)[0].window*(4 if report else 2)/10000)


async def draft(site,req,data,model,exercise=""):
    store=site.work.state.store
    auth=data.pop("invitation",None)
    packet=form_writer.validate(data)
    link=form_agent.Link.model_validate(auth) if auth else None
    if not exercise:
        if link is None:
            raise HTTPException(403)
        key=digest(link.token.encode())
        await asyncio.to_thread(weekly_handoff.authorize,store,link,key)
    ticket=uid("F")
    def verify(reserve=False):
        with store.db() as db:
            if reserve:
                db.execute("BEGIN IMMEDIATE")
            if exercise:
                policy=options(db)
                job=exercise
                if link:
                    r,j=recipient(db,link)
                    require(stamp(r)==link.version,409)
                    job=j["id"]
            else:
                if link is None:
                    raise HTTPException(403)
                row,version=form_agent.target(db,"",link,key,store)
                require(not row["uploadOnly"] and link.version==version,409)
                policy=form_links.rules(db,row["org"])
                job=row["job"]
            require(policy["model"]==model and model,403)
            provider=approved(site.models,db,model)
            if reserve:
                cents=reserve_cost(provider,model,packet["mode"]=="report")
                entries=[json.loads(r[0]) for r in db.execute("SELECT metadata FROM galpi_form_packets WHERE kind='budget' AND parent=? AND expires>?",(job,now()))]
                require(len(entries)<policy["calls"] and cents+sum(e.get("cents",0) for e in entries)<=policy["cents"],429)
                principal=digest((link.token if link else job).encode())
                require(not any(e.get("owner")==principal and e.get("until",0)>now() for e in entries),429)
                if exercise:
                    # The global pool bounds anonymous use even if the browser clears its cookie.
                    require(db.execute("SELECT count(*) FROM galpi_form_packets WHERE kind='budget' AND expires>?",(now(),)).fetchone()[0]<100,429)
                save(db,ticket,job,"budget",now()+86400,dict(model=model,owner=principal,cents=cents,until=now()+540))
            return provider
    provider=await asyncio.to_thread(verify,True)
    def check():
        require(verify() is provider,403)
    def release():
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT metadata FROM galpi_form_packets WHERE id=?",(ticket,)).fetchone()
            if row:
                meta=json.loads(row[0])
                meta.pop("until",None)
                db.execute("UPDATE galpi_form_packets SET metadata=? WHERE id=?",(dump(meta),ticket))
    try:
        result=await form_writer.generate(packet,provider,check,req)
        await asyncio.to_thread(check)
        return result
    finally:
        await asyncio.to_thread(release)
