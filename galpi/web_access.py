"""Shared, revocable workspace identity for Galpi, its sidebar and Onedit.

Account session keys already bind a login secret to the browser cookie.
Only the original code-based site resolves a workspace from the device alone.
"""
from contextlib import contextmanager
import hashlib
import json
import re
import secrets
import time

from .models import DEFAULTS

MODELS = tuple(m.id for m in DEFAULTS)
COOKIE = "__Host-galpi-work"
DEVICE_AGE = 90 * 86400


def key(kind, value):
    return "work." + kind + "." + hashlib.sha256(value.encode()).hexdigest()


def identify(db, name):
    row = db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
    if row:
        return session_owner(row[0])


def session_owner(value):
    """Validate the same stored identity when the caller already joined settings."""
    uid, _, expires = value.partition(":")
    if re.fullmatch(r"[0-9a-f]{32}", uid) and expires.isdecimal() and int(expires) > time.time():
        return uid


def owner(db, session, browser):
    uid = identify(db, session)
    if session.startswith("work.account-session."):
        return uid
    if uid and identify(db, key("browser", browser)) == uid:
        return uid


def connect(db, session, browser, expiry, models=MODELS):
    """Bind once after the original site has authenticated the archive grant."""
    db.execute("BEGIN IMMEDIATE")
    now = int(time.time())
    if expiry <= now:
        return None, None
    if db.execute("SELECT 1 FROM settings WHERE name=?", (session,)).fetchone():
        uid = owner(db, session, browser)
        if not uid:
            return None, None
        browser = None
    else:
        db.execute("""DELETE FROM settings WHERE (name GLOB 'work.session.*' OR name GLOB 'work.browser.*')
                      AND CAST(substr(value,34) AS INTEGER)<=?""", (now,))
        uid = identify(db, key("browser", browser)) if browser else None
        if not uid:
            uid, browser = secrets.token_hex(16), secrets.token_urlsafe(32)
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                   (key("browser", browser), f"{uid}:{now+DEVICE_AGE}"))
        db.execute("INSERT INTO settings VALUES (?,?)", (session, f"{uid}:{expiry}"))
    ensure_libraries(db, uid, models)
    return uid, browser


def ensure_libraries(db, uid, models):
    # A new adapter can appear while this browser's grant is still valid.
    # Never copy another model's files, personalization settings or token.
    for model in models:
        user = model + "-" + uid
        if not db.execute("SELECT 1 FROM users WHERE id=?", (user,)).fetchone():
            db.execute("INSERT INTO users(id,org,token) VALUES (?,?,?)",
                       (user, "내 대화", secrets.token_hex(32)))


def lock(db, session, expiry):
    # Keep the revocation until the signed cookie expires, even if it was
    # issued by the pre-integration page and has not been bound yet.
    db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (session, f"{'-'*32}:{expiry}"))


def turn_revisions(db, owner):
    """Read all three revocation markers together, once per guard, never cached."""
    keys = ("galpi.memory."+owner, "galpi.manual."+owner, "galpi.files."+owner)
    values = dict(db.execute("SELECT name,value FROM settings WHERE name IN (?,?,?)", keys))
    return values.get(keys[0]), values.get(keys[1]), values.get(keys[2])


class ThreadView:
    """One explicitly addressed send. Keep the chat, editor and ACL in their original store.

    Changing provider never grants that provider access to the original model's
    whole library. Attachments sent while visiting another provider are scoped
    to the branch until the owner separately shares them with their library.
    """
    def __init__(self, store, db, owner, params, epoch, provider, workspace, pair, thread_only):
        self.store = store
        self.model_profiles = getattr(store, "model_profiles", DEFAULTS)
        self.document_editor = getattr(store, "document_editor", None)
        self.model_health = getattr(store, "model_health", None)
        self.root = store.root
        self.file_dir = store.file_dir
        self.add_items = store.add_items
        self.history_index = getattr(store, "history_index", None)
        self.thread_only = thread_only
        # The previous composer sent history=0 by default. Enabling personal
        # search must not lose its visible answers or revive web-only sessions.
        self.auto_tools = params.auto_tools
        self.visible_policies = ("0/web=0",) if params.auto_tools and params.history else ()
        self.scope = owner, params.parent, epoch, provider, workspace
        from .backend.request_models import input_limit
        self.input_limit = limit = input_limit(params)
        from . import personal
        from . import shared
        self.memory_at_start, self.manual_revision, files_at_start = turn_revisions(db, owner)
        self.destinations = getattr(owner, "destinations", {})
        self.common = bool(self.destinations)
        if self.common and params.auto_tools and not params.web:
            self.visible_policies = ("0/web=0", "1/web=0")
        self.composing = bool(params.onedit and params.onedit.get("mode") == "compose")
        self.explicit_target = bool(params.target or params.correction or
                                    params.onedit and params.onedit.get("mode") in ("edit", "ask", "form", "working"))
        self.blocked = shared.blocked(db, owner, self.destinations.get(provider.partition("/history=")[0]))
        self.connector_grants = {}
        self.blocked |= shared.blocked_live(db, owner, getattr(store, "live_sources", ()),
                                            provider.partition("/history=")[0], workspace,
                                            managed_into=self.connector_grants)
        self.auto_memory = shared.options(db, owner).get("autoMemory", True)
        # A retry may be appended after additional turns. Its allowed history
        # still ends immediately before the original request.
        retry = getattr(params, "retry_of", None)
        head = params.parent
        include_receipt = retry and self.common and not (thread_only or params.web or limit)
        if include_receipt:
            # Apply normal admission checks to the retry receipt, then discard its text.
            head = retry
        elif retry:
            head = db.execute("SELECT parent FROM turns WHERE owner=? AND id=?",
                              (owner, retry)).fetchone()[0]
        # Admission enforces ancestry, epoch, workspace and provider permissions.
        # Keep the committed action, never the withdrawn text or its references.
        self.memory_event = None
        retry_receipts = {}

        def remember_receipt(row):
            if row["status"] != "completed" or (
                    '"memoryActions"' not in row["receipts"] and '"retryOf"' not in row["receipts"]):
                return
            actions = personal.committed_actions(row)
            event = personal.MemoryEvent(row["rowid"], actions, row["id"] == head, row["id"]) if actions else None
            if event and (not self.memory_event or event.sequence > self.memory_event.sequence):
                self.memory_event = event
            if event or '"retryOf"' in row["receipts"]:
                receipts = json.loads(row["receipts"])
                retry_receipts[row["id"]] = (event, receipts[0].get("retryOf"))

        def remainder(db, row):
            if row["id"] not in self.blocked:
                remember_receipt(row)
            return personal.remainder(db, row)

        self.rows = [] if limit and limit.mode == "current" else store.admitted(
            db, owner, head, epoch, provider, workspace, share_with=pair, visible_policies=self.visible_policies,
            remainder=None if thread_only or params.web or limit else remainder,
            visible_fragment=not (thread_only or params.web or limit or getattr(params, "retry_of", None)))
        if self.blocked:
            self.rows = [t for t in self.rows if t["id"] not in self.blocked]
            for t in self.rows:
                t["attachments"] = json.dumps([x for x in json.loads(t["attachments"]) if x not in self.blocked])
                hidden = dict(source="", location="unavailable", title="전송 범위 밖의 출처")
                t["refs"] = json.dumps([hidden if x["source"] in self.blocked else x for x in json.loads(t["refs"])])
        if not (thread_only or params.web or limit):
            for t in reversed(self.rows):
                if not include_receipt and self.memory_event and t["rowid"] <= self.memory_event.sequence:
                    break
                if t["access"] in ("raw", "shared"):
                    remember_receipt(t)
        self.retry_change = False
        if include_receipt or head in retry_receipts:
            # Retrying a retry must not apply an old mutation to a new record.
            # Follow only admitted links, never copy actions into a new receipt.
            skipped = {head}
            cursor = head
            while cursor in retry_receipts:
                event, prior = retry_receipts.pop(cursor)
                if event:
                    self.memory_event = event._replace(immediate=True)
                    self.retry_change = bool(include_receipt)
                    break
                if not isinstance(prior, str):
                    break
                cursor = prior
                skipped.add(cursor)
            if include_receipt:
                self.rows = [t for t in self.rows if t["id"] not in skipped]
        self.shared = [t["id"] for t in self.rows if t["access"] == "shared"]
        self.search_spaces = (workspace,)
        self.workspace_links = getattr(store, "workspace_links", False)
        if self.workspace_links:
            from .workspace import spaces
            self.search_spaces = spaces(db, owner, workspace, params.history and not thread_only)
            if not thread_only:
                from .decisions import correction
                self.correction_at_start = correction(db, owner, self.search_spaces)
        self.file_revision = files_at_start if self.common else None
        self.references = None
        if limit or (self.common and params.auto_tools and not thread_only and not params.web):
            from .reference_scope import references
            self.references = references(params, workspace, self.rows)
        # Keep search tools on the same admitted branch as the initial attachment
        # context. An explicit library or history request has its own wider view.
        self.attachment_search = bool(params.files and self.references
                                      and not self.references.documents and not self.references.history)
        self.files = set(params.files)
        self.editor_origins = set()
        self.editor_checkpoint: str | None = None
        for t in self.rows:
            if t["access"] in ("raw", "shared", "remainder"):
                self.files.update(json.loads(t["attachments"]))
        self.branch_files = ()
        self.corrections = ()
        if limit and limit.mode == "files":
            from .reference_scope import branch_uploads, correction_quotes
            self.branch_files = branch_uploads(params, self.rows, limit)
            self.files = set(self.branch_files)
            if limit.corrections:
                self.corrections = tuple(correction_quotes(db, self.rows, limit.correction_field))
        if thread_only or (limit and limit.mode == "conversation"):
            # Keep S numbers stable without exposing other file names or
            # references to unrelated chats, preferences or connected skills.
            sources = self.files | {r["id"] for r in self.rows if r["access"] in ("raw", "shared")}
            blocked = dict(source="", location="unavailable", title="공유 범위 밖의 출처")
            had_note = False
            if limit and self.common and workspace:
                from .work_memo import key as memo_key
                had_note = bool(db.execute("SELECT 1 FROM settings WHERE name=?",
                                           (memo_key(owner, workspace),)).fetchone())
            for t in reversed(self.rows):
                if t["access"] not in ("raw", "shared", "visible"):
                    continue
                refs = json.loads(t["refs"])
                if limit:
                    # Workspace notes and editor context may have no citation.
                    # Never replay their derived answers into a narrower view.
                    receipts = json.loads(t["receipts"])
                    ambient = next((r["workspaceNoteUsed"] for r in receipts if "workspaceNoteUsed" in r),
                                   had_note and "/history=1/" in t["provider"] and not any(
                                       r.get("currentOnly") or r.get("sourceLimit") for r in receipts))
                    if (ambient or any(r["source"] not in sources for r in refs)
                            or any(r.get("documentOrigins") or r.get("documentMode") in ("ask", "edit", "working")
                                   for r in receipts)):
                        t["answer"] = None
                if t["access"] != "visible":
                    t["refs"] = json.dumps([r if r["source"] in sources else blocked
                                            for r in refs], ensure_ascii=False)
                    if not limit:
                        break

    def search_view(self):
        """Only remove proactive relevance filters for an explicit tool search."""
        from copy import copy
        from dataclasses import replace
        scope = self.references
        if (not self.common or self.thread_only or self.input_limit or not self.auto_tools
                or not scope or scope.fresh or scope.no_past or self.attachment_search or (scope.history and scope.documents)):
            return self
        view = copy(self)
        view.references = replace(scope, documents=True, history=True)
        return view

    def recent_documents(self, db, owner):
        if self.common:
            # The enabled search tool still covers the whole authorized library.
            # Avoid sending the latest 40 filenames on every ordinary message.
            return ()
        # Additional spaces are searchable on demand only. Filter their
        # titles before the ordinary recent-file limit.
        if len(self.search_spaces) > 1:
            return db.execute("""SELECT id AS source,name,version FROM sources WHERE owner=? AND approved=1
                              AND NOT EXISTS (SELECT 1 FROM galpi_work_files w WHERE w.source=sources.id)
                              ORDER BY created DESC LIMIT 40""", (owner,))
        return db.execute("""SELECT id AS source,name,version FROM sources WHERE owner=? AND approved=1
                          ORDER BY created DESC LIMIT 40""", (owner,))

    def admitted(self, db, owner, head, epoch, provider, workspace=None):
        if (owner, head, epoch, provider, workspace) != self.scope:
            return []
        return self.rows

    @contextmanager
    def db(self):
        # These connection-local views apply to inline attachments, FTS,
        # dense retrieval, exact reads, file relations and follow-up tool calls.
        # No persistent ACL, copy of a file or process-global model is changed.
        with self.store.db() as db:
            local_files = self.references and not self.references.documents
            if self.thread_only or self.shared or self.workspace_links or local_files or self.common:
                conditions = ["in_thread(s.id)"] if self.thread_only or local_files else []
                # Previously supplied files are pointers, not grants. They
                # must pass today's workspace and approval checks again.
                linked = self.references.linked if self.references and local_files else ()
                if linked:
                    conditions[0] = "(in_thread(s.id) OR (s.approved=1 AND in_recall(s.id)))"
                # Layout registration is not consent to recall old contents.
                # Keep explicit thread attachments subject to the same ACLs.
                if self.common or self.workspace_links:
                    conditions.append("""(in_thread(s.id) OR NOT EXISTS
                        (SELECT 1 FROM galpi_templates t WHERE t.source=s.id))""")
                if self.blocked:
                    conditions.append("NOT previous_private(s.id)")
                join = ""
                if self.workspace_links:
                    join = " LEFT JOIN galpi_work_files w ON w.source=s.id"
                    conditions.append("""((w.source IS NULL AND in_space('')) OR
                                       (w.workspace<>'' AND in_space(w.workspace)) OR
                                       (coalesce(w.workspace,'')='' AND in_thread(s.id)))""")
                condition = " WHERE " + " AND ".join(conditions) if conditions else ""
                grant = "in_thread(s.id)" if self.thread_only or self.shared else "1=0"
                view = "".join(("""CREATE TEMP VIEW sources AS
                    SELECT s.rowid AS rowid,s.id,s.owner,s.name,s.hash,s.version,
                           CASE WHEN s.approved IS NULL AND """,grant,""" THEN 1
                                ELSE s.approved END AS approved,s.status,s.warnings,s.created
                    FROM main.sources s""",join,condition))
                db.thread_scope(view, self.files, self.blocked, self.search_spaces if self.workspace_links else (), linked)
            yield db
