"""Immutable objects. Only publish staged writes while holding the metadata lock."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


def root_for(db):
    entry = db.execute(
        "SELECT value FROM settings WHERE name='objects.path'"
    ).fetchone()
    if entry:
        return Path(entry[0])
    return Path(db.execute("PRAGMA database_list").fetchone()[2]).parent


def object_path(root, area, key):
    if area not in ("files", "drafts") or not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("invalid_object_id")
    return root / area / key


@contextmanager
def staged(path, data):
    """Write and flush outside SQLite. Rename on the same volume before DB commit."""
    pending = path.parent / ".pending"
    pending.mkdir(exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=pending, prefix="write-", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()

            def publish():
                os.replace(tmp, path)
                fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)

            yield publish
        finally:
            tmp.unlink(missing_ok=True)


def draft_bytes(db, content, key):
    raw = (
        content
        if isinstance(content, bytes)
        else object_path(root_for(db), "drafts", key).read_bytes()
    )
    if sha256(raw).hexdigest() != key or (
        isinstance(content, int) and len(raw) != content
    ):
        raise ValueError("invalid_draft")
    return raw


def externalize(store):
    """Idempotent, one old BLOB at a time. A newer checkpoint always wins."""
    moved = 0
    with store.db() as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='galpi_desk'"
        ).fetchone():
            return moved
        last = 0
        while row := db.execute(
            """SELECT rowid,head,content,sha FROM galpi_desk
                WHERE rowid>? AND typeof(content)='blob' ORDER BY rowid LIMIT 1""",
            (last,),
        ).fetchone():
            last, head, content, key = row
            raw = draft_bytes(db, content, key)
            with staged(object_path(store.objects, "drafts", key), raw) as publish:
                db.execute("BEGIN IMMEDIATE")
                if db.execute(
                    """UPDATE galpi_desk SET content=? WHERE rowid=? AND head=? AND sha=?
                          AND typeof(content)='blob'""",
                    (len(raw), last, head, key),
                ).rowcount:
                    publish()
                    moved += 1
                db.commit()
    return moved


def collect(store):
    import time

    for area in ("files", "drafts"):
        pending = store.objects / area / ".pending"
        if pending.is_dir():
            for path in pending.glob("write-*"):
                try:
                    if path.is_file() and time.time() - path.stat().st_mtime > 86400:
                        path.unlink(missing_ok=True)
                except FileNotFoundError:
                    pass
    with store.db() as db:
        for _ in range(16):
            db.execute("BEGIN IMMEDIATE")
            pending = db.execute(
                "SELECT area,key FROM retired_objects LIMIT 64"
            ).fetchall()
            for area, key in pending:
                query = (
                    "SELECT 1 FROM sources WHERE hash=? LIMIT 1"
                    if area == "files"
                    else "SELECT 1 FROM galpi_desk WHERE sha=? LIMIT 1"
                )
                if not db.execute(query, (key,)).fetchone() and re.fullmatch(
                    "[0-9a-f]{64}", key
                ):
                    object_path(store.objects, area, key).unlink(missing_ok=True)
                db.execute(
                    "DELETE FROM retired_objects WHERE area=? AND key=?", (area, key)
                )
            db.commit()
            if not pending:
                return
