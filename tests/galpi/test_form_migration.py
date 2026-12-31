"""Schema changes are exercised only on the disposable PostgreSQL fixture."""
import json
from uuid import uuid4

import psycopg
import pytest

from galpi.pg_primary import MARKER
from galpi.pg_transfer import statement
from scripts.check_form_schema import MIGRATION, check_form_schema, rehearse, verify


def test_upgrade_twice_rollback_and_member_permissions():
    rehearse()


def test_read_only_marker_and_schema(pg_session, tmp_path):
    pg = pg_session.pg
    root = tmp_path / "data"
    verify(root)
    with pg.transaction():
        pg.execute("SET TRANSACTION READ ONLY")
        path = pg.execute("SHOW search_path").fetchone()
        check_form_schema(pg)
        assert pg.execute("SHOW search_path").fetchone() == path
    wrong = tmp_path / "mismatched"
    wrong.mkdir()
    marker = json.loads((root / MARKER).read_text())
    marker["token"] = "0" * 48
    (wrong / MARKER).write_text(json.dumps(marker))
    with pytest.raises(RuntimeError, match="wrong_work_store"):
        verify(wrong)


@pytest.mark.parametrize("bad", ["public", "no_marker", "old_marker"])
def test_upgrade_refuses_unapproved_schema(pg_session, bad):
    pg = pg_session.pg
    target = pg_session.namespace
    if bad == "public":
        pg.execute("SET search_path TO public,pg_temp")
    else:
        pg.execute("DROP TABLE galpi_form_grants,galpi_forms,galpi_form_packets")
        if bad == "no_marker":
            pg.execute("DROP TABLE _galpi_primary")
        else:
            pg.execute("UPDATE _galpi_primary SET version=0")
    try:
        problem = "galpi_schema_required" if bad == "public" else "galpi_primary_required"
        with pytest.raises(RuntimeError, match=problem):
            check_form_schema(pg)
        with pytest.raises(psycopg.errors.RaiseException, match=problem):
            pg.execute(MIGRATION.read_text())
        pg.rollback()
        assert pg.execute("SELECT to_regclass('galpi_forms')").fetchone() == (None,)
    finally:
        pg.rollback()
        pg.execute(statement("SET search_path TO {},pg_temp", target))


@pytest.mark.parametrize(("change", "problem"), [
    ("ALTER TABLE galpi_forms ALTER COLUMN version TYPE int", "form_columns_mismatch"),
    ("ALTER TABLE galpi_form_grants DROP CONSTRAINT galpi_form_grants_form_fkey", "form_constraints_mismatch"),
    ("DROP INDEX form_packet_expiry", "form_indexes_mismatch"),
    ("DROP INDEX form_packet_parent; CREATE INDEX form_packet_parent ON galpi_form_packets(kind,parent)",
     "form_indexes_mismatch"),
])
def test_malformed_existing_schema_fails_preflight(pg_session, change, problem):
    with pg_session.pg.transaction(force_rollback=True):
        pg_session.pg.execute(change)
        with pytest.raises(RuntimeError, match=problem):
            check_form_schema(pg_session.pg)
    check_form_schema(pg_session.pg)


def test_migration_does_not_cross_into_another_member_store(pg_session):
    pg = pg_session.pg
    other = "galpi_unmarked_" + uuid4().hex
    namespace = pg_session.namespace
    pg.execute(statement("CREATE SCHEMA {}", other))
    try:
        # An unmarked schema must not borrow the marker via the search path.
        pg.execute(statement("SET search_path TO {},{},pg_temp", other, namespace))
        with pytest.raises(psycopg.errors.RaiseException, match="galpi_primary_required"):
            pg.execute(MIGRATION.read_text())
        pg.rollback()
        assert pg.execute("SELECT to_regclass(%s)", (other + ".galpi_forms",)).fetchone() == (None,)
        pg.execute(statement("SET search_path TO {},{},pg_temp", namespace, other))
        original = pg.execute("SHOW search_path").fetchone()
        pg.execute(MIGRATION.read_text())
        assert pg.execute("SHOW search_path").fetchone() == original
    finally:
        pg.rollback()
        pg.execute(statement("SET search_path TO {},pg_temp", namespace))
        pg.execute(statement("DROP SCHEMA {} CASCADE", other))
