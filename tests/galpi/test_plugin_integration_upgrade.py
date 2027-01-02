"""Exercise the complete member migration in the disposable PostgreSQL cluster."""

from pathlib import Path
import subprocess

from galpi import model_usage
from galpi.pg_transfer import statement
from scripts.galpi_eval_store import isolated_host

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
UPGRADES = ("personal_skills", "skill_vectors", "plugins", "connectors", "market")


def _schema(pg):
    # Older installations may retain their read-only compatibility view.
    queries = {
        "columns": """SELECT table_name,column_name,data_type,column_default,is_nullable,is_identity
                      FROM information_schema.columns
                      WHERE table_schema=current_schema() AND table_name<>'sqlite_master'
                      ORDER BY table_name,ordinal_position""",
        "indexes": "SELECT indexname,indexdef FROM pg_indexes WHERE schemaname=current_schema() ORDER BY 1",
        "constraints": """SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid)
                          FROM pg_constraint WHERE connamespace=current_schema()::regnamespace ORDER BY 1,2""",
        "triggers": """SELECT trigger_name,event_object_table,action_statement
                       FROM information_schema.triggers WHERE trigger_schema=current_schema() ORDER BY 1,2""",
        "views": """SELECT viewname,definition FROM pg_views
                    WHERE schemaname=current_schema() AND viewname<>'sqlite_master' ORDER BY 1""",
    }
    return {name: pg.execute(sql).fetchall() for name, sql in queries.items()}


def _rows(pg, *tables):
    return {table: pg.execute(statement("SELECT * FROM {} ORDER BY 1", table)).fetchall() for table in tables}


def _check_upgrade(pg, namespace, root, fresh):
    pg.execute("""
        INSERT INTO galpi_accounts(email,workspace,display_name,verifier,created,signup_browser)
            VALUES('member@example.test',repeat('a',32),'회원','test',1,'test');
        INSERT INTO turns(id,owner,provider,created,receipts)
            VALUES('turn','@account-'||repeat('a',32),'synthetic',1,'[{"operation":"stream_interrupted"}]');
        INSERT INTO team_members(team,account,role,joined,grant_id)
            VALUES('team',repeat('a',32),'editor',1,'grant');
        INSERT INTO team_versions(source,doc,number,author) VALUES('src','doc',1,'test');
        INSERT INTO hwpx_collections(id,manager,title,deadline,template,request_id,fingerprint)
            VALUES('job','manager','취합','20260101','template','request','fingerprint');
    """)
    existing = _rows(pg, "galpi_accounts", "turns", "team_members", "team_versions", "hwpx_collections")

    def migrate(schema, upgrades=UPGRADES):
        use = statement("SET search_path TO {},pg_temp", schema).as_string(pg)
        args = ["psql", "-X", "-w", "-h", str(isolated_host()), "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c", use]
        for name in upgrades:
            args.extend(["-f", str(SCRIPTS / f"galpi_{name}_upgrade.sql")])
        return subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=30)

    assert "galpi_schema_required" in migrate("public").stderr
    assert model_usage.upgrade(root) == 1
    result = migrate(namespace)
    assert result.returncode == 0, result.stderr
    assert _schema(pg) == fresh
    assert _rows(pg, *existing) == existing
    pg.execute("""
        INSERT INTO galpi_writing_skills(id,owner,title,description,prompt,audience,team,pin,cost,updated)
            VALUES('s',repeat('a',32),'개인 스킬','','','private','','abc',0,1);
        INSERT INTO galpi_plugins(id,owner,latest) VALUES('p',repeat('a',32),1);
        INSERT INTO galpi_plugin_versions(plugin,version,name,description,kind,permissions,address,content,created)
            VALUES('p',1,'시험','','html','{}','','test',1);
        INSERT INTO galpi_plugin_installs(account,plugin,version,permissions) VALUES(repeat('a',32),'p',1,'{}');
        INSERT INTO galpi_plugin_history(account,plugin,version) VALUES(repeat('a',32),'p',1);
        INSERT INTO galpi_plugin_work(account,plugin,work_key,version,scope,app_name,updated,payload)
            SELECT account,plugin,work_key,version,'private','시험',1,'{}' FROM galpi_plugin_installs;
        INSERT INTO galpi_connectors(id,config) VALUES('c','{}');
        INSERT INTO galpi_connector_history VALUES('c','org',1,1,'{}','route');
        INSERT INTO galpi_market(kind,source,owner,version,revision,status,scope,org,field,tags,example,created)
            VALUES('plugin','p',repeat('a',32),'1',1,'pending','all','','기타','{}','',1);
    """)
    # Recreate the old 64 KiB ceiling on a populated member database.
    pg.execute("""ALTER TABLE galpi_plugin_work DROP CONSTRAINT galpi_plugin_work_payload_check,
                  ADD CONSTRAINT galpi_plugin_work_payload_check CHECK (octet_length(payload)<=65536)""")
    saved = _rows(pg, *existing, "galpi_writing_skills", "galpi_plugins", "galpi_plugin_versions",
                  "galpi_plugin_installs", "galpi_plugin_history", "galpi_plugin_work", "galpi_connectors",
                  "galpi_connector_history", "galpi_market", "galpi_model_usage")
    assert model_usage.upgrade(root) == 0
    result = migrate(namespace)
    assert result.returncode == 0, result.stderr
    assert _schema(pg) == fresh
    assert _rows(pg, *saved) == saved

    # Reapplying the connector and market migrations must leave the larger work limit alone.
    pg.execute("""
        ALTER TABLE galpi_market DROP COLUMN extra_fields;
        DROP FUNCTION protect_market_owner() CASCADE;
        DROP TABLE galpi_market_transfers,galpi_market_custody,galpi_market_delegates,galpi_oauth,galpi_connector_logins;
    """)
    for _ in range(2):
        result = migrate(namespace, ("connectors", "market"))
        assert result.returncode == 0, result.stderr
        assert _schema(pg) == fresh
        assert _rows(pg, *saved) == saved
        assert pg.execute("""SELECT 1 FROM pg_trigger WHERE tgname='protect_market_owner'
                          AND tgrelid='galpi_accounts'::regclass""").fetchone()


def test_plugin_upgrade_matches_fresh_install_and_preserves_members(pg_session, tmp_path):
    # Reconstruct the pre-PLUGIN surface without requiring Git history in CI.
    pg = pg_session.pg
    fresh = _schema(pg)
    pg.execute("""
        DROP FUNCTION protect_market_owner(),on_block_windows_delete(),on_block_windows_revoke(),
            on_skill_vectors_delete(),on_skill_vectors_revoke() CASCADE;
        DROP TABLE galpi_market_transfers,galpi_market_custody,galpi_market_delegates,galpi_oauth,galpi_connector_logins,
            galpi_skill_forms,galpi_skill_additions,galpi_skill_assets,galpi_skill_passages,galpi_skill_people,
            galpi_writing_skills,galpi_skill_vectors,galpi_block_windows,preview_quota,galpi_model_usage,
            galpi_connector_history,galpi_connectors,galpi_connector_results,galpi_connector_citations,
            galpi_plugins,galpi_plugin_versions,galpi_plugin_installs,galpi_plugin_data,
            galpi_plugin_work,galpi_plugin_history,galpi_market,galpi_market_bundles,
            galpi_market_skills,galpi_market_skill_assets,galpi_market_inbox,galpi_market_update_reads,
            galpi_market_activity,galpi_market_pins,galpi_market_reports CASCADE;
    """)
    _check_upgrade(pg, pg_session.namespace, tmp_path / "data", fresh)
