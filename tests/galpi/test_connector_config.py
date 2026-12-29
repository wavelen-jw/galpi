"""Configuration-only registrations, isolated member database, no outbound traffic."""
import json
import os

import httpx
import pytest

from galpi.connector_config import Configuration
from galpi.connector_network import NetworkPolicy
from galpi.connectors import Registry
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import FIRST, NEXT, PAGE, get_api, operator, post, save
from tests.galpi.test_connector_use import setup, user
from tests.galpi.test_website import _thread, site

URL = "https://directory.internal:8443/docs"
ROUTE = dict(endpoint=URL, ip="10.30.0.8")
ENTRY = get_api(key="library", endpoint=URL, auth="bearer", secret_file="private.token",
                search_param="q", read_param="key")


@pytest.fixture()
def settings(tmp_path, monkeypatch):
    path = tmp_path/"connectors.json"
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(path))

    def write(*entries, routes=None, public=False):
        path.write_text(json.dumps(dict(allow_public=public, routes=routes if routes is not None else [ROUTE],
                                        connectors=list(entries))))
        path.chmod(0o600)

    token = tmp_path/"private.token"
    token.write_text(FIRST+"\n")
    token.chmod(0o600)
    write()
    return write


@pytest.fixture()
def remote(monkeypatch):
    calls = []

    def handle(req):
        calls.append(req)
        if req.url.params.get("q") == "fail":
            return httpx.Response(503)
        return httpx.Response(200, json=[dict(title="자료", key="a", body="조회한 내용")])

    def build(self, address):
        assert address == URL
        return httpx.MockTransport(handle)
    monkeypatch.setattr(NetworkPolicy, "transport", build)
    return calls


def restart(c):
    c.web.connectors = Registry(c.web)


def test_file_managed_secret_review_and_stable_pins(operator, settings, remote, browsers, tmp_path):
    c, other = operator, browsers()
    register(other, SECOND)
    config = dict(ENTRY, audience="selected", users=[other.headers["X-Galpi-Workspace"]])
    settings(config)
    restart(c)
    page = c.get(PAGE).text
    assert URL in page and not any(s in page for s in (FIRST, "private.token", ROUTE["ip"], "api.worldbank.org"))
    state = post(c,"list")
    assert not state["allow_public"] and state["routes"] == [URL]
    assert set(state["presets"]) == {"get","mcp","json","openapi"}
    item, = state["items"]
    assert item["managed"] and item["internal"] and not item["enabled"] and not remote
    assert not user(other,"list")["items"]
    post(c,"enable",item,status=400)
    post(c,"delete",item,status=403)
    post(c,"save",config=dict(item, name="교체"),status=403)
    post(c,"test",item,query="시험")
    active, = post(c,"enable",item)["items"]
    restart(c)
    assert post(c,"list")["items"] == [active]
    assert not user(c,"list")["items"] and not user(other,"list",model="solar")["items"]
    public, = user(other,"list")["items"]
    assert public["host"] == "directory.internal" and "endpoint" not in public
    token = user(other,"search",public,query="검색")["records"][0]["token"]
    assert len(remote) == 2 and all(r.headers["authorization"]=="Bearer "+FIRST for r in remote)
    with c.web.db() as db:
        raw = db.execute("SELECT config FROM galpi_connectors WHERE id=?", (active["id"],)).fetchone()[0]
        assert all(s not in raw for s in (FIRST, "private.token", ROUTE["ip"]))
    secret = tmp_path/"private.token"
    changed = secret.stat().st_mtime_ns+1_000_000_000
    secret.write_text(NEXT)
    os.utime(secret,ns=(changed,changed))
    restart(c)
    new, = post(c,"list")["items"]
    assert new["id"] == active["id"] and new["revision"] > active["revision"] and not new["tested"]
    assert not user(other,"list")["items"]
    user(other,"read",public,token=token,status=409)
    post(c,"test",new,query="교체")
    assert remote[-1].headers["authorization"] == "Bearer "+NEXT


def test_startup_probe_only_once_and_tombstone_revokes_selections(operator, settings, remote):
    c = operator
    auto = dict(ENTRY, auto_enable=True, test_query="공개 시험")
    settings(auto)
    restart(c)
    item, = post(c,"list")["items"]
    assert item["enabled"] and item["tested"] and remote[0].url.params["q"] == "공개 시험"
    paused, = post(c, "pause",item)["items"]
    restart(c)
    assert not user(c,"list")["items"] and len(remote) == 1
    active, = post(c,"enable",paused)["items"]
    token = user(c,"search",active,query="가")["records"][0]["token"]
    settings()
    restart(c)
    assert not post(c,"list")["items"] and not user(c,"list")["items"]
    settings(auto)
    restart(c)
    current, = user(c,"list")["items"]
    assert current["id"] == item["id"] and current["revision"] > active["revision"]
    assert c.post(_thread(c)+"/send",json=dict(text="조회", approve=True, auto_tools=True,
                                              model="luna",connector=token)).status_code == 409
    settings(dict(auto,test_query="fail"))
    restart(c)
    failed, = post(c,"list")["items"]
    assert not failed["tested"] and not failed["enabled"] and "503" in failed["error"]
    assert not user(c,"list")["items"] and len(remote)==4


def test_policy_blocks_old_public_and_requires_reapproval_on_destination_change(operator, settings, remote):
    c = operator
    settings(public=True, routes=[])
    restart(c)
    old,_ = setup(c)
    settings()
    restart(c)
    blocked, = post(c,"list")["items"]
    assert blocked["id"] == old["id"] and blocked["blocked"] and not blocked["enabled"]
    assert not user(c,"list")["items"]
    post(c,"test",blocked,status=403)
    post(c,"enable",blocked,status=403)
    for address in (URL+"/extra",get_api()["endpoint"],"https://10.30.0.9/docs"):
        save(c,get_api(endpoint=address),status=400)
    api = save(c,get_api(endpoint=URL,auth="bearer"),FIRST)
    assert api["internal"] and not api["managed"]
    post(c,"test",api,query="시험")
    post(c,"enable",api)
    settings(routes=[dict(ROUTE,ip="10.30.0.9")])
    restart(c)
    assert not user(c,"list")["items"]
    changed = next(r for r in post(c,"list")["items"] if r["id"]==api["id"])
    assert changed["blocked"] and not changed["tested"]
    post(c,"test",changed,status=403)
    save(c,changed,status=400)
    assert not save(c,changed,NEXT)["blocked"]
    assert len(remote) == 1


def test_invalid_settings_are_atomic_and_never_echo_credentials(operator, settings, remote, tmp_path):
    c = operator
    start = dict(ENTRY, auto_enable=True, test_query="시험")
    for invalid in (dict(ENTRY,secret=FIRST), dict(ENTRY,auth="none"),dict(ENTRY,models=["missing"]),
                    dict(ENTRY,auto_enable=True),dict(ENTRY,endpoint="https://other.internal/"),
                    dict(ENTRY,secret_file="absent"),dict(ENTRY,search_tool=[]),dict(ENTRY,kind="unknown")):
        settings(start,dict(invalid,key="second"))
        with pytest.raises(ValueError, match=r"^invalid_GALPI_CONNECTORS_FILE:connectors\[1\]$"):
            restart(c)
    settings(start,start)
    with pytest.raises(ValueError):
        restart(c)
    settings(start)
    (tmp_path/"private.token").chmod(0o644)
    with pytest.raises(ValueError):
        restart(c)
    assert not post(c,"list")["items"] and not remote


def test_invalid_policy_does_not_fall_back_to_public(tmp_path,monkeypatch):
    filename = tmp_path/"service.json"
    monkeypatch.setenv("GALPI_CONNECTORS_FILE",str(filename))
    for bad in (None,'{"allow_public":false,"allow_public":true}', '{"allow_public":"false"}',
                '{"allow_public":false,"allow_any_host":true}', '{"allow_public":true,"routes":{}}'):
        if bad:
            filename.write_text(bad)
            filename.chmod(0o600)
        with pytest.raises(ValueError,match="^invalid_GALPI_CONNECTORS_FILE"):
            Configuration()
    filename.write_text('{}')
    assert not Configuration().network.allow_public
    filename.write_text('{"allow_public":true}')
    filename.chmod(0o666)
    with pytest.raises(ValueError):
        Configuration()


def test_documented_settings_register_without_network(operator, monkeypatch, tmp_path, remote):
    from pathlib import Path
    import certifi
    from shutil import copyfile
    example = Path(__file__).resolve().parents[2]/"docs"/"connectors.closed.example.json"
    config = tmp_path/"offline.json"
    copyfile(example,config)
    config.chmod(0o600)
    copyfile(certifi.where(),tmp_path/"institution-ca.pem").chmod(0o644)
    folder = tmp_path/"secrets"
    folder.mkdir()
    for name in ("docs.token","records.key"):
        (folder/name).write_text(FIRST)
        (folder/name).chmod(0o600)
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(config))
    restart(operator)
    rows = post(operator,"list")["items"]
    assert {r["kind"] for r in rows} == {"get","mcp"}
    assert all(r["internal"] and r["managed"] and not r["enabled"] for r in rows)
    assert not remote


def test_existing_file_bindings_use_the_same_closed_policy(operator,settings,monkeypatch,tmp_path):
    from galpi import live
    from galpi.skills import Scope

    c = operator
    uid = c.headers["X-Galpi-Workspace"]
    legacy = tmp_path/"live.json"
    source = dict(account=uid,name="desk",description="조회 자료",models=["luna"],endpoint=URL)
    legacy.write_text(json.dumps([source]))
    monkeypatch.setenv("GALPI_LIVE_SOURCES_FILE",str(legacy))
    settings()
    model = c.web.models
    entry, = live.configured(model)
    sent = []

    def send(req):
        sent.append((req.url.host, req.headers["host"]))
        return httpx.Response(200,json=dict(records=[]))

    owner, workspace, destinations = entry._scope
    monkeypatch.setattr(httpx,"HTTPTransport",lambda **kwargs:httpx.MockTransport(send))
    assert entry.search(Scope(owner,workspace,next(iter(destinations)),0,False,False),"확인") == []
    assert sent == [(ROUTE["ip"],"directory.internal:8443")]
    settings(routes=[dict(ROUTE,ip="10.30.0.9")])
    assert live.configured(model)[0].connection_id != entry.connection_id
    legacy.write_text(json.dumps([dict(source,endpoint="https://example.org")]))
    with pytest.raises(ValueError,match="invalid_live_source_configuration"):
        live.configured(model)


def test_snapshot_needs_local_file_and_new_connection_test(operator, settings, remote, tmp_path, monkeypatch):
    from tests.galpi.test_pg_backup import restored_store
    c = operator
    settings(dict(ENTRY,auto_enable=True,test_query="이관 확인"))
    restart(c)
    original, = user(c,"list")["items"]
    with restored_store(c.web.work.state.store.root,tmp_path,monkeypatch) as store:
        with store.db() as db:
            row = db.execute("SELECT config FROM galpi_connectors WHERE id=?", (original["id"],)).fetchone()[0]
            assert FIRST not in row and "private.token" not in row
            saved = json.loads(row)
            assert saved["id"] == original["id"] and saved["revision"] > original["revision"]
            assert not saved["enabled"] and not saved["tested"] and saved["_managed"] == ""


def test_file_managed_personal_login_uses_separate_test_key(operator, settings, remote):
    settings(dict(ENTRY, personal=True, auto_enable=True, test_query="시험"))
    restart(operator)
    source, = user(operator, "list")["items"]
    assert source["personal"] and not source["credentialExpires"]
    user(operator, "search", source, query="검색", status=403)
    assert [r.headers["authorization"] for r in remote] == ["Bearer "+FIRST]
    user(operator, "credential", source, secret=NEXT)
    user(operator, "search", source, query="검색")
    assert remote[-1].headers["authorization"] == "Bearer "+NEXT
    with operator.web.db() as db:
        assert NEXT not in str(db.execute("SELECT * FROM galpi_connector_logins").fetchall())
