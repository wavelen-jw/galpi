"""Bind a server-owned plan, the actual SDK review and a separate user action."""
from pathlib import Path
from fastapi import HTTPException
import re
import json
import secrets

from galpi.backend.store import digest, uid
from .policy import WRITE, check, exact, fingerprint, ident, ms, record, sha

EDITOR_BYTES = 30 * 1024 * 1024  # Host API 1.0 file transfer limit

def _suggestion(value):
    """Validate the filename suggestion, including requests from older hosts."""
    text=value.strip()[:384]
    if (re.search(r"[|｜@]|(?:\d[().\s-]*){9}|https?://|주민등록번호|계좌번호|비밀번호|"
                  r"(?:성명|연락처|전화번호|주소|사번)\s*[:：]",text,re.I) or
            re.match(r"^(?:[-*+]\s|[□■○●•※>\x60]|(?:\d+[.)]|\(\d+\))\s)",text)):
        return ""
    text=re.sub(r"\.hwpx?$","",text,flags=re.I)
    name=" ".join(re.sub(r"[^\w .()_-]+"," ",text).split()).strip(" ._-")[:55].rstrip(" ._-")
    if not any(c.isalnum() for c in name) or re.match(r"^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)",name,re.I):
        return ""
    return name


def answer(store, db, s, tid, *, for_edit=False, reading=False):
    row = db.execute("SELECT head FROM active_chats WHERE id=? AND owner=?", (s.chat,s.owner)).fetchone()
    check(row and tid, 'editor_no_answer',404)
    turn = next((t for t in store.history(db,s.owner,row[0]) if t['id']==tid),None)
    if not turn:
        raise HTTPException(404, "editor_no_answer")
    check(turn["status"]=='completed' and turn['answer'].strip()
          and not db.execute("SELECT 1 FROM withheld WHERE owner=? AND turn=?",(s.owner,tid)).fetchone(),
          "editor_no_answer",404)
    if turn["epoch"] == -2:
        from ..file_access import editor_allowed
        check(editor_allowed(db,s.owner,tid), "editor_reference_changed")
    if reading:
        receipts = json.loads(turn["receipts"] or "[]")
        methods = [r["writingSkill"] for r in receipts if r.get("writingSkill")]
        check(len(methods) == 1 and methods[0].get("style") == "spoken"
              and methods[0].get("delivery") not in ("multiple", "revision")
              and not any(r.get("writingSkills") or r.get("writingUnavailable") for r in receipts),
              "editor_writing_selection", 422)
    if for_edit:
        check(not any(r.get('documentMode') == 'ask' and not r.get('memoReview')
                      for r in json.loads(turn['receipts'] or '[]')), 'editor_selection', 409)
    return turn['answer']

def plugin_grant(db, s, plugins, run):
    """Only the member host knows the run. Never send an editor capability to an app."""
    from ..shared import Member
    check(plugins and isinstance(s.owner, Member) and s.web_session and type(run) is str
          and run.isascii() and 0 < len(run) <= 128)
    plugins.authorize_document(db, s.owner.rsplit("-", 1)[-1], run, s.web_session)
    return digest(run.encode())


def plugin_pin(db, s, plugins, data):
    from . import checkpoints
    exact(data, "sessionId binding plugin snapshot hash")
    s.same(data["binding"])
    check(s.active and not s.active.get("template") and not (s.receipt or s.review)
          and "readSelection" in s.observed, "editor_selection", 409)
    run = plugin_grant(db, s, plugins, data["plugin"])
    checkpoints.guard(db, s)
    snap = snapshot(s, data["snapshot"])
    s.edit = dict(turn=None, plugin=run, replacementHash=sha(data["hash"]), binding=s.current,
                  targetId=snap["targetId"], sourceSha256=snap["sourceSha256"],
                  formatDigest=snap["formatDigest"], expiresAt=snap["expiresAt"])
    s.observed.discard("previewEdits")
    return {"ok": True}


def plan(store, db, s, data, plugins=None):
    s.same(data['binding'])
    kind=data['kind']
    check(kind in ('create','open'))
    from ..shared import Member, series
    dest={'documentId':uid('T' if isinstance(s.owner,Member) else 'doc'), 'workingCopyId':uid('work'), 'hostVersion':uid('new')}
    op=uid('op')
    p: dict = dict(binding=s.current, kind=kind, destination=dest, when=ms(), operationId=op,
           base=None, source=None, turn=None)
    out: dict = {'destination':dest,'operationId':op}
    if kind=='open' and 'resume' in data:
        from . import checkpoints
        return checkpoints.plan(db,s,data,p,out)
    if kind=='create' and (data.get("blank") is True or "plugin" in data):
        check(s.connected and not (s.active or s.incoming or s.draft or s.review or s.permit)
              and s.current["hostVersion"]=="local", "editor_empty_required", 409)
        if "plugin" in data:
            exact(data, "sessionId binding kind plugin title")
            check(type(data["title"]) is str and len(data["title"]) <= 128, "editor_filename", 422)
            p["plugin"] = plugin_grant(db, s, plugins, data["plugin"])
            title = _suggestion(data["title"]) or "새 문서"
        else:
            exact(data, "sessionId binding kind blank")
            title="새 문서"
            p["blank"]=True
    elif kind=='create':
        p['turn']=ident(data['turn'])
        text=answer(store,db,s,p['turn'])
        check(len(text.encode())<=524288,"editor_too_long",413)
        check(sha(data['hash'])==digest(text.encode()),"editor_changed",409)
        p['hash']=data['hash']
        heading=text.strip().splitlines()[0]
        title=_suggestion(heading.lstrip("# ").replace("**","")) if heading.startswith("#") or "\n" in text.strip() else ""
        if 'presentation' in data:
            from .context import REPORT_STYLE
            fmt=exact(data['presentation'], 'style title')
            check(fmt['style'] in (REPORT_STYLE, 'press-release-v1', 'document-v1')
                  and type(fmt['title']) is str and 0<len(fmt['title'])<=128)
            # Only suggest a file name. The original turn and the prepared HWPX
            # are still pinned independently by the two existing SHA-256 checks.
            title=_suggestion(fmt['title'])
            p['presentation']=fmt['style']
        if not title:
            chat=db.execute("SELECT title FROM active_chats WHERE id=? AND owner=?",(s.chat,s.owner)).fetchone()
            title=(_suggestion(chat[0]) if chat and chat[0] and chat[0]!="새 대화" else "") or "새 문서"
    elif data.get("sharedForm") is True:
        from .skill_form import plan_open
        raw, out["mapping"] = plan_open(store, db, s, data, p)
        title = _suggestion(data["title"]) or "공유 서식 사본"
        out["file"] = p["file"] = dict(format="hwpx", scope="edit", sha256=digest(raw),
                                         byteLength=len(raw), destination=dest)
        out["template"] = p["template"]
        out["expiresAt"] = p["expiresAt"] = ms()+180_000
    elif data.get("reading") is True:
        from .reading import build
        exact(data, "sessionId binding kind reading turn hash title")
        check(type(data["title"]) is str and len(data["title"]) <= 128, "editor_filename", 422)
        title = _suggestion(data["title"]) or "말씀자료"
        p.update(reading=True, turn=ident(data["turn"]), hash=sha(data["hash"]))
        raw = build(store, db, s, p)
        out["file"] = p["file"] = dict(format="hwpx", scope="edit", sha256=digest(raw),
                                         byteLength=len(raw), destination=dest)
        out["reading"] = True
        out["expiresAt"] = p["expiresAt"] = ms()+180_000
    else:
        row=record(db,s.owner,ident(data['source']))
        ext=Path(row['name']).suffix.lower().lstrip('.')
        check(ext in ('hwp','hwpx'),"editor_format",422)
        file=store.file_dir/row['hash']
        readonly = data.get("readonly") is True
        if readonly:
            exact(data, "sessionId binding kind source readonly")
        meta: dict = dict(format=ext,scope='readonly' if readonly else 'edit',sha256=row['hash'],byteLength=file.stat().st_size,
                  fileName=row["name"],destination=dest)
        check(0<meta['byteLength']<=EDITOR_BYTES,'editor_size',413)
        p['source']=dest['hostVersion']=row['id']
        p['file']=meta
        link=db.execute('SELECT turn FROM galpi_file_links WHERE source=? AND chat=?',
                        (row['id'],s.chat)).fetchone()
        p['turn']=link[0] if link else None
        title=Path(row['name']).stem
        # Opening an old edition or a binary HWP always starts a separate HWPX lineage.
        from ..shared import latest as latest_edition
        latest=latest_edition(db,s.owner,row["name"],row["id"])
        if "template" in data:
            from . import templates
            from ..workspace import label
            check(ext=="hwpx" and type(data.get("workspace")) is str, "editor_template",422)
            p.update(template=ident(data["template"]),scope=label(data["workspace"]),turn=None)
            if data.get("fill") is True and isinstance(data.get("layoutMap"), dict):
                p["through"] = data["layoutMap"].get("through")
            method = templates.validate(db,s,p)
            if "turn" in data:
                p["turn"]=ident(data["turn"])
                p["hash"]=sha(data["hash"])
                check(digest(answer(store,db,s,p["turn"]).encode())==p["hash"],"editor_changed",409)
            if data.get("fill") is True:
                from .template_fill import build
                check(method in ("document", "document-grid") and p["turn"], "editor_template", 422)
                p["originalHash"] = row["hash"]
                if "layoutMap" in data:
                    from .layout_map import validate
                    layout = data["layoutMap"]
                    validate(store, db, s.owner, layout)
                    check(layout["handle"] == p["template"] and layout["sha256"] == row["hash"])
                    p["flattenField"] = layout.get("flattenField", False)
                    p["fitPlacement"] = layout.get("fitPlacement", False)
                    p["clearOtherText"] = layout.get("clearOtherText", False)
                    p["slots"] = layout["slots"]
                    p["properties"] = layout.get("properties", {})
                raw, out["mapping"] = build(store, db, s, p)
                meta.update(sha256=digest(raw), byteLength=len(raw))
            title=title[:42]+" - 사본"
            out["template"]=p["template"]
        elif not readonly and ext=='hwpx' and latest==row['id']:
            p['base']=row['id']
        out['file']=meta
        # The displayed edition belongs to this source, even if saving the
        # opened document must start a new lineage with a different name.
        out['sourceEdition']=row['version']
        out['expiresAt']=p['expiresAt']=ms()+180_000
    title=re.sub(r'[^\w가-힣 .()_-]', '', title).strip(' .')[:55] or '한글 문서'
    if p['base']:
        p['name']=row['name']
        if isinstance(s.owner,Member):
            from ..sharing import editor_id
            existing=db.execute("SELECT doc FROM team_versions WHERE source=?", (p["base"],)).fetchone() if getattr(store,"workspace_links",False) else None
            dest["documentId"]=existing[0] if existing else editor_id(db,series(db,p["base"])[0] or p["base"])
            out["versionBase"]=True
    else:
        name=title+'.hwpx'
        if db.execute("SELECT 1 FROM sources WHERE owner=? AND name=?",(s.owner,name)).fetchone():
            name=f"{title} - {op[2:9]}.hwpx"
        p['name']=name
    if p.get("reading") or p.get("sharedForm"):
        p["file"]["fileName"] = p["name"]
    out['name']=p['name']
    s.clear_form()
    s.draft=p
    s.review=s.permit=s.incoming=None
    s.observed.discard('prepareDocument')
    return out

def question_cells(block, text):
    """One physical cell per LF-delimited value, including empty cells."""
    lines = text.split("\n")
    check(type(block) is list and 1 <= len(block) == len(lines) <= 64, "editor_selection", 422)
    cells = []
    for box, line in zip(block, lines):
        exact(box, "row column rowSpan columnSpan")
        check(all(type(n) is int and 1 <= n <= 65535 for n in box.values()), "editor_selection", 422)
        r, c = box["row"], box["column"]
        for prior in cells:
            y, x = prior["row"], prior["column"]
            check((y, x) < (r, c) and
                  (y + prior["rowSpan"] <= r or x + prior["columnSpan"] <= c or c + box["columnSpan"] <= x),
                  "editor_selection", 422)
        cells.append(dict(box, text=line))
    return cells

def snapshot(s,value):
    snap=exact(value,'snapshotId targetId binding selectionRevision expiresAt start end sourceSha256 formatDigest')
    ident(snap['snapshotId'])
    ident(snap['targetId'])
    sha(snap['formatDigest'])
    check(all(type(snap[k]) is int and 0<=snap[k]<2**53 for k in ('start','end','selectionRevision'))
          and snap['start']<snap['end'],'editor_selection',409)
    s.same(snap['binding'])
    check(type(snap['expiresAt']) is int
          and ms()<snap['expiresAt']<=ms()+300_000+5000, 'editor_changed',409)
    return snap

def for_model(store, db, s, rid, params, destination, workspace):
    """Auth, scope and version checks run in the transaction creating the chat turn."""
    d=params.onedit
    mode=d['mode']
    s.same(d['binding'])
    check(mode in ('ask','edit','file','form','working') and s.active)
    origin=dict(state='working_copy')
    if s.source:
        check(s.source not in getattr(store,"blocked",()), "previous_private", 403)
        source=record(db,s.owner,s.source)
        access=source['approved']
        origin['based_on_version']=source['version']
        if access is None and s.source in params.files and getattr(params, "use_attached", False):
            access=1  # Explicit attachment grant for this send, not for the whole library.
        if access==1:
            origin['saved_source']=s.source
        # Sending only the pinned selection must not grant access to the full file.
        check(access==1 or (access is None and mode in ('ask','edit','form','working')), 'editor_file_permission')
    if s.active['turn'] and (not s.source or mode=='working'):
        # An old answer may still be displayed, but an access change invalidates
        # permission to treat its contents as a new external-model selection.
        allowed=store.admitted(db,s.owner,params.parent,s.epoch,destination,workspace)
        linked=any(t['id']==s.active['turn'] and t['access'] in ('raw','visible','shared') for t in allowed)
        check(linked or s.source,'editor_access_changed')
        if linked:
            origin['created_from_turn']=s.active['turn']
    if mode=='working':
        from .working import linked as view
        check(not params.web and s.source not in params.files and not s.receipt)
        previous = s.edit
        result = view(s,rid,d,origin)
        working_data = result["data"]
        if not isinstance(working_data, dict):
            raise ValueError("invalid_document_context")
        # Only counts and positions from the same working copy, never old text or handles.
        if (previous and previous.get("scope") and previous["binding"] == s.current
                and previous["turn"] == params.parent and previous["expiresAt"] > ms()
                and any(t["id"] == params.parent and t["access"] in ("raw","visible","shared")
                        for t in store.admitted(db,s.owner,params.parent,s.epoch,destination,workspace))
                and db.execute("SELECT 1 FROM turns WHERE id=? AND owner=? AND status='completed'",
                               (params.parent, s.owner)).fetchone()):
            working_data["previous_scope"] = previous["scope"]
        return result
    if mode=='form':
        exact(d,'sessionId mode binding scanId transfer')
        scan=s.form
        check(scan and scan.complete and d['scanId']==scan.scan_id and not scan.turn
              and d['transfer'] is True and s.source not in params.files,'form_stale',409)
        scan.live(s)
        check(any(v['editable'] for _,v in scan.targets.values()),'form_no_targets',422)
        scan.turn=rid
        return dict(mode=mode,data=scan.model_data(),_scan=scan,_session=s)
    if mode=='file':
        exact(d,'sessionId mode binding')
        check(s.source and s.source in params.files and s.current['hostVersion']==s.source)
        return dict(mode=mode,data={'source':s.source})
    fields='sessionId mode binding snapshot text transfer'
    if mode == "edit" and d.get("autoSelection") is True:
        fields += " autoSelection"
    if mode == "ask" and "memoBatch" in d:
        fields += " memoBatch"
    exact(d,fields+' adjacent' if 'adjacent' in d else fields)
    check('readSelection' in s.observed and d.get('transfer') is True)
    raw=d['snapshot']
    block=None
    if mode=="ask" and "memoBatch" not in d and isinstance(raw, dict) and "cellBlock" in raw:
        raw=raw.copy()
        block=raw.pop("cellBlock")
        check(type(block) is list, "editor_selection", 422)
    snap=snapshot(s,raw)
    text=d['text']
    check(type(text) is str and 0<len(text)<=4000 and text.count('\n')<64
          and digest(text.encode())==sha(snap['sourceSha256']), 'editor_selection',409)
    data: dict = dict(origin,selection=text)
    if block is not None:
        data["cells"]=question_cells(block,text)
    if 'adjacent' in d:
        context=exact(d['adjacent'],'before after')
        check(all(type(v) is str and len(v)<=120 for v in context.values()),'editor_selection',422)
        data['read_only_context']=context
    if mode=='edit':
        s.edit=dict(turn=rid, binding=s.current, targetId=ident(snap['targetId']),
                    sourceSha256=snap['sourceSha256'],formatDigest=sha(snap['formatDigest']),
                    expiresAt=snap['expiresAt'])
        s.observed.discard('previewEdits')
        if d.get('autoSelection'):
            return dict(mode=mode, data=data, _autoSelection=True)
    return dict(mode=mode,data=data)

def review(store, db, s, data):
    s.same(data['binding'])
    kind=data['kind']
    form=kind=='form'
    if form:
        kind='edit'
    check(kind in WRITE and s.connected)
    preview=data['preview']
    expiry=preview['expiresAt']
    check(type(expiry) is int and ms()<expiry<=ms()+610000,'editor_preview_expired',409)
    digest_value=sha(preview['previewDigest'])
    grant: dict = dict(method=WRITE[kind],remaining=1)
    if form:
        check(s.form,'form_stale',409)
        subject=s.form.review(db,s,preview)
        op=uid('op')
        grant['form']=s.form.scan_id
    elif kind=='edit':
        e=s.edit
        check(e and e['binding']==s.current and 'previewEdits' in s.observed and expiry<=e['expiresAt'])
        if "plugin" in e:
            replacement = preview["after"]
            check(type(replacement) is str and digest(replacement.encode()) == e["replacementHash"],
                  "editor_selection", 409)
            grant["plugin"] = e["plugin"]
        elif 'literalHash' in e:
            from .working import require_head
            require_head(db,s,e['turn'])
            grant['working']=e['turn']
            replacement=preview['after']
            check(digest(replacement.encode())==e['literalHash'], 'editor_selection',409)
        else:
            grant['editTurn']=e['turn']
            replacement=answer(store,db,s,e['turn'],for_edit=True)
        if 'target' in e:
            from .working import require_head
            require_head(db,s,e['turn'])
            check(digest(replacement.encode())==e['answerHash'], 'editor_changed',409)
            replacement=e['replacement']
            grant['working']=e['turn']
        check(all(preview[k]==e[k] for k in ('targetId','sourceSha256','formatDigest')))
        before,after=preview['before'],preview['after']
        check(digest(before.encode())==e['sourceSha256'] and after==replacement
              and after.strip() and before!=after and 0<len(after)<=4000 and before.count('\n')==after.count('\n'),
              'editor_selection',409)
        # A plugin pins the exact selection and replacement, without a chat turn.
        # Approval rechecks the pinned run against the member's live session.
        if 'editTurn' in grant and 'target' not in e:
            from .working import within_scope
            row = db.execute("SELECT question FROM turns WHERE id=? AND owner=?", (e['turn'], s.owner)).fetchone()
            check(row and within_scope(row['question'], before, after), 'editor_selection', 409)
        # The native range ID is deliberately opaque. The editor verifies its own
        # proposal digest again on apply. Cross-check the actual before/after above.
        subject=ident(preview['proposalId'])
        op=uid('op')
    else:
        d=s.draft
        check(d and d['kind']==kind and d['binding']==s.current and d['operationId']==data['operationId'])
        op=d['operationId']
        grant['destination']=d['destination']
        if kind=='create':
            check('prepareDocument' in s.observed and preview['replaceDirty'] is False
                  and preview['destination']==d['destination'])
            if d.get("blank") or d.get("plugin"):
                if d.get("plugin"):
                    grant["plugin"] = d["plugin"]
                check(not s.active and s.current["hostVersion"]=="local" and d["turn"] is None)
            else:
                check(digest(answer(store,db,s,d['turn']).encode())==d['hash'])
            subject=ident(preview['candidateId'])
            parts=[subject,s.current,sha(preview['bytesHash']),d['destination'],False,expiry]
            if 'fileName' in preview:
                check(preview['fileName']==d['name'],'editor_preview_mismatch',409)
                parts.append(dict(fileName=d['name']))
            parts.extend((preview['layout'],preview['warnings']))
            # Host 1.0 wire 2 signs the complete list for a merged-grid preview.
            # Never accept an alternative digest or persist the preview text.
            if 'blocks' in preview:
                blocks=preview['blocks']
                check(d.get('presentation')=='press-release-v1' and isinstance(blocks,list)
                      and any(isinstance(b,dict) and b.get('kind')=='table' and 'grid' in b
                              for b in blocks),'editor_preview_mismatch',409)
                parts.append(blocks)
            check(digest_value==fingerprint(parts),'editor_preview_mismatch',409)
        else:
            file=d['file']
            if d.get('template'):
                from . import templates
                templates.validate(db,s,d)
                if d["turn"]:
                    check(digest(answer(store,db,s,d["turn"]).encode())==d["hash"],"editor_changed",409)
            if d.get("reading"):
                check(digest(answer(store,db,s,d["turn"],reading=True).encode())==d["hash"],"editor_changed",409)
            elif d.get("head"):
                from . import checkpoints
                checkpoints.restore_check(db,s,d)
            elif not d.get("sharedForm"):
                check(record(db,s.owner,d['source'])['hash']==d.get("originalHash", file['sha256']))
            check(expiry==d['expiresAt'])
            check(digest_value==fingerprint(['onedit-host',2,'1.0','checked-open-v1',
                  s.sid,op,s.current,file,expiry]),'editor_preview_mismatch',409)
            grant.update(file=file,remaining=2)
    claims=dict(digest=digest_value,sessionId=s.sid,expiresAt=expiry)
    if kind!='open':
        claims.update(subjectId=subject,binding=s.current,kind=kind)
    grant.update(operation=dict(id=op,kind=WRITE[kind],phase='authorize-write'),claims=claims,until=expiry)
    s.review=dict(handle=secrets.token_urlsafe(24),binding=s.current,grant=grant)
    return {'reviewId':s.review['handle'],'operationId':op,'digest':digest_value,'expiresAt':expiry}

def approval(s, data):
    s.same(data['binding'])
    r=s.review
    check(r and data['reviewId']==r['handle'] and r['binding']==s.current)
    grant=r['grant']
    op=grant['operation']['id']
    check(grant['claims']['digest']==data['digest'] and op==data['operationId'] and op not in s.operations)
    check(ms()<grant['until'], 'editor_preview_expired',409)
    check(data['confirmed'] is True)
    proof=secrets.token_urlsafe(32)
    s.review=None
    # Match the editor's host-v1 window of 128 idempotency receipts.
    if len(s.operations)>=128:
        s.operations.pop(next(iter(s.operations)))
    s.operations[op]=(grant['method'],s.current)
    s.permit=dict(grant, unusedReview=r['handle'], proof=digest(proof.encode()),until=min(grant['until'],ms()+60000))
    return {**grant['claims'],'proof':proof}

def allow_target(s,data):
    s.same(data['binding'])
    check(s.active)
    query=data['query']
    if data['method']=='listTargets':
        fields='kind start count'
        if isinstance(query,dict) and "exactTextOnly" in query:
            # The phrase is local to the editor. Authorize one window only.
            fields+=' exactTextOnly'
            check(query["exactTextOnly"] is True and {'read','edit','targets-v1'}<=set(s.permissions))
        if isinstance(query,dict) and "includeCellInfo" in query:
            exact(query,fields+' includeCellInfo')
            check(query["kind"]=="cell" and query["includeCellInfo"] is True)
        else:
            exact(query,fields)
        check(query['kind'] in ('body','cell') and type(query['start']) is int and 1<=query['start']<=100000
              and type(query['count']) is int and 1<=query['count']<=8)
    else:
        check(data['method']=='pinTarget' and 'listTargets' in s.observed)
        ident(exact(query,'id')['id'])
    s.targeting=dict(binding=s.current,method=data['method'],query=query,until=ms()+15000)
    return {'ok':True}
