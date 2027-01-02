"""Private display metadata only. Never resolve a grant or substitute a newer source."""
import json

from ..backend.store import dump
from ..editions import families
from ..shared import Member


def editions(db, owner, ids):
    if not ids or not isinstance(owner, Member):
        return {}
    result = {}
    for group in families(db, owner, anchors=list(ids)):
        latest = group[0]
        for row in group:
            if row["id"] not in ids or row["workspace"] is None:
                continue
            state = dict(name=row["name"], version=row["version"], workspace=row["workspace"],
                         approved=row["approved"] == 1, blocked=row["approved"] == 0,
                         latest=latest["version"])
            if latest["id"] != row["id"]:
                state.update(newer=latest["id"], latestName=latest["name"],
                             latestApproved=latest["approved"] == 1)
            result[row["id"]] = state
    return result


def annotate(db, owner, item, layout, saving=False):
    """Remember name and workspace at link time, even if moving later removes the handle."""
    key = "studio.links." + item["key"]
    row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
    previous = json.loads(row[0]) if row else {}
    saved = {}
    refs = {a["id"]: (a["original"], a) for a in item["attachments"] if a.get("original")}
    if layout:
        from ..onedit.templates import LIST
        handle = layout["handle"]
        template = db.execute(LIST + " AND t.handle=?", (owner, handle)).fetchone()
        source = template["id"] if template else previous.get(handle, {}).get("source")
        info = item["layoutStatus"] = dict(connected=bool(template))
        if template:
            info["scope"] = template["workspace"]
        refs[handle] = source, info
    current = editions(db, owner, {sid for sid, _ in refs.values() if sid})
    for token, (sid, target) in refs.items():
        old = previous.get(token)
        live = current.get(sid)
        if live:
            old = old or dict(source=sid, name=target.get("name", live["name"]),
                              version=live["version"], workspace=live["workspace"])
            target["edition"] = dict(live, renamed=old["name"] != live["name"],
                                     moved=old["workspace"] != live["workspace"])
        elif old:
            target["edition"] = dict(name=old["name"], version=old["version"], missing=True)
        if old:
            saved[token] = old
    if saving and saved != previous:
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, dump(saved)))
