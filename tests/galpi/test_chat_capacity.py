"""Concurrent signed-in requests on two independent apps and one disposable PG schema."""
import asyncio
import json
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from galpi.backend.chat_capacity import ChatCapacity, _advance
from galpi.website import Site, private
from tests.galpi.test_accounts import register, login, SECOND
from tests.galpi.test_first_send_recovery import key
from tests.galpi.test_website import HOST, LUNA, SOLAR, _thread, site


NEW = "/chats/new/once/send"


def test_capacity_opt_in_and_configuration(monkeypatch):
    for scope in ("USER", "ORG", "MODEL"):
        monkeypatch.delenv("GALPI_CHAT_" + scope + "_LIMIT", raising=False)
    monkeypatch.delenv("GALPI_CHAT_MODEL_RPM", raising=False)
    assert ChatCapacity.configured() is None
    monkeypatch.setenv("GALPI_CHAT_MODEL_RPM", "0")
    monkeypatch.setenv("GALPI_CHAT_USER_LIMIT", "0")
    assert ChatCapacity.configured() is None
    for name in ("GALPI_CHAT_USER_LIMIT", "GALPI_CHAT_MODEL_RPM"):
        for value in ("-1", "", "x", "1.5", " 1", "1000000000"):
            monkeypatch.setenv(name, value)
            with pytest.raises(ValueError, match="invalid_" + name):
                ChatCapacity.configured()
        monkeypatch.delenv(name)


@pytest.fixture
def pair(site, tmp_path, monkeypatch):
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES")
    monkeypatch.setenv("GALPI_ROLE", "web")
    monkeypatch.setenv("GALPI_OPS", "0")
    with ExitStack() as stack:
        def start(scope, *, same_account=False):
            monkeypatch.setenv("GALPI_CHAT_MODEL_RPM", "1" if scope == "RPM" else "0")
            for name in ("USER", "ORG", "MODEL"):
                monkeypatch.setenv("GALPI_CHAT_" + name + "_LIMIT", "1" if scope == name else "0")

            def web():
                work = private(tmp_path / "shared", *site.models)
                app = Site.members(None, work, site.web.archive)
                client = stack.enter_context(TestClient(app, base_url=HOST, headers={"Origin": HOST}))
                client.invite = site.invite
                return client

            a, b = web(), web()
            assert a.app.work is not b.app.work
            password = register(a)
            if scope == "USER" or same_account:
                login(b, password)
            else:
                register(b, SECOND)
            return a, b

        yield start


@pytest.fixture
def hold(site, monkeypatch):
    def install(index):
        provider = site.models[index]
        original = provider.stream
        entered, release = Event(), Event()
        calls = []

        async def blocked(*args):
            calls.append(True)
            entered.set()
            async with asyncio.timeout(20):
                while not release.is_set():
                    await asyncio.sleep(.02)
            async for item in original(*args):
                yield item

        monkeypatch.setattr(provider, "stream", blocked)
        return entered, release, calls

    return install


def denied(response):
    assert response.status_code == 429 and response.json() == {"detail": "chat_capacity"}
    assert response.headers["Retry-After"] == "2"
    assert "x-galpi-chat" not in response.headers and "x-galpi-turn" not in response.headers


def test_account_limit_preserves_receipts_and_releases_after_remote_stop(pair, hold, site):
    a, b = pair("USER")
    existing = _thread(b)
    first, next_key = key(), key()
    body = dict(model="luna", text="first", approve=True)
    another = dict(body, model="solar", text="next")
    entered, release, calls = hold(0)
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(a.post, LUNA + NEW, headers=first, json=body)
        try:
            assert entered.wait(8)
            replay = b.post(LUNA + NEW, headers=first, json=body)
            assert replay.is_success and len(calls) == 1
            rid = replay.headers["X-Galpi-Turn"]
            assert b.post(LUNA + NEW, headers=first, json=another).status_code == 409
            denied(b.post(SOLAR + NEW, headers=next_key, json=another))
            denied(b.post(existing + "/send", json=another))
            assert b.get(existing).json()["head"] is None and not site.models[1].inputs
            with b.app.db() as db:
                assert db.execute("SELECT count(*) FROM chats").fetchone()[0] == 2
                assert db.execute("SELECT count(*) FROM turns").fetchone()[0] == 1
                assert db.execute("SELECT count(*) FROM settings WHERE name LIKE 'first.send.%'").fetchone()[0] == 1
            assert b.post(LUNA + "/runs/" + rid + "/stop").is_success
            assert running.result(timeout=8).headers["X-Galpi-Turn"] == rid
            saved, = b.get(LUNA + "/chats/" + replay.headers["X-Galpi-Chat"]).json()["turns"]
            assert saved["id"] == rid and saved["status"] == "cancelled"
        finally:
            release.set()
    for _ in range(2):
        assert b.post(SOLAR + NEW, headers=next_key, json=another).is_success
    assert len(site.models[1].inputs) == 1


@pytest.mark.parametrize("assigned", [False, True])
def test_organization_limit_and_unassigned_pool(pair, hold, site, assigned):
    a, b = pair("ORG")
    alice, bob = (c.headers["X-Galpi-Workspace"] for c in (a, b))
    groups = [c.app.work.state.store.works_organizations for c in (a, b)]
    if assigned:
        for group in groups:
            group.update({alice: "agency", bob: "agency"})
    entered, release, calls = hold(0)
    body = dict(approve=True, text="one", model="luna")
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(a.post, LUNA + NEW, headers=key(), json=body)
        try:
            assert entered.wait(8)
            headers = key()
            denied(b.post(SOLAR + NEW, headers=headers, json=dict(body, model="solar")))
            assert not b.get(LUNA + "/chats").json() and not site.models[1].inputs
            for group in groups:
                group[bob] = "other-agency"
            assert b.post(SOLAR + NEW, headers=headers, json=dict(body, model="solar")).is_success
            assert len(site.models[1].inputs) == len(calls) == 1
        finally:
            release.set()
        assert running.result(timeout=8).is_success


def test_model_limit_is_atomic_and_uses_resolved_model_across_routes(pair, hold, site):
    a, b = pair("MODEL")
    entered, release, calls = hold(1)
    gate = Barrier(2, timeout=8)
    body = dict(approve=True, text="race", model="solar")

    def begin(client, api):
        gate.wait()
        return client.post(api + NEW, headers=key(), json=body)

    with ThreadPoolExecutor(2) as pool:
        submissions = [pool.submit(begin, a, LUNA), pool.submit(begin, b, SOLAR)]
        try:
            assert entered.wait(8)
            finished, pending = wait(submissions, timeout=8, return_when=FIRST_COMPLETED)
            assert len(finished) == len(pending) == 1
            denied(next(iter(finished)).result())
            assert b.post(SOLAR + NEW, headers=key(), json=dict(body, model="luna")).is_success
            assert len(calls) == len(site.models[0].inputs) == 1
        finally:
            release.set()
        assert next(iter(pending)).result(timeout=8).is_success
    assert b.post(LUNA + NEW, headers=key(), json=body).is_success and len(calls) == 2


def test_expired_claim_counts_until_the_running_turn_is_fenced(tmp_path):
    from galpi.backend import runs
    from galpi.backend.store import Store

    store = Store(tmp_path / "capacity")
    store.works_organizations = {}
    owner = "@account-" + "a" * 32
    capacity = ChatCapacity(1, 0, 0)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO turns(id,owner,status) VALUES('stale',?,'running')", (owner,))
        db.execute("INSERT INTO run_leases(turn,worker,expires) VALUES('stale','lost',0)")
        with pytest.raises(HTTPException) as denied:
            capacity.check(db, store, owner, None)
        assert denied.value.status_code == 429
    runs.heartbeat(store, "replacement")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        assert db.execute("SELECT status FROM turns WHERE id='stale'").fetchone()[0] == "interrupted"
        capacity.check(db, store, owner, None)


def test_rpm_bounded_window_clock_skew_and_reduced_limit():
    buckets = []
    for stamp in range(90):
        buckets = _advance(buckets, stamp, 100)
    assert buckets == [[i, 1] for i in range(30, 90)]
    assert _advance(buckets, 4, 100) == buckets[:-1] + [[89, 2]]
    with pytest.raises(HTTPException) as denied:
        _advance(buckets, 89, 58)
    assert denied.value.headers["Retry-After"] == "3"
    with pytest.raises(HTTPException) as denied:
        _advance([[10, 1]], 69, 1)
    assert denied.value.headers["Retry-After"] == "1"
    assert _advance([[10, 1]], 70, 1) == [[70, 1]]


def test_rpm_counts_new_turns_only_and_rolls_back_rejected_send(pair, site):
    a, b = pair("RPM", same_account=True)
    body = dict(text="one", model="luna", approve=True)
    receipt = key()
    assert a.post(LUNA + NEW, headers=receipt, json=dict(body, files=["missing"])).status_code == 404
    with a.app.db() as db:
        assert not db.execute("SELECT 1 FROM settings WHERE name LIKE 'chat.rpm.%'").fetchone()
    first = a.post(LUNA + NEW, headers=receipt, json=body)
    replay = b.post(LUNA + NEW, headers=receipt, json=body)
    assert first.is_success and replay.is_success and len(site.models[0].inputs) == 1
    assert first.headers["X-Galpi-Turn"] == replay.headers["X-Galpi-Turn"]
    new_key = key()
    refused = b.post(SOLAR + NEW, headers=new_key, json=body)
    assert refused.status_code == 429 and refused.json() == {"detail": "chat_rate_limit"}
    assert 1 <= int(refused.headers["Retry-After"]) <= 60
    with b.app.db() as db:
        db.execute("BEGIN IMMEDIATE")
        assert db.execute("SELECT count(*) FROM chats").fetchone()[0] == 1
        name, counts = db.execute("SELECT name,value FROM settings WHERE name LIKE 'chat.rpm.%'").fetchone()
        assert name == "chat.rpm.luna"
        (stamp, count), = json.loads(counts)
        assert type(stamp) is int and count == 1
        # Move the last accepted second outside the window; no application
        # clock patches, changes to the host or sleeps are required.
        db.execute("UPDATE settings SET value=? WHERE name=?", (json.dumps([[stamp-60, 1]]), name))
    assert b.post(SOLAR + NEW, headers=new_key, json=body).is_success
    assert len(site.models[0].inputs) == 2


def test_rpm_is_atomic_across_users_and_scoped_to_resolved_model(pair, site):
    a, b = pair("RPM")
    gate = Barrier(2, timeout=8)

    def begin(client, route):
        gate.wait()
        return client.post(route + NEW, headers=key(), json=dict(approve=True, text="race", model="solar"))

    with ThreadPoolExecutor(2) as pool:
        both = (pool.submit(begin, a, LUNA), pool.submit(begin, b, SOLAR))
        replies = [future.result(timeout=10) for future in both]
    assert sorted(reply.status_code for reply in replies) == [200, 429]
    loser = next(i for i, reply in enumerate(replies) if reply.status_code == 429)
    assert replies[loser].json() == {"detail": "chat_rate_limit"}
    assert len(site.models[1].inputs) == 1 and not site.models[0].inputs
    assert (a, b)[loser].post(SOLAR + NEW, headers=key(),
                             json=dict(approve=True, text="other", model="luna")).is_success
    assert len(site.models[0].inputs) == 1


def test_disabled_limits_accept_overlapping_turns_without_metering(pair, hold):
    a, b = pair(None, same_account=True)
    entered, release, calls = hold(0)
    body = dict(approve=True, model="luna", text="parallel")
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(a.post, LUNA + NEW, headers=key(), json=body)
        try:
            assert entered.wait(8)
            entered.clear()
            second = pool.submit(b.post, LUNA + NEW, headers=key(), json=body)
            assert entered.wait(8) and len(calls) == 2
        finally:
            release.set()
        assert first.result(timeout=8).is_success and second.result(timeout=8).is_success
    with a.app.db() as db:
        assert db.execute("SELECT count(*) FROM turns WHERE status='completed'").fetchone()[0] == 2
        assert not db.execute("SELECT 1 FROM settings WHERE name LIKE 'chat.rpm.%'").fetchone()


def test_workspace_quota_covers_shared_and_separate_adapter_owners(pg_session, site):
    from galpi.shared import ACCOUNT_MODELS, library

    alice, bob, other = (letter * 32 for letter in "abc")
    store = SimpleNamespace(works_organizations={alice: "one", bob: "one", other: "two"})
    policy = SimpleNamespace(models=site.web.models, provider=site.models[1])
    # The provider fingerprint and history mode may differ between servers.
    stored = site.models[1].key.rsplit("/", 1)[0] + "/prior/history=1/web=0"
    db = pg_session
    db.execute("BEGIN IMMEDIATE")
    db.execute("INSERT INTO turns(id,owner,provider,status) VALUES('active',?,?,'running')",
               (library(alice, "example_v1"), stored))
    for route in (*ACCOUNT_MODELS, "example_v1"):
        for limits, uid in ((ChatCapacity(1, 0, 0), alice), (ChatCapacity(0, 1, 0), bob),
                            (ChatCapacity(0, 0, 1), other)):
            with pytest.raises(HTTPException) as exc:
                limits.check(db, store, library(uid, route), policy)
            assert exc.value.status_code == 429
        ChatCapacity(1, 1, 0).check(db, store, library(other, route), policy)
