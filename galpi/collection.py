"""Manager-owned HWPX collections. A target owns one independent shared series."""

import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import logging
import re
import secrets
from typing import Annotated
import unicodedata

import httpx
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile

from . import collection_weekly
from . import collection_close as closing
from . import guest_edit, sharing, collection_mail, collection_messages, collection_receipts
from . import collection_roster, collection_compile, collection_review, collection_report
from .backend.extraction import MAX_UPLOAD, valid_empty_hwpx
from .collection_files import ingest
from .backend.store import digest, dump, now, uid
from .team_access import original, require

log = logging.getLogger(__name__)


def today():
    return datetime.now(timezone(timedelta(hours=9))).date()


class Start(BaseModel):
    requestId: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,96}$")
    title: str = Field(min_length=1, max_length=200)
    contacts: dict[str, list[str]] = Field(default_factory=dict)
    names: list[str]
    deadline: date


class Archive(BaseModel):
    archived: bool = Field(strict=True)


class Replace(BaseModel):
    previous: str | None = Field(max_length=64)


class LinkChange(Replace):
    days: int = 7
    until: int | None = None
    extend: bool = False
    stop: bool = False
    password: str | None = Field(default=None, min_length=6, max_length=64)


class Accept(Replace):
    id: str


def roster(names):
    result = {}
    for raw in names:
        name = " ".join(unicodedata.normalize("NFC", raw).split())
        if name:
            require("\0" not in name, 422)
            result.setdefault(name, name)
    require(result, 422)
    return list(result.values())


def managed(db, user, job):
    row = db.execute("SELECT * FROM hwpx_collections WHERE id=? AND manager=?", (job, user)).fetchone()
    require(row)
    return row


def active_token(row):
    if row["link_seed"] and row["guest"] and row["grant_id"]:
        record = json.loads(row["guest"])
        token = guest_edit.collection_token(row["doc"], row["link_seed"])
        if (record["grant"] == row["grant_id"] and guest_edit.valid(record)
                and secrets.compare_digest(record["hash"], digest(token.encode()))):
            return token
    return None


TARGET_QUERY = """SELECT t.*,s.value AS guest,m.grant_id,d.head,g.series,
             r.room,r.owner_key,b.hash AS base_hash,head_source.hash AS draft_hash
    FROM hwpx_targets t LEFT JOIN team_docs d ON d.id=t.doc AND d.team=t.team
    LEFT JOIN sources head_source ON head_source.id=d.head LEFT JOIN team_members m ON m.team=d.team AND m.role='owner' AND m.joined=1 AND m.account=?
    LEFT JOIN settings s ON s.name=('galpi.guest.' || t.doc)
    LEFT JOIN galpi_shares g ON g.doc=t.doc
    LEFT JOIN team_rooms r ON r.doc=t.doc LEFT JOIN sources b ON b.id=r.base
    WHERE t.collection=?"""
TARGETS = TARGET_QUERY + " ORDER BY t.ordinal"


def provision(store, user, job, target):
    """Clone the immutable original and its parsed blocks in one transaction per target."""
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        item = managed(db, user, job)
        row = db.execute("SELECT * FROM hwpx_targets WHERE collection=? AND id=?", (job, target)).fetchone()
        require(row)
        if row["doc"]:
            return
        owner, sid = "@account-" + user, uid("D")
        stem = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", row["name"] + " - " + item["title"])
        stem = stem[:180].strip(". ") or "작성본"
        name = stem + ".hwpx"
        suffix = 1
        while db.execute("SELECT 1 FROM sources WHERE owner=? AND name=? LIMIT 1", (owner, name)).fetchone():
            suffix += 1
            name = f"{stem} ({suffix}).hwpx"
        # Content-addressed bytes are shared, but the document, permissions,
        # file history, search blocks and all later checkpoints are independent.
        db.execute("INSERT INTO galpi_editions VALUES(?,?,?)", (sid, sid, ""))
        number = store.next_edition_number(db, owner, sid, name)
        require(db.execute(
            """INSERT INTO sources(id,owner,name,hash,version,approved,status,warnings,created)
               SELECT ?,?,?,hash,?,0,status,warnings,? FROM sources WHERE id=? AND owner=?""",
            (sid, owner, name, number, now(), item["template"], "@collection-" + job),
        ).rowcount, 409)
        db.execute(
            """INSERT INTO blocks(source,n,loc,body,structure,vec_contract,vec_digest,vec_plain)
               SELECT ?,n,loc,body,structure,'',vec_digest,vec_plain FROM blocks WHERE source=?""",
            (sid, item["template"]),
        )
        team = sharing.attach(db, owner, dict(workspace="", series=sid, id=sid, name=name, version=number))
        store.index_file(db, sid, name)
        doc = sharing.binding(db, team)["doc"]
        db.execute("UPDATE hwpx_targets SET team=?,doc=? WHERE id=?", (team, doc, target))
        guest_edit.issue(db, team, doc, user, None)


class Existing(Exception):
    """Roll back the duplicate ingest, retaining the first request's identity."""


def create(store, user, start, filename, data, spec=None, source=None, *, weekly=None, on_reserved=None, manifest=None):
    if not data or not valid_empty_hwpx(data):
        raise HTTPException(422, "collection_template")
    job = uid("C")
    names = roster(start.names)
    deadline = start.deadline.isoformat()
    if spec:
        spec["shape"] = collection_messages.shape(data)
    fields = [start.title, deadline, names, digest(data)]
    if manifest:
        fields.append(manifest)
    if start.contacts:
        for key, addresses in start.contacts.items():
            require(key in names and all(collection_roster.EMAIL.fullmatch(a) and "\0" not in a for a in addresses), 422)
        fields.append(start.contacts)
    if weekly:
        fields.append({"weekly": weekly.time})
    fingerprint = digest(dump(fields + ([spec] if spec else [])).encode())
    # Internal reservations have a namespace unavailable to form request IDs.
    request_id = "scheduled:" + start.requestId if on_reserved else start.requestId

    def reserve(db, sid, status):
        prior = db.execute(
            "SELECT id,fingerprint FROM hwpx_collections WHERE manager=? AND request_id=?",
            (user, request_id),
        ).fetchone()
        if prior:
            require(prior["fingerprint"] == fingerprint, 409)
            raise Existing(prior["id"])
        # A retry of a committed job may cross midnight. Only new jobs require a current deadline.
        if start.deadline < today():
            raise HTTPException(422, "collection_deadline")
        db.execute(
            """INSERT INTO hwpx_collections(id,manager,title,deadline,template,request_id,fingerprint)
               VALUES(?,?,?,?,?,?,?)""",
            (job, user, start.title, deadline, sid, request_id, fingerprint),
        )
        # The immutable template has its own ID. Preserve the precise selected
        # workspace edition, never infer provenance from names or equal bytes.
        if manifest:
            db.execute("INSERT INTO settings(name,value) VALUES(?,?)", ("forms.manifest."+job, manifest))
        if source:
            db.execute("INSERT INTO settings(name,value) VALUES(?,?)", ("collection.template." + job, source))
        db.executemany(
            "INSERT INTO hwpx_targets(id,collection,ordinal,name) VALUES(?,?,?,?)",
            [(uid("A"), job, number, name) for number, name in enumerate(names)],
        )
        if start.contacts:
            db.execute("INSERT INTO collection_contacts(job,contacts) VALUES(?,?)", (job, dump(start.contacts)))
        if spec:
            collection_receipts.connect(db,job,spec)
        if weekly:
            collection_weekly.register(db, user, job, weekly.time)
        if on_reserved:
            on_reserved(db, job)

    try:
        ingest(store, "@collection-" + job, filename, data, reserve_version=reserve,
               upload_limit=MAX_UPLOAD, defer_vectors=True, allow_empty_hwpx=True)
    except Existing as prior:
        job = prior.args[0]
    except ValueError as exc:
        raise HTTPException(422, "collection_template") from exc
    provision_pending(store, user, job, recurring=bool(weekly or on_reserved))
    return job


def provision_pending(store, user, job, *, recurring):
    with store.db() as db:
        pending = db.execute(
            "SELECT id FROM hwpx_targets WHERE collection=? AND doc IS NULL ORDER BY ordinal", (job,)
        ).fetchall()
    for (target,) in pending:
        try:
            provision(store, user, job, target)
        except Exception as exc:
            # A failed target remains unassigned. Never expose link data or
            # discard the links already handed out for successful targets.
            log.warning("Collection target %s not provisioned (%s)", target, type(exc).__name__)
    if recurring:
        collection_weekly.prepared(store, job)


async def changed(panel, row, submitted, watch=False):
    """Check actual acknowledged operations, never admissions or presence."""
    # A new series may start above v1 if a namesake was deleted.
    if submitted and submitted["channel"] in ("mail", "weekly", "form"):
        different = row["head"]!=row["series"] and row["draft_hash"]!=submitted["hash"]
    else:
        different = row["head"] != (submitted["source"] if submitted else row["series"])
    edited = bool(row["dirty"] or different)
    if not row["room"] or (edited and not watch):
        return edited, ""
    if not panel:
        return None, ""
    from .team_panel import position

    try:
        async with asyncio.timeout(3):
            status = (await panel.rpc(row, "status")).json()
        point = position(status, row["room"], row["base_hash"])
    except (HTTPException, httpx.HTTPError, ValueError, OSError):
        return None, ""
    baseline = submitted["point"] if submitted and submitted["room"] == row["room"] else 0
    stamp = digest(dump([row["room"], point]).encode()) if watch else ""
    return edited or (point["head"] or 0) > (baseline or 0), stamp


def contacts(db, job):
    row = db.execute("SELECT contacts FROM collection_contacts WHERE job=?", (job,)).fetchone()
    return json.loads(row["contacts"]) if row else {}


def template(db, user, job):
    item = managed(db, user, job)
    row = db.execute("SELECT name,hash FROM sources WHERE owner=? AND id=?",
                     ("@collection-" + job, item["template"])).fetchone()
    require(row)
    return row


def chat_brief(board, baseline, checked):
    """A manager-only view. Never put the board or this response in model history."""
    report = board["report"]
    mail = board["mail"]
    targets = board["targets"]
    groups = {key: [t["name"] for t in targets if t["status"] == key]
              for key in ("waiting", "editing", "review")}
    held = [t["name"] for t in targets if t["review"] and t["applied"]]
    change = None
    if baseline and baseline["inputs"]:
        before = {r["target"]: r for r in baseline["inputs"]}
        added, changed = [], []
        for target in targets:
            if not target["applied"]:
                continue
            old = before.pop(target["id"], None)
            if not old:
                added.append(target["name"])
            elif old["applied"] != target["applied"] or not any(
                h["id"] == old["applied"] and h["source"] == old["source"] for h in target["history"]
            ):
                changed.append(target["name"])
        change = dict(time=baseline["time"], headline=baseline.get("headline"), added=added, changed=changed,
                      removed=[r["name"] for r in before.values()])
    current = report["status"] == "ready" and not report["waiting"]
    return dict(checked=checked, applied=board["applied"], total=board["total"],
                closed=bool(board["closed"]), status=report["status"], headline=report.get("headline"),
                groups=groups, held=held, delayed=board["delayed"], candidates=len(board["candidates"]),
                mailGap=bool(mail and (mail["error"] or mail["pending"] or not mail["last"])),
                lastMail=mail["last"] if mail else None, change=change,
                comparison=next((r["auto"] for r in report["lines"] if r["id"] == "comparison"
                                 and r.get("auto")), None) if current and change else None)


async def dashboard(store, panel, user, job, *, brief=None):
    with store.db() as db:
        db.execute("BEGIN")
        checked = now()
        item = managed(db, user, job)
        addresses = contacts(db, job)
        rows = db.execute(TARGETS, (user, job)).fetchall()
        history = {r["id"]: [] for r in rows}
        for record in db.execute(
            """SELECT h.*,s.hash,q.issues,q.state AS review_state FROM hwpx_submissions h JOIN hwpx_targets t ON t.id=h.target
               LEFT JOIN collection_reviews q ON q.source=h.source
               JOIN sources s ON s.id=h.source
               WHERE t.collection=? ORDER BY h.rowid DESC""", (job,)
        ):
            history[record["target"]].append(record)

        mail,candidates,versions=collection_receipts.describe(db,job,rows,history)
        compilation=collection_compile.describe(db,job)
        report=collection_report.describe(store,db,job,user)
        baseline = None
        if brief == "yesterday":
            midnight = datetime.fromtimestamp(checked, timezone(timedelta(hours=9))).replace(
                hour=0, minute=0, second=0, microsecond=0)
            prior = db.execute(
                """SELECT * FROM collection_reports WHERE job=? AND requested>=? AND requested<?
                   ORDER BY version DESC LIMIT 1""", (job, int(midnight.timestamp())-86400, int(midnight.timestamp()))
            ).fetchone()
            baseline = collection_report.file_info(prior)
            if baseline:
                lines = json.loads(prior["lines"])
                if lines and lines[0].get("checkedTotals") == "v2":
                    baseline["headline"] = lines[0].get("headline")
        elif brief == "compare":
            baseline = next((r for r in report["confirmed"]
                             if report["status"] != "ready" or not report["current"]
                             or r["source"] != report["current"]["source"]), None)
        weekly = collection_weekly.info(db, job)
        if weekly:
            direct = [r["request_id"] for entries in history.values() for r in entries if r["channel"] == "weekly"]
            if direct and (level := collection_weekly.plan_level(min(direct), max(direct))):
                weekly["level"] = level
        closed=closing.receipt(db,job)
        sent=db.execute("SELECT count(*) FROM collection_dispatch WHERE job=? AND kind='request' AND state='accepted'",(job,)).fetchone()[0]
    by_id = {h["id"]:h for entries in history.values() for h in entries}
    changes = await asyncio.gather(*(
        changed(panel, r, by_id.get(r["applied"]),
                bool(mail) or (r["applied"] in by_id and by_id[r["applied"]]["channel"] in ("weekly","form")))
        for r in rows
    ))
    targets, dirty = [], []
    for row, (edited,stamp) in zip(rows, changes, strict=True):
        applied=row["applied"]
        if edited and not row["dirty"]:
            dirty.append((row["id"], row["applied"],row["head"]))
        review=next((h for h in versions[row["id"]] if h["state"]=="review"),None)
        targets.append(dict(
            review=review["id"] if review else None,
            request=collection_review.request_text(item["title"],row["name"],review["issues"]) if review else "",
            emails=addresses.get(row["name"], []),
            id=row["id"], name=row["name"], doc=row["doc"], team=row["team"], token=active_token(row),
            expires=json.loads(row["guest"]).get("expires") if row["guest"] else None,
            protected=bool(row["guest"] and json.loads(row["guest"]).get("verifier")),
            history=versions[row["id"]],stamp=stamp,applied=applied,draft=row["head"],opened=bool(row["room"]),dirty=bool(edited),
            status="review" if review else "submitted" if applied else "editing" if edited else "waiting",
            revising=bool(applied and edited),
        ))
    if dirty and not closed:
        from . import collection_briefing

        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany("""UPDATE hwpx_targets SET dirty=1 WHERE id=? AND applied IS ?
                               AND EXISTS(SELECT 1 FROM team_docs WHERE id=hwpx_targets.doc AND head=?)""", dirty)
            if any(not applied for _, applied, _ in dirty):
                collection_briefing.sync_workload(db, job)
                report = collection_report.describe(store, db, job, user)
    board = dict(id=job, closed=closed, sent=sent, title=item["title"], deadline=item["deadline"], total=len(rows),
                applied=sum(bool(r["applied"]) for r in rows), targets=targets,compilation=compilation,report=report,
                delayed=sum(value is None for value,_ in changes),mail=mail,candidates=candidates)
    if weekly:
        board["weekly"] = weekly
    if brief:
        result = chat_brief(board, baseline, checked)
        if brief == "yesterday":
            result["comparison"] = None
        return result
    return board


def install(app, routes, user_auth):
    from . import form_agent
    form_agent.install(app,routes,user_auth)
    from .collection_submit import submit
    from . import collection_dispatch, collection_directory
    collection_directory.install(app, routes, user_auth)
    collection_dispatch.install(app, routes, user_auth)
    collection_weekly.install(app, routes, user_auth)

    store = app.state.store
    collection_mail.install(app,routes,user_auth)

    def panel():
        return getattr(app.state, "team_link", None)

    from . import form_batch

    @routes.post("/teams/forms/collection/{job}/partition")
    def partition(job: str, data: dict, user: Annotated[str, user_auth]):
        return form_batch.partition(store, user, job, data.get("sources"), data.get("kind"))

    @routes.post("/teams/forms/collection/{job}/recheck")
    def recheck(job: str, data: dict, user: Annotated[str, user_auth]):
        return form_batch.recheck(store, user, job, data.get("sources"))

    @routes.get("/teams/forms/collection/{job}/status/download")
    async def status_excel(job: str, user: Annotated[str, user_auth]):
        from fastapi import Response
        board = await dashboard(store, panel(), user, job)
        raw = await asyncio.to_thread(form_batch.workbook, board)
        return Response(raw, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Cache-Control": "private, no-store"})

    @routes.get("/teams/collections")
    def jobs(user: Annotated[str, user_auth]):
        with store.db() as db:
            db.execute("BEGIN")
            return collection_report.summaries(db, user)

    @routes.post("/teams/collections/{job}/archive")
    def archive(job: str, data: Archive, user: Annotated[str, user_auth]):
        # Only the manager's list changes. Grants, deadlines and submissions stay intact.
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            managed(db, user, job)
            key = "collection.archive." + job
            if data.archived:
                db.execute("INSERT INTO settings(name,value) VALUES(?,?) ON CONFLICT(name) DO NOTHING", (key, user))
            else:
                db.execute("DELETE FROM settings WHERE name=? AND value=?", (key, user))
        return dict(archived=data.archived)

    @routes.get("/teams/collections/{job}/roster")
    def previous(job: str, user: Annotated[str, user_auth]):
        with store.db() as db:
            source = template(db, user, job)
            targets = {r["id"]:r["name"] for r in db.execute(
                "SELECT id,name FROM hwpx_targets WHERE collection=? ORDER BY ordinal", (job,))}
            names = list(targets.values())
            emails = collection_dispatch.addresses(db, job, targets)
            return dict(file=source["name"], names=names, contacts=emails)

    @routes.post("/teams/collections/roster")
    async def extract(user: Annotated[str, user_auth], request: Request):
        length = request.headers.get("content-length", "")
        require(length.isdecimal() and len(length)<12 and int(length)<=MAX_UPLOAD+2**20, 413)
        async with request.form(max_files=1, max_fields=1) as form:
            file = form.get("file")
            if isinstance(file, UploadFile):
                require((file.filename or "").lower().endswith(".hwpx"), 422)
                data = await file.read(MAX_UPLOAD+1)
            elif form.get("source"):
                with store.db() as db:
                    row = db.execute("SELECT name,hash FROM sources WHERE owner=? AND id=?",
                                     ("@account-" + user, str(form["source"]))).fetchone()
                    require(row)
                    require(row["name"].lower().endswith(".hwpx"), 422)
                data = await asyncio.to_thread(original, store, row)
            else:
                data = str(form.get("text", ""))
            require(len(data)<=MAX_UPLOAD, 413)
            return await asyncio.to_thread(collection_roster.suggest, data)

    @routes.post("/teams/collections")
    async def start(user: Annotated[str, user_auth], request: Request):
        require(getattr(panel(), "panel", None), 503)
        length = request.headers.get("content-length", "")
        require(length.isdecimal() and len(length) < 12 and int(length) <= MAX_UPLOAD + 2**20, 413)
        async with request.form(max_files=1, max_fields=9) as form:
            try:
                weekly = (collection_weekly.Options.model_validate_json(str(form["weekly"]))
                          if "weekly" in form else None)
                fields = Start.model_validate({
                    "contacts": json.loads(str(form.get("contacts", "{}"))),
                    "requestId": form.get("requestId"), "title": str(form.get("title", "")).strip(),
                    "deadline": form.get("deadline"), "names": json.loads(str(form.get("names"))),
                })
            except (ValueError, RecursionError):
                raise HTTPException(422) from None
            require("\0" not in fields.title, 422)
            if fields.deadline < today():
                with store.db() as db:
                    prior = db.execute("SELECT 1 FROM hwpx_collections WHERE manager=? AND request_id=?",
                                       (user, fields.requestId)).fetchone()
                if not prior:
                    raise HTTPException(422, "collection_deadline")
            file, source = form.get("file"), form.get("source")
            spec = sent_name = sent_data = None
            attachment = str(form.get("attachment",""))
            if form.get("mail"):
                try:
                    link = collection_mail.Link.model_validate_json(str(form["mail"]))
                except ValueError:
                    raise HTTPException(422) from None
                spec,sent_name,sent_data = await asyncio.to_thread(collection_mail.select,store,user,link,attachment)
            inherited = None
            if form.get("previous"):
                require(not attachment and not file and not source, 422)
                with store.db() as db:
                    row = template(db, user, str(form["previous"]))
                    if not weekly:
                        inherited = db.execute("SELECT value FROM settings WHERE name=?",
                                               ("forms.manifest." + str(form["previous"]),)).fetchone()
                name = row["name"]
                data = await asyncio.to_thread(original, store, row)
            elif attachment:
                if file or source or not spec or sent_name is None or sent_data is None:
                    raise HTTPException(422)
                name,data = sent_name,sent_data
            elif isinstance(file, UploadFile) and not source:
                name = file.filename or ""
                data = await file.read(MAX_UPLOAD + 1)
            else:
                require(not file and isinstance(source, str) and source, 422)
                with store.db() as db:
                    row = db.execute(
                        "SELECT name,hash FROM sources WHERE owner=? AND id=?", ("@account-" + user, source)
                    ).fetchone()
                    require(row)
                name = row["name"]
                data = await asyncio.to_thread(original, store, row)
            require(len(data) <= MAX_UPLOAD, 413)
            require(name.lower().endswith(".hwpx"), 422)
            manifest=form.get("manifest")
            if manifest:
                if not isinstance(manifest, str):
                    raise HTTPException(422)
                require(len(manifest)<200000 and isinstance(file,UploadFile) and not weekly,422)
                try:
                    plan=json.loads(manifest)
                    require(set(plan)=={"format","title","press","layout"} and plan["format"]=="galpi-form-v1",422)
                except (ValueError,TypeError,RecursionError):
                    raise HTTPException(422) from None
            job = await asyncio.to_thread(create, store, user, fields, name, data, spec, source or None, weekly=weekly,manifest=inherited[0] if inherited else manifest)
        return await dashboard(store, panel(), user, job)

    @routes.get("/teams/collections/{job}")
    async def detail(job: str, user: Annotated[str, user_auth]):
        return await dashboard(store, panel(), user, job)

    @routes.get("/teams/collections/{job}/brief")
    async def brief_job(user: Annotated[str,user_auth], job: str, basis: str = "compare"):
        require(basis in ("compare", "yesterday"), 400)
        return await dashboard(store, panel(), user, job, brief=basis)

    @routes.post("/teams/collections/{job}/closing")
    async def close_job(user: Annotated[str,user_auth], job:str, change:closing.Change):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            managed(db,user,job)
            closing.change(db,job,change)
            if change.action == "close":
                from .weekly_comparison import pin_following
                pin_following(db, job)
        return await dashboard(store,panel(),user,job)

    @routes.post("/teams/collections/{job}/{target}/accept")
    async def accept(user: Annotated[str,user_auth], job:str,target:str, change:Accept):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            managed(db,user,job)
            closing.ensure_open(db,job)
            collection_review.accept(db,job,target,change.id,change.previous)
        return await dashboard(store,panel(),user,job)

    @routes.post("/teams/collections/{job}/report")
    async def report_action(user: Annotated[str,user_auth],job:str,change:collection_report.Change):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            managed(db,user,job)
            closing.ensure_open(db,job)
            collection_report.change(store,db,job,user,change)
            if change.action == "confirm":
                from .weekly_comparison import pin_following
                pin_following(db, job)
        return await dashboard(store,panel(),user,job)

    @routes.get("/teams/collections/{job}/compilation/{source}/{mode}/download")
    def identified(user: Annotated[str,user_auth], job: str, source: str, mode: str):
        require(mode in ("index", "divider"), 422)

        def snapshot():
            with store.db() as db:
                db.execute("BEGIN")
                managed(db, user, job)
                row = db.execute(
                    """SELECT a.manifest FROM collection_results a JOIN collection_runs r
                       ON r.job=a.job AND r.generation=a.generation AND r.state='ready'
                       WHERE a.job=? AND a.source=?""", (job, source)
                ).fetchone()
                require(row, 409)
                items = collection_compile.manifest(db, job)
                require(items and items == json.loads(row["manifest"]), 409)
                return items

        items = snapshot()
        result = collection_compile.compile_ordered(app.state.onedit, items, mode=mode)
        require(result.get("error") != "busy", 429)
        require(not result.get("error"), 422)
        require(items == snapshot(), 409)
        return Response(result["hwpx"], media_type="application/octet-stream",
                        headers={"Cache-Control": "private, no-store"})

    @routes.get("/teams/collections/{job}/report/{source}/download")
    def with_cover(user: Annotated[str,user_auth],job:str,source:str):
        def snapshot():
            with store.db() as db:
                db.execute("BEGIN")
                managed(db,user,job)
                return collection_report.cover_inputs(db,job,source,user)

        items=snapshot()
        result=collection_compile.compile_ordered(app.state.onedit,items,cover=True)
        require(result.get("error")!="busy",429)
        require(not result.get("error"),422)
        require(items==snapshot(),409)
        return Response(result["hwpx"],media_type="application/octet-stream",
                        headers={"Cache-Control":"private, no-store"})

    @routes.post("/teams/collections/{job}/compile")
    async def retry_compile(user: Annotated[str,user_auth],job:str):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            managed(db,user,job)
            db.execute("""UPDATE collection_runs SET state='pending',problem=NULL,failed=NULL
              WHERE job=? AND state='failed'""",(job,))
        return await dashboard(store,panel(),user,job)

    @routes.post("/teams/collections/{job}/{target}/retry")
    async def retry(job: str, target: str, user: Annotated[str, user_auth]):
        await asyncio.to_thread(provision, store, user, job, target)
        return await dashboard(store, panel(), user, job)

    @routes.post("/teams/collections/{job}/{target}/reissue")
    async def reissue(job: str, target: str, change: LinkChange, user: Annotated[str, user_auth]):
        require(not (change.stop and change.password), 422)
        with store.db() as db:
            managed(db, user, job)
        verifier = guest_edit.password_hash(change.password)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            managed(db, user, job)
            row = next((r for r in db.execute(TARGETS, (user, job)) if r["id"] == target), None)
            if not row or not row["doc"]:
                raise HTTPException(404)
            require(active_token(row) == change.previous, 409)
            from .form_links import lookup
            require(not lookup(db,"retired."+target),410)
            if change.extend:
                guest_edit.manage(db, row["team"], row["doc"], user, "edit", days=change.days, until=change.until)
            elif change.stop:
                require(bool(change.previous), 409)
                guest_edit.revoke(db, row["doc"])
                db.execute("UPDATE hwpx_targets SET link_seed=NULL WHERE id=? AND collection=?", (target, job))
            else:
                if not verifier and row["guest"]:
                    verifier = json.loads(row["guest"])["verifier"]
                guest_edit.issue(db, row["team"], row["doc"], user, verifier, days=change.days, until=change.until,
                                 members=bool(row["guest"] and json.loads(row["guest"]).get("members")))
        return await dashboard(store, panel(), user, job)

    @routes.post("/teams/{team}/docs/{doc}/submission")
    async def submit_member(team: str, doc: str, user: Annotated[str, user_auth], request: Request):
        return await submit(panel(), request, user=user, team=team, doc=doc)
