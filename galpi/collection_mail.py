"""Sent-message selection, durable per-collection inbox cursor and background reconciliation."""

import asyncio
from contextlib import asynccontextmanager
import json
import logging
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel

from . import collection_close as closing
from . import (
    collection_imap as provider,
    collection_messages as messages,
    collection_receipts as receipts,
    works_auth, works_sync,
)
from .backend.store import digest, dump, now, uid
from .team_access import original, require

log = logging.getLogger(__name__)


class Recipient(BaseModel):
    email: str
    name: str


class Link(BaseModel):
    id: str
    recipients: list[Recipient]


class Decision(BaseModel):
    id: str
    target: str
    previous: str | None
    action: Literal["apply", "ignore"]


class Draft(BaseModel):
    id: str
    base: str
    stamp: str = ""
    previous: str | None


def key(box, number):
    # Reopening the chooser after a folder reset or account change invalidates old selections.
    return str(number) + "-" + digest(dump([box.identity, box.validity, number]).encode())


def summary(ref, msg):
    return dict(id=ref, title=messages.clean(msg["Subject"]), time=messages.stamp(msg))


def sent(user, ref=""):
    try:
        with provider.mailbox(user, "sent") as box:
            if not ref:
                return [summary(key(box, n), box.message(n, headers=True)) for n in reversed(box.uids())]
            part = ref.partition("-")[0]
            require(part.isdecimal() and len(part) <= 10 and key(box, int(part)) == ref, 409)
            msg = box.message(int(part))
            return msg, box.identity
    except provider.MailError:
        raise HTTPException(503, "mail_unavailable") from None


def select(store, user, link, attachment=""):
    if link.id.startswith("nw-"):
        return works_sync.sent(store, user, ref=link.id, link=link, attachment=attachment)
    msg, identity = sent(user, link.id)
    known = {r["email"] for r in messages.recipients(msg)}
    addresses = {r.email.casefold(): messages.clean(r.name) for r in link.recipients}
    require(addresses.keys() <= known and len(addresses) == len(link.recipients), 422)
    spec = dict(
        summary(link.id, msg),
        identity=identity,
        message=messages.clean(msg["Message-ID"]),
        addresses=addresses,
    )
    if attachment:
        for i, (name, part) in enumerate(messages.parts(msg)):
            if str(i) == attachment:
                try:
                    return spec, name, messages.original(part)
                except ValueError:
                    raise HTTPException(422, "collection_template") from None
        raise HTTPException(422)
    return spec, None, None


def collect(store, user, job, spec, box, n):
    header = messages.identify(box.message(n, headers=True), spec)
    if header is None:
        return False
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "UPDATE collection_mail_queue SET subject=? WHERE job=? AND validity=? AND message_uid=?",
            (header["subject"], job, box.validity, n),
        )
    message = box.message(n)
    require(header == messages.identify(message, spec), 409)
    parts = list(messages.parts(message))
    if not parts:
        # A conversational reply without documents isn't a submission.
        return False
    damaged = False
    for index, (name, part) in enumerate(parts):
        try:
            data = messages.original(part)
        except ValueError:
            damaged = True
            continue
        item = messages.evidence(header, spec, name, data, len(parts))
        key = item["message"] or [item["sender"], item["subject"], item["stamp"]]
        origin = digest(dump([key, item["sender"], index, digest(data)]).encode())
        receipts.receive(store, user, job, item, name, data, origin)
    if damaged:
        raise ValueError("attachment")
    return True


def scan(store, user, job):
    lease = uid("L")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT m.* FROM collection_mail m JOIN hwpx_collections c ON c.id=m.job
               WHERE m.job=? AND c.manager=?""",
            (job, user),
        ).fetchone()
        require(row)
        if closing.receipt(db,job):
            return
        if row["lease"] and row["expires"] > now():
            return
        db.execute(
            "UPDATE collection_mail SET lease=?,expires=?,started=coalesce(started,?) WHERE job=?",
            (lease, now() + 90, now(), job),
        )
    error = ""
    spec = json.loads(row["spec"])
    # A linked sent message can coexist with reminders sent from this board.
    spec["job_reference"] = messages.reference(job)
    try:
        if spec.get("provider") == "works":
            error = works_sync.reconcile(store, user, job, spec, lease)
            return
        with provider.mailbox(user, "inbox") as box:
            if box.identity != spec["identity"]:
                raise provider.MailError("mail_configuration")
            cursor = row["cursor_uid"] if row["validity"] == box.validity else 0
            new = box.uids(cursor)
            # The snapshot and its retry queue commit together, before any message fetch.
            with store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                require(
                    db.execute(
                        """UPDATE collection_mail SET validity=?,cursor_uid=?,expires=?,
                       ignored=CASE WHEN validity=? THEN ignored ELSE 0 END WHERE job=? AND lease=?""",
                        (
                            box.validity,
                            max(new, default=cursor),
                            now() + 90,
                            box.validity,
                            job,
                            lease,
                        ),
                    ).rowcount,
                    409,
                )
                if row["validity"] != box.validity:
                    db.execute("DELETE FROM collection_mail_queue WHERE job=?", (job,))
                if new:
                    db.executemany(
                        "INSERT OR IGNORE INTO collection_mail_queue(job,validity,message_uid) VALUES(?,?,?)",
                        [(job, box.validity, n) for n in new],
                    )
                queue = db.execute(
                    "SELECT message_uid FROM collection_mail_queue WHERE job=? ORDER BY message_uid",
                    (job,),
                ).fetchall()
            for (n,) in queue:
                try:
                    imported = collect(store, user, job, spec, box, n)
                except provider.MailError as exc:
                    if str(exc) != "mail_message":
                        raise
                    error = "메일 원문 조회에 실패했습니다. 미확인 건을 다시 확인합니다."
                    continue
                except Exception as exc:
                    log.warning("Collection attachment deferred (%s)", type(exc).__name__)
                    error = "HWPX 첨부를 읽지 못했습니다. 미확인 건을 다시 확인합니다."
                    continue
                with store.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    require(
                        db.execute(
                            "UPDATE collection_mail SET ignored=ignored+?,expires=? WHERE job=? AND lease=?",
                            (int(not imported), now() + 90, job, lease),
                        ).rowcount,
                        409,
                    )
                    db.execute(
                        "DELETE FROM collection_mail_queue WHERE job=? AND validity=? AND message_uid=?",
                        (job, box.validity, n),
                    )
    except Exception as exc:
        log.warning("Collection inbox deferred (%s)", type(exc).__name__)
        error = "메일 연결 또는 첨부 조회가 중단됐습니다. 마지막 확인 이후의 새 메일과 미확인 건을 다시 조회합니다."
    finally:
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """UPDATE collection_mail SET checked=?,error=?,success=coalesce(?,success),
                   lease=NULL,expires=NULL WHERE job=? AND lease=?""",
                (now(), error, None if error else now(), job, lease),
            )


class Worker:
    """Run off the request loop, including while every dashboard is closed."""

    interval = 60

    def __init__(self, store):
        self.store = store
        self.task = None
        self.running = {}

    async def check(self, user, job):
        if job not in self.running:
            task = asyncio.create_task(asyncio.to_thread(scan, self.store, user, job))
            self.running[job] = task
            task.add_done_callback(lambda _: self.running.pop(job, None))
        await asyncio.shield(self.running[job])

    def due(self):
        with self.store.db() as db:
            return db.execute(
                """SELECT c.manager,m.job FROM collection_mail m JOIN hwpx_collections c ON c.id=m.job
                   WHERE NOT EXISTS(SELECT 1 FROM collection_closures z WHERE z.job=m.job) AND m.started IS NOT NULL AND (m.checked IS NULL OR m.checked<=?)
                   AND (m.lease IS NULL OR m.expires<=?)""",
                (now() - int(self.interval), now()),
            ).fetchall()

    async def poll(self):
        while True:
            try:
                for user, job in await asyncio.to_thread(self.due):
                    await self.check(user, job)
            except Exception as exc:
                log.warning("Collection mail retry delayed (%s)", type(exc).__name__)
            await asyncio.sleep(min(self.interval, 5))

    def start(self):
        if self.task is None:
            self.task = asyncio.create_task(self.poll())

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        await asyncio.gather(*self.running.values(), return_exceptions=True)

    @asynccontextmanager
    async def attached(self):
        self.start()
        try:
            yield
        finally:
            await self.stop()


def install(app, routes, user_auth):
    from . import works_actions
    works_actions.install(app, routes, user_auth)
    from .collection import managed, dashboard
    from .collection_draft import continue_writing

    store = app.state.store
    worker = app.state.collection_mail = Worker(store)

    async def board(user, job):
        return await dashboard(store, getattr(app.state, "team_link", None), user, job)

    def status(user, login="") -> dict:
        try:
            imap = bool(provider.configured(user))
        except provider.MailError:
            imap = True
        works = works_auth.status(store, user, app.state.onedit.config.host, login)
        return dict(enabled=imap or works["connected"], imap=imap, works=works)

    @routes.get("/teams/collections/mail")
    def available(user: Annotated[str, user_auth], request: Request):
        return status(user, request.scope["galpi.session"])

    @routes.post("/teams/collections/mail/works/connect")
    def authorize(user: Annotated[str, user_auth], request: Request, send: bool = False, contacts: bool = False, directory: bool = False, consent: bool = False):
        try:
            return works_auth.begin(
                store,
                user,
                request.scope["galpi.session"],
                app.state.onedit.config.host, send=send, contacts=contacts, directory=directory, consent=consent,
            )
        except works_auth.Interrupted:
            raise HTTPException(503, "mail_unavailable") from None

    @routes.post("/teams/collections/mail/works/disconnect")
    def disconnect(user: Annotated[str, user_auth]):
        try:
            revoked = works_auth.disconnect(store, user, app.state.onedit.config.host)
        except works_auth.Interrupted:
            raise HTTPException(503, "mail_unavailable") from None
        result = status(user)
        result["works"]["revokeFailed"] = not revoked
        return result

    @routes.get("/teams/collections/mail/sent")
    def requests(
        user: Annotated[str, user_auth],
        provider: Literal["works", "imap"] | None = None,
        q: str = "",
    ):
        if provider == "works" or (not provider and status(user)["works"]["connected"]):
            return works_sync.sent(store, user, query=q)
        return sent(user)

    @routes.get("/teams/collections/mail/sent/{ref}")
    def suggest(user: Annotated[str, user_auth], ref: str):
        if ref.startswith("nw-"):
            return works_sync.sent(store, user, ref=ref)
        msg, _ = sent(user, ref)
        return dict(
            **summary(ref, msg),
            deadline=messages.suggestions(msg),
            recipients=messages.recipients(msg),
            files=[dict(id=str(i), name=name) for i, (name, _) in enumerate(messages.parts(msg))],
        )

    @routes.post("/teams/collections/{job}/mail")
    async def connect(user: Annotated[str, user_auth], job: str, link: Link):
        with store.db() as db:
            task = managed(db, user, job)
            source = db.execute("SELECT hash FROM sources WHERE id=?", (task["template"],)).fetchone()
        spec, _, _ = await asyncio.to_thread(select, store, user, link)
        data = await asyncio.to_thread(original, store, source)
        spec["shape"] = await asyncio.to_thread(messages.shape, data)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            managed(db, user, job)
            closing.ensure_open(db,job)
            receipts.connect(db, job, spec)
        return await board(user, job)

    @routes.post("/teams/collections/{job}/check")
    async def check(user: Annotated[str, user_auth], job: str):
        with store.db() as db:
            managed(db, user, job)
        await worker.check(user, job)
        return await board(user, job)

    @routes.post("/teams/collections/{job}/decide")
    async def decide(user: Annotated[str, user_auth], job: str, change: Decision):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            managed(db, user, job)
            closing.ensure_open(db,job)
            receipts.choose(db, job, change)
        return await board(user, job)

    @routes.post("/teams/collections/{job}/{target}/draft")
    async def draft(
        user: Annotated[str, user_auth],
        job: str,
        target: str,
        change: Draft,
        request: Request,
    ):
        await continue_writing(app, user, job, target, change, request.scope["galpi.session"])
        return await board(user, job)

    @routes.get("/teams/collections/{job}/files/{source}/download")
    def download(user: Annotated[str, user_auth], job: str, source: str):
        with store.file_db() as db:
            db.execute("BEGIN")
            managed(db, user, job)
            row = db.execute(
                """SELECT s.hash,s.name FROM sources s WHERE s.owner=? AND s.id=? AND
                   (EXISTS(SELECT 1 FROM collection_mail_items m WHERE m.job=? AND m.source=s.id)
                   OR EXISTS(SELECT 1 FROM collection_reports r WHERE r.job=? AND r.source=s.id)
                   OR EXISTS(SELECT 1 FROM collection_results b WHERE b.job=? AND b.source=s.id)
                   OR EXISTS(SELECT 1 FROM hwpx_submissions h JOIN hwpx_targets t ON t.id=h.target
                             WHERE t.collection=? AND h.source=s.id AND h.channel IN ('form','weekly'))
                   OR EXISTS(SELECT 1 FROM team_versions v JOIN hwpx_targets t ON t.doc=v.doc
                             WHERE t.collection=? AND v.source=s.id))""",
                ("@account-" + user, source, job, job, job, job, job),
            ).fetchone()
            require(row)
        return Response(
            original(store, row),
            media_type="application/octet-stream",
            headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"], safe="")},
        )
