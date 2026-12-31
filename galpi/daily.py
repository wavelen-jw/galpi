"""Daily account memory maintenance inside the existing Galpi application.

Only lightweight pointers are queued. Automatic memory is the sole switch.
The scheduled job never borrows a live session or switches destination.
"""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from galpi.backend.history import extract_range
from galpi.backend.materials import record_order
from galpi.backend.store import digest, dump, now, uid
from . import daily_review as review, personal, recurrence, shared
from .model_usage import record_calls
from .recall import terms

ZONE = ZoneInfo("Asia/Seoul")
PAGE = 16
SCHEMA = """
CREATE TABLE IF NOT EXISTS galpi_daily(
 owner TEXT PRIMARY KEY, model TEXT NOT NULL, destination TEXT NOT NULL, generation TEXT NOT NULL,
 slot INTEGER DEFAULT 0, state TEXT DEFAULT 'ready', added INTEGER DEFAULT 0,
 merged INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0, calls INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS galpi_daily_input(
 turn TEXT PRIMARY KEY, owner TEXT NOT NULL, ready INTEGER NOT NULL, done INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS daily_pending ON galpi_daily_input(owner,done,ready);
CREATE TABLE IF NOT EXISTS galpi_daily_memory(
 memory TEXT PRIMARY KEY, location TEXT, model TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS galpi_daily_off AFTER DELETE ON galpi_daily BEGIN
 DELETE FROM galpi_daily_input WHERE owner=old.owner;
END;
CREATE TRIGGER IF NOT EXISTS galpi_daily_personal_off AFTER UPDATE OF personalize ON users
 WHEN new.personalize=0 BEGIN DELETE FROM galpi_daily WHERE owner=new.id; END;
CREATE TRIGGER IF NOT EXISTS galpi_daily_drop AFTER DELETE ON memories
 WHEN EXISTS (SELECT 1 FROM galpi_daily_memory WHERE memory=old.id) BEGIN
 DELETE FROM record_vectors WHERE owner=old.owner AND record=old.id;
 DELETE FROM galpi_daily_memory WHERE memory=old.id;
END;
CREATE TRIGGER IF NOT EXISTS galpi_daily_relink AFTER UPDATE OF workspace ON turns
 WHEN new.workspace<>old.workspace BEGIN
 DELETE FROM galpi_daily_input WHERE turn=old.id;
 DELETE FROM memories WHERE owner=old.owner AND id IN (SELECT memory FROM galpi_daily_memory)
 AND (source=old.id OR id IN (SELECT memory FROM galpi_memory_basis WHERE turn=old.id));
END;
CREATE TRIGGER IF NOT EXISTS galpi_daily_delete BEFORE DELETE ON turns BEGIN
 DELETE FROM galpi_daily_input WHERE turn=old.id;
 DELETE FROM memories WHERE owner=old.owner AND id IN (SELECT memory FROM galpi_daily_memory)
 AND (source=old.id OR id IN (SELECT memory FROM galpi_memory_basis WHERE turn=old.id));
END;
CREATE TRIGGER IF NOT EXISTS galpi_daily_withdraw AFTER INSERT ON withheld BEGIN
 DELETE FROM galpi_daily_input WHERE turn=new.turn AND owner=new.owner;
 DELETE FROM memories WHERE owner=new.owner AND id IN (SELECT memory FROM galpi_daily_memory)
 AND (source=new.turn OR id IN (SELECT memory FROM galpi_memory_basis WHERE turn=new.turn));
END;
CREATE TRIGGER IF NOT EXISTS galpi_daily_superseded AFTER UPDATE OF active ON memories
 WHEN old.kind='decision' AND new.active=0 BEGIN
 DELETE FROM galpi_daily_input WHERE owner=old.owner AND turn=old.source;
 DELETE FROM memories WHERE owner=old.owner AND kind='experience'
 AND id IN (SELECT memory FROM galpi_daily_memory)
 AND (source=old.source OR id IN (SELECT memory FROM galpi_memory_basis WHERE turn=old.source));
END;
"""


def slot(stamp):
    local = datetime.fromtimestamp(stamp, ZONE)
    boundary = local.replace(hour=3, minute=0, second=0, microsecond=0)
    if local < boundary:
        boundary -= timedelta(days=1)
    return int(boundary.timestamp())


def status(db, owner):
    row = db.execute("SELECT model,slot,state,added,merged,skipped,calls,destination,generation FROM galpi_daily WHERE owner=?",
                     (owner,)).fetchone()
    if not row:
        return None
    previous = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.daily.last."+str(owner),)).fetchone()
    result: dict = dict(row, lastSuccess=int(previous[0]) if previous else None)
    destination = result.pop("destination")
    generation = result.pop("generation")
    active = next((digest(k.encode()) for k,m in getattr(owner,"destinations",{}).items()
                   if m==row["model"]), None)
    if row["state"] == "waiting":
        # No model was contacted. The next scheduler tick can resume this slot.
        result["state"] = "ready" if active == destination else "changed"
    if row["state"] != "running" and (row["state"]!="done" or active!=destination) and not db.execute(
            """SELECT 1 FROM galpi_daily_input i JOIN turns t ON t.id=i.turn AND t.owner=i.owner
               WHERE i.owner=? AND i.done=0 AND t.status<>'trashed' LIMIT 1""",(owner,)).fetchone():
        if row["slot"] and row["state"] != "done":
            result["state"] = "idle"
        return result
    if active is None:
        result["pause"] = "unavailable"
    elif active != destination:
        result["pause"] = "connection"
        if row["state"] != "running" or row["slot"] < slot(now()):
            # Bind consent to this generation and this exact endpoint. Never expose either key.
            result["confirmation"] = digest(dump([generation, active]).encode())
    elif row["state"] == "running" and row["slot"] < slot(now()):
        result["state"] = "incomplete"
    return result


def reconnect(db, owner, key, confirmation):
    from fastapi import HTTPException
    current = status(db, owner)
    if (not current or not confirmation or current.get("confirmation") != confirmation
            or current["model"] != owner.model or owner.destinations.get(key) != owner.model
            or not shared.options(db,owner)["autoMemory"]
            or not db.execute("SELECT 1 FROM users WHERE id=? AND personalize=1",(owner,)).fetchone()):
        raise HTTPException(409,"memory_connection_changed")
    # Preserve pending pointers and the once-per-day fence. No model call on confirmation.
    db.execute("""UPDATE galpi_daily SET destination=?,generation=?,
                  state=CASE WHEN state='waiting' THEN 'waiting' ELSE 'ready' END
                  WHERE owner=?""",(digest(key.encode()),uid(),owner))


def bind(db,owner,key):
    """Pin the active model on enable, or the first eligible send for existing accounts."""
    model = owner.destinations.get(key)
    if model and model != "offline":
        db.execute("""INSERT OR IGNORE INTO galpi_daily(owner,model,destination,generation)
                      VALUES (?,?,?,?)""", (owner,model,digest(key.encode()),uid()))


def enqueue(db, run):
    # The foreground transaction already checks the personalization revision
    # at admission and completion. Do not backfill old or excluded exchanges.
    if (run.provider.key not in run.owner.destinations or not run.receipts or run.receipts[-1].get("learningOff")
            or "forget" in run.receipts[-1].get("memoryActions", ())
            or run.evidence.workspace=="global" or not review.eligible(run.row["question"])):
        return
    bind(db,run.owner,run.provider.key)
    db.execute("""INSERT OR IGNORE INTO galpi_daily_input(turn,owner,ready)
        SELECT ?,owner,? FROM galpi_daily WHERE owner=?
        AND NOT EXISTS(SELECT 1 FROM withheld WHERE owner=? AND turn=?)""",
               (run.turn,now(),run.owner,run.owner,run.turn))


def _root(db, owner, turn):
    row = db.execute("""WITH RECURSIVE chain(id,parent) AS (
        SELECT id,parent FROM turns WHERE owner=? AND id=?
        UNION SELECT t.id,t.parent FROM turns t JOIN chain c ON t.id=c.parent AND t.owner=?
        ) SELECT id FROM chain WHERE parent IS NULL""", (owner,turn,owner)).fetchone()
    return row and row[0]


def _priority(db, owner, epoch, query, rows, count, *, recent=0):
    """Reuse the local record ranker. Do not build a second history index."""
    ranked = record_order(db,owner,epoch,query,rows,dense=False)
    # Leave room for recent corrections whose wording is completely different.
    chosen = {r["id"] for r in rows[:recent]}
    for r in ranked:
        if len(chosen) == count:
            break
        chosen.add(r["id"])
    return [r for r in rows if r["id"] in chosen]


@dataclass(frozen=True)
class Job:
    owner: shared.Member
    slot: int
    epoch: int
    generation: str
    destination: str | None


def _snapshot(db, job, ids, scope, readers):
    """Resolve one work scope. Only owned user text from the opted-in interval is eligible."""
    owner = job.owner
    blocked = shared.blocked(db,owner,owner.model) | shared.blocked_live(db,owner,readers,job.destination,scope)
    grants = [key+"/history=1/web=0" for key in owner.destinations]
    # A source already used for a live user preference isn't a new implicit
    # signal. Confirmed user decisions are eligible only in their own scope.
    sql = """SELECT t.id,t.question AS body,t.created,'' AS title,
                    d.action,d.quote,d.side,d.reusable,d.ended,d.withdrawn
             FROM galpi_daily_input i JOIN turns t ON t.id=i.turn AND t.owner=i.owner
             LEFT JOIN memories m ON m.owner=i.owner AND m.kind='decision' AND m.source=i.turn
             LEFT JOIN galpi_decisions d ON d.memory=m.id
             WHERE i.owner=? AND t.epoch=? AND t.status='completed' AND t.workspace=?
               AND t.provider IN (SELECT value FROM json_each(?)) AND i.ready<?
               AND json_extract(t.receipts,'$[#-1].learningOff') IS NOT 1
               AND (m.id IS NULL OR (m.confirmed AND m.active AND d.side='question' AND m.scope=t.workspace))
               AND NOT EXISTS(SELECT 1 FROM withheld WHERE owner=i.owner AND turn=i.turn)
               AND NOT EXISTS(SELECT 1 FROM memories x WHERE x.owner=i.owner AND x.source=i.turn AND x.kind<>'decision')
               AND NOT EXISTS(SELECT 1 FROM galpi_memory_basis b WHERE b.turn=i.turn)
               AND t.id NOT IN (SELECT value FROM json_each(?)) AND """
    args = (owner,job.epoch,scope,dump(grants),job.slot,dump(sorted(blocked)))
    # Constant selection clauses; owner and turn IDs are parameters.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    fresh = db.execute(sql+"""i.done=0 AND i.turn IN (SELECT value FROM json_each(?))
                              ORDER BY t.rowid""", (*args,dump(ids))).fetchall()
    if not fresh:
        return review.Packet({}, {})
    # Constant selection clauses; owner and turn IDs are parameters.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    past = db.execute(sql+"i.done=1 ORDER BY i.ready DESC,t.rowid DESC LIMIT 96",args).fetchall()
    query = " ".join(dict.fromkeys(w for row in fresh for w in terms(row["body"])))
    prior = _priority(db,owner,job.epoch,query,past,10,recent=2)
    users = {}
    seen = set()
    for new, rows in ((False,reversed(prior)),(True,fresh)):
        for row in rows:
            key = row["id"]
            if key in seen or not review.eligible(row["body"]):
                continue
            seen.add(key)
            root = _root(db,owner,key)
            if not root:
                continue
            text, offset, decision = recurrence.durable(row["body"]), 0, ""
            if row["action"]:
                if (not (scope or row["reusable"]) or row["withdrawn"]
                        or row["ended"] is not None or text.count(row["quote"])!=1):
                    continue
                # Only the explicitly decided fragment is a precedent.
                text, offset, decision = row["quote"], text.index(row["quote"]), row["action"]
            users["U"+str(len(users)+1)] = review.Statement(
                key,root,text,new,datetime.fromtimestamp(row["created"],ZONE).isoformat(),decision,offset)
    notes = {}
    # Only active relevant memories, never a model proposal or an unrelated scope.
    existing = db.execute("""SELECT m.*,d.location,m.kind AS title,c.action FROM active_memories m
        LEFT JOIN galpi_daily_memory d ON m.id=d.memory
        LEFT JOIN galpi_decisions c ON m.id=c.memory
        WHERE m.owner=? AND ((m.scope=? AND m.kind IN
               ('method','preference','experience','work_method','role','background','progress','fact'))
            OR (m.kind='decision' AND m.scope=? AND d.location IS NOT NULL AND c.side='question'
                AND c.ended IS NULL AND (m.scope<>'' OR c.reusable)))
        AND m.confirmed AND m.active AND length(m.body)<=500
        AND m.id NOT IN (SELECT value FROM json_each(?))
        AND (m.source IS NULL OR m.source NOT IN (SELECT value FROM json_each(?)))
        AND NOT EXISTS (SELECT 1 FROM withheld WHERE owner=m.owner AND turn=m.source)
        ORDER BY m.updated DESC,m.rowid DESC""",
        (owner,scope or "global",scope,dump(sorted(blocked)),dump(sorted(blocked)))).fetchall()
    for m in _priority(db,owner,job.epoch,query,existing,12):
        origins=[]
        if m["location"]:
            members = [(m["source"],m["location"]),*db.execute(
                "SELECT turn,location FROM galpi_memory_basis WHERE memory=? ORDER BY turn",(m["id"],))]
            for turn,loc in members:
                row = db.execute("""SELECT question FROM turns t WHERE t.owner=? AND t.id=? AND t.epoch=?
                       AND t.status<>'trashed' AND t.workspace=? AND t.provider IN (SELECT value FROM json_each(?))
                       AND NOT EXISTS(SELECT 1 FROM withheld WHERE owner=t.owner AND turn=t.id)""",
                                 (owner,turn,job.epoch,scope,dump(grants))).fetchone()
                if not row or turn in blocked or not (root:=_root(db,owner,turn)):
                    break
                origins.append((turn,root,loc,extract_range(row,loc)["body"]))
            if len(origins)!=len(members):
                continue
        kind = m["kind"]
        if m["action"]:
            kind = "exclude" if m["action"] == "exclude" else "adopt"
        notes["M"+str(len(notes)+1)] = review.Note(m["id"],kind,m["body"],bool(origins),tuple(origins))
    return review.Packet(users,notes)


def _write(db, job, scope, packet, proposals):
    """Merge only the job's own prior summaries. User-authored entries always win."""
    owner = job.owner
    label = scope or "global"
    seen = {recurrence.key(m["body"]):m["id"] for m in db.execute(
        "SELECT id,body FROM memories WHERE owner=? AND scope=?",(owner,label))}
    consumed, replaced = set(), set()
    added=merged=skipped=0
    for p in proposals:
        validated = review.validated(packet,p)
        if not validated:
            skipped+=1
            continue
        primary, origins, prior = validated
        body = p.body.strip()
        key = recurrence.key(body)
        # Separate complete facts can occur in one message. Don't count a
        # second interpretation of the same span or replace a version twice.
        spans = set(origins.items())
        if (not key or consumed.intersection(spans) or replaced.intersection(prior)
                or (key in seen and seen[key] not in prior)):
            skipped+=1
            continue
        if p.kind in personal.CHOICES:
            from .decisions import record_choice
            # The same authoritative timeline as foreground decisions. Only
            # the user's explicit wording is recorded, never an inferred reason.
            if db.execute("""SELECT 1 FROM galpi_decisions c JOIN memories m ON m.id=c.memory
                 WHERE m.owner=? AND m.scope=? AND c.quote=?""", (owner,scope,body)).fetchone():
                skipped+=1
                continue
            predecessor = None
            if prior:
                predecessor = db.execute("""SELECT m.id,c.action FROM memories m
                    JOIN galpi_decisions c ON c.memory=m.id JOIN galpi_daily_memory d ON d.memory=m.id
                    WHERE m.id=? AND m.owner=? AND m.scope=? AND m.active AND c.ended IS NULL""",
                    (next(iter(prior)),owner,scope)).fetchone()
                if not predecessor:
                    skipped+=1
                    continue
            mid = record_choice(db,owner,primary,scope,p.kind,body,predecessor)
        else:
            mid = uid("M")
            kind = "method" if scope and p.kind=="preference" else p.kind
            db.execute("""INSERT INTO memories(id,owner,body,scope,source,confirmed,active,updated,kind)
                          VALUES(?,?,?,?,?,1,1,?,?)""",(mid,owner,body,label,primary,now(),kind))
            db.executemany("INSERT INTO galpi_memory_basis VALUES(?,?,?)",
                           [(mid,t,l) for t,l in origins.items() if t!=primary])
            # A new contributing turn can have a stricter destination.
            shared.inherit(db,owner,mid,(*origins,*prior))
            for old in prior:
                db.execute("DELETE FROM memories WHERE owner=? AND id=?",(owner,old))
        db.execute("INSERT INTO galpi_daily_memory VALUES(?,?,?)",(mid,origins[primary],owner.model))
        consumed.update(spans)
        replaced.update(prior)
        seen[key]=mid
        if prior:
            merged+=1
        else:
            added+=1
    if added or merged:
        personal.changed(db,owner)
    return added,merged,skipped


class Daily:
    def __init__(self, work):
        self.store = work.state.store
        self.models = work.state.turn_models

    def _claim(self, boundary):
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            # Scan only as far as the first eligible account. A disconnected
            # account must not block other accounts waiting for the same slot.
            after = ""
            while True:
                row = db.execute("""SELECT a.workspace,u.epoch,d.* FROM galpi_daily d JOIN users u ON u.id=d.owner
                    JOIN galpi_accounts a ON d.owner='@account-'||a.workspace
                    WHERE u.personalize=1 AND a.first_login IS NOT NULL AND a.delivering=0
                    AND (d.slot<? OR (d.slot=? AND d.state='waiting' AND d.owner>?))
                    AND EXISTS (SELECT 1 FROM galpi_daily_input i JOIN turns t ON t.id=i.turn AND t.owner=i.owner
                        WHERE i.owner=d.owner AND i.done=0 AND i.ready<? AND t.status<>'trashed')
                    AND NOT EXISTS(SELECT 1 FROM turns WHERE owner=d.owner AND status='running')
                    ORDER BY d.slot,d.owner LIMIT 1""",(boundary,boundary,after,boundary)).fetchone()
                if not row:
                    return
                owner=shared.principal(row["workspace"],row["model"],self.models.for_workspace(db,row["workspace"]))
                key=next((d for d,m in owner.destinations.items() if m==owner.model and
                          digest(d.encode())==row["destination"]), None)
                if not key and row["state"]=="waiting" and row["slot"]==boundary:
                    after = row["owner"]
                    continue
                # Only a pre-dispatch connection pause is retryable in this slot.
                # A crash, timeout or revocation after dispatch retains the daily fence.
                db.execute("""UPDATE galpi_daily SET slot=?,state='running',added=0,merged=0,skipped=0,calls=0
                              WHERE owner=?""",(boundary,row["owner"]))
                return Job(owner,boundary,row["epoch"],row["generation"],key)

    def _guard(self, db, job):
        config = db.execute("""SELECT u.epoch,u.personalize FROM users u JOIN galpi_daily d ON d.owner=u.id
                      JOIN galpi_accounts a ON d.owner='@account-'||a.workspace
                      WHERE u.id=? AND d.generation=? AND d.slot=? AND d.state='running'
                      AND a.first_login IS NOT NULL AND a.delivering=0""",
                            (job.owner,job.generation,job.slot)).fetchone()
        if not config or tuple(config)!=(job.epoch,1) or not shared.options(db,job.owner)["autoMemory"]:
            raise PermissionError("settings")
        allowed = self.models.for_workspace(db,str(job.owner).removeprefix("@account-"))
        provider = allowed.get(job.owner.model)
        if not provider:
            raise PermissionError("unavailable")
        if not job.destination or provider.key != job.destination:
            raise PermissionError("connection")

    def _page(self, job):
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._guard(db,job)
            rows = db.execute("""SELECT i.turn,t.workspace FROM galpi_daily_input i
                JOIN turns t ON t.id=i.turn AND t.owner=i.owner
                WHERE i.owner=? AND i.ready<? AND i.done=0 AND t.status<>'trashed'
                ORDER BY i.ready,i.rowid LIMIT ?""", (job.owner,job.slot,PAGE)).fetchall()
            if not rows:
                return
            scope = rows[0]["workspace"]
            ids = [r["turn"] for r in rows if r["workspace"]==scope]
            packet=_snapshot(db,job,ids,scope,self.store.live_sources)
            # A failed request can also incur usage. Count attempts before
            # closing this local transaction. The model never holds the lock.
            if packet.needed():
                db.execute("UPDATE galpi_daily SET calls=calls+1 WHERE owner=?", (job.owner,))
            return ids,scope,packet

    def _commit(self,job,ids,scope,packet,items):
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._guard(db,job)
            if db.execute("SELECT 1 FROM turns WHERE owner=? AND status='running'", (job.owner,)).fetchone():
                # Updating personalization invalidates an in-flight response. Leave the chat alone.
                raise PermissionError("busy")
            if packet!=_snapshot(db,job,ids,scope,self.store.live_sources):
                raise PermissionError("sources")
            added,merged,skipped=_write(db,job,scope,packet,items)
            db.executemany("UPDATE galpi_daily_input SET done=1 WHERE turn=? AND owner=?",[(k,job.owner) for k in ids])
            db.execute("""UPDATE galpi_daily SET added=added+?,merged=merged+?,skipped=skipped+?
                     WHERE owner=?""",(added,merged,skipped,job.owner))

        if (added or merged) and (index := getattr(self.store,"history_index",None)):
            index.submit_memories(job.owner)

    def _finish(self,job,state):
        with self.store.db() as db:
            result = db.execute("UPDATE galpi_daily SET state=? WHERE owner=? AND slot=? AND generation=?",
                       (state,job.owner,job.slot,job.generation))
            if state == "done" and result.rowcount == 1:
                db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",
                           ("galpi.daily.last."+str(job.owner),str(job.slot)))

    async def run_due(self, stamp=None):
        boundary=slot(now() if stamp is None else stamp)
        count=0
        while (job:=await asyncio.to_thread(self._claim,boundary)):
            count+=1
            started=asyncio.get_running_loop().time()
            state="incomplete"
            reason = ""
            try:
                while (page:=await asyncio.to_thread(self._page,job)):
                    ids,scope,packet=page
                    items=[]
                    if packet.needed():
                        provider = self.models.get(job.owner)
                        receipts = []
                        issued = now()
                        try:
                            async with asyncio.timeout(180):
                                items=await review.analyze(provider, packet, receipts=receipts)
                        finally:
                            await record_calls(self.store, job.owner, provider, receipts, issued)
                    await asyncio.to_thread(self._commit,job,ids,scope,packet,items)
                state="done"
            except PermissionError as exc:
                state="changed"
                if exc.args and exc.args[0] in ("settings","unavailable","connection","busy","sources"):
                    reason = "." + exc.args[0]
            except Exception:
                # No exception messages or provider output in general logs.
                state="failed"
            finally:
                persisted = "waiting" if not job.destination and state=="changed" else state
                await asyncio.to_thread(self._finish,job,persisted)
                if (ops:=getattr(self.store,"ops",None)):
                    ops.record("memory.daily."+state+reason,status=500 if state=="failed" else 200,
                               ms=(asyncio.get_running_loop().time()-started)*1000)
        return count

    async def _loop(self):
        while True:
            try:
                await self.run_due()
                from .work_bin import purge
                await asyncio.to_thread(purge,self.store)
            except Exception:
                # A transient store error must not stop the next scheduled run.
                await asyncio.sleep(60)
                continue
            stamp=now()
            # A chat active at 03:00 should not delay its account by another day.
            await asyncio.sleep(min(300,max(1,slot(stamp)+86400-stamp)))

    @asynccontextmanager
    async def attached(self):
        task=asyncio.create_task(self._loop(),name="galpi-daily-memory")
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
