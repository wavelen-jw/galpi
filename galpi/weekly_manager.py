"""Recurring private drafts for managers of weekly series. Never hands off a file."""

import asyncio
from dataclasses import dataclass
import json
import logging
from typing import Annotated, Literal, Mapping

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import collection, collection_close, collection_report, collection_weekly as weekly
from . import weekly_auto as auto, weekly_comparison, weekly_department as department, weekly_revision
from .backend.store import digest, dump, uid
from .weekly_plan import require

CLAIM_SECONDS = 600

log = logging.getLogger(__name__)


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["remove", "retry"]
    job: str
    level: department.Level
    expected: str


class Schedule(Command):
    action: Literal["save"]
    version: str
    model: str
    fullText: bool
    weekday: int = Field(ge=0, le=6)
    time: weekly.Clock
    early: bool
    updates: bool


def _series(db, user, job):
    collection.managed(db, user, job)
    row = db.execute("""SELECT s.id,s.paused,r.week,r.ready FROM weekly_series s
                        JOIN weekly_rounds r ON r.series=s.id WHERE s.manager=? AND r.job=?""",
                     (user, job)).fetchone()
    require(row, "permission", 403)
    return row


def _roster(db, job):
    # Recreated targets keep their original IDs. Identical names alone don't transfer consent.
    return digest(dump(sorted((r["origin"], r["name"]) for r in weekly_comparison.departments(db, job))).encode())


def _schedule(db, user, series):
    return db.execute("SELECT * FROM weekly_manager_schedules WHERE series=? AND manager=?",
                      (series, user)).fetchone()


def _run(db, job):
    return db.execute("SELECT * FROM weekly_manager_runs WHERE job=?", (job,)).fetchone()


def _change(store, db, user, body):
    series = _series(db, user, body.job)["id"]
    current = _schedule(db, user, series)
    require(body.expected == (current["version"] if current else ""))
    if body.action == "retry":
        run = _run(db, body.job)
        require(current and current["level"] == body.level and run and run["state"] == "failed"
                and run["version"] == body.expected)
        db.execute("DELETE FROM weekly_manager_runs WHERE job=?", (body.job,))
        return
    if body.action == "remove":
        require(current)
        db.execute("DELETE FROM weekly_manager_schedules WHERE series=? AND manager=?", (series, user))
        return

    require(body.fullText, "permission", 403)
    page, provider, _ = department.snapshot(store, db, user, body.job, "", body.level)
    require(page["version"] == body.version)
    name, pin, actual = collection_report.model(store, db, user)
    require(provider and actual is provider and page["model"] == name == body.model and pin, "model", 503)
    config = dict(model=name, pin=pin, roster=_roster(db, body.job), weekday=body.weekday,
                  time=body.time, early=body.early, updates=body.updates)
    db.execute("""INSERT INTO weekly_manager_schedules(series,manager,level,version,config) VALUES(?,?,?,?,?)
                  ON CONFLICT(series) DO UPDATE SET level=excluded.level,version=excluded.version,
                  config=excluded.config WHERE weekly_manager_schedules.manager=excluded.manager""",
               (series, user, body.level, uid(), dump(config)))
    db.execute("DELETE FROM weekly_manager_runs WHERE series=?", (series,))


def install(app, routes, user_auth, path):
    @routes.post(path + "/automation")
    def manage(user: Annotated[str, user_auth], body: Schedule | Command):
        with app.state.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            _change(app.state.store, db, user, body)
        return dict(ok=True)


@dataclass
class Snapshot:
    user: str
    job: str
    schedule: Mapping
    config: dict
    page: dict
    latest: dict | None
    fingerprint: str

    @property
    def source(self):
        return self.latest["source"] if self.latest else ""

    def command(self, token):
        common: dict = dict(job=self.job, level=self.schedule["level"], version=self.page["version"],
                      model=self.config["model"], fullText=True, requestId=token)
        if self.latest:
            return weekly_revision.Preview(**common, base=self.source)
        return department.Draft(**common, title=self.page["title"],
                                sources=[f["id"] for f in self.page["files"] if f["allowed"]])


def _blocked(store, db, user, job, series, config):
    if series["paused"] or collection_close.receipt(db, job):
        return "paused", "주간 취합이 일시정지되었거나 이번 회차가 마감됐습니다."
    instant = auto.now()
    week = weekly.monday(instant.date()).isoformat()
    if series["week"] != week or not series["ready"]:
        return "waiting", "해당 주의 취합이 열리면 자동으로 준비합니다."
    if not db.execute("SELECT 1 FROM weekly_series s WHERE s.id=? AND " + weekly._ACTIVE,
                      (series["id"],)).fetchone():
        return "blocked", "계정의 사용 권한을 확인하세요."
    if _roster(db, job) != config["roster"]:
        return "blocked", "취합 대상이 바뀌었습니다. 대상 명단을 확인하고 예약을 다시 저장하세요."
    name, pin, _ = collection_report.model(store, db, user)
    if not pin or pin != config["pin"] or name != config["model"]:
        return "blocked", "작성 모델이 바뀌었거나 사용할 수 없습니다. 모델과 예약을 확인하세요."


def _snapshot(store, db, user, job, row, config, page=None, plans=None):
    level = row["level"]
    if not page or page["level"] != level:
        page, _, _ = department.snapshot(store, db, user, job, "", level)
        plans = None
    if plans is None:
        plans = department.history(db, user, job, "", page)
    latest = plans[0] if plans else None
    prior = None
    if latest:
        root, packet = weekly_revision._record(db, user, job, latest["source"])
        prior = [root["source"], packet["inputs"]]
    # Flags about an unaccepted correction and changes to the manager's private
    # wording do not change the model inputs. A review is rebased when opened.
    inputs = department.manifest(page["files"])
    key = digest(dump([row["version"], job, page["start"], prior, inputs]).encode())
    return Snapshot(user, job, row, config, page, latest, key)


def _decision(store, db, snap, run):
    """Return public status, reason, and whether there is work for this poll."""
    page, config, latest = snap.page, snap.config, snap.latest
    if not page["model"] or any(f["id"] and not f["allowed"] for f in page["files"]):
        return "blocked", "모델과 제출본의 AI 사용 허용 여부를 확인하세요.", False
    if latest:
        if not latest["changed"]:
            return "ready", "", False
        if not config["updates"]:
            return "changed", "변경된 자료를 직접 검토하세요.", False
        latest = latest.copy()
        weekly_revision.offer(store, db, snap.user, snap.job, page, latest, summary=True)
        revision = latest.get("revision", {})
        if not revision or revision.get("blocked"):
            return "blocked", revision.get("blocked") or "제출 범위가 달라졌습니다. 작성 자료를 확인하세요.", False
        if revision.get("prepared"):
            return "proposal", "", False
    elif not any(f["allowed"] for f in page["files"]):
        return "waiting", "반영된 제출본을 기다리는 중입니다.", False

    instant = auto.now()
    due = auto._slot(weekly.monday(instant.date()), config["weekday"], config["time"])
    scheduled = auto._stamp(instant) >= due
    if not latest and not scheduled and not (config["early"] and all(f["allowed"] for f in page["files"])):
        return "waiting", "", False

    if run and run["fingerprint"] == snap.fingerprint:
        state = run["state"]
        if state in ("failed", "blocked", "writing", "reviewing"):
            return state, run["problem"], False
        if state == "ready":
            return "blocked", "저장한 초안을 찾을 수 없습니다. 직접 작성하거나 예약을 다시 설정하세요.", False
        if state == "proposal":
            return "blocked", "이전 변경안을 확인할 수 없습니다. 최신 자료로 다시 검토하세요.", False
        if state == "pending":
            return "pending", "", True

    # Collect a burst of updates before spending a model call. At the scheduled
    # time a first draft can be prepared immediately, even with a partial roster.
    return "pending", "", bool(not latest and scheduled)


def status(store, db, user, job, level, page=None, plans=None):
    series = _series(db, user, job)
    row = _schedule(db, user, series["id"])
    result = dict(enabled=bool(row), expected="", model="", level=level, weekday=3, time="11:00",
                  early=True, updates=True, state="off", problem="", source="", questions=[])
    if not row:
        return result
    config = json.loads(row["config"])
    result.update(expected=row["version"], level=row["level"],
                  **{k: config[k] for k in ("model", "weekday", "time", "early", "updates")})
    blocked = _blocked(store, db, user, job, series, config)
    if blocked:
        result.update(state=blocked[0], problem=blocked[1])
        return result
    snap = _snapshot(store, db, user, job, row, config, page, plans)
    run = _run(db, job)
    state, problem, _ = _decision(store, db, snap, run)
    if state == "blocked" and run and run["fingerprint"] == snap.fingerprint and run["state"] == "blocked":
        result["questions"] = json.loads(run["questions"])
    if state == "ready" and snap.latest and not snap.latest["edited"]:
        tasks = snap.latest["tasks"]
        result.update(totalTasks=sum(len(t["details"]) for t in tasks),
                      merged=sum(len(t.get("mergedDetails", [])) for t in tasks),
                      check=len(snap.latest["questions"]))
    result.update(state=state, problem=problem, source=snap.source)
    return result


def _active(store):
    week = weekly.monday(auto.now().date()).isoformat()
    with store.db() as db:
        return [(r["manager"], r["job"]) for r in db.execute(
            """SELECT s.manager,r.job FROM weekly_manager_schedules a JOIN weekly_series s
               ON s.id=a.series AND s.manager=a.manager JOIN weekly_rounds r ON s.id=r.series
               JOIN hwpx_collections c ON c.id=r.job AND c.manager=s.manager
               WHERE r.week=? AND r.ready=1 AND s.paused=0
                 AND NOT EXISTS(SELECT 1 FROM collection_closures x WHERE x.job=r.job)
                 AND EXISTS(SELECT 1 FROM hwpx_targets t WHERE t.collection=r.job AND t.applied IS NOT NULL)
                 AND """ + weekly._ACTIVE,
            (week,))]


def _claim(store, user, job):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        series = _series(db, user, job)
        row = _schedule(db, user, series["id"])
        if not row:
            return
        config = json.loads(row["config"])
        if _blocked(store, db, user, job, series, config):
            return
        snap = _snapshot(store, db, user, job, row, config)
        run = _run(db, job)
        state, _, ready = _decision(store, db, snap, run)
        now = int(auto.now().timestamp())
        if run and run["state"] in ("writing", "reviewing") and run["fingerprint"] == snap.fingerprint:
            if now - run["started"] >= CLAIM_SECONDS:
                db.execute("""UPDATE weekly_manager_runs SET state='failed',problem=? WHERE job=? AND token=?""",
                           ("작성이 중단됐습니다. 마지막 저장본을 확인하고 다시 시도하세요.", job, run["token"]))
            return
        if state != "pending":
            return
        token = uid()
        kind = "reviewing" if snap.latest else "writing"
        db.execute("""INSERT INTO weekly_manager_runs(job,series,level,version,token,kind,state,fingerprint,started,source)
                      VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(job) DO UPDATE SET level=excluded.level,
                      version=excluded.version,token=excluded.token,kind=excluded.kind,state=excluded.state,
                      fingerprint=excluded.fingerprint,started=excluded.started,source=excluded.source,
                      problem='',questions='[]'""",
                   (job, series["id"], row["level"], row["version"], token, kind, kind if ready else state,
                    snap.fingerprint, now, snap.source))
        if ready:
            return snap, token


def _check(store, db, snap, token):
    run = _run(db, snap.job)
    require(run and run["token"] == token and run["state"] in ("writing", "reviewing"))
    series = _series(db, snap.user, snap.job)
    require(not _blocked(store, db, snap.user, snap.job, series, snap.config))
    if not snap.latest:
        # A manager may have saved a manual draft while the model was running.
        require(not department.history(db, snap.user, snap.job, "", snap.page))


def _finish(db, job, token, state, source, problem="", questions=()):
    updated = db.execute("""UPDATE weekly_manager_runs SET state=?,source=?,problem=?,questions=?
                            WHERE job=? AND token=? AND state IN ('writing','reviewing')""",
                         (state, source, problem, dump(questions), job, token))
    require(updated.rowcount == 1)


def _failed(store, snap, token, error):
    message = {
        "weekly_plan_permission": "AI 사용 권한을 확인하세요.",
        "weekly_plan_size": "자료가 모델의 입력 한도를 넘습니다. 자료 범위를 확인하세요.",
        "weekly_plan_render": "한글 문서로 저장하지 못했습니다. 서식을 확인하고 다시 시도하세요.",
        "weekly_plan_model": "모델에 연결할 수 없습니다. 확인 후 다시 시도하세요.",
        "weekly_plan_revision": "저장본에서 해당 문장을 찾지 못했습니다. 작성 자료와 문서를 확인하세요.",
        "weekly_plan_changed": "작성 중 자료나 예약이 변경됐습니다. 최신 자료를 확인하세요.",
    }.get(error, "작성 결과를 확인할 수 없습니다. 자료를 확인하고 다시 시도하세요.")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        run = _run(db, snap.job)
        if run and run["token"] == token and run["state"] in ("writing", "reviewing"):
            _finish(db, snap.job, token, "failed", snap.source, message)


async def _execute(work, snap, token):
    store = work.state.store

    def guard(db, *, source=None, prepared=False):
        _check(store, db, snap, token)
        if source:
            _finish(db, snap.job, token, "ready", source)
        elif prepared:
            _finish(db, snap.job, token, "proposal", snap.source)

    command = snap.command(token)
    if snap.latest:
        await weekly_revision.preview(store, snap.user, command, None, guard=guard)
        return
    result = await department.generate(store, getattr(work.state, "onedit", None), snap.user,
                                       command, None, guard=guard)
    if result.get("reviewOnly"):
        # Every item needs clarification. Keep the cited questions for this
        # exact grant and set of visible sources, never publish an empty file.
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            guard(db)
            department.selection(store, db, snap.user, command)
            _finish(db, snap.job, token, "blocked", "", "확인할 사항을 검토하세요. 새 제출 후 다시 준비합니다.",
                    result["questions"])


async def tick(work):
    store = work.state.store
    for user, job in await asyncio.to_thread(_active, store):
        claim = None
        try:
            claim = await asyncio.to_thread(_claim, store, user, job)
            if claim:
                await _execute(work, *claim)
        except (Exception, asyncio.CancelledError) as exc:
            if claim:
                await asyncio.to_thread(_failed, store, *claim, exc.detail if isinstance(exc, HTTPException) else "")
            if isinstance(exc, asyncio.CancelledError):
                raise
            if not isinstance(exc, HTTPException):
                log.warning("Weekly manager draft unavailable (%s)", type(exc).__name__)
