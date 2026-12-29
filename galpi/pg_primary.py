"""Provision a new Galpi PostgreSQL schema and its private object directory."""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory

from .pg_transfer import postgres, statement
from .storage import destination

MARKER = ".galpi-primary"
VERSION = 1
SCHEMA_FILE = Path(__file__).with_name("postgres.sql")
USAGE_FILE = Path(__file__).with_name("model_usage.sql")
CONNECTORS_FILE = Path(__file__).with_name("connectors.sql")
MARKET_FILE = Path(__file__).with_name("tool_market.sql")
PLUGINS_FILE = Path(__file__).with_name("plugins.sql")
_NAMESPACE = re.compile(r"galpi_[a-z0-9_]{1,48}")


def check_work_store(root):
    """Web and indexer must agree on a pre-provisioned PostgreSQL store."""
    if os.environ.get("GALPI_WORK_DB", "postgres") != "postgres":
        raise ValueError("invalid_GALPI_WORK_DB")
    marker = root / MARKER
    if root.is_symlink() or marker.is_symlink() or not marker.is_file():
        raise ValueError("postgres_required_initialize_work_store")


def _provision(root, pg, namespace, objects=None):
    """Create a fresh schema without changing any existing application identity."""
    from .backend.objects import mark_volume, VOLUME_KEY
    if not _NAMESPACE.fullmatch(namespace):
        raise ValueError("new_galpi_namespace_required")
    if root.is_symlink() or os.path.lexists(root / MARKER):
        raise ValueError("new_separate_directory")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for area in ("files", "drafts"):
        path = root / area
        if path.is_symlink():
            raise ValueError("invalid_object_directory")
        path.mkdir(mode=0o700, exist_ok=True)
    token = secrets.token_hex(24)
    volume = secrets.token_hex(16)
    mark_volume(root / "files", volume)
    with pg.transaction():
        pg.execute(statement("CREATE SCHEMA {}", namespace))
        pg.execute(statement("SET LOCAL search_path TO {},pg_temp", namespace))
        pg.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        pg.execute(USAGE_FILE.read_text(encoding="utf-8"))
        pg.execute(CONNECTORS_FILE.read_text(encoding="utf-8"))
        pg.execute(PLUGINS_FILE.read_text(encoding="utf-8"))
        pg.execute(MARKET_FILE.read_text(encoding="utf-8"))
        pg.execute(MARKET_FILE.with_name("market_skill_editions.sql").read_text(encoding="utf-8"))
        pg.execute("INSERT INTO _galpi_primary(token,version) VALUES(%s,%s)", (token, VERSION))
        pg.execute("INSERT INTO index_clock(tick) VALUES (1) ON CONFLICT DO NOTHING")
        pg.execute(
            "INSERT INTO settings(name,value) VALUES('navigation.v1','1'),('objects.path',%s)",
            (str((objects or root).resolve()),),
        )
        pg.execute("INSERT INTO settings(name,value) VALUES(%s,%s)", (VOLUME_KEY, volume))
    # A marker can only expose a committed schema. Never replace another store's marker.
    pg.commit()
    with TemporaryDirectory(dir=root) as staging:
        pending = Path(staging) / MARKER
        with pending.open("x") as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump(dict(schema=namespace, token=token, version=VERSION), f)
            f.flush()
            os.fsync(f.fileno())
        os.link(pending, root / MARKER)
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return {"schema": namespace, "version": VERSION}


def initialize(root, pg, namespace):
    """Publish a new member store only after successful PostgreSQL installation."""
    from .models import Destinations
    from .backend.store import digest

    root = root.absolute()
    with destination(root) as stage:
        (stage / ".galpi").write_text(digest(Destinations.key.encode()) + "\n", encoding="ascii")
        return _provision(stage, pg, namespace, root)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--initialize", required=True, metavar="SCHEMA")
    args = parser.parse_args()
    with postgres() as db:
        print(json.dumps(initialize(args.root, db, args.initialize)))
