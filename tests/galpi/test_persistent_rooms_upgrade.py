"""One-time cutover from the older schema on an isolated PostgreSQL 16 instance."""

import json
import os
from pathlib import Path
import re
from uuid import uuid4

import pytest

from galpi.pg_primary import SCHEMA_FILE
from galpi.pg_transfer import postgres, statement


pytestmark = pytest.mark.skipif(
    os.getenv("GALPI_TEST_PG") != "1",
    reason="requires scripts/isolated_postgres.sh",
)
MIGRATION = (Path(__file__).resolve().parents[2] / "scripts" /
             "galpi_persistent_rooms_upgrade.sql").read_text()
DOC = "T1234567890abcdef"
FINITE = "galpi.guest." + DOC
PERMANENT = "galpi.guest.T1111111111111111"
INVITATION = "galpi.invite.W2222222222222222"


def link(expires):
    return json.dumps(dict(grant="owner", hash="a" * 64, expires=expires,
                           sessions={}, verifier=None))


@pytest.fixture
def legacy():
    # Use the actual table definitions shared by the original and new schemas.
    tables = re.findall(
        r"^CREATE TABLE (?:settings|team_docs|team_rooms|team_members|team_versions|team_seats)\(.*?;",
        SCHEMA_FILE.read_text(), flags=re.M | re.S,
    )
    assert len(tables) == 6
    ns = "galpi_cutover_" + uuid4().hex
    with postgres() as db:
        db.autocommit = True
        db.execute(statement("CREATE SCHEMA {}", ns))
        try:
            db.execute(statement("SET search_path TO {},pg_temp", ns))
            db.execute("\n".join(tables))
            db.execute("INSERT INTO team_docs VALUES (%s,'team','test.hwpx','v2','v1')", (DOC,))
            db.execute("INSERT INTO team_versions(source,doc,number) VALUES ('v1',%s,1),('v2',%s,2)",
                       (DOC, DOC))
            db.execute("INSERT INTO team_members VALUES ('team','a','owner',1,'owner'),"
                       "('team','b','edit',1,'member')")
            db.execute("INSERT INTO settings VALUES (%s,%s),(%s,%s),(%s,%s)",
                       (FINITE, link(4102444800), PERMANENT, link(None), INVITATION, link(1234)))
            yield db
        finally:
            db.rollback()
            db.execute(statement("DROP SCHEMA {} CASCADE", ns))


def state(db):
    return [
        db.execute(statement("SELECT * FROM {} ORDER BY rowid", name)).fetchall()
        for name in ("settings", "team_rooms", "team_docs", "team_versions", "team_members")
    ]


def rejected(db, reason):
    from psycopg.errors import RaiseException

    before = state(db)
    with pytest.raises(RaiseException, match=reason):
        db.execute(MIGRATION)
    db.rollback()
    assert state(db) == before


@pytest.mark.parametrize("room", [None, "existing"])
def test_refuse_active_rooms_and_reservations(legacy, room):
    legacy.execute("INSERT INTO team_rooms(doc,base,room,reservation) VALUES (%s,'v2',%s,'key')",
                   (DOC, room))
    rejected(legacy, "finish_legacy_rooms_before_upgrade")
    assert legacy.execute("SELECT to_regclass('team_room_access')").fetchone() == (None,)


@pytest.mark.parametrize("value", [
    "bad-json", "[]", '{"expires":1234}', link(1234).replace('"expires": 1234,', ''),
    link("1234"), link(False), link(-1), link(0), link(0.5), link(2**63),
    link(None).replace('{"grant"', '{"expires": 1234, "grant"'),
])
def test_malformed_link_aborts_entire_migration(legacy, value):
    legacy.execute("INSERT INTO settings VALUES ('galpi.guest.Tffffffffffffffff',%s)", (value,))
    rejected(legacy, "invalid_coauthor_link")
    assert legacy.execute("SELECT to_regclass('team_room_access')").fetchone() == (None,)


def test_only_finite_coauthor_links_retired_and_new_rooms_survive_rerun(legacy):
    db = legacy
    db.execute("INSERT INTO settings VALUES ('galpi.guest.Tffffffffffffffff',%s)", (link(1234),))
    documents = state(db)[2:]
    db.execute(MIGRATION)
    assert dict(db.execute("SELECT name,value FROM settings")) == {
        PERMANENT: link(None), INVITATION: link(1234),
    }
    assert state(db)[2:] == documents
    db.execute("INSERT INTO settings VALUES (%s,%s)", (FINITE, link(None)))
    db.execute("INSERT INTO team_rooms(doc,base,room,reservation) VALUES (%s,'v2','new','key')", (DOC,))
    db.execute("INSERT INTO team_room_access VALUES ('new','c','grant','participant')")
    rejected(db, "persistent_rooms_already_installed")
    assert db.execute("SELECT kind FROM team_room_access").fetchall() == [("participant",)]
    db.execute("DELETE FROM team_rooms WHERE doc=%s", (DOC,))
    assert not db.execute("SELECT 1 FROM team_room_access").fetchall()
    assert not db.execute("SELECT 1 FROM settings WHERE name=%s", (FINITE,)).fetchall()
    assert state(db)[2:] == documents
