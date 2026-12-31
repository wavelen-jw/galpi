"""Manager-confirmed WORKS mail. Never persist guest links or replay uncertain POSTs."""
import asyncio
import json
import re
from typing import Annotated, Literal, NotRequired, TypedDict

from fastapi import HTTPException
from pydantic import BaseModel

from . import collection, collection_messages, works_auth as auth
from .backend.store import digest, dump, now
from .collection_messages import reference, unmarked
from .collection_works import WorksError
from .works_government import resolve
from .team_access import original, require

ADDRESS = re.compile(r"[\w.+%-]+@[\w.-]+", re.UNICODE)


class Batch(BaseModel):
    generation: str
    mode: Literal["request", "remind", "bot"]
    keys: list[str]
    note: str = ""


def addresses(db, job, names):
    book = collection.contacts(db, job)
    mail = db.execute("SELECT spec FROM collection_mail WHERE job=?", (job,)).fetchone()
    if mail:
        for email, target in json.loads(mail["spec"]).get("addresses", {}).items():
            if target in names:
                book.setdefault(names[target], []).append(email)
    return {name: list(dict.fromkeys(a.strip().casefold() for a in emails)) for name, emails in book.items()}


def identifier(*parts):
    return digest(dump(parts).encode())


class DispatchRecord(TypedDict):
    provider: str
    environment: str
    identity: str
    generation: str
    message: str
    title: str
    time: int
    shape: str
    dispatch: str
    addresses: dict[str, str]
    names: dict[str, str]
    proofs: NotRequired[dict[str, str]]


def track(db, job, session, row, template_shape):
    """Register only provider-accepted addresses in the same transaction as their receipt."""
    spec: DispatchRecord
    existing = db.execute("SELECT spec FROM collection_mail WHERE job=?", (job,)).fetchone()
    if existing:
        spec = json.loads(existing[0])
        if not spec.get("dispatch"):
            return  # Preserve an explicitly chosen sent request and its identity proof.
    else:
        task = db.execute("SELECT title FROM hwpx_collections WHERE id=?", (job,)).fetchone()
        spec = DispatchRecord(provider="works", environment=session.config.namespace,
                    identity=identifier(session.key, job), generation=session.generation,
                    message="", title=task["title"], time=row["started"], shape=template_shape,
                    dispatch=reference(job), addresses={}, names={r[0]:r[1] for r in db.execute(
                        "SELECT name,id FROM hwpx_targets WHERE collection=?", (job,))})
    spec["addresses"][row["email"]] = row["target"]
    spec.setdefault("proofs", {})[row["email"]] = digest(row["link"].encode())
    if existing:
        db.execute("UPDATE collection_mail SET spec=?,checked=NULL WHERE job=?", (dump(spec),job))
    else:
        db.execute("INSERT INTO collection_mail(job,spec,started) VALUES(?,?,?)", (job,dump(spec),now()))


class DispatchPlan(TypedDict):
    subject: str
    deadline: str
    rows: list[dict]


def preview(store, user, job, host, mode) -> DispatchPlan:
    with store.db() as db:
        db.execute("BEGIN")
        item = collection.managed(db, user, job)
        collection.closing.ensure_open(db,job)
        deadline = collection.collection_weekly.due_label(db, job, item["deadline"])
        rows = db.execute(collection.TARGETS, (user, job)).fetchall()
        book = addresses(db, job, {r["id"]: r["name"] for r in rows})
        if mode=="bot":
            from . import works_features as api
            try:
                profile=resolve(store,user,host,db)
                require("remind" in getattr(profile,"features",()),403)
            except WorksError:
                raise HTTPException(403) from None
        submitted = {r[0] for r in db.execute(
            """SELECT DISTINCT t.id FROM hwpx_targets t JOIN hwpx_submissions h ON t.id=h.target
               WHERE t.collection=?""", (job,))}
        log = {r["destination"]: r for r in db.execute(
            "SELECT * FROM collection_dispatch WHERE job=? AND kind=?", (job, mode))}
    owners = {}
    for name, emails in book.items():
        for email in emails:
            owners.setdefault(email, set()).add(name)
    result = []
    for row in rows:
        name, target = row["name"], row["id"]
        token = collection.active_token(row)
        for email in book.get(name) or [""]:
            destination = identifier(job, target, email, token)
            last = log.get(destination)
            status = last["state"] if last else ""
            reason = ""
            if target in submitted or row["applied"]:
                reason = "제출 이력 있음"
            elif mode in ("remind","bot") and (row["dirty"] or row["head"] != row["series"]):
                reason = "작성 중"
            elif not token:
                reason = "링크 확인 필요"
            elif not email:
                reason = "주소 없음"
            elif not ADDRESS.fullmatch(email):
                reason = "주소 확인 필요"
            elif len(owners[email]) > 1:
                reason = "여러 기관에 같은 주소"
            elif mode=="bot" and not api.permitted_email(profile,email):
                reason = "봇 허용 도메인 아님"
            elif status in ("pending", "unknown"):
                reason = "접수 여부 확인 필요"
            elif status == "accepted" and mode == "request":
                reason = "이미 접수"
            key = identifier(destination, mode, last["attempt"] if last else "")
            result.append(dict(target=target, name=name, email=email, reason=reason,
                               status=status, time=last["stamp"] if last else None,
                               key=key, destination=destination,
                               link=host+"/#join="+row["doc"]+"."+token if token else ""))
    label = "제출 재안내" if mode in ("remind","bot") else "자료 제출 요청"
    return DispatchPlan(subject=f"[{label}] {unmarked(item['title'])} [{reference(job)}]", deadline=deadline, rows=result)


def claim(db, user, job, row, mode, session, *, retry, room):
    db.execute("BEGIN IMMEDIATE")
    collection.managed(db, user, job)
    collection.closing.ensure_open(db,job)
    session.check(db)
    current = db.execute(collection.TARGET_QUERY + " AND t.id=?",
                         (user, job, row["target"])).fetchone()
    if not current or current["applied"] or db.execute(
        "SELECT 1 FROM hwpx_submissions WHERE target=? LIMIT 1", (row["target"],)
    ).fetchone():
        return False
    if row["email"].casefold() not in addresses(db,job,{current["id"]:current["name"]}).get(current["name"],[]):
        return False
    token = collection.active_token(current)
    if not token or identifier(job, row["target"], row["email"], token) != row["destination"]:
        return False
    if mode in ("remind","bot") and (current["dirty"] or current["head"] != current["series"] or current["room"] != room):
        return False
    last = db.execute("SELECT * FROM collection_dispatch WHERE destination=? AND kind=?",
                      (row["destination"], mode)).fetchone()
    if retry:
        # The rejected call owns the original pending receipt. Do not issue a new attempt.
        return bool(last and last["attempt"] == row["key"] and last["state"] == "pending")
    if row["key"] != identifier(row["destination"], mode, last["attempt"] if last else ""):
        return False
    if last:
        db.execute("DELETE FROM collection_dispatch WHERE attempt=?", (last["attempt"],))
    db.execute("""INSERT INTO collection_dispatch(job,destination,kind,attempt,state,stamp)
                  VALUES(?,?,?,?,'pending',?)""", (job,row["destination"],mode,row["key"],now()))
    return True


async def deliver(session, user, job, row, mode, message, template_shape, panel):
    row["started"] = now()
    token = None
    claimed = False
    state = "unknown"
    for retry in (False, True):
        try:
            # A token rotation can wait on another worker. Recheck the room and
            # the submission after every rotation, before sending any mail.
            if mode=="bot":
                from . import works_features as api, works_actions
                token=await asyncio.to_thread(api.token,session.config,"remind")
                url,payload=works_actions.bot(session.config,dict(type="link",contentText=message["body"],
                    linkText="제출 화면 열기",link=row["link"]),row["email"])
            else:
                token = await asyncio.to_thread(session.access, rejected=token)
            room = None
            if mode in ("remind","bot"):
                with session.store.db() as db:
                    current = db.execute(collection.TARGET_QUERY + " AND t.id=?",
                                         (user, job, row["target"])).fetchone()
                if not current or (await collection.changed(panel, current, None))[0] is not False:
                    state = "skipped"
                    break
                room = current["room"]
            with session.store.db() as db:
                if not claim(db, user, job, row, mode, session, retry=retry, room=room):
                    state = "skipped"
                    break
            claimed = True
        except WorksError:
            state = "paused"
            break
        except HTTPException:
            if not claimed:
                raise
            state = "skipped"
            break
        try:
            if mode=="bot":
                await asyncio.to_thread(auth.request, session.config, url, token=token,
                                        payload=payload,statuses=(200,201,202,204))
            else:
                await asyncio.to_thread(auth.request, session.config, session.config.mail_url,
                                        token=token, mail=message)
            state = "accepted"
        except auth.Rejected:
            if not retry and mode!="bot":
                continue
            state = "paused"
        except auth.Limited as exc:
            session.pause(exc.seconds)
            state = "paused"
        except auth.Interrupted:
            # Timeout or 5xx may follow acceptance. Never retry a non-idempotent send.
            state = "unknown"
        except WorksError:
            state = "failed"
        break
    if claimed:
        with session.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if state == "accepted" and mode!="bot":
                track(db,job,session,row,template_shape)
            db.execute("UPDATE collection_dispatch SET state=?,stamp=? WHERE attempt=? AND state='pending'",
                       (state,now(),row["key"]))
    return state


def install(app, routes, user_auth):
    store = app.state.store

    @routes.get("/teams/collections/{job}/dispatch")
    def plan(job: str, mode: Literal["request", "remind", "bot"], user: Annotated[str, user_auth]):
        return preview(store, user, job, app.state.onedit.config.host, mode)

    @routes.post("/teams/collections/{job}/dispatch")
    async def send(job: str, change: Batch, user: Annotated[str, user_auth]):
        host = app.state.onedit.config.host
        plan = await asyncio.to_thread(preview, store, user, job, host, change.mode)
        require(change.keys and "#join=" not in change.note and "\0" not in change.note, 422)
        try:
            session = auth.Session(store, user)
            require(session.generation == change.generation and session.config == resolve(store, user, host), 409)
            with store.db() as db:
                grant = session.check(db)
            if change.mode=="bot":
                require("remind" in getattr(session.config,"features",()) and len(change.note)<=800,403)
            else:
                require(getattr(session.config,"dispatch_allowed",True),403)
                require("mail" in auth.scopes(session.config.unseal(user, grant["sealed"]).get("scope", "mail.read")), 403)
        except WorksError:
            raise HTTPException(403) from None
        with store.db() as db:
            template = collection.template(db,user,job)
            linked = db.execute("SELECT spec FROM collection_mail WHERE job=?", (job,)).fetchone()
        if linked and change.mode!="bot":
            spec = json.loads(linked[0])
            if spec.get("provider") == "works":
                from . import works_sync
                from .collection_works import Works
                try:
                    await asyncio.to_thread(works_sync.verify_request,session,spec,Works(session.get,session.bigfile))
                except WorksError:
                    raise HTTPException(409, "mail_account") from None
        shape = None
        if change.mode!="bot":
            data = await asyncio.to_thread(original, store, template)
            shape = await asyncio.to_thread(collection_messages.shape, data)
        results = dict.fromkeys(change.keys, "skipped")
        for row in plan["rows"]:
            key = row["key"]
            if key not in results or row["reason"]:
                continue
            body = (row["name"]+" 담당자님께\n\n"+change.note.strip()+"\n\n제출 기한 "+plan["deadline"]+
                    "\n기관 전용 작성 링크\n"+row["link"]+"\n\n작성 후 ‘제출하기’를 눌러 주세요. 링크는 해당 기관 안에서만 공유해 주세요.")
            if change.mode=="bot":
                body=plan["subject"]+"\n"+row["name"]+" 담당자님께\n"+change.note.strip()+"\n제출 기한 "+plan["deadline"]
            message = dict(to=row["email"],subject=plan["subject"],body=body,contentType="text",isSaveSentMail=True)
            results[key] = await asyncio.shield(deliver(
                session, user, job, row, change.mode, message, shape, getattr(app.state, "team_link", None)))
            if results[key] == "paused":
                break
        return results
