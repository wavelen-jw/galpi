"""Account sidebar metadata only. Resolve permissions and latest editions on each read."""
import json

from . import editions
from .backend.store import digest


def rows(db, user, extra_source=None):
    """Resolve file-only pins against the same live, owner-scoped edition view as history."""
    owner = "@account-" + user
    pins = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.docpins."+user,)).fetchone()
    pinned = json.loads(pins[0]) if pins else []
    items = {}
    personal = db.execute("""
        SELECT d.source,d.chat,d.touched,c.head,n.bucket FROM galpi_desk d
        JOIN active_chats c ON c.id=d.chat AND c.owner=d.owner
        LEFT JOIN chat_nav n ON n.chat=c.id AND n.owner=c.owner
        WHERE d.owner=? AND d.source IS NOT NULL AND d.head IS NULL
        UNION ALL
        SELECT l.source,l.chat,s.created*1000,c.head,n.bucket FROM galpi_file_links l
        JOIN sources s ON s.id=l.source JOIN active_chats c ON c.id=l.chat AND c.owner=s.owner
        LEFT JOIN chat_nav n ON n.chat=c.id AND n.owner=c.owner
        WHERE s.owner=? ORDER BY touched DESC
    """, (owner,owner)).fetchall()
    by_source = {}
    for r in personal:
        by_source.setdefault(r["source"], []).append(r)
    saved = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.docanchors."+user,)).fetchone()
    anchors = set(json.loads(saved[0]) if saved else [])
    if extra_source:
        anchors.add(extra_source)
    if by_source or anchors:
        for group in editions.families(db, owner, anchors=list(anchors.union(by_source))):
            doc = group[0]
            if not doc["name"].lower().endswith(".hwpx"):
                continue
            links = sorted((link for v in group for link in by_source.get(v["id"], ())),
                           key=lambda x:x["touched"], reverse=True)
            key = doc["series"] or doc["id"], doc["workspace"]
            if not links:
                if any(v["id"] in anchors for v in group):
                    items[key] = dict(name=doc["name"], source=doc["id"], touched=0, fileOnly=True,
                                      chats=[], bucket=None, chat=None)
                continue
            chats = list(dict.fromkeys(l["chat"] for l in links if l["head"]))
            items[key] = dict(name=doc["name"], source=doc["id"], touched=links[0]["touched"],
                              chat=chats[0] if chats else None, chats=chats,
                              bucket=next((l["bucket"] for l in links if l["head"]),None))
    for r in db.execute("""
        SELECT d.id,d.name,d.team,b.series,b.space,b.owner,h.value FROM team_members m
        JOIN team_docs d ON d.team=m.team
        JOIN settings h ON h.name=('galpi.edit.' || m.grant_id || '.' || d.id)
        LEFT JOIN galpi_shares b ON b.doc=d.id
        WHERE m.account=? AND m.joined=1 AND m.role IN ('owner','edit')
        UNION ALL
        SELECT d.id,d.name,d.team,NULL,NULL,NULL,h.value
        FROM team_room_access a JOIN team_rooms r ON r.room=a.room
        JOIN team_docs d ON d.id=r.doc
        JOIN settings h ON h.name=('galpi.edit.' || a.grant_id || '.' || d.id)
        WHERE a.account=? AND a.kind IN ('participant','viewer')
        AND NOT EXISTS (SELECT 1 FROM team_members m WHERE m.team=d.team AND m.account=a.account AND m.joined=1)
    """,(user,user)):
        if not r["name"].lower().endswith(".hwpx"):
            continue
        key = (r["series"],r["space"]) if r["owner"]==owner else (r["id"],None)
        old = items.get(key,{})
        items[key] = dict(chats=old.get("chats",[]),bucket=old.get("bucket"),name=r["name"],team=r["team"],doc=r["id"],chat=old.get("chat"),
                          touched=max(int(r["value"]),old.get("touched",0)))
    from .workspace import bucket
    result = []
    for key,item in items.items():
        if key[1]:
            item["bucket"] = bucket(key[1])
        ident = digest(json.dumps(key).encode())
        if not item.get("fileOnly") or ident in pinned or item.get("source") == extra_source:
            result.append(dict(item,key=ident,pinned=ident in pinned))
    return sorted(result, key=position, reverse=True)


def position(doc):
    return doc["touched"], doc["key"]


def history_page(items, after):
    older = [d for d in items if not d.get("fileOnly") and position(d) < after]
    return [dict(d, more=i == 9 and len(older) > 10) for i, d in enumerate(older[:10])]
