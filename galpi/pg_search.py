"""Optional pgvector candidates. Current store access rules remain authoritative."""

import argparse
import os
from importlib import import_module
from pathlib import Path
import secrets

from .backend.store import Store
from .core.nemotron import CONTRACT
from .pg_transfer import ident, postgres, statement

# pgvector 0.6 has a 2000-dimensional HNSW limit. Both original FP32
# representations are always retained and used for exact final scoring.
PROJECTION = "((v::real[])[1:2000]::public.vector(2000))"


def build(store, pg, namespace):
    import numpy as np

    ns = ident(namespace)
    token = secrets.token_hex(24)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT OR REPLACE INTO settings VALUES ('search.generation',?)", (token,)
        )
        db.execute("""CREATE TRIGGER IF NOT EXISTS expire_search_blocks_insert AFTER insert ON blocks
                     BEGIN DELETE FROM settings WHERE name='search.generation'; END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS expire_search_blocks_update AFTER update ON blocks
                     BEGIN DELETE FROM settings WHERE name='search.generation'; END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS expire_search_blocks_delete AFTER delete ON blocks
                     BEGIN DELETE FROM settings WHERE name='search.generation'; END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS expire_search_sources_insert AFTER insert ON sources
                     BEGIN DELETE FROM settings WHERE name='search.generation'; END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS expire_search_sources_update AFTER update ON sources
                     BEGIN DELETE FROM settings WHERE name='search.generation'; END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS expire_search_sources_delete AFTER delete ON sources
                     BEGIN DELETE FROM settings WHERE name='search.generation'; END""")
        db.commit()
        # Validated namespace and constant projection; query values are bound.
        # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        pg.execute(f"CREATE SCHEMA {ns}")
        # Validated namespace and constant projection; query values are bound.
        # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        pg.execute(f"CREATE TABLE {ns}.stamp (generation text, contract text)")
        pg.execute(
            statement("INSERT INTO {}.stamp VALUES (%s,%s)", namespace),
            (token, CONTRACT.key),
        )
        # Validated namespace and constant projection; query values are bound.
        # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        pg.execute(f"""CREATE TABLE {ns}.candidates (owner text, block bigint, view_no smallint,
             v public.vector(2048) NOT NULL, PRIMARY KEY(block,view_no))""")
        count = last = 0
        while True:
            rows = db.execute(
                """SELECT s.owner,b.id,b.vec FROM blocks b CROSS JOIN sources s ON s.id=b.source
                 WHERE s.approved=1 AND b.id>? AND b.vec_contract=? AND length(b.vec)=16384
                 ORDER BY b.id LIMIT 256""",
                (last, CONTRACT.key),
            ).fetchall()
            if not rows:
                break
            with pg.cursor().copy(f"COPY {ns}.candidates FROM STDIN") as copy:
                for owner, last, raw in rows:
                    for i, v in enumerate(
                        np.frombuffer(raw, np.float32).reshape(2, 2048)
                    ):
                        copy.write_row((owner, last, i, str(v.tolist())))
                    count += 1
        if not db.execute(
            "SELECT 1 FROM settings WHERE name='search.generation' AND value=?",
            (token,),
        ).fetchone():
            raise ValueError("changed_during_build")
    # Validated namespace and constant projection; query values are bound.
    # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    pg.execute(f"CREATE INDEX ON {ns}.candidates(owner,view_no)")
    for i in (0, 1):
        # Validated namespace and constant projection; query values are bound.
        # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        pg.execute(f"""CREATE INDEX ON {ns}.candidates USING hnsw ({PROJECTION} public.vector_cosine_ops)
                      WHERE view_no={i}""")
    # Validated namespace and constant projection; query values are bound.
    # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    pg.execute(f"ANALYZE {ns}.candidates")
    return count


def shortlist(pg, namespace, owner, q):
    sql = import_module("psycopg.sql")
    pg.execute("SET LOCAL hnsw.ef_search=200")
    ids = set()
    for i in (0, 1):
        # Validated namespace and constant projection; query values are bound.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        rows = pg.execute(
            sql.SQL("""SELECT block FROM {}.candidates WHERE owner=%s AND view_no={}
          ORDER BY {} OPERATOR(public.<=>) %s::public.vector(2000) LIMIT 120""").format(
                sql.Identifier(namespace), sql.Literal(i), sql.SQL(PROJECTION)
            ),
            (owner, str(q[:2000].tolist())),
        ).fetchall()
        if len(rows) < 60:
            return None
        ids.update(r[0] for r in rows)
    return sorted(ids)


def install(store):
    """Install once on a quiesced primary. Derived rows never enter a backup."""
    with store.db() as db:
        pg = db.pg
        with pg.transaction():
            pg.execute("""CREATE TABLE candidates(owner text, block bigint, view_no smallint,
                  v public.vector(2048) NOT NULL, PRIMARY KEY(block,view_no))""")
            pg.execute("CREATE INDEX ON candidates(owner,view_no)")
            for i in (0, 1):
                # Validated namespace and constant projection; query values are bound.
                # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                pg.execute(f"""CREATE INDEX ON candidates USING hnsw ({PROJECTION} public.vector_cosine_ops)
                      WHERE view_no={i}""")
            pg.execute("CREATE TABLE pending_vectors(block bigint PRIMARY KEY)")
            pg.execute("CREATE TABLE vector_meta(contract text NOT NULL)")
            pg.execute("INSERT INTO vector_meta VALUES(%s)", (CONTRACT.key,))
            pg.execute("""CREATE FUNCTION mark_vector() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
                BEGIN
                  IF TG_OP <> 'INSERT' THEN
                    DELETE FROM pending_vectors WHERE block=OLD.id;
                    DELETE FROM candidates WHERE block=OLD.id;
                  END IF;
                  IF TG_OP <> 'DELETE' AND NEW.vec IS NOT NULL THEN
                    INSERT INTO pending_vectors VALUES(NEW.id) ON CONFLICT DO NOTHING;
                  END IF;
                  RETURN NULL;
                END $$""")
            pg.execute("""CREATE TRIGGER vector_changed AFTER INSERT OR UPDATE OF vec,vec_contract,source OR DELETE
                ON blocks FOR EACH ROW EXECUTE FUNCTION mark_vector()""")
            pg.execute("""CREATE FUNCTION mark_source() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
                BEGIN
                  DELETE FROM pending_vectors WHERE block IN (SELECT id FROM blocks WHERE source=OLD.id);
                  DELETE FROM candidates WHERE block IN (SELECT id FROM blocks WHERE source=OLD.id);
                  IF TG_OP = 'UPDATE' AND NEW.approved=1 THEN
                    INSERT INTO pending_vectors SELECT id FROM blocks WHERE source=NEW.id AND vec IS NOT NULL
                      ON CONFLICT DO NOTHING;
                  END IF;
                  RETURN NULL;
                END $$""")
            pg.execute("""CREATE TRIGGER vector_owner AFTER UPDATE OF owner,approved OR DELETE ON sources
                         FOR EACH ROW EXECUTE FUNCTION mark_source()""")
            pg.execute(
                "INSERT INTO pending_vectors SELECT id FROM blocks WHERE vec IS NOT NULL"
            )


def refresh(store):
    """Lock only a small batch of dirty IDs. Concurrent changes requeue at commit."""
    import numpy as np

    with store.db() as db:
        pg = db.pg
        with pg.transaction():
            rows = pg.execute(
                """SELECT p.block,s.owner,b.vec FROM pending_vectors p
                LEFT JOIN blocks b ON b.id=p.block AND b.vec_contract=%s AND length(b.vec)=16384
                LEFT JOIN sources s ON b.source=s.id AND s.approved=1
                ORDER BY p.block LIMIT 32 FOR UPDATE OF p SKIP LOCKED""",
                (CONTRACT.key,),
            ).fetchall()
            if not rows:
                return 0
            ids = [row[0] for row in rows]
            pg.execute("DELETE FROM candidates WHERE block=ANY(%s)", (ids,))
            with pg.cursor().copy("COPY candidates FROM STDIN") as cp:
                for key, owner, raw in rows:
                    if owner is not None:
                        for i, v in enumerate(
                            np.frombuffer(raw, np.float32).reshape(2, 2048)
                        ):
                            cp.write_row((owner, key, i, str(v.tolist())))
            pg.execute("DELETE FROM pending_vectors WHERE block=ANY(%s)", (ids,))
            return len(ids)


def live_candidates(db, owner, q):
    # Never use an incomplete projection or an old encoder. The caller rechecks
    # each ID against the current account, workspace and document approvals.
    with db.pg.transaction():
        if db.pg.execute("SELECT contract FROM vector_meta").fetchone() != (
            CONTRACT.key,
        ):
            return None
        if db.pg.execute(
            """SELECT 1 FROM pending_vectors p JOIN blocks b ON p.block=b.id
            JOIN sources s ON b.source=s.id WHERE s.owner=%s LIMIT 1""",
            (str(owner),),
        ).fetchone():
            return None
        return shortlist(db.pg, db.namespace, str(owner), q)


def candidates(db, owner, q):
    namespace = os.environ.get("GALPI_PG_SEARCH")
    if not namespace or q.size != 2048:
        return None
    if hasattr(db, "namespace"):
        if namespace != "primary":
            return None
        try:
            return live_candidates(db, owner, q)
        except Exception:
            return None
    token = db.execute(
        "SELECT value FROM settings WHERE name='search.generation'"
    ).fetchone()
    if not token:
        return None
    try:
        ident(namespace)
        with postgres() as pg:
            pg.execute("SET LOCAL statement_timeout='1500ms'")
            stamp = pg.execute(
                statement("SELECT generation,contract FROM {}.stamp", namespace)
            ).fetchone()
            if stamp != (token[0], CONTRACT.key):
                return None
            return shortlist(pg, namespace, owner, q)
    except Exception:
        # Unavailable, stale, or not installed. Never skip existing dense search.
        return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("namespace", nargs="?")
    mode.add_argument("--primary", action="store_true")
    args = parser.parse_args()
    if not (args.root / ".galpi").is_file():
        parser.error("Galpi work store required")
    store = Store(args.root)
    if args.primary:
        if not (args.root / ".galpi-primary").is_file():
            parser.error("promoted primary required")
        install(store)
        total = 0
        while count := refresh(store):
            total += count
        print(total)
    elif (args.root / ".galpi-primary").exists():
        parser.error("use --primary on PostgreSQL")
    else:
        with postgres() as pg:
            print(build(store, pg, args.namespace))
