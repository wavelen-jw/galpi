"""Account file changes affect the graph of supplied inputs, not unrelated sessions."""
from collections import defaultdict, deque
import json

from .backend.store import dump, uid


def revision(db, owner):
    row = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.files."+owner,)).fetchone()
    return row[0] if row else None


def _inputs(row):
    yield from json.loads(row["attachments"])
    if row["parent"]:
        yield row["parent"]
    for ref in json.loads(row["refs"]):
        yield ref["source"]
    if "documentOrigins" in row["receipts"]:
        for receipt in json.loads(row["receipts"]):
            yield from receipt.get("documentOrigins", ())


def record_inputs(db, run):
    """Persist IDs only until finish replaces the in-flight receipt.

    A different web worker can revoke an auto-read file while stream() is
    waiting. It must know the source even before the answer cites anything.
    """
    origins = set(run.store.editor_origins)
    origins.update(r["source"] for r in run.evidence.refs if r["source"].startswith(("T","D")))
    if origins:
        db.execute("UPDATE turns SET receipts=? WHERE owner=? AND id=? AND status='running'",
                   (dump([{"documentOrigins":sorted(origins)}]),run.owner,run.turn))


def revoke(db, owner, source):
    return revoke_many(db,owner,[source])


def revoke_many(db, owner, sources):
    # No account-wide epoch change. Retire opaque replay and all descendant
    # answers, including auto-retrieved but uncited material and other chats.
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("galpi.files."+owner, uid()))
    users = defaultdict(list)
    running = set()
    for row in db.execute("""SELECT id,parent,attachments,refs,status,
            CASE WHEN instr(receipts,'documentOrigins')>0 THEN receipts ELSE '[]' END AS receipts
            FROM turns WHERE owner=? AND epoch=(SELECT epoch FROM users WHERE id=?)""", (owner,owner)):
        if row["status"]=="running":
            running.add(row["id"])
        for key in set(_inputs(row)):
            if key.startswith(("T","D")):
                users[key].append(row["id"])
    affected = set()
    queue = deque(sources)
    while queue:
        for tid in users.pop(queue.popleft(), ()):
            if tid not in affected:
                affected.add(tid)
                queue.append(tid)
    if affected:
        ids = dump(sorted(affected))
        db.execute("UPDATE turns SET epoch=-2 WHERE owner=? AND id IN (SELECT value FROM json_each(?))",
                   (owner,ids))
        db.execute("DELETE FROM items WHERE turn IN (SELECT value FROM json_each(?))", (ids,))
        db.execute("UPDATE run_leases SET cancelled=1 WHERE turn IN (SELECT value FROM json_each(?))", (ids,))
        db.executemany("DELETE FROM record_vectors WHERE owner=? AND (record=? OR record GLOB ?)",
                       [(owner,tid,tid+"@*") for tid in affected])
    return affected & running


def check_run(db, run, *, current_revision):
    view = run.store
    if view.file_revision == current_revision:
        return
    # The dedicated editor guard rechecks the saved edition on every call.
    # Do not require an attachment grant for it on unrelated file changes.
    # If also attached or cited, it must still pass the retrieval view below.
    origins = view.editor_origins - {getattr(view, "editor_checkpoint", None)}
    used = view.files | origins | {t["id"] for t in view.rows if t["access"] != "question"}
    used.update(ref["source"] for ref in run.evidence.refs)
    used.add(run.turn)
    docs = {k for k in used if k.startswith("D")}
    if docs and db.execute("""SELECT count(*) FROM sources WHERE owner=? AND (approved=1 OR approved IS NULL)
            AND id IN (SELECT value FROM json_each(?))""",(run.owner,dump(sorted(docs)))).fetchone()[0] != len(docs):
        raise PermissionError("permissions_changed")
    if db.execute("""SELECT 1 FROM turns WHERE owner=? AND epoch=-2
            AND id IN (SELECT value FROM json_each(?)) LIMIT 1""",(run.owner,dump(sorted(used)))).fetchone():
        raise PermissionError("permissions_changed")


def editor_allowed(db, owner, turn):
    # Rechecking after explicit restoration may unlock the user's local draft,
    # but never enables old provider replay. Missing sources remain unavailable.
    pending, seen = [turn], set()
    while pending:
        tid = pending.pop()
        if tid in seen:
            continue
        seen.add(tid)
        row = db.execute("""SELECT epoch,parent,attachments,refs,receipts FROM turns
                          WHERE id=? AND owner=?""", (tid,owner)).fetchone()
        if not row:
            return False
        if row["epoch"] != -2:
            continue
        for key in _inputs(row):
            if key.startswith("T"):
                pending.append(key)
            elif key.startswith("D") and not db.execute(
                    "SELECT 1 FROM sources WHERE id=? AND owner=? AND approved=1", (key,owner)).fetchone():
                return False
    return True
