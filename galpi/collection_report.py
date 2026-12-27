"""Revision-safe one-page briefing. Receipts and weekly assembly do not wait for this worker."""

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
import json
import logging
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import collection_analysis as analysis, collection_compile as compilation, shared
from .backend.materials import ingest
from .backend.store import dump, digest, now, uid
from .teams import require

log = logging.getLogger(__name__)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=1)
    action: Literal["save", "accept", "keep", "reset", "retry", "confirm"]
    instruction: str | None = None
    edits: dict[str, str] = Field(default_factory=dict)
    line: str = ""
    ai: bool | None = None
    aiFullText: bool = False
    aiModel: str = ""
    aiBinding: str = ""


def model(store, db, user):
    models = getattr(store, "model_health", None)
    if models:
        allowed = models.for_workspace(db, user)
        for spec in models.profiles:
            if spec.id in shared.ACCOUNT_MODELS and spec.id in allowed:
                provider = allowed[spec.id]
                if spec.matches(provider.key):
                    return spec.name, digest(("policy-report-full-v1:" + provider.key).encode()), provider
    return "", "", None


def binding(job, pin):
    return digest((job + ":" + pin).encode()) if pin else ""


def inputs(row):
    """An absent or unreadable manifest cannot establish which editions were used."""
    if not row or not row["manifest"]:
        return []
    try:
        items = json.loads(row["manifest"])
    except ValueError:
        return []
    keys = ("target", "name", "applied", "source", "hash")
    if not isinstance(items, list) or not all(
        isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k] for k in keys)
        for item in items
    ):
        return []
    return items


def publication(run, prior, records):
    """Compare by target and immutable edition, independently of count and display name."""
    items = inputs(prior)
    before = {m["target"]: (m["applied"], m["source"], m["hash"]) for m in items}
    after = {m["target"]: (m["applied"], m["source"], m["hash"]) for m in records}
    waiting = sum(before.get(k) != after.get(k) for k in before.keys() | after.keys())
    status = run["state"]
    if status in ("ready", "review") and (
        not before or len(before) != len(items) or waiting or prior["pages"] != 1
        or any(run[key] != prior[key] for key in ("version", "generation", "requested"))
    ):
        status = "failed"
    return status, waiting, items


def summaries(db, user):
    """One read snapshot and two queries, without opening live rooms or loading report text."""
    targets = defaultdict(list)
    for row in db.execute(
        """SELECT t.collection,t.id AS target,t.applied,h.source,s.hash,
                  t.applied IS NULL OR EXISTS(
                      SELECT 1 FROM hwpx_submissions a JOIN collection_reviews q ON q.source=a.source
                      WHERE a.target=t.id AND a.id<>t.applied AND q.state='pending') AS attention
           FROM hwpx_collections c JOIN hwpx_targets t ON t.collection=c.id
           LEFT JOIN hwpx_submissions h ON h.id=t.applied AND h.target=t.id
           LEFT JOIN sources s ON s.id=h.source AND s.owner=('@account-' || c.manager)
           WHERE c.manager=?""", (user,)
    ):
        targets[row["collection"]].append(row)
    result = []
    for row in db.execute(
        """SELECT c.id,c.title,c.deadline,r.state,r.version AS expected_version,
                  r.generation AS expected_generation,r.requested AS expected_time,
                  p.version,p.generation,p.requested,p.pages,p.manifest
           FROM hwpx_collections c LEFT JOIN collection_report_runs r ON r.job=c.id
           LEFT JOIN collection_reports p ON p.job=c.id AND p.version=(
               SELECT max(version) FROM collection_reports WHERE job=c.id)
           WHERE c.manager=? ORDER BY c.rowid DESC""", (user,)
    ):
        rows = targets[row["id"]]
        applied = [t for t in rows if t["applied"]]
        run = dict(state=row["state"] or "waiting", version=row["expected_version"],
                   generation=row["expected_generation"], requested=row["expected_time"])
        status, _, items = publication(run, row, applied)
        result.append(dict(id=row["id"], title=row["title"], deadline=row["deadline"],
                           total=len(rows), applied=len(applied), attention=sum(t["attention"] for t in rows),
                           reportStatus=status, reportCount=len(items)))
    return result


def file_info(row, items=None):
    if not row:
        return None
    return dict(
        source=row["source"],
        time=row["requested"],
        created=row["created"],
        pages=row["pages"],
        confirmed=row["confirmed"],
        inputs=[
            {k: r[k] for k in ("target", "name", "applied", "source")} for r in (inputs(row) if items is None else items)
        ],
    )


def latest(db, job):
    return db.execute(
        "SELECT * FROM collection_reports WHERE job=? ORDER BY version DESC LIMIT 1", (job,)
    ).fetchone()


def cover_inputs(db, job, source, user):
    """Combine only matching, current outputs, even if the caller has an older tab."""
    row = db.execute(
        """SELECT s.hash,r.manifest FROM collection_reports r
        JOIN collection_report_runs rr ON rr.job=r.job AND rr.version=r.version
        JOIN collection_runs c ON c.job=r.job AND c.generation=r.generation
        JOIN collection_results a ON a.job=c.job AND a.generation=c.generation AND a.manifest=r.manifest
        JOIN sources s ON s.id=r.source AND s.owner=?
        WHERE r.job=? AND r.source=? AND rr.state='ready' AND c.state='ready' AND r.pages=1""",
        ("@account-" + user, job, source),
    ).fetchone()
    require(row, 409)
    items = inputs(row)
    require(items and items == compilation.manifest(db, job), 409)
    return [dict(hash=row["hash"]), *items]


def describe(store, db, job, user):
    run: Any = db.execute("SELECT * FROM collection_report_runs WHERE job=?", (job,)).fetchone()
    if not run:
        # Offer the same instructions before the first valid submission without
        # enqueuing a blank report or writing anything during a dashboard read.
        run = dict(state="waiting", version=1, requested=0, problem=None, instruction="", destination="")
    prior = latest(db, job)
    status, waiting, items = publication(run, prior, compilation.manifest(db, job))
    current = file_info(prior, items)
    confirmed = [
        file_info(r)
        for r in db.execute(
            "SELECT * FROM collection_reports WHERE job=? AND confirmed IS NOT NULL ORDER BY version DESC",
            (job,),
        )
    ]
    lines = json.loads(prior["lines"]) if prior else []
    # Even a failed layout leaves the user's text editable. Never present it as the published file.
    if status == "failed":
        lines = overlay(lines, json.loads(run["edits"]))
    error = run["problem"] or ""
    if status != run["state"]:
        error = "보고서가 현재 반영본과 일치하지 않습니다. 다시 작성해 주세요."
    name, pin, _ = model(store, db, user)
    return dict(
        status=status,
        version=run["version"],
        requested=run["requested"],
        waiting=waiting,
        error=error,
        instruction=run["instruction"],
        current=current,
        confirmed=confirmed,
        lines=[{k: row[k] for k in ("id", "section", "text", "edited", "proposal")} for row in lines],
        ai=bool(pin and run["destination"] == pin),
        aiModel=name,
        aiRequested=bool(run["destination"]),
        aiBinding=binding(job, pin),
        aiUsed=bool(prior and prior["ai_used"]),
        aiFullText=bool(lines and lines[0].get("aiFullText")),
        aiSources=lines[0].get("aiSources") if lines else None,
    )


def change(store, db, job, user, data):
    run = db.execute("SELECT * FROM collection_report_runs WHERE job=?", (job,)).fetchone()
    if not run and data.action == "save":
        db.execute("""INSERT INTO collection_report_runs(job,version,generation,requested,state)
                      VALUES(?,1,0,0,'waiting')""", (job,))
        run = db.execute("SELECT * FROM collection_report_runs WHERE job=?", (job,)).fetchone()
    require(run)
    require(run["version"] == data.version and run["state"] != "pending", 409)
    prior = latest(db, job)
    status, _, _ = publication(run, prior, compilation.manifest(db, job))
    if data.action == "confirm":
        require(status == "ready", 409)
        db.execute(
            "UPDATE collection_reports SET confirmed=coalesce(confirmed,?) WHERE source=?",
            (now(), prior["source"]),
        )
        return
    edits = json.loads(run["edits"])
    instruction = run["instruction"]
    destination = run["destination"]
    rows = {row["id"]: row for row in json.loads(prior["lines"])} if prior else {}
    if data.action == "retry":
        require(status == "failed", 409)
    elif data.action == "save":
        if data.instruction is not None:
            instruction = data.instruction.strip()
            require("\0" not in instruction, 422)
        if data.ai is not None:
            name, pin, _ = model(store, db, user)
            require(
                not data.ai or (data.aiFullText and pin and name == data.aiModel
                                and data.aiBinding == binding(job, pin)), 409
            )
            destination = pin if data.ai else ""
        for key, value in data.edits.items():
            require(key in rows and value.strip() and not re.search(r"[\x00-\x1f\u2028\u2029]", value), 422)
            row = rows[key]
            edits[key] = dict(text=value.strip(), base=row["auto"], section=row["section"],
                              evidence=row.get("evidence"), claim=row.get("claim"),
                              subjects=row.get("subjects"))
    else:
        key = data.line
        require(key in rows and key in edits, 409)
        if data.action != "reset":
            require(status == "review" and rows[key]["proposal"], 409)
        if data.action == "keep":
            edits[key]["base"] = rows[key]["auto"]
            edits[key]["evidence"] = rows[key].get("evidence")
            edits[key]["claim"] = rows[key].get("claim")
            edits[key]["subjects"] = rows[key].get("subjects")
        else:
            del edits[key]
    require(
        db.execute(
            """UPDATE collection_report_runs SET version=version+1,edits=?,instruction=?,destination=?,
           state=CASE WHEN generation=0 THEN 'waiting' ELSE 'pending' END,problem=NULL WHERE job=? AND version=?""",
            (dump(edits), instruction, destination, job, data.version),
        ).rowcount,
        409,
    )


def overlay(rows, edits):
    from .collection_revision import conflict as contradicts

    out = []
    for row in rows:
        edit = edits.get(row["id"])
        value = edit["text"] if edit else row["auto"]
        conflict = edit and contradicts(edit, row)
        out.append(dict(row, text=value, edited=bool(edit), proposal=row["auto"] if conflict else None))
    # An edited observation may no longer have a source (e.g. the sole example was withdrawn).
    for key, edit in edits.items():
        if not any(r["id"] == key for r in rows):
            out.append(
                dict(
                    id=key,
                    section=edit["section"],
                    auto="",
                    short="",
                    text=edit["text"],
                    edited=True,
                    proposal="이 문장 삭제" if edit["base"] else None,
                )
            )
    return out


def manuscripts(title, rows):
    # Shorten the manuscript before a new layout, never touch the exported HWPX.
    last = None
    for level in range(3):
        selected = []
        body = ["## " + title]
        for section in ("조사 개요", "제출 현황", "주요 결과", "향후 조치"):
            group = []
            for row in rows:
                if row["section"] != section:
                    continue
                text = row["text"]
                if not row["edited"] and level:
                    if (
                        row["id"] == "examples" and not row.get("raw")
                        and not any(ref.startswith("M") or ref in ("기한", "기준", "현황") for ref in row.get("refs", []))
                        and level == 2
                        and any(r["id"] in ("metrics", "analysis") for r in rows)
                    ):
                        continue
                    if row["id"] != "metrics" or level == 2:
                        text = row["short"]
                group.append(dict(row, text=text, auto=text if not row["edited"] else row["auto"]))
            if group:
                body.append("□ **" + section + "**")
                for row in group:
                    selected.append(row)
                    body.append("○ " + row["text"])
        markdown = "\n\n".join(body)
        if markdown != last:
            yield markdown, selected
            last = markdown


def backfill(store):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""INSERT OR IGNORE INTO collection_report_runs(job,version,generation,requested,state)
            SELECT job,1,generation,requested,'pending' FROM collection_runs WHERE generation>0""")


def due(store):
    with store.db() as db:
        return [
            r[0]
            for r in db.execute(
                """SELECT job FROM collection_report_runs
          WHERE state='pending' AND (lease IS NULL OR expires<=?) AND requested<=?
          ORDER BY requested,rowid""",
                (now(), now() - 2),
            )
        ]


def claim(store, job):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            """UPDATE collection_report_runs SET lease=?,expires=? WHERE job=? AND state='pending'
            AND (lease IS NULL OR expires<=?)""",
            (uid("R"), now() + 300, job, now()),
        ).rowcount:
            return
        task = dict(
            db.execute(
                """SELECT r.*,c.title,c.manager,c.deadline FROM collection_report_runs r
               JOIN hwpx_collections c ON c.id=r.job WHERE r.job=?""",
                (job,),
            ).fetchone()
        )
        task["total"] = db.execute("SELECT count(*) FROM hwpx_targets WHERE collection=?", (job,)).fetchone()[
            0
        ]
        task["reviews"] = db.execute(
            """SELECT count(DISTINCT t.id) FROM hwpx_targets t
            JOIN hwpx_submissions h ON h.target=t.id JOIN collection_reviews q ON q.source=h.source
            WHERE t.collection=? AND q.state='pending'""",
            (job,),
        ).fetchone()[0]
        return task, compilation.manifest(db, job)


def active(db, task):
    return db.execute(
        """SELECT 1 FROM collection_report_runs r JOIN collection_runs c ON c.job=r.job
         WHERE r.job=? AND r.version=? AND r.lease=? AND r.generation=c.generation AND r.state='pending'""",
        (task["job"], task["version"], task["lease"]),
    ).fetchone()


def publish(store, task, records, rows, result, ai_used, guard=None):
    state = "review" if any(r["proposal"] for r in rows) else "ready"
    job = task["job"]

    def reserve(db, sid, status):
        if status not in ("extracted", "partial"):
            raise ValueError("empty_report")
        if guard:
            guard(db)
        if (
            not active(db, task)
            or records != compilation.manifest(db, job)
            or not db.execute(
                """UPDATE collection_report_runs SET state=?,lease=NULL,expires=NULL,problem=NULL
            WHERE job=? AND version=? AND lease=?""",
                (state, job, task["version"], task["lease"]),
            ).rowcount
        ):
            raise compilation.Superseded
        first = db.execute(
            "SELECT source FROM collection_reports WHERE job=? ORDER BY version LIMIT 1", (job,)
        ).fetchone()
        db.execute("INSERT INTO galpi_editions VALUES(?,?,?)", (sid, first[0] if first else sid, ""))
        db.execute(
            """INSERT INTO collection_reports(source,job,version,generation,manifest,requested,created,pages,lines,ai_used)
          VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                sid,
                job,
                task["version"],
                task["generation"],
                dump(records),
                task["requested"],
                now(),
                1,
                dump(rows),
                int(ai_used),
            ),
        )

    name = re.sub(r"[\\/\x00-\x1f]", "_", task["title"])[:164] + " 한 쪽 종합보고서.hwpx"
    ingest(
        store,
        "@account-" + task["manager"],
        name,
        result["hwpx"],
        reserve_version=reserve,
        defer_vectors=True,
    )


ERRORS = {
    "overflow": "원고를 줄여도 한 쪽을 넘습니다. 직접 수정한 문장이나 보고 지침을 조정하세요.",
    "ai": "AI 보고서 작성을 완료하지 못했습니다. 모델 연결과 자료 전송 권한을 확인한 뒤 다시 작성하세요.",
    "manuscript": "AI 원고의 구성이나 근거를 확인할 수 없어 새 판본을 저장하지 않았습니다. 다시 작성하세요.",
    "runtime": "온편집 조판 환경을 확인한 뒤 다시 작성하세요.",
    "integrity": "저장한 HWPX를 다시 열어 원고와 일치하는지 확인할 수 없습니다.",
    "layout": "온편집에서 한 쪽과 내용 넘침 여부를 확인하지 못했습니다.",
    "source": "반영본 원문을 확인하지 못했습니다. 파일 상태를 확인하고 다시 작성하세요.",
}


def render(bridge, markdown):
    from .onedit.collection_report import render as layout

    return layout(bridge, markdown)


def result_title(title, interim):
    """Use one stage label even when the supplied title already ends in 결과."""
    label = "중간결과" if interim else "종합결과"
    title = title.strip()
    if title.endswith(label):
        return title
    stem = re.sub(r"(?:^|\s+)(?:중간\s*|종합\s*)?결과$", "", title)
    return f"{stem} {label}".strip()


async def layouts(store, task, facts):
    from . import collection_insight

    interim = len(facts) < task["total"]
    edits = json.loads(task["edits"])
    if task["destination"]:
        async for title, draft, expected in collection_insight.compose(store, task, facts):
            def guard(db, packet=expected):
                collection_insight.verify(store, db, task, facts, packet)

            if interim:
                title = result_title(title, interim)
            for markdown, selected in manuscripts(title, overlay(draft, edits)):
                yield markdown, selected, guard
    else:
        title = result_title(analysis.clean(task["title"]), interim)
        for markdown, selected in manuscripts(title, overlay(analysis.draft(task, facts), edits)):
            yield markdown, selected, None


async def build(bridge, job):
    from .collection_insight import InvalidManuscript, Unavailable

    store = bridge.store
    work = await asyncio.to_thread(claim, store, job)
    if not work:
        return
    task, items = work
    error = None
    try:
        error = "source"
        facts = await asyncio.to_thread(analysis.collect, store, job, items)
        error = "ai" if task["destination"] else "layout"
        async for markdown, selected, guard in layouts(store, task, facts):
            with store.db() as db:
                if not active(db, task):
                    return
            error = "layout"
            result = await asyncio.to_thread(render, bridge, markdown)
            error = result.get("error")
            if not error:
                if result.get("pages") != 1 or result.get("overflow") is not False:
                    error = "layout"
                    break
                error = "integrity"
                await asyncio.to_thread(publish, store, task, items, selected, result, guard is not None, guard)
                error = None
                return
            if error != "overflow":
                break
    except compilation.Superseded:
        error = None
    except Exception as exc:
        if isinstance(exc, InvalidManuscript):
            error = "manuscript"
        elif isinstance(exc, Unavailable):
            error = "ai"
        log.warning("Report generation failed (%s)", type(exc).__name__)
        error = error or "layout"
    finally:
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if error:
                db.execute(
                    """UPDATE collection_report_runs SET state='failed',problem=?
                    WHERE job=? AND version=? AND lease=?""",
                    (ERRORS.get(str(error), ERRORS["layout"]), job, task["version"], task["lease"]),
                )
            db.execute(
                "UPDATE collection_report_runs SET lease=NULL,expires=NULL WHERE job=? AND lease=?",
                (job, task["lease"]),
            )


@asynccontextmanager
async def attached(bridge):
    stop = asyncio.Event()
    await asyncio.to_thread(backfill, bridge.store)

    async def poll():
        while not stop.is_set():
            try:
                for job in await asyncio.to_thread(due, bridge.store):
                    if stop.is_set():
                        break
                    await build(bridge, job)
            except Exception as exc:
                log.warning("Report retry delayed (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
            except TimeoutError:
                pass

    worker = asyncio.create_task(poll())
    try:
        yield
    finally:
        stop.set()
        await worker
