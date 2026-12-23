"""Reversible relational pilot. Import only from a quiescent Galpi backup."""

import argparse
from contextlib import closing
import hashlib
from importlib import import_module
import json
from pathlib import Path
import re
import sqlite3

from .storage import connect, check_sqlite, destination, objects_copy
from .backend.objects import root_for


def postgres():
    return import_module("psycopg").connect("", connect_timeout=4)


def ident(value):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,62}", value):
        raise ValueError("unsupported_identifier")
    return '"' + value + '"'


def statement(template, *names):
    """Quote identifiers with the driver. Values always use parameters."""
    sql = import_module("psycopg.sql")
    return sql.SQL(template).format(*(sql.Identifier(name) for name in names))


def rows(db, name, cols):
    sql = import_module("psycopg.sql")
    fields = sql.SQL(",").join(sql.Identifier(key.strip('"')) for key, _ in cols)
    return db.execute(
        sql.SQL("SELECT rowid,{} FROM {} ORDER BY rowid")
        .format(fields, sql.Identifier(name))
        .as_string()
    )


def schema(db):
    return [
        tuple(r)
        for r in db.execute("""SELECT type,name,sql FROM sqlite_master
        WHERE name NOT GLOB 'sqlite_*' AND name NOT IN ('idx_data','idx_idx','idx_docsize','idx_config','idx_content') AND sql IS NOT NULL
        ORDER BY CASE type WHEN 'table' THEN 1 WHEN 'index' THEN 2 WHEN 'view' THEN 3 ELSE 4 END,name""")
    ]


def fingerprint(rows, write=None):
    h = hashlib.sha256()
    count = 0
    for row in rows:
        if write:
            write(tuple(row))
        for v in row:
            raw = v if isinstance(v, bytes) else repr(v).encode()
            h.update(type(v).__name__.encode() + len(raw).to_bytes(8, "big") + raw)
        count += 1
    return count, h.hexdigest()


def columns(db, name):
    result = []
    table = ident(name)
    # Schema metadata identifiers checked by ident(); no request SQL.
    # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    for _, key, kind, _, _, _ in db.execute(f"PRAGMA table_info({table})"):
        col = ident(key)
        typ = {
            "integer": "bigint",
            "real": "double precision",
            "text": "text",
            "blob": "bytea",
            "": "text",
        }[kind.lower()]
        # Migrated checkpoints are lengths. Never silently change a mixed field.
        if name == "galpi_desk" and key == "content":
            if db.execute(
                "SELECT 1 FROM galpi_desk WHERE typeof(content)='blob'"
            ).fetchone():
                raise ValueError("externalize_drafts_first")
            typ = "bigint"
        result.append((col, typ))
    return result


def transfer(root, pg, namespace):
    ns = ident(namespace)
    # Schema metadata identifiers checked by ident(); no request SQL.
    # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    pg.execute(f"CREATE SCHEMA {ns}")
    with closing(connect(root)) as db:
        db.execute("BEGIN")
        ddl = schema(db)
        tables = {}
        for kind, name, _ in ddl:
            if kind != "table" or name == "idx":
                continue
            table = ident(name)
            cols = columns(db, name)
            definition = ",".join(f"{key} {t}" for key, t in cols)
            # Schema metadata identifiers checked by ident(); no request SQL.
            # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            pg.execute(
                f"CREATE TABLE {ns}.{table} (_sqlite_rowid bigint PRIMARY KEY,{definition})"
            )
            with pg.cursor().copy(f"COPY {ns}.{table} FROM STDIN") as copy:
                original = fingerprint(
                    rows(db, name, cols),
                    copy.write_row,
                )
            with pg.cursor(name="verification") as cur:
                cur.execute(
                    statement(
                        "SELECT * FROM {}.{} ORDER BY _sqlite_rowid", namespace, name
                    )
                )
                if fingerprint(cur) != original:
                    raise ValueError("import_mismatch:" + name)
            tables[name] = original
            # Schema metadata identifiers checked by ident(); no request SQL.
            # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            for idx in db.execute(f"PRAGMA index_list({table})"):
                if idx["partial"]:
                    continue
                # Schema metadata identifiers checked by ident(); no request SQL.
                # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                keys = [r[2] for r in db.execute(f"PRAGMA index_info({ident(idx[1])})")]
                if all(keys) and all(ident(k) in dict(cols) for k in keys):
                    index = ",".join(ident(k) for k in keys)
                    unique = "UNIQUE" if idx["unique"] else ""
                    # Schema metadata identifiers checked by ident(); no request SQL.
                    # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                    pg.execute(f"CREATE {unique} INDEX ON {ns}.{table} ({index})")
        # Schema metadata identifiers checked by ident(); no request SQL.
        # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        pg.execute(f"CREATE INDEX ON {ns}.blocks USING gin(body public.gin_trgm_ops)")
        # Schema metadata identifiers checked by ident(); no request SQL.
        # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        pg.execute(f"CREATE TABLE {ns}._receipt (body text NOT NULL)")
        pg.execute(
            statement("INSERT INTO {}._receipt VALUES (%s)", namespace),
            (json.dumps(dict(tables=tables, ddl=ddl)),),
        )
        return tables


def roundtrip(root, out, pg, namespace):
    """Use trusted DDL from the matching local template, never execute remote DDL."""
    ident(namespace)
    pg.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    saved = json.loads(
        pg.execute(statement("SELECT body FROM {}._receipt", namespace)).fetchone()[0]
    )
    with (
        closing(connect(root)) as template,
        destination(out, root, root_for(template)) as dest,
    ):
        ddl = schema(template)
        if saved["ddl"] != [list(x) for x in ddl]:
            raise ValueError("wrong_template")
        with closing(sqlite3.connect(dest / "chat.sqlite")) as db, db:
            for kind, name, sql in ddl:
                db.execute(sql)
                if kind != "table" or name == "idx":
                    continue
                cols = columns(template, name)
                driver = import_module("psycopg.sql")
                fields = driver.SQL(",").join(
                    driver.Identifier(key.strip('"')) for key, _ in cols
                )
                placeholders = driver.SQL(",").join([driver.SQL("?")] * (1 + len(cols)))
                with pg.cursor(name="reverse") as cur:
                    cur.execute(
                        statement(
                            "SELECT * FROM {}.{} ORDER BY _sqlite_rowid",
                            namespace,
                            name,
                        )
                    )
                    db.executemany(
                        driver.SQL("INSERT INTO {}(rowid,{}) VALUES ({})")
                        .format(driver.Identifier(name), fields, placeholders)
                        .as_string(),
                        cur,
                    )
                restored = fingerprint(rows(db, name, cols))
                if list(restored) != saved["tables"][name]:
                    raise ValueError("export_mismatch:" + name)
            db.execute("INSERT INTO idx(idx) VALUES('rebuild')")
            check_sqlite(db)
            db.execute("DELETE FROM settings WHERE name='objects.path'")
            objects_copy(db, root_for(template), dest)
        for name in (".galpi", ".astra-agent"):
            if (root / name).is_file():
                (dest / name).write_bytes((root / name).read_bytes())
    return saved["tables"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("namespace")
    parser.add_argument("--reverse-to", type=Path)
    a = parser.parse_args()
    with postgres() as pg:
        stats = (
            roundtrip(a.root, a.reverse_to, pg, a.namespace)
            if a.reverse_to
            else transfer(a.root, pg, a.namespace)
        )
    print(json.dumps({k: v[0] for k, v in stats.items()}))


if __name__ == "__main__":
    main()
