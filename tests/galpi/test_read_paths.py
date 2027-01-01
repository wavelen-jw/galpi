"""Identity, transaction and HTTP invariants on the short read paths."""

import json
import os

import pytest

from galpi import shared
from galpi.web_assets import entry_hints, precompress
from galpi.website import _versioned_assets
from tests.galpi.test_accounts import EMAIL, browsers, register
from tests.galpi.test_website import LUNA, SOLAR, site
from tests.galpi.test_workspace_io import store


def test_file_lookup_rechecks_each_owner_and_current_row(store):
    owner = shared.Member("@account-a", "solar", {})
    other = shared.Member("@account-b", "luna", {})
    with store.db() as db:
        db.execute("INSERT INTO sources(id,owner,name,hash) VALUES(?,?,?,?)",
                   ("D1", owner, "한글'자료.txt", "first"))
    sql = 'SELECT hash, name AS "파일명" FROM sources WHERE id=? AND owner=?'
    for _ in range(8):
        with store.file_db() as db:
            row = db.execute(sql, ("D1", owner)).fetchone()
            assert row[0] == "first" and row["파일명"] == "한글'자료.txt"
            assert not db.execute(sql, ("D1", other)).fetchone()
    with store.db() as db:
        db.execute("UPDATE sources SET owner=?,hash='second' WHERE id='D1'", (other,))
    with store.file_db() as db:
        assert not db.execute(sql, ("D1", owner)).fetchone()
        assert db.execute(sql, ("D1", other)).fetchone()["hash"] == "second"


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="disposable PG only")
def test_file_lease_finishes_transaction_and_drops_temporary_scope(store):
    with store.db() as db:
        db.execute("INSERT INTO sources(id,owner) VALUES('D1','member')")
    sql = "SELECT id FROM sources WHERE owner=?"
    with store.file_db() as db:
        db.execute("BEGIN")
        for _ in range(8):
            assert db.execute(sql, ("member",)).fetchone()["id"] == "D1"
    with store.file_db() as db:
        assert not db.in_transaction
        db.scope("CREATE TEMP VIEW sources AS SELECT * FROM main.sources WHERE false",
                 (), (), ())
        assert not db.execute(sql, ("member",)).fetchone()
    with store.file_db() as db:
        assert db.execute(sql, ("member",)).fetchone()[0] == "D1"


def _thread_view(store, files, linked=(), blocked=(), spaces=("",)):
    from types import SimpleNamespace
    from galpi.web_access import ThreadView

    view = ThreadView.__new__(ThreadView)
    view.store = store
    view.common = view.shared = False
    view.thread_only = view.workspace_links = True
    view.files, view.blocked, view.search_spaces = files, blocked, spaces
    view.references = SimpleNamespace(documents=False, linked=linked)
    return view


def test_clean_thread_lease_reuses_socket_without_file_grants_or_temporary_view(store):
    with store.db() as db:
        socket = db.pg
        normal = db.pg.execute("SHOW search_path").fetchone()
        for sid, owner, grant in (("D1", "a", None), ("D2", "a", 1), ("D3", "a", 1), ("D4", "b", 1)):
            db.execute("INSERT INTO sources(id,owner,approved) VALUES(?,?,?)", (sid, owner, grant))
        db.execute("INSERT INTO galpi_work_files VALUES('D4','other')")
    sql = "SELECT id,approved FROM sources WHERE owner=? ORDER BY id"
    for i in range(10):  # warm prepared file queries across different workspaces
        with _thread_view(store, ["D1"], ["D2", "D3"], ["D3"]).db() as db:
            assert db.pg is socket
            assert list(db.execute(sql, ("a",))) == [("D1", 1), ("D2", 1)]
            assert not db.execute(sql, ("b",)).fetchone()
            if i == 0:
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT INTO settings VALUES('saved','1')")
        with store.file_db() as db:
            assert db.pg is socket and not db.in_transaction
            assert db.pg.execute("SHOW search_path").fetchone() == normal
            assert db.pg.execute("SELECT to_regclass('pg_temp.sources')").fetchone() == (None,)
            for k in ("in_thread", "in_recall", "previous_private", "in_space"):
                assert not db.pg.execute("SELECT current_setting(%s,true)", ("galpi."+k,)).fetchone()[0]
            assert list(db.execute(sql, ("a",))) == [("D1", None), ("D2", 1), ("D3", 1)]
            assert db.execute("SELECT value FROM settings WHERE name='saved'").fetchone()[0] == "1"
        with _thread_view(store, ["D4"], spaces=["other"]).db() as db:
            assert db.pg is socket
            assert not db.execute(sql, ("a",)).fetchone()
            assert list(db.execute(sql, ("b",))) == [("D4", 1)]


def test_template_in_recall_requires_explicit_attachment_on_reused_lease(store):
    with store.db() as db:
        socket = db.pg
        db.execute("INSERT INTO sources(id,owner,approved) VALUES('D1','a',1)")
        db.execute("INSERT INTO galpi_templates(handle,source,method,workspace) VALUES('h','D1','m','')")
    for attached in (False, True, False):
        with _thread_view(store, ["D1"] if attached else [], ["D1"]).db() as db:
            assert db.pg is socket
            assert bool(db.execute("SELECT id FROM sources WHERE owner='a'").fetchone()) == attached


def test_unclean_thread_lease_is_discarded_even_after_successful_commit(store, monkeypatch):
    import psycopg

    view = _thread_view(store, ["D1"])
    with pytest.raises(LookupError), view.db() as db:
        aborted = db.pg
        db.execute("INSERT INTO settings VALUES('rollback','1')")
        raise LookupError
    assert aborted.closed
    with monkeypatch.context() as patch:
        with view.db() as db:
            broken = db.pg
            db.execute("INSERT INTO settings VALUES('saved','1')")
            execute = broken.execute

            def fail_cleanup(statement, *args, **kwargs):
                if "DISCARD TEMP" in str(statement):
                    raise psycopg.OperationalError("connection lost after commit")
                return execute(statement, *args, **kwargs)

            patch.setattr(broken, "execute", fail_cleanup)
    assert broken.closed
    with store.db() as db:
        assert db.pg is not broken
        assert db.execute("SELECT value FROM settings WHERE name='saved'").fetchone()[0] == "1"
        assert not db.execute("SELECT 1 FROM settings WHERE name='rollback'").fetchone()


def test_static_gzip_keeps_cache_and_range_boundaries(site, tmp_path):
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir()
    data = "업무공간".encode() * 500
    names = ["app-12345678.js", "theme-12345678.css", "icon-12345678.svg"]
    for name in [*names, "previous-87654321.js"]:
        (assets/name).write_bytes(data)
    outside = tmp_path / "outside"
    outside.write_bytes(data)
    (assets/"link-12345678.js").symlink_to(outside)
    (dist/"galpi-current-assets.json").write_text(json.dumps(
        ["assets/"+name for name in names + ["link-12345678.js", "missing-12345678.js"]]))
    web = site.web
    web.versioned_assets = _versioned_assets(dist)
    assert not precompress(web.static, web.versioned_assets, budget=len(data)-1)
    web.packed_assets = precompress(web.static, web.versioned_assets)
    assert set(web.packed_assets) == {"/work/assets/"+name for name in names}
    for path in web.packed_assets:
        compressed = site.get(path, headers={"Accept-Encoding": "br, GZIP; q=0.8"})
        h = compressed.headers
        assert compressed.content == data and int(h["content-length"]) < len(data)
        assert h["vary"] == "Accept-Encoding" and h["content-encoding"] == "gzip"
        assert "immutable" in h["cache-control"] and h["cdn-cache-control"] == "no-store"
        assert "content-security-policy" in h
        head = site.head(path, headers={"Accept-Encoding": "gzip"})
        assert not head.content and head.headers["content-length"] == h["content-length"]
        assert site.get(path, headers={"If-None-Match": h["etag"]}).status_code == 304
        assert site.get(path, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert site.post(path).status_code == 405
        for encoding in ("identity", "br", "gzip;q=0", "notgzip", "gzip;q=bad"):
            plain = site.get(path, headers={"Accept-Encoding": encoding})
            assert plain.content == data and "content-encoding" not in plain.headers
            assert plain.headers["vary"] == "Accept-Encoding" and plain.headers["etag"] != h["etag"]
        partial = site.get(path, headers={"Range": "bytes=0-5"})
        assert partial.status_code == 206 and partial.content == data[:6]
    for path in ("/", "/work/session", "/work/assets/previous-87654321.js"):
        h = site.get(path).headers
        assert "content-encoding" not in h and "no-store" in h["cache-control"]


def test_entry_hints_only_use_current_public_entrypoints(site, tmp_path):
    dist = tmp_path / "dist"
    assets = {"/work/assets/index-12345678.js", "/work/assets/index-12345678.css",
              "/work/assets/index-98765432.js"}
    (dist/"index.html").write_text("""
        <script type="module" crossorigin src="https://example.org/work/assets/index-12345678.js"></script>
        <script type="module" crossorigin src="/work/assets/index-previous.js"></script>
        <script type="module" async crossorigin src="/work/assets/index-98765432.js"></script>
        <script type="module" crossorigin src="/work/assets/index-12345678.js"></script>
        <link rel="stylesheet" crossorigin href="/work/assets/index-12345678.css">
        <link rel="icon" href="/work/session">
    """)
    assert entry_hints(site.web.static, assets) == (
        "</work/assets/index-12345678.js>; rel=modulepreload; crossorigin",
        "</work/assets/index-12345678.css>; rel=preload; as=style; crossorigin",
    )
    assert entry_hints(site.web.static, {}) == ()
    (dist/"index.html").write_text('<link rel="stylesheet" href="/work/assets/index-12345678.css">')
    assert entry_hints(site.web.static, assets) == ()
    (dist/"index.html").write_bytes(b"x" * 16385)
    assert entry_hints(site.web.static, assets) == ()


def test_first_load_hints_session_and_rechecks_model_grants(browsers, monkeypatch):
    c = browsers()
    assert "link" not in c.get("/").headers
    register(c)
    home = c.get("/")
    assert home.headers["link"] == "</work/session?startup=1>; rel=preload; as=fetch; crossorigin"
    assert "no-store" in home.headers["cache-control"]
    assert "link" not in c.get("/model-assessment/reference/").headers
    uid = c.headers["x-galpi-workspace"]
    original = c.web.models.open_grants
    checked = []

    def track(email, selection):
        checked.append((email, selection))
        return original(email, selection)

    monkeypatch.setattr(c.web.models, "open_grants", track)
    assert c.get(SOLAR+"/chats").is_success
    assert checked == [(EMAIL, None)]
    with c.web.db() as db:
        db.execute("INSERT INTO settings VALUES(?,?)", ("work.models."+uid, "luna"))
    assert c.get(SOLAR+"/chats").status_code == 401
    assert c.get(LUNA+"/chats").is_success
    assert checked[1:] == [(EMAIL, "luna"), (EMAIL, "luna")]
    assert c.delete("/work/session").status_code == 204
    assert "link" not in c.get("/").headers
    assert c.get(LUNA+"/chats").status_code == 401


def test_session_reads_grants_once_and_honors_empty_override(browsers, monkeypatch):
    c = browsers()
    register(c)
    uid = c.headers["x-galpi-workspace"]
    checked = []
    original = c.web.models.for_workspace

    def track(db, user):
        checked.append(user)
        return original(db, user)

    monkeypatch.setattr(c.web.models, "for_workspace", track)
    for models in ("solar", "", "luna"):
        with c.web.db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("work.models."+uid, models))
        session = c.get("/work/session").json()
        assert session["workspace"] == uid
        assert session["models"] == ([models] if models else [])
        assert [m["id"] for m in session["modelCatalog"]] == session["models"]
        assert checked == [uid]
        checked.clear()
    assert c.delete("/work/session").status_code == 204
    assert c.get("/work/session").json()["workspace"] is None
    assert checked == []


def test_startup_is_private_and_matches_the_authorized_model(browsers):
    c = browsers()
    path = "/work/session?startup=1"
    assert "startup" not in c.get(path).json()
    register(c)
    uid = c.headers["x-galpi-workspace"]
    assert "startup" not in c.get("/work/session").json()
    assert c.get(path, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    for model in ("luna,solar", "luna", "solar", ""):
        with c.web.db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("work.models."+uid, model))
        response = c.get(path)
        assert "no-store" in response.headers["cache-control"]
        info = response.json()
        if model:
            startup = info["startup"]
            assert set(startup["models"]) == set(model.split(","))
            for key, options in startup["models"].items():
                assert startup["profile"] | options == c.get(f"/work/{key}/api/me").json()
        else:
            assert "startup" not in info
    assert c.delete("/work/session").status_code == 204
    assert "startup" not in c.get(path).json()


def test_rapid_download_retains_headers_and_streaming(tmp_path):
    from hashlib import sha256
    from starlette.requests import Request
    from starlette.responses import FileResponse
    from galpi.backend.download import attachment_response

    file = tmp_path / "blob"
    name = "검토 자료(1).hwpx"
    scope = dict(type="http", method="GET", headers=[])
    for size in (0, 1, FileResponse.chunk_size, FileResponse.chunk_size + 1):
        file.write_bytes(b"x" * size)
        response = attachment_response(Request(scope), file, name, sha256(file.read_bytes()).hexdigest())
        standard = FileResponse(file, filename=name, media_type="application/octet-stream",
                                stat_result=file.stat())
        standard.headers["X-Galpi-SHA256"] = sha256(file.read_bytes()).hexdigest()
        assert dict(response.headers) == dict(standard.headers)
        if size <= FileResponse.chunk_size:
            assert not isinstance(response, FileResponse)
            assert response.body == file.read_bytes()
        else:
            assert isinstance(response, FileResponse)
            response.stream.close()
    file.write_bytes(b"short")
    for overrides in (dict(method="HEAD"), dict(headers=[(b"range", b"bytes=1-2")]),
                      dict(extensions={"http.response.pathsend": {}})):
        response = attachment_response(Request(scope | overrides), file, name, sha256(b"short").hexdigest())
        assert isinstance(response, FileResponse)
        response.stream.close()


def test_inline_download_returns_only_the_bytes_it_hashed(tmp_path, monkeypatch):
    from hashlib import sha256
    from starlette.requests import Request
    from galpi.backend import objects
    from galpi.backend.download import attachment_response

    file = tmp_path / "original"
    file.write_bytes(b"verified")
    expected = sha256(b"verified").hexdigest()
    request = Request(dict(type="http", method="GET", headers=[]))

    def change_after_digest(data):
        checked = sha256(data)
        file.write_bytes(b"tampered")
        return checked

    with monkeypatch.context() as patch:
        patch.setattr(objects, "sha256", change_after_digest)
        response = attachment_response(request, file, "a.bin", expected)
        assert file.read_bytes() == b"tampered" and response.body == b"verified"
        assert response.headers["X-Galpi-SHA256"] == expected
    assert attachment_response(request, file, "a.bin", expected).status_code == 503


def test_download_rechecks_library_session_and_ranges(browsers):
    a, b = browsers(), browsers()
    register(a)
    register(b, email="second@example.org")
    path = LUNA + "/files"
    sid = a.post(path, headers={"x-filename": "test.txt"}, content=b"abcdef").json()["id"]
    url = path + "/" + sid + "/download"
    response = a.get(url)
    assert response.status_code == 200 and response.content == b"abcdef"
    assert "no-store" in response.headers["cache-control"]
    part = a.get(url, headers={"Range": "bytes=1-3", "If-Range": response.headers["etag"]})
    assert part.status_code == 206 and part.content == b"bcd"
    assert a.get(url, headers={"Range": "bytes=7-8"}).status_code == 416
    assert b.get(url).status_code == 404
    assert b.get(url, headers={"x-galpi-workspace": a.headers["x-galpi-workspace"]}).status_code == 401
    assert a.delete("/work/session").status_code == 204
    assert a.get(url).status_code == 401


def test_startup_skips_invalid_bindings_and_requires_verification(browsers, monkeypatch):
    from starlette.exceptions import HTTPException
    from tests.galpi.test_email_login import enable

    c = browsers()
    register(c)
    path = "/work/session?startup=1"
    state = c.web.work.state
    original = state.model_profile

    def only_solar(owner):
        if owner.model != "solar":
            raise HTTPException(409, "model_binding_changed")
        return original(owner)

    monkeypatch.setattr(state, "model_profile", only_solar)
    assert list(c.get(path).json()["startup"]["models"]) == ["solar"]
    enable(c)
    assert "startup" not in c.get(path).json()
