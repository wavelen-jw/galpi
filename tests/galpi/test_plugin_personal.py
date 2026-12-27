"""The member can recover saved records after the app and its grants are gone."""
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_plugin_bridge import bridge, command
from tests.galpi.test_plugins import URL, upload
from tests.galpi.test_website import site


def personal(client, method="list", **args):
    return client.post(URL, json=dict(action="personal", method=method, **args))


def test_owner_cannot_export_or_delete_a_former_recipients_records(browsers):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND, name="수신자 을")
    item = upload(a, "create", permissions=["storage"]).json()
    users = a.post(URL, json=dict(action="people", query="수신자 을")).json()["accounts"]
    assert len(users) == 1
    assert command(a, item, "share", users=list(users), orgs=[]).is_success
    assert command(b, item, "add", permissions=["storage"]).is_success
    run = command(b, item, "run").json()["run"]
    assert bridge(b,run,"storage.set",action="storage",key="draft",value={"text":"수신자 기록"}).is_success
    assert command(a, item, "share", users=[], orgs=[]).is_success
    assert bridge(b,run,"storage.get",action="storage",key="draft").status_code == 403
    assert command(a, item, "delete").is_success
    assert not personal(a).json()["items"]
    saved, = personal(b).json()["items"]
    assert not saved["connected"] and not saved["canRestore"]
    args = {k:saved[k] for k in ("id","dataset")}
    mutation = dict(args, revision=saved["revision"], confirm=True)
    assert not personal(a, "read", **args).is_success
    assert not personal(a, "delete", **mutation).is_success
    assert not personal(b, "restore", **mutation, version=1).is_success
    assert not personal(b, "delete", **dict(mutation, confirm=False)).is_success
    read = personal(b, "read", **args)
    assert "no-store" in read.headers["cache-control"]
    assert read.json()["entries"][0]["value"] == {"text":"수신자 기록"}
    assert personal(b, "delete", **mutation).json()["items"] == []
