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
