"""Synthetic accounts in the isolated PostgreSQL harness only."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from galpi.backend.store import now
from tests.galpi.test_accounts import browsers as browsers, site as site, register, login, SECOND, LUNA, SOLAR


def key():
    return {"X-Galpi-Request": f"{now()}-{uuid4().hex}"}


def test_duplicate_first_send(browsers, site):
    a, b = browsers(), browsers()
    login(b, register(a))
    headers = key()
    body = dict(text="같은 요청", model="luna", approve=True)
    gate = Barrier(2)

    def submit(c):
        gate.wait(timeout=5)
        return c.post(LUNA+"/chats/new/send", headers=headers, json=body)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(submit, (a,b)))
    assert all(r.is_success for r in responses)
    assert len(site.models[0].inputs) == 1
    assert len({r.headers["X-Galpi-Chat"] for r in responses}) == 1
    assert len({r.headers["X-Galpi-Turn"] for r in responses}) == 1


def test_receipt_scope_and_retirement(browsers, site):
    a, other = browsers(), browsers()
    register(a)
    register(other, SECOND)
    path = LUNA+"/chats/new/once/send"
    body = dict(text="한 번만", model="luna", approve=True, auto_tools=True)
    headers = key()
    assert a.post(path, json=body).status_code == 422
    assert a.post(path, headers=headers, json=dict(body, approve=False)).status_code == 403
    assert a.post(path, headers=headers, json=dict(body, files=["missing"])).status_code == 404
    first = a.post(path, headers=headers, json=body)
    first.raise_for_status()
    cid = first.headers["X-Galpi-Chat"]
    assert a.post(path, headers=headers, json=body).headers["X-Galpi-Chat"] == cid
    for c, url, request in [
        (a, path, dict(body, text="변경")), (a, path, dict(body, model="solar")),
        (a, SOLAR+"/chats/new/once/send", body), (other, path, body),
    ]:
        assert c.post(url, headers=headers, json=request).status_code == 409
    assert not other.get(LUNA+"/chats").json()
    assert a.delete(LUNA+"/chats/"+cid).is_success
    assert a.post(path, headers=headers, json=body).status_code == 404
    assert len(site.models[0].inputs) == 1 and not site.models[1].inputs
    assert a.post(path, headers=key(), json=body).is_success
    assert len(site.models[0].inputs) == 2


def test_expired_receipt_never_recreates(browsers, site, monkeypatch):
    from galpi.backend import first_send, store
    a = browsers()
    register(a)
    path = LUNA+"/chats/new/once/send"
    body = dict(text="만료 시험", model="luna", approve=True)
    headers = key()
    a.post(path, headers=headers, json=body).raise_for_status()
    future = now() + first_send.WINDOW + 100
    monkeypatch.setattr(store,"now",lambda: future)
    monkeypatch.setattr(first_send,"now",lambda: future)
    site.web.work.state.store.prune(90)
    with a.web.db() as db:
        assert not db.execute("SELECT 1 FROM settings WHERE name LIKE 'first.send.%'").fetchone()
    assert a.post(path, headers=headers, json=body).status_code == 409
    assert len(site.models[0].inputs) == 1


def test_identical_uploads_and_openings_on_two_devices_per_owner(browsers, site):
    """Equal content may share bytes, never a source ID, grant, chat or receipt."""
    from tests.galpi.test_accounts import EMAIL

    clients = [browsers() for _ in range(4)]
    for i, email in ((0, EMAIL), (2, SECOND)):
        login(clients[i+1], register(clients[i], email), email)
    headers = {"X-Filename":"equal.txt", "X-Reuse-Identical":"1"}
    payload = b"identical fixture"
    barrier = Barrier(4, timeout=10)

    def upload(c):
        barrier.wait()
        r = c.post(LUNA+"/files?workspace=", headers=headers, content=payload)
        r.raise_for_status()
        return r.json()["id"]

    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(upload, clients))
        assert ids[0] == ids[1] and ids[2] == ids[3] and ids[0] != ids[2]
        tokens = [key(), key()]

        def submit(i):
            body = dict(text="같은 질문", model="luna", approve=True,
                        files=[ids[i]], auto_tools=True, use_attached=True)
            barrier.wait()
            r = clients[i].post(LUNA+"/chats/new/once/send", headers=tokens[i//2], json=body)
            r.raise_for_status()
            return r.headers["X-Galpi-Chat"], r.headers["X-Galpi-Turn"]

        saved = list(pool.map(submit, range(4)))
    assert saved[0] == saved[1] and saved[2] == saved[3]
    assert len({cid for cid,_ in saved}) == len({tid for _,tid in saved}) == 2
    assert len(site.models[0].inputs) == 2
    for i, c in enumerate(clients):
        foreign = i ^ 2
        assert c.get(LUNA+"/chats/"+saved[foreign][0]).status_code == 404
        assert c.get(LUNA+"/files/"+ids[foreign]+"/download").status_code == 404
        assert c.post(LUNA+"/runs/"+saved[foreign][1]+"/stop").status_code == 404
        assert c.put(LUNA+"/files/"+ids[foreign]+"/permission", json={"enabled":False}).status_code == 404
    clients[0].delete(LUNA+"/files/"+ids[0]).raise_for_status()
    assert clients[1].get(LUNA+"/files/"+ids[1]+"/download").status_code == 404
    assert clients[3].get(LUNA+"/files/"+ids[3]+"/download").content == payload
    assert clients[2].get(LUNA+"/files").json()[0]["approved"]


def test_receipt_binds_input_before_scope_normalization(browsers, site):
    client = browsers()
    register(client)
    path = LUNA+"/chats/new/once/send"
    headers = key()
    body = dict(text="이 대화에서만 답해 줘", model="luna", approve=True, conversation_only=True)
    accepted = client.post(path, headers=headers, json=body)
    accepted.raise_for_status()
    repeated = client.post(path, headers=headers, json=body)
    assert repeated.headers["X-Galpi-Turn"] == accepted.headers["X-Galpi-Turn"]
    # Both normalize to current_only=False. Explicit and omitted flags still
    # represent different requests and cannot use one another's receipts.
    changed = client.post(path, headers=headers, json=dict(body, current_only=False))
    assert changed.status_code == 409 and changed.json()["detail"] == "request_mismatch"
    assert len(site.models[0].inputs) == 1


def test_replayed_opening_cannot_reset_chat_search_consent(browsers, site):
    from tests.galpi.test_connector_use import user

    client = browsers()
    register(client)
    user(client, "auto.set", consent="granted")
    path = LUNA+"/chats/new/once/send"
    headers = key()
    body = dict(text="안녕", model="luna", approve=True, auto_tools=True, auto_sources=["data"])
    first = client.post(path, headers=headers, json=body)
    first.raise_for_status()
    chat = first.headers["X-Galpi-Chat"]
    assert user(client, "auto.get", chat=chat)["chatGroups"] == ["data"]
    user(client, "auto.chat", chat=chat, chatGroups=[])
    user(client, "auto.set", consent="denied")
    repeated = client.post(path, headers=headers, json=body)
    assert repeated.headers["X-Galpi-Turn"] == first.headers["X-Galpi-Turn"]
    changed = client.post(path, headers=headers, json=dict(body, auto_sources=["law"]))
    assert changed.status_code == 409 and changed.json()["detail"] == "request_mismatch"
    current = user(client, "auto.get", chat=chat)
    assert current["consent"] == "denied" and current["chatGroups"] == []
    assert len(site.models[0].inputs) == 1


def test_send_denial_is_classified_without_message(browsers):
    import json
    client=browsers()
    register(client)
    ops=client.web.ops
    ops.enabled=True
    res=client.post(LUNA+"/chats/new/once/send",headers=key(),
                    json=dict(text="PRIVATE QUESTION",model="luna",approve=False,auto_tools=True))
    assert res.status_code==403
    row=list(ops.q.queue)[-1]
    assert row[2]=="chats.send.POST"
    assert json.loads(row[-1])["cause"]=="external_transfer_not_approved"
    assert "PRIVATE QUESTION" not in str(row)
