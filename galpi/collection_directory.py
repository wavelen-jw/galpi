"""Read member-visible WORKS contacts. Persist only explicitly saved private lists."""
import json
from typing import Annotated

from fastapi import HTTPException, Response
from pydantic import BaseModel

from . import works_auth
from .backend.store import digest, dump, uid
from .collection_messages import clean
from .collection_roster import EMAIL
from .collection_works import WorksError
from .works_government import resolve
from .team_access import require


def pages(session, path, field, **filters):
    seen = set()
    while True:
        result = session.get(path, filters, directory=True)
        rows = result[field]
        if not isinstance(rows, list):
            raise ValueError
        yield from rows
        cursor = (result.get("responseMetaData") or {}).get("nextCursor")
        if not cursor:
            return
        if not isinstance(cursor, str) or cursor in seen:
            raise ValueError
        seen.add(cursor)
        filters["cursor"] = cursor


def primary(items, key):
    values = items or []
    preferred = [item for item in values if item.get("primary")] or values
    return clean(preferred[0].get(key)) if len(preferred) == 1 else ""


def recipient(item):
    person = item.get("contactName") or {}
    email = primary(item.get("emails"), "email").casefold()
    return dict(name=primary(item.get("organizations"), "name"),
                person=clean(person.get("lastName")) + clean(person.get("firstName")),
                email=email if EMAIL.fullmatch(email) else "")


class Lookup(BaseModel):
    generation: str
    # Missing selects tags. An explicit empty string selects all accessible contacts.
    tag: str | None = None


class Address(BaseModel):
    name: str
    email: str = ""


class Edit(BaseModel):
    title: str
    rows: list[Address] | None = None
    revision: str = ""


def groups(db, user):
    key = "galpi.collection.groups." + digest(user.encode())
    row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
    return key, json.loads(row[0]) if row else {}


def install(app, routes, user_auth):
    store = app.state.store

    @routes.post("/teams/collections/directory")
    def lookup(op: Lookup, user: Annotated[str, user_auth], response: Response):
        response.headers["Cache-Control"] = "no-store"
        try:
            session = works_auth.Session(store, user)
            require(session.generation == op.generation and
                    session.config == resolve(store, user, app.state.onedit.config.host), 409)
            with store.db() as db:
                value = session.config.unseal(user, session.check(db)["sealed"])
            require("contact.read" in works_auth.scopes(value.get("scope", "")), 403)
            if op.tag is None:
                return [dict(id=r["contactTagId"], name=r["contactTagName"], company=r.get("type") == "COMPANY")
                        for r in pages(session, "/contact-tags", "contactTags")]
            params = {"contactTagId": op.tag} if op.tag else {}
            contacts = pages(session, "/contacts", "contacts", **params)
            return [recipient(r) for r in contacts]
        except (WorksError, KeyError, TypeError, AttributeError, ValueError):
            raise HTTPException(503, "directory_unavailable") from None

    @routes.get("/teams/collections/groups")
    def saved(user: Annotated[str, user_auth], response: Response):
        response.headers["Cache-Control"] = "no-store"
        with store.db() as db:
            return list(groups(db, user)[1].values())

    @routes.post("/teams/collections/groups")
    def save(op: Edit, user: Annotated[str, user_auth]):
        title = clean(op.title)
        require(title, 422)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            key, current = groups(db, user)
            require(current.get(title, {}).get("revision", "") == op.revision, 409)
            if op.rows is None:
                require(title in current)
                del current[title]
            else:
                pairs = dict.fromkeys((clean(r.name), r.email.strip().casefold()) for r in op.rows)
                require(pairs and all(name and (not email or EMAIL.fullmatch(email)) and
                                      "\0" not in email for name, email in pairs), 422)
                current[title] = dict(title=title, revision=uid(),
                                      rows=[dict(name=n, email=e) for n, e in pairs])
            db.execute("""INSERT INTO settings(name,value) VALUES(?,?)
                          ON CONFLICT(name) DO UPDATE SET value=excluded.value""", (key, dump(current)))
            return list(current.values())
