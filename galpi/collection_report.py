"""Revision-safe one-page briefing. Receipts and weekly assembly do not wait for this worker."""

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
import json
import logging
import os
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import collection_analysis as analysis, collection_compile as compilation, shared
from . import collection_recovery as recovery
from . import collection_briefing as briefing, report_worker
from .collection_files import Busy, ingest, shutting_down
from .backend.store import dump, digest, now, uid
from .onedit import weekly
from .team_access import require
from .document_workers import Batch, DocumentWorkers

log = logging.getLogger(__name__)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=1)
    action: Literal["save", "accept", "keep", "reset", "retry", "confirm"]
    instruction: str | None = None
    edits: dict[str, str] = Field(default_factory=dict)
    line: str = ""
    ai: bool | None = None
    once: bool = False
    aiFullText: bool = False
    aiModel: str = ""
    aiEditor: str = ""
    aiBinding: str = ""


def editor_label(store):
    return "Gemma 4 31B IT" if getattr(store, "document_editor", None) else ""


def model(store, db, user):
    models = getattr(store, "model_health", None)
    if models:
        editor = getattr(store, "document_editor", None)
        if editor is not None:
            from .core.gemma import GemmaEditor
            if not isinstance(editor, GemmaEditor) or editor.profile != GemmaEditor.profile:
                # A configured site with an unavailable editor must not silently
                # send both stages to the author or reuse a single-model grant.
                return "", "", None
        allowed = models.for_workspace(db, user)
        for spec in models.profiles:
            if spec.id in shared.ACCOUNT_MODELS and spec.id in allowed:
                provider = allowed[spec.id]
                if spec.matches(provider.key):
                    scope = ("policy-report-full-v1:" + provider.key if editor is None else
                             dump(["policy-report-full-v2", provider.key, editor.key, editor.profile.route]))
                    return spec.name, digest(scope.encode()), provider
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
    """One read snapshot, without opening live rooms or loading report text."""
    heartbeat = None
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
        """SELECT c.id,c.title,c.deadline,c.request_id,z.closed,a.name AS archived,r.state,r.version AS expected_version,
                  r.generation AS expected_generation,r.requested AS expected_time,
                  m.job IS NOT NULL AND m.success IS NULL AS mail_pending,
                  json_extract(p.lines,'$[0].headline') AS headline,
                  json_extract(p.lines,'$[0].checkedTotals') AS checked_totals,
                  p.version,p.generation,p.requested,p.pages,p.manifest
           FROM hwpx_collections c LEFT JOIN collection_report_runs r ON r.job=c.id
           LEFT JOIN settings a ON a.name=('collection.archive.' || c.id) AND a.value=c.manager
           LEFT JOIN collection_mail m ON m.job=c.id
           LEFT JOIN collection_closures z ON z.job=c.id
           LEFT JOIN collection_reports p ON p.job=c.id AND p.version=(
               SELECT max(version) FROM collection_reports WHERE job=c.id)
           WHERE c.manager=? ORDER BY c.rowid DESC""", (user,)
    ):
        rows = targets[row["id"]]
        applied = [t for t in rows if t["applied"]]
        run = dict(state=row["state"] or "waiting", version=row["expected_version"],
                   generation=row["expected_generation"], requested=row["expected_time"])
        status, _, items = publication(run, row, applied)
        summary = dict(id=row["id"], title=row["title"], deadline=row["deadline"],
                       total=len(rows), applied=len(applied), attention=sum(t["attention"] for t in rows),
                       reportStatus=status, reportCount=len(items), mailPending=bool(row["mail_pending"]))
        if status == "pending":
            heartbeat = heartbeat or report_worker.signal(db)
            if notice := report_worker.notice(heartbeat, run["requested"]):
                summary["reportNotice"] = notice
        if row["archived"]:
            summary["archived"] = True
        if row["closed"]:
            summary["closed"] = row["closed"]
        if row["request_id"].startswith("chat-"):
            summary["requestId"] = row["request_id"]
        if status == "ready" and row["headline"] and row["checked_totals"] == "v2":
            summary["headline"] = row["headline"]
        result.append(summary)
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


def pending_once(db, job, run):
    if run["state"] != "pending" or run["destination"]:
        return
    row = db.execute("SELECT value FROM settings WHERE name=?", ("collection.once." + job,)).fetchone()
    if row:
        grant = json.loads(row[0])
        if grant["version"] == run["version"] and grant["generation"] == run["generation"]:
            return grant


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
    error, progress = recovery.describe(run, prior)
    if status != run["state"]:
        progress = None
        error = "보고서가 현재 반영본과 일치하지 않습니다. 다시 작성해 주세요."
    name, pin, _ = model(store, db, user)
    published = status in ("ready", "review") and not waiting
    preview = [] if published or status == "failed" and progress and any(
        e["category"] in ("number", "output", "format", "empty") for e in (progress["events"] or [])
    ) else None
    audit = analysis.audit(db, job, preview=preview)
    partial = evidence = None
    if published and preview and len(preview) == len(audit) == len(items):
        _, ranked, totals, _, _ = analysis.measures(preview, run["instruction"])
        keys = [key for key in ranked if len(totals[key]) == len(audit)][:6]
        if keys:
            evidence = dict(head=[f"{label}({unit})" for label, unit in keys],
                            values={row["applied"]: [analysis.fmt(totals[k][i]) for k in keys]
                                    for i, row in enumerate(audit)},
                            sums=[analysis.fmt(sum(totals[k].values())) for k in keys])
    elif preview and len(preview) == len(audit):
        values, ranked, totals, _, _ = analysis.measures(preview, run["instruction"])
        summary = [f"{name} 합계 {value}" for (name, value), key in zip(values, ranked)
                   if len(totals[key]) == len(preview)]
        if summary:
            table = analysis.institution_grid(preview, run["instruction"], paired=True) or {}
            partial = dict(id="breakdown", text=" · ".join(summary), grid=table.get("grid"),
                           detail=table.get("detail"))
    return dict(
        status=status,
        notice=report_worker.notice(report_worker.signal(db), run["requested"]) if status == "pending" else None,
        headline=(lines[0].get("headline") if status == "ready" and lines and
                  lines[0].get("checkedTotals") == "v2" else None),
        audit=audit, partial=partial, evidence=evidence,
        version=run["version"],
        requested=run["requested"],
        waiting=waiting,
        error=error,
        recovery=progress,
        instruction=run["instruction"],
        current=current,
        confirmed=confirmed,
        lines=[{k: row[k] for k in ("id", "section", "text", "auto", "edited", "proposal", "grid", "detail") if k in row}
               for row in lines] + ([dict(id="overview", section="조사 개요", text="", edited=False, proposal=None)]
                                    if lines and not any(r["id"] == "overview" for r in lines) else []),
        ai=bool(pin and run["destination"] == pin),
        aiModel=name,
        aiEditor=editor_label(store) if pin else "",
        aiRequested=bool(run["destination"]),
        oncePending=bool(pending_once(db, job, run)),
        aiBinding=binding(job, pin),
        repairNotes=[r["repair"] for r in lines if r.get("repair")],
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
    if data.once:
        require(data.action == "save" and data.ai and not data.edits and not run["destination"]
                and run["generation"] > 0 and run["state"] != "waiting", 409)
    withdrawing = bool(
        data.action == "save" and data.ai is False and not data.edits
        and recovery.events(run["problem"]) and (run["destination"] or pending_once(db, job, run))
    )
    require(run["version"] == data.version and (run["state"] != "pending" or withdrawing), 409)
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
                not data.ai or (data.aiFullText and pin and name == data.aiModel and data.aiEditor == editor_label(store)
                                and data.aiBinding == binding(job, pin)), 409
            )
            destination = pin if data.ai else ""
        if prior:
            rows.setdefault("overview", dict(section="조사 개요", auto=""))
        for key, value in data.edits.items():
            require(key in rows and (key == "overview" or value.strip()) and not re.search(r"[\x00-\x1f\u2028\u2029]", value), 422)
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
    # Scope ad-hoc consent to one immutable applied set and report version.
    # Never set the recurring destination or replace the ongoing instructions.
    key = "collection.once." + job
    db.execute("DELETE FROM settings WHERE name=?", (key,))
    if data.once:
        grant = dict(version=data.version + 1, generation=run["generation"],
                     destination=destination, instruction=instruction)
        db.execute("INSERT INTO settings(name,value) VALUES(?,?)", (key, dump(grant)))
        destination, instruction = "", run["instruction"]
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
    if "overview" in edits and not any(r["id"] == "overview" for r in rows):
        rows = [*rows, dict(id="overview", section="조사 개요", auto="", short="")]
    for row in rows:
        edit = edits.get(row["id"])
        value = edit["text"] if edit else row["auto"]
        # A locally supplied purpose is independent of the model's choice
        # to include a background paragraph in any particular edition.
        purpose = row["id"] == "overview" and edit and not row.get("invalidated") and (
            not edit["base"] or (not row["auto"] and not re.search(r"\d", edit["text"]) and not edit.get("subjects"))
        )
        hidden = row["id"] == "overview" and edit and not value
        conflict = edit and not hidden and not purpose and contradicts(edit, row)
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
    for level in range(4):
        selected = []
        body = ["## " + title]
        sections = dict.fromkeys(r["section"] for r in rows)
        # Keep the author's finding headings and lead with the answer.
        trailing = ("조사 개요", "제출 현황", "향후 조치")
        for section in [*(k for k in sections if k not in trailing), *trailing]:
            group = []
            for row in rows:
                if row["section"] != section:
                    continue
                text = row["text"]
                if row["id"] == "overview" and not text:
                    continue
                if not row["edited"] and level:
                    if row.get("omitShort"):
                        continue
                    # The formatting pass marks independent background examples.
                    # Never trim a changed claim, an edit or the only finding.
                    if (level >= 2 and row.get("supplement") and not row.get("invalidated")
                            and any(r.get("raw") and not r.get("supplement")
                                    and r["section"] not in trailing for r in rows)):
                        continue
                    if (
                        row["id"] == "examples" and not row.get("raw")
                        and not any(ref.startswith("M") or ref in ("기한", "기준", "현황") for ref in row.get("refs", []))
                        and level >= 2
                        and any(r["id"] in ("metrics", "analysis") for r in rows)
                    ):
                        continue
                    if row["id"] not in ("metrics", "comparison", "correction") or level == 3:
                        text = row["short"]
                item = dict(row, text=text, auto=text if not row["edited"] else row["auto"])
                if row["edited"] or level:
                    item.pop("grid", None)
                    item.pop("detail", None)
                group.append(item)
            if group:
                body.append("□ **" + section + "**")
                for row in group:
                    selected.append(row)
                    if grid := row.get("grid"):
                        header, *values = grid
                        body.append("\n".join(
                            "| " + " | ".join(cells) + " |"
                            for cells in (header, ["---"] * len(header), *values)
                        ))
                        if row["detail"]:
                            body.append("○ " + row["detail"])
                    else:
                        body.append("○ " + row["text"])
        # Retain the automatic sentence for reset and reuse, outside the rendered HWPX.
        selected.extend(r for r in rows if r["id"] == "overview" and not r["text"])
        # The first AI paragraph carries the consent-bound cache and reading
        # provenance, even if a legacy manuscript placed its overview first.
        if selected and rows[0].get("signature") and not selected[0].get("signature"):
            for key in ("signature", "method", "aiFullText", "aiSources", "title", "snapshot", "presentation"):
                if key in rows[0]:
                    selected[0][key] = rows[0][key]
                    for other in selected[1:]:
                        other.pop(key, None)
        if selected and "workload" in rows[0]:
            selected[0]["workload"] = rows[0]["workload"]
        markdown = "\n\n".join(body)
        if markdown != last:
            yield markdown, selected
            last = markdown


def backfill(store):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""INSERT OR IGNORE INTO collection_report_runs(job,version,generation,requested,state)
            SELECT job,1,generation,requested,'pending' FROM collection_runs WHERE generation>0""")


def due(store, *, batch=None):
    # claim() repeats this filter atomically. An unclaimed new revision bypasses
    # an older retry delay, but an active worker still owns its lease.
    batch = batch or Batch()
    with store.db() as db:
        rows = db.execute(
            """SELECT job,requested,rowid FROM collection_report_runs
               WHERE state='pending'
               AND ((lease IS NULL AND (problem IS NULL OR expires IS NULL)) OR expires<=?)
               AND requested<=? AND (requested,rowid)>(?,?) ORDER BY requested,rowid LIMIT ?""",
            (now(), *batch.params(now()-2)),
        ).fetchall()
    batch.advance(rows)
    return [row[0] for row in rows]


def claim(store, job):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            """UPDATE collection_report_runs SET lease=?,expires=? WHERE job=? AND state='pending'
               AND ((lease IS NULL AND (problem IS NULL OR expires IS NULL)) OR expires<=?)""",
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
        if once := pending_once(db, job, task):
            task.update(once=True, destination=once["destination"], instruction=once["instruction"])
        else:
            db.execute("DELETE FROM settings WHERE name=?", ("collection.once." + job,))
        history = recovery.events(task["problem"])
        task["recovery"] = history[-1] if history else None
        task["total"] = db.execute("SELECT count(*) FROM hwpx_targets WHERE collection=?", (job,)).fetchone()[
            0
        ]
        task["reviews"] = db.execute(
            """SELECT count(DISTINCT t.id) FROM hwpx_targets t
            JOIN hwpx_submissions h ON h.target=t.id JOIN collection_reviews q ON q.source=h.source
            WHERE t.collection=? AND q.state='pending'""",
            (job,),
        ).fetchone()[0]
        task.update(briefing.context(db, task))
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
                """UPDATE collection_report_runs SET state=?,lease=NULL,expires=NULL,problem=?
            WHERE job=? AND version=? AND lease=?""",
                (state, task["problem"], job, task["version"], task["lease"]),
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
        briefing.sync_workload(db, job)

    name = re.sub(r"[\\/\x00-\x1f]", "_", task["title"])[:164] + " 한 쪽 종합보고서.hwpx"
    ingest(
        store,
        "@account-" + task["manager"],
        name,
        result["hwpx"],
        reserve_version=reserve,
        defer_vectors=True,
    )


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
    if stem == title:
        stem = re.sub(r"(?<=\S)\s+취합$", "", stem)
    return f"{stem} {label}".strip()


async def layouts(store, task, facts):
    from . import collection_insight

    interim = len(facts) < task["total"]
    edits = json.loads(task["edits"])
    if task["destination"]:
        async for title, draft, expected in collection_insight.compose(store, task, facts):
            def guard(db, packet=expected):
                collection_insight.verify(store, db, task, facts, packet)

            # The approved job title retains the period and the scope. Digits in
            # free model text cannot be treated as trusted calendar data.
            name = analysis.clean(task["title"])
            if re.search(r"\d", name):
                title = result_title(name, interim)
            elif interim:
                title = result_title(title, interim)
            draft = [row for row in draft if row["id"] != "breakdown"]
            if draft and draft[0].get("aiSources") == len(facts):
                table = analysis.institution_grid(facts, task["instruction"], paired=True)
                if table:
                    if any("계산" in row.get("refs", []) for row in draft):
                        table["detail"] = ""
                        table["omitShort"] = True
                    draft.append(table)
            for markdown, selected in manuscripts(title, overlay(briefing.integrate(task, draft, facts), edits)):
                yield markdown, selected, guard
    else:
        title = result_title(analysis.clean(task["title"]), interim)
        draft = briefing.integrate(task, analysis.draft(task, facts), facts)
        for markdown, selected in manuscripts(title, overlay(draft, edits)):
            yield markdown, selected, None


async def build(bridge, job, *, stop=None):
    store = bridge.store
    work = await asyncio.to_thread(claim, store, job)
    if not work:
        return
    task, items = work
    failure = None
    stage = "source"
    try:
        if stop and stop.is_set():
            return
        facts = await asyncio.to_thread(analysis.collect, store, job, items)
        if stop and stop.is_set():
            return
        task["movement"] = None if task.get("once") else briefing.movement(task, facts)
        stage = "ai" if task["destination"] else "layout"
        error = "overflow"
        standalone = None
        async for markdown, selected, guard in layouts(store, task, facts):
            with store.db() as db:
                if not active(db, task):
                    return
            # Automatic summaries can be rebuilt locally. Finish an approved
            # model response instead of turning a stop into another model call.
            if stop and stop.is_set() and not task["destination"]:
                return
            stage = "layout"
            result = await asyncio.to_thread(render, bridge, markdown)
            if (result.get("error") == "layout" and guard
                    and len(recovery.events(task["problem"])) < len(recovery.DELAYS)):
                # Keep the validated AI text in memory for a one-off retry of
                # the offline renderer. Never send it to another model.
                with store.db() as db:
                    if not active(db, task):
                        return
                event, _ = recovery.failure("layout")
                task["problem"] = dump([*recovery.events(task["problem"]), event])
                result = await asyncio.to_thread(render, bridge, markdown)
            error = result.get("error")
            if not error:
                if result.get("pages") != 1 or result.get("overflow") is not False:
                    error = "integrity"
                    break
                # The compilation uses the first submission's paper. Keep
                # the best standalone draft while trying shorter manuscripts.
                if await asyncio.to_thread(weekly.cover_overflows, bridge, result["hwpx"], items[0]["hash"]):
                    if standalone is None:
                        standalone = selected, result, guard
                    error = "overflow"
                    stage = "ai" if guard else "layout"
                    continue
                standalone = selected, result, guard
                break
            if error != "overflow":
                break
            stage = "ai" if guard else "layout"
        if standalone is None:
            failure = recovery.failure(error)
        else:
            stage = "integrity"
            selected, result, guard = standalone
            # Bind the headline to this publication without parsing the draft.
            metrics, ranked, totals, _, _ = analysis.measures(facts, task["instruction"])
            if ranked and len(totals[ranked[0]]) == len(facts) and not any(f["audit"]["problems"] for f in facts):
                selected[0]["checkedTotals"] = "v2"
                label, value = metrics[0]
                selected[0]["headline"] = f"{label} 합계 {value}"
            await asyncio.to_thread(publish, store, task, items, selected, result, guard is not None, guard)
    except compilation.Superseded:
        return
    except Exception as exc:
        if not task["destination"] and (shutting_down(exc) or isinstance(exc, Busy)):
            return
        failure = recovery.failure(stage, exc)
        log.warning("Report generation failed (%s)", failure[0]["code"])
    finally:
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if failure:
                recovery.record(db, task, *failure)
            if task.get("once"):
                db.execute("""DELETE FROM settings WHERE name=? AND EXISTS(
                    SELECT 1 FROM collection_report_runs WHERE job=? AND version=? AND state<>'pending')""",
                           ("collection.once." + job, job, task["version"]))
            # Only the holder can release a lease. A newer submission may
            # have superseded this version while the outside work ran.
            db.execute(
                "UPDATE collection_report_runs SET lease=NULL,expires=NULL WHERE job=? AND lease=?",
                (job, task["lease"]),
            )


@asynccontextmanager
async def attached(bridge, *, limits=None):
    # Only elected nodes may take a lease and start a provider request.
    role = os.environ.get("GALPI_REPORT_WORKER", "1")
    if role not in ("0", "1"):
        raise ValueError("GALPI_REPORT_WORKER must be 0 or 1")
    limits = limits or DocumentWorkers()
    if role == "0" or "report" not in limits.queues:
        yield
        return
    batch = Batch(limits.batch)
    stop = asyncio.Event()
    await asyncio.to_thread(backfill, bridge.store)

    async def poll():
        while not stop.is_set() and not limits.draining():
            try:
                for job in await asyncio.to_thread(due, bridge.store, batch=batch):
                    async with limits.slot(stop) as allowed:
                        if not allowed:
                            return
                        await build(bridge, job, stop=stop)
            except Exception as exc:
                log.warning("Report retry delayed (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
            except TimeoutError:
                pass

    async def heartbeat():
        # Long layout calls must not hide a running worker. Heartbeat failures
        # never restart a model call or change ownership of a pending report.
        while not stop.is_set() and not limits.draining() and not worker.done():
            try:
                await asyncio.to_thread(report_worker.pulse, bridge.store)
            except Exception as exc:
                log.warning("Report heartbeat unavailable (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=report_worker.INTERVAL)
            except TimeoutError:
                pass

    worker = asyncio.create_task(poll())
    monitor = asyncio.create_task(heartbeat())
    try:
        yield
    finally:
        stop.set()
        await asyncio.gather(worker, monitor)
