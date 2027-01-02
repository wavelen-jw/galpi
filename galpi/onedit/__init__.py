"""Opt-in Galpi integration. No listeners, editor credentials or document DB of its own."""
import asyncio
from contextlib import asynccontextmanager
import json
import logging
import secrets
from importlib import import_module
from threading import BoundedSemaphore

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from galpi.backend.embeddings import EmbeddingError
from galpi.backend.materials import ingest
from galpi.backend.store import digest

from . import forms, review, templates, checkpoints
from .context import REPORT_STYLE
from .. import writing
from ..writing import personal as personal_skills
from .assets import Config, FrameBoundary, body, payload
from .. import ops_diagnostics
from .policy import HostRejection, Policy, TTL, binding, check, edition, exact, ident, ms, record, sha, validate_access

# Bound concurrent archive expansion independently of the editor and chat sessions.
_FORM_WORK = BoundedSemaphore(1)


def _form_work(operation, *args):
    check(_FORM_WORK.acquire(blocking=False), "editor_template_busy", 429)
    try:
        return operation(*args)
    finally:
        _FORM_WORK.release()


# Only a source-to-chat relationship. Versions, bytes, hashes, ACL and blocks remain in sources.
LINKS = """
CREATE TABLE IF NOT EXISTS galpi_file_links(source TEXT PRIMARY KEY,chat TEXT NOT NULL,turn TEXT);
CREATE INDEX IF NOT EXISTS galpi_linked ON galpi_file_links(chat);
CREATE TRIGGER IF NOT EXISTS galpi_file_removed AFTER DELETE ON sources
 BEGIN DELETE FROM galpi_file_links WHERE source=old.id; END;
CREATE TRIGGER IF NOT EXISTS galpi_chat_removed AFTER DELETE ON chats
 BEGIN DELETE FROM galpi_file_links WHERE chat=old.id; END;
CREATE TRIGGER IF NOT EXISTS galpi_turn_removed AFTER DELETE ON turns
 BEGIN UPDATE galpi_file_links SET turn=NULL WHERE turn=old.id; END;
"""

class Bridge(Policy):
    def for_model(self, db, owner, cid, rid, params, destination, workspace, *, turn_store=None):
        data=params.onedit
        if data.get("mode") in ("edit", "ask") and "panel" in data:
            panel = getattr(self, "team_panel", None)
            if panel is None:
                raise HTTPException(403, "editor_unavailable")
            from .memo_batch import attach
            return attach(panel.for_model(db, owner, cid, rid, data), data, data["panel"])
        if data in ({'mode':'compose'}, {'mode':'compose','style':REPORT_STYLE}):
            return data
        if data.get("mode") == "compose":
            exact(data, "mode writing")
            from ..writing import starters
            spec = starters.resolve(db, data["writing"])
            from ..backend.request_models import conversation_only, restricted_input
            if isinstance(spec, dict) and "studio" in spec:
                from ..writing import studio
                return studio.bind(db, owner, spec, params, turn_store or self.store, destination, workspace)
            if (isinstance(spec, dict) and set(spec) == {"key", "sha256"}
                    and all(type(v) is str for v in spec.values()) and spec["key"].startswith("personal-")):
                restricted = (getattr(turn_store, "thread_only", False) or restricted_input(params)
                              or conversation_only(params))
                # Only pin access here. Reading a long attachment or waiting
                # for local embeddings must not block the admission write lock.
                item = personal_skills.check(db, owner, spec, "manual")
                personal_receipt: dict[str, object] = dict(kind="personal", selection="manual", title=item["title"], **spec)
                from ..writing.lookup import restricted_starter
                pinned_starter = restricted_starter(db, item)
                if turn_store is not None and getattr(turn_store, "common", False):
                    turn_store.plain_starter = pinned_starter
                if restricted:
                    if not pinned_starter:
                        raise HTTPException(400, "conflicting_source_scope")
                    personal_receipt["restrictedStarter"] = True
                if connection := item.get("connection"):
                    from ..connectors import skill_use
                    personal_receipt["connectionUse"] = skill_use(turn_store, connection)
                if turn_store is not None and getattr(turn_store, "common", False):
                    turn_store.editor_origins.update(personal_skills.origins(db, owner, personal_receipt))
                return dict(mode="compose", writing=personal_receipt)
            else:
                guide, receipt = writing.bind(db, owner, params.files, spec, selected=bool(params.target))
            selected = dict(mode="compose", guide=guide, writing=receipt)
            if receipt["kind"] == "builtin" and receipt.get("style", "public-report") == "public-report":
                selected["style"] = REPORT_STYLE
            return selected
        try:
            s=self.get(db,data['sessionId'],owner)
            check(not (s.active and s.active.get("template")), "editor_template_save",409)
            check(s.chat==cid)
            if s.source and getattr(self.store, "workspace_links", False):
                from ..workspace import check_file
                check_file(db, s.source, getattr(turn_store, "search_spaces", (workspace,)))
            checkpoints.guard(db, s)
            resolved = review.for_model(turn_store or self.store,db,s,rid,params,destination,workspace)
            if turn_store is not None and getattr(turn_store,"common",False):
                if not s.active:
                    raise HTTPException(409, "editor_changed")
                if origin := s.source or s.active.get("turn"):
                    turn_store.editor_origins.add(origin)
                if resolved["mode"] in ("ask", "edit", "form", "working"):
                    turn_store.editor_checkpoint = s.source
            if resolved["mode"] in ("ask", "edit"):
                # Keep the pin local. Only the verified document data goes to the model.
                if s.current is None:
                    raise HTTPException(409, "editor_changed")
                selected = s.current.copy()
                until = data["snapshot"]["expiresAt"]
                edit = s.edit if resolved["mode"] == "edit" else None

                def check_selection(current_db):
                    checkpoints.guard(current_db, s, turn_store=turn_store)
                    if self.distributed:
                        from .transient import validate_selection
                        validate_selection(current_db,s)
                    if ((not self.distributed and self.sessions.get(s.sid) is not s) or s.current != selected
                            or ms() >= min(until, s.expires)
                            or (edit is not None and edit is not s.edit)):
                        raise PermissionError("editor_changed")

                resolved["_check_selection"] = check_selection
            if resolved["mode"] == "file" and getattr(params, "writing_mode", None) == "auto":
                link = db.execute("SELECT turn FROM galpi_file_links WHERE chat=? AND source=?",
                                  (cid, s.source)).fetchone()
                if link:
                    resolved["_writing_turn"] = link[0]
            from .memo_batch import attach
            return attach(resolved, data, s.sid)
        except (ValueError, TypeError, AttributeError, KeyError):
            raise HTTPException(422,'editor_input') from None

    def action(self,db,owner,name,d,plugins=None,*,login=None):
        if name == "template-share-picture":
            from .skill_form import picture
            return picture(self.store, db, owner, d)
        if name == "template-share-current":
            from .skill_form import current
            return current(db, owner, d)
        if name == "template-share-review":
            from .skill_form import prepare_owned
            return prepare_owned(self.store, db, owner, d)[2]
        if name == "template-scan":
            from .layout_map import inspect
            return inspect(self.store, db, owner, d.get("handle"))
        if name in ("templates","template-add","template-remove"):
            return templates.action(self.store,db,owner,name,d)
        if name == "personal-save" and isinstance(d.get("connection"), dict):
            registry = getattr(getattr(self.store, "live_sources", None), "registry", None)
            if not registry:
                raise HTTPException(403, "editor_skill_connector")
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            registry.validate_reference(db, owner, d["connection"].get("id"))
        if name.startswith("studio-") or name == "personal-delete" or (name == "personal-save" and "studioRevision" in d):
            from ..writing import notebook
            return notebook.action(db, owner, name, d, store=self.store)
        if name.startswith("personal-"):
            return personal_skills.action(db, owner, name, d, store=self.store)
        if name == "native-plugins":
            exact(d, "")
            from ..native_plugins import registered
            return list(registered(db, owner.removeprefix("@account-")))
        if name == "writing-skills":
            exact(d, "")
            from ..writing.directory import registered
            return list(registered(db, owner))
        if name=='session':
            return self.new(db,owner,d['chat'],d.get('release'),d.get('forms',False),
                            warm=d.get("preload") is True and d['chat'] == "")
        if name == "workspace-drafts-discard":
            exact(d, "items")
            return checkpoints.discard_drafts(db, owner, d["items"])
        if name == "workspace-drafts":
            if "source" in d:
                exact(d, "source")
                return checkpoints.workspace_drafts(db, owner, source=ident(d["source"]))
            if d.get("recent") is True:
                exact(d, "recent")
                return checkpoints.workspace_drafts(db, owner, recent=True)
            exact(d, "")
            return checkpoints.workspace_drafts(db, owner)
        if name=='resume-list':
            return checkpoints.list_work(db,owner,d["chat"])
        if name=='list':
            links=[dict(row) for row in db.execute(
                """SELECT s.id,s.version,s.name,l.turn FROM sources s JOIN galpi_file_links l
                   ON s.id=l.source JOIN active_chats c ON c.id=l.chat WHERE s.owner=? AND c.owner=?
                   AND l.chat=? ORDER BY s.created DESC,s.rowid DESC""",(owner,owner,ident(d['chat'])))]
            from ..shared import Member
            if isinstance(owner, Member) and links:
                from ..edition_pages import documents
                docs={r["id"]:r for r in documents(db,owner,[link["id"] for link in links],heads=True)}
                for link in links:
                    src=docs.get(link["id"])
                    head=docs.get(src["newest"]) if src else None
                    if head and head["id"]!=link["id"] and not head["archived"]:
                        link["latest"]={k:head[k] for k in ("id","name","version","final")}
            return links
        if name == "close":
            # Only retire this capability. No content read, renewal, save or
            # checkpoint removal, even when the source has since disappeared.
            exact(d, "sessionId")
            sid = ident(d["sessionId"])
            if self.distributed:
                db._write()
                row = db.execute("SELECT data FROM editor_transient WHERE sid=? FOR UPDATE", (sid,)).fetchone()
                if not row:
                    return {"closed": True}
                stored = json.loads(row[0]).get("session", {})
                bound_owner, bound_login = stored.get("owner"), stored.get("web_session")
            else:
                target = self.sessions.get(sid)
                if not target:
                    return {"closed": True}
                bound_owner, bound_login = target.owner, target.web_session
            if bound_owner != owner:
                raise HostRejection("editor_session", "owner_mismatch")
            if bound_login and bound_login != login:
                raise HostRejection("editor_access_changed", "web_login_changed")
            if self.distributed:
                db.execute("DELETE FROM editor_transient WHERE sid=?", (sid,))
            else:
                target.clear_form()
                target.edit = None
                self.sessions.pop(sid, None)
            return {"closed": True}
        if name == "renew" and login and d.get("resumeBinding"):
            s=self.get(db,d['sessionId'],owner,login=login,current=d["resumeBinding"])
        else:
            s=self.get(db,d['sessionId'],owner)
        if name == "bind-chat":
            exact(d, "sessionId chat")
            check(s.empty_preload and s.connected and s.current)
            check(not s.web_session or s.web_session == login, "editor_access_changed")
            cid = ident(d["chat"])
            current = db.execute("""SELECT u.epoch FROM users u JOIN active_chats c ON c.owner=u.id
                                    WHERE u.id=? AND c.id=?""", (owner, cid)).fetchone()
            check(current and (s.web_session or current["epoch"] == s.epoch), "editor_access_changed")
            s.epoch, s.chat = current["epoch"], cid
            return {"ok": True}
        check(s.chat or name == "renew")
        if name=='checkpoint-start':
            return checkpoints.attach(db,s,d)
        if name=='checkpoint-place':
            return checkpoints.change_scope(db,s,d)
        if name == 'reading-open':
            from .reading import download
            return download(self.store, db, s, d)
        if name == 'template-open':
            from .template_fill import download
            return download(self.store, db, s, d)
        if name=='checkpoint-open':
            return checkpoints.download(db,s,d)
        if name=='renew':
            if not s.connected:
                raise HostRejection('editor_denied','not_connected',s)
            s.expires=ms()+TTL
            if 'matching' in d:
                # A previous Undo match is a display hint, never a save.
                current=(binding(d['matching'])==s.current and s.source and s.active
                         and s.active.get('base')==s.source and checkpoints.current(db,s,s.active))
                return {'expiresAt':s.expires, 'matching':bool(current)}
            return {'expiresAt':s.expires}
        if name=='plan':
            check(not s.receipt,'editor_save_pending',409)
            return review.plan(self.store,db,s,d,plugins)
        if name == "plugin-pin":
            return review.plugin_pin(db,s,plugins,d)
        if name=="memo-pin":
            from .memo_batch import personal
            return personal(db,s,d)
        if name=='literal-pin':
            from .working import literal_pin
            return literal_pin(db,s,d)
        if name=='working-pin':
            from .working import bind
            return bind(db,s,d)
        if name=='targets':
            if d['query'].get('kind')=='form':
                s.same(d['binding'])
                return forms.allow_scan(s,d)
            return review.allow_target(s,d)
        if name in ('form-window','form-plan','form-cancel'):
            s.same(d['binding'])
            if s.form is None:
                raise HTTPException(409, 'form_stale')
            if name=='form-plan':
                return s.form.issue(db,s,d)
            if name=='form-cancel':
                check(s.form.scan_id==d['scanId'],'form_stale',409)
                if 'keepDraft' in d:
                    s.form.reject_preview(db,s,d)
                else:
                    s.clear_form()
                return {'ok':True}
            try:
                return s.form.append(s,d['window'],db)
            except (HTTPException,ValueError,TypeError,KeyError,AttributeError,RecursionError):
                s.clear_form()
                raise
        if name=='review':
            return review.review(self.store,db,s,d)
        if name=='approve':
            if s.review and (run_hash := s.review["grant"].get("plugin")):
                check(review.plugin_grant(db,s,plugins,d.get("plugin")) == run_hash)
            if s.draft and s.review and s.review["grant"].get("method")=="openDocument":
                if s.draft.get('head'):
                    checkpoints.confirm_location(db,s,d.get("context"))
                else:
                    templates.validate(db, s, s.draft)
            if s.review and s.review['grant'].get('form'):
                if s.form is None:
                    raise HTTPException(409, 'form_stale')
                s.form.require_turn(db,s)
            proof = review.approval(s,d)
            # Re-approval supersedes cancellation, but is not proof of application.
            if turn := (s.permit or {}).get("editTurn"):
                row = db.execute("SELECT receipts FROM turns WHERE id=? AND owner=?", (turn,owner)).fetchone()
                if row and "edit_discarded" in row[0]:
                    receipts = [r for r in json.loads(row[0]) if r.get("operation") != "edit_discarded"]
                    db.execute("UPDATE turns SET receipts=? WHERE id=? AND owner=? AND receipts=?",
                               (json.dumps(receipts,ensure_ascii=False),turn,owner,row[0]))
            return proof
        if name=='save-state':
            # A lost HTTP response must not cause a second insert. Only an existing,
            # verified receipt for exactly the same export can be re-issued.
            advanced=d.get('advanced') is True
            exact(d,'sessionId binding exportId sha256'+(' advanced' if advanced else ''))
            r=s.receipt
            if not r or not s.current:
                raise HTTPException(409,'editor_save_pending')
            expected=dict(exportId=ident(d['exportId']),binding=binding(d['binding']),
                          sha256=sha(d['sha256']),newVersion=r['claims']['newVersion'])
            row=record(db,owner,r['claims']['newVersion'])
            if 'fileName' in r['claims']:
                expected['fileName']=row['name']
            check(r['claims']==expected,'editor_save_pending',409)
            check(row['hash']==d['sha256'] and s.current['documentInstanceId']==d['binding']['documentInstanceId'])
            if advanced:
                # A newer edit cannot accept the older title. Re-issue the
                # same confirmed export without a title, with a new proof.
                check(edition(s.current)==edition(d['binding']) and
                      s.current['mutationRevision']>d['binding']['mutationRevision'],'editor_save_pending',409)
                expected.pop('fileName',None)
            return self.issue_receipt(s,row,expected)
        if name=='discard':
            discarded = None
            if 'operationId' in d:
                # Approval can arrive after a resync cleared the dialog. Only
                # withdraw this grant before its first SDK write authorization.
                permit = s.permit
                if (permit and permit.get('unusedReview') and d.get('reviewId') == permit['unusedReview']
                        and d['operationId'] == permit['operation']['id'] and d.get('binding') == s.current):
                    discarded, s.permit = permit, None
            elif s.review and d['reviewId']==s.review['handle']:
                discarded, s.review = s.review['grant'], None
            if discarded:
                if turn := discarded.get('editTurn'):
                    db.execute("""UPDATE turns SET receipts=json_insert(receipts,'$[#]',
                        json_object('operation','edit_discarded'))
                        WHERE id=? AND owner=? AND status='completed'
                        AND NOT EXISTS (SELECT 1 FROM json_each(turns.receipts)
                          WHERE json_extract(value,'$.operation')='edit_discarded')""",
                        (turn,owner))
            return {'ok':True}
        raise HTTPException(404)

    def persist(self,owner,d,data):
        from ..shared import Member, latest
        fields='sessionId binding exportId exportRevision sha256 byteLength'
        named=isinstance(d,dict) and d.get('namedReceipt') is True
        if named:
            fields += ' namedReceipt'
        if isinstance(d,dict) and 'context' in d:
            fields += ' context'
            # A hint for a private recovery only. It cannot move or share a save.
            exact(d['context'],'place scope')
        if isinstance(d,dict) and 'fileName' in d:
            fields += ' fileName'
            if 'destination' in d:
                fields += ' destination'
                place = d["destination"]
                check(isinstance(owner,Member) and type(place) is dict and set(place)=={"workspace","shared"}
                      and type(place["workspace"]) is str and len(place["workspace"])<=200
                      and type(place["shared"]) is bool, "editor_destination",422)
            if 'keepHistory' in d:
                fields += ' keepHistory'
                check(d['keepHistory'] is True, 'editor_filename',422)
        exact(d,fields)
        export=ident(d['exportId'])
        with self.store.db() as db:
            if isinstance(owner,Member):
                db.execute('BEGIN IMMEDIATE')
            s=self.get(db,d['sessionId'],owner)
            s.same(d['binding'])
            # A successful save consumes the export grant. Until acknowledged,
            # a retry must recover the pending receipt instead of saving again.
            check(not s.receipt,'editor_save_pending',409)
            if not s.active or not s.current or 'exportDocument' not in s.observed:
                raise HTTPException(403, 'editor_denied')
            check(type(d['exportRevision']) is int and type(d['byteLength']) is int
                  and d['exportRevision']==s.current['mutationRevision'] and len(data)==d['byteLength']
                  and digest(data)==sha(d['sha256']) and data.startswith(b'PK\x03\x04'),
                  'editor_export',422)
            editor_id=s.current['documentId']
            doc=s.active.copy()
            name=doc['name']
            if 'fileName' in d:
                name=d['fileName']
                check(type(name) is str,'editor_filename',422)
                name=name.strip()
                if name.lower().endswith(('.hwp','.hwpx')):
                    name=name.rsplit('.',1)[0].rstrip()
                check(bool(name) and name not in ('.','..') and len(name)<=195 and
                      not name.lower().endswith(('.hwp','.hwpx')) and
                      not any(c in '/\\<>:"|?*' or ord(c)<32 or 127<=ord(c)<=159
                              or c in '\u061c\u200e\u200f' or '\u202a'<=c<='\u202e'
                              or '\u2066'<=c<='\u2069' or '\ud800'<=c<='\udfff' for c in name),
                      'editor_filename',422)
                name += '.hwpx'
            blocked=bool(s.source and record(db,owner,s.source)['approved']==0)
            # Only an unchanged, current formal edition can acknowledge a no-op export.
            if (isinstance(owner,Member) and s.source and doc["base"]==s.source==doc["source"]
                    and name==doc["name"] and "destination" not in d):
                row=db.execute("SELECT hash,version,name FROM sources WHERE id=? AND owner=?",
                               (s.source,owner)).fetchone()
                if row and row["name"]==name and row["hash"]==d["sha256"]:
                    validate_access(db,s)
                    check(latest(db,owner,name,s.source)==s.source,"editor_save_conflict",409)
                    check(digest((self.store.file_dir/row["hash"]).read_bytes())==row["hash"],
                          "editor_save_verify",409)
                    checkpoints.saved(db,s,doc,s.source,name)
                    s.observed.discard("exportDocument")
                    return self.issue_receipt(s,row,dict(exportId=export,binding=d["binding"],
                                                       sha256=d["sha256"],newVersion=s.source),named=named)
        forked = False
        def reserve(db,sid,status):
            nonlocal forked
            # Extraction/embedding may have taken time. Compare again under BEGIN IMMEDIATE.
            validate_access(db,s)
            s.same(d['binding'])
            if self.distributed:
                fresh=self.get(db,s.sid,owner)
                check(fresh.current==s.current and fresh.active==doc and not fresh.receipt,"editor_changed",409)
                fresh.observed.discard("exportDocument")
            check(s.expires>ms() and (self.distributed or self.sessions.get(s.sid) is s) and not s.receipt and s.active==doc)
            check(status in ('extracted','partial','empty'),'editor_export',422)
            from ..shared import Member, latest, series
            keep = d.get('keepHistory',False)
            if keep:
                check(isinstance(owner,Member) and doc["base"] and doc["source"]==doc["base"],
                      'editor_save_conflict',409)
            # Names collide only in the destination folder. The series, not its
            # original name, remains the optimistic lock for an existing file.
            target=None
            if "destination" in d:
                check(getattr(self.store,"workspace_links",False),"editor_destination",409)
                from ..workspace import label, require_workspace
                from ..sharing import lookup
                target=label(d["destination"]["workspace"])
                try:
                    require_workspace(db,owner,target)
                except HTTPException:
                    raise HTTPException(409,"editor_destination") from None
                check(bool(target and lookup(db,owner,target))==d["destination"]["shared"],
                      "editor_destination",409)
                check(not doc.get("template") or target==doc["scope"],"editor_destination",409)
            if target is not None or name!=doc["name"]:
                from ..shared import spellings
                from ..editions import family
                own={r["id"] for r in family(db,owner,doc["base"])} if keep else set()
                from ..workspace import linked
                folder=target
                if keep:
                    folder=linked(db,doc["base"])
                for row in db.execute("SELECT id FROM sources WHERE owner=? AND name IN (?,?,?)",
                                      (owner,*spellings(name))):
                    if folder is not None and linked(db,row[0])!=folder:
                        continue
                    check(row[0] in own,"editor_name_exists",409)
            # An explicitly named new file can rescue the losing tab. Leave
            # the other writer's checkpoint and formal edition untouched.
            independent = isinstance(owner,Member) and name!=doc['name'] and doc['base'] and not keep
            if not independent and (doc['base'] or target is None):
                check(latest(db,owner,doc['name'],doc['base'])==doc['base'],'editor_save_conflict',409)
            if independent and not checkpoints.current(db,s,doc):
                forked = True
            else:
                checkpoints.saved(db,s,doc,sid,name, independent=bool(independent))
            if isinstance(owner, Member):
                group,origin=series(db,None if independent else doc['base'])
                db.execute("INSERT INTO galpi_editions VALUES(?,?,?)",(sid,group or sid,origin))
                if not group and not independent and editor_id.startswith("T"):
                    db.execute("INSERT INTO settings(name,value) VALUES(?,?)",
                               ("galpi.editor.id." + sid, editor_id))
                from ..shared import inherit
                inherit(db,owner,sid,(s.source,doc.get("turn")))
            if getattr(self.store, "workspace_links", False):
                from ..workspace import save_scope
                if target is not None:
                    from ..workspace import connect
                    check(not doc["base"] or independent,"editor_destination",409)
                    connect(db,sid,target)
                elif doc.get("source") and not doc["base"] and doc.get("head"):
                    # A detached recovery keeps source restrictions but no inherited sharing.
                    from ..workspace import connect
                    connect(db,sid,"")
                elif doc["base"] and not independent:
                    # Editing an existing document always follows its own location.
                    from ..workspace import connect,linked
                    original=linked(db,doc["base"])
                    check(original is not None,"editor_save_conflict",409)
                    connect(db,sid,original)
                else:
                    save_scope(db, s.chat, owner, s.source, sid)
                if doc.get("template"):
                    from ..workspace import connect, linked
                    templates.validate(db,s,doc)
                    if not linked(db,sid):
                        connect(db,sid,doc["scope"])
            db.execute('INSERT INTO galpi_file_links VALUES(?,?,?)',(sid,s.chat,doc['turn']))
        try:
            sid=ingest(self.store,owner,name,data,reserve_version=reserve,
                       defer_vectors=isinstance(owner,Member) and bool(getattr(self.store,"history_index",None)),
                       upload_limit=review.EDITOR_BYTES, initial_approval=0 if blocked else (1 if isinstance(owner,Member) else None),
                       allow_empty_hwpx=True)
        except EmbeddingError:
            raise HTTPException(503,'editor_index_failed') from None
        except ValueError:
            raise HTTPException(422,'editor_export') from None
        index=getattr(self.store,"history_index",None)
        if isinstance(owner,Member) and index and not blocked:
            index.submit_file(owner,sid)
        if forked and s.active:
            s.active.pop("slot",None)
            s.active.pop("head",None)
        # No receipt until both the committed source and the actual stored bytes match.
        with self.store.db() as db:
            latest_session=self.get(db,s.sid,owner)
            if self.distributed:
                check(latest_session.current==s.current and not latest_session.receipt,"editor_changed",409)
                if forked and latest_session.active:
                    latest_session.active.pop("slot",None)
                    latest_session.active.pop("head",None)
            row=db.execute('SELECT hash,version,name FROM sources WHERE id=? AND owner=?',(sid,owner)).fetchone()
            check(row and row['hash']==d['sha256'] and
                  digest((self.store.file_dir/row['hash']).read_bytes())==row['hash'],'editor_save_verify',409)
            claims=dict(exportId=export,binding=d['binding'],sha256=d['sha256'],newVersion=sid)
            return self.issue_receipt(latest_session,row,claims,named=named)

    @staticmethod
    def issue_receipt(s,row,claims,*,named=False):
        proof=secrets.token_urlsafe(32)
        if named:
            claims=dict(claims,fileName=row['name'])
        s.receipt=dict(proof=digest(proof.encode()),claims=claims,until=ms()+120000)
        return dict(hostVersion=claims['newVersion'],sha256=row['hash'],proof=proof,
                    name=row['name'],version=row['version'])

def install(app):
    config=Config.configured()
    if not config:
        return
    bridge=Bridge(config,app.state.store)
    with bridge.store.db() as db:
        db.executescript(LINKS+templates.SCHEMA+checkpoints.SCHEMA+personal_skills.SCHEMA)
    app.state.onedit=bridge
    bridge.store.editor_links=True
    app.add_middleware(FrameBoundary,bridge=bridge)
    lifespan=app.router.lifespan_context

    @asynccontextmanager
    async def editor_lifespan(app):
        async with lifespan(app) as state:
            bridge.resume(getattr(app.state,"turn_models",None))
            try:
                yield state
            finally:
                try:
                    bridge.suspend()
                except import_module("psycopg").Error:
                    logging.getLogger(__name__).warning("Editor restart handoff unavailable; existing checkpoints retained")

    app.router.lifespan_context=editor_lifespan
    api=APIRouter(prefix="/api/onedit")

    @api.post("/{action}")
    async def request(action:str, request:Request, background:BackgroundTasks, owner:str=Depends(app.state.identity)):
        ops_diagnostics.note(request.scope,stage="editor",sessionStore="database" if bridge.distributed else "local")
        try:
            if action in ('save','checkpoint'):
                check(request.headers.get("content-type")=="application/octet-stream")
                meta=json.loads(request.headers.get('x-onedit-export',''))
                raw=await body(request,review.EDITOR_BYTES)
                if action=='checkpoint':
                    return await asyncio.to_thread(checkpoints.write,bridge,owner,meta,raw)
                try:
                    result = await asyncio.to_thread(bridge.persist,owner,meta,raw)
                except HTTPException as error:
                    if error.status_code == 409 and error.detail in (
                        "editor_live_conflict", "editor_save_conflict", "editor_draft_conflict"
                    ):
                        try:
                            recovered = await asyncio.to_thread(checkpoints.recover_rejected,bridge,owner,meta,raw)
                        except (HTTPException, OSError, import_module("psycopg").Error, ValueError):
                            recovered = False
                        if recovered:
                            ops_diagnostics.note(request.scope,cause="editor_private_recovery")
                            return JSONResponse({"detail":"editor_private_recovery","recovery":recovered},
                                                status_code=409,headers={"Cache-Control":"private, no-store"})
                    raise
                from ..ops_log import emit
                emit("editor.saved", data={"version":result.get("version"), "bytes":len(raw)})
                return result
            limit = forms.MAX_BYTES if action in ('form-window','form-plan','review') else 65_536
            d=await payload(request,1_048_576 if action in ("studio-checkpoint","template-check") else limit)
            if action == "template-check":
                from .skill_form import check_form
                result = await asyncio.to_thread(_form_work, check_form, bridge, owner, d)
                return JSONResponse(result, headers={"Cache-Control":"private, no-store"})
            if action == "template-preview":
                from .layout_preview import preview
                result = await asyncio.to_thread(preview, bridge, owner, d)
                return JSONResponse(result, headers={"Cache-Control":"private, no-store"})
            if action == "weekly-compile":
                from .weekly import compile_weekly
                return await asyncio.to_thread(compile_weekly, bridge, owner, d, request.scope.get("galpi.session", ""))
            def dispatch():
                with bridge.store.db() as db:
                    if bridge.distributed:
                        bridge.models=getattr(app.state,"turn_models",None)
                    result = bridge.action(db,owner,action,d,getattr(app.state,'plugins',None),login=request.scope.get('galpi.session'))
                    if action == "session":
                        bridge.sessions[result["sessionId"]].web_session = request.scope.get("galpi.session", "")
                        if bridge.distributed:
                            bridge.sessions.pop(result["sessionId"])
                return result

            if action in ("template-share-picture", "template-share-review", "template-share-current") or (
                    action == "personal-save" and d.get("sharedFormId")):
                result = await asyncio.to_thread(_form_work, dispatch)
            else:
                result = dispatch()
            if action in ("personal-save", "personal-copy", "studio-checkpoint"):
                from ..writing.passage_index import schedule
                if action == "studio-checkpoint":
                    background.add_task(schedule, bridge.store, owner, draft=d["snapshot"].get("materials"))
                else:
                    background.add_task(schedule, bridge.store, owner, skill=result["key"])
            if action in ("personal-save", "personal-copy"):
                from ..writing.semantic import prime
                public = ("key", "sha256", "title", "description", "tags", "outputType")
                background.add_task(prime, bridge.store, {k: result[k] for k in public if k in result})
            return result
        except HTTPException as exc:
            if isinstance(exc,HostRejection):
                ops_diagnostics.note(request.scope,**exc.diagnostics)
            elif isinstance(exc.detail,str) and exc.detail in ops_diagnostics.CAUSES:
                ops_diagnostics.note(request.scope,cause=exc.detail)
            if exc.detail in ("editor_session", "editor_access_changed", "editor_changed",
                              "editor_release_changed", "editor_save_verify"):
                from ..ops_log import emit
                emit("error." + exc.detail, status=exc.status_code, data=request.scope.get("galpi.ops"))
            raise
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
            ops_diagnostics.note(request.scope,stage='editor_input',cause='editor_input')
            raise HTTPException(422,'editor_input') from None

    # Keep the existing catch-all for the built chat shell last.
    end=app.router.routes
    pos=next((i for i,r in enumerate(end) if r.path==''),len(end))
    old=len(end)
    app.include_router(api)
    end[:]=end[:pos]+end[old:]+end[pos:old]
