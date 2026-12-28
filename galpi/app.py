"""Galpi ASGI factory. No listening socket, mounted drive or external service on import."""

import json
from functools import partial, wraps

from fastapi import HTTPException

from galpi.core.app import create_app as private_app
from galpi.backend.local import Local
from galpi.backend.extraction import MAX_UPLOAD
from galpi.backend.materials import ingest

from . import __version__
from .runtime import generate
from .skills import Scope, active, registered, resolve


def _references(app, provider, skills):
    """Keep authentication and ownership/epoch checks from the existing endpoint."""
    index = next(i for i, route in enumerate(app.router.routes)
                 if route.path == "/api/turns/{tid}/references/{number}")
    route = app.router.routes[index]
    original = route.endpoint
    store = app.state.store

    @wraps(original)
    def reference(tid, number, o):
        ref = original(tid, number, o)
        if not ref["source"].startswith("G."):
            return ref
        provider = app.state.provider_for_owner(o)
        with store.db() as db:
            row = db.execute("""select t.workspace,t.epoch,t.provider,u.personalize,t.status,t.receipts
                                from turns t join users u on t.owner=u.id and t.epoch=u.epoch
                                where t.owner=? and t.id=? and t.status in ('completed','interrupted')""", (o, tid)).fetchone()
            if row and row["status"] == "interrupted" and not any(
                r.get("operation") == "partial_answer" for r in json.loads(row["receipts"])
            ):
                raise HTTPException(404, "reference_unavailable")
            if row:
                from .shared import Member
                original_key=row["provider"].partition("/history=")[0]
                if isinstance(o, Member) and original_key in o.destinations:
                    # Reopen this citation under its original connection. Reading it
                    # grants no permission to send it on the currently selected route.
                    provider=app.state.turn_models.allowed[o.destinations[original_key]]
            if not row or row["provider"] not in {provider.key + f"/history={h}/web=0" for h in (0, 1)}:
                raise HTTPException(404, "reference_unavailable")
            scope = Scope(o, row["workspace"], provider.key.rsplit("/", 1)[0], row["epoch"],
                          row["provider"].endswith("/history=1/web=0"), bool(row["personalize"]))
            try:
                _, rec = resolve(active(skills, scope), scope, ref["source"])
            except (ValueError, TypeError, RuntimeError, OSError):
                raise HTTPException(404, "reference_unavailable") from None
            return ref | {"version": rec.version, "excerpt": rec.body, "updated": rec.updated}

    # Preserve the route's position before the existing static catch-all.
    app.router.add_api_route(route.path, reference, methods=["GET"])
    app.router.routes[index] = app.router.routes.pop()


def build(root, provider, *, skills=()):
    readers = registered(skills)
    handler = partial(generate, skills=readers) if readers else generate
    # Outside signed-in accounts, the loopback-only Local client also enables
    # uploaded files immediately. Do not identify it by its display name.
    local = type(provider) is Local
    # Signed-in account files enter the searchable library at upload.
    # Preserve explicit blocks, including when selecting the same bytes again.
    def upload(store, owner, name, data, *, workspace=None, version_base=None, receipt=None, personal_open=False, **options):
        from .shared import Member, register_upload
        from . import editions
        from .workspace import label, require_workspace, connect
        account=isinstance(owner, Member)
        if personal_open:
            from .onedit.checkpoints import _hwpx
            if not account or workspace is None or version_base:
                raise HTTPException(422,"history_scope")
            if name.lower().endswith(".hwpx"):
                if not _hwpx(data):
                    raise ValueError("invalid_hwpx")
                options["allow_empty_hwpx"]=True
            elif not name.lower().endswith(".hwp") or not data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
                raise ValueError("invalid_hwp")
        index=getattr(store,"history_index",None)
        if account:
            options["defer_vectors"]=bool(index)
        scope=label(workspace) if workspace is not None else None
        if scope is not None:
            with store.db() as db:
                require_workspace(db,owner,scope)
            options["reuse_workspace"]=scope
        if version_base and not account:
            raise HTTPException(404,"file_unavailable")
        if account:
            options["reuse_workspace"]=scope or ""
            def target(db):
                if not version_base:
                    return None
                rows=editions.checked(db,owner,*version_base)
                if rows[0]["workspace"] != scope:
                    raise HTTPException(409,"history_scope")
                return rows
            def reuse(db,h):
                existing = editions.identical(db,owner,name,h,scope or "",target(db))
                if existing and personal_open:
                    from .sharing import lookup
                    latest=editions.family(db,owner,existing)[0]
                    if latest["id"]!=existing or lookup(db,owner,scope or "",latest["series"] or existing):
                        return None
                if existing and name.lower().endswith((".xlsx", ".csv", ".tsv", ".zip", ".pdf", ".jpg", ".jpeg", ".webp", ".png")):
                    old = db.execute("SELECT warnings,status,approved FROM sources WHERE id=?", (existing,)).fetchone()
                    warnings = old["warnings"]
                    if "ocr_pending" not in warnings and old["approved"] and name.lower().endswith(".pdf"):
                        from .backend.scan_jobs import retry
                        if retry(db, owner, existing):
                            return existing
                    legacy = ("ocr_pending" not in warnings and (any(w in warnings for w in ("formulas_not_evaluated_charts_not_extracted",
                              "pdf_text_only_no_ocr", "ocr_unavailable",
                              "ocr_busy"))
                              or ("archive_members_skipped" in warnings and "zip_members_v2" not in warnings)
                              or (old["status"] == "visual" and "ocr_" not in warnings)
                              or (old["status"] == "failed" and "table_encoding" not in warnings
                                  and name.lower().endswith((".csv", ".tsv")))
                              or ("ocr_text" in warnings and "ocr_korean_v5" not in warnings)
                              or any(w in warnings for w in ("ocr_failed","ocr_limit","ocr_empty"))))
                    # Refresh only the latest allowed edition on an explicit re-upload.
                    # Preserve original citations, blocked files and historical versions.
                    if legacy and old["approved"] and editions.family(db, owner, existing)[0]["id"] == existing:
                        return None
                return existing
            options["reuse_lookup"]=reuse
        if account or scope is not None:
            def reserve(db,sid,status):
                if account:
                    if receipt is not None:
                        receipt["added"]=True
                    rows=target(db)
                    if personal_open:
                        from .sharing import lookup
                        if scope and lookup(db,owner,scope):
                            raise HTTPException(409,"shared_history")
                        # Local open never publishes to an existing same-name history.
                        db.execute("INSERT INTO galpi_editions VALUES(?,?,'')",(sid,sid))
                    elif rows:
                        base=rows[0]
                        db.execute("INSERT INTO galpi_editions VALUES(?,?,?)",
                                   (sid,base["series"] or base["id"],base["origin"] or ""))
                    else:
                        register_upload(db,owner,sid,name,scope)
                    editions.guard_upload(db,owner,sid,scope or "")
                if scope is not None:
                    require_workspace(db,owner,scope)
                    connect(db,sid,scope)
            options["reserve_version"]=reserve
        sid=ingest(store,owner,name,data,upload_limit=MAX_UPLOAD,initial_approval=1 if local or account else None,**options)
        if account and index:
            index.submit_file(owner,sid)
        if account and receipt is not None:
            from .edition_pages import documents
            with store.db() as db:
                db.execute("BEGIN")
                docs=documents(db,owner,[sid])
                if docs:
                    receipt.update(doc=docs[0],added=bool(receipt.get("added")))
        return sid
    app = private_app(root, provider, generator=handler, marker=".galpi", upload=upload)
    app.title = "Galpi"
    app.version = __version__
    app.state.search_skills = tuple(s.name for s in readers)
    app.state.local_file_access = local
    # An uninstalled skill must not leave even a dangling active citation on reopen.
    _references(app, provider, readers)
    from . import workspace, personal
    app.state.personal = personal
    workspace.install(app)
    app.state.work = workspace
    store = app.state.store
    store.live_sources = tuple(s for s in readers if getattr(s, "connection_id", None))
    store.workspace_links = True
    from .onedit import install
    install(app)
    return app
