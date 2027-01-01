"""Manager-only comparison of pinned weekly HWPX submissions and current applied editions."""

import asyncio
from contextlib import asynccontextmanager
import json
import logging
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict

from . import collection_compile as books, collection_insight as insight, collection_report as reports
from . import collection_text, collection_weekly as weekly, weekly_evidence
from .backend.store import digest, dump, now, uid
from fastapi import HTTPException

from .team_access import original, require
from .document_workers import Batch, DocumentWorkers

log = logging.getLogger(__name__)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["analyze", "stop", "baseline", "link"]
    version: str
    model: str = ""
    fullText: bool = False
    target: str = ""
    previousTarget: str = ""


def previous(db, job):
    return db.execute(
        """SELECT p.job,p.week FROM weekly_rounds w JOIN weekly_rounds p
           ON w.series=p.series AND p.week<w.week AND p.job IS NOT NULL
           WHERE w.job=? ORDER BY p.week DESC LIMIT 1""", (job,)
    ).fetchone()


def confirmed(db, job, source=None):
    return db.execute(
        """SELECT confirmed,source,manifest FROM collection_reports
           WHERE job=? AND confirmed IS NOT NULL AND (?='' OR source=?)
           ORDER BY version DESC LIMIT 1""", (job, source or "", source or "")
    ).fetchone()


def pin_initial(db, job):
    prior = previous(db, job)
    report = prior and confirmed(db, prior["job"])
    if report:
        db.execute(
            "INSERT OR IGNORE INTO weekly_comparisons(job,baseline) VALUES(?,?)",
            (job, report["source"]),
        )


def pin_following(db, job):
    row = db.execute(
        """SELECT n.job FROM weekly_rounds w JOIN weekly_rounds n
           ON n.series=w.series AND n.week>w.week AND n.job IS NOT NULL
           WHERE w.job=? ORDER BY n.week LIMIT 1""", (job,)
    ).fetchone()
    if row:
        pin_initial(db, row["job"])


def departments(db, job):
    return [dict(r) for r in db.execute(
        """SELECT t.id AS target,t.name,coalesce(d.origin,t.id) AS origin
           FROM hwpx_targets t LEFT JOIN weekly_departments d ON d.target=t.id
           WHERE t.collection=? ORDER BY t.ordinal""", (job,)
    )]


def editions(db, user, job, items, permitted):
    # Revalidate each historical manifest entry against the original target and
    # immutable submission. Never follow today's applied pointer for a past report.
    selected = {m["applied"]: m for m in items}
    docs = {}
    for row in db.execute(
        """SELECT t.id AS target,t.name,h.id AS applied,h.submitted,h.source,s.hash
           FROM hwpx_targets t JOIN hwpx_submissions h ON h.target=t.id
           JOIN sources s ON s.id=h.source AND s.owner=? WHERE t.collection=?""",
        ("@account-" + user, job),
    ):
        item = selected.get(row["applied"])
        if item:
            require(all(item[key] == row[key] for key in ("target", "source", "hash", "name")), 409)
            docs[row["target"]] = dict(job=job, target=row["target"], name=row["name"], time=row["submitted"],
                                       applied=row["applied"], source=row["source"], hash=row["hash"],
                                       allowed=row["source"] in permitted)
    require(len(docs) == len(items), 409)
    return docs


def snapshot(store, db, user, job):
    from .collection import managed

    managed(db, user, job)
    week = weekly.info(db, job)
    require(week)
    if week is None:
        raise HTTPException(404, "team_unavailable")
    prior = previous(db, job)
    if prior:
        managed(db, user, prior["job"])
    run = db.execute("SELECT * FROM weekly_comparisons WHERE job=?", (job,)).fetchone()
    latest = prior and confirmed(db, prior["job"])
    # A null pin on an existing grant means current-week-only. Never silently
    # expand that grant when someone confirms last week after the fact.
    baseline = latest if not run else (
        confirmed(db, prior["job"], run["baseline"]) if prior and run["baseline"] else None
    )
    require(not run or not run["baseline"] or baseline, 409)
    pinned = reports.inputs(baseline)
    require(not baseline or pinned, 409)

    def reference(record):
        return dict(job=prior["job"], week=prior["week"], source=record["source"],
                    confirmed=record["confirmed"]) if record else None

    model, pin, provider = reports.model(store, db, user)
    permitted = set()
    if provider:
        try:
            for scope in [job] + ([prior["job"]] if baseline else []):
                provider, allowed = insight.authorized(store, db, user, scope, pin, formatting=False)
                permitted.update(allowed)
        except insight.Unavailable:
            model, pin, provider, permitted = "", "", None, set()

    history = departments(db, prior["job"]) if baseline else []
    before = editions(db, user, prior["job"], pinned, permitted) if baseline else {}
    current = books.manifest(db, job)
    after = editions(db, user, job, current, permitted)
    lineage = {d["origin"]: d["target"] for d in history}
    links = json.loads(run["links"]) if run else {}
    rows = []
    for entry in departments(db, job):
        key = entry["target"]
        match = links.get(key, lineage.get(entry["origin"])) or None
        rows.append(dict(target=key, name=entry["name"], previousTarget=match, prior=before.get(match),
                         current=after.get(key), needsLink=bool(history and not match)))
    changed = bool(baseline and books.manifest(db, prior["job"]) != pinned)
    generation = db.execute("SELECT generation FROM collection_runs WHERE job=?", (job,)).fetchone()
    generation = generation[0] if generation else 0
    base = reference(baseline)
    active = bool(run and run["destination"])
    signature = digest(dump([job, week["week"], base, rows, pin, collection_text.TEXT_VERSION]).encode())
    revision = run["revision"] if run else 0
    version = digest(dump([signature, revision, reference(latest), generation]).encode())
    status = "off"
    problem = ""
    findings = []
    checked_on = None
    if active:
        status = run["state"]
        if run["destination"] != pin:
            status, problem = "failed", "사용할 모델 또는 전송 권한이 바뀌었습니다. 전송 범위를 다시 확인하세요."
        elif run["generation"] != generation:
            status = "queued"
        elif status in ("ready", "running") and run["signature"] != signature:
            status, problem = "failed", "원문 사용 권한이나 비교 기준이 바뀌었습니다. 전송 범위를 다시 확인하세요."
        elif status == "ready":
            result = json.loads(run["result"])
            findings, checked_on = result["findings"], result["day"]
        elif status == "failed":
            problem = run["problem"]
    view = dict(version=version, week=week["week"], previousWeek=prior["week"] if prior else None,
                model=model, enabled=active, status=status, problem=problem, baseline=base,
                latest=reference(latest), previousChanged=changed, rows=rows,
                previousTargets=[dict(target=r["target"], name=r["name"]) for r in history],
                findings=findings, checkedOn=checked_on)
    return view, provider, pin, generation, signature


def load_documents(store, view):
    for row in view["rows"]:
        for side in ("prior", "current"):
            doc = row[side]
            if doc:
                raw = original(store, doc)
                doc["lines"] = collection_text.paragraphs(collection_text.roots(raw))
                del doc["hash"]


def change(store, db, user, job, edit):
    view, provider, pin, generation, _ = snapshot(store, db, user, job)
    require(edit.version == view["version"], 409)
    baseline = view["baseline"]
    prior = db.execute("SELECT links FROM weekly_comparisons WHERE job=?", (job,)).fetchone()
    links = json.loads(prior[0]) if prior else {}
    destination = ""
    state = "off"
    if edit.action == "baseline":
        baseline = view["latest"]
        require(baseline and baseline != view["baseline"], 409)
    elif edit.action == "link":
        matches = {r["target"]: r["previousTarget"] for r in view["rows"]}
        require(edit.target in matches, 422)
        selected = edit.previousTarget or None
        require(not selected or selected in {r["target"] for r in view["previousTargets"]}, 422)
        require(not selected or all(v != selected or k == edit.target for k, v in matches.items()), 409)
        links[edit.target] = selected
    elif edit.action == "analyze":
        require(edit.fullText and provider and edit.model == view["model"], 409)
        require(not view["enabled"] or view["status"] == "failed", 409)
        require(any(r["current"] and r["current"]["allowed"] for r in view["rows"]), 409)
        destination, state = pin, "queued"
    db.execute(
        """INSERT INTO weekly_comparisons(job,baseline,links,destination,state,generation)
           VALUES(?,?,?,?,?,?) ON CONFLICT(job) DO UPDATE SET
           baseline=excluded.baseline,links=excluded.links,destination=excluded.destination,
           state=excluded.state,generation=excluded.generation,revision=weekly_comparisons.revision+1,
           lease=NULL,expires=NULL,result=NULL,signature=NULL,problem=NULL""",
        (job, baseline["source"] if baseline else None, dump(links), destination, state, generation),
    )


def install(app, routes, user_auth):
    store = app.state.store
    path = "/teams/collections/{job}/comparison"

    @routes.get(path)
    def read(job: str, user: Annotated[str, user_auth]):
        with store.db() as db:
            db.execute("BEGIN")
            view = snapshot(store, db, user, job)[0]
        load_documents(store, view)
        return view

    @routes.post(path)
    def update(job: str, user: Annotated[str, user_auth], edit: Change):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            change(store, db, user, job, edit)
        return read(job, user)


# Only a change of the applied manifest schedules another comparison. Live
# drafts, incomplete corrections and changes to the one-page report do not.
DUE = """SELECT x.job,s.manager FROM weekly_comparisons x
   JOIN weekly_rounds w ON w.job=x.job JOIN weekly_series s ON s.id=w.series
   JOIN collection_runs c ON c.job=x.job
   WHERE x.destination<>'' AND (x.generation<>c.generation OR x.state='queued'
   OR (x.state='running' AND x.expires<=?)) AND """ + weekly._ACTIVE


def due(store, *, batch=None):
    with store.db() as db:
        if batch is None or batch.limit is None:
            return [tuple(row) for row in db.execute(DUE, (now(),))]
        rows = db.execute(
            DUE + " AND c.requested<=? AND x.job>? ORDER BY x.job LIMIT ?",
            (now(), *batch.params(now(), initial=("",))),
        ).fetchall()
    batch.advance(rows, key=lambda row: row[:1])
    return [tuple(row) for row in rows]


def claim(store, job, user):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(DUE + " AND x.job=? AND s.manager=?", (now(), job, user)).fetchone():
            return
        view, provider, pin, generation, signature = snapshot(store, db, user, job)
        run = db.execute("SELECT * FROM weekly_comparisons WHERE job=?", (job,)).fetchone()
        lease = uid("Q")
        db.execute(
            """UPDATE weekly_comparisons SET state='running',lease=?,expires=?,generation=?,signature=?,
               problem=NULL WHERE job=?""", (lease, now() + 300, generation, signature, job)
        )
        return lease, view, provider if pin == run["destination"] else None, signature, run["result"]


def guard(store, db, user, job, lease, signature, provider):
    row = db.execute("SELECT lease FROM weekly_comparisons WHERE job=?", (job,)).fetchone()
    if not row or row["lease"] != lease:
        raise books.Superseded
    _, current, _, _, key = snapshot(store, db, user, job)
    if key != signature or current is not provider:
        raise books.Superseded


async def build(store, job, user):
    task = await asyncio.to_thread(claim, store, job, user)
    if not task:
        return
    lease, view, provider, signature, last = task

    def check():
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            guard(store, db, user, job, lease, signature, provider)
            db.execute("UPDATE weekly_comparisons SET expires=? WHERE lease=?", (now() + 300, lease))

    try:
        if not provider:
            raise insight.Unavailable
        await asyncio.to_thread(load_documents, store, view)
        result = await weekly_evidence.compare(provider, view, json.loads(last) if last else None, check)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            guard(store, db, user, job, lease, signature, provider)
            db.execute(
                """UPDATE weekly_comparisons SET result=?,state='ready',lease=NULL,expires=NULL
                   WHERE job=? AND lease=?""", (dump(result), job, lease)
            )
    except Exception as exc:
        # A newer grant or an explicit stop invalidates this lease immediately.
        # A newer generation stays due even if the superseded worker finishes first.
        log.warning("Weekly comparison interrupted (%s)", type(exc).__name__)
        message = "자료 대조를 마치지 못했습니다. 원문과 전송 범위를 확인하고 다시 대조하세요."
        if isinstance(exc, OverflowError):
            message = "모든 원문이 모델의 입력 범위를 넘습니다. 전송하지 않았습니다. 과별 원문을 직접 대조하세요."
        if isinstance(exc, ValueError):
            message = "AI 답변과 원문의 근거를 연결하지 못했습니다. 원문을 확인하거나 다시 대조하세요."
        with store.db() as db:
            db.execute(
                """UPDATE weekly_comparisons SET state='failed',lease=NULL,expires=NULL,problem=?
                   WHERE job=? AND lease=?""", (message, job, lease)
            )


@asynccontextmanager
async def attached(store, *, limits=None):
    limits = limits or DocumentWorkers()
    if "comparison" not in limits.queues:
        yield
        return
    batch = Batch(limits.batch)
    stop = asyncio.Event()

    async def poll():
        while not stop.is_set() and not limits.draining():
            try:
                for job, user in await asyncio.to_thread(due, store, batch=batch):
                    async with limits.slot(stop) as allowed:
                        if not allowed:
                            return
                        await build(store, job, user)
            except Exception as exc:
                log.warning("Weekly comparison delayed (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=2)
            except TimeoutError:
                pass

    task = asyncio.create_task(poll())
    try:
        yield
    finally:
        stop.set()
        await task
