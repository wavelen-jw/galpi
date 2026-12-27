"""Plugin capabilities at the member web boundary. Providers are test recorders only."""
import json

from galpi import plugins
from tests.galpi.test_accounts import SECOND, SIDEBAR, browsers, login, register
from tests.galpi.test_account_continuity import say, upload as attach
from tests.galpi.test_plugins import URL, upload
from tests.galpi.test_website import LUNA, _thread, site


def command(client, item, action, **values):
    return client.post(URL, json=dict(action=action, id=item["id"], version=item["version"], **values))


def bridge(client, run, method, *, action="authorize", **args):
    return client.post(URL, json=dict(action=action, run=run, method=method, args=args))


def prompt(client, run, **values):
    return client.post(LUNA+"/plugins/run", headers={"X-Galpi-Plugin":run},
                       json=dict(dict(text="only this prompt", model="luna", approve=True), **values))


def denied(client, run, status=403):
    assert bridge(client, run, "ai").status_code == status
    assert bridge(client, run, "storage.get", action="storage", key="note").status_code == status
    assert prompt(client, run).status_code == status


def test_preview_missing_permission_wrong_session_and_expired_run(browsers, site, monkeypatch):
    owner, phone = browsers(), browsers()
    password = register(owner)
    login(phone, password)
    preview = upload(owner, "preview", permissions=["ai", "storage"]).json()["run"]
    denied(owner, preview)
    limited = upload(owner, "create", permissions=["chat.write"]).json()
    ticket = command(owner, limited, "run").json()["run"]
    assert bridge(owner, ticket, "chat.write").json() is True
    denied(owner, ticket)
    full = upload(owner, "create", permissions=["ai", "storage"]).json()
    current = command(owner, full, "run").json()["run"]
    denied(phone, current)
    assert bridge(owner, current, "chat.read").status_code == 403
    assert bridge(owner, current, "ai").json() is True
    assert prompt(owner, current, approve=False).status_code == 403
    assert prompt(owner, current, model="unknown").status_code == 422
    assert prompt(owner, current, text="x"*32001).status_code == 403
    denied(owner, "missing-key", 410)
    expired = plugins.monotonic()+plugins.LIFETIME+1
    monkeypatch.setattr(plugins, "monotonic", lambda: expired)
    denied(owner, current, 410)
    assert not any(model.inputs for model in site.models)


def test_storage_and_ai_recheck_the_recipient_grant(browsers, site):
    owner, member = browsers(), browsers()
    register(owner)
    register(member, SECOND, name="가상 수신자")
    permissions = ["ai", "storage"]
    item = upload(owner, "create", permissions=permissions).json()
    users = owner.post(URL, json=dict(action="people", query="수신자")).json()["accounts"]
    assert len(users) == 1
    assert command(owner, item, "share", users=list(users), orgs=[]).is_success
    author = command(owner, item, "run").json()["run"]
    denied(member, author)
    assert command(member, item, "run").status_code == 403
    assert command(member, item, "add", permissions=["ai"]).status_code == 409
    assert command(member, item, "add", permissions=permissions).is_success
    recipient = command(member, item, "run").json()["run"]
    denied(owner, recipient)
    assert bridge(member, recipient, "ai").json() is True
    for client, run, note in ((owner, author, "private-author"), (member, recipient, "private-recipient")):
        assert bridge(client, run, "storage.get", action="storage", key="note").json() is None
        assert bridge(client, run, "storage.set", action="storage", key="note", value=note).json() is True
    for client, run, note in ((owner, author, "private-author"), (member, recipient, "private-recipient")):
        assert bridge(client, run, "storage.get", action="storage", key="note").json() == note
    assert bridge(member, recipient, "storage.get", action="storage", key="note",
                  account=owner.headers["X-Galpi-Workspace"]).status_code == 400
    assert command(member, item, "remove").is_success
    denied(member, recipient)
    assert command(member, item, "add", permissions=permissions).is_success
    fresh = command(member, item, "run").json()["run"]
    assert bridge(member, fresh, "storage.get", action="storage", key="note").json() is None
    assert command(owner, item, "share", users=[], orgs=[]).is_success
    denied(member, fresh)
    assert bridge(owner, author, "storage.delete", action="storage", key="note").json() is True
    assert not any(model.inputs for model in site.models)


def test_ai_is_one_fresh_approved_prompt_without_history_files_or_skills(browsers, site, monkeypatch):
    c = browsers()
    register(c)
    model, other = site.models
    file = attach(c, LUNA, "FILE_PRIVATE")
    assert c.put(LUNA+"/memories/new", json=dict(body="MEMORY_PRIVATE", scope="global", confirmed=True)).is_success
    model.replies = ["HISTORY_PRIVATE"]
    chat = _thread(c)
    prior = say(c, chat, "luna", "QUESTION_PRIVATE")
    before = c.get(SIDEBAR).json()["chats"]
    model.inputs.clear()
    model.replies = ["plugin response"]
    tools_used = []
    stream = model.stream

    async def record(inputs, tools, final, cap):
        tools_used.append(tools)
        async for event in stream(inputs, tools, final, cap):
            yield event

    monkeypatch.setattr(model, "stream", record)
    item = upload(c, "create", permissions=["ai"]).json()
    run = command(c, item, "run").json()["run"]
    response = prompt(c, run, parent=prior, history=True, files=[file], auto_tools=True, use_attached=True,
                      onedit={"mode": "compose", "writing": {"title":"GUIDE_PRIVATE"}}, writing_mode="auto",
                      connectors=["b"*32])
    assert response.status_code == 200
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[-1]["type"] == "done" and events[-1]["value"]["status"] == "completed"
    assert "plugin response" in response.text
    assert len(model.inputs) == 1 and not other.inputs and not any(tools_used)
    payload = str(model.inputs[0])
    assert "only this prompt" in payload
    assert "_PRIVATE" not in payload and prior not in payload and file not in payload
    assert c.get(SIDEBAR).json()["chats"] == before
    assert c.get(chat).json()["head"] == prior
