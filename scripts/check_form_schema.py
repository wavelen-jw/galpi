"""Read-only form schema check. --rehearse requires scripts/isolated_postgres.sh."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from galpi import pg_primary
from galpi.backend.postgres import select_schema
from galpi.pg_transfer import postgres, statement


MIGRATION = Path(__file__).with_name("galpi_forms_upgrade.sql")
COLUMNS = {
    "galpi_forms": "id:text owner:text kind:text name:text version:bigint content:text created:bigint rowid:bigint",
    "galpi_form_grants": "form:text recipient:text rowid:bigint",
    "galpi_form_packets": "id:text parent:text? kind:text expires:bigint metadata:text content:bytea? rowid:bigint",
}
KEYS = {
    "galpi_forms": {"PRIMARY KEY (id)", "UNIQUE (owner, kind, name, version)", "UNIQUE (rowid)"},
    "galpi_form_grants": {"PRIMARY KEY (form, recipient)", "UNIQUE (rowid)",
                          "FOREIGN KEY (form) REFERENCES galpi_forms(id) ON DELETE CASCADE"},
    "galpi_form_packets": {"PRIMARY KEY (id)", "UNIQUE (rowid)"},
}
HISTORY = ("galpi_accounts", "hwpx_collections", "hwpx_targets", "hwpx_submissions", "sources")


def check_form_schema(pg):
    """Use only catalog and marker reads on an already selected member store."""
    namespace = pg.execute("SELECT current_schema()").fetchone()[0]
    if not re.fullmatch(r"galpi_[a-z0-9_]{1,48}", namespace or ""):
        raise RuntimeError("galpi_schema_required")
    tables = {row[0]: row[1:] for row in pg.execute("""
        SELECT relname,oid,has_table_privilege(oid,'SELECT'),has_table_privilege(oid,'INSERT'),
               has_table_privilege(oid,'DELETE'),has_table_privilege(oid,'UPDATE')
          FROM pg_catalog.pg_class
         WHERE relnamespace=current_schema()::regnamespace AND relkind='r'
           AND relpersistence='p' AND relname=ANY(%s::text[])""",
        (["_galpi_primary", *HISTORY, *COLUMNS],))}
    if not all(name in tables for name in ("_galpi_primary", *HISTORY)):
        raise RuntimeError("galpi_primary_required")
    if pg.execute("SELECT version FROM _galpi_primary").fetchall() != [(pg_primary.VERSION,)]:
        raise RuntimeError("galpi_primary_required")
    for name, expected in COLUMNS.items():
        if name not in tables:
            raise RuntimeError(f"form_table_missing {name}")
        oid, read, insert, delete, update = tables[name]
        if not (read and insert and delete and (update or name != "galpi_form_packets")):
            raise RuntimeError(f"form_permissions_missing {name}")
        columns = pg.execute("""
            SELECT attname,format_type(atttypid,atttypmod),attnotnull,attidentity::text
              FROM pg_catalog.pg_attribute WHERE attrelid=%s AND attnum>0 AND NOT attisdropped
             ORDER BY attnum""", (oid,)).fetchall()
        actual = " ".join(f"{col}:{typ}" + ("" if required else "?") for col, typ, required, _ in columns)
        if actual != expected or columns[-1][-1] != "d":
            raise RuntimeError(f"form_columns_mismatch {name}")
        keys = {item[0] for item in pg.execute("""
            SELECT pg_get_constraintdef(oid) FROM pg_catalog.pg_constraint
             WHERE conrelid=%s AND convalidated AND NOT condeferrable""", (oid,))}
        if not KEYS[name] <= keys:
            raise RuntimeError(f"form_constraints_mismatch {name}")
    indexes = pg.execute("""
        SELECT c.relname,pg_get_indexdef(i.indexrelid,1,false),
               CASE WHEN i.indnkeyatts=2 THEN pg_get_indexdef(i.indexrelid,2,false) END,
               pg_get_expr(i.indpred,i.indrelid)
          FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON i.indexrelid=c.oid
         WHERE i.indrelid=%s AND i.indisready AND i.indisvalid AND NOT i.indisunique
           AND i.indnkeyatts IN (1,2) AND c.relname IN ('form_packet_expiry','form_packet_parent')
         ORDER BY c.relname""", (tables["galpi_form_packets"][0],)).fetchall()
    if indexes != [("form_packet_expiry", "expires", None, "(expires > 0)"),
                   ("form_packet_parent", "parent", "kind", None)]:
        raise RuntimeError("form_indexes_mismatch")


def verify(root):
    """Member marker and libpq credentials are operator supplied. Never print either."""
    pg_primary.check_work_store(root)
    marker = json.loads((root / pg_primary.MARKER).read_bytes())
    with postgres() as pg:
        pg.read_only = True
        select_schema(pg, marker)
        if pg.execute("SELECT current_schema()").fetchone() != (marker["schema"],):
            raise RuntimeError("wrong_work_store")
        check_form_schema(pg)


def _snapshot(pg, names):
    return {name: pg.execute(statement("SELECT * FROM {} ORDER BY rowid", name)).fetchall() for name in names}


def _exercise(pg, namespace, role):
    # This schema was created using the current install script. Model an older
    # installation by removing ONLY the new tables, leaving two submitted editions.
    check_form_schema(pg)
    pg.execute("""
        DROP TABLE galpi_form_grants,galpi_forms,galpi_form_packets;
        INSERT INTO galpi_accounts(email,workspace,verifier,created,signup_browser)
          VALUES ('a@example.test','author','fixture',1,'a'),('b@example.test','reader','fixture',1,'b');
        INSERT INTO hwpx_collections(id,manager,title,deadline,template,request_id,fingerprint)
          VALUES ('sample','author','모의 취합','2027-03-01','blank','q','fixture');
        INSERT INTO hwpx_targets(id,collection,ordinal,name,applied)
          VALUES ('office','sample',1,'가상기관','revision2');
        INSERT INTO sources(id,owner,name,version) VALUES
          ('blank','author','서식',1),('old','author','제출',1),('new','author','제출',2);
        INSERT INTO hwpx_submissions(id,target,channel,request_id,source,number,submitted,previous)
          VALUES ('revision1','office','coauthor','r1','old',1,100,NULL),
                 ('revision2','office','mail','r2','new',2,200,'revision1');
    """)
    pg.execute(statement("GRANT USAGE ON SCHEMA {} TO {}", namespace, role))
    pg.execute(statement("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}", namespace, role))

    def application(expected=None):
        with pg.transaction():
            pg.execute(statement("SET LOCAL ROLE {}", role))
            try:
                check_form_schema(pg)
            except RuntimeError as exc:
                if expected and str(exc).startswith(expected):
                    return
                raise
            if expected:
                raise RuntimeError(f"missed_failure {expected}")

    migration = MIGRATION.read_text()
    history = _snapshot(pg, HISTORY)
    application("form_table_missing")
    # Exercise the same transaction body but cancel before committing it.
    if not migration.rstrip().endswith("COMMIT;"):
        raise RuntimeError("form_migration_transaction")
    rollback = migration.rstrip().removesuffix("COMMIT;")
    pg.execute(rollback + "ROLLBACK;")
    application("form_table_missing")
    pg.execute(migration)
    application("form_permissions_missing")
    pg.execute(statement("GRANT SELECT,INSERT,DELETE ON galpi_forms,galpi_form_grants,galpi_form_packets TO {}", role))
    pg.execute(statement("GRANT UPDATE ON galpi_form_packets TO {}", role))
    application()
    with pg.transaction():
        pg.execute(statement("SET LOCAL ROLE {}", role))
        pg.execute("""
            INSERT INTO galpi_forms(id,owner,kind,name,version,content,created)
              VALUES ('F1','author','form','사업계획',1,'first',1),('F2','author','form','사업계획',2,'second',2),
                     ('D1','author','draft','진행 중',1,'draft',3);
            INSERT INTO galpi_form_grants(form,recipient) VALUES ('F1','reader');
            INSERT INTO galpi_form_packets(id,parent,kind,expires,metadata,content)
              VALUES ('E1','sample','edition',0,'{}',decode('abcd','hex'));
            UPDATE galpi_form_packets SET metadata='{"version":1}' WHERE id='E1';
        """)
    existing = _snapshot(pg, COLUMNS)
    pg.execute(migration)
    application()
    # A failed application cutover must not leave an accidental grant deletion.
    pg.execute(rollback + "DELETE FROM galpi_forms WHERE id='F1'; ROLLBACK;")
    application()
    if _snapshot(pg, HISTORY) != history or _snapshot(pg, COLUMNS) != existing:
        raise RuntimeError("form_migration_data_changed")


def rehearse():
    """Only create our own random schema and role on a private test socket."""
    from scripts.galpi_eval_store import isolated_host

    host = isolated_host()
    namespace, role = "galpi_trial_" + uuid4().hex, "forms_trial_" + uuid4().hex
    with TemporaryDirectory(dir=host) as tmp, postgres() as pg:
        pg.autocommit = True
        root = Path(tmp) / "work"
        pg_primary._provision(root, pg, namespace)
        try:
            select_schema(pg, json.loads((root / pg_primary.MARKER).read_bytes()))
            if pg.execute("SELECT current_schema()").fetchone() != (namespace,):
                raise RuntimeError("wrong_work_store")
            pg.execute(statement("CREATE ROLE {} NOLOGIN", role))
            _exercise(pg, namespace, role)
            verify(root)
        finally:
            pg.rollback()
            pg.execute(statement("DROP SCHEMA {} CASCADE", namespace))
            pg.execute(statement("DROP ROLE IF EXISTS {}", role))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--rehearse", action="store_true")
    mode.add_argument("work", type=Path, nargs="?")
    args = parser.parse_args()
    if args.rehearse:
        rehearse()
        print("Form schema upgrade twice, application role, rollback and synthetic data preservation OK")
    else:
        verify(args.work)
        print("Form schema and permissions OK")
