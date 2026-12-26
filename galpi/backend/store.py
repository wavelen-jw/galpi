import hashlib
import os
import json
import secrets
from .connections import Local
import time
import unicodedata
from pathlib import Path
from uuid import uuid4


def search_text(value):
    return unicodedata.normalize("NFC", value).casefold()


def studio_turn(db, turn):
    return bool(turn and db.execute("SELECT 1 FROM settings WHERE name=?", ("studio.turn." + turn,)).fetchone())


def match_excerpt(value, needle):
    """Match within one speaker. Slice the NFC text, never casefolded offsets."""
    text = unicodedata.normalize("NFC", value or "")
    folded = text.casefold()
    start = folded.find(needle)
    if start < 0:
        return None
    end = start + len(needle)
    if len(folded) != len(text):
        # Some letters expand when folded. Highlight complete letters only.
        pos, left = 0, None
        for index, char in enumerate(text):
            pos += len(char.casefold())
            if left is None and pos > start:
                left = index
            if pos >= end:
                start, end = left if left is not None else index, index + 1
                break
    end = min(end, start + 90)
    return {"before": ("…" if start > 42 else "") + text[max(0, start-42):start],
            "hit": text[start:end],
            "after": text[end:end+60] + ("…" if len(text) > end+60 else "")}


def uid(prefix=""):
    return prefix + uuid4().hex[:16]


def now():
    return int(time.time())


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, org TEXT NOT NULL, token TEXT UNIQUE NOT NULL, epoch INTEGER DEFAULT 0, personalize INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY, owner TEXT, title TEXT, head TEXT, updated INTEGER);
CREATE TABLE IF NOT EXISTS chat_trash(chat TEXT PRIMARY KEY, deleted INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS chat_trash_deleted ON chat_trash(deleted);
CREATE TRIGGER IF NOT EXISTS chat_trash_removed AFTER DELETE ON chats BEGIN DELETE FROM chat_trash WHERE chat=old.id; END;
CREATE VIEW IF NOT EXISTS active_chats AS SELECT c.*,c.rowid AS rowid FROM chats c
    WHERE NOT EXISTS(SELECT 1 FROM chat_trash x WHERE x.chat=c.id);
CREATE TABLE IF NOT EXISTS turns(id TEXT PRIMARY KEY, owner TEXT, parent TEXT, question TEXT, answer TEXT DEFAULT '', status TEXT,
    attachments TEXT, epoch INTEGER, provider TEXT, created INTEGER, refs TEXT DEFAULT '[]', receipts TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS trash_turns(turn TEXT PRIMARY KEY, status TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS trash_turn_removed AFTER DELETE ON turns BEGIN DELETE FROM trash_turns WHERE turn=old.id; END;
CREATE TABLE IF NOT EXISTS items(turn TEXT, seq INTEGER, kind TEXT, body TEXT, PRIMARY KEY(turn,seq));
CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY,owner TEXT,name TEXT,hash TEXT,version INTEGER,approved INTEGER,status TEXT,warnings TEXT,created INTEGER);
CREATE TABLE IF NOT EXISTS blocks(id INTEGER PRIMARY KEY,source TEXT,n INTEGER,loc TEXT,body TEXT,structure TEXT,vec BLOB, UNIQUE(source,n));
CREATE VIRTUAL TABLE IF NOT EXISTS idx USING fts5(body,content='blocks',content_rowid='id',tokenize='trigram');
CREATE TRIGGER IF NOT EXISTS block_insert AFTER INSERT ON blocks BEGIN INSERT INTO idx(rowid,body) VALUES(new.id,new.body); END;
CREATE TRIGGER IF NOT EXISTS block_delete AFTER DELETE ON blocks BEGIN INSERT INTO idx(idx,rowid,body) VALUES('delete',old.id,old.body); END;
CREATE TABLE IF NOT EXISTS withheld(owner TEXT,turn TEXT,PRIMARY KEY(owner,turn));
CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY,owner TEXT,body TEXT,scope TEXT,source TEXT,confirmed INTEGER,active INTEGER,updated INTEGER);
CREATE VIEW IF NOT EXISTS active_memories AS SELECT m.*,m.rowid AS rowid FROM memories m
    WHERE NOT EXISTS(SELECT 1 FROM trash_turns x WHERE x.turn=m.source);
CREATE TABLE IF NOT EXISTS record_vectors(owner TEXT,record TEXT,fingerprint TEXT,vec BLOB,PRIMARY KEY(owner,record));
CREATE TABLE IF NOT EXISTS document_outlines(source TEXT PRIMARY KEY, hash TEXT, parser TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS source_media(source TEXT, name TEXT, loc TEXT, mime TEXT, data BLOB, PRIMARY KEY(source,name));
CREATE TRIGGER IF NOT EXISTS media_delete AFTER DELETE ON sources BEGIN DELETE FROM source_media WHERE source=old.id; END;
CREATE TRIGGER IF NOT EXISTS outline_delete AFTER DELETE ON sources BEGIN DELETE FROM document_outlines WHERE source=old.id; END;
CREATE TRIGGER IF NOT EXISTS outline_revoke AFTER UPDATE OF approved ON sources WHEN new.approved=0 BEGIN DELETE FROM document_outlines WHERE source=new.id; END;
CREATE TABLE IF NOT EXISTS galpi_skill_vectors(
 kind TEXT NOT NULL,item TEXT NOT NULL,fingerprint TEXT NOT NULL,contract TEXT NOT NULL,
 vec BLOB, PRIMARY KEY(kind,item,fingerprint));
CREATE TRIGGER IF NOT EXISTS skill_vectors_delete AFTER DELETE ON sources BEGIN
 DELETE FROM galpi_skill_vectors WHERE kind='source' AND item=old.id; END;
CREATE TRIGGER IF NOT EXISTS skill_vectors_revoke AFTER UPDATE OF approved ON sources WHEN new.approved=0 BEGIN
 DELETE FROM galpi_skill_vectors WHERE kind='source' AND item=new.id; END;
CREATE INDEX IF NOT EXISTS source_digest ON sources(hash);
CREATE INDEX IF NOT EXISTS chat_owner_recent ON chats(owner,updated DESC);
CREATE INDEX IF NOT EXISTS turn_running ON turns(owner,id) WHERE status='running';
CREATE INDEX IF NOT EXISTS transient_items ON items(turn) WHERE kind='incomplete_output';
CREATE TABLE IF NOT EXISTS retired_objects(area TEXT, key TEXT, PRIMARY KEY(area,key));
CREATE TRIGGER IF NOT EXISTS retire_file AFTER DELETE ON sources WHEN old.hash IS NOT NULL BEGIN
 INSERT OR IGNORE INTO retired_objects VALUES('files',old.hash); END;
CREATE INDEX IF NOT EXISTS source_owner ON sources(owner,approved);
CREATE INDEX IF NOT EXISTS turn_owner ON turns(owner,epoch);
"""


class Store:
    live_sources: tuple

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker = self.root / ".galpi-primary"
        if marker.is_symlink() or (os.getenv("GALPI_REQUIRE_PRIMARY") == "1" and
                (self.root / ".galpi").exists() and not marker.is_file()):
            raise RuntimeError("missing_or_invalid_primary")
        if marker.exists():
            from .postgres import Primary
            self.connections = Primary(json.loads(marker.read_text()))
        else:
            self.connections = Local(self.root / "chat.sqlite")
        with self.db() as db:
            from .objects import root_for
            from .runs import SCHEMA as RUN_SCHEMA
            db.executescript(SCHEMA + RUN_SCHEMA)
            from .navigation import initialize
            initialize(db)
            self.objects = root_for(db)
            self.file_dir = self.objects / "files"
            if self.objects.resolve() != self.root.resolve() and not all(
                    (self.objects / area).is_dir() for area in ("files", "drafts")):
                raise RuntimeError("object_storage_unavailable")
            for path in (self.file_dir, self.objects / "drafts"):
                path.mkdir(mode=0o700, exist_ok=True)
            for table, column, default in (
                ("turns", "workspace", ""),
                ("memories", "kind", "preference"),
                ("blocks", "vec_contract", ""),
                ("blocks", "vec_digest", ""),
                ("blocks", "vec_plain", ""),
                ("record_vectors", "contract", ""),
            ):
                if column not in {
                    # Migration identifiers and defaults come from the literal tuple above.
                    # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                    r["name"] for r in db.execute(f"pragma table_info({table})")
                }:
                    # Migration identifiers and defaults come from the literal tuple above.
                    # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                    db.execute(
                        f"alter table {table} add column {column} text not null default '{default}'"
                    )

            db.execute("""CREATE INDEX IF NOT EXISTS block_embedding_input ON blocks(vec_digest)
                         WHERE vec_digest<>'' AND vec IS NOT NULL""")

    def db(self):
        return self.connections.connect()

    def file_db(self):
        if isinstance(self.connections, Local):
            return self.db()
        return self.connections.connect(file_lookup=True)

    def bind_destination(self, destination):
        with self.db() as db:
            db.execute("begin immediate")
            previous = db.execute(
                "select value from settings where name='destination'"
            ).fetchone()
            if previous and previous[0] != destination:
                db.execute("update sources set approved=0")
                db.execute("update users set personalize=0")
                for (owner,) in db.execute("select id from users").fetchall():
                    self.invalidate(db, owner)
            db.execute(
                "insert or replace into settings values('destination',?)",
                (destination,),
            )

    def identity(self, org):
        token = secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute(
                "insert into users(id,org,token) values(?,?,?)",
                (uid(), org, digest(token.encode())),
            )
        return token

    def history(self, db, owner, head, limit=None):
        rows = []
        while head and (limit is None or len(rows)<limit):
            row = db.execute(
                "select * from turns where owner=? and id=?", (owner, head)
            ).fetchone()
            if not row:
                break
            rows.append(dict(row))
            head = row["parent"]
        return rows[::-1]

    @staticmethod
    def reachable(db, owner, heads):
        return {r[0] for r in db.execute("""WITH RECURSIVE path(id) AS (
            SELECT value FROM json_each(?) UNION
            SELECT t.parent FROM path p JOIN turns t ON t.id=p.id
              WHERE t.owner=? AND t.parent IS NOT NULL
            ) SELECT id FROM path WHERE id IS NOT NULL""", (dump(heads),owner))}

    def head_ids(self, db, owner, *, active=False, trash=False):
        if active:
            if trash:
                return []
            query = "SELECT head FROM active_chats WHERE owner=? AND head IS NOT NULL"
        elif trash:
            query = "SELECT c.head FROM chats c JOIN chat_trash x ON x.chat=c.id WHERE c.owner=? AND c.head IS NOT NULL"
        else:
            query = "SELECT head FROM chats WHERE owner=? AND head IS NOT NULL"
        return [r[0] for r in db.execute(query,(owner,))]

    def trash_chat(self, db, owner, chat):
        db.execute("INSERT INTO chat_trash VALUES (?,?)",(chat["id"],now()))
        hidden = self.reachable(db,owner,[chat["head"]]) - self.reachable(db,owner,self.head_ids(db,owner,active=True))
        for tid in hidden:
            db.execute("INSERT OR IGNORE INTO trash_turns SELECT id,status FROM turns WHERE owner=? AND id=?",(owner,tid))
            db.execute("UPDATE turns SET status='trashed' WHERE owner=? AND id=?",(owner,tid))
            db.execute("DELETE FROM record_vectors WHERE owner=? AND (record=? OR record GLOB ?)",(owner,tid,tid+"@*"))

    def restore_chat(self, db, owner, chat):
        db.execute("DELETE FROM chat_trash WHERE chat=?",(chat["id"],))
        for tid in self.reachable(db,owner,[chat["head"]]):
            db.execute("UPDATE turns SET status=(SELECT status FROM trash_turns WHERE turn=?) "
                       "WHERE owner=? AND id=? AND EXISTS(SELECT 1 FROM trash_turns WHERE turn=?)",(tid,owner,tid,tid))
            db.execute("DELETE FROM trash_turns WHERE turn=?",(tid,))

    def purge_trash(self, stamp=None):
        from .objects import collect
        while self._purge_batch(stamp):
            pass
        collect(self)

    def _purge_batch(self, stamp):
        cutoff = (now() if stamp is None else stamp) - 7*86400
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            expired = db.execute("""SELECT c.id,c.owner,c.head FROM chats c JOIN chat_trash x ON x.chat=c.id
                                    WHERE x.deleted<=? LIMIT 8""",(cutoff,)).fetchall()
            for c in expired:
                removed = self.reachable(db,c["owner"],[c["head"]])
                db.execute("DELETE FROM chats WHERE id=?",(c["id"],))
                removed -= self.reachable(db,c["owner"],self.head_ids(db,c["owner"]))
                for tid in removed:
                    db.execute("DELETE FROM items WHERE turn=?",(tid,))
                    db.execute("DELETE FROM turns WHERE id=? AND owner=?",(tid,c["owner"]))
                    db.execute("DELETE FROM settings WHERE name=?", ("studio.turn." + tid,))
                    db.execute("DELETE FROM memories WHERE source=? AND owner=?",(tid,c["owner"]))
                    db.execute("DELETE FROM withheld WHERE turn=? AND owner=?",(tid,c["owner"]))
                    db.execute("DELETE FROM record_vectors WHERE owner=? AND (record=? OR record GLOB ?)",
                               (c["owner"],tid,tid+"@*"))

            return len(expired) == 8

    @staticmethod
    def matching_heads(db, owner, heads, needle):
        """Search only reachable messages. A fork can share a prefix with other chats."""
        if not heads:
            return {}
        # UNION visits each ancestor once, even across branches. Avoid pulling
        # receipts, citations, attachments and opaque provider data into search.
        rows = db.execute(
            """WITH RECURSIVE branch(id) AS (
                  SELECT value FROM json_each(?)
                  UNION
                  SELECT t.parent FROM branch b JOIN turns t ON t.id=b.id
                  WHERE t.owner=? AND t.parent IS NOT NULL
               )
               SELECT t.id,t.parent,t.question,t.answer,t.created
               FROM branch b JOIN turns t ON t.id=b.id WHERE t.owner=?
               AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||t.id)""",
            (dump(heads), owner, owner),
        )
        parents, matched = {}, {}
        for tid, parent, question, answer, created in rows:
            parents[tid] = parent
            for role, value in (("answer", answer), ("question", question)):
                excerpt = match_excerpt(value, needle)
                if excerpt:
                    matched[tid] = dict(excerpt, kind=role, turnId=tid, created=created)
                    break
        # Resolve from the requested heads, memoizing both hits and misses.
        for head in heads:
            path = []
            while head in parents and head not in matched:
                path.append(head)
                head = parents.pop(head)
            if head in matched:
                matched.update(dict.fromkeys(path, matched[head]))
        return matched

    def invalidate(self, db, owner):
        db.execute("delete from record_vectors where owner=?", (owner,))
        db.execute("update users set epoch=epoch+1 where id=?", (owner,))
        db.execute(
            "delete from items where turn in (select id from turns where owner=?)",
            (owner,),
        )

    def add_items(self, db, turn, kind, items):
        seq = db.execute(
            "select coalesce(max(seq),-1)+1 from items where turn=?", (turn,)
        ).fetchone()[0]
        db.executemany(
            "insert into items values(?,?,?,?)",
            ((turn, seq + i, kind, dump(item)) for i, item in enumerate(items)),
        )

    def admitted(self, db, owner, head, epoch, provider, workspace=None, *, share_with=(), visible_policies=(),
                 remainder=None, studio_sources=()):
        hidden = {
            r[0]
            for r in db.execute("select turn from withheld where owner=?", (owner,))
        }
        target, _, policy = provider.partition("/history=")
        rows = []
        for r in self.history(db, owner, head):
            origin, _, flags = r["provider"].partition("/history=")
            if (
                r["status"] != "completed"
                or (r["parent"] is None and r["id"] not in studio_sources and studio_turn(db, r["id"]))
                or (workspace is not None and r["workspace"] != workspace)
            ):
                continue
            if r["id"] in hidden:
                # Only the existing masked remainder may cross a member's
                # approved destinations. Never address or replay the hidden turn.
                granted = (origin in getattr(owner, "destinations", {}) and origin in share_with
                           and target in share_with and (flags == policy or flags in visible_policies))
                if (remainder and (r["provider"] == provider or granted) and r["epoch"] == epoch
                        and (part := remainder(db, r)) is not None):
                    rows.append(part)
                continue
            if (origin.rsplit("/", 1)[0] != target.rsplit("/", 1)[0]
                    or (flags != policy and flags in visible_policies)):
                # Opt-in, current branch only. Never use this grant for replay of
                # provider items, summaries, tool transcripts or opaque state.
                if (origin in share_with and target in share_with
                        and r["epoch"] == epoch and (flags == policy or flags in visible_policies)):
                    rows.append(dict(r, access="shared"))
                continue
            r["access"] = (
                "question"
                if r["epoch"] != epoch or flags != policy
                else "visible"
                if origin != target
                else "raw"
            )
            rows.append(r)
        return rows

    def replay_rows(self, db, rows, originals=False):
        result = []
        for r in rows:
            if r["access"] != "raw":
                result.append({"role": "user", "content": r["question"]})
                if r["access"] in ("visible", "shared"):
                    result.append({"role": "assistant", "content": r["answer"]})
                continue
            for kind, body in db.execute(
                "select kind,body from items where turn=? order by seq", (r["id"],)
            ):
                if kind == "reset" and not originals:
                    result = []
                elif kind in {"input", "output", "tool"} or (
                    not originals and kind in {"compacted", "recovered"}
                ):
                    result.append(json.loads(body))
        return result

    def replay(self, db, owner, head, epoch, provider):
        return self.replay_rows(db, self.admitted(db, owner, head, epoch, provider))

    def prune(self, days, *, transient=False):
        """Only isolated preview data has a business-content TTL."""
        if days < 1:
            raise ValueError("positive_retention_required")
        self.purge_trash()
        cutoff = now() - days * 86400
        with self.db() as db:
            db.execute("""DELETE FROM items WHERE rowid IN (
                SELECT i.rowid FROM items i JOIN turns t ON i.turn=t.id
                WHERE i.kind='incomplete_output' AND t.status<>'running' AND t.created<? LIMIT 256)""",(cutoff,))
            for kind in ("account-session", "browser", "session"):
                db.execute("""DELETE FROM settings WHERE name IN (
                    SELECT name FROM settings WHERE name GLOB ? AND substr(value,33,1)=':'
                    AND length(value)>33 AND substr(value,34) NOT GLOB '*[^0-9]*'
                    AND cast(substr(value,34) AS INTEGER)<=? LIMIT 512)""",("work."+kind+".*",now()))
            if not transient or db.execute("""SELECT 1 FROM sqlite_master WHERE name='galpi_accounts'""").fetchone():
                return
        self._expire_preview(cutoff)

    def _expire_preview(self, cutoff):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            for (owner,) in db.execute("select id from users").fetchall():
                protected = self.reachable(db,owner,self.head_ids(db,owner,trash=True))
                protected_ids = dump(list(protected))
                expired = db.execute(
                    """select id,hash from sources where owner=? and created<? AND id NOT IN (
                        SELECT a.value FROM turns t,json_each(t.attachments) a
                        WHERE t.owner=? AND t.id IN (SELECT value FROM json_each(?)))""",
                    (owner, cutoff,owner,protected_ids),
                ).fetchall()
                if expired and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='galpi_file_links'").fetchone():
                    linked = {r[0] for r in db.execute("""SELECT l.source FROM galpi_file_links l JOIN chats c ON c.id=l.chat
                         JOIN chat_trash x ON x.chat=c.id WHERE c.owner=?""",(owner,))}
                    expired=[r for r in expired if r["id"] not in linked]
                changes = bool(expired)
                for source, h in expired:
                    db.execute("delete from blocks where source=?", (source,))
                    db.execute("delete from sources where id=?", (source,))
                for is_turn, sql, remove in (
                    (True, "select id from turns where owner=? and created<? AND id NOT IN (SELECT value FROM json_each(?))", "delete from turns where id=?"),
                    (False, "select id from memories where owner=? and updated<? AND coalesce(source,'') NOT IN (SELECT value FROM json_each(?))", "delete from memories where id=?"),
                ):
                    ids = [r[0] for r in db.execute(sql, (owner, cutoff,protected_ids))]
                    if ids:
                        changes = True
                    if is_turn:
                        db.executemany(
                            "delete from items where turn=?", [(i,) for i in ids]
                        )
                        db.executemany(
                            "update chats set head=null,title='새 대화' where head=?",
                            [(i,) for i in ids],
                        )
                    db.executemany(remove, [(i,) for i in ids])
                if changes:
                    self.invalidate(db, owner)
        from .objects import collect
        collect(self)
