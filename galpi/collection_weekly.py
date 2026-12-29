"""Recurring HWPX collections. Report weeks start Monday in Korea.

The calendar owns no credentials, guest tokens, submissions, or AI grants.
Reserve a week inside the same transaction as the ordinary collection.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
import logging
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import teams
from .backend.store import uid
from .teams import require

log = logging.getLogger(__name__)
POLL_SECONDS = 60
WEEK = timedelta(weeks=1)
KST = timezone(timedelta(hours=9))
Clock = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]


def today():
    return datetime.now(KST).date()


def monday(day):
    return day - timedelta(days=day.weekday())


def following(week):
    try:
        return week + WEEK
    except OverflowError:
        raise HTTPException(422, "collection_deadline") from None


class Options(BaseModel):
    time: Clock


class Attach(Options):
    job: str


class Change(BaseModel):
    action: Literal["pause", "resume", "skip", "once", "schedule"]
    version: int
    deadline: date | None = None
    time: Clock | None = None
    base: str | None = None


def info(db, job):
    row = db.execute("SELECT series,week,clock FROM weekly_rounds WHERE job=?", (job,)).fetchone()
    if row:
        return dict(series=row["series"], week=row["week"], time=row["clock"])


def plan_level(first, last):
    # Weekly submission IDs are namespaced by the receiving plan level.
    # Mixed inputs must not let one participant choose for the whole round.
    if first and first.partition(":")[0] == last.partition(":")[0]:
        return first.partition(":")[0]


def due_label(db, job, deadline):
    entry = info(db, job)
    return deadline + " " + entry["time"] if entry else deadline


def register(db, user, job, clock):
    from .collection import managed
    from .collection_close import ensure_open

    item = managed(db, user, job)
    ensure_open(db, job)
    require(not info(db, job), 409)
    due = date.fromisoformat(item["deadline"])
    start = monday(due)
    require(start >= monday(today()), 422)
    series = uid("W")
    db.execute(
        """INSERT INTO weekly_series(id,manager,base_job,title,weekday,clock,next_week)
           VALUES(?,?,?,?,?,?,?)""",
        (series, user, job, item["title"], due.weekday(), clock, following(start).isoformat()),
    )
    db.execute(
        """INSERT INTO weekly_rounds(series,week,job,state,deadline,clock)
           VALUES(?,?,?,'created',?,?)""", (series, start.isoformat(), job, due.isoformat(), clock)
    )
    return series


def prepared(store, job):
    # Guest creation is a separate transaction per target. If interrupted,
    # the worker retries only the targets still missing their document.
    with store.db() as db:
        db.execute(
            """UPDATE weekly_rounds SET ready=1 WHERE job=? AND ready=0 AND NOT EXISTS
               (SELECT 1 FROM hwpx_targets WHERE collection=? AND doc IS NULL)""", (job, job)
        )


def upcoming(row):
    week = date.fromisoformat(row["next_week"])
    due = date.fromisoformat(row["once_due"]) if row["once_due"] else week + timedelta(days=row["weekday"])
    return week, due, row["once_clock"] or row["clock"]


def overview(db, user):
    items = {}
    for row in db.execute(
        "SELECT * FROM weekly_series WHERE manager=? ORDER BY rowid DESC", (user,)
    ):
        week, due, clock = upcoming(row)
        items[row["id"]] = dict(
            id=row["id"], title=row["title"], base=row["base_job"], version=row["version"],
            paused=bool(row["paused"]), next=week.isoformat(), deadline=due.isoformat(), time=clock,
            weekday=row["weekday"], clock=row["clock"], once=bool(row["once_due"]),
            problem=row["problem"], rounds=[],
        )
    for row in db.execute(
        """SELECT r.* FROM weekly_rounds r JOIN weekly_series s ON r.series=s.id
           WHERE s.manager=? ORDER BY r.week DESC""", (user,)
    ):
        items[row["series"]]["rounds"].append(dict(
            job=row["job"], week=row["week"], state=row["state"], deadline=row["deadline"],
            time=row["clock"], ready=bool(row["ready"]),
        ))
    return dict(today=today().isoformat(), series=list(items.values()))


def advance(db, row, state, job=None):
    week, due, clock = upcoming(row)
    updated = db.execute(
        """UPDATE weekly_series SET next_week=?, once_due=NULL, once_clock=NULL, problem='',
           version=version+1 WHERE id=? AND version=? AND paused=0""",
        (following(week).isoformat(), row["id"], row["version"]),
    )
    require(updated.rowcount, 409)
    db.execute(
        """INSERT INTO weekly_rounds(series,week,job,state,deadline,clock)
           VALUES(?,?,?,?,?,?)""", (row["id"], week.isoformat(), job, state, due.isoformat(), clock)
    )


def change(db, user, series, edit):
    from .collection import managed

    row = db.execute(
        "SELECT * FROM weekly_series WHERE id=? AND manager=?", (series, user)
    ).fetchone()
    require(row)
    require(edit.version == row["version"] and bool(row["paused"]) == (edit.action == "resume"), 409)
    week, _, _ = upcoming(row)
    if edit.action == "skip":
        advance(db, row, "skipped")
        return
    if edit.action == "pause":
        db.execute("UPDATE weekly_series SET paused=1, version=version+1 WHERE id=?", (series,))
    elif edit.action == "resume":
        start = max(week, following(monday(today())))
        db.execute(
            """UPDATE weekly_series SET paused=0, next_week=?, version=version+1, problem='',
               once_due=CASE WHEN next_week=? THEN once_due END,
               once_clock=CASE WHEN next_week=? THEN once_clock END WHERE id=?""",
            (start.isoformat(), start.isoformat(), start.isoformat(), series),
        )
    else:
        require(edit.deadline and edit.time and monday(edit.deadline) == week and edit.deadline >= today(), 422)
        if edit.action == "once":
            db.execute(
                """UPDATE weekly_series SET once_due=?, once_clock=?, version=version+1, problem=''
                   WHERE id=?""", (edit.deadline.isoformat(), edit.time, series)
            )
        else:
            base = edit.base or row["base_job"]
            managed(db, user, base)
            db.execute(
                """UPDATE weekly_series SET base_job=?, weekday=?, clock=?, version=version+1,
                   once_due=NULL, once_clock=NULL, problem='' WHERE id=?""",
                (base, edit.deadline.weekday(), edit.time, series),
            )


# A disabled account cannot provision new shares, even after a server restart.
_ACTIVE = """EXISTS(SELECT 1 FROM galpi_accounts a WHERE a.workspace=s.manager AND a.first_login IS NOT NULL)
 AND NOT EXISTS(SELECT 1 FROM settings x WHERE x.name=('work.suspended.' || s.manager) AND x.value='1')"""


def prepare_week(store, key, day):
    from . import collection, collection_dispatch

    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM weekly_series s WHERE s.id=? AND paused=0 AND " + _ACTIVE, (key,)
        ).fetchone()
        if not row:
            return
        user, base = row["manager"], row["base_job"]
        week, due, clock = upcoming(row)
        # Record interruptions, but never issue an overdue request.
        while due < day or (due == day and clock < datetime.now(KST).strftime("%H:%M")):
            advance(db, row, "missed")
            row = db.execute("SELECT * FROM weekly_series WHERE id=?", (key,)).fetchone()
            week, due, clock = upcoming(row)
        if week > day:
            return
        source = collection.template(db, user, base)
        names = {t["id"]: t["name"] for t in db.execute(
            "SELECT id,name FROM hwpx_targets WHERE collection=? ORDER BY ordinal", (base,)
        )}
        contacts = collection_dispatch.addresses(db, base, names)

    def reserve(db, job):
        require(db.execute("SELECT 1 FROM weekly_series s WHERE s.id=? AND " + _ACTIVE, (key,)).fetchone(), 409)
        advance(db, row, "created", job)
        # Identity follows the exact source roster, including its order. A
        # different base job cannot silently inherit another department's plan.
        db.execute(
            """INSERT INTO weekly_departments(target,origin)
               SELECT t.id,coalesce(d.origin,b.id) FROM hwpx_targets t
               JOIN hwpx_targets b ON b.collection=? AND b.ordinal=t.ordinal
               LEFT JOIN weekly_departments d ON d.target=b.id WHERE t.collection=?""", (base, job)
        )
        from .weekly_comparison import pin_initial
        pin_initial(db, job)

    suffix = f" · {week} 주간"
    fields = collection.Start(
        title=row["title"][:200-len(suffix)] + suffix, requestId=f"weekly-{key}-{week}",
        deadline=due, names=list(names.values()), contacts=contacts,
    )
    data = teams.original(store, source)
    collection.create(store, user, fields, source["name"], data, on_reserved=reserve)


def tick(store):
    from .collection import provision_pending

    day = today()
    with store.db() as db:
        pending = db.execute(
            """SELECT s.manager,r.job FROM weekly_series s JOIN weekly_rounds r ON s.id=r.series
               WHERE r.ready=0 AND r.job IS NOT NULL AND s.paused=0 AND """ + _ACTIVE
        ).fetchall()
        due = db.execute(
            "SELECT id,version FROM weekly_series s WHERE paused=0 AND next_week<=? AND " + _ACTIVE,
            (day.isoformat(),),
        ).fetchall()
    for user, job in pending:
        try:
            provision_pending(store, user, job, recurring=True)
        except Exception as exc:
            log.warning("Weekly document recovery delayed (%s)", type(exc).__name__)
    for key, version in due:
        try:
            prepare_week(store, key, day)
        except Exception as exc:
            log.warning("Weekly collection creation delayed (%s)", type(exc).__name__)
            with store.db() as db:
                db.execute(
                    """UPDATE weekly_series SET problem=? WHERE id=? AND version=?""",
                    ("회차 준비 실패 · 원본과 명단을 확인하세요. 자동으로 다시 시도합니다.", key, version),
                )


@asynccontextmanager
async def attached(work):
    from . import weekly_auto

    stop = asyncio.Event()

    async def poll():
        while not stop.is_set():
            try:
                if getattr(getattr(work.state, "team_link", None), "panel", None):
                    await asyncio.to_thread(tick, work.state.store)
            except Exception as exc:
                log.warning("Weekly scheduler delayed (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
            except TimeoutError:
                pass

    task = asyncio.create_task(poll())
    drafts = asyncio.create_task(weekly_auto.poll(work, stop))
    try:
        yield
    finally:
        stop.set()
        drafts.cancel()
        await asyncio.gather(task, drafts, return_exceptions=True)


def install(app, routes, user_auth):
    from . import weekly_comparison, weekly_department, weekly_handoff, weekly_plan
    weekly_handoff.install(app, routes, user_auth)
    weekly_department.install(app, routes, user_auth)
    weekly_plan.install(app, routes, user_auth)
    weekly_comparison.install(app, routes, user_auth)
    store = app.state.store

    @routes.get("/teams/weekly")
    def listing(user: Annotated[str, user_auth]):
        with store.db() as db:
            db.execute("BEGIN")
            return overview(db, user)

    @routes.post("/teams/weekly")
    def attach(user: Annotated[str, user_auth], data: Attach):
        require(getattr(getattr(app.state, "team_link", None), "panel", None), 503)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            series = register(db, user, data.job, data.time)
        prepared(store, data.job)
        return dict(id=series)

    @routes.post("/teams/weekly/{series}")
    def update(user: Annotated[str, user_auth], series: str, data: Change):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            change(db, user, series, data)
        return dict(id=series)
