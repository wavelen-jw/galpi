"""Filename index and user-requested, local comparisons of parsed originals."""
from difflib import SequenceMatcher
import json
from itertools import batched
from pathlib import Path
import re
import unicodedata

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from .backend.store import dump, digest
from .backend.extraction import MAX_UPLOAD, hwpx_review_regions
from .editions import Member, checked, families, stamp


class Compare(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    previous: str
    token: str


class Recent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ids: list[str]


def _base(name):
    # Only a hint for the picker. A name (including "최종") never confirms a file.
    stem = unicodedata.normalize("NFC",Path(name).stem).casefold()
    # Keep the reporting year, department and subject even for dated exports.
    stem = re.sub(r"^(?:20)?(\d{2})(?:\d{4}|[.-]\d{1,2}[.-]\d{1,2})[ _.-]+",
                  r"20\1 ", stem)
    marker = re.compile(r"(?:[ _.-]*[\[(]?(?:v(?:er)?[ .]?\d+(?:\.\d+)*|\d+차|최종수정본?|수정[본안]?|최종본?|초안|결재본|(?:국장|과장|팀장|부서장|실장)?검토(?:본|의견반영)|개정본|사본|\(\d+\))[\])]?)$")
    while match:=marker.search(stem):
        stem = stem[:match.start()]
    return re.sub(r"[ _.-]", "", stem)


# A disposable index over immutable file metadata. The authoritative scope,
# head and confirmation are still checked against the original files.
SCHEMA = """
CREATE INDEX IF NOT EXISTS galpi_upload_name ON sources(owner,name,version DESC);
CREATE INDEX IF NOT EXISTS galpi_upload_hash ON sources(owner,hash);
CREATE INDEX IF NOT EXISTS galpi_workspace_files ON galpi_work_files(workspace,source);
CREATE INDEX IF NOT EXISTS galpi_turn_scope ON turns(owner,workspace);
CREATE TABLE IF NOT EXISTS galpi_file_keys(
 source TEXT PRIMARY KEY, owner TEXT, space TEXT, title TEXT, created INTEGER, seq INTEGER);
CREATE INDEX IF NOT EXISTS galpi_title_key ON galpi_file_keys(owner,space,title,created DESC,seq DESC);
CREATE INDEX IF NOT EXISTS galpi_page_key ON galpi_file_keys(owner,created DESC,seq DESC);
CREATE INDEX IF NOT EXISTS galpi_folder_key ON galpi_file_keys(owner,space,created DESC,seq DESC);
CREATE TRIGGER IF NOT EXISTS galpi_key_delete AFTER DELETE ON sources BEGIN
 DELETE FROM galpi_file_keys WHERE source=old.id;
END;
CREATE TRIGGER IF NOT EXISTS galpi_key_owner AFTER UPDATE OF owner ON sources BEGIN
 UPDATE galpi_file_keys SET owner=new.owner WHERE source=new.id;
END;
CREATE TRIGGER IF NOT EXISTS galpi_key_link AFTER INSERT ON galpi_work_files BEGIN
 UPDATE galpi_file_keys SET space=nullif(new.workspace,'') WHERE source=new.source;
END;
CREATE TRIGGER IF NOT EXISTS galpi_key_move AFTER UPDATE OF workspace ON galpi_work_files BEGIN
 UPDATE galpi_file_keys SET space=nullif(new.workspace,'') WHERE source=new.source;
END;
CREATE TRIGGER IF NOT EXISTS galpi_key_unlink AFTER DELETE ON galpi_work_files BEGIN
 UPDATE galpi_file_keys SET space='' WHERE source=old.source;
END;
"""


def index_file(db, sid, name):
    db.execute("""INSERT OR REPLACE INTO galpi_file_keys
      SELECT s.id,s.owner,CASE WHEN w.source IS NULL THEN '' ELSE nullif(w.workspace,'') END,
        ?,s.created,s.rowid FROM sources s LEFT JOIN galpi_work_files w ON w.source=s.id
        WHERE s.id=?""", (_base(name),sid))


def backfill(db):
    """Run at startup, committing small batches. A restart skips completed rows."""
    if db.execute("SELECT 1 FROM settings WHERE name='galpi.file_keys.v1'").fetchone():
        return
    last = 0
    while True:
        with db:
            db.execute("BEGIN IMMEDIATE")
            batch = db.execute("""SELECT s.rowid,s.id,s.name FROM sources s
                WHERE s.rowid>? AND NOT EXISTS(SELECT 1 FROM galpi_file_keys k WHERE k.source=s.id)
                ORDER BY s.rowid LIMIT 256""",(last,)).fetchall()
            if not batch:
                db.execute("INSERT OR IGNORE INTO settings VALUES('galpi.file_keys.v1','1')")
                return
            for last,sid,name in batch:
                index_file(db,sid,name)


def _candidates(db, owner, recent):
    # Bound each read even for a long upload list. Resolve overlapping revision
    # histories together, scoped to the caller and this read transaction.
    for batch in batched(recent, 10):
        options = {}
        anchors = set()
        for key in batch:
            sid = key["source"]
            choices = [r[0] for r in db.execute("""SELECT source FROM galpi_file_keys
                WHERE owner=? AND space=? AND title=? AND source<>?
                ORDER BY created DESC,seq DESC LIMIT 8""",(owner,key["space"],key["title"],sid))]
            if choices:
                options[sid] = choices
                anchors.add(sid)
                anchors.update(choices)
        if not anchors:
            continue
        groups = {row["id"]: group for group in families(db, owner, anchors=list(anchors))
                  for row in group if row["id"] in anchors}
        for key in batch:
            if key["source"] in options:
                yield key, options[key["source"]], groups


def _required(groups, sid):
    if sid not in groups:
        raise HTTPException(404, "file_unavailable")
    return groups[sid]


def suggestions(db, owner, ids):
    """Look up a few exact title keys. Never read blocks or score document pairs."""
    if not isinstance(owner,Member):
        raise HTTPException(404,"file_unavailable")
    recent=db.execute("""SELECT k.* FROM json_each(?) j CROSS JOIN galpi_file_keys k
        ON k.source=j.value WHERE k.owner=? AND k.space IS NOT NULL AND length(k.title)>=3
        ORDER BY k.created DESC,k.seq DESC""",(dump(list(dict.fromkeys(ids))),owner))
    found = []
    used = set()
    for key, options, groups in _candidates(db, owner, recent):
        sid = key["source"]
        if sid in used:
            continue
        group = _required(groups, sid)
        a = group[0]
        if a["id"]!=sid or a["workspace"]!=key["space"]:
            continue
        for candidate in options:
            if candidate in used:
                continue
            others = _required(groups, candidate)
            if others is group:
                continue
            b = others[0]
            if (b["id"]!=candidate or a["workspace"]!=b["workspace"] or
                    unicodedata.normalize("NFC",a["name"])==unicodedata.normalize("NFC",b["name"])):
                continue
            ext = {Path(x["name"]).suffix.casefold() for x in (a,b)}
            if len(ext)>1 and ext!={".hwp",".hwpx"}:
                continue
            if any(r["is_final"] for r in group) and any(r["is_final"] for r in others):
                continue
            found.append(dict(id=sid,other=candidate,token=stamp(group),
                              otherToken=stamp(others),similar=False))
            used.update((sid,candidate))
            break
        if len(found)>=3:
            break
    return found


def _paragraphs(db, sid):
    # Bound both work and response size. Never claim that unexamined text matches.
    texts = []
    size = 0
    from .backend.materials import _document_parts

    memos = {}
    uncertain = False
    rows = db.execute("SELECT body,vec_plain,structure FROM blocks WHERE source=? ORDER BY n", (sid,))
    for rendered, plain, structure in rows:
        body = plain[1:] if plain and plain.startswith("=") else rendered
        if structure and '"notes"' in structure:
            meta = json.loads(structure)
            # Stored ranges address rendered text, never vec_plain.
            parts = _document_parts(rendered, meta["notes"])
            if parts[0]["kind"] == "undetermined":
                uncertain = True
                continue
            if body != rendered:
                # Ignore generated bold wrappers only if the exact plain counterpart agrees.
                mask = [True] * len(rendered)
                for m in re.finditer(r"\\[\\*]|\*\*", rendered):
                    mask[m.start()] = False
                    if m[0] == "**":
                        mask[m.start()+1] = False
                if "".join(c for c, keep in zip(rendered, mask) if keep).strip() == body:
                    at = 0
                    for part in parts:
                        end = at + len(part["text"])
                        part["text"] = "".join(c for c, keep in zip(part["text"],mask[at:end]) if keep)
                        at = end
                else:
                    uncertain = True
            body = "".join(part["text"] for part in parts if part["kind"] == "body").strip()
            for part in parts:
                if part["kind"] == "review_comment":
                    size += len(part["text"])
                    if size > 240000:
                        return texts,True,memos
                    key = (str(meta.get("member","")),part["memo"])
                    memos.setdefault(key,[]).append((part.get("paragraph"),part["text"]))
        for line in body.splitlines():
            if not line.strip():
                continue
            size += len(line)
            if len(texts)>=3000 or size>240000:
                return texts,True,memos
            texts.append(line)
    return texts,uncertain,memos


def _read_pair(db, owner, sid, request):
    group = checked(db,owner,sid,request.token)
    rows = {r["id"]:r for r in group}
    other = request.previous
    if other==sid or other not in rows:
        raise HTTPException(404,"file_unavailable")
    return read_pair(db, rows, other, sid)


def read_pair(db, rows, other, sid):
    if any(rows[k]["status"] not in ("extracted","partial","empty") for k in (other,sid)):
        return None
    before,cut1,old_notes = _paragraphs(db,other)
    after,cut2,new_notes = _paragraphs(db,sid)
    incomplete = cut1 or cut2 or any(rows[k]["status"]=="partial" for k in (other,sid))
    return before,after,incomplete,old_notes,new_notes


def compare(store, owner, sid, request):
    # Release the read lock before computing differences. No cached body
    # can survive a permission change or be returned to a different account.
    with store.db() as db:
        db.execute("BEGIN")
        pair = _read_pair(db, owner, sid, request)
        files = [_review_file(db,owner,key) for key in (request.previous,sid)]
    if pair is None or not any(files):
        return difference(pair)
    result = section_difference(pair, tuple(_checked_file(store, item) for item in files))
    with store.db() as db:
        checked(db,owner,sid,request.token)
    return result


def _review_file(db, owner, sid):
    row = db.execute("SELECT hash,name,status FROM sources WHERE owner=? AND id=?", (owner,sid)).fetchone()
    if row and row["status"] == "extracted" and row["name"].lower().endswith(".hwpx"):
        return row["hash"]


def _checked_file(store, key):
    if not key:
        return None

    def load():
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("original_unavailable")
        with (store.file_dir / key).open("rb") as f:
            data = f.read(MAX_UPLOAD+1)
        if len(data)>MAX_UPLOAD or digest(data)!=key:
            raise ValueError("original_unavailable")
        return data
    return load


def version_text(store, owner, sid):
    from . import edition_pages
    # Resolve the requested immutable version, never silently select the latest.
    def check_row(db):
        rows = edition_pages.documents(db, owner, [sid], history=True)
        row = next((row for row in rows if row["id"] == sid), None)
        if not row:
            raise HTTPException(404,"file_unavailable")
        return row

    with store.db() as db:
        db.execute("BEGIN")
        row = check_row(db)
        lines, cut, _ = _paragraphs(db,sid)
        load = _checked_file(store, _review_file(db,owner,sid))
    body = dict(id=sid,version=row["version"],lines=lines,partial=cut or row["status"]!="extracted")
    if load and not body["partial"]:
        try:
            tagged = hwpx_review_regions(load(), lines)
            if tagged:
                body.update(regions=[t for t,_ in tagged], lines=[s for _,s in tagged])
        except (ValueError,OSError):
            body["regionsUnavailable"] = True
        with store.db() as db:
            if check_row(db)["version"]!=row["version"]:
                raise HTTPException(409,"history_changed")
    return body


def section_difference(pair, loaders):
    if pair is None or pair[2]:
        return difference(pair)
    try:
        sides = [hwpx_review_regions(load(), lines) if load else None
                 for load,lines in zip(loaders,pair[:2])]
    except (ValueError,OSError):
        return {**difference(pair),"regionsUnavailable":True}
    if not any(sides):
        return difference(pair)
    regions = [side if side is not None else [("body",s) for s in pair[i]]
               for i,side in enumerate(sides)]
    # Never pair a header with body text, even for identical repeated words.
    result = difference(([],[],*pair[2:]))
    for region in ("header","body","footer"):
        before,after = [[s for r,s in side if r==region] for side in regions]
        part = difference((before,after,False,{},{}))
        for key in ("added","removed","changed"):
            result[key] += part[key]
        room = 24-len(result["diff"])
        result["omitted"] |= part["omitted"] or len(part["diff"])>room
        result["diff"].extend(dict(d,region=region) for d in part["diff"][:room])
    return result


def difference(pair) -> dict:
    if pair is None:
        return {"unavailable":True}
    before,after,incomplete,old_notes,new_notes = pair
    diff = []
    omitted = False
    totals = dict(added=0,removed=0,changed=0)
    for op,a,b,c,d in SequenceMatcher(None,before,after).get_opcodes():
        if op=="equal":
            continue
        paired = min(b-a,d-c)
        totals["changed"]+=paired
        totals["removed"]+=b-a-paired
        totals["added"]+=d-c-paired
        if len(diff)>=24:
            omitted = True
            continue
        old = "\n".join(before[a:b])
        new = "\n".join(after[c:d])
        omitted |= len(old)>800 or len(new)>800
        diff.append(dict(before=old[:800],after=new[:800]))
    result: dict = dict(diff=diff,partial=incomplete,omitted=omitted,**totals)
    if old_notes or new_notes:
        result["memos"] = dict(before=len(old_notes), after=len(new_notes),
                               changed=list(old_notes.values()) != list(new_notes.values()))
    return result
