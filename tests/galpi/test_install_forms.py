"""Closed install against disposable PostgreSQL and synthetic approved backups."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from galpi.pg_transfer import postgres, statement
from galpi.storage import manifest
from tests.galpi.test_pg_backup import restored_store


install = SimpleNamespace(**runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "scripts" / "galpi-install.py")))


def test_old_snapshot_upgraded_only_in_separate_db(pg_session, tmp_path, monkeypatch):
    source, namespace = pg_session.pg, pg_session.namespace
    identity, payload = tmp_path / "data", b"saved submission"
    (identity / ".galpi").write_text("isolated-backup-test")
    digest = sha256(payload).hexdigest()
    (identity / "files" / digest).write_bytes(payload)
    source.execute("INSERT INTO sources(id,owner,name,version,hash) VALUES ('v1','author','기존 제출',1,%s)",
                   (digest,))
    source.execute("""
        DROP TABLE galpi_form_grants,galpi_forms,galpi_form_packets;
        INSERT INTO hwpx_collections(id,manager,title,deadline,template,request_id,fingerprint)
          VALUES ('job','author','모의 취합','2027-04-01','blank','req','test');
        INSERT INTO hwpx_targets(id,collection,ordinal,name,applied)
          VALUES ('office','job',1,'모의기관','first');
        INSERT INTO hwpx_submissions(id,target,channel,request_id,source,number,submitted,previous)
          VALUES ('first','office','mail','r1','v1',1,100,NULL);
    """)
    role = "forms_web_" + uuid4().hex
    source.execute(statement("CREATE ROLE {} LOGIN", role))
    try:
        with restored_store(identity, tmp_path, monkeypatch):
            root = tmp_path / "restored" / "work"
            assert (root / "files" / digest).read_bytes() == payload
            with postgres() as db:
                install.prepare_forms(db, root, namespace)
                install.grants(db, (namespace,), role)
            with monkeypatch.context() as patch:
                patch.setenv("PGUSER", role)
                with postgres() as web:
                    install.verify_web(web, root, namespace, role)
                    assert web.execute("SELECT source FROM hwpx_submissions WHERE id='first'").fetchone() == ("v1",)
                    assert web.execute("""SELECT has_table_privilege('galpi_forms','UPDATE'),
                        has_table_privilege('galpi_form_grants','UPDATE'),
                        has_table_privilege('galpi_form_packets','UPDATE'),
                        has_schema_privilege(current_schema(),'CREATE')""").fetchone() == (False, False, True, False)
                    with pytest.raises(install.Stop, match="웹 계정"):
                        install.verify_web(web, root, namespace, "wrong")
    finally:
        source.execute(statement("DROP ROLE {}", role))
    assert source.execute("SELECT to_regclass('galpi_forms')").fetchone() == (None,)
    snapshot = tmp_path / "snapshot"
    assert manifest(snapshot) == json.loads((snapshot / "manifest.json").read_bytes())


def test_new_install_and_existing_form_preserved(pg_session, tmp_path):
    pg, namespace = pg_session.pg, pg_session.namespace
    root = tmp_path / "data"
    install.prepare_forms(pg, root, namespace)
    pg.execute("""INSERT INTO galpi_forms(id,owner,kind,name,version,content,created)
                  VALUES ('f','author','form','기존',1,'원문',1);
                  INSERT INTO galpi_form_grants(form,recipient) VALUES ('f','reader');
                  DROP TABLE galpi_form_packets""")
    install.prepare_forms(pg, root, namespace)
    assert pg.execute("""SELECT content,recipient FROM galpi_forms
                         JOIN galpi_form_grants ON id=form""").fetchone() == ("원문", "reader")


def test_restore_rejects_wrong_target_and_rolls_back_partial_ddl(pg_session, tmp_path):
    pg, namespace = pg_session.pg, pg_session.namespace
    root = tmp_path / "data"
    pg.execute("DROP TABLE galpi_form_packets; ALTER TABLE galpi_forms ALTER COLUMN version TYPE int")
    with pytest.raises(install.Stop, match="스키마"):
        install.prepare_forms(pg, root, "galpi_wrong")
    with pytest.raises(RuntimeError, match="form_columns_mismatch"):
        install.prepare_forms(pg, root, namespace)
    assert pg.execute("SELECT to_regclass('galpi_form_packets')").fetchone() == (None,)
