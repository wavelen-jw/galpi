"""Connect structured Mail API messages to the existing HWPX receipt ledger."""

import re

from fastapi import HTTPException

from . import collection_messages as messages, collection_receipts as receipts
from .backend.store import digest, dump, now
from .collection_works import Works, WorksError
from .team_access import require
from .works_auth import Interrupted, Session

MISMATCH = "연결한 계정이나 환경이 다릅니다. 요청을 보낸 네이버웍스 계정으로 다시 연결하세요."


def selection(session, number):
    # A selection made in another workspace, deployment or authorization cannot be reused.
    return "nw-" + number + "-" + digest(dump([session.key, session.generation, number]).encode())


def identity(session, message):
    # mail.read does not grant a profile identifier. Re-prove access to the same sent
    # request on every scan before even reading the inbox, including after reauthorization.
    return digest(
        dump(
            [
                session.key,
                message["id"],
                message["sender"],
                message["time"],
                message["title"],
                message["body_hash"],
                sorted(r["email"] for r in message["recipients"]),
                sorted((f["id"], f["name"]) for f in message["files"]),
            ]
        ).encode()
    )


def sent(store, user, query="", ref="", link=None, attachment=""):
    try:
        session = Session(store, user)
        api = Works(session.get, session.bigfile)
        if not ref:
            return [dict(m, id=selection(session, m["id"])) for m in api.sent(query)]
        number = ref.split("-")[1]
        require(selection(session, number) == ref, 409)
        msg = api.detail(number)
        if link is None:
            return dict(
                id=ref,
                **{k: msg[k] for k in ("title", "time", "recipients", "files", "deadline")},
            )
        known = {r["email"] for r in msg["recipients"]}
        addresses = {r.email.casefold(): messages.clean(r.name) for r in link.recipients}
        require(addresses.keys() <= known and len(addresses) == len(link.recipients), 422)
        spec = dict(
            provider="works",
            environment=session.config.namespace,
            message=number,
            title=msg["title"],
            time=msg["time"],
            identity=identity(session, msg),
            addresses=addresses,
        )
        if not attachment:
            return spec, None, None
        for file in msg["files"]:
            if file["id"] == attachment:
                return spec, file["name"], api.attachment(number, file)
        raise HTTPException(422, "collection_template")
    except WorksError:
        raise HTTPException(503, "mail_unavailable") from None


def renew(db, job, lease):
    require(
        db.execute(
            "UPDATE collection_mail SET expires=? WHERE job=? AND lease=?",
            (now() + 90, job, lease),
        ).rowcount,
        409,
    )


def verify_request(session, spec, api):
    if spec["environment"] != session.config.namespace:
        raise Interrupted(MISMATCH)
    if spec.get("dispatch"):
        if spec["generation"] != session.generation:
            # Before accessing the inbox after OAuth, prove the account owns a sent
            # copy with this unique reference, matching time and a known recipient.
            for message in api.sent():
                if "[" + spec["dispatch"] + "]" not in message["title"] or message["time"] < spec["time"]:
                    continue
                copy = api.detail(message["id"])
                if ("[" + spec["dispatch"] + "]" in copy["title"] and
                        any(spec["proofs"].get(r["email"]) in copy["link_hashes"]
                            for r in copy["recipients"])):
                    break
            else:
                raise Interrupted(MISMATCH)
        return None
    try:
        request = api.detail(spec["message"])
    except Interrupted:
        raise
    except WorksError:
        raise Interrupted("보낸 요청 메일을 확인할 수 없습니다. 원본이 있는 계정으로 다시 연결하세요.") from None
    if identity(session, request) != spec["identity"]:
        raise Interrupted(MISMATCH)
    return request


def enqueue(store, session, job, lease, spec, api):
    request = verify_request(session,spec,api)
    threads = set(request["threads"]) if request else set()
    # REST cursors are opaque and may shift as new mail arrives. Replay the attachment
    # listing from the first page, with durable, job-local per-mail checkpoints.
    for page in api.inbox(spec["message"]):
        rows = [
            (job, m["id"], m["title"], m["time"], int(m["id"] in threads))
            for m in page
            if (not m["time"] or m["time"] >= spec["time"])
            and (m["sender"] in spec["addresses"] or m["id"] in threads)
        ]
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            session.check(db)
            renew(db, job, lease)
            if rows:
                db.executemany(
                    """INSERT OR IGNORE INTO collection_works_queue
                    (job,mail_id,subject,stamp,threaded) VALUES(?,?,?,?,?)""",
                    rows,
                )

    return request


def request_copy(api, request, message, file, data):
    # A self-addressed request can have a second mailId in the inbox. Do not
    # discard a real reply from the same address, even in the same second.
    if any(request[k] != message[k] for k in ("sender", "time", "title")):
        return False
    return any(
        part["name"] == file["name"] and api.attachment(request["id"], part) == data
        for part in request["files"]
    )


def collect(store, session, user, job, lease, spec, api, request, row):
    number = row["mail_id"]
    msg = api.detail(number, sent=False)
    markers = re.findall(r"\[(취합-[0-9a-f]{16})\]", msg["title"])
    if markers and spec.get("dispatch") and set(markers) != {spec["dispatch"]}:
        return False
    linked = bool(spec.get("dispatch") and spec["dispatch"] in markers)
    header = api.header(msg, spec, linked or bool(row["threaded"]))
    if header and spec.get("dispatch") and not linked and not header["reason"]:
        header["reason"] = "요청 번호가 없는 회신입니다. 이번 취합 자료인지 확인하세요."
    if not header or not msg["files"]:
        return False
    failure = None
    imported = False
    for file in msg["files"]:
        origin = digest(dump(["works", spec["identity"], number, file["id"]]).encode())
        with store.db() as db:
            if db.execute(
                "SELECT 1 FROM collection_mail_items WHERE job=? AND origin=?",
                (job, origin),
            ).fetchone():
                imported = True
                continue
        try:
            if file.get("expired"):
                raise WorksError("기한부 HWPX 첨부가 만료됐습니다. 다시 보내 달라고 요청하세요.")
            data = api.attachment(number, file)
            if request and request_copy(api, request, msg, file, data):
                continue
            item = messages.evidence(header, spec, file["name"], data, len(msg["files"]))

            def current(db):
                session.check(db)
                renew(db, job, lease)

            receipts.receive(store, user, job, item, file["name"], data, origin, guard=current)
            imported = True
        except Interrupted:
            raise
        except WorksError as exc:
            failure = exc
    if failure:
        raise failure
    return imported


def reconcile(store, user, job, spec, lease):
    try:
        session = Session(store, user)
        api = Works(session.get, session.bigfile)
        request = enqueue(store, session, job, lease, spec, api)
        with store.db() as db:
            queue = db.execute(
                """SELECT * FROM collection_works_queue WHERE job=? AND done=0
                ORDER BY stamp,rowid""",
                (job,),
            ).fetchall()
        error = ""
        for row in queue:
            try:
                imported = collect(store, session, user, job, lease, spec, api, request, row)
            except Interrupted:
                raise
            except WorksError as exc:
                error = str(exc)
                continue
            except (ValueError, HTTPException):
                error = "HWPX 첨부를 저장하지 못했습니다. 미확인 건을 다시 확인합니다."
                continue
            with store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                session.check(db)
                renew(db, job, lease)
                db.execute(
                    "UPDATE collection_works_queue SET done=1 WHERE job=? AND mail_id=?",
                    (job, row["mail_id"]),
                )
                if not imported:
                    db.execute(
                        "UPDATE collection_mail SET ignored=ignored+1 WHERE job=?",
                        (job,),
                    )
        return error
    except WorksError as exc:
        return str(exc)
