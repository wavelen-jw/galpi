"""Short-lived, per-browser capabilities for the opted-in editor."""
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .forms import Scan

import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass, field

from fastapi import HTTPException

from galpi.backend.store import digest, uid

WIRE = {'protocol': 'onedit-host', 'transportVersion': 2, 'apiVersion': '1.0'}
SCOPES = ('read', 'edit', 'lifecycle', 'save', 'targets-v1', 'release-export-v1')
FORM_SCOPE = 'form-fill-v1'
METHODS = {
    'read': 'connect getState getCapabilities getLayoutReport getCatalog listMemos selectMemo captureSelection readSelection releaseSelection getOperation',
    'edit': 'editMemo previewEdits discardProposal applyProposal cancelOperation undo redo',
    'lifecycle': 'prepareDocument commitPreparedDocument openDocument',
    'save': 'exportDocument acknowledgeSaved',
    'targets-v1': 'listTargets pinTarget',
    'release-export-v1': 'releaseExport',
    FORM_SCOPE: 'previewFormEdits',
}
SCOPE = {name: scope for scope, names in METHODS.items() for name in names.split()}
WRITE = {'create': 'commitPreparedDocument', 'open': 'openDocument', 'edit': 'applyProposal'}
TTL = 15 * 60_000
# Keep a closed lease briefly for reauthentication, never for ordinary access.
RESUME_WINDOW = 25 * 3600_000  # Dormant personal frames only, never an access grant.
PURGE_DELAY = 10 * 60_000
RESTART_KEY = 'editor.restart.v1'

def ms():
    return int(time.time() * 1000)

def check(ok, reason="editor_denied", status=403):
    if not ok:
        raise HTTPException(status, reason)

class HostRejection(HTTPException):
    """Keep public errors unchanged. Only the host logger reads diagnostics."""
    def __init__(self, detail, cause, session=None, *, overdue=None):
        super().__init__(403, detail)
        self.diagnostics = {"cause":cause, "stage":"editor_access" if detail=="editor_access_changed" else "editor_session"}
        if session is not None:
            self.diagnostics.update(sessionAgeMs=max(0,ms()-session.opened),connected=session.connected)
        if overdue is not None:
            self.diagnostics["overdueMs"] = overdue


def expiry(session, now):
    if session.expires <= now:
        return "session_expired", now-session.expires
    if not session.connected and session.opened+60_000 <= now:
        return "connect_timeout", now-session.opened-60_000
    return None


def ident(v) -> str:
    check(type(v) is str and re.fullmatch(r'[a-zA-Z0-9_:.-]{1,128}', v), 'editor_id', 422)
    return v

def sha(v) -> str:
    check(type(v) is str and re.fullmatch('[0-9a-f]{64}', v), "editor_hash", 422)
    return v

def fingerprint(v):
    return digest(json.dumps(v, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode())

def matches(supplied, expected):
    return bool(expected and type(supplied) is str and supplied.isascii()
                and hmac.compare_digest(digest(supplied.encode()), expected))

def exact(d, keys) -> dict:
    check(type(d) is dict and set(d)==set(keys.split()), "editor_shape",422)
    return d

def binding(v) -> dict:
    exact(v,'documentId documentInstanceId workingCopyId mutationRevision hostVersion')
    for k, item in v.items():
        if k == 'mutationRevision':
            check(type(item) is int and 0 <= item < 2**53, 'editor_revision',422)
        else:
            ident(item)
    return v

def edition(b):
    return {k: b[k] for k in ('documentId','workingCopyId','hostVersion')}

def resumable(s):
    return bool(s.web_session and s.current and s.active and s.connected and s.chat
                and not s.submission and not s.receipt and not s.permit and not s.incoming
                and not s.review and not s.form)


def prune_transient(db):
    now = ms()
    # Only explicit dormant candidates survive ordinary cleanup. Actual access
    # still expires at the original 15-minute timestamp, including asset access.
    db.execute("""DELETE FROM editor_transient WHERE expires<=?
                  AND (expires<=? OR NOT starts_with(data, ?))""",
               (now-PURGE_DELAY, now-RESUME_WINDOW, '{"resumable": true,'))


def may_resume(s, now, login, current):
    # Only a logged-in member with this exact live frame can renew. A ticket,
    # asset cookie, guest, preload, stale approval or pending write cannot.
    if not (login and login == s.web_session and current and resumable(s)
            and 0 <= now - s.expires < RESUME_WINDOW):
        return False
    observed = binding(current)
    return all(observed[k] == s.current[k] for k in observed if k != "mutationRevision")


def record(db, owner, sid):
    row = db.execute('SELECT * FROM sources WHERE owner=? AND id=?',(owner, sid)).fetchone()
    check(row, "editor_original_gone",404)
    return dict(row)

def validate_access(db, s, store=None):
    if s.submission:
        from ..form_editor import validate
        return validate(db,s,store)
    if s.web_session:
        from ..web_access import identify
        if identify(db, s.web_session) != s.owner.partition("-")[2]:
            raise HostRejection("editor_access_changed","web_login_changed")
    if not s.chat:
        # Only the authenticated, empty Web preload may finish loading across
        # a content revision. It cannot read a document or use a prior grant.
        # bind-chat takes the first content snapshot after checking ownership.
        user = db.execute("SELECT epoch FROM users WHERE id=?", (s.owner,)).fetchone()
        if not user:
            raise HostRejection("editor_access_changed", "user_missing")
        if user["epoch"] != s.epoch and not (s.web_session and s.empty_preload):
            raise HostRejection("editor_access_changed", "epoch_changed")
        return
    row = db.execute('''SELECT u.epoch FROM users u JOIN active_chats c ON c.owner=u.id
                        WHERE u.id=? AND c.id=?''',(s.owner,s.chat)).fetchone()
    if not row or row["epoch"] != s.epoch:
        raise HostRejection("editor_access_changed","epoch_changed" if row else "chat_missing")
    if s.source:
        record(db,s.owner,s.source)
    if s.active and s.active.get("turn"):
        from ..file_access import editor_allowed
        check(editor_allowed(db,s.owner,s.active["turn"]), "editor_reference_changed")

@dataclass
class Session:
    owner: str
    chat: str
    epoch: int
    proof: str
    ticket: str
    sid: str = field(default_factory=lambda: uid("E"))
    expires: int = field(default_factory=lambda: ms()+TTL)
    opened: int = field(default_factory=ms)
    cookie: str = ''
    connected: bool = False
    web_session: str = ""
    submission: dict | None = None
    current: dict | None = None
    active: dict | None = None
    draft: dict | None = None
    incoming: dict | None = None
    review: dict | None = None
    permit: dict | None = None
    receipt: dict | None = None
    edit: dict | None = None
    targeting: dict | None = None
    permissions: tuple = SCOPES
    form: 'Scan | None' = None  # One short-lived form scan; never a document store.
    cell_ranges: bool = False
    layout_review: bool = False
    operations: dict = field(default_factory=dict)
    observed: set = field(default_factory=set)
    released: dict | None = None

    @property
    def empty_preload(self):
        return not self.chat and all(value is None for value in (
            self.submission, self.active, self.draft, self.incoming, self.review,
            self.permit, self.receipt, self.edit, self.targeting, self.form, self.released,
        )) and not self.operations and not self.observed

    @property
    def source(self):
        return self.active and self.active['source']

    def same(self, b):
        check(self.connected and binding(b) == self.current, 'editor_changed',409)

    def clear_form(self):
        self.form = None
        for name in ('review','permit','targeting'):
            record = getattr(self,name)
            if record and record.get('grant',record).get('form'):
                setattr(self,name,None)

    def sync(self, b):
        """Only the authenticated iframe can advance a revision or adopt a new instance."""
        binding(b)
        if self.current is None:
            check(b["hostVersion"] == "local" and b["documentId"] == b["workingCopyId"] == b["documentInstanceId"])
        elif self.current != b:
            self.released = None
            if self.incoming and edition(b)==self.incoming['destination']:
                check(self.current['documentInstanceId'] != b['documentInstanceId'])
                self.active, self.incoming, self.draft = self.incoming, None, None
            else:
                check(self.current['documentInstanceId']==b['documentInstanceId'] and
                      edition(self.current)==edition(b) and b["mutationRevision"]>=self.current["mutationRevision"])
            self.review = self.targeting = self.edit = None
            self.clear_form()
            self.observed.clear()
            self.permit = None
        self.current = b

    def decide(self, db, data):
        method = ident(data.get('method'))
        if self.submission:
            from ..form_editor import ALLOWED
            check(method in ALLOWED)
        check(method in SCOPE and SCOPE[method] in self.permissions)
        if method=='connect':
            check(not self.connected and data.get('permissions') == list(self.permissions))
            self.connected=True
            return
        check(self.connected)
        check(self.chat or method in ("getCapabilities", "getState"))
        b = data.get('binding')
        if method in ('getCapabilities','getCatalog'):
            check(b is None)
        elif method == 'getState':
            if 'comparison' in data:
                # The editor verifies the live handle and its export hash.
                # Authorize the exact formal revision on the server as well.
                from . import checkpoints
                self.same(b)
                comparison=exact(data['comparison'],'exportId hostVersion sha256')
                ident(comparison['exportId'])
                check('save' in self.permissions and 'exportDocument' in self.observed
                      and self.active and self.active.get('slot') and not self.receipt
                      and not self.active.get('location') and not self.active.get('template')
                      and self.source and self.source==self.active.get('base')==b['hostVersion']
                      ==comparison['hostVersion'])
                checkpoints.guard(db,self)
                checkpoints.personal_write(db,self.source)
                check(record(db,self.owner,self.source)['hash']==sha(comparison['sha256']))
            else:
                self.sync(b)
        elif method in ('getOperation','cancelOperation'):
            op=exact(data.get('operation'),'id kind phase')
            check(op['phase']==('read-receipt' if method=='getOperation' else 'cancel-pending')
                  and self.operations.get(ident(op['id']))==(op['kind'],binding(b)))
        else:
            self.same(b)
            if method in WRITE.values():
                permit=self.permit
                if not permit:
                    raise HTTPException(403, 'editor_denied')
                check(permit['until']>ms() and permit['remaining']>0
                      and permit['operation']==data.get('operation') and permit['method']==method
                      and permit.get('destination')==data.get('destination'))
                if method=='openDocument':
                    auth=exact(data.get('open'),'file approval')
                    check(auth['file']==permit['file'])
                    proof=auth['approval']
                else:
                    proof=data.get('approval')
                check(type(proof) is dict and matches(proof.get('proof'),permit['proof'])
                      and {k:v for k,v in proof.items() if k!='proof'}==permit['claims'])
                if permit.get('working'):
                    from .working import require_head
                    require_head(db,self,permit['working'])
                if permit.get('form'):
                    if self.form is None or self.form.scan_id != permit['form']:
                        raise HTTPException(403, 'editor_denied')
                    self.form.require_turn(db,self)
                if method=='applyProposal':
                    from . import checkpoints
                    checkpoints.guard(db, self)
                else:
                    if not self.draft or self.draft['destination'] != permit['destination']:
                        raise HTTPException(403, 'editor_denied')
                    if self.draft.get("head"):
                        from . import checkpoints
                        checkpoints.restore_check(db,self,self.draft)
                    elif self.draft.get("sharedForm"):
                        from . import templates
                        templates.validate(db, self, self.draft)
                    elif self.draft['source']:
                        if self.draft.get('template'):
                            from . import templates
                            templates.validate(db,self,self.draft)
                        check(record(db,self.owner,self.draft['source'])['hash']==self.draft.get("originalHash", permit['file']['sha256']))
                    if permit['remaining']==1:
                        self.incoming=self.draft
                # Open may authorize twice. Once the SDK has started, only
                # operation recovery can resolve its outcome.
                permit.pop('unusedReview', None)
                permit['remaining']-=1
            elif method=='releaseExport':
                export=ident(data.get('exportId'))
                if not self.active:
                    raise HTTPException(403, 'editor_denied')
                check('save' in self.permissions)
                if self.receipt and self.receipt['claims']['exportId']==export:
                    # Ctrl+S immediately after Undo can beat the idle comparison.
                    # Only a byte-identical no-op can release without advancing
                    # hostVersion. Real saves still require acknowledgeSaved.
                    claims=self.receipt['claims']
                    check(claims['newVersion']==b['hostVersion']==self.source and
                          claims['binding']['documentInstanceId']==b['documentInstanceId'] and
                          edition(claims['binding'])==edition(b))
                    if 'slot' in self.active:
                        self.active['head']=None
                    self.receipt=None
                if 'exportDocument' in self.observed:
                    self.released=b
                self.observed.discard('exportDocument')
            elif method=='acknowledgeSaved':
                named=bool(self.receipt and 'fileName' in self.receipt['claims'])
                r=exact(data.get('receipt'),'exportId binding sha256 newVersion proof'+(' fileName' if named else ''))
                check(self.receipt and self.receipt['until']>ms() and matches(r['proof'],self.receipt['proof'])
                      and {k:v for k,v in r.items() if k!='proof'}==self.receipt['claims'])
                row=record(db,self.owner,r['newVersion'])
                captured=binding(r['binding'])
                if not self.active:
                    raise HTTPException(403, 'editor_denied')
                check(row['hash']==r['sha256'] and (not named or (captured==b and r['fileName']==row['name'])) and
                      captured['documentInstanceId']==b['documentInstanceId'] and
                      edition(captured)==edition(b) and captured['mutationRevision']<=b['mutationRevision'])
                self.active.update(source=row['id'],name=row['name'],base=row['id'])
                self.active.pop("template",None)
                self.active.pop("sharedForm",None)
                self.active.pop("location",None)
                self.active.pop("head",None)
                if 'slot' in self.active:
                    self.active['head']=None
                self.released=None
                self.current={**b,'hostVersion':row['id']}
                self.active['destination']=edition(self.current)
                self.receipt=self.edit=self.review=self.permit=None
                self.clear_form()
                self.observed.clear()
            elif method in ('listTargets','pinTarget','previewFormEdits'):
                grant=self.targeting
                if not grant:
                    raise HTTPException(403, 'editor_denied')
                check(grant['until']>ms() and grant['method']==method
                      and grant['binding']==b and grant['query']==data.get('targetRequest'))
                if grant['query'].get('exactTextOnly'):
                    check(data['targetRequest']['exactTextOnly'] is True)
                self.targeting=None
                if grant.get('form'):
                    if self.form is None or FORM_SCOPE not in self.permissions:
                        raise HTTPException(403, "editor_denied")
                    self.form.authorized(db,self,method,grant['query'])
                    return  # Only a regular listTargets window enables pinTarget.
            elif method=='prepareDocument':
                check(self.draft and self.draft['kind']=='create' and self.draft['binding']==b)
            elif method=='editMemo':
                from . import checkpoints
                check(self.active and not self.receipt and not self.permit)
                checkpoints.guard(db,self)
            elif method=='previewEdits':
                check(self.edit and 'targetId' in self.edit and self.edit['binding']==b and self.edit['expiresAt']>ms())
            elif method not in ('getLayoutReport',):
                check(self.active, 'editor_no_document')
            self.observed.add(method)

class Policy:
    def __init__(self, config, store):
        self.config, self.store = config, store
        self.release,self.assets=config.assets()
        self.sessions: dict[str, Session] = {}
        # Multiple web processes share editor sessions through PostgreSQL.
        self.distributed=True
        self.models=None

    def suspend(self):
        """Keep only stable, authenticated working-copy bindings across a clean stop."""
        from ..shared import Member
        from . import checkpoints

        if self.distributed:
            return
        self.prune()
        entries=[]
        with self.store.db() as db:
            for s in self.sessions.values():
                if expiry(s,ms()) or not (isinstance(s.owner, Member) and s.web_session and s.connected and
                        s.current and s.active and s.cookie and not s.incoming and not s.receipt):
                    continue
                try:
                    validate_access(db,s)
                    checkpoints.guard(db,s)
                except HTTPException:
                    continue
                # Proof and cookie are hashes. Pending approvals, form scans and
                # operation receipts are deliberately never restored.
                entries.append(dict(owner=str(s.owner),model=s.owner.model,chat=s.chat,epoch=s.epoch,
                    sid=s.sid,proof=s.proof,cookie=s.cookie,web_session=s.web_session,expires=s.expires,
                    current=s.current,active=s.active,permissions=s.permissions))
            if entries:
                db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (RESTART_KEY,json.dumps(dict(
                    release=self.release,host=self.config.host,editor=self.config.editor,entries=entries),ensure_ascii=False)))
            else:
                db.execute('DELETE FROM settings WHERE name=?',(RESTART_KEY,))

    def resume(self, models):
        """Consume a shutdown handoff once, under the same release and current ACL."""
        from ..shared import Member
        from . import checkpoints

        self.models=models
        if self.distributed:
            return
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT value FROM settings WHERE name=?',(RESTART_KEY,)).fetchone()
            db.execute('DELETE FROM settings WHERE name=?',(RESTART_KEY,))
            if not row or models is None:
                return
            try:
                state=json.loads(row[0])
                if (state['release'],state['host'],state['editor']) != (self.release,self.config.host,self.config.editor):
                    return
                entries=state['entries']
                if not isinstance(entries,list):
                    return
            except (ValueError,TypeError,KeyError):
                return
            for data in entries:
                try:
                    check(data['expires']>ms() and data['owner'].startswith('@account-'))
                    allowed=models.for_workspace(db,data['owner'].partition('-')[2])
                    check(data['model'] in allowed)
                    owner=Member(data['owner'],data['model'],allowed)
                    scopes=tuple(data['permissions'])
                    check(scopes==SCOPES or (scopes==(*SCOPES,FORM_SCOPE) and self.config.supports_forms(self.release)))
                    s=Session(owner,ident(data['chat']),data['epoch'],sha(data['proof']),'',
                        sid=ident(data['sid']),expires=data['expires'],cookie=sha(data['cookie']),connected=True,
                        web_session=data['web_session'],current=binding(data['current']),active=data['active'],
                        permissions=scopes,cell_ranges=FORM_SCOPE in scopes and self.config.supports_cell_ranges(self.release),
                        layout_review=FORM_SCOPE in scopes and self.config.supports_layout_review(self.release))
                    check(s.web_session and s.active and edition(s.current)==s.active['destination'])
                    validate_access(db,s)
                    checkpoints.guard(db,s)
                    self.sessions[s.sid]=s
                except (HTTPException,ValueError,TypeError,KeyError,AttributeError):
                    continue

    def prune(self, requested=None):
        removed = None
        for k,s in list(self.sessions.items()):
            expired = expiry(s,ms())
            if expired:
                if requested == k:
                    removed = (s, expired)
                if not self.distributed and resumable(s) and expired[1] < RESUME_WINDOW:
                    continue
                s.clear_form()
                self.sessions.pop(k,None)
            elif s.form and s.form.expires<=ms():
                s.clear_form()
        return removed

    def new(self, db, owner, cid, release, forms=False, *, warm=False):
        self.prune()
        epoch=db.execute('SELECT epoch FROM users WHERE id=?',(owner,)).fetchone()[0]
        token,ticket=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
        s=Session(owner,"" if warm else ident(cid),epoch,digest(token.encode()),digest(ticket.encode()))
        validate_access(db,s)
        check(release == self.release, 'editor_release_changed', 409)
        if forms is True and self.config.supports_forms(release):
            s.permissions = (*SCOPES,FORM_SCOPE)
            s.cell_ranges = self.config.supports_cell_ranges(release)
            s.layout_review = self.config.supports_layout_review(release)
        if self.distributed:
            from .transient import track
            db._write()
            prune_transient(db)
            track(self,db,s)
        self.sessions[s.sid]=s
        from ..shared import Member
        return dict(sessionId=s.sid,sessionProof=token,ticket=ticket,release=self.release,
                    **({"checkpoints":True} if isinstance(owner, Member) else {}),
                    editorOrigin=self.config.editor,permissions=s.permissions,expiresAt=s.expires)

    def get(self, db, sid, owner, *, login=None, current=None):
        key = ident(sid)
        removed = self.prune(key)
        if self.distributed:
            from .transient import load
            s=load(self,db,key,login=login,current=current)
        else:
            if removed:
                session,(cause,overdue) = removed
                if not may_resume(session, ms(), login, current):
                    raise HostRejection("editor_session",cause,session,overdue=overdue)
            s=removed[0] if removed else self.sessions.get(key)
        if s is None:
            raise HostRejection("editor_session","session_missing")
        if s.owner != owner:
            raise HostRejection("editor_session","owner_mismatch")
        validate_access(db,s)
        if removed and not self.distributed:
            self.sessions[key]=s
        return s

    def has_asset_grant(self, cookie):
        return self.asset_status(cookie) == "granted"

    def asset_status(self, cookie):
        if not isinstance(cookie, str) or not cookie:
            return "no_session"
        if self.distributed:
            from .transient import asset_status
            with self.store.db() as db:
                return asset_status(self,db,cookie)
        reason = "expired" if any(s.expires<=ms() and matches(cookie,s.cookie)
                                  for s in self.sessions.values()) else "unknown_session"
        self.prune()
        with self.store.db() as db:
            for s in self.sessions.values():
                if expiry(s,ms()) or not matches(cookie,s.cookie):
                    continue
                try:
                    validate_access(db,s)
                    return "granted"
                except HTTPException:
                    reason = "permission_denied"
        return reason

    def admit(self, ticket, cookie):
        if self.distributed:
            from .transient import admit
            return admit(self,ticket,cookie)
        self.prune()
        s=next((s for s in self.sessions.values() if not expiry(s,ms()) and matches(ticket,s.ticket)),None)
        if s is None:
            raise HTTPException(403, 'editor_denied')
        with self.store.db() as db:
            validate_access(db,s)
        key=cookie if self.has_asset_grant(cookie) else secrets.token_urlsafe(32)
        s.ticket=''
        s.cookie=digest(key.encode())
        return key

    def authorize(self, data, cookie):
        try:
            if not isinstance(data, dict):
                return False
            self.prune()
            sid=ident(data.get('sessionId'))
            if not self.distributed and sid not in self.sessions:
                return False
            with self.store.db() as db:
                if self.distributed:
                    from .transient import load
                    s=load(self,db,sid)
                else:
                    s=self.sessions.get(sid)
                if s is None or expiry(s,ms()):
                    return False
                check(matches(cookie,s.cookie) and matches(data.get('sessionProof'),s.proof)
                    and all(data.get(k)==v for k,v in WIRE.items()) and data.get('origin')==self.config.host)
                validate_access(db,s,self.store)
                s.decide(db,data)
            return True
        except (HTTPException, ValueError, TypeError, KeyError):
            return False
