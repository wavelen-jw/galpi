"""Version-specific reviews and a bounded, grant-scoped personal inbox."""
import json
from typing import Annotated
from fastapi import HTTPException
from pydantic import BaseModel, Field
from .backend.store import uid, now, dump


class Review(BaseModel):
    source: str
    grant: str = ""
    finish: bool = False


class ReadEvents(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=80)


def _items(db,key):
    row=db.execute("SELECT value FROM settings WHERE name=?",(key,)).fetchone()
    return json.loads(row[0]) if row else []


def notify(db,team,doc,source,actor,kind,*,recipient=None,grant=None):
    sender=db.execute("SELECT grant_id FROM team_members WHERE team=? AND account=? AND joined=1",
                      (team,actor)).fetchone()
    if not sender:
        return
    for target,account,role in db.execute("SELECT grant_id,account,role FROM team_members WHERE team=? AND joined=1 AND account<>?",
                                     (team,actor)).fetchall():
        if (kind=="검토 요청" and role not in ("owner","edit")) or (recipient and recipient!=account) or (grant and grant!=target):
            continue
        key="galpi.inbox."+target
        event=dict(id=uid(),actor=sender[0],doc=doc,source=source,kind=kind,created=now(),unread=True)
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(key,dump([event]+_items(db,key)[:49])))


def inbox(db,user):
    events=[]
    titles={}
    for team,title,raw in db.execute("""SELECT m.team,t.title,h.value FROM team_members m
            JOIN teams t ON t.id=m.team JOIN settings h ON h.name=('galpi.inbox.' || m.grant_id)
            WHERE m.account=? AND m.joined=1""",(user,)):
        titles[team]=title
        events.extend(dict(v,team=team) for v in json.loads(raw))
    events.sort(key=lambda v:v["created"],reverse=True)
    if not events:
        return []
    events=events[:80]
    docs={r["source"]:r for r in db.execute("""SELECT d.id,d.name,d.team,v.source,v.number
         FROM team_versions v JOIN team_docs d ON d.id=v.doc
         WHERE v.source IN (SELECT value FROM json_each(?))""",(dump([e["source"] for e in events]),))}
    people={r[0]:r[1] for r in db.execute("""SELECT m.grant_id,coalesce(nullif(a.display_name,''),a.email)
            FROM team_members m JOIN galpi_accounts a ON a.workspace=m.account
            WHERE m.grant_id IN (SELECT value FROM json_each(?)) AND m.joined=1""",
            (dump([e["actor"] for e in events]),))}
    visible=[]
    for e in events:
        d=docs.get(e["source"])
        if e["kind"]=="초대 수락" and not e["doc"] and not e["source"]:
            name,number=titles[e["team"]],0
        elif d and d["team"]==e["team"] and d["id"]==e["doc"]:
            name,number=d["name"],d["number"]
        else:
            continue
        visible.append(dict(e,name=name,number=number,actor=people.get(e["actor"],"이전 참여자")))
    return visible


def install(routes,store,auth):
    from .team_access import member, document, require

    @routes.get("/teams/notifications")
    def notifications(user:Annotated[str,auth]):
        with store.db() as db:
            db.execute("BEGIN")
            return inbox(db,user)

    def mark_read(user, ids):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            remaining=set(ids)
            for key,raw in db.execute("""SELECT h.name,h.value FROM team_members m JOIN settings h
                ON h.name=('galpi.inbox.' || m.grant_id) WHERE m.account=? AND m.joined=1""",(user,)).fetchall():
                entries=json.loads(raw)
                changed=False
                for entry in entries:
                    if entry["id"] in remaining:
                        remaining.remove(entry["id"])
                        entry["unread"]=False
                        changed=True
                if changed:
                    db.execute("UPDATE settings SET value=? WHERE name=?",(dump(entries),key))
                if not remaining:
                    return {}
            raise HTTPException(404)

    @routes.post("/teams/notifications/read")
    def acknowledge_visible(op:ReadEvents,user:Annotated[str,auth]):
        return mark_read(user,op.ids)

    @routes.put("/teams/notifications/{event}")
    def acknowledge(event:str,user:Annotated[str,auth]):
        return mark_read(user,[event])

    @routes.post("/teams/{team}/docs/{doc}/review")
    def request_review(team:str,doc:str,op:Review,user:Annotated[str,auth]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            actor=member(db,team,user,("owner","edit"))
            d=document(db,team,doc)
            require(d["head"]==op.source and d["final"]!=op.source,409)
            key="galpi.review."+doc
            if op.finish:
                require(db.execute("DELETE FROM settings WHERE name=? AND value=?",(key,op.source)).rowcount,409)
                db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",
                           ("galpi.review.finished."+op.source, str(now())))
            else:
                require(db.execute("""SELECT 1 FROM team_members WHERE team=? AND joined=1
                    AND role IN ('owner','edit') AND grant_id<>? AND (?='' OR grant_id=?)""",
                    (team,actor["grant_id"],op.grant,op.grant)).fetchone(),409)
                db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(key,op.source))
                notify(db,team,doc,op.source,user,"검토 요청",grant=op.grant)
        return {}
