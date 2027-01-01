import hashlib
import json
import os
import secrets
import re
from .postgres import Primary
import time
import unicodedata
from pathlib import Path
from uuid import uuid4

DEFAULT_DATA_DIR = ".chatnext-dev"


def search_text(value):
    return unicodedata.normalize("NFC", value).casefold()


def studio_turn(db, turn):
    return bool(turn and db.execute("SELECT 1 FROM settings WHERE name=?", ("studio.turn." + turn,)).fetchone())


def visible_answer(value):
    """Search rendered prose while retaining the original for literal queries."""
    if not value:
        return ""
    if not any(c in value for c in "*_~`[|#>"):
        return value
    lines = []
    fence = ""
    for line in value.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = "" if fence else line.lstrip()[:3]
            continue
        if not fence:
            if "|" in line and re.fullmatch(r"[ |:\-]+", line):
                continue
            line = re.sub(r"^\s*(?:#{1,6}|>|[-*+]|\d+\.)\s+", "", line)
            line = re.sub(r"!?\[([^\]\n]+)\]\([^\)\n]+\)", r"\1", line)
            line = re.sub(r"(?<!\\)(\*\*|__|~~|`)(.+?)\1", r"\2", line)
            line = re.sub(r"(?<!\\)\|", " ", line).replace(r"\|", "|")
        lines.append(" ".join(line.split()))
    return "\n".join(lines)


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


class Store:
    live_sources: tuple

    def __init__(self, root):
        self.root = Path(root)
        marker = self.root / ".galpi-primary"
        if self.root.is_symlink() or marker.is_symlink() or not marker.is_file():
            raise RuntimeError("missing_or_invalid_primary")
        self.connections = Primary(json.loads(marker.read_text(encoding="utf-8")))
        with self.db() as db:
            from .objects import object_mount, root_for, require_volume, VOLUME_KEY
            from .navigation import initialize
            db.require_tables("blocks", "galpi_skill_vectors", "galpi_block_windows")
            self.object_mount = object_mount(root)
            self.objects = root_for(db, self.object_mount)
            self.connections.object_root = self.object_mount
            self.file_dir = self.objects / "files"
            if not all(path.is_dir() and not path.is_symlink()
                       for path in (self.file_dir, self.objects / "drafts")):
                raise RuntimeError("object_storage_unavailable")
            volume = db.execute("SELECT value FROM settings WHERE name=?", (VOLUME_KEY,)).fetchone()
            try:
                self.file_volume = volume[0] if volume else self.file_dir.stat()
                require_volume(self.file_dir, self.file_volume)
            except OSError:
                raise RuntimeError("object_storage_unavailable") from None
            initialize(db)

    def scheduler_lock(self):
        return self.connections.scheduler_lock()

    def check_ready(self):
        """Check the connected writer and matching object tree without making a test write."""
        from .objects import VOLUME_KEY, require_volume
        from .postgres import StorageUnavailable

        with self.db() as db:
            writable, volume = db.pg.execute(
                """SELECT NOT pg_is_in_recovery() AND current_setting('transaction_read_only')='off',
                          (SELECT value FROM settings WHERE name=%s)""",
                (VOLUME_KEY,),
            ).fetchone()
        expected = None if isinstance(self.file_volume, os.stat_result) else self.file_volume
        if not writable or volume != expected:
            raise StorageUnavailable("writer_or_volume_changed")
        try:
            require_volume(self.file_dir, self.file_volume)
            for path in (self.file_dir, self.objects / "drafts"):
                if (path.is_symlink() or not path.is_dir() or not os.access(path, os.R_OK | os.W_OK | os.X_OK)
                        or os.statvfs(path).f_flag & os.ST_RDONLY):
                    raise OSError("object_storage_unavailable")
        except OSError:
            raise StorageUnavailable("object_storage_unavailable") from None

    def db(self):
        return self.connections.connect()

    def file_db(self):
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
                if c["owner"].startswith("@account-"):
                    from ..connector_preferences import set_chat
                    set_chat(db, c["owner"].removeprefix("@account-"), c["id"], None)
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
                excerpt = match_excerpt(visible_answer(value), needle) if role == "answer" else None
                if not excerpt:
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
                 remainder=None, studio_sources=(), visible_fragment=False):
        hidden = {
            r[0]
            for r in db.execute("select turn from withheld where owner=?", (owner,))
        }
        target, _, policy = provider.partition("/history=")
        rows = []
        for r in self.history(db, owner, head):
            origin, _, flags = r["provider"].partition("/history=")
            fragment = (visible_fragment and r["id"] == head and r["id"] not in hidden
                        and r["status"] in ("cancelled", "failed", "incomplete")
                        and r["epoch"] == epoch and r["answer"]
                        and any(x.get("operation") == "visible_fragment" for x in json.loads(r["receipts"])))
            if (
                (r["status"] != "completed" and not fragment)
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
                if origin != target or fragment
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
        from .first_send import WINDOW
        self.purge_trash()
        cutoff = now() - days * 86400
        with self.db() as db:
            db.execute("""DELETE FROM items WHERE rowid IN (
                SELECT i.rowid FROM items i JOIN turns t ON i.turn=t.id
                WHERE i.kind='incomplete_output' AND t.status<>'running' AND t.created<? LIMIT 256)""",(cutoff,))
            db.execute("DELETE FROM settings WHERE name>=? AND name<?",
                       ("first.send.", "first.send." + str(now()-WINDOW) + "."))
            for kind in ("account-session", "browser", "session"):
                db.execute("""DELETE FROM settings WHERE name IN (
                    SELECT name FROM settings WHERE name GLOB ? AND substr(value,33,1)=':'
                    AND length(value)>33 AND substr(value,34) NOT GLOB '*[^0-9]*'
                    AND cast(substr(value,34) AS INTEGER)<=? LIMIT 512)""",("work."+kind+".*",now()))
            if not transient or db.execute("SELECT 1 FROM galpi_accounts LIMIT 1").fetchone():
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
                if expired:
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
