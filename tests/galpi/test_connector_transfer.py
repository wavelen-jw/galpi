"""Fresh, existing, offline and restored member stores. Disposable PostgreSQL only."""
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import pytest

from galpi import connector_metrics
from galpi.backend.store import Store
from galpi.pg_transfer import statement
from scripts.check_connector_schema import check_connector_schema, verify
from scripts.galpi_docker_bundle import layout
from scripts.galpi_eval_store import isolated_host
from tests.galpi.test_install_forms import install
from tests.galpi.test_pg_backup import restored_store

ROOT = Path(__file__).resolve().parents[2]


def seed(pg):
    pg.execute("""
        INSERT INTO galpi_accounts(email,workspace,verifier,created,signup_browser)
            VALUES ('user@example.org','account','fixture',1,'local');
        INSERT INTO turns(id,status) VALUES ('turn1','completed');
        INSERT INTO galpi_connectors VALUES ('works','{}');
        INSERT INTO galpi_connector_history VALUES ('works','org',1,1,'{}','local');
        INSERT INTO galpi_connector_citations VALUES ('turn1','works',1,'{}');
        INSERT INTO galpi_connector_logins VALUES ('works','account','org',1,500,'fixture',1);
        INSERT INTO galpi_oauth VALUES ('pending','account','works',500,0,0,'fixture');
    """)


def snapshot(pg):
    return [pg.execute(statement("SELECT * FROM {}", table)).fetchall() for table in (
        "galpi_connectors", "galpi_connector_history", "galpi_connector_citations",
        "galpi_connector_logins", "galpi_oauth")]


def test_upgrade_and_flat_bundle_keep_all_rows(pg_session, tmp_path):
    pg, ns = pg_session.pg, pg_session.namespace
    verify(tmp_path / "data")
    seed(pg)
    original = snapshot(pg)
    pg.execute("DROP TABLE galpi_connector_metrics")
    with pytest.raises(RuntimeError, match="metrics_missing"):
        check_connector_schema(pg)
    owner, web = ("qa_" + uuid4().hex for _ in range(2))
    pg.execute(statement("CREATE ROLE {} LOGIN", owner))
    pg.execute(statement("CREATE ROLE {}", web))
    pg.execute(statement("ALTER SCHEMA {} OWNER TO {}", ns, owner))
    pg.execute(statement("GRANT SELECT ON _galpi_primary TO {}", owner))
    pg.execute(statement("GRANT USAGE ON SCHEMA {} TO {}", ns, web))
    files, _ = layout([])
    for name in ("galpi_connectors_upgrade.sql", "connectors.sql", "CONNECTORS.md", "CONNECTOR-TOOLS.md"):
        shutil.copyfile(ROOT / files[name], tmp_path / name)

    def upgrade(role, flat=False):
        migration = "galpi_connectors_upgrade.sql"
        args = ["-v", "flat_bundle=1"] if flat else []
        return subprocess.run(["psql", "-X", "-w", "-h", str(isolated_host()), "-U", owner,
            "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-v", "web_role=" + role, *args,
            "-c", statement("SET search_path TO {},pg_temp", ns).as_string(pg),
            "-f", str((tmp_path if flat else ROOT / "scripts") / migration)],
            cwd=tmp_path, capture_output=True, text=True, timeout=20)

    # A schema-only owner must not silently acquire rights on another role's tables.
    assert upgrade(web).returncode != 0
    assert snapshot(pg) == original
    for name in ("galpi_connectors", "galpi_connector_results", "galpi_connector_citations",
                 "galpi_connector_history", "galpi_connector_logins", "galpi_oauth"):
        pg.execute(statement("ALTER TABLE {} OWNER TO {}", name, owner))
    failed = upgrade("missing_" + web)
    assert failed.returncode != 0 and "missing_" + web in failed.stderr
    assert pg.execute("SELECT to_regclass('galpi_connector_metrics')").fetchone() == (None,)
    for flat in (False, True):
        result = upgrade(web, flat)
        assert result.returncode == 0, result.stderr
        assert snapshot(pg) == original
        with pg.transaction():
            pg.execute(statement("SET LOCAL ROLE {}", web))
            check_connector_schema(pg)
            assert pg.execute("SELECT has_schema_privilege(current_schema(),'CREATE')").fetchone() == (False,)
            pg.execute("INSERT INTO galpi_connector_metrics VALUES ('org','works',1,'ok',1,1)")
            pg.execute("UPDATE galpi_connector_metrics SET calls=calls+1")
            assert pg.execute("SELECT calls FROM galpi_connector_metrics").fetchone() == (2,)
            pg.execute("DELETE FROM galpi_connector_metrics")
    pg.execute(statement("REVOKE UPDATE ON galpi_connector_metrics FROM {}", web))
    with pg.transaction():
        pg.execute(statement("SET LOCAL ROLE {}", web))
        with pytest.raises(RuntimeError, match="privilege_UPDATE"):
            check_connector_schema(pg)


@pytest.mark.parametrize("old", [True, False])
def test_backup_and_destination_only_upgrade(pg_session, tmp_path, monkeypatch, old):
    pg, ns = pg_session.pg, pg_session.namespace
    seed(pg)
    initial = snapshot(pg)
    if old:
        pg.execute("DROP TABLE galpi_connector_metrics")
    else:
        pg.execute("INSERT INTO galpi_connector_metrics VALUES ('org','works',1,'ok',1,1)")
    root = tmp_path / "data"
    (root / ".galpi").write_text("isolated-transfer-test")
    with restored_store(root, tmp_path, monkeypatch) as restored:
        target = tmp_path / "restored/work"
        with restored.db() as db:
            if old:
                assert db.pg.execute("SELECT to_regclass('galpi_connector_metrics')").fetchone() == (None,)
            else:
                check_connector_schema(db.pg)
            for _ in range(2):
                install.prepare_connectors(db.pg, target, ns)
            check_connector_schema(db.pg)
            assert db.pg.execute("SELECT count(*) FROM galpi_connector_metrics").fetchone() == (0,)
            assert snapshot(db.pg) == initial[:3] + [[], []]
    assert snapshot(pg) == initial
    assert pg.execute("SELECT to_regclass('galpi_connector_metrics') IS NULL").fetchone() == (old,)


def test_retention_and_display_windows(pg_session, tmp_path, monkeypatch):
    pg = pg_session.pg
    monkeypatch.setattr(connector_metrics, "now", lambda: 1000 * 3600)
    pg.execute("""INSERT INTO galpi_connector_metrics
        SELECT 'org','works',h,'성공',1,10 FROM generate_series(832,1001) h""")
    with connector_metrics.measure(Store(tmp_path / "data"), "org", "works") as outcome:
        outcome[0] = "권한"
    assert pg.execute("SELECT min(hour) FROM galpi_connector_metrics").fetchone() == (833,)
    rows = connector_metrics.report(pg_session, "org", {"works":"test"})
    assert rows[0]["calls"] == 25 and rows[0]["success"] == 24 and rows[0]["errors"] == {"권한":1}
    assert connector_metrics.report(pg_session, "other", {"works":"test"}) == []


def test_missing_index_or_wrong_table_stops_cutover(pg_session):
    pg = pg_session.pg
    with pg.transaction(force_rollback=True):
        pg.execute("DROP INDEX connector_metrics_hour")
        with pytest.raises(RuntimeError, match="metrics_index_mismatch"):
            check_connector_schema(pg)
    with pg.transaction(force_rollback=True):
        pg.execute("ALTER TABLE galpi_connector_metrics ALTER COLUMN duration DROP NOT NULL")
        with pytest.raises(RuntimeError, match="metrics_columns_mismatch"):
            check_connector_schema(pg)
    check_connector_schema(pg)
