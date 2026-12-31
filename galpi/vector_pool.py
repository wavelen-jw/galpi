"""Offline, reversible PostgreSQL embedding migration. Stop all writers first."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from .backend.postgres import select_schema
from .pg_primary import MARKER, check_work_store
from .pg_transfer import postgres, statement


def pooled(pg):
    return pg.execute("SELECT to_regclass('galpi_vector_pool') IS NOT NULL").fetchone()[
        0
    ]


def estimate(pg):
    """Eligible logical bytes, excluding index/heap overhead and small inline values."""
    blocks, records = (
        ("galpi_read_blocks", "galpi_read_records")
        if pooled(pg)
        else ("blocks", "record_vectors")
    )
    row = pg.execute(
        statement(
            """
        WITH candidates AS (
          SELECT s.owner,b.vec_contract AS contract,b.vec FROM {} b JOIN sources s ON s.id=b.source
          UNION ALL SELECT owner,contract,vec FROM {}
        ), groups AS (
          SELECT count(*) AS copies, length(vec) AS bytes FROM candidates
          WHERE length(vec)>=256 AND owner<>'' AND contract<>''
          GROUP BY owner,contract,sha256(vec),length(vec)
        )
        SELECT coalesce(sum(copies),0),count(*),coalesce(sum(copies*bytes),0),
               coalesce(sum((copies-1)*bytes),0) FROM groups
    """,
            blocks,
            records,
        )
    ).fetchone()
    return dict(
        zip(("eligible", "unique", "eligible_bytes", "duplicate_bytes"), map(int, row))
    )


def signature(pg):
    """Compare complete logical rows including legacy bytes without exporting them."""
    digest = sha256()
    active = pooled(pg)
    for table, key in (
        ("galpi_read_blocks" if active else "blocks", "id"),
        ("galpi_read_records" if active else "record_vectors", "rowid"),
    ):
        with (
            pg.cursor() as cur,
            cur.copy(
                statement(
                    "COPY (SELECT * FROM {} ORDER BY {}) TO STDOUT (FORMAT BINARY)",
                    table,
                    key,
                )
            ) as stream,
        ):
            for part in stream:
                digest.update(part)
    return digest.digest()


def verify(pg):
    if not pooled(pg):
        return
    bad = pg.execute("""
        SELECT EXISTS (
          SELECT 1 FROM blocks b LEFT JOIN galpi_vector_pool p ON p.id=b.vector_id
          LEFT JOIN sources s ON s.id=b.source
          WHERE b.vector_id IS NOT NULL AND (p.id IS NULL OR p.owner IS DISTINCT FROM s.owner OR p.contract IS DISTINCT FROM b.vec_contract
             OR b.vec IS DISTINCT FROM ''::bytea)
          UNION ALL
          SELECT 1 FROM record_vectors r LEFT JOIN galpi_vector_pool p ON p.id=r.vector_id
          WHERE r.vector_id IS NOT NULL AND (p.id IS NULL OR p.owner IS DISTINCT FROM r.owner OR p.contract IS DISTINCT FROM r.contract
             OR r.vec IS DISTINCT FROM ''::bytea)
          UNION ALL
          SELECT 1 FROM galpi_vector_pool p WHERE digest<>sha256(payload)
             OR (NOT EXISTS (SELECT 1 FROM blocks WHERE vector_id=p.id)
             AND NOT EXISTS (SELECT 1 FROM record_vectors WHERE vector_id=p.id))
        )""").fetchone()[0]
    if bad:
        raise ValueError("vector_pool_inconsistent")


def migrate(pg, enable, *, role=None):
    with pg.transaction():
        pg.execute("SET LOCAL lock_timeout='5s'")
        pg.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(current_schema()::text,0))"
        )
        pg.execute("LOCK TABLE sources,blocks,record_vectors IN ACCESS EXCLUSIVE MODE")
        verify(pg)
        if pooled(pg) == enable:
            return False
        before = signature(pg)
        pg.execute(
            Path(__file__)
            .with_name("vector_pool.sql" if enable else "vector_unpool.sql")
            .read_text()
        )
        if enable and role:
            # Only an existing schema-wide writer may use the same scoped views.
            for table in ("sources", "blocks", "record_vectors"):
                for permission in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    if not pg.execute(
                        "SELECT has_table_privilege(%s,%s,%s)",
                        (role, table, permission),
                    ).fetchone()[0]:
                        raise ValueError("existing_writer_required")
            pg.execute(
                statement(
                    "GRANT SELECT ON galpi_read_blocks,galpi_read_records TO {}", role
                )
            )
            pg.execute(
                statement("GRANT SELECT,INSERT,DELETE ON galpi_vector_pool TO {}", role)
            )
        verify(pg)
        if before != signature(pg):
            raise ValueError("vector_migration_changed_rows")
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("action", choices=("check", "enable", "disable"))
    parser.add_argument("--writer")
    args = parser.parse_args()
    check_work_store(args.root)
    marker = json.loads((args.root / MARKER).read_text())
    with postgres(writable=True) as pg:
        if args.action == "check":
            pg.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        select_schema(pg, marker)
        if args.action != "check":
            migrate(pg, args.action == "enable", role=args.writer)
        verify(pg)
        active = pooled(pg)
        stats = estimate(pg)
    print("Verified storage:", "pooled" if active else "inline", stats)


if __name__ == "__main__":
    main()
