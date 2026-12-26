"""Exercise the additive migration on an isolated PostgreSQL instance."""
import os
from pathlib import Path
import re
from uuid import uuid4

import pytest

from galpi.pg_primary import SCHEMA_FILE
from galpi.pg_transfer import postgres, statement


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL required")
def test_upgrade_preserves_legacy_heads_and_retires_only_its_own_context():
    legacy = re.search(r"^CREATE TABLE galpi_desk\(.*?;",SCHEMA_FILE.read_text(),flags=re.M|re.S)
    assert legacy
    migration = (Path(__file__).resolve().parents[2]/"scripts"/"galpi_draft_places_upgrade.sql").read_text()
    ns = "galpi_drafts_"+uuid4().hex
    with postgres() as db:
        db.autocommit=True
        db.execute(statement("CREATE SCHEMA {}",ns))
        try:
            db.execute(statement("SET search_path TO {},pg_temp",ns))
            db.execute(legacy.group())
            db.execute("""INSERT INTO galpi_desk(slot,owner,chat,name,touched,head,content)
                          VALUES ('a','one','c','draft.hwpx',11,'headA',150),('b','two','d','draft.hwpx',12,'headB',160)""")
            before=db.execute("SELECT * FROM galpi_desk ORDER BY slot").fetchall()
            db.execute(migration)
            assert db.execute("SELECT * FROM galpi_desk ORDER BY slot").fetchall()==before
            assert not db.execute("SELECT 1 FROM galpi_desk_places").fetchone()
            db.execute("INSERT INTO galpi_desk_places SELECT slot,owner,head,'','' FROM galpi_desk")
            db.execute("UPDATE galpi_desk SET content=NULL,head=NULL WHERE slot='a'")
            assert db.execute("SELECT slot FROM galpi_desk_places").fetchall()==[("b",)]
            db.execute("DELETE FROM galpi_desk WHERE slot='b'")
            assert not db.execute("SELECT 1 FROM galpi_desk_places").fetchone()
        finally:
            db.rollback()
            db.execute(statement("DROP SCHEMA {} CASCADE",ns))
