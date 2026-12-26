"""Account working copies. Never index or grant a draft by virtue of a backup."""
import io
import zipfile

from fastapi.responses import Response
from galpi.backend.store import digest, uid
from ..shared import Member, latest
from .policy import check, exact, ident, ms, record, sha, validate_access

SCHEMA = """
CREATE TABLE IF NOT EXISTS galpi_desk(
 slot TEXT PRIMARY KEY, owner TEXT NOT NULL, chat TEXT NOT NULL, source TEXT, base TEXT, turn TEXT,
 name TEXT NOT NULL, touched INTEGER NOT NULL, head TEXT, write_id TEXT, sha TEXT, content BLOB,
 CHECK ((head IS NULL) = (content IS NULL)));
CREATE INDEX IF NOT EXISTS galpi_unsaved ON galpi_desk(owner,touched DESC) WHERE head IS NOT NULL;
CREATE INDEX IF NOT EXISTS draft_digest ON galpi_desk(sha);
CREATE TRIGGER IF NOT EXISTS draft_removed AFTER DELETE ON galpi_desk WHEN old.sha IS NOT NULL BEGIN
 INSERT OR IGNORE INTO retired_objects VALUES ('drafts',old.sha); END;
CREATE TRIGGER IF NOT EXISTS draft_replaced AFTER UPDATE OF sha ON galpi_desk
 WHEN old.sha IS NOT NULL AND new.sha IS NOT old.sha BEGIN
 INSERT OR IGNORE INTO retired_objects VALUES ('drafts',old.sha); END;
CREATE INDEX IF NOT EXISTS galpi_resume ON galpi_desk(owner,chat,touched DESC);
CREATE INDEX IF NOT EXISTS galpi_base ON galpi_desk(owner,base);
CREATE TRIGGER IF NOT EXISTS galpi_drop_desk AFTER DELETE ON chats BEGIN
 DELETE FROM galpi_desk WHERE chat=old.id; END;
CREATE TRIGGER IF NOT EXISTS galpi_drop_draft_source AFTER DELETE ON sources BEGIN
 DELETE FROM galpi_desk WHERE source=old.id OR base=old.id; END;
CREATE TRIGGER IF NOT EXISTS galpi_drop_draft_turn AFTER DELETE ON turns BEGIN
 DELETE FROM galpi_desk WHERE turn=old.id AND source IS NULL;
 UPDATE galpi_desk SET turn=NULL WHERE turn=old.id; END;
"""
CONFLICT = 'editor_draft_conflict'


def _check(ok):
    check(ok, CONFLICT, 409)


def _lock(db):
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')


def _identities(db, rows):
    # Resolve the same canonical editor ID used by a regular open. The slot
    # identifies an unsaved document only until its first formal save.
    from ..backend.store import dump
    bases=list({r["base"] for r in rows if r["base"] and r["version"]})
    known={}
    if bases:
        known={sid:doc or stored or "T"+(series or sid)[1:] for sid,series,stored,doc in db.execute("""
            SELECT e.source,e.series,m.value,v.doc FROM galpi_editions e
            LEFT JOIN settings m ON m.name=('galpi.editor.id.' || e.series)
            LEFT JOIN team_versions v ON v.source=e.source
            WHERE e.source IN (SELECT value FROM json_each(?))""",(dump(bases),))}
    for row in rows:
        if row["version"]:
            row["documentId"]=known.get(row["base"]) or "T"+(row["base"] or row["slot"])[1:]
    return rows


def workspace_drafts(db, owner, *, recent=False, source=None):
    """Return metadata only. Recovery still requires the original chat and exact head."""
    if not isinstance(owner, Member):
        return []
    # Keep the source-specific query indexable even for a long account history.
    predicate = "AND d.base=:source" if source else ""
    limit = "LIMIT 1" if recent or source else ""
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    rows=db.execute("""
        SELECT d.chat,d.slot,d.name,d.source,d.head AS version,d.base,d.turn,d.touched,
               s.version AS edition,CASE WHEN d.source IS NOT NULL THEN coalesce(w.workspace,'')
                   ELSE coalesce(t.workspace,'') END workspace
        FROM galpi_desk d
        JOIN active_chats c ON c.id=d.chat AND c.owner=d.owner
        LEFT JOIN sources s ON d.source=s.id AND d.owner=s.owner
        LEFT JOIN galpi_work_files w ON w.source=s.id
        LEFT JOIN turns t ON t.id=coalesce(d.turn,c.head) AND t.owner=d.owner
        WHERE d.owner=:owner AND d.head IS NOT NULL AND (d.source IS NULL OR s.id IS NOT NULL)
        """ + predicate + " ORDER BY d.touched DESC,d.rowid DESC " + limit,
        dict(owner=owner,source=source))
    return _identities(db,[dict(row) for row in rows])


def list_work(db, owner, chat):
    if not isinstance(owner, Member):
        return []
    # In addition to the last open or saved file, never hide another unsaved copy.
    rows = db.execute("""SELECT d.slot,d.name,d.source,d.head AS version,d.base,d.turn,d.touched,
               s.version AS edition FROM galpi_desk d LEFT JOIN sources s ON d.source=s.id AND d.owner=s.owner
               JOIN active_chats c ON c.id=d.chat AND c.owner=d.owner WHERE d.owner=? AND d.chat=?
               AND (d.head IS NOT NULL OR s.id IS NOT NULL) ORDER BY d.touched DESC,d.rowid DESC""",
                      (owner, ident(chat)))
    return _identities(db,[dict(row) for i, row in enumerate(rows) if i == 0 or row['version']])


def _found(db, s, slot):
    check(isinstance(s.owner, Member))
    return db.execute("""SELECT slot,head,name,source,base,turn,write_id,sha,CASE typeof(content) WHEN 'integer' THEN content ELSE length(content) END AS size
                 FROM galpi_desk WHERE slot=? AND owner=? AND chat=?""",
                      (ident(slot), s.owner, s.chat)).fetchone()


def _base(db, s, doc):
    if doc['source']:
        record(db, s.owner, doc['source'])
    _check(latest(db, s.owner, doc['name'], doc['base']) == doc['base'])


def _matches(row, doc):
    return row and all(row[k] == doc[k] for k in ('source','base','turn','name'))


def attach(db, s, data):
    """First register after approval. Never obtain a new writer token from an existing draft."""
    s.same(data['binding'])
    doc = s.active
    check(isinstance(s.owner, Member) and doc and not doc.get('template') and not s.receipt)
    _lock(db)
    validate_access(db, s)
    if doc.get("slot"):
        verify(db, s, doc)
    else:
        slot = uid('draft')
        if not doc["base"] and s.current["documentId"].startswith("T"):
            slot = ident(s.current["documentId"])
        if doc["source"] and doc["base"]:
            # Reopen of a formal HWPX can share the compare-and-swap slot but
            # can never adopt a pending write without reviewing its bytes.
            old = db.execute("""SELECT slot,head FROM galpi_desk
                WHERE owner=? AND chat=? AND base=?""", (s.owner, s.chat, doc["base"])).fetchone()
            if old:
                _check(old["head"] is None)
                slot = old["slot"]
        db.execute("""INSERT INTO galpi_desk(slot,owner,chat,source,base,turn,name,touched)
            VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(slot) DO UPDATE SET touched=excluded.touched,
              turn=excluded.turn WHERE galpi_desk.owner=excluded.owner AND galpi_desk.chat=excluded.chat
              AND galpi_desk.head IS NULL AND galpi_desk.base=excluded.base""",
                   (slot,s.owner,s.chat,doc['source'],doc['base'],doc['turn'],doc['name'],ms()))
        _check(_matches(_found(db, s, slot), doc))
        doc.update(slot=slot, head=None)
    return dict(slot=doc['slot'], version=doc['head'])


def verify(db, s, doc):
    row = _found(db, s, doc['slot'])
    _check(_matches(row, doc) and row['head'] == doc['head'])
    if doc['head']:
        _base(db, s, doc)
    return row


def guard(db, s):
    """Do not send or approve an obsolete device's working copy as the current one."""
    doc = s.active
    if not isinstance(s.owner, Member) or not doc or doc.get("template"):
        return
    if doc.get("slot"):
        verify(db, s, doc)
    if not doc.get("head"):
        _base(db, s, doc)
    _other(db, s, doc)


def plan(db, s, data, doc, out):
    check(s.active is None and s.current['hostVersion']=='local', 'editor_empty_required', 409)
    choice = exact(data["resume"], "slot version")
    row = _found(db, s, choice['slot'])
    _check(row and row['head']==ident(choice['version']))
    _base(db, s, row)
    for key in ('slot','head','source','base','name','turn'):
        doc[key]=row[key]
    identity=_identities(db,[dict(base=row["base"],slot=row["slot"],version=row["head"])])[0]
    doc["destination"]["documentId"]=identity["documentId"]
    if row["source"]:
        doc["destination"]["hostVersion"]=row["source"]
    doc["file"]=dict(format='hwpx', scope='edit', destination=doc['destination'],
                     sha256=row["sha"], byteLength=row["size"], fileName=row["name"])
    doc["expiresAt"]=ms()+120_000
    if doc["base"]:
        out["versionBase"]=True
    out.update(file=doc["file"], expiresAt=doc["expiresAt"], name=doc["name"],
               recovered=dict(slot=doc['slot'],version=doc['head'],source=doc['source'],turn=doc['turn']))
    s.draft=doc
    s.review=s.permit=s.incoming=None
    return out


def restore_check(db, s, doc):
    row = verify(db, s, doc)
    _check(row['head'] and doc['file']['sha256']==row['sha'] and doc['file']['byteLength']==row['size'])


def download(db, s, data):
    doc=s.draft
    check(doc and doc.get('head') and doc['expiresAt'] > ms() and not s.active
          and doc['operationId']==data['operationId'], 'editor_changed',409)
    s.same(doc['binding'])
    restore_check(db, s, doc)
    row=db.execute("SELECT content FROM galpi_desk WHERE slot=? AND owner=? AND head=?",
                   (doc['slot'], s.owner, doc['head'])).fetchone()
    from ..backend.objects import draft_bytes
    _check(row)
    try:
        raw = draft_bytes(db, row[0], doc['file']['sha256'])
    except (ValueError, OSError):
        _check(False)
        raise
    return Response(raw, media_type="application/octet-stream",
                    headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})


def _hwpx(raw):
    # Native checker runs at actual checked open. No extraction, preview or model processing here.
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            required={'Contents/header.xml','Contents/section0.xml','Contents/content.hpf'}
            return required.issubset(z.namelist())
    except (zipfile.BadZipFile, ValueError):
        return False


def write(bridge, owner, data, raw):
    exact(data, 'sessionId binding slot ifMatch writeId sha256 byteLength')
    check(isinstance(owner, Member))
    nonce=ident(data['writeId'])
    value=digest(raw)
    check(type(data["byteLength"]) is int and len(raw)==data["byteLength"]
          and value==sha(data['sha256']) and _hwpx(raw), 'editor_export',422)
    from ..backend.objects import object_path, staged
    path = object_path(bridge.store.objects, 'drafts', value)
    # A matching file can be reused. Revalidate under the writer lock so GC
    # cannot remove it between verification and the new checkpoint reference.
    from contextlib import nullcontext
    with (nullcontext(None) if path.is_file() else staged(path,raw)) as publish, bridge.store.db() as db:
        _lock(db)
        s=bridge.get(db, data['sessionId'], owner)
        s.same(data['binding'])
        doc=s.active
        check(doc and not s.receipt and not doc.get('template') and doc.get('slot')==ident(data['slot']))
        row=_found(db,s,doc['slot'])
        _check(_matches(row, doc))
        if row['write_id']==nonce:
            _check(row['sha']==value and doc['head']==row['head'])
            return dict(version=row['head'], sha256=value, writeId=nonce)
        _check(row['head']==data['ifMatch']==doc['head'])
        check(s.released == s.current, 'editor_export', 409)
        _base(db,s,doc)
        _other(db,s,doc)
        personal_write(db,doc["base"])
        if publish is not None:
            publish()
        else:
            try:
                reusable=path.read_bytes()==raw
            except FileNotFoundError:
                reusable=False
            if not reusable:
                with staged(path,raw) as repair:
                    repair()
        new=uid("checkpoint")
        changed=db.execute("""UPDATE galpi_desk SET content=?,sha=?,head=?,write_id=?,touched=?
                   WHERE slot=? AND owner=? AND chat=? AND head IS ?""",
                   (len(raw),value,new,nonce,ms(),row["slot"],owner,s.chat,data['ifMatch']))
        _check(changed.rowcount==1)
        if not getattr(bridge,'distributed',False):
            db.commit()
        doc['head']=new
        s.released=None
        return dict(version=new, sha256=value, writeId=nonce)


def personal_write(db, base):
    if base and db.execute("SELECT 1 FROM sqlite_master WHERE name='team_rooms'").fetchone():
        check(not db.execute("""SELECT 1 FROM team_versions v JOIN team_rooms r ON r.doc=v.doc
                                WHERE v.source=?""",(base,)).fetchone(),"editor_live_conflict",409)


def _other(db,s,doc):
    if doc['base']:
        _check(not db.execute("""SELECT 1 FROM galpi_desk WHERE base=? AND owner=?
                AND head IS NOT NULL AND slot<>?""", (doc["base"],s.owner,doc.get("slot",""))).fetchone())


def current(db, s, doc):
    from fastapi import HTTPException
    try:
        guard(db, s)
    except HTTPException as exc:
        if exc.detail != CONFLICT:
            raise
        return False
    return True


def saved(db, s, doc, sid, name):
    """Run within the formal source/edition transaction. Other windows cannot silently rebase."""
    if not isinstance(s.owner,Member):
        return
    personal_write(db,doc['base'])
    _other(db,s,doc)
    if not doc.get("slot"):
        return
    verify(db, s, doc)
    changed=db.execute("""UPDATE galpi_desk SET source=?,base=?,name=?,head=NULL,content=NULL,sha=NULL,
           write_id=NULL,touched=? WHERE slot=? AND owner=? AND chat=? AND head IS ?""",
           (sid,sid,name,ms(),doc['slot'],s.owner,s.chat,doc['head']))
    _check(changed.rowcount==1)


def recover_rejected(bridge, owner, meta, raw):
    """Preserve a rejected export outside the shared series and its writer locks."""
    if not isinstance(owner, Member) or not _hwpx(raw):
        return False
    from ..backend.objects import object_path, staged
    value = digest(raw)
    path = object_path(bridge.store.objects, "drafts", value)
    with bridge.store.db() as db:
        _lock(db)
        s = bridge.get(db, meta["sessionId"], owner)
        s.same(meta["binding"])
        validate_access(db, s)
        doc = s.active
        if not doc or not doc.get("base") or s.receipt or doc.get("template"):
            return False
        record(db, owner, doc["base"])
        if not path.exists() or digest(path.read_bytes()) != value:
            with staged(path, raw) as publish:
                publish()
        if not db.execute("""SELECT 1 FROM galpi_desk WHERE owner=? AND chat=?
                AND sha=? AND source=? AND base IS NULL AND head IS NOT NULL""", (owner, s.chat, value, doc["base"])).fetchone():
            slot = uid("draft")
            name = doc["name"].rsplit(".", 1)[0][:155] + " (개인 복구 " + slot[-12:] + ").hwpx"
            db.execute("""INSERT INTO galpi_desk(slot,owner,chat,source,name,touched,head,sha,content)
                          VALUES(?,?,?,?,?,?,?,?,?)""",
                       (slot, owner, s.chat, doc["base"], name, ms(), uid("checkpoint"), value, len(raw)))
    return True
