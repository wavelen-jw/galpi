"""Account working copies. Never index or grant a draft by virtue of a backup."""
from datetime import datetime, timedelta, timezone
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
CREATE TABLE IF NOT EXISTS galpi_desk_places(
 slot TEXT PRIMARY KEY, owner TEXT NOT NULL, head TEXT NOT NULL, place TEXT, scope TEXT);
CREATE INDEX IF NOT EXISTS desk_places_owner ON galpi_desk_places(owner);
CREATE TRIGGER IF NOT EXISTS draft_location_drop AFTER DELETE ON galpi_desk BEGIN
 DELETE FROM galpi_desk_places WHERE slot=old.slot; END;
CREATE TRIGGER IF NOT EXISTS draft_location_clear AFTER UPDATE OF head ON galpi_desk WHEN new.head IS NULL BEGIN
 DELETE FROM galpi_desk_places WHERE slot=old.slot; END;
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


def _private(row):
    # Opening a binary HWP or an earlier edition also has a source but no base.
    # Recognize legacy recoveries by the exact suffix generated for their slot.
    slot=row["slot"]
    return row["source"] and not row["base"] and (
        slot.startswith("recovery") or row["name"].endswith(f" (개인 복구 {slot[-12:]}).hwpx"))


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
        original=row.pop("original",None)
        if original and _private(row):
            row["originalName"]=original
        if row["version"]:
            row["documentId"]=known.get(row["base"]) or "T"+(row["base"] or row["slot"])[1:]
    return rows


def workspace_drafts(db, owner, *, recent=False, source=None, slot=None):
    """Return metadata only. Recovery still requires the original chat and exact head."""
    # Only absence requests a list. A missing identifier in a scoped recovery
    # request must not broaden it into a query for every saved draft.
    if not isinstance(owner, Member) or source == "" or slot == "":
        return []
    # Fixed predicates keep the column comparisons indexable. The DB adapter
    # maps the unbounded limit to ALL for PostgreSQL.
    rows=db.execute("""
        SELECT d.chat,d.slot,d.name,d.source,d.head AS version,d.base,d.turn,d.touched,
               s.version AS edition,s.name AS original,CASE WHEN d.base IS NOT NULL THEN coalesce(w.workspace,'')
                   ELSE p.place END workspace
        FROM galpi_desk d
        JOIN active_chats c ON c.id=d.chat AND c.owner=d.owner
        LEFT JOIN sources s ON d.source=s.id AND d.owner=s.owner
        LEFT JOIN galpi_work_files w ON w.source=s.id
        LEFT JOIN galpi_desk_places p ON p.slot=d.slot AND p.owner=d.owner AND p.head=d.head
        WHERE d.owner=? AND d.head IS NOT NULL AND (d.source IS NULL OR s.id IS NOT NULL)
          AND (?=0 OR d.base=?) AND (?=0 OR d.slot=?)
        ORDER BY d.touched DESC,d.rowid DESC LIMIT ?""",
        (owner, source is not None, source, slot is not None, slot,
         1 if recent or source is not None else -1))
    return _identities(db,[dict(row) for row in rows])


def discard_drafts(db, owner, items):
    """Atomically discard only the listed working heads, retaining formal sources."""
    check(isinstance(owner, Member), "editor_account", 403)
    check(type(items) is list and 1 <= len(items) <= 100, "editor_shape", 422)
    heads = {}
    for raw in items:
        item = exact(raw, "slot version")
        slot = ident(item["slot"])
        check(slot not in heads, "editor_shape", 422)
        heads[slot] = ident(item["version"])
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    for slot, version in sorted(heads.items()):
        _check(workspace_drafts(db, owner, slot=slot))
        changed = db.execute("""UPDATE galpi_desk SET content=NULL,sha=NULL,head=NULL,write_id=NULL
            WHERE owner=? AND slot=? AND head=?""", (owner, slot, version))
        _check(changed.rowcount == 1)
    return dict(discarded=len(heads))


def list_work(db, owner, chat):
    if not isinstance(owner, Member):
        return []
    # In addition to the last open or saved file, never hide another unsaved copy.
    rows = db.execute("""SELECT d.slot,d.name,d.source,d.head AS version,d.base,d.turn,d.touched,
               s.version AS edition,s.name AS original FROM galpi_desk d LEFT JOIN sources s ON d.source=s.id AND d.owner=s.owner
               JOIN active_chats c ON c.id=d.chat AND c.owner=d.owner WHERE d.owner=? AND d.chat=?
               AND (d.head IS NOT NULL OR s.id IS NOT NULL) ORDER BY d.touched DESC,d.rowid DESC""",
                      (owner, ident(chat)))
    return _identities(db,[dict(row) for i, row in enumerate(rows) if i == 0 or row['version']])


def _found(db, s, slot):
    check(isinstance(s.owner, Member))
    return db.execute("""SELECT slot,head,name,source,base,turn,touched,write_id,sha,content AS size
                 FROM galpi_desk WHERE slot=? AND owner=? AND chat=?""",
                      (ident(slot), s.owner, s.chat)).fetchone()


def _base(db, s, doc):
    source=record(db,s.owner,doc['source']) if doc['source'] else None
    _check(latest(db, s.owner, doc['name'], doc['base']) == doc['base'])
    return source


def _matches(row, doc):
    return row and all(row[k] == doc[k] for k in ('source','base','turn','name'))


def _available(db, owner, name):
    """An explicit empty string means unrestricted/default. None always requires review."""
    from fastapi import HTTPException
    from ..workspace import require_workspace
    if not isinstance(name, str) or len(name)>200 or "\x00" in name:
        return None
    try:
        require_workspace(db,owner,name)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        return None
    return name


def _location(db, s, row, *, fallback_scope=None):
    from ..workspace import linked
    saved=db.execute("""SELECT place,scope FROM galpi_desk_places WHERE slot=? AND owner=? AND head=?""",
                     (row["slot"],s.owner,row["head"])).fetchone()
    place,scope=saved if saved else (None,fallback_scope)
    if row["base"]:
        place=linked(db,row["base"])
    elif not saved and _private(row):
        # Pre-upgrade recoveries had no location row. A retired field in an
        # existing row must stay null until an explicit user selection.
        place=linked(db,row["source"])
    current=db.execute("""SELECT t.workspace FROM active_chats c JOIN turns t ON t.id=c.head AND t.owner=c.owner
                          WHERE c.id=? AND c.owner=?""",(s.chat,s.owner)).fetchone()
    if current:
        scope=current[0]
    return dict(place=_available(db,s.owner,place),scope=_available(db,s.owner,scope))


def _remember(db, s, slot, head, context, *, reselected=False):
    if context is None:
        db.execute("DELETE FROM galpi_desk_places WHERE slot=? AND owner=?",(slot,s.owner))
        return
    exact(context,"place scope")
    place=_available(db,s.owner,context["place"])
    scope=_available(db,s.owner,context["scope"])
    # Another tab may have deleted a workspace and created a new one with the same
    # name. An autosave must not revive a retired field, even when the name exists.
    db.execute("""INSERT INTO galpi_desk_places(slot,owner,head,place,scope) VALUES(?,?,?,?,?)
                  ON CONFLICT(slot) DO UPDATE SET head=excluded.head,
                   place=CASE WHEN ?=1 OR galpi_desk_places.place IS NOT NULL THEN excluded.place END,
                   scope=CASE WHEN ?=1 OR galpi_desk_places.scope IS NOT NULL THEN excluded.scope END
                  WHERE galpi_desk_places.owner=excluded.owner""",
               (slot,s.owner,head,place,scope,int(reselected),int(reselected)))


def change_scope(db, s, data):
    """Changing an unsent chat's scope updates only metadata of the exact working copy."""
    exact(data,"sessionId binding slot ifMatch scope previous")
    s.same(data['binding'])
    doc=s.active
    check(doc and not s.receipt and not doc.get("template") and doc.get("slot")==ident(data["slot"]))
    _lock(db)
    validate_access(db,s)
    row=verify(db,s,doc)
    _check(row["head"]==ident(data["ifMatch"]))
    context=_location(db,s,row)
    _check(context["scope"] is not None and context["scope"]==data["previous"] and
           not db.execute("SELECT 1 FROM active_chats WHERE id=? AND owner=? AND head IS NOT NULL",
                          (s.chat,s.owner)).fetchone())
    scope=_available(db,s.owner,data["scope"])
    _check(scope is not None)
    _remember(db,s,row["slot"],row["head"],dict(context,scope=scope))
    return {"version":row["head"],"scope":scope}


def attach(db, s, data):
    """First register after approval. Never obtain a new writer token from an existing draft."""
    s.same(data['binding'])
    doc = s.active
    check(isinstance(s.owner, Member) and doc and not doc.get('template') and not s.receipt)
    _lock(db)
    validate_access(db, s)
    if doc.get("slot"):
        verify(db, s, doc)
        if doc.get("reselected"):
            restore_check(db,s,doc)
            _remember(db,s,doc["slot"],doc["head"],doc.pop("reselected"),reselected=True)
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


def _verify_slot(db, s, doc):
    row = _found(db, s, doc['slot'])
    _check(_matches(row, doc) and row['head'] == doc['head'])
    return row


def verify(db, s, doc):
    row = _verify_slot(db, s, doc)
    if doc['head']:
        _base(db, s, doc)
    return row


def guard(db, s, *, turn_store=None):
    """Do not send or approve an obsolete device's working copy as the current one."""
    doc = s.active
    if not isinstance(s.owner, Member) or not doc or doc.get("template"):
        return
    if doc.get("slot"):
        _verify_slot(db, s, doc)
    if db.scoped and s.source:
        from fastapi import HTTPException
        from ..editions import editor_source_current
        from ..workspace import check_file
        if turn_store is None or s.source != turn_store.editor_checkpoint:
            raise HTTPException(409, CONFLICT)
        if turn_store.workspace_links:
            check_file(db, s.source, turn_store.search_spaces)
        _check(editor_source_current(db, s.owner, s.source, doc['base'], doc['name']))
    else:
        _base(db, s, doc)
    _other(db, s, doc)


def plan(db, s, data, doc, out):
    check(s.active is None and s.current['hostVersion']=='local', 'editor_empty_required', 409)
    choice = exact(data["resume"], "slot version")
    row = _found(db, s, choice['slot'])
    _check(row and row['head']==ident(choice['version']))
    source=_base(db, s, row)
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
    doc["location"]=_location(db,s,row)
    out.update(file=doc["file"], expiresAt=doc["expiresAt"], name=doc["name"],
               recovered=dict(slot=doc['slot'],version=doc['head'],source=doc['source'],turn=doc['turn'],
                              touched=row["touched"],location=doc["location"]))
    if source is not None and _private(row):
        out["recovered"].update(originalName=source["name"],edition=source["version"])
    s.draft=doc
    s.review=s.permit=s.incoming=None
    return out


def restore_check(db, s, doc):
    row = verify(db, s, doc)
    _check(row['head'] and doc['file']['sha256']==row['sha'] and doc['file']['byteLength']==row['size'])
    _check(doc.get("location")==_location(db,s,row))
    if doc.get("reselected"):
        for name in doc["reselected"].values():
            _check(_available(db,s.owner,name) is not None)


def confirm_location(db, s, context):
    """Only missing values can be chosen. Write after confirmed open at attach()."""
    doc=s.draft
    restore_check(db,s,doc)
    if context is not None:
        exact(context,"place scope")
        for key,name in context.items():
            prior=doc["location"][key]
            _check((prior is None or prior==name) and _available(db,s.owner,name) is not None)
        if context != doc["location"]:
            doc["reselected"]=context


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
    has_context=isinstance(data,dict) and "context" in data
    context=exact(data["context"],"place scope") if has_context else None
    # Older hosts always issue an ordinary draft. A new host may propose
    # retiring its OWN draft, but only a byte-identical formal file qualifies.
    identical = isinstance(data, dict) and data.get("unchanged") is True
    exact(data, 'sessionId binding slot ifMatch writeId sha256 byteLength'
          + (' unchanged' if identical else '') + (' context' if has_context else ''))
    check(isinstance(owner, Member))
    nonce=ident(data['writeId'])
    value=digest(raw)
    check(type(data["byteLength"]) is int and len(raw)==data["byteLength"]
          and value==sha(data['sha256']) and _hwpx(raw), 'editor_export',422)
    from ..backend.objects import object_path, require_draft_volume, staged
    require_draft_volume(bridge.store)
    path = object_path(bridge.store.objects, 'drafts', value)
    # A matching file can be reused. Revalidate under the writer lock so GC
    # cannot remove it between verification and the new checkpoint reference.
    from contextlib import nullcontext
    with (nullcontext(None) if path.is_file() else staged(path,raw)) as publish, bridge.store.db() as db:
        _lock(db)
        require_draft_volume(bridge.store)
        s=bridge.get(db, data['sessionId'], owner)
        s.same(data['binding'])
        doc=s.active
        check(doc and not s.receipt and not doc.get('template') and doc.get('slot')==ident(data['slot']))
        row=_found(db,s,doc['slot'])
        _check(_matches(row, doc))
        if identical:
            _check(doc["source"] and doc["source"] == doc["base"] == s.current["hostVersion"])
            _check(record(db, owner, doc["source"])["hash"] == value)
            _check((bridge.store.file_dir/value).read_bytes() == raw)
            validate_access(db, s)
            if row["write_id"] == nonce:
                _check(row["head"] is None and doc["head"] is None)
                return dict(version=None, unchanged=True, sha256=value, writeId=nonce)
        if row['write_id']==nonce:
            _check(row['sha']==value and doc['head']==row['head'])
            return dict(version=row['head'], sha256=value, writeId=nonce)
        _check(row['head']==data['ifMatch']==doc['head'])
        check(s.released == s.current, 'editor_export', 409)
        _base(db,s,doc)
        _other(db,s,doc)
        personal_write(db,doc["base"])
        if identical:
            # Same slot, principal, current binding, approved source and exact
            # predecessor as a normal checkpoint. Never write a formal version.
            changed=db.execute("""UPDATE galpi_desk SET content=NULL,sha=NULL,head=NULL,write_id=?,touched=?
                WHERE slot=? AND owner=? AND chat=? AND head IS ?""",
                (nonce,ms(),row["slot"],owner,s.chat,data["ifMatch"]))
            _check(changed.rowcount == 1)
            if not getattr(bridge, "distributed", False):
                db.commit()
            doc["head"]=None
            s.released=None
            return dict(version=None, unchanged=True, sha256=value, writeId=nonce)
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
        require_draft_volume(bridge.store)
        new=uid("checkpoint")
        changed=db.execute("""UPDATE galpi_desk SET content=?,sha=?,head=?,write_id=?,touched=?
                   WHERE slot=? AND owner=? AND chat=? AND head IS ?""",
                   (len(raw),value,new,nonce,ms(),row["slot"],owner,s.chat,data['ifMatch']))
        _check(changed.rowcount==1)
        _remember(db,s,row["slot"],new,context)
        if not getattr(bridge,'distributed',False):
            db.commit()
        doc['head']=new
        s.released=None
        return dict(version=new, sha256=value, writeId=nonce)


def personal_write(db, base):
    if base and db.execute("SELECT 1 WHERE to_regclass('team_rooms') IS NOT NULL").fetchone():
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


def saved(db, s, doc, sid, name, *, independent=False):
    """Run within the formal source/edition transaction. Other windows cannot silently rebase."""
    if not isinstance(s.owner,Member):
        return
    if not independent:
        personal_write(db,doc["base"])
    _other(db,s,doc)
    if not doc.get("slot"):
        return
    verify(db, s, doc)
    changed=db.execute("""UPDATE galpi_desk SET source=?,base=?,name=?,head=NULL,content=NULL,sha=NULL,
           write_id=NULL,touched=? WHERE slot=? AND owner=? AND chat=? AND head IS ?""",
           (sid,sid,name,ms(),doc['slot'],s.owner,s.chat,doc['head']))
    _check(changed.rowcount==1)


def _recovery_name(db, owner, original, touched):
    stamp=datetime.fromtimestamp(touched/1000,timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H시%M분%S초")
    stem=original["name"].rsplit(".",1)[0]
    # A detached slot must never open as a new edition of an existing file.
    index=1
    while True:
        number=f" {index}" if index>1 else ""
        suffix=f" (개인 복구 v{original['version']} · {stamp}){number}.hwpx"
        name=stem[:200-len(suffix)]+suffix
        if not db.execute("""SELECT 1 FROM sources WHERE owner=? AND name=?
                          UNION ALL SELECT 1 FROM galpi_desk WHERE owner=? AND name=? AND head IS NOT NULL LIMIT 1""",
                          (owner,name,owner,name)).fetchone():
            return name
        index+=1


def recover_rejected(bridge, owner, meta, raw):
    """Preserve a rejected export outside the shared series and its writer locks."""
    if not isinstance(owner, Member) or not _hwpx(raw):
        return False
    from ..backend.objects import object_path, require_draft_volume, staged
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
        _check(doc["source"]==doc["base"]==s.current["hostVersion"])
        original=record(db, owner, doc["base"])
        require_draft_volume(bridge.store)
        if not path.exists() or digest(path.read_bytes()) != value:
            with staged(path, raw) as publish:
                publish()
        require_draft_volume(bridge.store)
        matches=db.execute("""SELECT slot,name,source,base FROM galpi_desk WHERE owner=? AND chat=?
                AND sha=? AND source=? AND base IS NULL AND head IS NOT NULL ORDER BY touched DESC,rowid DESC""",
                (owner,s.chat,value,doc["base"]))
        slot=next((r["slot"] for r in matches if _private(r)),None)
        if not slot:
            slot,head,touched=uid("recovery"),uid("checkpoint"),ms()
            name=_recovery_name(db,owner,original,touched)
            # The file's location and an existing chat's scope are authoritative.
            # Only an unsent chat may need the host's current search setting.
            location=_location(db,s,{"slot":None,"head":None,**doc},
                               fallback_scope=meta.get("context",{}).get("scope"))
            db.execute("""INSERT INTO galpi_desk(slot,owner,chat,source,name,touched,head,sha,content)
                          VALUES(?,?,?,?,?,?,?,?,?)""",
                       (slot,owner,s.chat,doc["base"],name,touched,head,value,len(raw)))
            _remember(db,s,slot,head,location)
        # Resolve the exact committed copy, never the account's most recent draft.
        recovery,=workspace_drafts(db,owner,slot=slot)
        return recovery
