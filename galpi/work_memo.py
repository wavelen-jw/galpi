"""A single plain-text note per workspace, independent of file shares."""
import json
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import edition_pages, sharing, team_access, workspace
from .backend.store import digest, dump, uid


def key(owner, space):
    return "galpi.workspace-note." + digest(dump([owner, space]).encode())


def load(db, owner, space):
    row = db.execute("SELECT value FROM settings WHERE name=?", (key(owner, space),)).fetchone()
    return json.loads(row[0]) if row else {"text": "", "revision": ""}


class Note(BaseModel):
    space: str = ""
    team: str = ""
    revision: str = ""
    text: str | None = Field(None, max_length=4000)


def access(db, owner, op):
    edition_pages.member(owner)
    if bool(op.team) == bool(op.space):
        raise HTTPException(422)
    if op.team:
        membership = team_access.member(db, op.team, owner.removeprefix("@account-"))
        link = sharing.binding(db, op.team)
        if not link or link["series"] or link["doc"] or not link["space"]:
            raise HTTPException(404)
        owner, space = link["owner"], link["space"]
        writable = membership["role"] in ("owner", "edit")
    else:
        space, writable = op.space, True
    workspace.require_workspace(db, owner, space)
    share = sharing.lookup(db, owner, space)
    note = load(db, owner, space)
    if op.text is not None:
        if not writable:
            raise HTTPException(403)
        if note["revision"] != op.revision:
            raise HTTPException(409)
        updated = dict(text=op.text, revision=uid())
        if op.revision:
            changed = db.execute("UPDATE settings SET value=? WHERE name=? AND value=?",
                                 (dump(updated), key(owner, space), dump(note)))
        else:
            changed = db.execute("INSERT INTO settings(name,value) VALUES(?,?) ON CONFLICT(name) DO NOTHING",
                                 (key(owner, space), dump(updated)))
        if changed.rowcount != 1:
            raise HTTPException(409)
        note = updated
    return dict(**note, writable=writable, shared=bool(share))


def install(routes, store, auth):
    @routes.post("/workspace-note")
    def note(op: Note, owner: Annotated[str, auth]):
        with store.db() as db:
            db.execute("BEGIN" if op.text is None else "BEGIN IMMEDIATE")
            return access(db, owner, op)


def matching_notes(db, owner, spaces, question):
    """Search only the account's admitted spaces, without a second copy of note text."""
    from .recall import terms, _score
    words = terms(question)
    if not words:
        return []
    by_key = {key(owner, s): s for s in spaces if s}
    if not by_key:
        return []
    matches = []
    for name, value in db.execute("SELECT name,value FROM settings WHERE name IN (SELECT value FROM json_each(?))",
                                  (dump(list(by_key)),)):
        note = json.loads(value)
        score = _score(words, note["text"])
        if score:
            matches.append((score, by_key[name], note))
    return sorted(matches, key=lambda item: (-item[0], item[1]))[:3]
