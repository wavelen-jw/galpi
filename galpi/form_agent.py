"""Authenticated, member-scoped form versions and explicit collection handoffs."""
import asyncio
import base64
import json
from typing import Annotated
from threading import BoundedSemaphore

from fastapi import Request, HTTPException
from pydantic import BaseModel, Field, ConfigDict

from . import (form_links, market_access, form_portable, collection, collection_close, collection_submit, collection_validation,
               form_writer, guest_edit, weekly_routes, weekly_handoff)
from .backend.store import uid, now, dump, digest
from .backend.extraction import MAX_UPLOAD, valid_empty_hwpx
from .backend.materials import ingest
from .team_access import require, original


def clean_form(content, name):
    # Untrusted clients cannot share a private work-in-progress as a form.
    try:
        _, obj, review = form_portable.unpack(content.encode())
        require(obj["title"] == name.strip(), 422)
        return review["file"]
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        raise HTTPException(422, "form") from None


def sharing_allowed(store, db, user):
    registry=getattr(store,"form_directory",None)
    if registry is None or market_access.recovering(db):
        return lambda peer: False
    orgs=registry.organizations
    config=market_access.policy(db)
    # Until a separate rule is set, retain the existing restrictions on
    # sharing skills and their templates at each end, including globally.
    for rule in config["rules"].values():
        rule.setdefault("form",rule.get("skill","open"))
    def allowed(peer):
        if not market_access.permits(config,orgs,user,orgs.get(peer,""),"form"):
            return False
        return not db.execute("SELECT 1 FROM settings WHERE name=? AND value='1'",
                              ("work.suspended."+peer,)).fetchone()
    return allowed


class Link(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc: str = Field(pattern=r"^T[0-9a-f]{16}$")
    token: str = Field(pattern=r"^[0-9a-f]{64}$")
    password: str = Field(default="",max_length=64)
    version: str = Field(default="",max_length=64)


def target(db, user, link, key, store=None):
    access, record = guest_edit.read(db,link.doc,key)
    require(weekly_routes.writable(db,user,access),403)
    row=db.execute("""SELECT t.id,t.name,t.applied,c.id AS job,c.title,c.manager,c.template
        FROM hwpx_targets t JOIN hwpx_collections c ON c.id=t.collection
        WHERE t.doc=? AND t.team=? AND c.manager=?
        AND NOT EXISTS (SELECT 1 FROM weekly_rounds WHERE job=c.id)""",
        (link.doc,access["team"],access["account"])).fetchone()
    require(row,403)
    opts=form_links.gate(db,link.doc,user,store)
    row=dict(row,**opts)
    last=db.execute("SELECT id FROM hwpx_submissions WHERE target=? ORDER BY rowid DESC LIMIT 1",(row["id"],)).fetchone()
    version=digest(dump([user,dict(row),key,record["verifier"],last and last[0]]).encode())
    return row,version


def packet(store, db, job, owner):
    row=collection.template(db,owner,job)
    raw=original(store,row)
    saved=db.execute("SELECT value FROM settings WHERE name=?",("forms.manifest."+job,)).fetchone()
    encoded=base64.b64encode(raw).decode()
    if saved:
        data=json.loads(saved[0])
        encoded=dump(dict(data,document=encoded))
    return dict(file=encoded,portable=bool(saved))


def exchange(store,user,link,raw=None):
    key=digest(link.token.encode())
    weekly_handoff.authorize(store,link,key)
    with store.db() as db:
        db.execute("BEGIN")
        row,version=target(db,user,link,key,store)
        revised=db.execute("SELECT content FROM galpi_form_packets WHERE id=? AND parent=? AND kind='edition'",
                           (row["replacement"],row["job"])).fetchone() if row["replacement"] else None
        require(not row["replacement"] or revised,409)
        if raw is None:
            latest=db.execute("""SELECT s.hash,h.number FROM hwpx_submissions h JOIN sources s ON s.id=h.source
                WHERE h.target=? ORDER BY h.rowid DESC LIMIT 1""",(row["id"],)).fetchone()
            content=(dict(file=base64.b64encode(revised[0]).decode(),portable=False) if revised else
                     packet(store,db,row["job"],row["manager"]))
            return dict(content,version=version,uploadOnly=row["uploadOnly"],replaced=bool(revised),
                        latest=dict(latest) if latest else None,model=form_links.rules(db,row["org"])["model"],
                        title=row["title"],name=row["name"],previous=bool(latest))
    require(link.version==version,409)
    require(raw and len(raw)<=MAX_UPLOAD and valid_empty_hwpx(raw),422)
    issues=collection_validation.inspect(store,row["job"],raw,revised[0] if revised else None)
    result={}
    def reserve(db,sid,status):
        require(status in ("extracted","partial"),422)
        current,stamp=target(db,user,link,key,store)
        require(stamp==version,409)
        db.execute("INSERT INTO galpi_editions VALUES(?,?,?)",(sid,sid,""))
        number=db.execute("SELECT coalesce(max(number),0)+1 FROM hwpx_submissions WHERE target=?",(row["id"],)).fetchone()[0]
        result.update(collection_submit.register(db,current["id"],"form",stamp,
                      dict(id=sid,number=number),current["applied"],issues=issues))
    ingest(store,"@account-"+row["manager"],"서식 제출본 "+uid("H")+".hwpx",raw,
           reserve_version=reserve,upload_limit=MAX_UPLOAD,defer_vectors=True,initial_approval=0)
    return dict(result,review=bool(issues))


def install(app,routes,user_auth):
    store=app.state.store
    path="/teams/forms"
    pending=set()
    # One bounded image/ZIP cleanup per web process. Never hold a write lock here.
    cleaning=BoundedSemaphore(1)

    @routes.post(path+"/collection/{job}/access")
    def access(user: Annotated[str,user_auth],job:str,data:dict):
        if data.get("action")=="read":
            with store.db() as db:
                collection.managed(db,user,job)
                return form_links.public_options(form_links.options(db,job))
        return form_links.configure(store,user,job,data)

    @routes.post(path+"/collection/{job}/replace")
    async def replacement(user: Annotated[str,user_auth],job:str,request:Request):
        size=request.headers.get("content-length","")
        require(size.isdecimal() and int(size)<=MAX_UPLOAD,413)
        return await asyncio.to_thread(form_links.replace,store,user,job,await request.body(),request.headers.get("x-edition"))

    @routes.post(path+"/editor/{action}")
    def editing(user: Annotated[str,user_auth],action:str,data:dict,request:Request):
        from . import form_editor
        return form_editor.command(app.state.onedit,user,request.scope.get("galpi.session",""),action,data)

    @routes.get(path)
    def library(user: Annotated[str,user_auth]):
        with store.db() as db:
            rows=db.execute("""SELECT f.owner,f.id,f.name,f.kind,f.version,f.created,f.owner=? AS mine,
                EXISTS(SELECT 1 FROM galpi_form_grants g WHERE g.form=f.id) AS shared
                FROM galpi_forms f WHERE owner=? OR (kind='form' AND EXISTS(
                  SELECT 1 FROM galpi_form_grants g WHERE g.form=f.id AND g.recipient=?))
                ORDER BY f.rowid DESC""",(user,user,user))
            permitted=sharing_allowed(store,db,user)
            return [{k:r[k] for k in r.keys() if k!="owner"} for r in rows
                    if r["mine"] or permitted(r["owner"])]

    @routes.get(path+"/pins")
    def pins(user: Annotated[str,user_auth]):
        with store.db() as db:
            return [k for k in ("form-fill","collection","weekly-report") if not db.execute(
                "SELECT 1 FROM settings WHERE name=?",("galpi.agent.hidden."+k+"."+user,)).fetchone()]

    @routes.post(path+"/collection/{job}/download")
    def selected(user: Annotated[str,user_auth],job:str,data:dict):
        from fastapi import Response
        return Response(form_links.selected(app.state.onedit,user,job,data.get("sources"),data.get("kind")),
                        media_type="application/octet-stream",headers={"Cache-Control":"private, no-store"})

    @routes.get(path+"/collection/{job}")
    def summary(user: Annotated[str,user_auth],job:str):
        with store.db() as db:
            return packet(store,db,job,user)

    @routes.get(path+"/item/{key}")
    def read(user: Annotated[str,user_auth],key:str):
        with store.db() as db:
            row=db.execute("""SELECT content,owner FROM galpi_forms WHERE id=? AND (owner=? OR
                (kind='form' AND EXISTS(SELECT 1 FROM galpi_form_grants WHERE form=? AND recipient=?)))""",
                (key,user,key,user)).fetchone()
            require(row and (row["owner"]==user or sharing_allowed(store,db,user)(row["owner"])))
            return dict(file=row[0])

    @routes.post(path+"/save")
    def save(user: Annotated[str,user_auth],data:dict):
        kind,name,content=data.get("kind"),data.get("name"),data.get("file")
        require(kind in ("draft","form") and isinstance(name,str) and name.strip() and
                len(name)<=120 and name.isprintable() and isinstance(content,str) and
                0<len(content.encode())<=44*1024**2 and "\0" not in content,422)
        name=name.strip()
        if kind=="form":
            require(cleaning.acquire(blocking=False),429)
            try:
                content=clean_form(content,name)
            finally:
                cleaning.release()
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            used=db.execute("SELECT coalesce(sum(octet_length(content)),0) FROM galpi_forms WHERE owner=?",(user,)).fetchone()[0]
            require(used+len(content.encode())<=256*1024**2,413)
            version=db.execute("SELECT coalesce(max(version),0)+1 FROM galpi_forms WHERE owner=? AND name=? AND kind=?",
                               (user,name,kind)).fetchone()[0]
            key=uid("F")
            db.execute("INSERT INTO galpi_forms(id,owner,kind,name,version,content,created) VALUES(?,?,?,?,?,?,?)",
                       (key,user,kind,name,version,content,now()))
            return dict(id=key,version=version)

    @routes.post(path+"/item/{key}")
    def manage(user: Annotated[str,user_auth],key:str,data:dict):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            item=db.execute("SELECT kind FROM galpi_forms WHERE owner=? AND id=?",(user,key)).fetchone()
            require(item)
            action=data.get("action")
            if action=="delete":
                db.execute("DELETE FROM galpi_forms WHERE id=?",(key,))
            elif action=="revoke":
                db.execute("DELETE FROM galpi_form_grants WHERE form=?",(key,))
            else:
                require(action=="share" and item[0]=="form",422)
                recipient=db.execute("SELECT workspace FROM galpi_accounts WHERE email=? AND first_login IS NOT NULL",
                                     (str(data.get("email","")).strip().lower(),)).fetchone()
                require(recipient and recipient[0]!=user and sharing_allowed(store,db,user)(recipient[0]),422)
                db.execute("INSERT INTO galpi_form_grants(form,recipient) VALUES(?,?) ON CONFLICT DO NOTHING",
                           (key,recipient[0]))
            return dict(ok=True)

    @routes.post(path+"/receive")
    def receive(user: Annotated[str,user_auth],data:dict):
        try:
            link=Link.model_validate(data)
        except ValueError:
            raise HTTPException(422, "form_link") from None
        return exchange(store,user,link)

    @routes.post(path+"/submit")
    async def send(user: Annotated[str,user_auth],request:Request):
        size=request.headers.get("content-length","")
        require(size.isdecimal() and int(size)<MAX_UPLOAD+8192,413)
        async with request.form(max_fields=1,max_files=1) as form:
            try:
                link=Link.model_validate_json(str(form["link"]))
                raw=await form["file"].read(MAX_UPLOAD+1)
            except (KeyError,AttributeError,ValueError):
                raise HTTPException(422) from None
        return await asyncio.to_thread(exchange,store,user,link,raw)

    @routes.post(path+"/write/{model}")
    async def write(user: Annotated[str,user_auth],model:str,data:dict,request:Request):
        packet=form_writer.validate(data)
        require(user not in pending,429)
        pending.add(user)
        try:
            provider=await asyncio.to_thread(form_writer.resolve,store,user,model)
            def verify():
                require(form_writer.resolve(store,user,model) is provider,403)
            result=await form_writer.generate(packet,provider,verify,request)
            await asyncio.to_thread(verify)
            return result
        finally:
            pending.discard(user)
