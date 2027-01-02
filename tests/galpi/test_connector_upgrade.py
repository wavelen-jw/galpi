"""Apply the actual psql upgrade in a disposable PostgreSQL cluster only."""
from pathlib import Path
import subprocess
from uuid import uuid4

from galpi.pg_transfer import statement
from scripts.galpi_eval_store import isolated_host

MIGRATION = Path(__file__).resolve().parents[2] / "scripts/galpi_connectors_upgrade.sql"


def run_upgrade(pg, namespace, tmp_path):
    use = statement("SET search_path TO {}, public, pg_temp", namespace).as_string(pg)
    return subprocess.run(
        ["psql", "-X", "-w", "-h", str(isolated_host()), "-d", "postgres",
         "-v", "ON_ERROR_STOP=1", "-c", use, "-f", str(MIGRATION)],
        cwd=tmp_path, capture_output=True, text=True, timeout=20,
    )


def test_connector_upgrade_scope_repeat_and_role(pg_session, tmp_path):
    pg = pg_session.pg
    ns = pg_session.namespace
    pg.execute("DROP TABLE galpi_connector_metrics, galpi_connector_history, galpi_oauth,galpi_connector_logins, galpi_connector_citations, galpi_connector_results, galpi_connectors")
    pg.execute("INSERT INTO turns(id,status) VALUES('test','completed')")
    result = run_upgrade(pg, ns, tmp_path)
    assert result.returncode == 0, result.stderr
    assert pg.execute("""SELECT relname, relpersistence::text FROM pg_class WHERE relnamespace=current_schema()::regnamespace
                       AND relkind='r' AND relname LIKE 'galpi_connector%' ORDER BY relname""").fetchall() == [
        ("galpi_connector_citations", "p"), ("galpi_connector_history", "p"), ("galpi_connector_logins", "p"), ("galpi_connector_metrics", "u"), ("galpi_connector_results", "u"), ("galpi_connectors", "p")]
    pg.execute("INSERT INTO galpi_connectors VALUES ('kept','{}')")
    pg.execute("INSERT INTO galpi_connector_citations VALUES ('test','kept',1,'{}')")
    assert run_upgrade(pg, ns, tmp_path).returncode == 0
    assert pg.execute("SELECT id FROM galpi_connectors").fetchall() == [("kept",)]
    assert pg.execute("SELECT turn FROM galpi_connector_citations").fetchall() == [("test",)]

    # Exercise the documented extra grants with an unprivileged runtime role.
    role = "connector_web_" + uuid4().hex
    with pg.transaction(force_rollback=True):
        pg.execute(statement("CREATE ROLE {}", role))
        pg.execute(statement("GRANT USAGE ON SCHEMA {} TO {}", ns, role))
        pg.execute(statement("GRANT SELECT,INSERT,UPDATE,DELETE ON galpi_connectors,galpi_connector_logins,galpi_oauth TO {}", role))
        pg.execute(statement("GRANT SELECT,INSERT,UPDATE,DELETE ON galpi_connector_results,galpi_connector_metrics TO {}", role))
        pg.execute(statement("GRANT SELECT,INSERT ON galpi_connector_history,galpi_connector_citations TO {}", role))
        pg.execute(statement("SET LOCAL ROLE {}", role))
        pg.execute("INSERT INTO galpi_connector_metrics VALUES ('org','source',1,'ok',1,125)")
        assert pg.execute("SELECT duration FROM galpi_connector_metrics").fetchone()==(125,)
        pg.execute("DELETE FROM galpi_connector_metrics")
        pg.execute("""INSERT INTO galpi_connectors VALUES ('kept','{"v":2}')
                      ON CONFLICT(id) DO UPDATE SET config=excluded.config""")
        pg.execute("INSERT INTO galpi_connector_results VALUES ('k','kept',1,'owner','','luna',1,10,'{}')")
        pg.execute("UPDATE galpi_connector_results SET payload='checked' WHERE token='k'")
        pg.execute("INSERT INTO galpi_connector_history VALUES ('kept','org',1,1,'{}','stamp')")
        assert pg.execute("SELECT revision FROM galpi_connector_history").fetchall() == [(1,)]
        assert pg.execute("SELECT token FROM galpi_connector_results ORDER BY expires,ctid").fetchall() == [("k",)]
        pg.execute("DELETE FROM galpi_connector_results WHERE connector='kept'")
        pg.execute("DELETE FROM galpi_connector_logins WHERE connector='kept'")
        pg.execute("INSERT INTO galpi_oauth(id,account,connector,expires,sealed) VALUES('a','b','c',10,'sealed')")
        pg.execute("UPDATE galpi_oauth SET checked_until=1 WHERE id='a'")
        pg.execute("DELETE FROM galpi_oauth WHERE id='a'")
        pg.execute("INSERT INTO galpi_connectors VALUES ('removed','{}')")
        pg.execute("DELETE FROM galpi_connectors WHERE id='removed'")
        pg.execute("RESET ROLE")
        pg.execute("INSERT INTO turns(id,status) VALUES('second','completed')")
        pg.execute(statement("SET LOCAL ROLE {}", role))
        pg.execute("INSERT INTO galpi_connector_citations VALUES ('second','kept',1,'{}')")
        assert pg.execute("SELECT count(*) FROM galpi_connector_citations").fetchone() == (2,)
    pg.execute("DELETE FROM turns WHERE id='test'")
    assert not pg.execute("SELECT 1 FROM galpi_connector_citations").fetchone()


def test_connector_upgrade_refuses_wrong_store(pg_session, tmp_path):
    pg = pg_session.pg
    assert "galpi_schema_required" in run_upgrade(pg, "public", tmp_path).stderr
    pg.execute("DROP TABLE galpi_connector_metrics, galpi_connector_history, galpi_oauth,galpi_connector_logins, galpi_connector_citations, galpi_connector_results, galpi_connectors")
    pg.execute("UPDATE _galpi_primary SET version=2")
    result = run_upgrade(pg, pg_session.namespace, tmp_path)
    assert result.returncode != 0 and "galpi_primary_required" in result.stderr
    assert pg.execute("SELECT to_regclass('galpi_connectors')").fetchone() == (None,)
