"""Account-owned work is independent of frame grants and plugin-readable storage."""
from galpi import plugins
from galpi.plugin_service import parse_apps
from tests.galpi.test_accounts import SECOND, SESSION, assert_not_stored, browsers, login, register
from tests.galpi.test_plugin_authenticated import form, service, start
from tests.galpi.test_plugin_bridge import bridge, command
from tests.galpi.test_plugin_personal import personal
from tests.galpi.test_plugin_service import APP_CONFIG, PERSON, TOKEN
from tests.galpi.test_plugin_store import upgrade_plugins
from tests.galpi.test_plugin_versions import publish
from tests.galpi.test_plugins import FRAME, URL, upload
from tests.galpi.test_tool_market import find
from tests.galpi.test_website import site


DRAFT = dict(fields={"text:id:item": "작성 중인 항목", "checkbox:id:selected": True},
             state={"v": 1, "rows": [{"amount": 1500}]}, excerpt="선택한 문안", updated=1700000000000)


def work(client, method="list", *, status=200, **args):
    response = client.post(URL, json=dict(action="work", method=method, **args))
    assert response.status_code in ((status,) if isinstance(status, int) else status), response.status_code
    if response.is_success:
        assert "no-store" in response.headers["cache-control"]
        return response.json()


def ref(record):
    return {k: record[k] for k in ("key", "revision")}


def save(client, run, draft=DRAFT, revision=""):
    return work(client, "save", run=run, draft=draft, revision=revision)["item"]


def verify(client, record, expected=DRAFT, **extra):
    data = work(client, "read", **ref(record), **extra)
    assert data["item"]["key"] == record["key"]
    assert data["draft"] == dict(expected, updated=record["updated"])


def test_relogin_and_upgrade_preserve_work_without_granting_plugin_storage(browsers, tmp_path, monkeypatch):
    user = browsers()
    password = register(user)
    item = upload(user, "create").json()
    first = command(user, item, "run").json()["run"]
    record = save(user, first)
    assert record["version"] == 1 and record["id"] == item["id"] and record["connected"]
    assert bridge(user, first, "storage.get", action="storage", key=record["key"]).status_code == 403
    assert user.delete(SESSION).is_success
    assert not user.post(URL, json=dict(action="work", method="list")).is_success
    with user.web.db() as db:
        # Reproduce the actual unnamed-work schema. The old unique constraint
        # must be removed without replacing any record or revision.
        db.pg.execute("""ALTER TABLE galpi_plugin_work DROP COLUMN title,
            ADD UNIQUE(account,plugin,work_key,version,scope)""")
        for _ in range(2):
            result = upgrade_plugins(db.pg, db.namespace, tmp_path)
            assert result.returncode == 0, result.stderr

    fresh = browsers()
    login(fresh, password)
    work(fresh, run=first, status=(403, 410))
    catalog = fresh.post(URL, json=dict(action="list")).json()["items"][0]
    market = find(fresh, item["id"])
    assert catalog["workUpdated"] == market["workUpdated"] == record["updated"]
    ticket = command(fresh, item, "run").json()
    listing = work(fresh, run=ticket["run"])
    assert listing["items"] == [record]
    assert record["title"] == "기존 작업"
    named = work(fresh, "save", run=ticket["run"], draft=DRAFT, revision="", title="2027년 예산")["item"]
    assert named["key"] != record["key"]
    with fresh.web.db() as db:
        assert upgrade_plugins(db.pg, db.namespace, tmp_path).returncode == 0
    verify(fresh, named, run=ticket["run"])
    frame = fresh.get(ticket["src"], headers=FRAME)
    assert frame.is_success
    for source in (listing, catalog, market, ticket, frame.text):
        assert "작성 중인 항목" not in str(source) and "선택한 문안" not in str(source)
    verify(fresh, record, run=ticket["run"])
    expired = plugins.monotonic() + plugins.LIFETIME + 1
    monkeypatch.setattr(plugins, "monotonic", lambda: expired)
    work(fresh, "read", run=ticket["run"], **ref(record), status=410)
    work(fresh, "save", run=ticket["run"], revision=record["revision"], draft=DRAFT, status=410)
    verify(fresh, record, run=command(fresh, item, "run").json()["run"])


def test_named_work_independent_selection_rename_and_deletion(browsers):
    user, other, outsider = browsers(), browsers(), browsers()
    login(other, register(user))
    register(outsider, SECOND)
    item = upload(user, "create").json()
    one, two = [command(client, item, "run").json()["run"] for client in (user, other)]
    other_plugin = command(user, upload(user, "create").json(), "run").json()["run"]
    old = work(user, "save", run=one, revision="", title=" 2026년  예산 ", draft=DRAFT)["item"]
    assert old["title"] == "2026년 예산"
    new = work(user, "save", run=one, revision="", title="2027년 예산", draft=DRAFT)["item"]
    assert new["key"] != old["key"]
    assert {r["title"] for r in work(user, run=one)["items"]} == {"2026년 예산", "2027년 예산"}
    for invalid in (None, True, " ", "가"*81, "예산\n항목"):
        work(user, "save", run=one, revision="", title=invalid, draft=DRAFT, status=400)
        work(user, "rename", **ref(old), title=invalid, status=400)
    work(user, "save", run=one, revision="", title="2026년 예산", draft=DRAFT, status=409)
    work(user, "rename", **ref(new), title="2026년 예산", status=409)
    work(outsider, "rename", **ref(new), title="비공개", status=404)
    work(user, "save", run=other_plugin, **ref(new), draft=DRAFT, status=409)
    work(user, "save", run=one, revision=old["revision"], key=new["key"], draft=DRAFT, status=409)
    work(user, "save", run=one, revision="bad\0revision", key=new["key"], draft=DRAFT, status=409)
    work(user, "save", run=one, **ref(new), draft=DRAFT, title="별도 작업", status=400)
    work(user, "save", run=one, key=old["key"], revision="", draft=DRAFT, status=400)
    work(user, "save", run=one, revision=new["revision"], draft=DRAFT, status=409)
    changed = dict(DRAFT, fields={"text:id:item":"연간 집행액"}, state=dict(v=1, rows=[dict(amount=7000)]))
    current = work(other, "save", run=two, draft=changed, **ref(new))["item"]
    assert current["key"] == new["key"] and current["title"] == new["title"]
    assert current["revision"] != new["revision"]
    work(user, "rename", **ref(new), title="지난해", status=409)
    renamed = work(user, "rename", **ref(current), title="2027년 예산안")["item"]
    assert renamed["key"] == current["key"] and renamed["revision"] != current["revision"]
    assert renamed["title"] == "2027년 예산안" and renamed["connected"]
    work(other, "save", run=two, draft=DRAFT, **ref(current), status=409)
    work(other, "delete", **ref(current), confirm=True, status=409)
    verify(user, old)
    verify(other, renamed, changed, run=two)
    assert work(user, "delete", **ref(old), confirm=True)
    replacement = work(user, "save", run=one, revision="", title=old["title"], draft=changed)["item"]
    assert replacement["key"] != old["key"]
    work(other, "save", run=two, draft=DRAFT, **ref(old), status=409)
    verify(other, replacement, changed)
    verify(user, renamed, changed)


def test_stale_tab_cannot_overwrite_delete_or_recreate_saved_work(browsers):
    user, other = browsers(), browsers()
    login(other, register(user))
    item = upload(user, "create").json()
    one, two = [command(client, item, "run").json()["run"] for client in (user, other)]
    work(other, run=one, status=403)
    original = save(user, one)
    work(other, "save", run=two, draft=DRAFT, revision="", status=409)
    changed = dict(DRAFT, fields={"text:id:item": "새 값"})
    current = save(other, two, changed, original["revision"])
    assert current["key"] == original["key"] and current["revision"] != original["revision"]
    work(user, "save", run=one, draft=DRAFT, revision=original["revision"], status=409)
    work(user, "read", **ref(original), status=409)
    work(user, "delete", **ref(original), confirm=True, status=409)
    work(user, "delete", **ref(current), confirm=False, status=(400, 409))
    verify(user, current, changed)
    assert work(user, "delete", **ref(current), confirm=True) is True
    work(other, "save", run=two, draft=changed, revision=current["revision"], status=409)
    assert not work(other)["items"]


def test_update_then_revoke_reinstall_and_delete_preserve_only_the_members_work(browsers):
    owner, member = browsers(), browsers()
    register(owner)
    register(member, SECOND, name="수신자 을")
    initial = upload(owner, "create").json()
    people = owner.post(URL, json=dict(action="people", query="수신자 을")).json()["accounts"]

    def share(item):
        assert command(owner, item, "share", users=list(people), orgs=[]).is_success
        assert command(member, item, "add", permissions=item["permissions"]).is_success
        return command(member, item, "run").json()["run"]

    old = share(initial)
    v1 = save(member, old)
    assert not work(owner)["items"]
    work(owner, "read", **ref(v1), status=404)
    work(owner, "delete", **ref(v1), confirm=True, status=404)
    second = publish(owner, initial, confirm="true").json()
    target = dict(latest=2, target=2, permissions=second["permissions"])
    assert command(member, initial, "switch", **target).status_code == 409
    verify(member, v1, run=old)
    assert command(member, initial, "switch", **target, confirm=True).is_success
    work(member, "save", run=old, revision=v1["revision"], draft=DRAFT, status=(403, 409))
    current = command(member, second, "run").json()["run"]
    verify(member, v1, run=current)
    work(member, "save", run=current, **ref(v1), draft=DRAFT, status=409)
    v2 = save(member, current, dict(DRAFT, state={"v": 2}))
    assert v2["version"] == 2 and v1["key"] != v2["key"]
    assert bridge(member, current, "storage.get", action="storage", key=v1["key"]).json() is None
    assert not personal(member).json()["items"]
    assert bridge(member, current, "storage.set", action="storage", key=v1["key"], value=1500).is_success
    assert command(owner, second, "share", users=[], orgs=[]).is_success
    work(member, run=current, status=403)
    work(member, "save", run=current, draft=DRAFT, revision=v2["revision"], status=403)
    assert all(not option["connected"] for option in work(member)["items"])
    verify(member, v1)
    fresh = share(second)
    assert not find(member, second["id"]).get("workUpdated")
    assert bridge(member, fresh, "storage.get", action="storage", key=v1["key"]).json() is None
    records = work(member, run=fresh)["items"]
    assert {x["key"] for x in records} == {v1["key"], v2["key"]}
    assert not any(x["connected"] for x in records)
    work(member, "read", run=fresh, **ref(v1), status=(403, 409))
    verify(member, v1, run=fresh, confirm=True)
    work(member, "save", run=fresh, **ref(v2), draft=DRAFT, status=409)
    work(member, "save", run=fresh, draft=DRAFT, revision=v2["revision"], status=409)
    copied = save(member, fresh)
    assert copied["connected"] and copied["key"] not in (v1["key"], v2["key"])
    assert command(owner, second, "delete").is_success
    work(member, run=fresh, status=403)
    verify(member, v1)
    verify(member, copied)
    retained = work(member, "rename", **ref(v1), title="지난해 총액")["item"]
    assert retained["title"] == "지난해 총액" and not retained["connected"]
    verify(member, retained)
    assert work(member, "delete", **ref(copied), confirm=True)
    assert len(work(member)["items"]) == 2
    stored, = personal(member).json()["items"]
    values = personal(member, "read", id=stored["id"], dataset=stored["dataset"]).json()["entries"]
    assert [entry["value"] for entry in values] == [1500]


def test_durable_work_requires_the_same_upstream_login_and_routes(service):
    user, _, host, _ = service
    item = form(user, "create").json()
    saved = save(user, start(user, item)["run"])
    verify(user, saved, run=start(user, item)["run"])
    different = start(user, item, username="employee")["run"]
    assert not work(user, run=different)["items"]
    work(user, "read", run=different, **ref(saved), confirm=True, status=(403, 404))
    work(user, "save", run=different, **ref(saved), draft=DRAFT, status=409)
    other = save(user, different)
    assert other["key"] != saved["key"]
    host.apps.update(parse_apps([dict(APP_CONFIG, apis=APP_CONFIG["apis"][:1])], host.network))
    work(user, run=different, status=403)
    changed = start(user, item)["run"]
    assert not work(user, run=changed)["items"]
    work(user, "read", run=changed, **ref(saved), confirm=True, status=(403, 404))
    with user.web.db() as db:
        assert_not_stored(db, TOKEN, PERSON["password"])


def test_credential_fields_invalid_payloads_previews_and_other_plugins_are_rejected(browsers):
    user = browsers()
    register(user)
    preview = upload(user, "preview").json()["run"]
    work(user, "save", run=preview, draft=DRAFT, revision="", status=403)
    item = upload(user, "create").json()
    run = command(user, item, "run").json()["run"]
    work(user, "save", draft=DRAFT, revision="", status=(400, 403))
    work(user, "save", draft=DRAFT, run=run, status=400)
    for bad in (
        {"group":"foreign"}, {"run":run}, {"state":{"v":True}}, {"state":{"v":0}},
        {"state":{"v":1,"nested":[{"api_key":"not-for-storage"}]}},
        {"fields":{"password:id:user":"test"}}, {"fields":{"text:id:%70assword":"test"}},
        {"fields":{"text:id:bankAccountNumber":"test"}}, {"fields":{"text:id:email":"test"}},
        {"fields":{"text:id:%EC%97%B0%EB%9D%BD%EC%B2%98":"test"}},
        {"fields":{"text:id:item":{}}}, {"fields":{f"text:id:n{i}":"x" for i in range(129)}},
        {"excerpt":"가"*22000},
    ):
        work(user, "save", run=run, revision="", draft={**DRAFT, **bad}, status=(400, 413))
    assert not work(user)["items"]
    record = save(user, run)
    other = command(user, upload(user, "create").json(), "run").json()["run"]
    assert not work(user, run=other)["items"]
    work(user, "read", run=other, **ref(record), confirm=True, status=(403, 404))


def test_hitting_capacity_keeps_previous_versions_and_allows_replacement(browsers):
    user = browsers()
    register(user)
    item = upload(user, "create").json()
    large = dict(fields={}, excerpt="x"*60000, updated=1700000000000)
    for _ in range(8):
        previous = command(user, item, "run").json()["run"]
        saved = save(user, previous, large)
        item = publish(user, item, permissions="[]").json()
    run = command(user, item, "run").json()["run"]
    work(user, "save", run=run, revision="", draft=large, status=413)
    verify(user, saved, large, run=run)
    assert len(work(user)["items"]) == 8
    assert work(user, "delete", **ref(saved), confirm=True)
    current = save(user, run, large)
    replacement = save(user, run, large, current["revision"])
    verify(user, replacement, large, run=run)
