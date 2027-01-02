"""Private author state. Never part of the skill catalog, grants or model frames."""
import json

from fastapi import HTTPException

from ..backend.store import dump, now, uid
from ..onedit.policy import check, exact, ident, record
from . import personal


def _name(owner, key):
    return f"studio.work.{owner}.{key}"


def _load(db, owner, key) -> dict:
    if key != "new":
        check(personal._read(db, owner, key)["owned"], "editor_skill_access", 403)
    row = db.execute("SELECT value FROM settings WHERE name=?", (_name(owner, key),)).fetchone()
    return json.loads(row[0]) if row else {"revision": ""}


def _draft_seed(store, db, owner, data):
    # Read the saved edition, never a notebook snapshot or a market/shared grant.
    from ..onedit.layout_map import validate
    pin = personal.Pin.model_validate(data)
    item = personal._read(db, owner, pin.key, pin.sha256)
    check(item["owned"] and not item["removed"], "editor_skill_access", 403)
    seed = {k: item[k] for k in ("title", "description", "tags", "outputType", "documentStyle") if k in item}
    seed["title"] = personal.copy_title(db, owner, item["title"])
    seed["prompt"] = personal._content(db, item)["prompt"]
    row = db.execute("SELECT value FROM settings WHERE name=?", ("studio.layout."+pin.key,)).fetchone()
    if row:
        layout = json.loads(row[0])
        try:
            validate(store, db, owner, layout)
        except (HTTPException, FileNotFoundError):
            seed["layoutUnavailable"] = True
        else:
            seed["layoutMap"] = layout
    return seed


def _put(db, owner, key, work):
    work.update(revision=uid(), updated=now())
    db.execute("""INSERT INTO settings(name,value) VALUES(?,?)
        ON CONFLICT(name) DO UPDATE SET value=excluded.value""", (_name(owner, key), dump(work)))
    return dict(revision=work["revision"], updated=work["updated"])


def _checkpoint(db, owner, data):
    exact(data, "key revision snapshot")
    key = ident(data["key"])
    work = _load(db, owner, key)
    check(data["revision"] == work["revision"], "editor_studio_conflict", 409)
    state = data["snapshot"]
    # A checkpoint keeps selections, reviewed text and input settings. Chat
    # bodies, model items and test answers are re-read under current grants.
    check(isinstance(state, dict) and isinstance(state["draft"]["rules"], list)
          and isinstance(state["draft"]["sources"], dict), "editor_input", 422)
    for part in state["turns"]:
        exact(part, "chat id role")
    for entry in (state.get("result"), state.get("previous")):
        if entry:
            for side in ("answer", "control"):
                if entry.get(side):
                    exact(entry[side], "chat id")
    check("result" not in state["trial"] and "previous" not in state["trial"], "editor_input", 422)
    if key != "new":
        personal._read(db, owner, key, state["base"])
    work["snapshot"] = state
    return _put(db, owner, key, work)


def _market(data):
    # Editing permits incomplete entries and separators. Normalize only at
    # publication, then require the same public metadata the author reviewed.
    tags = data.get("tags", [])
    check(isinstance(tags, list) and all(isinstance(tag, str) for tag in tags), "editor_input", 422)
    connection = data.get("connection")
    return (list(dict.fromkeys(tag.strip() for tag in tags if tag.strip())),
            data.get("outputType", "").strip(), data.get("documentStyle"),
            personal.Connection.model_validate(connection) if connection is not None else None)


def _publish(db, owner, data, store):
    # Both checks and both writes are in the personal-save transaction. Only
    # the public fields go through the skill service. A copy has no notebook.
    fields = dict(data)
    revision = fields.pop("studioRevision")
    key = fields.get("key", "new")
    work = _load(db, owner, key)
    check(revision and revision == work["revision"] and "snapshot" in work, "editor_studio_conflict", 409)
    state = work["snapshot"]
    draft = state["draft"]
    check(_market(state.get("market", {})) == _market(fields), "editor_studio_conflict", 409)
    prompt = "\n".join(("- " if r.get("bullet") and r["text"].strip() else "") + r["text"]
                       for r in draft["rules"]).strip()
    check(prompt == fields["prompt"].strip(), "editor_studio_conflict", 409)
    if key != "new":
        # Self-references would otherwise break the moment saving rotates
        # this skill's pin. Retain only the author's own replaced fields.
        current = personal._read(db, owner, key, fields["sha256"])
        check(state["base"] == current["sha256"], "editor_studio_conflict", 409)
        for origin in draft["sources"].values():
            if (origin.get("type") == "skill" and origin.get("key") == key
                    and origin.get("sha256") == current["sha256"]):
                origin["prior"] = dict(title=current["title"], description=current["description"],
                                       prompt=personal._content(db, current)["prompt"])
    layout = state.get("layoutMap")
    if layout is not None:
        from ..onedit.layout_map import validate
        validate(store, db, owner, layout)
    result = personal.action(db, owner, "personal-save", fields, store=store)
    # Private index only. The market edition and shared/copy paths never receive a file grant.
    skill_key = result["key"]
    if not isinstance(skill_key, str):
        raise ValueError("Invalid saved skill key")
    name = "studio.layout." + skill_key
    if layout is None:
        result.pop("hasLayout", None)
        db.execute("DELETE FROM settings WHERE name=?", (name,))
    else:
        result["hasLayout"] = True
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (name, dump(layout)))
    result.pop("layoutStatus", None)
    from .link_status import annotate
    annotate(db, owner, result, layout, saving=True)
    if key == "new":
        db.execute("DELETE FROM settings WHERE name=?", (_name(owner, key),))
    _put(db, owner, result["key"], dict(saved=state))
    return result


def _excerpt(db, owner, data):
    exact(data, "id quote")
    source = ident(data["id"])
    record(db, owner, source)
    raw = data["quote"]
    check(isinstance(raw, str) and 0 < len(raw.strip()) <= 200, "editor_input", 422)
    quote = " ".join(raw.split())
    # Scan owner-visible text only. Return the matching passage, not
    # all preceding pages, and don't silently substitute a merely similar one.
    for row in db.execute("SELECT n,loc,body FROM blocks WHERE source=? ORDER BY n", (source,)):
        if quote in " ".join(row["body"].split()):
            return dict(rows=[dict(row)], matched=True)
    return dict(rows=[], matched=False)


def _history(db, owner, data):
    exact(data, "offset")
    offset = data["offset"]
    check(type(offset) is int and 0 <= offset < 2**31, "editor_input", 422)
    # Include older standalone runs, even ones without a surviving browser
    # checkpoint. Only open the full turn on an explicit selection.
    rows = db.execute("""SELECT c.id AS chat, c.title, t.id, t.created, t.status
        FROM active_chats c JOIN turns t ON t.id=c.head AND t.owner=c.owner
        JOIN settings m ON m.name='studio.turn.'||t.id AND m.value=c.id
        WHERE c.owner=? AND NOT EXISTS (SELECT 1 FROM withheld w WHERE w.owner=c.owner AND w.turn=t.id)
        ORDER BY t.created DESC,c.id DESC LIMIT 21 OFFSET ?""", (owner, offset)).fetchall()
    return dict(items=[dict(r) for r in rows[:20]], more=len(rows)>20)


def action(db, owner, name, data, *, store=None):
    if name == "personal-delete":
        result = personal.action(db, owner, name, data)
        db.execute("DELETE FROM settings WHERE name=?", (_name(owner, data["key"]),))
        db.execute("DELETE FROM settings WHERE name=?", ("studio.layout." + data["key"],))
        return result
    check(personal._account(owner), "editor_skill_access", 403)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE" if name in ("personal-save", "studio-checkpoint") else "BEGIN")
    if name == "studio-load":
        if "sha256" in data:
            return _draft_seed(store, db, owner, data)
        exact(data, "key")
        return _load(db, owner, ident(data["key"]))
    if name == "studio-checkpoint":
        return _checkpoint(db, owner, data)
    if name == "personal-save":
        return _publish(db, owner, data, store)
    if name == "studio-excerpt":
        return _excerpt(db, owner, data)
    if name == "studio-history":
        return _history(db, owner, data)
    raise HTTPException(404, "editor_input")
