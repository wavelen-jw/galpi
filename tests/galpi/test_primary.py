"""Local lifecycle checks and optional disposable PostgreSQL integration."""

import os
import sqlite3
from uuid import uuid4
import pytest
from tests.galpi.test_accounts import browsers as browsers, site as site

from galpi.backend.store import Store
from galpi.backend import runs
from galpi.pg_primary import promote, export_current
from galpi.pg_transfer import postgres, statement
from galpi import storage


def test_reuse_does_not_retain_cursor_scope_or_partial_transaction(tmp_path):
    store = Store(tmp_path)
    with store.db() as db:
        cur = db.execute("SELECT 1 UNION SELECT 2")
        assert cur.fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        cur.fetchone()
    with store.db() as db:
        db.create_function("approved_in_session", 1, lambda _: 1)
        db.execute("CREATE TEMP VIEW sources AS SELECT 1 AS id")
        assert (
            db.execute("SELECT approved_in_session(id) FROM sources").fetchone()[0] == 1
        )
    with store.db() as db:
        assert not db.execute("SELECT * FROM sources").fetchone()
        with pytest.raises(sqlite3.OperationalError):
            db.execute("SELECT approved_in_session(1)")
    with pytest.raises(LookupError), store.db() as db:
        db.execute("INSERT INTO settings VALUES('rollback','ok')")
        raise LookupError
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM settings WHERE name='rollback'").fetchone()


@pytest.mark.skipif(
    os.getenv("GALPI_TEST_PG") != "1", reason="disposable test server only"
)
def test_primary_writes_restart_restore(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from galpi.backend.materials import ingest, ranked
    from galpi.core import worker
    from galpi.backend.objects import externalize
    from tests.galpi.test_storage import populate, check

    src = tmp_path / "work"
    first = populate(src)
    assert externalize(first) == 1
    ns = "galpi_round" + uuid4().hex
    with postgres() as pg:
        promote(src, pg, ns)
        try:
            a = Store(src)
            b = Store(src)
            with pytest.raises(ValueError, match="export_current"):
                storage.usage(src)
            check(a)
            a.prune(90)
            with a.db() as db:
                db.execute(
                    "INSERT INTO memories(id,owner,body,active,kind) "
                    "VALUES('fixture-trigger','user','sample',1,'decision')"
                )
                db.execute("UPDATE memories SET active=0 WHERE id='fixture-trigger'")
                db.execute("DELETE FROM memories WHERE id='fixture-trigger'")
            sid = ingest(
                a,
                "user",
                "after.txt",
                b"unique phrase after promotion",
                defer_vectors=True,
                initial_approval=1,
            )
            with b.db() as db:
                assert (
                    ranked(db, "user", "unique phrase", dense=False)[0]["source"] == sid
                )
                assert ranked(db, "user", "unique", dense=False)[0]["source"] == sid
                assert ranked(db, "another", "unique", dense=False) == []
                db.execute(
                    "INSERT INTO chats VALUES('added','user','새 대화',NULL,321)"
                )
                db.execute(
                    "INSERT INTO turns(id,status) VALUES('alive','running'),('lost','running')"
                )
                runs.start(db, "alive", "node1")
                runs.start(db, "lost", "node2")
                db.execute("UPDATE run_leases SET expires=0 WHERE turn='lost'")
            runs.heartbeat(a, "node1")
            with a.db() as db:
                assert (
                    db.execute("SELECT status FROM turns WHERE id='lost'").fetchone()[0]
                    == "interrupted"
                )
                assert (
                    db.execute("SELECT status FROM turns WHERE id='alive'").fetchone()[
                        0
                    ]
                    == "running"
                )
                assert (
                    db.execute(
                        "SELECT pos FROM chat_nav WHERE chat='added'"
                    ).fetchone()[0]
                    == -321
                )
            monkeypatch.setattr(
                worker.materials, "contract", lambda: SimpleNamespace(dim=2048)
            )
            jobs = worker.Jobs(a)
            jobs.submit_file("user", sid)
            token, _ = jobs.claim(1)
            peer = worker.Jobs(b)
            assert peer.claim(200) is None
            newer, work = peer.claim(301)
            jobs.finish(token)
            assert work.key == sid and not peer.claim(302)
            peer.finish(newer)
            dest = tmp_path / "out"
            export_current(src, dest, pg)
            back = Store(dest)
            check(back)
            with back.db() as db:
                key = db.execute(
                    "SELECT hash FROM sources WHERE id=?", (sid,)
                ).fetchone()[0]
                assert (
                    back.file_dir / key
                ).read_bytes() == b"unique phrase after promotion"
                assert db.execute(
                    "SELECT rowid FROM idx WHERE idx MATCH 'unique'"
                ).fetchone()
                assert (
                    db.execute(
                        "SELECT pos FROM chat_nav WHERE chat='added'"
                    ).fetchone()[0]
                    == -321
                )
        finally:
            pg.rollback()
            pg.execute(statement("DROP SCHEMA {} CASCADE", ns))


@pytest.mark.skipif(
    os.getenv("GALPI_TEST_PG") != "1", reason="disposable test server only"
)
def test_two_sites_share_chat_and_editor_authorization(
    site, browsers, tmp_path, monkeypatch
):
    from galpi.website import private, Site
    from galpi.onedit.policy import SCOPES, WIRE
    from tests.galpi.test_website import LUNA, HOST
    from tests.galpi.test_accounts import register, example_data, check_data
    from tests.galpi.test_onedit import LOCAL

    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES", raising=False)
    root = tmp_path / "isolated"
    private(root, *site.models)
    ns = "galpi_web" + uuid4().hex
    with postgres() as pg:
        promote(root, pg, ns)
        try:
            hosts = [
                Site.members(
                    site.web.legacy, private(root, *site.models), site.web.archive
                )
                for _ in range(2)
            ]
            assert hosts[0].daily._claim(0) is None
            a, b = [browsers(host) for host in hosts]
            register(a)
            ids = example_data(a)
            b.cookies.update(a.cookies)
            b.headers["X-Galpi-Workspace"] = a.headers["X-Galpi-Workspace"]
            check_data(b, ids)
            editor, other = [host.work.state.onedit for host in hosts]
            for host in hosts:
                host.work.state.onedit.models = host.models
            grant = a.post(
                LUNA + "/onedit/session",
                json={"chat": ids[0], "release": editor.release},
            ).json()
            cookie = other.admit(grant["ticket"], "")
            assert editor.has_asset_grant(cookie)
            data = dict(
                **WIRE,
                sessionId=grant["sessionId"],
                sessionProof=grant["sessionProof"],
                origin=HOST,
            )
            connect = dict(**data, method="connect", permissions=list(SCOPES))
            assert editor.authorize(connect, cookie)
            assert not other.authorize(connect, cookie)
            assert other.authorize(
                dict(**data, method="getState", binding=LOCAL), cookie
            )
            assert not editor.authorize(
                dict(**data, method="getState", binding=LOCAL), "bad"
            )
        finally:
            pg.rollback()
            pg.execute(statement("DROP SCHEMA {} CASCADE", ns))


@pytest.mark.skipif(
    os.getenv("GALPI_TEST_PG") != "1", reason="disposable test server only"
)
def test_live_vectors_update_and_revocation(tmp_path, monkeypatch):
    import numpy as np
    from galpi import pg_search
    from galpi.core import nemotron, worker
    from types import SimpleNamespace
    from galpi.backend import materials

    src = tmp_path / "vectors"
    s = Store(src)
    from hashlib import sha256

    key = sha256(b"data").hexdigest()
    (s.file_dir / key).write_bytes(b"data")
    vec = np.random.default_rng(2048).normal(size=(80, 2, 2048)).astype(np.float32)
    vec /= np.linalg.norm(vec, axis=2, keepdims=True)
    with s.db() as db:
        db.execute(
            "INSERT INTO sources(id,owner,name,hash,approved) VALUES('d','u','test',?,1)",
            (key,),
        )
        db.executemany(
            "INSERT INTO blocks(id,source,n,body,vec,vec_contract) VALUES(?,'d',?,'본문',?,?)",
            (
                (i + 1, i + 1, v.tobytes(), nemotron.CONTRACT.key)
                for i, v in enumerate(vec)
            ),
        )
    ns = "galpi_vec" + uuid4().hex
    monkeypatch.setenv("GALPI_PG_SEARCH", "primary")
    monkeypatch.setattr(materials, "contract", lambda: nemotron.CONTRACT)
    monkeypatch.setattr(
        nemotron,
        "load",
        lambda: (None, SimpleNamespace(device=SimpleNamespace(type="cpu"))),
    )
    monkeypatch.setattr(worker.index_resources, "configure", lambda: [])
    monkeypatch.setattr(worker.Worker, "_recover", lambda _: iter(()))
    with postgres() as pg:
        promote(src, pg, ns)
        try:
            main = Store(src)
            q = vec[0, 0]
            pg_search.install(main)
            with main.db() as db:
                assert pg_search.candidates(db, "u", q) is None
            worker.Worker(main).run(True)
            with main.db() as db:
                assert 1 in pg_search.candidates(db, "u", q)
                assert not pg_search.candidates(db, "other", q)
                assert materials.ranked(db, "u", "본문", query_vector=q)
                db.execute("UPDATE blocks SET vec=? WHERE id=1", (vec[2].tobytes(),))
                assert pg_search.candidates(db, "u", q) is None
            assert pg_search.refresh(main) == 1
            with main.db() as db:
                assert 1 in pg_search.candidates(db, "u", q)
                db.execute("UPDATE sources SET approved=0")
                assert db.execute("SELECT count(*) FROM candidates").fetchone()[0] == 0
                assert pg_search.candidates(db, "u", q) is None
                db.execute("UPDATE sources SET approved=1")
            assert pg_search.refresh(main) == 32
            with main.db() as db:
                db.execute("DELETE FROM blocks")
                assert not db.execute("SELECT 1 FROM pending_vectors").fetchone()
                assert not db.execute("SELECT 1 FROM candidates").fetchone()
        finally:
            pg.rollback()
            pg.execute(statement("DROP SCHEMA {} CASCADE", ns))


def test_file_queue_and_bounded_wait():
    from galpi.backend.postgres import Admission
    from concurrent.futures import ThreadPoolExecutor
    from time import sleep

    pool = Admission(1)
    assert pool.acquire(0)
    assert not pool.acquire(0.001)
    seen = []

    def job(kind, k):
        assert pool.acquire(2, file_lookup=kind)
        seen.append(k)
        pool.release()

    with ThreadPoolExecutor(4) as ex:
        futures = []
        for k in range(4):
            futures.append(ex.submit(job, k >= 2, k))
            for _ in range(500):
                with pool.lock:
                    if len(pool.files) + len(pool.queue) == k + 1:
                        break
                sleep(0.001)
        pool.release()
        for f in futures:
            f.result()
    assert seen == [2, 0, 3, 1] and pool.available == 1


def test_worker_resumes_chunks_and_retries_transient_failures(tmp_path, monkeypatch):
    from galpi.core import worker
    from types import SimpleNamespace

    store = Store(tmp_path)
    monkeypatch.setattr(worker.materials, "contract", lambda: SimpleNamespace(dim=2048))
    queue = worker.Jobs(store)
    node = worker.Worker(store)
    assert not queue.cold_encoder
    with queue.foreground(None):
        queue.submit_file("owner", "first", current=True)
    seen = []

    def step(_worker, owner, key, cursor):
        seen.append((owner, key, cursor[0]))
        if len(seen) == 1:
            return 12, 4
        if len(seen) == 2:
            raise OSError("interrupted")
        return None

    monkeypatch.setattr(worker.block_index, "step", step)
    assert node.process() and node.process() and not node.process()
    with store.db() as db:
        assert db.execute("SELECT attempts FROM index_jobs").fetchone()[0] == 1
        db.execute("UPDATE index_jobs SET until=0")
    other = worker.Worker(store)
    assert other.process() and not other.process()
    assert seen == [
        ("owner", "first", 0),
        ("owner", "first", 12),
        ("owner", "first", 12),
    ]
    queue.close()
    assert queue.closed


def test_block_silent_local_start(tmp_path, monkeypatch):
    (tmp_path / ".galpi").write_text("fixture")
    monkeypatch.setenv("GALPI_REQUIRE_PRIMARY", "1")
    with pytest.raises(RuntimeError, match="missing_or_invalid_primary"):
        Store(tmp_path)
    assert not (tmp_path / "chat.sqlite").exists()


def test_offline_storage_commands(tmp_path, monkeypatch, capsys):
    import sys, json
    from tests.galpi.test_storage import populate, check

    src = tmp_path / "original"
    populate(src)

    def run(*args):
        with monkeypatch.context() as patch:
            patch.setattr(sys, "argv", ["storage", *map(str, args)])
            previous = os.umask(0o077)
            try:
                storage.main()
            finally:
                os.umask(previous)
        return json.loads(capsys.readouterr().out)

    assert run("externalize", src, "--quiesced")["externalized"] == 1
    assert run("usage", src)
    run("relocate", src, "--quiesced", "--out", tmp_path / "shared")
    backup = tmp_path / "backup"
    info = run("backup", src, "--quiesced", "--out", backup)
    dest = tmp_path / "restored"
    run(
        "restore",
        backup,
        "--out",
        dest,
        "--quiesced",
        "--sha256",
        info["manifest_sha256"],
    )
    check(Store(dest / "work"))


def test_site_requires_postgres_by_default(tmp_path, monkeypatch):
    from galpi.pg_primary import check_work_store
    from galpi.website import create_site

    monkeypatch.delenv("GALPI_WORK_DB", raising=False)
    monkeypatch.setenv("GALPI_WORK_DATA", str(tmp_path))
    with pytest.raises(ValueError, match="postgres_required"):
        create_site()
    assert not (tmp_path / "chat.sqlite").exists()
    monkeypatch.setenv("GALPI_WORK_DB", "sqlite")
    check_work_store(tmp_path)
    (tmp_path / ".galpi-primary").write_text("{}")
    with pytest.raises(ValueError, match="cannot_use_sqlite"):
        check_work_store(tmp_path)
    monkeypatch.setenv("GALPI_WORK_DB", "typo")
    with pytest.raises(ValueError, match="invalid_GALPI_WORK_DB"):
        check_work_store(tmp_path)


def check_skill_vector_cleanup(db):
    db.execute("INSERT INTO sources(id,approved) VALUES('a',1),('b',1)")
    db.execute(
        "INSERT INTO galpi_skill_vectors(kind,item,fingerprint,contract) "
        "VALUES('source','a','','v'),('source','b','','v'),('material','a','','v')"
    )
    db.execute("UPDATE sources SET approved=0 WHERE id='a'")
    assert {row[0] for row in db.execute(
        "SELECT item FROM galpi_skill_vectors WHERE kind='source'"
    )} == {"b"}
    db.execute("DELETE FROM sources WHERE id='b'")
    assert [row[0] for row in db.execute("SELECT kind FROM galpi_skill_vectors")] == ["material"]


def test_sqlite_skill_vector_cleanup(tmp_path):
    with Store(tmp_path).db() as db:
        check_skill_vector_cleanup(db)


@pytest.mark.skipif(
    os.getenv("GALPI_TEST_PG") != "1", reason="disposable test server only"
)
def test_new_postgres_home(tmp_path, monkeypatch):
    from galpi.pg_primary import initialize, check_work_store
    from galpi.models import Destinations
    from galpi.core.app import _private_store

    monkeypatch.delenv("GALPI_WORK_DB", raising=False)
    root = tmp_path / "new-work"
    ns = "galpi_init" + uuid4().hex
    with postgres() as pg:
        initialize(root, pg, ns)
        try:
            check_work_store(root)
            assert _private_store(root, Destinations.key, ".galpi") == root
            assert not (root / "chat.sqlite").exists()
            first = Store(root)
            assert first.objects == root
            with first.db() as db:
                assert db.namespace == ns
                check_skill_vector_cleanup(db)
                db.execute("INSERT INTO settings VALUES('test_write','survived')")
            with Store(root).db() as db:
                assert (
                    db.execute(
                        "SELECT value FROM settings WHERE name='test_write'"
                    ).fetchone()[0]
                    == "survived"
                )
            with pytest.raises(ValueError, match="new_separate_directory"):
                initialize(root, pg, ns)
        finally:
            pg.rollback()
            pg.execute(statement("DROP SCHEMA {} CASCADE", ns))


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="disposable server only")
def test_skill_index_upgrade_preserves_existing_sources():
    from psycopg.errors import RaiseException
    from galpi.pg_primary import SCHEMA_FILE, VERSION
    upgrade = SCHEMA_FILE.parents[1] / "scripts/galpi_skill_vectors_upgrade.sql"
    ns = "galpi_upgrade" + uuid4().hex
    with postgres() as pg:
        pg.execute(statement("CREATE SCHEMA {}", ns))
        try:
            pg.execute("SET search_path TO public")
            pg.commit()
            with pytest.raises(RaiseException, match="galpi_schema_required"):
                pg.execute(upgrade.read_text())
            pg.rollback()
            pg.execute(statement("SET search_path TO {},public,pg_temp", ns))
            pg.execute("CREATE TABLE _galpi_primary(version integer)")
            pg.execute("INSERT INTO _galpi_primary VALUES(%s)", (VERSION,))
            pg.execute("CREATE TABLE sources(id text PRIMARY KEY,approved bigint)")
            pg.execute("INSERT INTO sources VALUES('old',1)")
            pg.commit()
            with pytest.raises(RaiseException, match="galpi_personal_skills_required"):
                pg.execute(upgrade.read_text())
            pg.rollback()
            pg.execute("CREATE TABLE galpi_skill_assets(id text PRIMARY KEY)")
            pg.commit()
            pg.execute(upgrade.read_text())
            old = pg.execute("""INSERT INTO galpi_skill_vectors(kind,item,fingerprint,contract,vec)
                VALUES('source','old','hash','model',%s) RETURNING rowid,vec""", (b"existing",)).fetchone()
            pg.commit()
            pg.execute(upgrade.read_text())
            assert pg.execute("SELECT rowid,vec FROM galpi_skill_vectors").fetchone() == old
            pg.execute("DELETE FROM galpi_skill_vectors WHERE item='old'")
            check_skill_vector_cleanup(pg)
            assert pg.execute("SELECT approved FROM sources WHERE id='old'").fetchone() == (1,)
        finally:
            pg.rollback()
            pg.execute(statement("DROP SCHEMA IF EXISTS {} CASCADE", ns))


def test_installation_matches_import_schema():
    from galpi.pg_primary import installation_sql, SCHEMA_FILE
    schema = SCHEMA_FILE.read_text()
    assert schema == installation_sql()
    upgrade = SCHEMA_FILE.parents[1] / "scripts/galpi_skill_vectors_upgrade.sql"
    definitions = upgrade.read_text().split("END $scope$;")[1].split("COMMIT;")[0]
    definitions = definitions.replace("CREATE OR REPLACE ", "CREATE ").replace(
        "CREATE TABLE IF NOT EXISTS ", "CREATE TABLE "
    )
    assert definitions.count("CREATE TRIGGER ") == 2
    for ddl in definitions.split("\nCREATE ")[1:]:
        assert "CREATE " + ddl.strip() in schema


def test_unavailable_storage_web_response(browsers, monkeypatch):
    from galpi.backend.postgres import StorageUnavailable
    from tests.galpi.test_accounts import register, SESSION, SOLAR

    client = browsers()
    register(client)

    def unavailable(*args, **kwargs):
        raise StorageUnavailable("test")

    with monkeypatch.context() as patcher:
        patcher.setattr(client.web, "who", unavailable)
        assert client.get(SOLAR+"/files").status_code == 503
    with monkeypatch.context() as patcher:
        patcher.setattr(client.web.work.state.store, "db", unavailable)
        response = client.get(SOLAR+"/files")
        assert response.status_code == 503
        assert response.json() == {"detail":"storage_unavailable"}
    assert client.get(SESSION).is_success
