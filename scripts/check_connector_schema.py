"""Read-only release and post-install check under the actual member web role."""
import json
from pathlib import Path
import sys

from galpi import pg_primary
from galpi.backend.postgres import select_schema
from galpi.pg_transfer import postgres


def check_connector_schema(pg):
    table = pg.execute("""
        SELECT oid FROM pg_catalog.pg_class
        WHERE relnamespace=current_schema()::regnamespace
          AND relname='galpi_connector_metrics' AND relkind='r' AND relpersistence='u'
    """).fetchone()
    if not table:
        raise RuntimeError("connector_metrics_missing: scripts/galpi_connectors_upgrade.sql")
    oid = table[0]
    columns = pg.execute("""
        SELECT attname,format_type(atttypid,atttypmod),attnotnull
        FROM pg_catalog.pg_attribute WHERE attrelid=%s AND attnum>0 AND NOT attisdropped
        ORDER BY attnum
    """, (oid,)).fetchall()
    if columns != [(name, kind, True) for name, kind in (
        ("org", "text"), ("source", "text"), ("hour", "bigint"),
        ("outcome", "text"), ("calls", "bigint"), ("duration", "bigint"),
    )]:
        raise RuntimeError("connector_metrics_columns_mismatch")
    indexes = pg.execute("""
        SELECT c.relname,i.indisprimary,i.indisunique,i.indkey::text
          FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid=i.indexrelid
         WHERE i.indrelid=%s AND i.indisready AND i.indisvalid AND i.indpred IS NULL
    """, (oid,)).fetchall()
    if (("connector_metrics_hour", False, False, "3") not in indexes or
            not any(primary and keys == "1 2 3 4" for _, primary, _, keys in indexes)):
        raise RuntimeError("connector_metrics_index_mismatch")
    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        if not pg.execute("SELECT has_table_privilege(%s,%s)", (oid, privilege)).fetchone()[0]:
            raise RuntimeError("connector_metrics_missing_privilege_" + privilege)


def verify(root):
    pg_primary.check_work_store(root)
    marker = json.loads((root / pg_primary.MARKER).read_bytes())
    with postgres() as pg:
        pg.read_only = True
        select_schema(pg, marker)
        if pg.execute("SELECT current_schema()").fetchone() != (marker["schema"],):
            raise RuntimeError("wrong_work_store")
        check_connector_schema(pg)


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
