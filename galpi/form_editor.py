"""Galpi host for a checked local copy. A grant cannot open account files or save them."""
from types import SimpleNamespace
import secrets
from fastapi import HTTPException
from .backend.store import digest
from .backend.extraction import MAX_UPLOAD
from .onedit import transient
from .onedit.policy import RESUME_WINDOW, Session, check, fingerprint, ident, matches, ms, sha
from .web_access import identify
from . import form_agent, weekly_handoff

SCOPES=("read","edit","lifecycle","save","release-export-v1")
ALLOWED={"connect","getCapabilities","getState","openDocument","exportDocument","releaseExport"}

def validate(db,s,store=None):
    ref=s.submission
    if s.web_session:
        check(identify(db,s.web_session)==ref["user"])
    if ref.get("trial"):
        from .form_trial import verify
        verify(db,ref)
    else:
        row,stamp=form_agent.target(db,ref["user"],SimpleNamespace(doc=ref["doc"]),ref["key"],store)
        check(not row["uploadOnly"] and ref["stamp"]==stamp,"changed",409)

def command(bridge,user,login,action,data,*,exercise=False):
    require_trial = action=="start" and exercise
    check(isinstance(data,dict) and ("trial" in data)==require_trial)
    if require_trial:
        check(data["trial"] and not user and not login)
    store=bridge.store
    if action=="start" and not data.get("trial"):
        try:
            link=form_agent.Link.model_validate(data.get("link"))
        except ValueError:
            raise HTTPException(422) from None
        key=digest(link.token.encode())
        weekly_handoff.authorize(store,link,key)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if action=="start":
            size=data.get("size")
            check(type(size) is int and 0<size<=MAX_UPLOAD,"size",413)
            if data.get("trial"):
                from .form_trial import scope
                ref=scope(db,data["trial"])
            else:
                ref=dict(doc=link.doc,user=user,key=key,stamp=link.version)
            token,ticket=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
            s=Session("@submission-"+secrets.token_hex(16),"submission",0,digest(token.encode()),digest(ticket.encode()),
                      permissions=SCOPES,submission=ref,web_session=login)
            validate(db,s,store)
            db.execute("DELETE FROM editor_transient WHERE expires<=?",(ms()-RESUME_WINDOW,))
            check(db.execute("SELECT count(*) FROM editor_transient WHERE expires>? AND data LIKE ?",
                             (ms(),'%@submission-%')).fetchone()[0]<128,"busy",429)
            destination=dict(documentId=secrets.token_hex(16),workingCopyId=secrets.token_hex(16),
                             hostVersion="form-"+ref["stamp"][:24])
            file=dict(sha256=sha(data.get("sha256")),byteLength=size,fileName="작성본.hwpx",
                      format="hwpx",scope="edit",destination=destination)
            s.draft=dict(source=None,destination=destination,file=file,operationId=secrets.token_hex(16),expiresAt=ms()+180000)
            transient.track(bridge,db,s)
            return dict(sessionId=s.sid,sessionProof=token,ticket=ticket,editorOrigin=bridge.config.editor,
                        permissions=SCOPES,**s.draft)
        sid=ident(data.get("sessionId"))
        if action=="close":
            # A successful submission invalidates the stamp immediately. Cleanup only,
            # with the same proof and login. Never reopen a stale editor session.
            import json
            row=db.execute("SELECT data FROM editor_transient WHERE sid=?",(sid,)).fetchone()
            if row:
                saved=json.loads(row[0])["session"]
                ref=saved.get("submission")
                check(ref and ref.get("user","")==user and saved["web_session"]==login
                      and matches(data.get("sessionProof"),saved["proof"]))
                db.execute("DELETE FROM editor_transient WHERE sid=?",(sid,))
            return {"ok":True}
        s=transient.load(bridge,db,sid)
        check(s.submission and s.submission.get("user","")==user and login==s.web_session and matches(data.get("sessionProof"),s.proof))
        check(action=="approve")
        s.same(data.get("binding"))
        d=s.draft
        if not d:
            raise HTTPException(403, "editor_denied")
        check(not s.permit and not s.active and d["expiresAt"]>ms())
        value=fingerprint(["onedit-host",2,"1.0","checked-open-v1",s.sid,d["operationId"],s.current,d["file"],d["expiresAt"]])
        check(data.get("digest")==value)
        proof=secrets.token_urlsafe(32)
        claims=dict(digest=value,sessionId=s.sid,expiresAt=d["expiresAt"])
        s.permit=dict(method="openDocument",file=d["file"],destination=d["destination"],
                      operation=dict(id=d["operationId"],kind="openDocument",phase="authorize-write"),
                      claims=claims,proof=digest(proof.encode()),until=d["expiresAt"],remaining=2)
        return dict(claims,proof=proof)
