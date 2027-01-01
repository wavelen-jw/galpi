"""Live actions are bound to one redeemed seat, never a team-wide account."""
import asyncio
import json
import secrets
from typing import Literal
from urllib.parse import quote

import httpx
from fastapi import HTTPException
from pydantic import Field
from starlette.responses import JSONResponse, Response

from . import collection_close, form_links, guest_edit
from .backend.store import digest, now, uid
from .collection_submit import Session
from .team_access import document, original, require, source_row
from .team_panel import position


class Action(Session):
    credential: str = Field(pattern="^[a-f0-9]{64}$")
    operation: Literal["save", "download", "comment"]
    generation: int = Field(ge=0, lt=2**53)
    edition: int = Field(ge=0, lt=2**53)
    revision: int = Field(ge=0, lt=2**53)
    head: int = Field(ge=0, lt=2**53)
    text: str = Field(default="", max_length=2000)


class GuestCheckpoint:
    """Reuse snapshot's locked save and idempotent room point without submitting."""

    def __init__(self, data, store):
        self.data = data
        self.store = store

    def matches(self, point):
        return all(getattr(self.data, k) == point[k] for k in ("generation","edition","revision","head"))

    def check(self, db, team, doc, room):
        data = self.data
        require(room == data.room, 403)
        for key, rec, sid, item in guest_edit._sessions(db, room):
            if key != doc or sid != data.sessionId:
                continue
            require(rec.get("version")==2 and not rec.get("members") and item.get("actions")
                    and item.get("ticket") and item.get("browser")
                    and secrets.compare_digest(item["actions"], digest(data.credential.encode())), 403)
            require(item["generation"]==data.generation and item["edition"]==data.edition,409)
            require(rec.get("download") if data.operation=="download" else not item.get("viewer"),403)
            job = db.execute("SELECT collection FROM hwpx_targets WHERE team=? AND doc=?",(team,doc)).fetchone()
            if job:
                require(not db.execute("SELECT 1 FROM weekly_rounds WHERE job=?", (job[0],)).fetchone(),403)
                collection_close.ensure_open(db, job[0])
                form_links.gate(db,doc,None,self.store,editor=True)
            return "@guest:"+item["alias"]
        raise HTTPException(403)

    def inspect(self, store, raw):
        return []

    def record(self, db, saved, issues):
        return dict(number=saved["number"],point=self.data.head)


async def perform(panel, req):
    require(getattr(panel,"panel",None) and req.method=="POST",404)
    require(req.headers.get("content-type")=="application/json",415)
    raw=bytearray()
    async for part in req.stream():
        require(len(raw)+len(part)<=10000,413)
        raw.extend(part)
    try:
        data=Action.model_validate(json.loads(raw))
    except (ValueError,RecursionError):
        raise HTTPException(422) from None
    checkpoint=GuestCheckpoint(data,panel.store)
    with panel.store.db() as db:
        db.execute("BEGIN IMMEDIATE" if data.operation=="comment" else "BEGIN")
        room=db.execute("SELECT r.*,d.team FROM team_rooms r JOIN team_docs d ON d.id=r.doc WHERE room=?", (data.room,)).fetchone()
        require(room,403)
        team,doc=room["team"],room["doc"]
        actor=checkpoint.check(db,team,doc,data.room)
        d=document(db,team,doc)
        sha=source_row(db,doc,room["base"])["hash"]
        if data.operation=="comment":
            require(data.text.strip(),422)
            db.execute("INSERT INTO team_notes VALUES(?,?,?,?,?,?,0)",(uid(),doc,d["head"],actor,data.text.strip(),now()))
            return JSONResponse({"ok":True})
    try:
        if data.operation=="save":
            return JSONResponse(await panel.snapshot(team,doc,actor,d,room,sha,False,"",submission=checkpoint))
        # Download the synchronized point only. Never commit a version to download it.
        point=position((await panel.rpc(room,"status")).json(),data.room,sha)
        require(checkpoint.matches(point),409)
        if data.head:
            stamp={"room":data.room,**point}
            exported=await panel.rpc(room,"export",**stamp)
            content=exported.content
            require(all(exported.headers.get("x-"+k)==str(v) for k,v in dict(stamp,original=1).items())
                    and exported.headers.get("x-sha")==digest(content)
                    and exported.headers.get("content-length")==str(len(content)),502)
        else:
            with panel.store.db() as db:
                row=source_row(db,doc,room["base"])
            content=await asyncio.to_thread(original,panel.store,row)
        with panel.store.db() as db:
            db.execute("BEGIN")
            checkpoint.check(db,team,doc,data.room)
            panel.bound(db,data.room,point)
        return Response(content,media_type="application/octet-stream",headers={
            "Cache-Control":"private, no-store",
            "Content-Disposition":"attachment; filename*=UTF-8''"+quote(d["name"],safe="")})
    except (httpx.HTTPError,OSError,ValueError):
        raise HTTPException(503,"link_offline") from None
