"""Offline maintenance for a Galpi work store. No access via HTTP."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from .backend.objects import mark_volume, object_mount, object_path, require_volume, root_for, VOLUME_KEY
from .pg_transfer import postgres


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@contextmanager
def destination(dest, *sources):
    dest = dest.absolute()
    if (
        dest.exists()
        or dest.is_symlink()
        or any(dest.resolve().is_relative_to(s.resolve()) for s in sources)
    ):
        raise ValueError("use_new_separate_directory")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "snapshot"
        stage.mkdir(mode=0o700)
        yield stage
        if dest.exists():
            raise FileExistsError(dest)
        stage.rename(dest)


def copy_objects(pg, root, dest=None):
    for area, query in (
        ("files", "SELECT DISTINCT hash FROM sources"),
        ("drafts", "SELECT DISTINCT sha FROM galpi_desk WHERE content IS NOT NULL"),
    ):
        if (root / area).is_symlink():
            raise ValueError("linked_object_directory")
        if dest:
            (dest / area).mkdir(mode=0o700)
        if area == "files":
            identity = pg.execute("SELECT value FROM settings WHERE name=%s", (VOLUME_KEY,)).fetchone()
            if identity:
                require_volume(root / area, identity[0])
                if dest:
                    mark_volume(dest / area, identity[0])
        with pg.cursor(name="snapshot_objects") as cursor:
            for (key,) in cursor.execute(query):
                path = object_path(root, area, key)
                if path.is_symlink():
                    raise ValueError("linked_object")
                if dest:
                    path = Path(shutil.copyfile(path, dest / area / key))
                if checksum(path) != key:
                    raise ValueError("object_hash_mismatch")


def tree(root):
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("unsupported_snapshot_entry")
        if path.is_file():
            yield path


def manifest(root):
    return {
        p.relative_to(root).as_posix(): checksum(p)
        for p in tree(root)
        if p != root / "manifest.json"
    }


@contextmanager
def _store(root, *, readonly):
    from .backend.postgres import select_schema
    from .pg_primary import MARKER, check_work_store

    check_work_store(root)
    marker = json.loads((root / MARKER).read_bytes())
    with postgres() as pg:
        if readonly:
            pg.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        select_schema(pg, marker)
        if not readonly:
            pg.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (marker["schema"],))
        src = root_for(pg, object_mount(root))
        yield pg, src


def relocate(root, dest):
    """Verified copy first, then switch the pointer. Retain the originals."""
    if "GALPI_OBJECT_ROOT" in os.environ:
        raise ValueError("unset_object_root_before_relocation")
    with _store(root, readonly=False) as (db, src):
        with destination(dest, root, src) as stage:
            copy_objects(db, src, stage)
        db.execute("UPDATE settings SET value=%s WHERE name='objects.path'", (str(dest.resolve()),))


def usage(root, previous=None):
    with _store(root, readonly=True) as (db, src):
        by_owner = defaultdict(dict)

        def measure(col, sql):
            for owner, value in db.execute(sql):
                by_owner[owner][col] = int(value or 0)

        measure("chats", "SELECT owner,count(*) FROM chats GROUP BY owner")
        measure("turns", "SELECT owner,count(*) FROM turns GROUP BY owner")
        measure("memories", "SELECT owner,count(*) FROM memories GROUP BY owner")
        measure("sources", "SELECT owner,count(*) FROM sources GROUP BY owner")
        measure(
            "message_bytes",
            "SELECT owner,sum(octet_length(question)+octet_length(answer)) FROM turns GROUP BY owner",
        )
        measure(
            "text_bytes",
            "SELECT s.owner,sum(octet_length(b.body)) FROM blocks b JOIN sources s ON s.id=b.source GROUP BY s.owner",
        )
        if db.execute("SELECT to_regclass('galpi_vector_pool') IS NOT NULL").fetchone()[0]:
            measure("document_vectors", """SELECT s.owner,sum(length(b.vec)) FROM galpi_read_blocks b
                    JOIN sources s ON s.id=b.source GROUP BY s.owner""")
            measure("history_vectors", "SELECT owner,sum(length(vec)) FROM galpi_read_records GROUP BY owner")
            measure("unique_embedding_bytes", "SELECT owner,sum(length(payload)) FROM galpi_vector_pool GROUP BY owner")
        else:
            measure(
                "document_vectors",
                "SELECT s.owner,sum(length(b.vec)) FROM blocks b JOIN sources s ON s.id=b.source GROUP BY s.owner",
            )
            measure(
                "history_vectors",
                "SELECT owner,sum(length(vec)) FROM record_vectors GROUP BY owner",
            )
        measure("draft_bytes", "SELECT owner,sum(content) FROM galpi_desk GROUP BY owner")
        measure(
            "window_vectors",
            """SELECT s.owner,sum(length(v.vec)) FROM galpi_skill_vectors v
               JOIN sources s ON v.kind='source' AND s.id=v.item GROUP BY s.owner""",
        )
        for owner, key in db.execute("SELECT DISTINCT owner,hash FROM sources"):
            entry = by_owner[owner]
            entry["original_bytes"] = (
                entry.get("original_bytes", 0)
                + object_path(src, "files", key).stat().st_size
            )
        total = sum(
            p.stat().st_size for area in ("files", "drafts") for p in tree(src / area)
        )
        sql = int(db.execute(
            """SELECT coalesce(sum(pg_total_relation_size(c.oid)),0)
               FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname=current_schema() AND c.relkind IN ('r','S')"""
        ).fetchone()[0])
        result = dict(
            timestamp=int(time.time()),
            owners=dict(by_owner),
            object_bytes=total,
            postgres_bytes=sql,
            total_bytes=total + sql,
        )
        if previous:
            result["growth_bytes"] = total + sql - previous["total_bytes"]
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["usage", "relocate"])
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--quiesced", action="store_true")
    a = parser.parse_args()
    os.umask(0o077)
    if a.action == "usage":
        result = usage(a.root, json.loads(a.previous.read_text()) if a.previous else None)
    else:
        if not a.quiesced or not a.out:
            parser.error("Stop all writers, then pass --quiesced and a new --out path")
        relocate(a.root, a.out)
        result = {"objects": str(a.out.resolve())}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
