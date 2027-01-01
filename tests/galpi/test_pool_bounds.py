"""Shared queue budget, short wait and recovery without replaying a mutation."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

import pytest

from galpi.backend.postgres import Admission, Primary, StorageUnavailable
from galpi.backend.store import Store
from tests.galpi.test_accounts import LUNA, browsers, register, site
from tests.galpi.test_first_send_recovery import key


def test_pool_defaults_and_invalid_settings(monkeypatch):
    monkeypatch.delenv("GALPI_PG_WAIT_MS", raising=False)
    monkeypatch.delenv("GALPI_PG_WAITERS", raising=False)
    pool = Primary({})
    assert pool.wait_seconds == 10 and pool.slots.max_waiters is None
    for name, values in [("GALPI_PG_WAITERS", ["-1", "", "+3", "10000"]),
                         ("GALPI_PG_WAIT_MS", ["-1", "", "0", "1.5", "10001"])]:
        for value in values:
            with monkeypatch.context() as env:
                env.setenv(name, value)
                with pytest.raises(ValueError):
                    Primary({})


@pytest.mark.parametrize("first_file", [True, False])
def test_pool_limit_is_shared_by_both_classes(first_file):
    pool = Admission(1, max_waiters=1)
    assert pool.acquire(0)
    with ThreadPoolExecutor(1) as workers:
        waiting = workers.submit(pool.acquire, 5, file_lookup=first_file)
        deadline = monotonic() + 3
        while True:
            with pool.lock:
                if len(pool.queue) + len(pool.files) == 1:
                    break
            assert monotonic() < deadline
            sleep(.001)
        try:
            assert not pool.acquire(1, file_lookup=not first_file)
            assert not pool.acquire(1, file_lookup=first_file)
            assert not waiting.done()
        finally:
            pool.release()
        assert waiting.result()
        pool.release()
    assert pool.available == 1 and not pool.queue and not pool.files


def test_wait_deadline_returns_capacity_and_nested_lease_is_independent(tmp_path, monkeypatch):
    monkeypatch.setenv("GALPI_PG_POOL", "1")
    monkeypatch.setenv("GALPI_PG_WAIT_MS", "50")
    monkeypatch.setenv("GALPI_PG_WAITERS", "1")
    store = Store(tmp_path)
    with ThreadPoolExecutor(1) as workers, store.db() as first:
        with store.file_db() as second:
            assert second.pg is not first.pg
        waiting = workers.submit(store.check_ready)
        with pytest.raises(StorageUnavailable, match="pg_pool_timeout"):
            waiting.result(timeout=2)
    store.check_ready()
    assert not store.connections.slots.queue and store.connections.slots.available == 1


def test_overflow_never_accepts_or_duplicates_a_new_chat(browsers, site, monkeypatch):
    client = browsers()
    register(client)
    store = client.app.work.state.store
    monkeypatch.setenv("GALPI_PG_WAITERS", "0")
    monkeypatch.setenv("GALPI_PG_POOL", "1")
    store.connections = Primary(store.connections.marker)
    url = LUNA + "/chats/new/once/send"
    request = dict(headers=key(), json=dict(model="luna", text="한 번만", approve=True))
    assert store.connections.slots.acquire(0)
    try:
        denied = client.post(url, **request)
        assert denied.status_code == 503 and not site.models[0].inputs
    finally:
        store.connections.slots.release()
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM chats").fetchone()
    accepted = client.post(url, **request)
    assert accepted.is_success
    assert client.post(url, **request).headers["x-galpi-turn"] == accepted.headers["x-galpi-turn"]
    assert len(site.models[0].inputs) == len(client.get(LUNA + "/chats").json()) == 1
