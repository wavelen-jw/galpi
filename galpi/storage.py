"""Offline maintenance for a Galpi work store. No access via HTTP."""

import argparse
from collections import defaultdict
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

from .backend import objects


def connect(root):
    if os.path.lexists(root / ".galpi-primary"):
        raise ValueError("export_current_postgres_snapshot_first")
    db = sqlite3.connect(
        (root / "chat.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    )
    db.row_factory = sqlite3.Row
    return db


def exists(db, table):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()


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


def objects_copy(db, src, dest=None):
    """Copy and verify each object or, without a destination, verify in place."""
    for area in ("files", "drafts"):
        if dest is not None:
            (dest / area).mkdir(mode=0o700)
        if area == "drafts" and not exists(db, "galpi_desk"):
            continue
        sql = (
            "SELECT DISTINCT hash FROM sources"
            if area == "files"
            else "SELECT DISTINCT sha FROM galpi_desk WHERE typeof(content)='integer'"
        )
        for (key,) in db.execute(sql):
            origin = objects.object_path(src, area, key)
            target = origin if dest is None else dest / area / key
            if origin.is_symlink():
                raise ValueError("linked_file")
            if dest is not None:
                shutil.copyfile(origin, target)
            if checksum(target) != key:
                raise ValueError("damaged_object")


def relocate(root, dest):
    # Stop all writers first. The old files remain intact until explicitly retired.
    with closing(connect(root)) as db:
        src = objects.root_for(db)
        with destination(dest, root, src) as stage:
            objects_copy(db, src, stage)
    with closing(sqlite3.connect(root / "chat.sqlite")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT OR REPLACE INTO settings VALUES ('objects.path',?)",
            (str(dest.resolve()),),
        )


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


def check_sqlite(db):
    if (
        db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("database_integrity")
    db.execute("INSERT INTO idx(idx,rank) VALUES('integrity-check',1)")


def backup(root, dest, links):
    with closing(connect(root)) as db:
        if (
            not links
            and exists(db, "team_rooms")
            and db.execute("SELECT 1 FROM team_rooms").fetchone()
        ):
            raise ValueError("missing_link_snapshot")
        if exists(db, "team_routes"):
            available = {
                hashlib.sha256(
                    json.loads((link / "private.json").read_bytes())["token"].encode()
                ).hexdigest()
                for link in links
            }
            if any(
                node not in available
                for (node,) in db.execute("SELECT DISTINCT node FROM team_routes")
            ):
                raise ValueError("missing_link_peer")
        src = objects.root_for(db)
        with destination(dest, root, src, *links) as stage:
            work = stage / "work"
            work.mkdir(mode=0o700)
            with closing(sqlite3.connect(work / "chat.sqlite")) as copy, copy:
                db.backup(copy)
                copy.execute("DELETE FROM settings WHERE name='objects.path'")
                check_sqlite(copy)
                objects_copy(copy, src, work)
            for name in (".galpi", ".astra-agent"):
                if (root / name).is_file():
                    shutil.copyfile(root / name, work / name)
            for i, path in enumerate(links):
                if (
                    not path.is_dir()
                    or path.is_symlink()
                    or not (path / "private.json").is_file()
                ):
                    raise ValueError("link_workspace_required")
                for _ in tree(path):
                    pass
                shutil.copytree(path, stage / "link" / str(i))
            (stage / "manifest.json").write_text(
                json.dumps(manifest(stage), sort_keys=True)
            )
    return {"manifest_sha256": checksum(dest / "manifest.json")}


def restore(root, dest, expected):
    if checksum(root / "manifest.json") != expected or manifest(root) != json.loads(
        (root / "manifest.json").read_text()
    ):
        raise ValueError("snapshot_mismatch")
    with destination(dest, root) as stage:
        shutil.copytree(root, stage, dirs_exist_ok=True)
        if manifest(stage) != json.loads((root / "manifest.json").read_text()):
            raise ValueError("restored_bytes_mismatch")
        (stage / "manifest.json").unlink()
        with closing(sqlite3.connect(stage / "work/chat.sqlite")) as db:
            check_sqlite(db)
            db.rollback()


def usage(root, previous=None):
    with closing(connect(root)) as db:
        db.execute("BEGIN")
        src = objects.root_for(db)
        by_owner = defaultdict(dict)

        def measure(col, sql):
            for owner, value in db.execute(sql):
                by_owner[owner][col] = value or 0

        measure("chats", "SELECT owner,count(*) FROM chats GROUP BY owner")
        measure("turns", "SELECT owner,count(*) FROM turns GROUP BY owner")
        measure("memories", "SELECT owner,count(*) FROM memories GROUP BY owner")
        measure("sources", "SELECT owner,count(*) FROM sources GROUP BY owner")
        measure(
            "message_bytes",
            "SELECT owner,sum(length(cast(question AS blob))+length(cast(answer AS blob))) FROM turns GROUP BY owner",
        )
        measure(
            "text_bytes",
            "SELECT s.owner,sum(length(cast(b.body AS blob))) FROM blocks b JOIN sources s ON s.id=b.source GROUP BY s.owner",
        )
        measure(
            "document_vectors",
            "SELECT s.owner,sum(length(b.vec)) FROM blocks b JOIN sources s ON s.id=b.source GROUP BY s.owner",
        )
        measure(
            "history_vectors",
            "SELECT owner,sum(length(vec)) FROM record_vectors GROUP BY owner",
        )
        if exists(db, "galpi_desk"):
            measure(
                "draft_bytes",
                """SELECT owner,sum(CASE typeof(content) WHEN 'integer' THEN content ELSE length(content) END)
                    FROM galpi_desk GROUP BY owner""",
            )
        for owner, key in db.execute("SELECT DISTINCT owner,hash FROM sources"):
            entry = by_owner[owner]
            entry["original_bytes"] = (
                entry.get("original_bytes", 0)
                + objects.object_path(src, "files", key).stat().st_size
            )
        total = sum(
            p.stat().st_size for area in ("files", "drafts") for p in tree(src / area)
        )
        sql = sum(p.stat().st_size for p in root.glob("chat.sqlite*") if p.is_file())
        result = dict(
            timestamp=int(time.time()),
            owners=dict(by_owner),
            object_bytes=total,
            sqlite_bytes=sql,
            total_bytes=total + sql,
        )
        if previous:
            result["growth_bytes"] = total + sql - previous["total_bytes"]
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["usage", "backup", "restore", "relocate", "externalize"]
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--link", action="append", type=Path, default=[])
    parser.add_argument("--sha256")
    parser.add_argument("--quiesced", action="store_true")
    a = parser.parse_args()
    os.umask(0o077)
    if a.action == "usage":
        result = usage(
            a.root, json.loads(a.previous.read_text()) if a.previous else None
        )
    else:
        if not a.quiesced or (not a.out and a.action != "externalize"):
            parser.error(
                "Stop writers and Link, then pass --quiesced and a new --out path"
            )
        if a.action == "restore":
            result = restore(a.root, a.out, a.sha256)
        elif a.action == "backup":
            result = backup(a.root, a.out, a.link)
        elif a.action == "relocate":
            result = relocate(a.root, a.out)
        else:
            from .backend.store import Store

            if not (a.root / "chat.sqlite").is_file():
                parser.error("missing store")
            result = {"externalized": objects.externalize(Store(a.root))}
    print(json.dumps(result or {"ok": True}))


if __name__ == "__main__":
    main()
