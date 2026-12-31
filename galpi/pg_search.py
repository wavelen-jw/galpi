"""Optional pgvector candidates. Current store access rules remain authoritative."""

import argparse
import os
from importlib import import_module
from pathlib import Path

from .backend.store import Store
from .core.nemotron import CONTRACT

# pgvector 0.6 has a 2000-dimensional HNSW limit. Both original FP32
# representations are always retained and used for exact final scoring.
PROJECTION = "((v::real[])[1:2000]::public.vector(2000))"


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
            from .pg_transfer import statement
            rows = pg.execute(
                statement("""SELECT p.block,s.owner,b.vec FROM pending_vectors p
                LEFT JOIN {} b ON b.id=p.block AND b.vec_contract=%s AND length(b.vec)=16384
                LEFT JOIN sources s ON b.source=s.id AND s.approved=1
                ORDER BY p.block LIMIT 32 FOR UPDATE OF p SKIP LOCKED""", "galpi_read_blocks" if db.pooled else "blocks"),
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
    if os.environ.get("GALPI_PG_SEARCH") != "primary" or q.size != 2048:
        return None
    try:
        return live_candidates(db, owner, q)
    except Exception:
        # Unavailable, stale, or not installed. Never skip existing dense search.
        return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--primary", action="store_true", required=True)
    args = parser.parse_args()
    if not (args.root / ".galpi").is_file():
        parser.error("Galpi work store required")
    store = Store(args.root)
    install(store)
    total = 0
    while count := refresh(store):
        total += count
    print(total)
