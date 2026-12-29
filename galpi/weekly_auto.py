"""Opt-in recurring preparation of personal drafts. Never submits a plan."""

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import logging
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import collection_report, collection_weekly as weekly, editions, weekly_plan, weekly_tasks, workspace
from .backend.store import dump, uid
from .weekly_plan import require

log = logging.getLogger(__name__)


def now():
    return datetime.now(weekly.KST)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    workspace: str
    expected: str
    action: Literal["pause", "skip", "remove", "retry", "retryUpdate"]
    expectedNext: str = ""


class Save(weekly_plan.Draft):
    expected: str
    action: Literal["save"]
    weekday: int = Field(ge=0, le=6)
    time: weekly.Clock
    usePrevious: bool
    discover: bool = False


def _stamp(instant):
    return instant.strftime("%Y-%m-%d %H:%M")


def _slot(start, weekday, clock):
    return (start + timedelta(days=weekday)).isoformat() + " " + clock


def _next(row, monday):
    # On restart prepare only the upcoming plan, never transmit for past weeks.
    if row["next_due"][:10] < monday.isoformat():
        return _slot(monday, row["weekday"], row["clock"])
    return row["next_due"]


def _following(db, key, monday, row):
    # A retry can put a failed week ahead of one or more deliberately skipped weeks.
    skipped = {r["week"] for r in db.execute(
        """SELECT week FROM weekly_plan_runs WHERE manager=? AND space=? AND week>? AND state='skipped'""",
        (*key, monday.isoformat())
    )}
    while (monday + weekly.WEEK).isoformat() in skipped:
        monday += weekly.WEEK
    return _slot(monday, row["weekday"], row["clock"])


def _materials(db, user, space, config, start):
    anchors = config["sources"]
    previous = config["previous"] if config["first"] >= start else ""
    ids = anchors + ([previous] if previous else [])
    groups = editions.families(db, "@account-" + user, anchors=ids) if ids else ()
    heads = {row["id"]: group[0]["id"] for group in groups for row in group
             if group[0]["workspace"] == space or (row["id"] == previous and group[0]["workspace"] == "")}
    if previous:
        previous = heads.get(previous, "")
    elif config["usePrevious"] and config["first"] < start:
        prior = (date.fromisoformat(start) - weekly.WEEK).isoformat()
        previous = weekly_tasks.personal_heads(db, user, prior).get(space, "")
    return [heads.get(sid, "") for sid in anchors], previous


def overview(store, db, user, page=None):
    from . import weekly_discovery
    start = weekly_plan.period()["start"]
    rows = db.execute(
        """SELECT s.*,r.state,r.problem,r.source FROM weekly_plan_schedules s LEFT JOIN weekly_plan_runs r
           ON r.manager=s.manager AND r.space=s.space AND r.week=? WHERE s.manager=? ORDER BY s.next_due""",
        (start, user)
    ).fetchall()
    if not rows:
        return []
    spaces = {s["name"]: s for s in workspace.catalog(db, "@account-" + user)}
    plans = weekly_tasks.personal_heads(db, user, start)
    result = []
    for row in rows:
        key = row["space"]
        config = json.loads(row["config"])
        sources, previous = _materials(db, user, key, config, start) if key in spaces else ([], "")
        state = row["state"] or "waiting"
        message = row["problem"] or ""
        if key not in spaces:
            message = "업무공간에 접근할 수 없습니다. 권한을 확인하거나 예약을 해제하세요."
        elif state in ("ready", "existing"):
            if key not in plans:
                message = "저장한 초안을 찾을 수 없습니다. 필요하면 직접 작성하세요."
            elif state == "existing":
                message = "이미 작성한 다음 주 계획을 유지했습니다."
        elif state == "skipped":
            message = "이번 회차는 건너뜁니다."
        extra = {}
        if config.get("discover") and key in spaces:
            if page is None:
                page = weekly_plan.catalog(store, db, user)[0]
            scope = next(s for s in page["spaces"] if s["id"] == key)
            sources = weekly_discovery.include(db, user, config, scope, sources, previous)
            if state == "ready" and not row["paused"] and key in plans:
                extra = weekly_discovery.summary(db, row, config, plans[key], scope, sources, previous)
        result.append(dict(workspace=key, title=spaces.get(key, {}).get("title", key),
                           version=row["version"], weekday=row["weekday"], time=row["clock"],
                           next=_next(row, date.fromisoformat(start) - weekly.WEEK)[:10], model=config["model"],
                           paused=bool(row["paused"]), state=state, message=message,
                           sources=[sid for sid in sources if sid], previous=previous,
                           usePrevious=config["usePrevious"], source=plans.get(key, ""),
                           discover=bool(config.get("discover")), **extra))
    return result


def _schedule(db, key):
    return db.execute("SELECT * FROM weekly_plan_schedules WHERE manager=? AND space=?", key).fetchone()


def _record(db, key, state, instant, token=""):
    db.execute(
        """INSERT INTO weekly_plan_runs(manager,space,week,state,token,started) VALUES(?,?,?,?,?,?)""",
        (*key, state, token, int(instant.timestamp()))
    )


def _change(store, db, user, command):
    from . import weekly_discovery
    key = user, command.workspace
    row = _schedule(db, key)
    require((row["version"] if row else "") == command.expected)
    instant = now()
    monday = weekly.monday(instant.date())
    current = (*key, (monday + weekly.WEEK).isoformat())
    version = uid()
    if command.action == "save":
        page, _, _ = weekly_plan.selection(store, db, user, command, allow_empty=command.discover)
        require(not command.previous or command.usePrevious, "material", 422)
        due = _slot(monday, command.weekday, command.time)
        if row:
            # New consent cancels pending work but never a completed run.
            db.execute("""DELETE FROM weekly_plan_runs WHERE manager=? AND space=? AND week>=?
                          AND state IN ('running','skipped','failed')""", current)
        if due < _stamp(instant) or db.execute(
            "SELECT 1 FROM weekly_plan_runs WHERE manager=? AND space=? AND week=?", current
        ).fetchone():
            due = _slot(monday + weekly.WEEK, command.weekday, command.time)
        first = weekly.monday(date.fromisoformat(due[:10])) + weekly.WEEK
        config = dict(model=command.model, pin=collection_report.model(store, db, user)[1],
                      shared=page["spaces"][0]["shared"], first=first.isoformat(),
                      sources=[sid for sid in command.sources if sid != command.previous],
                      previous=command.previous, usePrevious=command.usePrevious)
        if command.discover:
            config.update(discover=version, excluded=weekly_discovery.exclusions(
                db, user, page["spaces"][0], command.sources))
        db.execute(
            """INSERT INTO weekly_plan_schedules(manager,space,version,weekday,clock,next_due,config)
               VALUES(?,?,?,?,?,?,?) ON CONFLICT(manager,space) DO UPDATE SET version=excluded.version,
               weekday=excluded.weekday,clock=excluded.clock,next_due=excluded.next_due,
               config=excluded.config,paused=0""",
            (*key, version, command.weekday, command.time, due, dump(config))
        )
        return next(r for r in overview(store, db, user) if r["workspace"] == command.workspace)

    require(row)
    if command.action == "remove":
        db.execute("DELETE FROM weekly_plan_schedules WHERE manager=? AND space=?", key)
        return dict(ok=True)
    require(not row["paused"])
    due = _next(row, monday)
    paused = command.action == "pause"
    if paused:
        db.execute("DELETE FROM weekly_plan_runs WHERE manager=? AND space=? AND state='running'", key)
    elif command.action == "retryUpdate":
        weekly_discovery.retry(db, current)
    elif command.action == "skip":
        require(not command.expectedNext or command.expectedNext == due[:10])
        week = weekly.monday(date.fromisoformat(due[:10])) + weekly.WEEK
        _record(db, (*key, week.isoformat()), "skipped", instant)
        due = _following(db, key, week, row)
    else:
        require(db.execute("""DELETE FROM weekly_plan_runs WHERE manager=? AND space=? AND week=?
                              AND state='failed'""", current).rowcount)
        due = _stamp(instant)
    db.execute("""UPDATE weekly_plan_schedules SET version=?,paused=?,next_due=?
                  WHERE manager=? AND space=?""", (version, int(paused), due, *key))
    return dict(ok=True)


def install(app, routes, user_auth):
    store = app.state.store

    @routes.post("/teams/weekly/plan/schedule")
    def manage(user: Annotated[str, user_auth], command: Save | Change):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return _change(store, db, user, command)


@dataclass(frozen=True)
class Run:
    user: str
    space: str
    start: str
    token: str
    discover: str = ""

    @property
    def key(self):
        return self.user, self.space, self.start, self.token

    def verify(self, db, source=None):
        # Called before model dispatch and inside the manuscript's save transaction.
        require(self.start == weekly_plan.period()["start"])
        require(db.execute(
            """SELECT 1 FROM weekly_plan_runs r JOIN weekly_plan_schedules s
               ON s.manager=r.manager AND s.space=r.space
               WHERE r.manager=? AND r.space=? AND r.week=? AND r.token=? AND r.state='running'
               AND s.paused=0 AND """ + weekly._ACTIVE, self.key
        ).fetchone())
        require(self.space not in weekly_tasks.personal_heads(db, self.user, self.start))
        if source:
            db.execute("""UPDATE weekly_plan_runs SET state='ready',source=?
                          WHERE manager=? AND space=? AND week=? AND token=?""", (source, *self.key))

    def draft(self, store):
        with store.db() as db:
            db.execute("BEGIN")
            self.verify(db)
            config = json.loads(_schedule(db, (self.user, self.space))["config"])
            page, _, _ = weekly_plan.catalog(store, db, self.user, self.space)
            space = page["spaces"][0]
            require(config["shared"] == space["shared"], "permission", 403)
            require(config["pin"] == collection_report.model(store, db, self.user)[1], "model", 503)
            ids, previous = _materials(db, self.user, self.space, config, self.start)
            if self.discover:
                from . import weekly_discovery
                ids = weekly_discovery.include(db, self.user, config, space, ids, previous)
            require(all(ids) and (previous or not config["previous"] or config["first"] != self.start),
                    "permission", 403)
            if previous and previous not in ids:
                ids.insert(0, previous)
            return weekly_plan.Draft(workspace=self.space, version=space["version"], model=config["model"],
                                     fullText=True, sources=ids, previous=previous, requestId=self.token)

    def fail(self, store, code):
        message = {
            "weekly_plan_permission": "선택한 자료와 AI 사용 권한을 확인하세요.",
            "weekly_plan_model": "예약한 모델을 사용할 수 없습니다. 모델과 전송 범위를 확인하세요.",
            "weekly_plan_changed": "작성 중 자료나 설정이 변경되었습니다. 최신 저장본을 확인하세요.",
            "weekly_plan_size": "모델이 읽을 수 있는 분량을 넘었습니다. 자료 선택을 변경하세요.",
            "weekly_plan_material": "읽을 수 있는 참고 자료가 없습니다. 자료를 다시 선택하세요.",
            "weekly_plan_empty": "다음 주에 해당하는 업무를 찾지 못했습니다. 일정을 확인하세요.",
        }.get(code, "초안을 저장하지 못했습니다. 자료를 확인하고 다시 작성하세요.")
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = weekly_tasks.personal_heads(db, self.user, self.start).get(self.space, "")
            db.execute("""UPDATE weekly_plan_runs SET state=?,problem=?,source=?
                          WHERE manager=? AND space=? AND week=? AND token=? AND state='running'""",
                       ("existing" if existing else "failed", "" if existing else message, existing, *self.key))


def _pending(store):
    instant = now()
    with store.db() as db:
        # An interrupted dispatch can have incurred a real model request. Let
        # its owner retry explicitly instead of silently charging them twice.
        db.execute("""UPDATE weekly_plan_runs SET state='failed',problem=?
                      WHERE state='running' AND started<?""",
                   ("예약 작성이 중단되었습니다. 다시 작성하세요.", int(instant.timestamp()) - 600))
        return [(r["manager"], r["space"]) for r in db.execute(
            """SELECT s.manager,s.space FROM weekly_plan_schedules s
               WHERE s.paused=0 AND s.next_due<=? AND """ + weekly._ACTIVE + " ORDER BY s.next_due",
            (_stamp(instant),)
        )]


def _claim(store, key):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _schedule(db, key)
        if not row or row["paused"]:
            return
        instant = now()
        monday = weekly.monday(instant.date())
        due = _next(row, monday)
        start = monday + weekly.WEEK
        ready = due <= _stamp(instant)
        following = _following(db, key, start, row) if ready else due
        db.execute("UPDATE weekly_plan_schedules SET next_due=? WHERE manager=? AND space=?", (following, *key))
        if not ready:
            return
        user, space = key
        week = (*key, start.isoformat())
        if db.execute("SELECT 1 FROM weekly_plan_runs WHERE manager=? AND space=? AND week=?", week).fetchone():
            return
        if space in weekly_tasks.personal_heads(db, user, week[2]):
            _record(db, week, "existing", instant)
            return
        run = Run(user, space, week[2], uid(), json.loads(row["config"]).get("discover", ""))
        _record(db, week, "running", instant, run.token)
        return run


async def tick(work):
    store = work.state.store
    for key in await asyncio.to_thread(_pending, store):
        run = await asyncio.to_thread(_claim, store, key)
        if not run:
            continue
        try:
            draft = await asyncio.to_thread(run.draft, store)
            await weekly_plan.generate(store, getattr(work.state, "onedit", None), run.user, draft, None,
                                       scheduled=run)
        except (Exception, asyncio.CancelledError) as exc:
            await asyncio.to_thread(run.fail, store, exc.detail if isinstance(exc, HTTPException) else "")
            if isinstance(exc, asyncio.CancelledError):
                raise
            if not isinstance(exc, HTTPException):
                log.warning("Scheduled plan unavailable (%s)", type(exc).__name__)

    from . import weekly_discovery, weekly_manager
    await weekly_discovery.tick(work)
    await weekly_manager.tick(work)


async def poll(work, stop):
    while not stop.is_set():
        try:
            await tick(work)
        except Exception as exc:
            log.warning("Scheduled drafts delayed (%s)", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=weekly.POLL_SECONDS)
        except TimeoutError:
            pass
