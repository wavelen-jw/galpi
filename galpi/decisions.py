"""Explicit bookmarks in existing memory, with immutable, user-selected provenance."""
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from galpi.backend.store import uid, now, studio_turn
from .workspace import linked
from .shared import same

SCHEMA = """
CREATE TABLE IF NOT EXISTS galpi_decisions(
  memory TEXT PRIMARY KEY, root TEXT NOT NULL, previous TEXT UNIQUE, action TEXT NOT NULL,
  side TEXT NOT NULL, quote TEXT NOT NULL, reason TEXT NOT NULL, proposal TEXT,
  applied TEXT, reusable INTEGER NOT NULL DEFAULT 0, ended INTEGER, withdrawn INTEGER);
CREATE INDEX IF NOT EXISTS galpi_decision_root ON galpi_decisions(root);
CREATE TRIGGER IF NOT EXISTS galpi_forget_decision AFTER DELETE ON memories
  WHEN old.kind='decision' BEGIN DELETE FROM galpi_decisions WHERE memory=old.id; END;
CREATE TRIGGER IF NOT EXISTS galpi_remove_origin AFTER DELETE ON turns
  BEGIN DELETE FROM memories WHERE kind='decision' AND owner=old.owner AND
   (source=old.id OR id IN (SELECT memory FROM galpi_decisions WHERE proposal=old.id)); END;
"""
NAMES = {"adopt":"채택", "exclude":"제외", "correct":"정정", "restore":"재포함"}


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    chat: str
    turn: str
    side: Literal["question", "answer"]
    quote: str = Field(min_length=1, max_length=4000)
    action: Literal["adopt", "exclude", "correct", "restore"]
    reason: str = Field(default="", max_length=4000)
    previous: str | None = None
    proposal: str | None = None
    applied: str | None = None
    confirmed: bool
    reusable: bool = False


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    quote: str = Field(min_length=1, max_length=4000)
    reason: str = Field(default="", max_length=4000)
    action: Literal["adopt", "exclude"]


def revise(db, owner, mid, edit):
    """New user wording, not a quote attributed to the original author."""
    db.execute("BEGIN IMMEDIATE")
    prior = db.execute("""SELECT m.*,d.action,d.reusable,d.quote,d.reason,d.ended,d.applied
        FROM active_memories m JOIN galpi_decisions d ON m.id=d.memory
        JOIN turns t ON t.id=m.source AND t.owner=m.owner AND t.workspace=m.scope
        WHERE m.owner=? AND m.id=? AND m.confirmed AND NOT EXISTS (
          SELECT 1 FROM withheld WHERE owner=m.owner AND turn=t.id)""", (owner,mid)).fetchone()
    if not prior:
        raise HTTPException(404,"decision_missing")
    if not prior["active"] or prior["ended"] is not None:
        raise HTTPException(409,"decision_superseded")
    if prior["applied"] and (linked(db,prior["applied"]) != prior["scope"] or not db.execute(
            "SELECT 1 FROM sources WHERE owner=? AND id=? AND approved=1", (owner,prior["applied"])).fetchone()):
        raise HTTPException(409,"decision_file_unavailable")
    quote, reason = edit.quote.strip(), edit.reason.strip()
    if not quote:
        raise HTTPException(422,"confirmation_required")
    if (quote == prior["quote"] and reason == prior["reason"]
            and (edit.action == "exclude") == (prior["action"] == "exclude")):
        return {"id":mid}
    replacement = record_choice(db,owner,prior["source"],prior["scope"],edit.action,quote,prior,
                                manual=reason)
    from .personal import changed
    changed(db,owner)
    return {"id":replacement}


def correction(db, owner, scopes):
    # Only a supersession in the visible scope can change an in-flight decision.
    # Memory withdrawals have their own revision. File grants use the store epoch.
    from galpi.backend.store import dump
    row = db.execute("""SELECT m.id FROM active_memories m JOIN galpi_decisions d ON m.id=d.memory
                       WHERE m.owner=? AND m.scope IN (SELECT value FROM json_each(?))
                       AND d.previous IS NOT NULL ORDER BY m.rowid DESC LIMIT 1""",
                     (owner,dump(scopes))).fetchone()
    return row[0] if row else None


def mark(db, store, owner, home, d):
    db.execute("BEGIN IMMEDIATE")
    if not d.confirmed or not d.quote.strip():
        raise HTTPException(422, "confirmation_required")
    chat = db.execute("""SELECT c.head,u.personalize,u.epoch FROM active_chats c JOIN users u ON c.owner=u.id
                         WHERE c.owner=? AND c.id=?
                         AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||c.head)""",(owner,d.chat)).fetchone()
    if not chat or not chat["personalize"]:
        raise HTTPException(403, "personalization_unavailable")
    rows = {t["id"]:t for t in store.history(db, owner, chat["head"])}
    t = rows.get(d.turn)
    if not t or t["status"]!="completed" or not same(owner, t["provider"].partition("/history=")[0], home):
        raise HTTPException(404, "decision_turn_unavailable")
    scope = t["workspace"]
    if (d.quote not in t[d.side] or scope != rows[chat["head"]]["workspace"]
            or (d.side=="answer" and t["epoch"]!=chat["epoch"])):
        raise HTTPException(409, "decision_quote_changed")
    if d.proposal is not None:
        origin = rows.get(d.proposal)
        if (not origin or origin["epoch"]!=chat["epoch"] or origin["workspace"] != scope or origin["status"]!="completed"
                or not same(owner, origin["provider"].partition("/history=")[0], home)
                or list(rows).index(d.proposal)>list(rows).index(d.turn)
                or (d.turn==d.proposal and d.side=="question")):
            raise HTTPException(409, "proposal_unavailable")
    if (studio_turn(db, d.turn) or studio_turn(db, d.proposal)
            or db.execute("SELECT 1 FROM withheld WHERE owner=? AND turn IN (?,?)",
                          (owner,d.turn,d.proposal)).fetchone()):
        raise HTTPException(409,"decision_turn_unavailable")
    if d.applied is not None:
        # Link only a user's explicit attestation to an actual edition stored
        # by the editor in this chat. Saving a document alone means nothing.
        edition = db.execute("""SELECT 1 FROM sources s JOIN galpi_file_links f ON s.id=f.source
                             WHERE s.owner=? AND s.id=? AND s.approved IS NOT 0 AND f.chat=?""",
                             (owner,d.applied,d.chat)).fetchone() if hasattr(store,"editor_links") else None
        if not edition or linked(db,d.applied)!=scope:
            raise HTTPException(409,"decision_file_unavailable")
    if db.execute("""SELECT 1 FROM galpi_decisions d JOIN memories m ON m.id=d.memory
                  WHERE m.owner=? AND m.source=? AND d.side=? AND d.quote=? AND d.ended IS NULL
                  AND m.id<>coalesce(?, '')""",(owner,d.turn,d.side,d.quote,d.previous)).fetchone():
        raise HTTPException(409,"decision_superseded")
    mid, time = uid("M"), now()
    root = mid
    proposal = d.proposal
    if d.previous is not None:
        old = db.execute("""SELECT d.root,m.source,d.proposal,d.side,t.created
                            FROM memories m JOIN galpi_decisions d ON m.id=d.memory
                            JOIN turns t ON t.id=m.source AND t.owner=m.owner
                            WHERE m.owner=? AND m.id=? AND m.scope=? AND m.active AND m.confirmed
                            AND d.ended IS NULL""", (owner,d.previous,scope)).fetchone()
        if (not old or t["created"]<old["created"] or (not scope and old["source"] not in rows)
                or (old["source"] in rows and list(rows).index(old["source"])>list(rows).index(d.turn))):
            raise HTTPException(409, "decision_superseded")
        root = old["root"]
        # Retain the initial suggestion as provenance, never as a new approval.
        if proposal is None:
            proposal = old["proposal"] or (old["source"] if old["side"] == "answer" else None)
        db.execute("UPDATE memories SET active=0 WHERE id=?", (d.previous,))
        db.execute("UPDATE galpi_decisions SET ended=? WHERE memory=?", (time,d.previous))
        # Not a withdrawal. Keep unrelated answers, original proposals and open
        # editor sessions intact. Revoke only the obsolete record and its vector.
        db.execute("DELETE FROM record_vectors WHERE owner=? AND record=?", (owner,d.previous))
    elif d.action in ("correct","restore"):
        raise HTTPException(409,"decision_previous_required")
    body = NAMES[d.action]+" · "+d.quote+("\n사용자 확인 사유 · "+d.reason if d.reason else "")
    db.execute("""INSERT INTO memories(id,owner,body,scope,source,confirmed,active,updated,kind)
                  VALUES (?,?,?,?,?,1,1,?,'decision')""", (mid,owner,body,scope,d.turn,time))
    db.execute("""INSERT INTO galpi_decisions(memory,root,previous,action,side,quote,reason,proposal,applied,reusable)
                  VALUES (?,?,?,?,?,?,?,?,?,?)""",
               (mid,root,d.previous,d.action,d.side,d.quote,d.reason,proposal,d.applied,int(d.reusable and not scope)))
    from .shared import inherit
    inherit(db,owner,mid,(d.turn,d.applied,proposal,d.previous))
    return {"id":mid}


def remove(db, store, owner, mid, *, erase):
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    row = db.execute("""SELECT root,ended FROM galpi_decisions d JOIN memories m ON d.memory=m.id
                        WHERE m.id=? AND m.owner=?""", (mid,owner)).fetchone()
    if not row:
        raise HTTPException(404,"decision_missing")
    if not erase and row["ended"] is not None:
        raise HTTPException(409,"decision_superseded")
    records = db.execute("""SELECT m.id,m.source,d.proposal,d.quote FROM galpi_decisions d JOIN memories m
                            ON m.id=d.memory WHERE m.owner=? AND d.root=?""", (owner,row["root"])).fetchall()
    # Keep the chat originals for their owner. Do not rediscover the same
    # decision through a prior turn or an old model-generated proposal.
    from .personal import retire_copies
    for r in records:
        retire_copies(db,owner,r["id"],r["quote"])
        # An explicit withdrawal preserves the inactive decision history.
        # Drop its daily provenance before invalidating the source turn.
        if getattr(owner,"destinations",None):
            db.execute("DELETE FROM galpi_daily_memory WHERE memory=?", (r["id"],))
        for tid in (r["source"], r["proposal"]):
            if tid:
                db.execute("INSERT OR IGNORE INTO withheld VALUES (?,?)",(owner,tid))
                db.execute("DELETE FROM items WHERE turn=? AND kind='memory_omissions'", (tid,))
                db.execute("DELETE FROM record_vectors WHERE owner=? AND record GLOB ?", (owner,tid+"@*"))
        db.execute("DELETE FROM record_vectors WHERE owner=? AND record=?", (owner,r["id"]))
        if erase:
            db.execute("DELETE FROM memories WHERE owner=? AND id=?",(owner,r["id"]))
    if not erase:
        db.execute("UPDATE memories SET active=0 WHERE id=?", (mid,))
        db.execute("UPDATE galpi_decisions SET withdrawn=1,ended=? WHERE memory=?", (now(),mid))
    from .personal import changed
    changed(db, owner)
    return {"ok":True}


def active(db, evidence):
    spaces = getattr(evidence.store,"search_spaces",(evidence.workspace,))
    branch = None
    rows = db.execute("""SELECT m.*,d.previous,d.side,d.quote,d.proposal,d.applied,d.action,d.reusable,t.created
        FROM memories m JOIN galpi_decisions d ON m.id=d.memory JOIN turns t ON m.source=t.id
        WHERE m.owner=? AND t.owner=m.owner AND t.workspace=m.scope AND m.kind='decision'
        AND m.active AND m.confirmed AND d.ended IS NULL ORDER BY m.updated DESC,m.rowid DESC""",
                      (evidence.owner,))
    for r in rows:
        if r["scope"] not in spaces:
            continue
        if not r["scope"] and not r["reusable"]:
            if branch is None:
                branch = evidence._branch(db)
            if r["source"] not in branch:
                continue
        original = evidence.history_records(db,r["source"], proof=True).fetchone()
        if not original or (r["side"]=="answer" and not original["answer"]):
            continue
        info = dict(action=r["action"], original_side=r["side"], original_time=r["created"],
                    confirmed_at=r["updated"], scope=r["scope"] or ("unscoped" if r["reusable"] else "current_branch"))
        if r["previous"]:
            if branch is None:
                branch = evidence._branch(db)
            if predecessor(db, evidence, r, branch):
                info["supersedes"] = r["previous"]
        if (r["proposal"] and (origin := evidence.history_records(db, r["proposal"], proof=True).fetchone())
                and origin["answer"]):
            info["proposal_turn"]=r["proposal"]
        if r["applied"]:
            version = db.execute("SELECT version FROM sources WHERE id=? AND owner=? AND approved=1",
                                 (r["applied"],evidence.owner)).fetchone()
            if not version or linked(db,r["applied"])!=r["scope"]:
                continue
            info["user_reported_application"]=dict(source=r["applied"],version=version[0])
        yield dict(r, decision=info)


def predecessor(db, evidence, current, branch):
    """One superseded reason, only on explicit related(current). No new read grant."""
    row = db.execute("""
        SELECT m.source,m.updated,d.action,d.side,d.quote,d.reason,d.ended,d.applied,
               d.reusable FROM memories m JOIN galpi_decisions d ON d.memory=m.id
        WHERE m.owner=? AND m.id=? AND m.scope=? AND m.confirmed AND NOT m.active
              AND d.ended IS NOT NULL AND d.withdrawn IS NULL""",
        (evidence.owner, current["previous"], current["scope"])).fetchone()
    if not row or (not current["scope"] and not row["reusable"] and row["source"] not in branch):
        return None
    origin = evidence.history_records(db, row["source"], proof=True).fetchone()
    if not origin or (row["side"] != "manual" and row["quote"] not in (origin[row["side"]] or "")):
        return None
    if row["applied"] and (
        linked(db, row["applied"]) != current["scope"] or not db.execute(
            "SELECT 1 FROM sources WHERE id=? AND owner=? AND approved=1",
            (row["applied"], evidence.owner)).fetchone()
    ):
        return None
    return dict(relation="superseded_decision", source=row["source"], action=row["action"],
                original_side=row["side"], original_time=origin["created"], quote=row["quote"],
                reason=row["reason"], confirmed_at=row["updated"], ended=row["ended"])


def record_choice(db, owner, turn, scope, action, quote, prior, *, manual=None):
    """Called only in a successful turn's transaction after stage + revalidation.

    Unlike the manual bookmark this path never asserts adoption of assistant
    text, a specific file or an inferred reason. Record the user's own words.
    """
    mid, stamp = uid("M"), now()
    previous = prior["id"] if prior else None
    root = mid
    if previous:
        record = db.execute("""SELECT d.root FROM galpi_decisions d JOIN memories m ON m.id=d.memory
             WHERE m.owner=? AND m.scope=? AND m.id=? AND m.active AND d.ended IS NULL""",
                            (owner,scope,previous)).fetchone()
        if not record:
            raise PermissionError("decision_changed")
        root = record["root"]
        db.execute("UPDATE memories SET active=0 WHERE id=?", (previous,))
        db.execute("UPDATE galpi_decisions SET ended=? WHERE memory=?", (stamp,previous))
        db.execute("DELETE FROM record_vectors WHERE owner=? AND record=?", (owner,previous))
        if action=="adopt":
            action="restore" if prior["action"]=="exclude" else "correct"
    side = "manual" if manual is not None else "question"
    reason = manual or ""
    reusable = int(prior["reusable"] if prior and "reusable" in prior.keys() else not scope)
    body = NAMES[action]+" · "+quote+("\n사용자 확인 사유 · "+reason if reason else "")
    db.execute("""INSERT INTO memories(id,owner,body,scope,source,confirmed,active,updated,kind)
                  VALUES (?,?,?,?,?,1,1,?,'decision')""",
               (mid,owner,body,scope,turn,stamp))
    db.execute("""INSERT INTO galpi_decisions(memory,root,previous,action,side,quote,reason,reusable)
                  VALUES(?,?,?,?,?,?,?,?)""",(mid,root,previous,action,side,quote,reason,reusable))
    from .shared import inherit
    inherit(db,owner,mid,(turn,previous))
    return mid
