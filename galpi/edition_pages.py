"""Account workspace lists. No text or vector reads on the ordinary list path."""
import re
import unicodedata
from typing import NotRequired, TypedDict

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import editions, shared
from .backend.store import dump


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    # Absent means all folders, null means a legacy branch-only attachment.
    workspace: str | None = None
    query: str = Field(default="", max_length=256)
    latest: bool = False
    before: list[int] | None = Field(default=None, min_length=2, max_length=2)
    counts: bool = False
    hancom: bool = False
    confirmed: bool = False
    oldest: bool = False
    shared: bool = False
    archived: bool = False
    allowed: bool | None = None


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ids: list[str]
    heads: bool = False


def member(owner):
    if not isinstance(owner, shared.Member):
        raise HTTPException(404,"file_unavailable")


def documents(db, owner, ids, *, heads=False, history=False):
    """Resolve only the requested files and their metadata, never the whole account."""
    member(owner)
    selected = set(ids)
    if not selected:
        return []
    meta = {}
    for group in editions.families(db,owner,anchors=ids):
        # A legacy series can contain independent groups in two workspaces.
        if not any(r["id"] in selected for r in group):
            continue
        newest = group[0]["id"]
        token = editions.stamp(group)
        final = next((r["id"] for r in group if r["is_final"]),None)
        for pos,row in enumerate(group):
            if not (row["id"] in selected or history or (heads and not pos)):
                continue
            meta[row["id"]] = dict(newest=newest, historyToken=token,
                series=(row["series"] if row["workspace"] is not None else None) or row["id"],
                workspace=row["workspace"], editions=len(group), confirmed=final,
                position=len(group)-pos, final=bool(row["is_final"]),
                restored=bool(row["restored_from"]), saved=bool(row["editor"]))
    source_ids = dump(list(meta))
    if meta and db.execute("SELECT 1 WHERE to_regclass('hwpx_collections') IS NOT NULL").fetchone():
        # Library ownership is @account-<uid>, collection management is <uid>.
        # Limit every branch to the selected editions and that same manager.
        manager = owner.removeprefix("@account-")
        for sid, kind in db.execute("""WITH selected AS (SELECT value FROM json_each(?)),
            jobs AS (SELECT id FROM hwpx_collections WHERE manager=?)
            SELECT s.value,'template' FROM jobs c JOIN settings s ON s.name=('collection.template.' || c.id)
              WHERE s.value IN (SELECT value FROM selected)
            UNION SELECT v.source,CASE WHEN e.series=v.source THEN 'template' ELSE 'draft' END
              FROM team_versions v JOIN hwpx_targets t ON t.doc=v.doc JOIN jobs c ON c.id=t.collection
              JOIN galpi_editions e ON e.source=v.source
              WHERE v.source IN (SELECT value FROM selected)
                AND NOT EXISTS(SELECT 1 FROM hwpx_submissions h WHERE h.target=t.id AND h.source=v.source)
            UNION SELECT r.source,'report' FROM collection_reports r JOIN jobs c ON c.id=r.job
              WHERE r.source IN (SELECT value FROM selected)
            UNION SELECT r.source,'combined' FROM collection_results r JOIN jobs c ON c.id=r.job
              WHERE r.source IN (SELECT value FROM selected)
            UNION SELECT s.source,'submission' FROM hwpx_submissions s JOIN hwpx_targets t ON s.target=t.id
              JOIN jobs c ON c.id=t.collection WHERE s.source IN (SELECT value FROM selected)
            UNION SELECT e.source,'weekly.personal' FROM selected x JOIN galpi_editions e ON x.value=e.source
              JOIN weekly_plans p ON p.source=e.series
            UNION SELECT e.source,'weekly.' || coalesce(json_extract(w.plan,'$.level'),'department')
              FROM selected x JOIN galpi_editions e ON x.value=e.source
              JOIN weekly_department_plans w ON w.source=e.series
            ORDER BY 1,2""", (source_ids,manager)):
            if kind.startswith("weekly."):
                # A saved revision can be opened from the editor or the library.
                # This hint grants no access. The server rechecks the edition on submission.
                if sid in meta and meta[sid]["newest"] == sid:
                    meta[sid]["weeklyPlan"] = kind.partition(".")[2]
            else:
                meta[sid].setdefault("collectionRoles", []).append(kind)
    if meta and db.execute("SELECT 1 WHERE to_regclass('galpi_shares') IS NOT NULL").fetchone():
        for source,team,document,reviewing in db.execute("""SELECT d.head,d.team,d.id,
                EXISTS(SELECT 1 FROM settings w WHERE w.name=('galpi.review.' || d.id) AND w.value=d.head)
                FROM team_docs d JOIN galpi_shares a ON a.doc=d.id
                WHERE a.owner=? AND d.head IN (SELECT value FROM json_each(?))""",(owner,source_ids)):
            meta[source]["sharedTeam"]=team
            meta[source]["sharedDoc"]=document
            if reviewing: meta[source]["reviewing"]=True
        if history:
            author=db.execute("SELECT display_name FROM galpi_accounts WHERE workspace=?", (owner.removeprefix("@account-"),)).fetchone()
            for info in meta.values():
                if author and author[0]:
                    info["authorName"]=author[0]
            for item in db.execute("""SELECT v.source, v.point, v.restored, coalesce(nullif(a.display_name,''),a.email,CASE WHEN v.author LIKE '@guest:%' THEN substr(v.author,8)||' (게스트)' ELSE '게스트' END) AS display_name,
                    EXISTS(SELECT 1 FROM settings WHERE name=('galpi.recovered.'||v.source)) AS recovered,
                    (SELECT value FROM settings WHERE name=('galpi.review.finished.'||v.source)) AS reviewed,
                    EXISTS(SELECT 1 FROM team_rooms r WHERE r.doc=v.doc) AS opened,
                    (SELECT count(*) FROM team_notes n WHERE n.doc=v.doc AND NOT n.done) AS unresolved
                    FROM team_versions v JOIN galpi_shares g ON g.doc=v.doc
                    LEFT JOIN galpi_accounts a ON a.workspace=v.author
                    WHERE g.owner=? AND v.source IN (SELECT value FROM json_each(?))""",(owner,source_ids)):
                meta[item["source"]].update(recovered=bool(item["recovered"]),reviewed=item["reviewed"],sharedSave=item["point"] is not None,
                    sharedAuthor=item["display_name"],liveRoom=bool(item["opened"]),
                    unresolved=item["unresolved"],restored=bool(item["restored"]) or meta[item["source"]]["restored"])
    rows = db.execute("""SELECT s.id,s.name,s.version,s.approved,s.status,s.warnings,s.created,s.rowid seq,
        (SELECT model FROM galpi_originals o WHERE o.owner=s.owner AND o.record=s.id) AS model_limit,
        EXISTS(SELECT 1 FROM settings a WHERE a.name=('galpi.archived.' || s.id) AND a.value=s.owner) archived
        FROM json_each(?) j CROSS JOIN sources s ON s.id=j.value
        WHERE s.owner=? ORDER BY s.created DESC,s.rowid DESC""",(source_ids,owner))
    result = []
    for row in rows:
        r = dict(row)
        model = r.pop("model_limit")
        if r["version"]!=1:
            meta[r["id"]].pop("authorName",None)
        if model:
            r["onlyModel"] = model
        result.append(dict(r,**meta[r["id"]],**({"approved":0,"pending":True} if r["approved"] is None else {})))
    return result


class FilePage(TypedDict):
    docs: list[dict]
    before: list[int] | None
    counts: NotRequired[list[dict]]
    hits: NotRequired[dict]


def _page_hits(db, owner, docs, evidence):
    from .document_memos import separate
    # Only read the selected editions on this page. Never store snippets in
    # the account catalog, history rows, or the chat attachment metadata.
    hits = {d["id"]: {"kind": "body" if d["id"] in evidence else "name"} for d in docs}
    ids = [evidence[sid][0] for sid in hits if sid in evidence]
    if not ids:
        return hits
    for row in db.execute("""SELECT b.id,b.source,b.body,b.structure FROM json_each(?) k
            JOIN blocks b ON b.id=k.value JOIN sources s ON s.id=b.source WHERE s.owner=?""",
            (dump(ids), owner)):
        sid = row["source"]
        if sid not in hits or evidence[sid][0] != row["id"]:
            continue
        item = dict(row)
        separate(item)
        text = unicodedata.normalize("NFC", item["body"])
        match = re.search(re.escape(evidence[sid][1]), text, re.IGNORECASE)
        if match:
            a, b = match.span()
            hits[sid].update(before=("…" if a > 44 else "") + text[max(0,a-44):a],
                             match=text[a:b], after=text[b:b+54] + ("…" if b+54 < len(text) else ""))
    return hits


def page(db, owner, req, *, limit=40) -> FilePage:
    member(owner)
    if not 1 <= limit <= 40:
        raise ValueError("invalid_internal_page_size")
    evidence = {}
    matches = shared._matching_files(db,owner,req.query,evidence=evidence) if req.query else None
    params = dict(owner=owner,space=req.workspace,match=dump(list(matches or ())),take=limit+1,
                  at=req.before[0] if req.before else None,seq=req.before[1] if req.before else None)
    # Seek by (time,rowid), including files registered in the same second. A
    # matching historical row represents the family for a historical search.
    # Walk the folder or account index in display order. Looking up the series
    # for each visited key avoids joining the entire edition table before LIMIT.
    query = """SELECT k.source,k.created,k.seq FROM galpi_file_keys k WHERE k.owner=:owner"""
    if req.allowed is not None:
        params["allowed"] = int(req.allowed)
        query += " AND EXISTS(SELECT 1 FROM sources f WHERE f.id=k.source AND f.owner=k.owner AND f.approved=:allowed)"
    if req.confirmed:
        query += " AND EXISTS(SELECT 1 FROM galpi_edition_marks m WHERE m.source=k.source AND m.is_final=1)"
    if req.archived:
        query += " AND EXISTS(SELECT 1 FROM settings a WHERE a.name=('galpi.archived.' || k.source) AND a.value=k.owner)"
    if req.shared:
        query += " AND EXISTS (SELECT 1 FROM team_docs d JOIN galpi_shares a ON a.doc=d.id WHERE a.owner=k.owner AND d.head=k.source)"
    if req.hancom:
        query += """ AND EXISTS (SELECT 1 FROM sources f WHERE f.id=k.source AND f.owner=k.owner
                    AND (lower(f.name) LIKE '%.hwp' OR lower(f.name) LIKE '%.hwpx'))"""
    if "workspace" in req.model_fields_set:
        query += " AND k.space IS NULL" if req.workspace is None else " AND k.space=:space"
    if req.before:
        query += " AND (k.created,k.seq)>(:at,:seq)" if req.oldest else " AND (k.created,k.seq)<(:at,:seq)"
    if matches is not None:
        query += " AND k.source IN (SELECT value FROM json_each(:match))"
    query += """ AND (k.space IS NULL OR NOT EXISTS(
        SELECT 1 FROM galpi_editions alt CROSS JOIN galpi_file_keys later ON later.source=alt.source
        WHERE alt.series=(SELECT e.series FROM galpi_editions e WHERE e.source=k.source)
        AND later.owner=k.owner AND later.space=k.space
        AND (later.created,later.seq)>(k.created,k.seq)"""
    if req.confirmed and not (req.latest and matches is not None):
        query += " AND EXISTS(SELECT 1 FROM galpi_edition_marks m WHERE m.source=later.source AND m.is_final=1)"
    if req.archived:
        query += " AND EXISTS(SELECT 1 FROM settings ar WHERE ar.name=('galpi.archived.' || later.source) AND ar.value=later.owner)"
    if matches is not None and not req.latest:
        query += " AND later.source IN (SELECT value FROM json_each(:match))"
    query += (")) ORDER BY k.created,k.seq LIMIT :take" if req.oldest
              else ")) ORDER BY k.created DESC,k.seq DESC LIMIT :take")
    rows = db.execute(query,params).fetchall()
    result: FilePage = {"docs": documents(db,owner,[r[0] for r in rows[:limit]]),
                  "before": list(rows[limit-1][1:]) if len(rows)>limit else None}
    if matches is not None:
        result["hits"] = _page_hits(db, owner, result["docs"], evidence)
    if req.oldest:
        result["docs"].reverse()
    if req.counts:
        result["counts"] = [dict(r) for r in db.execute("""SELECT k.space,
           count(DISTINCT CASE WHEN k.space IS NULL THEN k.source ELSE coalesce(e.series,k.source) END) total
           FROM galpi_file_keys k LEFT JOIN galpi_editions e ON k.source=e.source
           WHERE k.owner=? GROUP BY k.space""",(owner,))]
    return result
