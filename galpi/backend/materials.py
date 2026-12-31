import base64
import csv
import io
import json
import os
import re
import zipfile
from bisect import bisect_right
from pathlib import Path
from PIL import Image
from .ocr import UPLOAD_FORMATS, ScanBudget
from .spreadsheets import decode_table, read_excel
from .objects import intact, open_verified, require_volume, staged
from .extraction import extract, valid_empty_hwpx
from .store import uid, now, dump, digest


from .embeddings import E5, EmbeddingError, batch_size, contract, encode, encoder

DEFAULT_UPLOAD_LIMIT = 16_000_000


def embed(texts, role=None):
    # Older evaluation scripts pass tagged input. Product callers always specify role.
    if role is None:
        roles = {t.partition(": ")[0] for t in texts}
        if len(roles) != 1 or not roles <= {"query", "passage"}:
            raise ValueError("expected_query_or_passage")
        role = roles.pop()
        texts = [t.partition(": ")[2] for t in texts]
    return encode(texts, role)


def embedding_input(block):
    # The displayed GFM may differ from the exact plain text sent to the
    # encoder. Empty plain text is represented by the nonempty sentinel prefix.
    text = block["text"]
    return digest(text.encode()), (
        "=" + text if block.get("gfm", text) != text else ""
    )


def document_vectors(name, bodies):
    import numpy as np

    if contract().model == E5:
        bodies = [b[:3500] for b in bodies]
    with_name = embed([name + " " + b for b in bodies], "passage")
    if not with_name or with_name[0] is None:
        return with_name
    plain = embed(bodies, "passage")
    vectors = []
    for a, b in zip(with_name, plain, strict=True):
        if a is None or b is None:
            raise EmbeddingError("missing_document_vector")
        vectors.append(np.concatenate((a, b)).tobytes())
    return vectors


def structured(name, data, *, scans=None, office_wait: float = 0) -> dict:
    ext = Path(name).suffix.lower()
    if ext not in {".xlsx", ".csv", ".tsv", ".png", ".jpg", ".jpeg", ".webp"}:
        if office_wait:
            return extract(name, data, scans=scans, office_wait=office_wait)
        return extract(name, data, scans=scans) if scans else extract(name, data)
    blocks = []
    warnings = []
    status = "extracted"
    try:
        if ext in {".png", ".jpg", ".jpeg", ".webp"}:
            with Image.open(io.BytesIO(data), formats=UPLOAD_FORMATS) as im:
                if (
                    im.format not in UPLOAD_FORMATS
                    or im.width * im.height > 24_000_000
                ):
                    raise ValueError()
                im.verify()
            notes = set()
            scans = scans or ScanBudget()
            text = scans.read(data, notes)
            warnings.extend(sorted(notes))
            blocks = [{"text": line.strip(), "locator": f"image/OCR {i}",
                       **({"grid_xywh": scans.cells[i]} if i in scans.cells else {})}
                      for i, line in enumerate(text.splitlines(), 1) if line.strip()]
            status = "extracted" if blocks else "visual"
        else:

            def table(loc, rows):
                for i, (row, info) in enumerate(rows, 1):
                    if i > 20000 or len(blocks) > 30000 or len(row) > 512:
                        raise ValueError()
                    cells = ["" if c is None else str(c) for c in row]
                    if any(cells) or info:
                        blocks.append(
                            {
                                "locator": f"{loc}/row {i}",
                                "text": dump({"cells": cells, "cell_info": info} if info else cells),
                                **({"cell_info": info} if info else {}),
                                "cells": cells,
                            }
                        )

            if ext == ".xlsx":
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    if (
                        len(z.infolist()) > 5000
                        or sum(i.file_size for i in z.infolist()) > 40_000_000
                    ):
                        raise ValueError()
                read_excel(data, table)
                warnings.append("xlsx_display_cached_v1")
            else:
                try:
                    text = decode_table(data)
                except ValueError:
                    warnings.append("table_encoding")
                    raise
                rows = csv.reader(io.StringIO(text, newline=""), delimiter="," if ext == ".csv" else "\t")
                table("table", ((row, {}) for row in rows))
            if not blocks:
                raise ValueError()
    except Exception:
        status = "partial" if blocks else "failed"
        warnings.append("unreadable_or_limit")
    return dict(blocks=blocks, status=status, warnings=warnings)


def _number_table_cell(cell, tables):
    locator = cell["locator"]
    lineage = [
        (tables.setdefault(locator[:match.start()], len(tables) + 1),
         match.group(1), match.group(2))
        for match in re.finditer(r"/r(\d+)c(\d+)(?=/|$)", locator)
    ]
    if lineage:
        cell["table"] = lineage[-1][0]
    if len(lineage) > 1:
        table, row, col = lineage[-2]
        cell["parentCell"] = {"table": table, "row": row, "col": col}


def mark_window(marks, start, end):
    """Clip half-open character spans to the actual body shown in this view."""
    if not marks:
        return {}
    visible = []
    first = bisect_right(marks, start, key=lambda m: m["end"])
    for i in range(first, len(marks)):
        m = marks[i]
        if m["start"] >= end:
            break
        visible.append(dict(kind=m["kind"], start=max(0, m["start"] - start),
                            end=min(end, m["end"]) - start))
    return {"marks": visible} if visible else {}


def note_window(notes, start, end):
    if not notes:
        return {}
    if notes == "unknown":
        return {"notes": notes}
    first = bisect_right(notes, start, key=lambda n: n["end"])
    result = []
    for i in range(first, len(notes)):
        note = notes[i]
        if note["start"] >= end:
            break
        result.append(dict(note, start=max(0, note["start"]-start),
                           end=min(end, note["end"])-start))
    return {"notes": result} if result else {}


def _document_parts(body, notes):
    """Offsets in marks still refer to the concatenated rendered text."""
    if notes == "unknown":
        return [dict(kind="undetermined", text=body)]
    pos = 0
    parts = []
    for note in notes:
        a, b = note["start"], note["end"]
        if a < pos or a >= b or b > len(body):
            return [dict(kind="undetermined", text=body)]
        if pos < a:
            parts.append(dict(kind="body", text=body[pos:a]))
        fields = {k: note[k] for k in ("memo", "paragraph", "parent") if k in note}
        parts.append(dict(kind="review_comment", text=body[a:b], **fields))
        pos = b
    if pos < len(body):
        parts.append(dict(kind="body", text=body[pos:]))
    return parts


def parsed_blocks(name, data, *, scans=None, office_wait: float = 0):
    if office_wait:
        result = structured(name, data, scans=scans, office_wait=office_wait)
    else:
        result = structured(name, data, scans=scans) if scans else structured(name, data)
    blocks = []
    hangul = Path(name).suffix.lower() in {".hwp", ".hwpx", ".zip"}
    tables = {}
    for block in result["blocks"]:
        if hangul and "cell" in block:
            _number_table_cell(block["cell"], tables)
        body = block.get("gfm", block["text"])
        if len(body) <= 10000:
            blocks.append(block)
        else:
            cell = {"cell": block["cell"]} if "cell" in block else {}
            for pos in range(0, len(body), 10000):
                blocks.append(
                    {
                        "text": body[pos : pos + 10000],
                        "locator": f"{block['locator']}/extracted-char {pos + 1}-{min(pos + 10000, len(body))}",
                        **cell,
                        **({"member": block["member"]} if "member" in block else {}),
                        **mark_window(block.get("marks"), pos, pos + 10000),
                        **note_window(block.get("notes"), pos, pos + 10000),
                    }
                )
    if blocks and result["blocks"][0].get("no_underline"):
        blocks[0]["no_underline"] = True
    # One read must still fit the existing 125,000-byte tool result. Reserve
    # space for a 10k-character JSON body (up to 6 bytes/char) and its address.
    for b in blocks:
        if b.get("notes"):
            body = b.get("gfm", b["text"])
            weight = len(dump(_document_parts(body, b["notes"])).encode())
            if weight + len(dump(b.get("marks"))) > 120_000:
                b["notes"] = "unknown"
                result["status"] = "partial"
                if "review_metadata_incomplete" not in result["warnings"]:
                    result["warnings"].append("review_metadata_incomplete")
        if b.get("marks") and len(dump(b["marks"])) > 60_000:
            del b["marks"]
            result["status"] = "partial"
            if "underline_metadata_incomplete" not in result["warnings"]:
                result["warnings"].append("underline_metadata_incomplete")
    return result, blocks


def file_version_key(owner,name):
    return "galpi.deleted.version."+digest(dump([owner,name]).encode())


def next_file_version(db,owner,name):
    active=db.execute("SELECT coalesce(max(version),0) FROM sources WHERE owner=? AND name=?",
                      (owner,name)).fetchone()[0]
    removed=db.execute("SELECT value FROM settings WHERE name=?",(file_version_key(owner,name),)).fetchone()
    return max(active,int(removed[0]) if removed else 0)+1


def insert_blocks(db, rows):
    """Keep the single-row and scoped-view paths unchanged."""
    if len(rows) >= 32:
        from .postgres import Session
        if isinstance(db, Session) and not db.scoped:
            db.copy_blocks(rows)
            return
    db.executemany(
        "INSERT INTO blocks(source,n,loc,body,structure,vec,vec_contract,vec_digest,vec_plain) VALUES(?,?,?,?,?,?,?,?,?)",
        rows,
    )


def ingest(store, owner, name, data, *, reuse_latest=False, reserve_version=None,
           upload_limit=DEFAULT_UPLOAD_LIMIT, initial_approval: int | None = 0, defer_vectors=False,
           allow_empty_hwpx=False, reuse_workspace=None, reuse_lookup=None, office_wait: float = 0):
    if not name or len(name) > 200 or any(c in name for c in "/\\\0\r\n"):
        raise ValueError("invalid_filename")
    if len(data) > upload_limit:
        raise ValueError("file_too_large")
    h = digest(data)
    path = store.file_dir / h
    volume = getattr(store, "store", store).file_volume
    require_volume(path.parent, volume)

    def identical_latest(db):
        if reuse_lookup is not None:
            return reuse_lookup(db,h)
        if reuse_workspace is None:
            row = db.execute(
                "select id,hash from sources where owner=? and name=? order by version desc limit 1", (owner,name)
            ).fetchone()
        else:
            row = db.execute("""SELECT s.id,s.hash FROM sources s LEFT JOIN galpi_work_files f ON f.source=s.id
                WHERE s.owner=? AND s.name=? AND (CASE WHEN f.source IS NULL THEN '' ELSE nullif(f.workspace,'') END)=?
                ORDER BY s.version DESC LIMIT 1""",(owner,name,reuse_workspace)).fetchone()
        return row["id"] if row and row["hash"] == h else None

    if reuse_latest and intact(path, h):
        with store.db() as db:
            existing = identical_latest(db)
            if existing:
                return existing

    sid = uid("D")
    scans = ScanBudget(background=True) if reuse_workspace is not None and name.lower().endswith(".pdf") else None
    if office_wait:
        result, blocks = parsed_blocks(name, data, scans=scans, office_wait=office_wait)
    else:
        result, blocks = parsed_blocks(name, data, scans=scans) if scans else parsed_blocks(name, data)
    # A checked editor export can be a valid document with no extractable text.
    # Keep its bytes and distinguish it from malformed or protected uploads.
    if (allow_empty_hwpx and Path(name).suffix.lower()==".hwpx" and not blocks
            and result["status"]=="failed" and result["warnings"]==["no_extractable_text"]
            and valid_empty_hwpx(data)):
        result["status"] = "empty"
    # The ordinary FTS triggers still publish all blocks atomically. A signed
    # Galpi account can let the existing history worker fill vectors later.
    vectors = ([None] * len(blocks) if defer_vectors else
               document_vectors(name, [b["text"] for b in blocks]) if blocks else [])
    key = contract().key
    # Serialization and fingerprints are CPU work. Keep the database write
    # transaction limited to version checks and atomic publication.
    prepared = [
        (sid, n, b["locator"], b.get("gfm", b["text"]),
         dump(block_structure(b, n, name, result["warnings"])), vec,
         key if vec is not None else "", *embedding_input(b))
        for n, (b, vec) in enumerate(zip(blocks, vectors), 1)
    ]
    with staged(path, data) as install, store.db() as db:
        def publish():
            require_volume(path.parent, volume)
            install()
            require_volume(path.parent, volume)

        db.execute("begin immediate")
        # Another upload can finish during extraction and embedding.
        if reuse_latest:
            existing = identical_latest(db)
            if existing:
                # The upload proves the exact bytes. Restore a missing or
                # damaged object under the publication lock, keeping its
                # original source ID, citations, version and access decisions.
                publish()
                return existing
        if reserve_version is not None:
            # A trusted host may reserve a revision and its chat link under this write lock.
            reserve_version(db, sid, result["status"])
        allocate = getattr(store, "next_edition_number", None)
        v = allocate(db,owner,sid,name) if allocate and reserve_version else next_file_version(db,owner,name)
        if reuse_workspace is not None and initial_approval == 1 and db.execute(
            "SELECT 1 FROM sources WHERE owner=? AND name=? AND hash=? AND approved=0 LIMIT 1",
            (owner,name,h),
        ).fetchone():
            initial_approval=0
        db.execute(
            "insert into sources values(?,?,?,?,?,?,?,?,?)",
            (sid, owner, name, h, v, initial_approval, result["status"], dump(result["warnings"]), now()),
        )
        if index_file := getattr(store, "index_file", None):
            index_file(db, sid, name)
        insert_blocks(db, prepared)
        if scans and (scans.pending or scans.failed):
            from .scan_jobs import save
            save(db, sid, scans.pending, scans.failed)
        publish()
    return sid


def block_structure(block, number, name, warnings=()):
    meta = {k: v for k, v in block.items() if k in {"grid_xywh", "member", "cell", "cells", "cell_info", "level", "marks", "notes"}}
    # An empty span list alone cannot tell an old extraction from an unmarked file.
    # One extraction capability tag, no new table, re-ingest or duplicate text.
    if number == 1 and Path(name).suffix.lower() in {".hwpx", ".hwp"}:
        meta["_inline"] = "bold+underline"
        if Path(name).suffix.lower() == ".hwpx" or "hwpx_detected_by_content" in warnings:
            meta["_inline"] += "+memo"
            if block.get("no_underline"):
                meta["_inline"] = "bold+underline:none+memo"
    return meta


def document_format(db, sid, name, warnings):
    """Only call after resolving an authorized source in this transaction."""
    ext = Path(name).suffix.lower()
    if ext not in {".hwpx", ".hwp"}:
        return {".pdf": "text_only", ".docx": "paragraph+bold",
                ".xlsx": "cells", ".csv": "cells", ".tsv": "cells"}.get(ext, "stored_text")
    row = db.execute("select structure from blocks where source=? and n=1", (sid,)).fetchone()
    value = json.loads(row[0]).get("_inline") if row else None
    if not value:
        return "coverage_unknown"
    return value + ("_partial" if any(w.endswith("metadata_incomplete") or w=="review_boundary_unknown"
                                      for w in warnings) else "")


def passage_row(row, *, include_structure=True, model_view=False, review_details=False):
    """Project persisted marks once, beside body; leave legacy structure intact."""
    value = dict(row)
    raw = value.pop("structure")
    if raw and ('"marks"' in raw or '"_inline"' in raw or '"notes"' in raw):
        meta = json.loads(raw)
        meta.pop("_inline", None)
        if not model_view and (notes := meta.pop("notes", None)):
            # Plain previews cannot express review roles. Never flatten a
            # comment into body text, nor reuse marks at shifted offsets.
            parts = _document_parts(value["body"], notes)
            value["body"] = "".join(p["text"] for p in parts if p["kind"] == "body")
            if review_details:
                if any(p["kind"] == "undetermined" for p in parts):
                    value["reviewUnknown"] = True
                else:
                    value["reviewComments"] = [p["text"] for p in parts if p["kind"] == "review_comment"]
            meta.pop("marks", None)
        marks = meta.pop("marks", None)
        if marks:
            value["marks"] = marks
        raw = dump(meta)
    if include_structure:
        value["structure"] = raw
    return value


def excerpt(db, sid, start, limit, *, model_view=False, review_details=False):
    return [
        passage_row(r, model_view=model_view, review_details=review_details)
        for r in db.execute(
            "select n,loc,body,structure from blocks where source=? and n>=? order by n limit ?",
            (sid, start, limit),
        )
    ]


def _query_embedding(query, cache):
    # A single combined search can visit documents, conversations and memories.
    # The caller owns this turn-local dictionary. Never share raw questions.
    if cache is None:
        return embed([query], "query")[0]
    key = (contract().key, query)
    if key not in cache:
        cache[key] = embed([query], "query")[0]
    return cache[key]


def _pending_match(db, owner, words, query, candidates, source, bounds):
    """Look for all query terms in one pending block, preserving phrase priority."""
    token = max(words, key=len)
    c = contract()
    if not source and not bounds and len(token) >= 3:
        # Common terms can have thousands of hits. Bound the authorized set
        # before touching body/vector payloads. Use the caller's sources view.
        ids = [r[0] for r in db.execute(
            """SELECT b.id FROM idx CROSS JOIN blocks b ON b.id=idx.rowid
               CROSS JOIN sources s ON s.id=b.source
               WHERE idx MATCH ? AND s.owner=? AND s.approved=1
               ORDER BY idx.rowid DESC LIMIT 60""", ('"'+token+'"', owner))]
    else:
        ids = list(candidates)
    phrase = query.strip().casefold()
    tokens = [w.casefold() for w in words]
    first = None
    for k, body in db.execute(
        """SELECT b.id,b.body FROM json_each(?) k CROSS JOIN blocks b ON b.id=k.value
           CROSS JOIN sources s ON s.id=b.source
           WHERE s.owner=? AND s.approved=1 AND
           (b.vec IS NULL OR b.vec_contract<>? OR length(b.vec)<>?) ORDER BY b.id DESC""",
        (dump(ids), owner, c.key, c.dim*8)):
        text = body.casefold()
        if phrase in text:
            return k
        if first is None and all(w in text for w in tokens):
            first = k
    return first


def _window_hits(db, owner, query, source, bounds, check):
    """Score exact source excerpts once per block through the caller's scoped view."""
    import numpy as np

    c = contract()
    lo, hi = bounds or (None, None)
    after, best = 0, {}
    while True:
        # The PostgreSQL client buffers a result page. Keep each under ~1 MiB.
        rows = db.execute("""SELECT w.rowid,b.id,w.start_pos,v.vec
            FROM galpi_block_windows w JOIN sources s ON s.id=w.source
            JOIN blocks b ON b.source=w.source AND b.n=w.n
            JOIN galpi_skill_vectors v ON v.kind='source' AND v.item=w.source AND v.fingerprint=w.fingerprint
            WHERE w.rowid>:after AND s.owner=:owner AND s.approved=1
              AND (:specific=0 OR w.source=:source) AND (:bounded=0 OR w.n BETWEEN :lo AND :hi)
              AND v.contract=:contract AND length(v.vec)=:size
            ORDER BY w.rowid LIMIT 128""",
            dict(after=after, owner=owner, specific=int(bool(source)), source=source,
                 bounded=int(bool(bounds)), lo=lo, hi=hi, contract=c.key, size=4*query.size)).fetchall()
        for after, k, start, blob in rows:
            score = float(np.frombuffer(blob, "<f4") @ query)
            if np.isfinite(score) and (score, -start) > best.get(k, (0., 0)):
                best[k] = score, -start
        if len(rows) < 128:
            return best
        if check:
            check()


def ranked(db, owner, query, limit=8, source=None, bounds=None, *, dense=True, check=None,
           include_structure=False, query_vector=None, similarities=None, query_cache=None):
    import numpy as np

    words = re.findall(r"[^\W_]+", query, re.UNICODE)[:30]
    if not words:
        return []
    candidates = {}
    clause = " and s.id=?" if source else ""
    scope = (source,) if source else ()

    if bounds:
        clause += " and b.n between ? and ?"
        scope += tuple(bounds)

    def add(rows):
        for rank, row in enumerate(rows):
            k = row[0]
            candidates[k] = candidates.get(k, 0) + 1 / (20 + rank)

    # A single character inside an unrelated word is weak evidence when
    # a natural-language question already supplies several longer terms.
    # Preserve numbers, short standalone queries and lexical-only search.
    terms = words
    if dense and contract().dim and sum(len(w) > 1 for w in words) >= 2:
        terms = [w for w in words if len(w) > 1 or w.isdigit()]
    expr = " OR ".join('"' + w + '"' for w in terms)
    add(
        # Fixed filters and placeholders only; search terms and scope are bound.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        db.execute(
            """select b.id from idx join blocks b on b.id=idx.rowid join sources s on s.id=b.source
    where idx match ? and s.owner=? and s.approved=1"""
            + clause
            + " order by rank limit 60",
            (expr, owner, *scope),
        )
    )
    if not candidates or similarities is not None:
        like = " or ".join(["instr(lower(b.body),lower(?))>0"] * len(terms))
        add(
            # Fixed filters and placeholders only; search terms and scope are bound.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            db.execute(
                f"select b.id from blocks b join sources s on s.id=b.source where s.owner=? and s.approved=1 {clause} and ({like}) limit 60",
                (owner, *scope, *terms),
            )
        )
    pending = None
    if dense and contract().dim and candidates:
        pending = _pending_match(db, owner, words, query, candidates, source, bounds)
        if pending is not None:
            candidates.setdefault(pending, 0)
    body_order = []
    semantic, focus = {}, {}
    if dense and (query_vector is not None or encoder()):
        if check:
            check()
        q = query_vector if query_vector is not None else _query_embedding(query, query_cache)
        if q is None:
            raise EmbeddingError("missing_query_vector")
        windows = _window_hits(db, owner, q, source, bounds, check)
        if not clause and os.environ.get("GALPI_PG_SEARCH") and similarities is None:
            from ..pg_search import candidates as shortlist
            ids = shortlist(db, owner, q)
            if ids:
                permitted = db.execute("""SELECT count(*) FROM blocks b JOIN sources s ON b.source=s.id
                    WHERE s.owner=? AND s.approved=1 AND b.id IN (SELECT value FROM json_each(?))""",
                    (owner,dump(ids))).fetchone()[0]
                if permitted == len(ids):
                    clause = " and b.id in (select value from json_each(?))"
                    # The optional ANN projection contains only whole-block views.
                    scope = (dump(list(set(ids).union(windows))),)
        # Fixed filters and placeholders only; search terms and scope are bound.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        vecs = db.execute(
            "select b.id,b.vec from blocks b join sources s on s.id=b.source where s.owner=? and s.approved=1 and b.vec_contract=? and length(b.vec)=?"
            + clause,
            (owner, contract().key, 8 * q.size, *scope),
        )
        scores, body_scores = [], []
        for k, blob in vecs:
            views = np.frombuffer(blob, np.float32).reshape(-1, q.size)
            named, plain = float(views[0] @ q), float(views[1] @ q)
            # Preserve both existing rankings. A stronger window can improve
            # this block's rank, never add a second vote for the same block.
            hit = windows.get(k)
            if hit and hit[0] > max(named, plain):
                from galpi.writing.semantic import EXCERPT
                named = plain = hit[0]
                focus[k] = -hit[1] + EXCERPT // 2
            scores.append((named, k))
            body_scores.append((plain, k))
            if similarities is not None:
                semantic[k] = max(named, plain)
        add([(k,) for score, k in sorted(scores, reverse=True)[:60]])
        body_order = [k for score, k in sorted(body_scores, reverse=True)[:60]]
    primary = sorted(candidates, key=candidates.__getitem__, reverse=True)
    # Exact phrases can only promote existing candidates. Never scan the rest
    # of the library for a tie-break, or disturb the hybrid order within ties.
    # Drive both joins from the small ranked ID list.
    exact: set[int] = set()
    if len(words) > 1 and primary:
        start, end = bounds or (None, None)
        # An entire matching passage outranks the same phrase in a longer
        # passage. Keep hybrid order within both groups.
        matches = dict(
            db.execute(
                """select b.id,lower(trim(b.body))=lower(:phrase)
                   from json_each(:ids) k cross join blocks b on b.id=k.value
                   cross join sources s on s.id=b.source
                   where s.owner=:owner and s.approved=1
                     and (:source is null or s.id=:source)
                     and (:bounded=0 or b.n between :start and :end)
                     and instr(lower(b.body),lower(:phrase))>0""",
                dict(ids=dump(primary), owner=owner, source=source or None, bounded=int(bool(bounds)),
                     start=start, end=end, phrase=query.strip()),
            )
        )
        exact = set(matches)
        primary.sort(key=lambda k: (k not in exact, not matches.get(k)))
    # Reserve a lexical slot for a pending all-term match. Keep all original
    # addresses and allow the edition resolver to order confirmed versions.
    if pending is not None and body_order:
        primary.remove(pending)
        primary.insert(0 if pending in exact else len(exact), pending)
    first = primary[:8]
    more = [k for k in body_order if k not in first][:8]
    order = list(dict.fromkeys(first + more + primary[8:] + body_order))
    if not order:
        return []
    if not source and getattr(owner,"destinations",None) and len(order)>1:
        from galpi.editions import diversify
        order = diversify(db,owner,order,exact)
    rows = db.execute(
        """select s.name,b.source,b.n,b.loc,b.body,b.structure,b.id AS block_id
           from json_each(?) k cross join blocks b on b.id=k.value cross join sources s on s.id=b.source
           where s.owner=? and s.approved=1 order by k.key""",
        (dump(order[:limit]), owner),
    )
    passages = []
    for row in rows:
        data = dict(row)
        key = data.pop("block_id")
        if similarities is not None and key in semantic:
            similarities[data["source"], data["n"]] = semantic[key]
        if include_structure and len(data["body"]) > 640:
            # Keep the original location for citations and full reads. Prefer an
            # exact phrase over a semantic match elsewhere in the same block.
            phrase = query.strip()
            offset = data["body"].find(phrase)
            if offset >= 0:
                data["_focus"] = offset + len(phrase) // 2
            elif key in focus:
                data["_focus"] = focus[key]
        passages.append(passage_row(data, include_structure=include_structure, model_view=include_structure))
    return passages


def record_vectors(db, owner, epoch, rows, *, check=None, cached_only=False, written=None):
    import numpy as np

    vectors = {}
    missing = []
    c = contract()
    if cached_only:
        # Bounded pages from account recall. Use the same fingerprints as the
        # background index without issuing a SQL query for every passage.
        cached = {(key,signature):vec for key,signature,vec in db.execute(
            """SELECT record,fingerprint,vec FROM record_vectors WHERE owner=? AND contract=?
               AND length(vec)=? AND record IN (SELECT value FROM json_each(?))""",
            (owner,c.key,4*c.dim,dump([r["id"] for r in rows])))}
    for r in rows:
        key, text = r["id"], r["title"] + " " + r["body"]
        passage = text[:3500] if c.model == E5 else text
        signature = digest(
            (("turn-unicode-range/v1\0" if "turn" in r else "") + passage).encode()
        )
        if cached_only:
            blob = cached.get((key,signature))
            if blob:
                vectors[key] = np.frombuffer(blob, np.float32)
            continue
        hit = db.execute(
            "select vec from record_vectors where owner=? and record=? and fingerprint=? and contract=? and length(vec)=?",
            (owner, key, signature, c.key, 4 * c.dim),
        ).fetchone()
        if hit:
            vectors[key] = np.frombuffer(hit[0], np.float32)
        elif len(missing) < 24:
            missing.append((key, signature, passage))
    if missing:
        # Only deduplicate text from this already-authorized batch.
        unique = list(dict.fromkeys(passage for _, _, passage in missing))
        encoded = {}
        size = batch_size()
        for i in range(0, len(unique), size):
            if check:
                check()
            group = unique[i : i + size]
            encoded.update(zip(group, embed(group, "passage"), strict=True))
        if check:
            check()
        for key, signature, passage in missing:
            v = encoded[passage]
            vectors[key] = v
            result = db.execute(
                "insert or replace into record_vectors(owner,record,fingerprint,vec,contract) select ?,?,?,?,? where exists(select 1 from users where id=? and epoch=?)",
                (owner, key, signature, v.tobytes(), c.key, owner, epoch),
            )
            if written is not None and result.rowcount:
                written.append(key)
    return vectors


def record_order(db, owner, epoch, query, rows, *, dense=True, check=None, semantic_floor=None,
                 query_vector=None, cached_only=False, query_cache=None):
    """Rank only records already authorized by the caller. Lazy local indexing for the active contract."""
    if not rows:
        return []
    words = re.findall(r"[^\W_]+", query.casefold())[:30]
    # Optional profile matches should not be triggered by a one-letter token
    # or the generic scope/type used as a record title.
    if semantic_floor is not None:
        words = [w for w in words if len(w) > 1]
    scores = {}
    for r in rows:
        text = (r["body"] if semantic_floor is not None else r["title"] + " " + r["body"]).casefold()
        tokens = r.get("match_terms", words) if isinstance(r, dict) else words
        scores[r["id"]] = sum(word in text for word in tokens)
    lexical = sorted((k for k, v in scores.items() if v), key=scores.__getitem__, reverse=True)
    fusion = {k: 1 / (20 + i) for i, k in enumerate(lexical)}
    vectors = {}
    if dense and cached_only:
        vectors = record_vectors(db, owner, epoch, rows, check=check, cached_only=True)
        dense = bool(vectors)
    if dense and (query_vector is not None or encoder()):
        # Lexical hits receive the first lazy indexing slots; subsequent searches fill pending records.
        # Inference must finish before the first derived-index write takes the write lock.
        if check:
            check()
        q = query_vector if query_vector is not None else _query_embedding(query, query_cache)
        if not cached_only:
            pending_order = sorted(rows, key=lambda r: -scores[r["id"]])
            vectors = record_vectors(db, owner, epoch, pending_order, check=check)
        similarities = {k: float(v @ q) for k, v in vectors.items()}
        ordered = sorted((k for k in similarities
                          if semantic_floor is None or similarities[k] >= semantic_floor),
                         key=similarities.__getitem__, reverse=True)
        for i, k in enumerate(ordered[:20]):
            fusion[k] = fusion.get(k, 0) + 1 / (20 + i)
    index = {
        r["id"]: (r if r["id"] in vectors else dict(r, index_status="lexical_only"))
        for r in rows
    }
    return [index[k] for k in sorted(fusion, key=fusion.__getitem__, reverse=True)]


def model_passage(row, *, legacy_tables=None, preview=None, rich=True):
    """One projection of an authorized, stored block. n + source address its original.

    Offsets refer to the rendered Unicode body. The attachment carries the document
    identity once, reads and search hits carry it beside the per-block fields.
    """
    b = dict(row)
    focus = b.pop("_focus", None)
    meta = json.loads(b.pop("structure"))
    cell = meta.get("cell")
    if cell:
        if legacy_tables is not None and "table" not in cell and cell.get("locator"):
            _number_table_cell(cell, legacy_tables)
        b["cell"] = {k: v for k, v in cell.items() if k != "locator"}
    if "member" in meta:
        b["member"] = meta["member"]
    if "/OCR " in b.get("loc", ""):
        b["ocr"] = True
        if "grid_xywh" in meta:
            b["estimated_cell_xywh"] = meta["grid_xywh"]
            b["ocr_page"] = b["loc"].rsplit("/OCR ", 1)[0]
    if rich and "level" in meta:
        b["level"] = meta["level"]
    body = b["body"]
    start, end = 0, len(body)
    if preview is not None and len(body) > preview:
        # A smaller tool budget may reproject this same original at a new width.
        if type(focus) is int:
            start = max(0, min(focus - preview // 2, len(body) - preview))
        end = start + preview
        b["body"] = body[start:end]
        b.update(mark_window(b.pop("marks", None), start, end))
        b.update(span=[start, end, len(body)], preview="Partial. Read ref for the complete block.")
    elif "cells" in meta:
        b["cells"] = meta["cells"]
        if "cell_info" in meta:
            b["cell_info"] = meta["cell_info"]
        if rich and body == dump({"cells": b["cells"], "cell_info": b["cell_info"]} if "cell_info" in b else b["cells"]):
            del b["body"]  # Do not transmit an escaped copy of this same spreadsheet row.
    if rich and meta.get("notes"):
        notes = note_window(meta["notes"], start, end).get("notes")
        if notes:
            b["parts"] = _document_parts(b.pop("body"), notes)
    return b


# The transcript export separates the speaker from the utterance by two
# spaces. Keep raw passages independently citable, even in sampled windows.
_CLOCK = r"[0-9]{2,}:[0-5][0-9]:[0-5][0-9](?:[.,][0-9]{3})?"
_SPEECH = re.compile(rf"^\[{_CLOCK}\s*[-–—]\s*{_CLOCK}\][ \t]+"
                     r"(?P<speaker>\S(?:[^\t\r\n]{0,78}?\S)?)(?: {2,}|\t+)\S")


def _speech_lines(rows):
    group = previous = None
    for row in rows:
        loc = re.fullmatch(r"line ([0-9]+)", row["loc"])
        if not loc:
            group = previous = None
            continue
        number = int(loc[1])
        text = row["body"]
        if match := _SPEECH.match(text):
            group = {"speaker": match["speaker"], "start_line": number}
        elif previous is None or number != previous + 1 or text.startswith("["):
            group = None
        if group:
            row["utterance"] = group
        previous = number


def _text_spacing(raw, rows):
    """Whitespace between rendered lines, including blank lines and the final newline."""
    pos, gaps = 0, {}
    for i, row in enumerate(rows):
        start = raw.find(row["body"], pos)
        if start < 0 or raw[pos:start].strip():
            return None
        if raw[pos:start] != ("\n" if i else ""):
            gaps[row["n"]] = raw[pos:start]
        pos = start + len(row["body"])
    if raw[pos:].strip():
        return None
    return {"join": "\n", "before_block": gaps, "suffix": raw[pos:]}


def model_warnings(warnings):
    # The HWPX preview can be shorter than the extracted body. This is a
    # diagnostic of the preview, not a reason to qualify the body as partial.
    return [w for w in warnings if w not in {"preview_incomplete_body_used", "hwpx_detected_by_content"}]


def attachment(store, db, owner, sid, text_budget=160_000, *, model_view=False, select=None):
    """Keep originals addressable. Budget the serialised textual references in bytes."""
    s = db.execute(
        "select * from sources where id=? and owner=? and approved=1", (sid, owner)
    ).fetchone()
    if not s:
        raise PermissionError("attachment_not_approved")
    with open_verified(store.file_dir / s["hash"], s["hash"]) as original:
        return _attachment(store, db, owner, s, original, text_budget, model_view, select)


def _attachment(store, db, owner, s, original, text_budget, model_view, select):
    sid = s["id"]
    ext = Path(s["name"]).suffix.lower()
    size = os.fstat(original.fileno()).st_size
    (count,) = db.execute(
        "select count(*) from blocks where source=?",
        (sid,),
    ).fetchone()
    info = dict(
        source=sid,
        name=s["name"],
        version=s["version"],
        status=s["status"],
        warnings=json.loads(s["warnings"]),
        blocks=count,
    )
    parts = []
    if model_view:
        info["format"] = document_format(db, sid, s["name"], info["warnings"])
        info["warnings"] = model_warnings(info["warnings"])
        if getattr(store,"common",False):
            from galpi.editions import family, signals
            info.update(signals(family(db, owner, sid, approved=True),sid))
    passages = excerpt(db, sid, 1, count, model_view=model_view)
    if ext == '.txt':
        _speech_lines(passages)
    # n and ref resolve to the immutable original location; table spans still matter.
    rows = []
    length = 0
    tables = {} if ext in {".hwp", ".hwpx"} else None
    for row in passages:
        b = model_passage(row, legacy_tables=tables, rich=model_view)
        length += len(dump({k: v for k, v in b.items() if k != "loc"}).encode()) + 18
        rows.append(b)
    if length <= text_budget:
        if ext in {".md", ".markdown", ".txt"} and s["status"] == "extracted" and size + length <= text_budget:
            # Retain exact whitespace for Markdown/table editing on small originals.
            raw = original.read()
            if len(raw) + length <= text_budget:
                text = raw.decode("utf-8-sig")
                spacing = _text_spacing(text, rows) if model_view else None
                if spacing is not None and length + len(dump(spacing).encode()) <= text_budget:
                    info["spacing"] = spacing
                else:
                    info["verbatim"] = text
        info["passages"] = rows
    else:
        info["access"] = (
            "Selected passages across the file. Use read(source,start,count) for any original range."
        )
        # A bounded index spans the full document, including interior sections.
        groups = min(32, count, max(1, text_budget // 1800))
        previews = []
        for i in range(groups):
            first = i * count // groups
            last = (i + 1) * count // groups
            segment = rows[first:last]
            headings = [
                b["body"][:100]
                for b in segment
                if b.get("body", "").lstrip().startswith(("#", "□", "Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ"))
            ]
            previews.append(
                {
                    "start": first + 1,
                    "end": last,
                    "topics": headings[:3] or (["Mixed body and review. Read original range."]
                                                if "parts" in segment[0] else
                                                [(segment[0].get("body") or dump(segment[0].get("cells", [])))[:100]]),
                }
            )
        info["ranges"] = previews
        if select:
            selected = select(rows, previews, text_budget, name=s["name"])
        else:
            # Divide the remaining bytes among ranges so early long passages cannot crowd out the end.
            selected = []
            for section in previews:
                allowance = max(0, (text_budget - len(dump(previews).encode())) // groups)
                for b in rows[section["start"] - 1 : section["end"]]:
                    weight = len(dump(b).encode()) + 18
                    if weight > allowance:
                        break
                    selected.append(b)
                    allowance -= weight
        info["passages"] = selected
    if ext in {".pptx", ".docx", ".hwpx"} and s["status"] in {"extracted", "partial"}:
        # Only bounded raster media. No external relationships or embedded programs.
        with zipfile.ZipFile(original) as archive:
            images = [
                i
                for i in archive.infolist()
                if i.filename.lower().startswith(
                    ("ppt/media/", "word/media/", "bindata/")
                )
                and (
                    Path(i.filename).suffix.lower() in {".png", ".jpg", ".jpeg"}
                    or (ext == ".hwpx" and Path(i.filename).suffix.lower() == ".bmp")
                )
            ]
            included = []
            for item in images[:4]:
                bitmap = ext == ".hwpx" and Path(item.filename).suffix.lower() == ".bmp"
                # BMP can be much larger than its lossless PNG representation.
                # Bound the source, pixels and encoded image independently.
                if item.file_size > (DEFAULT_UPLOAD_LIMIT if bitmap else 500000):
                    continue
                try:
                    raw = archive.read(item)
                    formats = ("BMP",) if bitmap else ("JPEG", "PNG")
                    with Image.open(io.BytesIO(raw), formats=formats) as im:
                        if im.width * im.height > 16000000:
                            continue
                        if bitmap and im.format == "BMP":
                            converted = io.BytesIO()
                            im.save(converted, format="PNG")
                            raw = converted.getvalue()
                            mime = "image/png"
                        elif not bitmap and im.format in {"JPEG", "PNG"}:
                            mime = Image.MIME[im.format]
                            im.verify()
                        else:
                            continue
                except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, Image.DecompressionBombError):
                    continue
                if len(raw) > 500000:
                    continue
                included.append(item.filename)
                parts.extend(
                    [
                        dict(
                            type="input_text",
                            text=f"Embedded image, source: {sid}, package location: {item.filename}",
                        ),
                        dict(
                            type="input_image",
                            image_url="data:"
                            + mime
                            + ";base64,"
                            + base64.b64encode(raw).decode(),
                        ),
                    ]
                )
            if images:
                info["embedded_media"] = {
                    "included": included,
                    "raster_count": len(images),
                    "layout": "unverified",
                }
    if size <= 3_000_000 and (
        (s["status"] == "visual" or (ext in {".png", ".jpg", ".jpeg", ".webp"} and count))
        or (ext == ".pdf" and original.read(5) == b"%PDF-")
    ):
        mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".pdf": "application/pdf",
        }[ext]
        original.seek(0)
        data = "data:" + mime + ";base64," + base64.b64encode(original.read()).decode()
        parts.append(
            dict(type="input_file", filename=s["name"], file_data=data)
            if ext == ".pdf"
            else dict(type="input_image", image_url=data)
        )
    elif s["status"] == "visual" or ext in {".png", ".jpg", ".jpeg", ".webp"}:
        info["warnings"].append("visual_size_limit_not_sent")
    return info, parts
