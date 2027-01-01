"""Single-server Chrome control, with and without optional backpressure."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
import socket
from threading import Event, Thread
from time import monotonic
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
import uvicorn

from galpi.backend import scan_jobs
from scripts.galpi_multi_browser import LOCAL, OPEN, application, prepare, wait
from tests.core.test_app import Recorder
from tests.galpi.ha_screen import member_page
from tests.galpi.test_accounts import register


def exercise(browser, tls, codes, limited):
    # Leave role unset, so the same process serves users and runs background jobs.
    if limited:
        os.environ.update(GALPI_PG_POOL="3", GALPI_PG_WAITERS="0", GALPI_WORKER_SLOTS="1",
                          GALPI_WORKER_BATCH="2", GALPI_CHAT_USER_LIMIT="1")
    started, finish = Event(), Event()
    batches, calls = [], []

    def slow_document(store, batch=None):
        batches.append(batch)
        started.set()
        finish.wait(60)
        return False

    class Model(Recorder):
        async def stream(self, *args):
            calls.append(1)
            async for event, data in super().stream(*args):
                if event == "response":
                    data = dict(data, usage=dict(input_tokens=19, output_tokens=2))
                yield event, data

    with ExitStack() as stack:
        sock = stack.enter_context(socket.socket())
        sock.bind((LOCAL, 0))
        host = f"https://{LOCAL}:{sock.getsockname()[1]}"
        os.environ["GALPI_ONEDIT_HOST_ORIGIN"] = host
        site = application(Model())
        assert site.node.role == "all" and site.node.worker and site.node.scheduler
        member = TestClient(site, base_url=host, headers={"Origin": host})
        stack.callback(member.close)
        member.invite = codes["invite"]
        register(member, "control@example.org")
        stack.enter_context(patch.object(scan_jobs, "step", slow_document))
        server = uvicorn.Server(uvicorn.Config(site, access_log=False, log_level="critical", ws="none",
                                                lifespan="on", ssl_certfile="cert.pem", ssl_keyfile="key.pem"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()

        def shutdown():
            finish.set()
            server.should_exit = True
            thread.join(15)
            assert not thread.is_alive()

        stack.callback(shutdown)
        wait(lambda: server.started and started.is_set(), "all-in-one server with busy OCR")
        assert batches == [2 if limited else None]
        with httpx.Client(verify=tls, trust_env=False) as probes:
            assert probes.get(host + "/health/ready").status_code == 200
        context, page = member_page(browser, host, member)
        stack.callback(context.close)
        page.goto(host + "/work/")
        field = page.get_by_label("메시지", exact=True)
        expect(field).to_be_enabled(timeout=15000)
        field.fill("단일 서버 보존 확인")
        codes_seen, receipts = [], []
        returned = Event()

        def observe(response):
            if response.url.endswith(OPEN):
                codes_seen.append(response.status)
                receipts.append(response.request.headers["x-galpi-request"])
                returned.set()

        page.on("response", observe)
        pool = site.work.state.store.connections
        assert pool.capacity == (3 if limited else 12)
        with ThreadPoolExecutor(pool.capacity) as workers:
            if limited:
                def occupy(ready):
                    with pool.connect():
                        ready.set()
                        assert returned.wait(15)

                slots = [Event() for _ in range(pool.capacity)]
                leases = [workers.submit(occupy, s) for s in slots]
                assert all(s.wait(5) for s in slots)
            try:
                start = monotonic()
                page.get_by_role("button", name="전송", exact=True).click()
                expect(page.locator(".transcript article .markdown").last).to_have_text("기본 응답", timeout=15000)
                elapsed = round(monotonic() - start, 3)
            finally:
                returned.set()
            if limited:
                for lease in leases:
                    lease.result()
        assert codes_seen == ([503, 200] if limited else [200])
        assert len(set(receipts)) == 1 and len(calls) == 1 and not finish.is_set()
        # A first delta can appear before the final commit and usage flush.
        def committed():
            with site.db() as db:
                return db.execute("SELECT count(*) FROM turns WHERE status='completed'").fetchone()[0] == 1

        wait(committed, "final answer stored", 10)
        with site.db() as db:
            assert db.execute("SELECT count(*) FROM chats").fetchone()[0] == 1
            rows = db.execute("SELECT status,answer FROM turns").fetchall()
            assert len(rows) == 1 and rows[0][0] == "completed" and rows[0][1] == "기본 응답"
            usage = db.execute("SELECT sum(calls),sum(missing_usage) FROM galpi_model_usage").fetchone()
            assert tuple(usage) == (1, 0)
        print("PASS single", json.dumps(dict(limited=limited, statuses=codes_seen, seconds=elapsed,
                                             calls=1, turns=1, usage=1, chrome=browser.version)), flush=True)


def main():
    if not __debug__:
        raise RuntimeError("run without Python optimization")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limited", action="store_true")
    args = parser.parse_args()
    _, tls, codes = prepare()
    del os.environ["GALPI_ROLE"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", chromium_sandbox=True, args=[
            "--no-proxy-server", "--disable-background-networking", "--disable-extensions",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        try:
            exercise(browser, tls, codes, limited=args.limited)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
