"""Explicit offline transition of the Inkling destination. Run with workers stopped."""
import argparse
import asyncio
import json
import os
from pathlib import Path

from .backend.postgres import select_schema
from .backend.store import digest
from .closed_env import enabled
from .core.inkling import WRITING_ROUTES, configured
from .operations import idle
from .pg_primary import MARKER
from .pg_transfer import postgres


def switch(pg, previous, target):
    if {previous.profile.route, target.profile.route} != set(WRITING_ROUTES):
        raise RuntimeError("invalid_route_transition")
    with pg.transaction():
        pg.execute("LOCK TABLE turns IN SHARE MODE NOWAIT")
        idle(pg)
        old, new = (digest(adapter.key.encode()) for adapter in (previous, target))
        row = pg.execute("SELECT value FROM settings WHERE name='work.model.inkling' FOR UPDATE").fetchone()
        if row and row[0] == new:
            return "unchanged"
        if not row or row[0] != old:
            raise RuntimeError("changed_work_destination")
        pg.execute("UPDATE settings SET value=%s WHERE name='work.model.inkling'", (new,))
        return "switched"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-route", required=True, choices=WRITING_ROUTES)
    parser.add_argument("--to-route", required=True, choices=WRITING_ROUTES)
    args = parser.parse_args()
    if enabled() or os.getenv("GALPI_INKLING_ROUTE") != args.to_route or args.from_route == args.to_route:
        raise SystemExit("check_explicit_inkling_routes")
    before, after = configured(route=args.from_route), configured()
    if not before or not after or before[0][0].accounts != after[0][0].accounts:
        raise SystemExit("check_inkling_accounts")
    target = after[0][1]
    asyncio.run(target.verify_public_route())
    root = Path(os.environ["GALPI_WORK_DATA"]) if os.getenv("GALPI_WORK_DATA") else Path(os.environ["GALPI_HOME"])/"work"
    marker = json.loads((root/MARKER).read_bytes())
    with postgres(writable=True) as pg:
        select_schema(pg, marker)
        status = switch(pg, before[0][1], target)
    print(status, target.profile.route)


if __name__ == "__main__":
    main()
