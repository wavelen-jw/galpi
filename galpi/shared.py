"""Identity of the personal account models. An adapter is never an ACL.

Only the signed site creates Member instances. Old browser grants and registered
third-party adapters retain their isolated identities. Provider transcripts are
never merged, rewritten or used as cross-model context.
"""
import json
import secrets
import unicodedata

from starlette.exceptions import HTTPException

from . import web_access as access
from .closed_models import SLOTS


PAIR = ("solar", "luna")
ACCOUNT_MODELS = (*PAIR, "inkling", "offline", *SLOTS)
SCHEMA = """
CREATE TABLE IF NOT EXISTS galpi_memory_basis(
    memory TEXT NOT NULL, turn TEXT NOT NULL, location TEXT, PRIMARY KEY(memory,turn));
CREATE INDEX IF NOT EXISTS galpi_basis_turn ON galpi_memory_basis(turn);
DROP VIEW IF EXISTS active_memories;
CREATE VIEW active_memories AS SELECT m.*,m.rowid AS rowid FROM memories m
 WHERE NOT EXISTS(SELECT 1 FROM trash_turns x WHERE x.turn=m.source)
 AND NOT EXISTS(SELECT 1 FROM galpi_memory_basis b JOIN trash_turns x ON x.turn=b.turn WHERE b.memory=m.id);
CREATE TRIGGER IF NOT EXISTS galpi_retire_last_basis BEFORE DELETE ON turns BEGIN
 DELETE FROM memories WHERE owner=old.owner AND id IN (
   SELECT b.memory FROM galpi_memory_basis b WHERE b.turn=old.id AND NOT EXISTS (
     SELECT 1 FROM galpi_memory_basis other WHERE other.memory=b.memory AND other.turn<>old.id
   )
 );
END;
CREATE TRIGGER IF NOT EXISTS galpi_drop_basis AFTER DELETE ON memories BEGIN
 DELETE FROM galpi_memory_basis WHERE memory=old.id;
END;
CREATE TABLE IF NOT EXISTS galpi_live_use(
    owner TEXT NOT NULL, record TEXT NOT NULL, connection TEXT NOT NULL, PRIMARY KEY(owner,record,connection));
CREATE TABLE IF NOT EXISTS galpi_originals(
    record TEXT PRIMARY KEY, owner TEXT NOT NULL, model TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS original_owner ON galpi_originals(owner,model);
CREATE TABLE IF NOT EXISTS galpi_editions(
    source TEXT PRIMARY KEY, series TEXT NOT NULL, origin TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS edition_series ON galpi_editions(series);
CREATE TRIGGER IF NOT EXISTS galpi_drop_old_turn AFTER DELETE ON turns BEGIN
 DELETE FROM galpi_live_use WHERE owner=old.owner AND record=old.id;
 DELETE FROM galpi_originals WHERE record=old.id;
 DELETE FROM galpi_memory_basis WHERE turn=old.id;
END;
CREATE TRIGGER IF NOT EXISTS galpi_drop_old_memory AFTER DELETE ON memories BEGIN
 DELETE FROM galpi_live_use WHERE owner=old.owner AND record=old.id;
 DELETE FROM galpi_originals WHERE record=old.id;
END;
CREATE TRIGGER IF NOT EXISTS galpi_drop_edition AFTER DELETE ON sources BEGIN
 DELETE FROM galpi_live_use WHERE owner=old.owner AND record=old.id;
 DELETE FROM galpi_originals WHERE record=old.id;
 DELETE FROM galpi_editions WHERE source=old.id;
END;
"""


def library(uid, model):
    # The @ prefix cannot be an adapter id.
    return ("@account" if model in ACCOUNT_MODELS else model) + "-" + uid


class Member(str):
    """The database sees one owner id. Routing still uses the authenticated URL."""

    panel_login: str
    organization: str = ""
    organizations: dict[str, str]

    model: str
    destinations: dict[str, str]

    def __new__(cls, value, model, models):
        item = super().__new__(cls, value)
        item.organizations = {}
        item.model = model
        item.destinations = {models[k].key: k for k in ACCOUNT_MODELS if k in models}
        return item


def principal(uid, model, models):
    if model not in ACCOUNT_MODELS:
        return library(uid, model)
    return Member(library(uid, model), model, models)


def same(owner, key, home):
    allowed = getattr(owner, "destinations", {})
    return key == home or (home in allowed and key in allowed)


def options(db, owner):
    if not isinstance(owner, Member):
        return {}
    from .daily import status
    old = db.execute("SELECT 1 FROM galpi_originals WHERE owner=? LIMIT 1", (owner,)).fetchone()
    return dict(commonModels=list(owner.destinations.values()), previousPrivate=bool(old), dailyMemory=status(db,owner),
                autoMemory=not db.execute("SELECT 1 FROM settings WHERE name=?",
                                          (access.key("auto-off", owner),)).fetchone())


def blocked(db, owner, model):
    if not isinstance(owner, Member):
        return frozenset()
    return frozenset(r[0] for r in db.execute(
        "SELECT record FROM galpi_originals WHERE owner=? AND model<>?", (owner, model)))


def blocked_live(db, owner, readers, destination, workspace, *, managed_into=None):
    """A transcript derived from a restricted connector does not grant another model access."""
    if not isinstance(owner, Member):
        return frozenset()
    from .skills import Scope
    scope = Scope(owner, workspace, destination.rsplit("/", 1)[0], 0, False, False)
    valid = [r.connection_id for r in readers if r.enabled(scope)]
    if db.execute("SELECT 1 FROM galpi_live_use WHERE owner=? AND connection LIKE 'share:%' LIMIT 1",(owner,)).fetchone():
        from .sharing import allowed
        valid.extend("share:"+doc["token"] for doc in allowed(db,scope))
    registry = getattr(readers, "registry", None)
    managed = {}
    blocked_records = set()
    for record, claim in db.execute(
        """SELECT record,connection FROM galpi_live_use WHERE owner=?
           AND connection NOT IN (SELECT value FROM json_each(?))""", (owner,json.dumps(valid))):
        if registry and claim.startswith("C."):
            managed.setdefault(claim, set()).add(record)
        else:
            blocked_records.add(record)
    if managed and registry is not None:
        permitted = registry.permitted(db, owner, destination, managed, history=True)
        for claim, records in managed.items():
            # Private meeting inputs and their derived answers require a fresh
            # explicit attachment. Never replay them via automatic chat history.
            if claim not in permitted or claim.split(".")[1] in registry.explicit_only:
                blocked_records.update(records)
            elif managed_into is not None:
                managed_into[claim] = records
    return frozenset(blocked_records)


def ensure(db, uid, models):
    """Claim old stores once in the login transaction, including live sessions.

    Preserve ids, versions, edit links, hashes, search vectors, historical raw
    items and explicit file blocks. New writes use the shared id. Existing records
    are visible to their owner on both screens, but only the original model can
    use them until the member explicitly enables historical sharing.
    """
    access.ensure_libraries(db, uid, [m for m in models if m not in ACCOUNT_MODELS])
    if not any(m in ACCOUNT_MODELS for m in models):
        return
    home = library(uid, PAIR[0])
    from .writing import starters
    starters.ensure(db, home)
    if db.execute("SELECT 1 FROM users WHERE id=?", (home,)).fetchone():
        return
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM users WHERE id=?", (home,)).fetchone():
            return
    old = list(db.execute("SELECT id,epoch,personalize FROM users WHERE id IN (?,?)",
                          [model + "-" + uid for model in PAIR]))
    epoch = max((r["epoch"] for r in old), default=0)
    db.execute("INSERT INTO users(id,org,token,epoch,personalize) VALUES (?,?,?,?,?)",
               (home, "내 대화", secrets.token_hex(32), epoch, all(r["personalize"] for r in old)))
    if not old:
        return
    # A label present in both stores is discoverable only if both opted in.
    permits, denied = set(), set()
    for prior, valid, _ in old:
        model = prior.partition("-")[0]
        allowed = {r[0] for r in db.execute("SELECT workspace FROM galpi_discovery WHERE owner=?", (prior,))}
        used = {r[0] for r in db.execute("""SELECT workspace FROM turns WHERE owner=?
                           UNION SELECT workspace FROM galpi_work_files w JOIN sources s ON w.source=s.id
                           WHERE s.owner=? UNION SELECT scope FROM memories WHERE owner=?""", (prior,)*3)}
        permits |= allowed
        denied |= used - allowed
        db.execute("DELETE FROM galpi_discovery WHERE owner=?", (prior,))
        db.execute("INSERT OR IGNORE INTO galpi_workspaces SELECT ?,name,title FROM galpi_workspaces WHERE owner=?",(home,prior))
        db.execute("DELETE FROM galpi_workspaces WHERE owner=?", (prior,))
        db.execute("""INSERT INTO galpi_originals
            SELECT id,:home,:model FROM turns WHERE owner=:prior
            UNION ALL SELECT id,:home,:model FROM memories WHERE owner=:prior
            UNION ALL SELECT id,:home,:model FROM sources WHERE owner=:prior""", dict(home=home, model=model, prior=prior))
        db.execute("""INSERT INTO galpi_editions SELECT id,
            first_value(id) OVER (PARTITION BY name ORDER BY version,rowid),?
            FROM sources WHERE owner=?""", (model, prior))
        # Do not let a numerically equal old epoch re-authorize invalid answers.
        db.execute("""UPDATE turns SET owner=?,epoch=CASE WHEN epoch=? THEN ? ELSE -1 END,
                    status=CASE WHEN status='running' THEN 'interrupted' ELSE status END WHERE owner=?""",
                   (home, valid, epoch, prior))
        for statement in (
            "UPDATE memories SET owner=? WHERE owner=?",
            "UPDATE sources SET owner=?,approved=coalesce(approved,1) WHERE owner=?",
            "UPDATE chats SET owner=? WHERE owner=?",
            "UPDATE record_vectors SET owner=? WHERE owner=?",
            "UPDATE withheld SET owner=? WHERE owner=?",
        ):
            db.execute(statement, (home, prior))
    db.executemany("INSERT INTO galpi_discovery VALUES(?,?)", [(home, x) for x in permits-denied])


def inherit(db, owner, record, inputs):
    """A copy or answer derived from an old private item retains its boundary.

    Keep the restriction on the result even if the original is later removed.
    Only the member's explicit share action can lift it.
    """
    if not isinstance(owner, Member):
        return
    sources = [k for k in inputs if k]
    if not sources:
        return
    db.execute("""INSERT OR IGNORE INTO galpi_live_use SELECT owner,?,connection FROM galpi_live_use
               WHERE owner=? AND record IN (SELECT value FROM json_each(?))""",
               (record,owner,json.dumps(sources)))
    rows = db.execute("""SELECT DISTINCT model FROM galpi_originals WHERE owner=?
                      AND record IN (SELECT value FROM json_each(?))""", (owner,json.dumps(sources))).fetchall()
    if len(rows)>1:
        raise HTTPException(403, "previous_private")
    if rows:
        prior = db.execute("SELECT model FROM galpi_originals WHERE owner=? AND record=?", (owner,record)).fetchone()
        if prior and prior[0] != rows[0][0]:
            raise HTTPException(403, "previous_private")
        if not prior:
            db.execute("INSERT INTO galpi_originals VALUES(?,?,?)",(record,owner,rows[0][0]))


def inherit_turn(db, run):
    view = run.store
    if not isinstance(run.owner, Member) or not getattr(view,"common", False):
        return
    sources = {r["source"] for r in run.evidence.refs}
    live = [s.connection_id for s in view.store.live_sources
            if any(key.startswith("G."+s.name+".") for key in sources)]
    live.extend("share:"+key.split(".")[2].split("_")[0] for key in sources if key.startswith("G.shared_files."))
    live.extend(key.rsplit(".",1)[0] for key in sources if key.startswith("C."))
    if live:
        db.executemany("INSERT OR IGNORE INTO galpi_live_use VALUES(?,?,?)",
                       [(run.owner,run.turn,k) for k in live])
    elif not db.execute("""SELECT 1 FROM galpi_originals WHERE owner=? UNION ALL
                        SELECT 1 FROM galpi_live_use WHERE owner=? LIMIT 1""",(run.owner,run.owner)).fetchone():
        return
    inherit(db, run.owner, run.turn, used_records(run))


def used_records(run):
    view = run.store
    parent = getattr(run.params, "resume_of", None)
    return (({parent} if parent else set()) | {t["id"] for t in view.rows} | view.files | view.editor_origins | run.evidence.used_memories
            | {r["source"] for r in run.evidence.refs})


def share_existing(db, owner):
    if not isinstance(owner, Member) or not set(PAIR)<=set(owner.destinations.values()):
        raise HTTPException(403, "account_library_unavailable")
    db.execute("BEGIN IMMEDIATE")
    # No approved flag, withheld turn or workspace permission changes here.
    db.execute("DELETE FROM galpi_originals WHERE owner=?", (owner,))
    return options(db, owner)


def series(db, source):
    rec = db.execute("SELECT series,origin FROM galpi_editions WHERE source=?", (source,)).fetchone()
    return tuple(rec) if rec else (None, "")


def latest(db, owner, name, base):
    """Independently named v1 editions from two old stores never overwrite each other."""
    if base and isinstance(owner, Member):
        from .editions import family
        return family(db,owner,base)[0]["id"]
    row = db.execute("""SELECT id FROM sources WHERE owner=? AND name=?
                       ORDER BY version DESC,rowid DESC LIMIT 1""", (owner, name)).fetchone()
    return row[0] if row else None


def spellings(name):
    """Korean filenames may arrive composed or decomposed on different devices."""
    return name,unicodedata.normalize("NFC",name),unicodedata.normalize("NFD",name)


def register_upload(db, owner, sid, name, workspace=None):
    """Follow an unambiguous same-name history only inside this workspace.
    Split histories and imported per-provider versions stay independent.
    """
    groups = db.execute("""SELECT DISTINCT e.series FROM sources s JOIN galpi_editions e ON e.source=s.id
                 LEFT JOIN galpi_work_files f ON f.source=s.id
                 WHERE s.owner=? AND s.name IN (?,?,?) AND e.origin=''
                   AND (CASE WHEN f.source IS NULL THEN '' ELSE nullif(f.workspace,'') END)=?
                 LIMIT 2""", (owner,*spellings(name),workspace or "")).fetchall()
    series=groups[0][0] if len(groups)==1 else sid
    # An unrelated chat attachment with the same name is not a share action.
    if series!=sid and db.execute("SELECT 1 WHERE to_regclass('galpi_shares') IS NOT NULL").fetchone():
        from .sharing import lookup
        share=lookup(db,owner,workspace or "",series)
        if share and not share["parent"]:
            series=sid
    db.execute("INSERT INTO galpi_editions VALUES(?,?,'')",(sid,series))


def _matching_files(db, owner, query, *, evidence=None):
    """Intersect per-file hits. Different terms can occur in different blocks."""
    terms = dict.fromkeys(unicodedata.normalize("NFC", query).split())
    matches = None
    # Use indexed terms to narrow the more expensive short-word scans first.
    for term in sorted(terms, key=lambda t: len(t) < 3):
        decomposed = unicodedata.normalize("NFD", term)
        # Retain the trigram fast path. Only matching blocks with review
        # boundaries need a second look; do not fetch ordinary document bodies.
        variants = (term.lower(), decomposed.lower())
        narrow = "" if matches is None else " AND s.id IN (SELECT value FROM json_each(?))"
        limit = () if matches is None else (json.dumps(list(matches)),)
        filename = """SELECT s.id, NULL, NULL FROM sources s WHERE s.owner=? AND
            (instr(lower(s.name),lower(?)) OR instr(lower(s.name),lower(?)))""" + narrow
        if len(term) >= 3:
            blocks = "idx JOIN blocks b ON b.id=idx.rowid"
            condition = "idx MATCH ?"
            params = (" OR ".join('"'+v.replace('"','""')+'"' for v in dict.fromkeys((term,decomposed))),)
        else:
            blocks = "blocks b"
            condition = "(instr(lower(b.body),lower(?)) OR instr(lower(b.body),lower(?)))"
            params = (term, decomposed)
        # Keep at most one ordinary block ID per file for a page preview.
        # Review blocks remain separate until their body has been checked.
        group = " GROUP BY 1,2" if evidence is not None else ""
        hit = "min(b.id)" if evidence is not None else "NULL"
        rows = db.execute(filename + """
            UNION SELECT s.id, CASE WHEN instr(b.structure,'"notes"')>0 THEN b.id END, """ + hit +
            " FROM " + blocks + " JOIN sources s ON s.id=b.source WHERE s.owner=? AND " + condition + narrow + group,
            (owner, term, decomposed, *limit, owner, *params, *limit))
        keys, review, ordinary, named = set(), {}, {}, set()
        for sid, block, sample in rows:
            if block is None:
                keys.add(sid)
                if evidence is not None:
                    if sample is None:
                        named.add(sid)
                    else:
                        ordinary[sid] = sample
            else:
                review[block] = sid
        if evidence is not None:
            for sid in ordinary.keys() - named:
                evidence.setdefault(sid, (ordinary[sid], term))
        pending = [key for key, sid in review.items() if sid not in keys]
        if pending:
            from .document_memos import separate
            for row in db.execute("""SELECT b.id,b.source,b.body,b.structure FROM json_each(?) k
                    JOIN blocks b ON b.id=k.value JOIN sources s ON s.id=b.source WHERE s.owner=?""",
                    (json.dumps(pending), owner)):
                if row["source"] not in keys:
                    item = dict(row)
                    separate(item)
                    body = item["body"].lower()
                    if any(t in body for t in variants):
                        keys.add(row["source"])
                        if evidence is not None:
                            evidence.setdefault(row["source"], (row["id"], term))
        matches = keys if matches is None else matches & keys
        if not matches:
            break
    return matches


def catalog(db, owner, query, *, source=None):
    """Keep version families complete, but count blocks only for matching files."""
    from galpi.backend.embeddings import contract
    if not isinstance(owner, Member):
        raise HTTPException(404)
    c = contract()
    matches = {source} if source else _matching_files(db, owner, query)
    if matches is not None and not matches:
        return []
    from .editions import families
    history = {r["id"]:(group[0]["id"], len(group)) for group in families(db, owner,source) for r in group}
    rows = db.execute("""SELECT v.id,e.origin,o.model,
        (SELECT count(*) FROM blocks b WHERE b.source=v.id) AS total,
        CASE WHEN :size>0 THEN (SELECT count(*) FROM blocks b WHERE b.source=v.id
                            AND b.vec_contract=:contract AND length(b.vec)=:size) ELSE 0 END AS ready
      FROM sources v LEFT JOIN galpi_editions e ON e.source=v.id
      LEFT JOIN galpi_originals o ON o.owner=v.owner AND o.record=v.id
      WHERE v.owner=:owner AND v.id IN (SELECT value FROM json_each(:matches) UNION ALL
        SELECT id FROM sources WHERE :matches IS NULL AND owner=:owner)
      ORDER BY v.id""", dict(owner=owner, size=c.dim*8, contract=c.key,
                              matches=None if matches is None else json.dumps(list(matches))))
    return [dict(r, newest=history[r["id"]][0], editions=history[r["id"]][1]) for r in rows]
