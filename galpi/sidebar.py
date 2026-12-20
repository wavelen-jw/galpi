"""Account navigation only. Sections (legacy project ids) never change a chat's ACL or search scope."""
import hashlib
import json
import secrets
import unicodedata

from starlette.exceptions import HTTPException

from . import shared, web_access

PINNED = "pinned"
RECENT = "recent"


def _name(value):
    if not isinstance(value, str) or not value.strip() or any(
            unicodedata.category(c) in ("Cc", "Cs") for c in value):
        raise HTTPException(400)
    return value.strip()


def _insert(ids, item, anchor, after):
    if item in ids:
        ids.remove(item)
    if anchor is None:
        ids.insert(0, item)
    elif anchor in ids:
        ids.insert(ids.index(anchor) + int(after), item)
    else:
        raise HTTPException(409)


def _change(db, state, chats, op):
    """Change one known object, never accept a client-supplied layout or owner."""
    if not isinstance(op, dict) or type(op.get("version")) is not int:
        raise HTTPException(400)
    if op["version"] != state["version"]:
        raise HTTPException(409)
    action, item = op.get("action"), op.get("id")
    projects = state["projects"]
    names = {p["id"]: p for p in projects}
    members, pinned, order = state["members"], state["pinned"], state["order"]
    if action == "addProject":
        project = {"id": "P"+secrets.token_hex(10), "title": _name(op.get("title"))}
        projects.append(project)
        if "id" not in op:
            return
        # Creating a folder from a conversation and moving it are one transaction.
        names[project["id"]] = project
        action, op = "move", {"to": project["id"]}
    if not isinstance(item, str):
        raise HTTPException(400)
    if action == "collapseProject":
        if item not in names or type(op.get("collapsed")) is not bool:
            raise HTTPException(400)
        names[item]["collapsed"] = op["collapsed"]
        return
    if action in ("renameProject", "deleteProject", "moveProject"):
        if item not in names:
            raise HTTPException(404)
        if action == "renameProject":
            names[item]["title"] = _name(op.get("title"))
        elif action == "moveProject":
            ids = list(names)
            _insert(ids, item, op.get("anchor"), op.get("after") is True)
            projects[:] = [names[i] for i in ids]
        else:
            projects.remove(names[item])
            order.pop(item, None)
            state["members"] = {c: p for c, p in members.items() if p != item}
        return
    if action == "resetOrder":
        if item != RECENT and item not in names:
            raise HTTPException(404)
        order.pop(item, None)
        return
    if item not in chats:
        raise HTTPException(404)
    if action == "rename":
        title = _name(op.get("title"))
        db.execute("UPDATE chats SET title=? WHERE id=? AND owner=?", (title, item, chats[item]["owner"]))
        chats[item]["title"] = title
        return
    if action == "unpin":
        if item in pinned:
            pinned.remove(item)
        return
    if action != "move":
        raise HTTPException(400)
    destination, anchor = op.get("to"), op.get("anchor")
    if not isinstance(destination, str) or (destination not in (RECENT, PINNED) and destination not in names):
        raise HTTPException(404)
    if anchor is not None and (not isinstance(anchor, str) or anchor not in chats or anchor == item):
        raise HTTPException(404)
    if destination == PINNED:
        # Pinning changes visibility, not project membership.
        _insert(pinned, item, anchor, op.get("after") is True)
        return
    if item in pinned:
        pinned.remove(item)
    if anchor is not None and (anchor in pinned or members.get(anchor, RECENT) != destination):
        raise HTTPException(409)
    previous = members.pop(item, RECENT)
    if item in order.get(previous, ()):
        order[previous].remove(item)
    if destination != RECENT:
        members[item] = destination
        names[destination].pop("collapsed", None)
    if anchor is not None or destination in order:
        ids = _ordered(state, chats, destination)
        _insert(ids, item, anchor, op.get("after") is True)
        order[destination] = ids


def _ordered(state, chats, group):
    # Unordered, newly created chats are always at the top. The rest keep the
    # order chosen by the user, even when a later message changes updated.
    saved = state["order"].get(group, [])
    known = set(saved)
    return [c for c in chats if c not in known and state["members"].get(c, RECENT) == group] + saved


def sidebar(store, session, browser, expected, models, op=None, pages=None, focus=None, previous=None):
    if pages is not None and (not pages.isascii() or not pages.isdecimal() or not 1 <= len(pages) <= 8 or int(pages)<1):
        raise HTTPException(400)
    with store() as db:
        db.execute("BEGIN IMMEDIATE" if op is not None else "BEGIN")
        uid = web_access.owner(db, session, browser)
        if not uid or uid != expected:
            raise HTTPException(401)
        member = session.startswith("work.account-session.")
        owners = {(shared.library(uid,m) if member else m+"-"+uid): m for m in models}
        destinations = {p.key: k for k,p in models.items() if k in shared.ACCOUNT_MODELS} if member else {}
        key = web_access.key("sidebar", uid)
        record = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
        state: dict = json.loads(record[0]) if record else dict(version=0, projects=[], pinned=[], order={}, members={})
        rows = db.execute("""SELECT id,owner,title,updated,head,
                          (SELECT provider FROM turns WHERE id=c.head AND owner=c.owner) AS last,
                          (SELECT status FROM turns WHERE id=c.head AND owner=c.owner) AS head_status
                          FROM active_chats c WHERE owner IN (SELECT value FROM json_each(?))
                          ORDER BY updated DESC,rowid DESC""", (json.dumps(list(owners)),))
        chats = {r["id"]: dict(r) for r in rows}
        # Forget deleted identifiers. Never return metadata for an unavailable library.
        known = set(chats) | {r[0] for r in db.execute("""SELECT c.id FROM chats c JOIN chat_trash t ON t.chat=c.id
            WHERE c.owner IN (SELECT value FROM json_each(?))""",(json.dumps(list(owners)),))}
        state["pinned"] = [c for c in state["pinned"] if c in known]
        state["members"] = {c: p for c, p in state["members"].items() if c in known}
        state["order"] = {g: [c for c in ids if c in known] for g, ids in state["order"].items()}
        if op is not None:
            _change(db, state, chats, op)
            state["version"] += 1
            db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES (?,?)", (key, json.dumps(state)))
        pinned = set(state["pinned"])
        # Return one ordered view with no owners, messages, attachments or personal settings.
        ranks = {c: i for i, c in enumerate(state["pinned"])}
        for group, ids in state["order"].items():
            ranks.update({c: i for i, c in enumerate(ids) if c not in pinned})
        result = []
        for cid in sorted(chats, key=lambda c: ranks.get(c, -1)):
            row = chats[cid]
            storage = owners[row.pop("owner")]
            last = (row.pop("last") or "").partition("/history=")[0]
            if storage in shared.ACCOUNT_MODELS:
                storage = destinations.get(last, storage)
            result.append(dict(row, storage=storage, pinned=cid in pinned,
                               project=state["members"].get(cid)))
        view: dict = dict(version=state["version"], projects=state["projects"], manual=list(state["order"]), chats=result)
        if pages is None:
            return view
        # Page each open group in its existing order. Keep the active chat available
        # for cross-device deletion detection even when it falls outside the window.
        limit = int(pages) * 30
        collapsed = {p["id"] for p in state["projects"] if p.get("collapsed")}
        counts: dict[str, int] = {}
        more = set()
        prefix, tail = [], []
        for item in result:
            key = PINNED if item["pinned"] else item["project"] or RECENT
            if key in collapsed:
                continue
            n = counts[key] = counts.get(key, 0) + 1
            if n > limit:
                more.add(key)
            elif n <= limit - 30:
                prefix.append(item)
            else:
                tail.append(item)

        def stamp(rows):
            # Only append if already loaded rows and their order still match.
            return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()

        window = prefix + tail
        # Use the original iteration order for a stable prefix on the next page.
        visible = {r["id"] for r in window}
        cursor = stamp([r for r in result if r["id"] in visible])
        append = bool(previous and previous == stamp(prefix))
        view.update(chats=tail if append else window, append=append, cursor=cursor, more=sorted(more),
                    running=any(r["head_status"] == "running" for r in result),
                    focused=next((r for r in result if r["id"] == focus and focus not in visible), None))
        return view
