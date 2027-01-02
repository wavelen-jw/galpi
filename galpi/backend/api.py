from . import runs
from .first_send import Opening
from .chat_capacity import ChatCapacity
from .postgres import StorageUnavailable
from .chat_timing import ChatTiming, active_timing
from .compaction import context_settings
from .download import attachment_response
from .embeddings import EmbeddingError
import asyncio
import json
import os
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import Annotated, Any
from fastapi import FastAPI, Depends, Header, HTTPException, Request, Query
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from .request_models import ArchiveCode, DirectSend, Fork, Memory, Send, Toggle
from .turn_admission import admit_sources, check_request
from .store import DEFAULT_DATA_DIR, match_excerpt, visible_answer, search_text, Store, uid, dump, digest, now, studio_turn
from .materials import DEFAULT_UPLOAD_LIMIT, ingest, excerpt, passage_row
from .objects import collect_file, intact, valid_key
from .extraction import ExtractionBusy, MAX_UPLOAD
from .runtime import Luna, generate
from .preview import ARCHIVE_AGE, ARCHIVE_COOKIE, COOKIE, Preview


def conversation_title(text):
    import re
    title = text.strip()
    if len(title)>50:
        number = re.search(r"\d[\d,./-]*$", title[:50])
        if number and title[50] in "0123456789,./-원억만조%":
            end = re.match(r"[\d,./-원억만조%]+", title[50:])
            if end and end.end()<=20:
                return title[:50+end.end()] + ("…" if 50+end.end() < len(title) else "")
            if number.start():
                return title[:number.start()].rstrip() + "…"
        boundary = title.rfind(" ", 32, 51)
        return title[:boundary if boundary >= 0 else 50].rstrip() + "…"
    return title


def create_app(root=None, provider=None, *, direct_chat=False):
    preview_file = os.getenv("CHATNEXT_PREVIEW_EXAMPLES")
    direct_chat = direct_chat and not preview_file
    capacity = ChatCapacity.configured() if direct_chat else None
    upload_limit = MAX_UPLOAD if direct_chat else DEFAULT_UPLOAD_LIMIT
    if preview_file and not (root or os.getenv("CHATNEXT_DATA")):
        raise ValueError("preview_requires_separate_data_directory")
    store = Store(root or os.getenv("CHATNEXT_DATA", DEFAULT_DATA_DIR))
    preview = Preview(store, preview_file) if preview_file else None
    if provider is None and os.getenv("CHATNEXT_LOCAL_URL"):
        from .local import Local

        provider = Local(
            os.environ["CHATNEXT_LOCAL_URL"], os.environ["CHATNEXT_LOCAL_MODEL"]
        )
    provider = provider or Luna()
    store.bind_destination(provider.key.rsplit("/", 1)[0])
    active = {}

    def stop_active(rid):
        entry = active.get(rid)
        if not entry:
            return
        job = entry[1]
        loop = job.get_loop()
        if loop is asyncio.get_running_loop():
            job.cancel()
        else:
            # Wake the owning loop even while the upstream stream is idle.
            # A worker that has already exited is covered by its persisted lease.
            try:
                loop.call_soon_threadsafe(job.cancel)
            except RuntimeError:
                if not loop.is_closed():
                    raise

    worker = uid("web")

    @asynccontextmanager
    async def lifespan(app):
        nonlocal worker
        worker = uid("stream-" if direct_chat else "web")
        days = int(getattr(app.state, "retention_days", os.getenv("CHATNEXT_RETENTION_DAYS", "90")))
        if days < 1:
            raise ValueError("positive_retention_required")
        node = getattr(app.state, "node", None)

        async def expire():
            while True:
                await asyncio.sleep(3600)
                try:
                    await asyncio.to_thread(store.prune, days, transient=bool(preview))
                except (ConnectionError, TimeoutError):
                    continue

        @asynccontextmanager
        async def maintenance():
            await asyncio.to_thread(store.prune, days, transient=bool(preview))
            task = asyncio.create_task(expire())
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        # A hosted site elects a single scheduler for both stores. Standalone
        # API clients and replay fixtures still run maintenance locally.
        app.state.maintenance = maintenance

        async def monitor():
            watch = runs.PeerWatch() if direct_chat else None
            while True:
                await asyncio.sleep(2)
                try:
                    cancelled = await asyncio.to_thread(runs.heartbeat, store, worker, tuple(active), watch)
                except (ConnectionError, TimeoutError):
                    if watch is not None:
                        watch.stalled(())
                    continue
                for rid in cancelled:
                    if rid in active:
                        stop_active(rid)

        runs.heartbeat(store, worker)
        async def drain():
            # A disconnected browser can leave an accepted generation running.
            pending = [job for _, job in active.values()]
            if pending and node and node.grace:
                await asyncio.wait(pending, timeout=node.grace)

        app.state.drain_generations = drain
        async with maintenance() if node is None else nullcontext():
            watcher = asyncio.create_task(monitor())
            meter = getattr(store, "model_usage", None)
            tasks: list[asyncio.Task[object]] = [watcher]
            if meter is not None:
                tasks.append(asyncio.create_task(meter.recover()))
            if hasattr(app.state, "work") and (node is None or node.worker):
                from . import scan_jobs
                tasks.append(asyncio.create_task(scan_jobs.run(store, limits=node.documents if node else None)))
            try:
                yield
            finally:
                tasks.extend(job for _, job in active.values())
                for job in tasks:
                    job.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="Chat Next", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None if preview else "/openapi.json")
    app.state.store = store
    # A storage partition has one default destination. Only the authenticated
    # website can opt into a different, allow-listed provider for a single send.
    app.state.provider_for_owner = lambda owner: provider

    def owner_for(token):
        if token:
            with store.db() as db:
                r = db.execute(
                    "select id from users where token=?",
                    (digest(token.encode()),),
                ).fetchone()
                if r:
                    return r[0]

    def identity(request: Request, authorization: Annotated[str | None, Header()] = None):
        token = request.cookies.get(COOKIE) if preview else (
            authorization[7:] if authorization and authorization.startswith("Bearer ") else None
        )
        owner = owner_for(token)
        if owner:
            return owner
        raise HTTPException(401, "login_required")

    authenticated = Depends(identity)
    app.state.identity = identity

    @app.get("/api/demo")
    def demo():
        result = {"enabled": bool(preview), "examples": preview.examples if preview else []}
        if preview and preview.archive:
            result["archive"] = True
        return result

    if preview:
        app.middleware("http")(preview.boundary)

        @app.post("/api/demo/session")
        def guest(request: Request, response: Response):
            if owner_for(request.cookies.get(COOKIE)):
                return {"ok": True}
            with store.db() as db:
                preview.start_session(db)
            token = store.identity("테스트 웹")
            response.set_cookie(COOKIE, token, max_age=172800, secure=True,
                                httponly=True, samesite="strict")
            return {"ok": True}

        if preview.archive:
            archive = preview.archive

            @app.post("/api/demo/archive/unlock")
            def unlock(p: ArchiveCode, request: Request, response: Response):
                response.set_cookie(
                    ARCHIVE_COOKIE, archive.unlock(p.code.strip(), store.db,
                                                   request.client.host if request.client else "local"),
                    max_age=ARCHIVE_AGE,
                    secure=True, httponly=True, samesite="strict",
                )
                return {"ok": True}

            @app.get("/api/demo/archive")
            def read_archive(request: Request):
                archive.check(request.cookies.get(ARCHIVE_COOKIE, ""))
                return archive.read()

            @app.get("/api/demo/archive/files/{file_id}")
            def download_archive_attachment(file_id: str, request: Request):
                archive.check(request.cookies.get(ARCHIVE_COOKIE, ""))
                path, name = archive.attachment(file_id)
                return FileResponse(path, media_type="application/octet-stream", filename=name)

            @app.post("/api/demo/archive/lock")
            def lock(response: Response):
                response.delete_cookie(ARCHIVE_COOKIE, secure=True, httponly=True, samesite="strict")
                return {"ok": True}

    owned_rows = {
        # An author can reopen a saved run by id, including in Onedit.
        # Only normal chats can be sent to, branched or moved to chat trash.
        "chat_detail": """SELECT id,owner,title,head,updated,
                    EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||c.head) AS studio
                    FROM active_chats c WHERE id=? AND owner=?""",
        "chats": """SELECT id,owner,title,head,updated FROM active_chats c WHERE id=? AND owner=?
                    AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||c.head)""",
        "turns": "select * from turns where id=? and owner=? and status<>'trashed'",
        "sources": "select * from sources where id=? and owner=?",
        "memories": "select * from active_memories where id=? and owner=?",
    }

    def one(db, table, id, owner):
        r = db.execute(owned_rows[table], (id, owner)).fetchone()
        if not r:
            raise HTTPException(404, "not_found")
        return r

    def invalidate(db, owner):
        store.invalidate(db, owner)
        for u, t in list(active.values()):
            if u == owner:
                t.cancel()

    def revoke_file(db, owner, source):
        if getattr(owner, "destinations", None) and hasattr(app.state, "work"):
            from ..file_access import revoke
            for rid in revoke(db, owner, source):
                if rid in active and active[rid][0] == owner:
                    stop_active(rid)
        else:
            invalidate(db, owner)

    def model_profile(o):
        provider = app.state.provider_for_owner(o)
        context: dict[str, Any] = context_settings(provider)
        if direct_chat:
            context.update(summary=True, summary_mode="extractive")
        return {"provider": provider.key, "context": context}

    def account_profile(o):
        with store.db() as db:
            row = db.execute("select org,personalize from users where id=?", (o,)).fetchone()
            if not row:
                raise HTTPException(401, "login_required")
            result = dict(row)
            if direct_chat:
                result.update(direct_chat=True, upload_bytes=upload_limit)
            if hasattr(app.state, "onedit") and not preview:
                result["onedit"] = True
            if hasattr(app.state, "work"):
                result["workspaces"] = app.state.work.catalog(db, o)
                result.update(app.state.work.accounts.options(db, o))
                if result.get("commonModels") and o.startswith("@account-"):
                    from ..experience import enabled
                    result["experience"] = enabled(db, o.removeprefix("@account-"))
            return result

    @app.get("/api/me")
    def me(o: Annotated[str, authenticated]):
        return model_profile(o) | account_profile(o)

    app.state.model_profile = model_profile
    app.state.account_profile = account_profile

    @app.get("/api/embedding-index")
    def embedding_index(o: Annotated[str, authenticated]):
        from .embeddings import EmbeddingError, encoder
        from .reindex import index_status

        status = {}
        try:
            with store.db() as db:
                status = index_status(db, o)
            index = getattr(store, "history_index", None)
            if index and index.recover and status["dimension"]:
                if index.closed:
                    return status | {"mode": "error", "error": "embedding_worker_unavailable"}
                if index.cold_encoder:
                    return status | {"mode": "lexical", "warming": True}
            if not encoder():
                status["mode"] = "lexical"
            return status
        except EmbeddingError as exc:
            return status | {"mode": "error", "error": str(exc)}

    @app.get("/api/chats")
    def chats(o: Annotated[str, authenticated], q: str = ""):
        with store.db() as db:
            rows = db.execute(
                "select id,owner,title,head,updated, (select status from turns where id=c.head and owner=c.owner) as head_status "
                "from active_chats c where owner=? and (title<>'' or head is not null) "
                "and not exists(select 1 from settings where name='studio.turn.'||c.head) "
                "order by updated desc,rowid desc",
                (o,),
            )
            ordered = [dict(r) for r in rows]
            needle = search_text(q.strip())
            if not needle:
                return ordered
            titles = {r["id"]: dict(excerpt, kind="title") for r in ordered
                      if (excerpt := match_excerpt(visible_answer(r["title"]), needle) or match_excerpt(r["title"], needle))}
            heads = [r["head"] for r in ordered if r["id"] not in titles and r["head"]]
            matched = store.matching_heads(db, o, heads, needle)
            results = [r | {"match": titles.get(r["id"]) or matched.get(r["head"])}
                       for r in ordered if r["id"] in titles or r["head"] in matched]
            # Folder moves affect navigation only. Keep the historical scope
            # independent, even for pinned chats or chats without a turn.
            if results:
                folders = dict(db.execute(
                    """SELECT chat,section FROM chat_nav WHERE owner=? AND section<>'recent'
                       AND chat IN (SELECT value FROM json_each(?))""",
                    (o, dump([r["id"] for r in results])),
                ))
                for row in results:
                    row["project"] = folders.get(row["id"])
            # Use the same head as the result, even if a different branch is updated
            # while searching. Only fetch a short excerpt for title matches.
            ids = [r["head"] for r in results if r["head"]]
            if ids:
                details = {tid: (scope, " ".join(preview.split())) for tid, scope, preview in db.execute(
                    """SELECT t.id,t.workspace,substr(coalesce(nullif(t.answer,''),t.question,''),1,120)
                       FROM turns t WHERE t.owner=? AND t.id IN (SELECT value FROM json_each(?))
                       AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||t.id)""",
                    (o, dump(ids)),
                )}
                for row in results:
                    if row["head"] in details:
                        scope, excerpt = details[row["head"]]
                        row["scope"] = scope
                        if row["match"] and row["match"]["kind"] == "title":
                            row["preview"] = excerpt
            return results

    @app.post("/api/chats")
    def new(o: Annotated[str, authenticated], document: bool = False):
        # A document needs an owner-bound recovery key before the first AI turn.
        # Leave it unlisted until the user actually sends a message.
        if document and not (direct_chat and hasattr(app.state, "onedit")):
            raise HTTPException(404, "not_found")
        cid = uid("C")
        with store.db() as db:
            if preview:
                preview.use(db, f"chats:{o}", 32)
            db.execute(
                "insert into chats values(?,?,?,null,?)", (cid, o, "" if document else "새 대화", now())
            )
        return {"id": cid}

    @app.get("/api/chats/trash")
    def trash(o: Annotated[str, authenticated]):
        if not direct_chat:
            raise HTTPException(404,"not_found")
        with store.db() as db:
            return [dict(r) for r in db.execute("""SELECT c.id,c.title,c.head,c.updated,x.deleted,
                x.deleted+604800 AS expires FROM chats c JOIN chat_trash x ON x.chat=c.id
                WHERE c.owner=? AND x.deleted>? ORDER BY x.deleted DESC,c.rowid DESC""",(o,now()-604800))]

    @app.get("/api/chats/{cid}")
    def chat(cid: str, o: Annotated[str, authenticated], after: str | None = None,
             before: str | None = None, snapshot: str | None = None, at: str | None = None,
             limit: Annotated[int | None, Query(ge=1,le=100)] = None):
        with store.db() as db:
            db.execute("BEGIN")
            c = one(db, "chat_detail", cid, o)
            head = c["head"]
            if at is not None:
                if (limit != 1 or after or before or snapshot != head or
                        at not in store.reachable(db, o, [head])):
                    raise HTTPException(409, "refresh_chat")
                head = at
            if before:
                if not limit or after or snapshot != head or before not in store.reachable(db,o,[head]):
                    raise HTTPException(409,"refresh_chat")
                head = one(db,"turns",before,o)["parent"]
            # Only the direct successor of the known, completed branch is
            # incremental. A stale cursor gets the usual authoritative snapshot.
            child = None
            if after and c["head"]:
                child = db.execute(
                    """select t.* from turns t join turns p on p.id=t.parent and p.owner=t.owner
                       where t.owner=? and t.id=? and p.id=? and p.status='completed'
                       and t.status!='running'""", (o, c["head"], after)
                ).fetchone()
            turns = [dict(child)] if child else store.history(db, o, head, limit+1 if limit else None)
            has_older = bool(limit and len(turns)>limit)
            if limit is not None and has_older:
                turns = turns[-limit:]
            models = getattr(app.state, "turn_models", None)
            for t in turns:
                if models is not None:
                    t["model"] = models.model_id(t["provider"])
                t["refs"] = json.loads(t["refs"])
                t["attachments"] = json.loads(t["attachments"])
                t["receipts"] = json.loads(t["receipts"])
                # Only the authorised chat view can recover a first draft.
                # Never put it in provider replay, receipts, exports or search.
                if t["status"] in ("completed", "incomplete", "failed"):
                    expected = next((r.get("draftSha256") for r in t["receipts"]
                                     if r.get("operation") == "policy_format"), None)
                    if expected:
                        draft = db.execute("""SELECT i.body FROM items i
                            JOIN turns v ON v.id=i.turn JOIN users u ON u.id=v.owner
                            WHERE i.kind='initial_draft' AND v.id=? AND v.owner=? AND v.epoch=u.epoch
                            AND NOT EXISTS (SELECT 1 FROM withheld w WHERE w.turn=v.id AND w.owner=v.owner)
                            ORDER BY i.seq DESC LIMIT 1""", (t["id"], o)).fetchone()
                        if draft:
                            text = json.loads(draft[0])["text"]
                            if digest(text.encode()) == expected:
                                t["initialDraft"] = text
            result = dict(c) | {"turns": turns}
            if result.pop("studio"):
                result["studio"] = True
            if child:
                result["after"] = after
            elif limit:
                result["has_older"] = has_older
            if before:
                result["before"] = before
            return result

    @app.delete("/api/chats/{cid}")
    async def erase_chat(cid: str, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("begin immediate")
            chat = one(db, "chats", cid, o)
            if direct_chat:
                if chat["head"] and one(db,"turns",chat["head"],o)["status"]=="running":
                    raise HTTPException(409,"chat_running")
                store.trash_chat(db,o,chat)
                if getattr(o, "destinations", None) and chat["head"]:
                    runs.seen(db, o, chat["head"])
                if personal := getattr(app.state,"personal",None):
                    personal.changed(db,o)
                for u,t in list(active.values()):
                    if u==o:
                        t.cancel()
                return {"ok":True}
            removed = {r["id"] for r in store.history(db, o, chat["head"])}
            db.execute("delete from chats where id=?", (cid,))
            for r in db.execute("select head from chats where owner=?", (o,)):
                removed.difference_update(
                    t["id"] for t in store.history(db, o, r["head"])
                )
            invalidate(db, o)
            for tid in removed:
                db.execute("delete from items where turn=?", (tid,))
                db.execute("delete from turns where id=?", (tid,))
                db.execute("delete from memories where source=? and owner=?", (tid, o))
        return {"ok": True}

    @app.post("/api/chats/{cid}/restore")
    def restore_chat(cid: str, o: Annotated[str, authenticated]):
        if not direct_chat:
            raise HTTPException(404,"not_found")
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            chat = db.execute("""SELECT c.* FROM chats c JOIN chat_trash x ON x.chat=c.id
                WHERE c.id=? AND c.owner=? AND x.deleted>?""",(cid,o,now()-604800)).fetchone()
            if not chat:
                raise HTTPException(404,"not_found")
            store.restore_chat(db,o,chat)
            if personal := getattr(app.state,"personal",None):
                personal.changed(db,o)
        return {"ok":True}

    @app.get("/api/turns/{tid}")
    def get_turn(tid: str, o: Annotated[str, authenticated]):
        with store.db() as db:
            r = one(db, "turns", tid, o)
            return {"question": r["question"], "answer": r["answer"]}

    @app.get("/api/turns/{tid}/references/{number}")
    def resolve_reference(tid: str, number: int, o: Annotated[str, authenticated]):
        checks = []
        result = reference_details(tid, number, o, checks)
        if not checks:
            return result
        # Do not hold a transaction across a private note permission check.
        for verify in checks:
            verify()
        return reference_details(tid, number, o, [])

    def reference_details(tid, number, o, checks):
        with store.db() as db:
            t = one(db, "turns", tid, o)
            epoch = db.execute("select epoch from users where id=?", (o,)).fetchone()[0]
            refs = json.loads(t["refs"])
            if not 1 <= number <= len(refs):
                raise HTTPException(404, "reference_unavailable")
            r: dict[str, Any] = refs[number - 1]
            if not r["source"]:
                raise HTTPException(404, "reference_unavailable")
            work = getattr(app.state, "work", None)
            # A change elsewhere invalidates model replay for the entire account.
            # A signed-in reader can still inspect their own exact attachment.
            # Never reuse the old excerpt or bypass the current scope/permission checks.
            if t["epoch"] != epoch:
                from ..shared import Member
                if not (work and isinstance(o, Member) and 0 <= t["epoch"] < epoch
                        and r["source"].startswith("D")
                        and r["source"] in json.loads(t["attachments"] or "[]")):
                    raise HTTPException(404, "reference_unavailable")
                attached = one(db, "sources", r["source"], o)
                if attached["approved"] != 1:
                    raise HTTPException(404, "reference_unavailable")
                r = dict(source=r["source"], location=r["location"], title=attached["name"])
            if work and not work.reference(db, store, o, t, r, app.state.provider_for_owner(o).key):
                raise HTTPException(404, "reference_unavailable")
            if work and r["source"].startswith("C."):
                from ..connectors import citation
                return citation(db, store, o, t, r, checks)
            if r["source"].startswith("M"):
                m = one(db, "memories", r["source"], o)
                if not m["active"] or not m["confirmed"]:
                    raise HTTPException(404, "reference_unavailable")
            elif r["source"].startswith("D"):
                doc = one(db, "sources", r["source"], o)
                access = doc["approved"]
                if not access and not (
                    access is None and hasattr(app.state, "turn_models")
                    and any(r["source"] in json.loads(p["attachments"])
                            for p in store.history(db, o, tid) if p["epoch"] == epoch)
                ):
                    raise HTTPException(404, "reference_unavailable")
                if work and doc["name"].lower().endswith(".pptx") and valid_key(doc["hash"]):
                    from .citation_details import slide_details
                    r = r | slide_details(store.file_dir / doc["hash"], r["location"], doc["hash"])
                if work and r["location"] != "file":
                    # Resolve the exact cited block here. The old client fetched
                    # every preceding page just to locate a single paragraph.
                    matches = db.execute("select body,n,structure from blocks where source=? and loc=? limit 2",
                                         (r["source"], r["location"])).fetchall()
                    if len(matches) == 1:
                        if r["location"].startswith("line "):
                            from .citation_details import article
                            r = r | {"article": article(db, r["source"], matches[0][1])}
                        preview = passage_row(matches[0], include_structure=False, review_details=True)
                        review = {k: preview[k] for k in ("reviewUnknown", "reviewComments") if k in preview}
                        return r | {"version": doc["version"], "excerpt": preview["body"]} | review
                if work:
                    return r | {"version": doc["version"]}
            elif r["source"].startswith("T"):
                origin = one(db, "turns", r["source"], o)
                if db.execute(
                    "select 1 from withheld where owner=? and turn=?", (o, r["source"])
                ).fetchone():
                    raise HTTPException(404, "reference_unavailable")
                if ":" in r["location"]:
                    from .history import extract_range

                    if (not work and origin["workspace"] != t["workspace"]) or (
                        r["location"].startswith("answer:") and origin["epoch"] != epoch
                    ):
                        raise HTTPException(404, "reference_unavailable")
                    try:
                        return r | {
                            "excerpt": extract_range(origin, r["location"])["body"]
                        }
                    except ValueError:
                        raise HTTPException(404, "reference_unavailable")
            return r

    @app.post("/api/chats/{cid}/branch")
    def branch(cid: str, f: Fork, o: Annotated[str, authenticated]):
        # Reject the old composer's automatic branch request, including stale tabs.
        if direct_chat and not f.explicit:
            raise HTTPException(409, "explicit_branch_required")
        with store.db() as db:
            c = one(db, "chats", cid, o)
            turns = store.history(db, o, c["head"])
            pos = next((i for i, t in enumerate(turns) if t["id"] == f.before), None)
            if pos is None or studio_turn(db, f.before) or studio_turn(db, turns[pos]["parent"]):
                raise HTTPException(404)
            row = turns[pos]
            work = getattr(app.state, "work", None)
            target = work.branch_target(db, row, turns[:pos]) if work and not preview else None
            id = uid("C")
            if preview:
                preview.use(db, f"chats:{o}", 32)
            db.execute(
                "insert into chats values(?,?,?,?,?)",
                (id, o, c["title"] + " · 분기", row["parent"], now()),
            )
            if getattr(o, "destinations", None):
                from ..connector_preferences import branch as branch_sources
                branch_sources(db, o, cid, id)
        return {"id": id, "target": target} if target else {"id": id}

    def checked_attachments(owner, files, opening):
        # Read without the global admission lock. Permission and the exact
        # selected revision are checked again in the admission transaction.
        with store.file_db() as db:
            if opening and db.execute("SELECT 1 FROM settings WHERE name=?", (opening.name,)).fetchone():
                return set()  # re-presenting a receipt never requires the original bytes
            rows = db.execute("""SELECT DISTINCT hash FROM sources WHERE owner=? AND
                (approved=1 OR approved IS NULL) AND id IN (SELECT value FROM json_each(?))""",
                (owner, dump(files))).fetchall()
        return {h for (h,) in rows if valid_key(h) and intact(store.file_dir / h, h)}

    async def send(cid: str, p: Send, o: str, *, studio=False, plugin=False, request_id=None):
        timing = ChatTiming(getattr(p, "model", None),len(p.files)) if direct_chat else None
        original = p.model_copy(deep=True) if request_id is not None else None
        policy = check_request(app.state, o, p, preview=preview, studio=studio, plugin=plugin)
        common = policy.destinations
        writing_spec = policy.writing_spec
        opening = None
        if request_id is not None:
            if cid != "new" or not common or preview or studio or plugin:
                raise HTTPException(409, "invalid_request_scope")
            opening = Opening.identify(request_id, o, policy.provider.key, original)
        checked = await asyncio.to_thread(checked_attachments, o, p.files, opening) if common and p.files else None
        verified = None
        if common and isinstance(p, DirectSend) and (p.connector or p.connectors):
            registry = getattr(store.live_sources, "registry", None)
            if registry and registry.has_private:
                from ..clovanote_source import preflight
                tokens = [p.connector] if p.connector else p.connectors
                verified = await asyncio.to_thread(preflight, registry, o, p, tokens)
        with store.db() as db:
            db.execute("begin immediate")
            # Account-only first send. A rejected turn rolls back the chat too.
            create = cid == "new" and common and not preview
            if create:
                if p.parent is not None or p.target or getattr(p, "retry_of", None):
                    raise HTTPException(409, "refresh_chat")
                if opening:
                    accepted = opening.existing(db, o, one)
                    if accepted is not None:
                        return accepted
                parent, title = None, "새 대화"
            else:
                c = one(db, "chats", cid, o)
                parent = one(db, "turns", p.parent, o) if p.parent and c["head"] == p.parent else None
                if c["head"] != p.parent or (parent and parent["status"] == "running"):
                    raise HTTPException(409, "refresh_chat")
                title = c["title"]
            if capacity is not None:
                capacity.check(db, store, o, policy)
            if create:
                cid = uid("C")
                db.execute("insert into chats values(?,?,?,null,?)", (cid, o, title, now()))
            turn_store, key, epoch, workspace = admit_sources(
                db, store, app.state, o, p, parent, policy,
                one=one, invalidate=invalidate, direct_chat=direct_chat, checked=checked, verified=verified)
            if common and not (preview or studio or plugin) and getattr(p, "auto_tools", False):
                from ..connector_auto import admit
                admit(db, turn_store, o, p, cid, workspace, policy)
            # Replace only the provisional title of an interrupted opening.
            # A later cancellation must not rename an established conversation.
            if title in ("", "새 대화") or (
                parent and parent["status"] == "cancelled"
                and title == conversation_title(parent["question"])
                and not parent["parent"]
            ):
                title = conversation_title(p.text)
            rid = uid("T")
            if p.onedit is not None:
                p.onedit = app.state.onedit.for_model(db, o, cid, rid, p, key, workspace, turn_store=turn_store)
            if studio and isinstance(writing_spec, dict):
                label = {"create": "스킬 초안", "control": "스킬 적용 전", "test": "스킬 시험"}
                title = label[writing_spec["studio"]] + " · " + title
            if preview:
                if len(active) >= 3 or any(u == o for u, _ in active.values()):
                    raise HTTPException(429, "preview_busy")
                preview.start_message(db, o)
            db.execute(
                """insert into turns(id,owner,parent,question,status,attachments,epoch,provider,created,workspace)
            values(?,?,?,?,'running',?,?,?,?,?)""",
                (rid, o, p.parent, p.text, dump(p.files), epoch, key, now(), workspace),
            )
            if opening:
                opening.save(db, cid, rid)
            runs.start(db, rid, worker)
            if studio:
                db.execute("INSERT INTO settings VALUES(?,?)", ("studio.turn." + rid, cid))
            elif common:
                runs.watch(db, o, cid, rid, p.onedit)
            db.execute(
                "update chats set head=?,title=?,updated=? where id=?",
                (
                    rid,
                    title,
                    now(),
                    cid,
                ),
            )
        # Queue only after all permission, chat and provider checks commit.
        index=getattr(store,"history_index",None)
        if common and index:
            for source in p.files:
                index.submit_file(o,source,current=True)
        events = asyncio.Queue()
        listening = True
        ended = False

        async def emit(kind, data):
            nonlocal ended
            if timing:
                timing.event(kind, data, listening)
            if listening:
                events.put_nowait((kind, data))
            if kind == "done":
                ended = True
            if common and kind == "phase" and data in ("policy_content", "policy_format"):
                await asyncio.to_thread(runs.report_phase, store, o, cid, rid, data)

        if timing:
            timing.admit()
        async def run_generation():
            token = active_timing.set(timing)
            try:
                await generate(turn_store, o, rid, p, policy.provider, emit)
            except StorageUnavailable:
                if timing:
                    timing.failure = "storage_unavailable"
            except Exception:
                if timing and not timing.failure:
                    timing.failure = "generation_error"
                raise
            finally:
                active_timing.reset(token)

        job = asyncio.create_task(run_generation())
        active[rid] = (o, job)

        def completed(t):
            active.pop(rid, None)
            if not t.cancelled():
                t.exception()  # Consume without exposing provider errors to the event loop.
            elif timing and not timing.failure:
                timing.failure = "task_cancelled"
            if ended:
                return
            # Even if storage is still down, terminate the event stream. The
            # surviving server's lease monitor can clean up the abandoned turn.
            status = "interrupted"
            try:
                with store.db() as db:
                    row = db.execute(runs.ABANDON + " AND id=? RETURNING status", (rid,)).fetchone()
                if row:
                    status = row[0]
            except StorageUnavailable:
                pass
            if timing and not timing.finished:
                timing.event("done", {"status": status, "error": "stopped" if status=="cancelled" else None}, listening)
            if listening:
                events.put_nowait(("done", {"status": status, "turn": rid}))

        job.add_done_callback(completed)

        async def stream():
            nonlocal listening
            try:
                yield "data: " + dump({"type": "start", "value": rid}) + "\n\n"
                while True:
                    kind, data = await events.get()
                    yield "data: " + dump({"type": kind, "value": data}) + "\n\n"
                    if kind == "done":
                        break
            finally:
                listening = False
                # The private Galpi job still owns its normal turn deadline,
                # token budget and DB commit. No disconnected-client buffer.
                while not events.empty():
                    events.get_nowait()
                if not direct_chat and not job.done():
                    job.cancel()

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no",
                     **({"X-Galpi-Chat": cid, "X-Galpi-Turn": rid} if create else {})},
        )

    # Register exactly one request schema. The preview cannot opt into direct uploads.
    async def standard_send(cid: str, p: Send, o: Annotated[str, authenticated]):
        return await send(cid, p, o)

    async def direct_send(cid: str, p: DirectSend, o: Annotated[str, authenticated],
                          request_id: Annotated[str | None, Header(alias="X-Galpi-Request")] = None):
        return await send(cid, p, o, request_id=request_id)

    app.post("/api/chats/{cid}/send", name="send")(direct_send if direct_chat else standard_send)

    if direct_chat:
        # A distinct route prevents old servers from silently ignoring the
        # request key during a mixed-version rollout.
        @app.post("/api/chats/new/once/send")
        async def first_send(p: DirectSend, o: Annotated[str, authenticated],
                             request_id: Annotated[str, Header(alias="X-Galpi-Request")]):
            return await send("new", p, o, request_id=request_id)

        @app.post("/api/plugins/run")
        async def plugin_run(request: Request, p: DirectSend, o: Annotated[str, authenticated]):
            plugins = getattr(app.state, "plugins", None)
            name = request.scope.get("galpi.session")
            if not plugins or not name or len(p.text) > 32000:
                raise HTTPException(403, "plugin_unavailable")
            with store.db() as db:
                plugins.permission(db, o.rsplit("-",1)[-1], request.headers.get("x-galpi-plugin"), "ai", name)
            isolated = DirectSend(text=p.text, model=p.model, approve=p.approve,
                                  history=False, auto_tools=False, current_only=True)
            return await send("new", isolated, o, studio=True, plugin=True)

        @app.post("/api/skill-studio/run")
        async def studio_run(p: DirectSend, o: Annotated[str, authenticated]):
            return await send("new", p, o, studio=True)

    @app.post("/api/runs/{rid}/seen")
    def mark_seen(rid: str, o: Annotated[str, authenticated]):
        if not getattr(o, "destinations", None):
            raise HTTPException(404)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if one(db, "turns", rid, o)["status"] == "running":
                raise HTTPException(409, "turn_running")
            runs.seen(db, o, rid)
        return {"ok": True}

    @app.post("/api/runs/{rid}/stop")
    async def stop(rid: str, o: Annotated[str, authenticated]):
        with store.db() as db:
            one(db, "turns", rid, o)
            db.execute("UPDATE run_leases SET cancelled=1 WHERE turn=?", (rid,))
        if rid in active:
            stop_active(rid)
        return {"ok": True}

    @app.post("/api/files")
    async def upload(request: Request, o: Annotated[str, authenticated], workspace: str | None = None):
        # Stream the raw file without multipart temporary spooling.
        from urllib.parse import unquote

        name = unquote(request.headers.get("x-filename", ""))
        if workspace is not None and (len(workspace)>200 or not direct_chat or not hasattr(app.state,"work")):
            raise HTTPException(422,"work_scope_unavailable")
        buf = bytearray()
        async for chunk in request.stream():
            if len(buf) + len(chunk) > upload_limit:
                raise HTTPException(413)
            buf.extend(chunk)
        try:
            options:dict[str,Any]={"reuse_latest":request.headers.get("X-Reuse-Identical") == "1"}
            delta = request.headers.get("X-Library-Delta")=="1" and hasattr(app.state,"work")
            if delta:
                options["receipt"]={}
            if workspace is not None:
                options["workspace"]=workspace
            if request.headers.get("X-Open-Personal") == "1":
                if workspace is None or "x-version-base" in request.headers or "x-version-token" in request.headers:
                    raise HTTPException(422,"history_scope")
                options["personal_open"]=True
            if "x-version-base" in request.headers or "x-version-token" in request.headers:
                if workspace is None or not hasattr(app.state, "work"):
                    raise HTTPException(422,"history_scope")
                options["version_base"] = (request.headers.get("x-version-base",""),
                                           request.headers.get("x-version-token",""))
            sid = await asyncio.to_thread(
                ingest, store, o, name, bytes(buf),
                **options,
            )
        except EmbeddingError as exc:
            raise HTTPException(503, str(exc)) from None
        except ExtractionBusy:
            raise HTTPException(503, "office_extraction_busy", headers={"Retry-After": "1"}) from None
        except StorageUnavailable:
            raise
        except OSError:
            raise HTTPException(503, "attachment_storage_unavailable") from None
        except ValueError:
            raise HTTPException(422, "invalid_file") from None
        from ..ops_log import emit
        emit("files.upload",data={"bytes":len(buf)})
        return {"id": sid, **options.get("receipt",{})}

    @app.get("/api/files")
    def files(o: Annotated[str, authenticated]):
        with store.db() as db:
            if hasattr(app.state, "work"):
                db.execute("BEGIN")
                rows = db.execute("""select s.*,case when f.source is null then '' else nullif(f.workspace,'') end workspace
                           from sources s
                           left join galpi_work_files f on f.source=s.id where s.owner=?
                           order by s.created desc,s.rowid desc""", (o,))
            else:
                rows = db.execute("select * from sources where owner=? order by created desc,rowid desc", (o,))
            # Expose pending separately so old clients still see an unapproved file.
            docs = [dict(r) if r["approved"] is not None else dict(r, approved=0, pending=True)
                    for r in rows]
            return app.state.work.editions.annotate(db,o,docs) if hasattr(app.state,"work") else docs

    @app.put("/api/files/{sid}/permission")
    async def permission(sid: str, p: Toggle, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = one(db, "sources", sid, o)
            db.execute("update sources set approved=? where id=?", (p.enabled, sid))
            restore_excerpts = p.enabled and not prior["approved"] and hasattr(app.state, "onedit") and db.execute(
                """SELECT 1 FROM galpi_skill_assets a JOIN galpi_writing_skills p ON p.id=a.skill
                   WHERE p.owner=? AND a.source=? AND a.role='knowledge' LIMIT 1""", (o, sid)).fetchone()
            if not p.enabled:
                if hasattr(app.state, "work"):
                    from ..sharing import clear_ai
                    db.execute("""INSERT INTO settings(name,value)
                                  SELECT ?,'revoked' WHERE EXISTS
                                      (SELECT 1 FROM hwpx_submissions WHERE source=?)
                                  ON CONFLICT(name) DO UPDATE SET value='revoked'""",
                               ("collection.extract." + sid, sid))
                    clear_ai(db,store,sid)
                revoke_file(db, o, sid)
        index=getattr(store,"history_index",None)
        if p.enabled and index and getattr(o,"destinations",None):
            index.submit_file(o,sid)
            if restore_excerpts:
                index.submit_skill(o, "source", sid)
        return {"ok": True}

    @app.get("/api/files/{sid}/download")
    def download(sid: str, request: Request, o: Annotated[str, authenticated]):
        with store.file_db() as db:
            row = db.execute("SELECT hash, name FROM sources WHERE id=? AND owner=?", (sid, o)).fetchone()
            if not row:
                raise HTTPException(404, "not_found")
        if not valid_key(row["hash"]):
            raise HTTPException(503, "attachment_storage_unavailable")
        return attachment_response(request, store.file_dir / row["hash"], row["name"], row["hash"])

    @app.get("/api/files/{sid}/passages")
    def passages(sid: str, o: Annotated[str, authenticated], start: int = 1, review_details: bool = False, with_total: bool = False):
        with store.db() as db:
            one(db, "sources", sid, o)
            rows = excerpt(db, sid, max(1, start), 100, review_details=review_details)
            if with_total:
                total = db.execute("SELECT count(*) FROM blocks WHERE source=?", (sid,)).fetchone()[0]
                return {"rows": rows, "total": total}
            return rows

    @app.delete("/api/files/{sid}")
    async def del_file(sid: str, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            s = one(db, "sources", sid, o)
            if hasattr(app.state,"work") and getattr(o,"destinations",None):
                app.state.work.editions.guard_drafts(db,o,[sid],deleting=True)
            from .scan_jobs import save
            save(db,sid,[],[])
            db.execute("delete from blocks where source=?", (sid,))
            db.execute("delete from sources where id=?", (sid,))
            revoke_file(db, o, sid)
        try:
            await asyncio.to_thread(collect_file, store, s["hash"])
        except StorageUnavailable:
            pass  # deletion is already committed, a later sweep owns the bytes
        return {"ok": True}

    @app.get("/api/memories")
    def memories(o: Annotated[str, authenticated]):
        with store.db() as db:
            if hasattr(app.state,"work"):
                entries = [dict(r) for r in db.execute("""SELECT m.*,d.action,d.side,d.quote,
                    d.reason,d.previous,d.proposal,d.applied,d.reusable,d.ended,d.withdrawn,
                    t.created AS original_time, (w.turn IS NOT NULL OR (d.side='answer' AND t.epoch<>u.epoch))
                    AS unavailable FROM memories m LEFT JOIN galpi_decisions d ON m.id=d.memory
                    JOIN users u ON u.id=m.owner LEFT JOIN turns t ON t.id=m.source AND t.owner=m.owner
                    LEFT JOIN withheld w ON w.owner=m.owner AND w.turn=m.source WHERE m.owner=?
                    AND m.id IN (SELECT id FROM active_memories WHERE owner=m.owner)
                    ORDER BY m.updated DESC,m.rowid DESC""", (o,))]
                if getattr(o, "destinations", None):
                    from galpi.memory_import import metadata
                    basis = {}
                    daily = {r["memory"]:r for r in db.execute("""SELECT d.memory,d.model,d.location
                        FROM galpi_daily_memory d JOIN memories m ON m.id=d.memory WHERE m.owner=?""",(o,))}
                    for mid, tid in db.execute("""SELECT b.memory,b.turn FROM galpi_memory_basis b
                        JOIN memories m ON m.id=b.memory JOIN turns t ON t.id=b.turn AND t.owner=m.owner
                        WHERE m.owner=? AND t.status<>'trashed' AND NOT EXISTS (SELECT 1 FROM withheld WHERE owner=m.owner AND turn=t.id)
                        ORDER BY t.created DESC,t.rowid DESC""",(o,)):
                        basis.setdefault(mid, []).append(tid)
                    for entry in entries:
                        entry["basis"] = basis.get(entry["id"], [])
                        if imported := metadata(entry["source"], entry["kind"]):
                            entry["imported"] = imported
                            entry["matchingWork"] = imported["usage"] == "related"
                        elif entry["kind"] in app.state.personal.ACCOUNT_KINDS:
                            entry["matchingWork"] = True
                        if row:=daily.get(entry["id"]):
                            entry["matchingWork"] = entry["kind"]!="preference"
                            if row["location"]:
                                entry["dailyModel"] = row["model"]
                return entries
            return [
                dict(r)
                for r in db.execute(
                    "select m.* from memories m where owner=? and id in (select id from active_memories where owner=m.owner) order by updated desc", (o,)
                )
            ]

    @app.put("/api/personalize")
    async def personalize(p: Toggle, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("update users set personalize=? where id=?", (p.enabled, o))
            if getattr(o, "destinations", None):
                # Opt out of cross-chat search without expiring unrelated editor
                # sessions or every answer in the current branch.
                app.state.personal.changed(db,o)
                return {"ok": True}
            if not p.enabled:
                db.execute(
                    "insert or ignore into withheld select owner,source from memories where owner=? and source like 'T%'",
                    (o,),
                )
            invalidate(db, o)
        return {"ok": True}

    @app.put("/api/memories/{mid}")
    async def remember(mid: str, m: Memory, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("begin immediate")
            m_existing = mid != "new"
            personal = getattr(app.state, "personal", None)
            if not getattr(o, "destinations", None) and m.kind not in ("preference", "fact", "method", "experience"):
                raise HTTPException(422, "account_required")
            if personal:
                m.scope = m.scope.strip().casefold()
            if not m.scope and (not personal or not m_existing):
                raise HTTPException(422, "missing_memory_scope")
            source = "사용자 직접 입력"
            if mid == "new":
                mid = uid("M")
            else:
                prior = one(db, "memories", mid, o)
                if prior["kind"] == "decision":
                    raise HTTPException(409, "use_decision_history")
                source = prior["source"]
                if personal:
                    if not m.scope and prior["scope"]:
                        raise HTTPException(422, "missing_memory_scope")
                    if all(prior[k] == getattr(m,k) for k in ("body","scope","confirmed","active","kind")):
                        return {"id": mid}
                    # Give the replacement a new reference. Old citations never
                    # resolve to a different text, even after deactivation.
                    mid = uid("M")
                    if getattr(o,"destinations",None):
                        app.state.work.accounts.inherit(db,o,mid,(prior["id"],))
                        # A user edit is protected from overnight merging. Retain a
                        # learned writing method's scope without claiming the old
                        # quotations are provenance for the new user wording.
                        if m.kind==prior["kind"]=="method" and m.scope==prior["scope"]:
                            db.execute("""INSERT INTO galpi_daily_memory(memory,location,model)
                                SELECT ?,NULL,model FROM galpi_daily_memory WHERE memory=?""",
                                (mid,prior["id"]))
                    from galpi import memory_import
                    if (source or "").startswith(memory_import.ORIGIN):
                        source = memory_import.edit_source(db, o, prior, m)
                    elif m.scope and (m.body != prior["body"] or m.scope != prior["scope"]):
                        source = "사용자 직접 입력"
                    personal.retire(db, o, prior)
                elif source.startswith("T") and (not m.active or m.body != prior["body"]):
                    db.execute(
                        "insert or ignore into withheld values(?,?)", (o, source)
                    )
            db.execute(
                "insert or replace into memories(id,owner,body,scope,source,confirmed,active,updated,kind) values(?,?,?,?,?,?,?,?,?)",
                (mid, o, m.body, m.scope, source, m.confirmed, m.active, now(), m.kind),
            )
            # A new Galpi memory grants no access to old model execution items.
            # It must not discard previous replies, attachment links or the history index.
            if not direct_chat or (m_existing and not personal):
                invalidate(db, o)
        if m.confirmed and m.active and (index := getattr(store,"history_index",None)):
            index.submit_memories(o)
        return {"id": mid}

    @app.delete("/api/memories/{mid}")
    async def forget(mid: str, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("begin immediate")
            m = one(db, "memories", mid, o)
            if m["kind"] == "decision":
                raise HTTPException(409, "use_decision_history")
            personal = getattr(app.state, "personal", None)
            if personal:
                personal.retire(db, o, m)
                return {"ok": True}
            if m["source"].startswith("T"):
                db.execute(
                    "insert or ignore into withheld values(?,?)", (o, m["source"])
                )
            db.execute("delete from memories where id=?", (mid,))
            invalidate(db, o)
        return {"ok": True}

    if Path("dist").is_dir():
        app.mount("/", StaticFiles(directory="dist", html=True))
    return app
