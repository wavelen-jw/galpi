"""Send one saved plan to the next weekly round without sharing its library or inputs."""

import asyncio
from datetime import date, timedelta
import json
from typing import Annotated

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import weekly_deliveries
from . import collection_close, collection_review, collection_submit, collection_validation
from . import collection_weekly as weekly, editions, guest_edit, team_access, weekly_department, weekly_routes
from .backend.extraction import MAX_UPLOAD
from .backend.materials import ingest
from .backend.store import digest, dump, uid


class Handoff(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: str = Field(pattern=r"^D[0-9a-f]{16}$")
    doc: str = Field(default="", pattern=r"^T[0-9a-f]{16}$")
    token: str = Field(default="", pattern=r"^[0-9a-f]{64}$")
    route: str = Field(default="", pattern=r"^R[0-9a-f]{16}$")
    level: weekly_department.Level | None = None
    remember: bool = False
    password: str = Field(default="", max_length=64)
    confirm: bool = False
    version: str = ""


def check(ok, reason, status=409):
    if not ok:
        raise HTTPException(status, "weekly_handoff_" + reason)


def saved(store, db, user, source):
    """Resolve the generated root through the owner's immutable edition chain."""
    owner = "@account-" + user
    try:
        family = editions.family(db, owner, source)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, "weekly_handoff_source") from None
    head = family[0]
    check(head["id"] == source, "changed")
    check(head["name"].lower().endswith(".hwpx"), "source", 403)
    root = head["series"] or source
    check(any(item["id"] == root for item in family), "source", 403)
    # A restricted connector or private model grant cannot travel to a different account.
    check(not db.execute(
        """SELECT 1 FROM galpi_originals WHERE record IN (?,?)
           UNION ALL SELECT 1 FROM galpi_live_use WHERE record IN (?,?)""",
        (root, source, root, source)
    ).fetchone(), "source", 403)
    row = db.execute("SELECT week,space FROM weekly_plans WHERE source=?", (root,)).fetchone()
    level, job = "personal", ""
    if not row:
        row = db.execute("SELECT * FROM weekly_department_plans WHERE source=?", (root,)).fetchone()
        check(row, "source", 403)
        plan = json.loads(row["plan"])
        level, job = plan.get("level", "department"), row["job"]
        check(level in weekly_routes.DESTINATIONS, "level", 422)
        # Reconcile the same applied/allowed set that drives the source plan's
        # "자료 변경" banner. No model request, even when the provider is offline.
        page, _, _ = weekly_department.snapshot(store, db, user, job, row["space"], level)
        current = weekly_department.manifest(page["files"], offline=not page["model"])
        before = plan["inputs"]
        check(page["start"] == row["week"] and all(current.get(k) == v for k, v in before.items())
              and (not job or current == before), "stale")
    sha = db.execute("SELECT hash FROM sources WHERE owner=? AND id=?", (owner, source)).fetchone()[0]
    info = weekly.info(db, job) if job else None
    check(not job or info, "stale")
    series = info["series"] if info else ""
    return dict(root=root, space=row["space"], input_series=series, file=head["name"], number=head["version"], hash=sha, input_level=level,
                week=row["week"], job=job)


def authorize(store, data, key):
    # Prompting for a password is not a failed attempt. Use the same throttled
    # verifier as the editor on both preview and confirmation.
    try:
        if not data.password:
            with store.db() as db:
                _, record = guest_edit.read(db, data.doc, key)
                check(not record["verifier"], "password", 403)
        guest_edit.authorize(store, data.doc, key, data.password)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, "weekly_handoff_password" if exc.status_code == 403
                            else "weekly_handoff_link") from None


def inspect(store, db, user, data, key):
    source = saved(store, db, user, data.source)
    choices = weekly_routes.DESTINATIONS[source["input_level"]]
    source["level"] = data.level or choices[0]
    check(source["level"] in choices, "level", 422)
    if data.route:
        bound = weekly_routes.resolve(db, user, data, source)
        check(bound.doc == data.doc and bound.token == data.token, "link")
    try:
        access, _ = guest_edit.read(db, data.doc, key)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, "weekly_handoff_link") from None
    check(weekly_routes.writable(db, user, access), "link", 403)
    row = db.execute(
        """SELECT t.id,t.name,t.applied,c.id AS job,c.manager,c.title,c.deadline,a.display_name,
                  w.week,w.clock,w.series,coalesce(o.origin,t.id) AS origin
           FROM hwpx_targets t JOIN hwpx_collections c ON c.id=t.collection
           JOIN galpi_accounts a ON a.workspace=c.manager
           JOIN weekly_rounds w ON w.job=c.id
           LEFT JOIN weekly_departments o ON o.target=t.id
           WHERE t.doc=? AND t.team=? AND c.manager=?""",
        (data.doc, access["team"], access["account"])
    ).fetchone()
    check(row, "round", 422)
    job, target = row["job"], row["id"]
    check(not collection_close.receipt(db, job), "closed", 423)
    check(job != source["job"], "level")
    start = weekly.following(date.fromisoformat(row["week"]))
    check(source["week"] == start.isoformat(), "period")
    last = db.execute(
        "SELECT request_id,id FROM hwpx_submissions WHERE target=? AND channel='weekly' ORDER BY rowid DESC LIMIT 1",
        (target,),
    ).fetchone()
    check(not last or last[0].partition(":")[0] == source["level"], "level")
    pending = collection_review.pending(db, target)
    review = pending["id"] if pending else None
    active = review or row["applied"]
    same = db.execute(
        """SELECT h.submitted FROM hwpx_submissions h JOIN sources s ON s.id=h.source
           WHERE h.target=? AND h.id=? AND s.hash=?""", (target, active, source["hash"])
    ).fetchone()
    # Bind consent to the exact document, recipient and two independent
    # pointers. A pending correction need not change the applied pointer.
    # A manager can select an older receipt again after a new delivery.
    # That does not make a superseded confirmation valid again.
    version = digest(dump([user, data.source, source, key, data.route, data.remember,
                           dict(row), review, last and last["id"]]).encode())
    check(not data.confirm or same or data.version == version, "changed")
    result = dict(title=row["title"], name=row["name"], manager=row["display_name"],
                  deadline=row["deadline"] + " " + row["clock"], start=source["week"],
                  end=(start + timedelta(days=6)).isoformat(),
                  file=source["file"], number=source["number"], level=source["level"],
                  version=version, previous=bool(active), same=bool(same), sent=bool(same),
                  review=bool(same and pending), issues=pending["issues"] if same and pending else [])
    if same:
        result["time"] = same["submitted"]
    elif active:
        delivery = weekly_routes.last_delivery(db, user, source, target=target, applied=row["applied"])
        if delivery:
            result["delivery"] = delivery
    return source, row, result


class Delivered(Exception):
    """Abort a concurrent duplicate before a second personal file is published."""


def deliver(store, user, data):
    if data.route:
        check(not data.doc and not data.token, "link", 422)
        with store.db() as db:
            db.execute("BEGIN")
            source = saved(store, db, user, data.source)
            data = weekly_routes.resolve(db, user, data, source)
    check(data.doc and data.token, "link", 422)
    key = digest(data.token.encode())
    authorize(store, data, key)
    with store.db() as db:
        db.execute("BEGIN")
        source, row, result = inspect(store, db, user, data, key)
    if result["same"]:
        return result
    raw = team_access.original(store, source)
    issues = collection_validation.inspect(store, row["job"], raw)
    if not data.confirm:
        return dict(result, issues=issues)

    def reserve(db, sid, status):
        check(status in ("extracted", "partial"), "material", 422)
        # ingest has acquired the publication lock. Reject intervening edits,
        # link rotation, permissions changes, closure or a new submission.
        _, target, current = inspect(store, db, user, data, key)
        if current["same"]:
            raise Delivered(current)
        db.execute("INSERT INTO galpi_editions VALUES(?,?,?)", (sid, sid, ""))
        receipt = collection_submit.register(
            db, target["id"], "weekly", current["level"] + ":" + current["version"],
            dict(id=sid, number=source["number"]), target["applied"], issues=issues,
        )
        weekly_deliveries.record(db, user, data.source, source["job"], receipt["id"])
        state = weekly_routes.record(db, user, data, source, target, receipt["id"])
        if state:
            result["route"] = state
        result.update(sent=True, time=receipt["time"], review=bool(issues), issues=issues)

    # No source workspace, editor grant, model permission or other attachments
    # are assigned to the recipient. Preserve the bytes, not a live reference.
    try:
        name = f"주간계획 {source['week']} 제출본 v{source['number']} {uid('H')[1:9]}.hwpx"
        ingest(store, "@account-" + row["manager"], name,
               raw, reserve_version=reserve, upload_limit=MAX_UPLOAD, defer_vectors=True, initial_approval=0)
    except Delivered as prior:
        return prior.args[0]
    return result


def install(app, routes, user_auth):
    weekly_routes.install(app, routes, user_auth)

    @routes.post("/teams/weekly/handoff")
    async def submit(user: Annotated[str, user_auth], request: Request):
        # Never echo a malformed link or password through a validation response.
        check(request.headers.get("content-type", "").split(";")[0] == "application/json", "link", 415)
        try:
            data = Handoff.model_validate_json(await request.body())
        except ValueError:
            raise HTTPException(422, "weekly_handoff_link") from None
        try:
            return await asyncio.to_thread(deliver, app.state.store, user, data)
        except (ValueError, OSError):
            raise HTTPException(422, "weekly_handoff_material") from None
