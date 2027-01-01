"""Site-level readiness, role boundaries and scheduler failover with disposable PG."""
import asyncio
import time
from contextlib import asynccontextmanager
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from galpi import node
from galpi.backend.store import Store
from galpi.website import Site, private
from galpi.backend import api
from galpi.backend.objects import VOLUME_FILE
from tests.core.test_app import Recorder
from tests.galpi.test_website import HOST, site


def test_default_and_bad_configuration(monkeypatch):
    monkeypatch.delenv("GALPI_ROLE", raising=False)
    default = node.Node(None)
    assert default.web and default.worker and default.scheduler
    for key, value in (("GALPI_ROLE", "wbe"), ("GALPI_DRAIN_FILE", "marker"),
                       ("GALPI_SHUTDOWN_GRACE", "-1")):
        with monkeypatch.context() as env:
            env.setenv(key, value)
            with pytest.raises(ValueError):
                node.Node(None)


def hosted(site, tmp_path, monkeypatch):
    # Do not nest two lifespans over the fixture's existing history index.
    preview = api.create_app(tmp_path / "archive", Recorder())
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES")
    work = private(tmp_path / "members", *site.models)
    return Site.members(preview, work, site.web.archive)


def test_default_site_serves_chats_and_runs_periodic_jobs(site, tmp_path, monkeypatch):
    from tests.galpi.test_accounts import register, LUNA
    from tests.galpi.test_first_send_recovery import key

    monkeypatch.delenv("GALPI_ROLE", raising=False)
    web = hosted(site, tmp_path, monkeypatch)
    with TestClient(web, base_url=HOST, headers={"Origin": HOST}) as client:
        client.invite = site.invite
        register(client)
        payload = dict(text="한 번만", model="luna", approve=True)
        headers = key()
        for _ in range(2):
            assert client.post(LUNA + "/chats/new/once/send", json=payload, headers=headers).is_success
        assert len(site.models[0].inputs) == 1
        assert len(client.get(LUNA + "/chats").json()) == 1
        assert web.node.worker
        wait_for_scheduler(client)
    assert not web.node.started and not web.node.leader


def wait_for_scheduler(client):
    deadline = time.monotonic() + 8
    while client.get("/health/scheduler").status_code != 200:
        assert time.monotonic() < deadline
        time.sleep(.05)


def test_lifecycle_and_drain(site, tmp_path, monkeypatch):
    marker = tmp_path / "drain"
    monkeypatch.setenv("GALPI_ROLE", "web")
    monkeypatch.setenv("GALPI_DRAIN_FILE", str(marker))
    web = hosted(site, tmp_path, monkeypatch)
    with TestClient(web, base_url=HOST) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/startup").status_code == 200
        assert client.get("/health/scheduler").status_code == 503
        ready = client.get("/health/ready")
        assert ready.status_code == 200 and not ready.content
        assert ready.headers["cache-control"] == "no-store"
        assert client.post("/health/ready").status_code == 405
        volume = web.node.store.file_dir / VOLUME_FILE
        original = volume.read_bytes()
        volume.unlink()
        web.node._checked -= 2
        assert client.get("/health/ready").status_code == 503
        assert client.get("/health/live").status_code == 200
        volume.write_bytes(original)
        web.node._checked -= 2
        assert client.get("/health/ready").status_code == 200
        marker.touch()
        assert client.head("/health/ready").status_code == 503
        assert client.get("/health/live").status_code == 200
        assert client.post("/work/account/register").status_code == 503
        marker.unlink()
        assert client.get("/work/session").status_code == 503


def test_probe_timeout_does_not_multiply_checks(monkeypatch):
    release, calls = Event(), []

    def slow():
        calls.append(True)
        release.wait(5)
        raise OSError("sensitive storage details")

    async def exercise():
        server = node.Node(SimpleNamespace(check_ready=slow))
        assert not await server.ready()
        server.started = True
        monkeypatch.setattr(node, "PROBE_TIMEOUT", 0.05)
        try:
            assert not any(await asyncio.gather(*(server.ready() for _ in range(30))))
            assert not await server.ready()
        finally:
            release.set()
        await server._probe
        assert len(calls) == 1 and not await server.ready()
        server.store.check_ready = lambda: None
        server._checked -= 2
        assert await server.ready()

    asyncio.run(exercise())


@pytest.mark.parametrize("role", ["worker", "scheduler"])
def test_background_role_has_no_user_routes(site, role, monkeypatch, tmp_path):
    monkeypatch.setenv("GALPI_ROLE", role)
    web = hosted(site, tmp_path, monkeypatch)
    with TestClient(web, base_url=HOST) as client:
        assert client.get("/work/session").status_code == 503
        assert client.get("/health/ready").status_code == 200
        assert web.node.worker == (role == "worker")
        assert web.node.scheduler == (role == "scheduler")
        if web.node.scheduler:
            wait_for_scheduler(client)
        else:
            assert client.get("/health/scheduler").status_code == 503


def test_two_schedulers_only_one_periodic_loop_and_standby_takes_over(tmp_path, monkeypatch):
    monkeypatch.setenv("GALPI_ROLE", "scheduler")
    monkeypatch.setattr(node, "ELECTION_INTERVAL", 0.05)
    members = [node.Node(Store(tmp_path)) for _ in range(2)]
    started, running = [], set()

    @asynccontextmanager
    async def record(i):
        started.append(i)
        running.add(i)
        try:
            yield
        finally:
            running.remove(i)

    monkeypatch.setattr(node, "scheduled", record)

    async def exercise():
        stops = [asyncio.Event(), asyncio.Event()]
        tasks = [asyncio.create_task(member._supervise(i, stops[i])) for i, member in enumerate(members)]
        try:
            async with asyncio.timeout(8):
                while not running:
                    await asyncio.sleep(.01)
                await asyncio.sleep(.3)
                assert len(started) == len(running) == 1
                first = started[0]
                stops[first].set()
                await tasks[first]
                while not running:
                    await asyncio.sleep(.01)
                assert started == [first, 1-first] and running == {1-first}
        finally:
            for stop in stops:
                stop.set()
            await asyncio.gather(*tasks)
        assert not running and not any(m.leader for m in members)

    asyncio.run(exercise())


def test_standby_takes_over_after_scheduler_process_is_killed(tmp_path):
    import select
    import subprocess
    import sys

    store = Store(tmp_path)
    leader = """
import sys, time
from galpi.backend.store import Store
with Store(sys.argv[1]).scheduler_lock() as lock:
    if lock is None:
        raise RuntimeError("election failed")
    print("elected", flush=True)
    time.sleep(30)
"""
    with subprocess.Popen([sys.executable, "-c", leader, str(tmp_path)], stdout=subprocess.PIPE) as child:
        try:
            assert select.select([child.stdout], [], [], 15)[0]
            assert child.stdout.readline() == b"elected\n"
            with store.scheduler_lock() as blocked:
                assert blocked is None
        finally:
            child.kill()
            child.wait(timeout=5)
    deadline = time.monotonic() + 5
    while True:
        with store.scheduler_lock() as takeover:
            if takeover is not None:
                assert node.writer_alive(takeover)
                break
        assert time.monotonic() < deadline
        time.sleep(.05)
