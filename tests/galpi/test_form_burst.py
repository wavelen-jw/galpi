"""Opt-in loopback HTTPS traffic against an isolated Galpi and one real Postgres."""
import asyncio
from collections import Counter
import hashlib
import json
import math
import os
import socket
import ssl
import subprocess
from time import monotonic
from urllib.parse import urlparse

import httpx
import pytest
import uvicorn

from galpi import collection_analysis, collection_compile
from tests.galpi.test_form_intake import JOBS, browsers, guest, invitation, manager, site
from tests.galpi.test_form_volume import raw
from tests.galpi.test_website import HOST


async def run_wave(app, links, payloads, tmp_path):
    cert, key = tmp_path / "loop.pem", tmp_path / "key.pem"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
        "-keyout", key, "-out", cert,
    ], check=True, stderr=subprocess.DEVNULL)
    context = ssl.create_default_context(cafile=str(cert))
    active = peak = 0

    async def observe(scope, receive, send):
        nonlocal active, peak
        if scope.get("path") != guest + "submit":
            return await app(scope, receive, send)
        active += 1
        peak = max(active, peak)
        try:
            await app(scope, receive, send)
        finally:
            active -= 1

    server = uvicorn.Server(uvicorn.Config(
        observe, lifespan="off", ssl_keyfile=str(key), ssl_certfile=str(cert),
        proxy_headers=False, ws="none", log_level="error", access_log=False,
    ))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        run = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started and not run.done():
                await asyncio.sleep(0.01)
            url = f"https://127.0.0.1:{sock.getsockname()[1]}"
            async with httpx.AsyncClient(
                base_url=url, trust_env=False, verify=context, timeout=90,
                headers={"Origin": HOST, "Host": urlparse(HOST).netloc},
                limits=httpx.Limits(max_connections=len(links), max_keepalive_connections=len(links)),
            ) as client:
                async def open_link(link):
                    r = await client.post(guest + "receive", json=link)
                    r.raise_for_status()
                    return json.dumps(dict(link, version=r.json()["version"]))

                prepared = await asyncio.gather(*(open_link(link) for link in links))
                assert not client.cookies
                times, codes, receipts = [], Counter(), set()
                pending = list(range(len(links)))
                start = monotonic()
                for turn in range(3):
                    gate = asyncio.Barrier(len(pending))

                    async def submit(i):
                        await gate.wait()
                        begin = monotonic()
                        result = await client.post(
                            guest + "submit", data={"link": prepared[i]},
                            files={"file": ("교육.hwpx", payloads[i])},
                        )
                        times.append(monotonic() - begin)
                        codes[result.status_code] += 1
                        # Simulate manual retry only for a definite pre-write refusal.
                        if result.status_code == 429:
                            return i
                        result.raise_for_status()
                        row = result.json()
                        assert row["number"] == 1 and not row["review"]
                        assert row["id"] not in receipts
                        receipts.add(row["id"])

                    outcomes = await asyncio.gather(*(submit(i) for i in pending))
                    pending = [x for x in outcomes if x is not None]
                    if not pending:
                        break
                    await asyncio.sleep(2)
                times.sort()
                metrics = dict(
                    clients=len(links), peak=peak, statuses=dict(codes), attempts=turn + 1,
                    receipts=len(receipts), p50_ms=round(1000 * times[math.ceil(len(times)*0.5)-1]),
                    p95_ms=round(1000 * times[math.ceil(len(times)*0.95)-1]),
                    seconds=round(monotonic()-start, 3),
                )
                print("FORM_BURST", json.dumps(metrics), flush=True)
                assert len(receipts) == len(links) and peak >= 2
        finally:
            server.should_exit = True
            await run


@pytest.mark.skipif(os.environ.get("GALPI_FORM_BURST") != "1", reason="opt-in isolated HTTPS load")
@pytest.mark.parametrize("count", [10, 30, 50])
def test_form_burst(manager, count, tmp_path):
    from scripts.galpi_eval_store import isolated_host

    isolated_host()
    job = manager.post(
        JOBS,
        data=dict(requestId="burst" + str(count), title="합성 교육",
                  deadline="2031-01-02", names=json.dumps([f"가상{i}" for i in range(count)])),
        files={"file": ("교육.hwpx", raw())},
    ).raise_for_status().json()
    payloads = [raw(i % 10, i) for i in range(count)]
    asyncio.run(run_wave(manager.web, list(map(invitation, job["targets"])), payloads, tmp_path))
    state = manager.get(JOBS + "/" + job["id"]).raise_for_status().json()
    assert state["applied"] == count and all(len(t["history"]) == 1 for t in state["targets"])
    store = manager.web.work.state.store
    with store.db() as db:
        items = collection_compile.manifest(db, job["id"])
    assert [r["hash"] for r in items] == [hashlib.sha256(p).hexdigest() for p in payloads]
    totals = collection_analysis.aggregate(collection_analysis.collect(store, job["id"], items), "")[0]
    total = sum(i % 10 for i in range(count))
    assert f"{total}명" in str(totals) and f"{3 * total}만원" in str(totals)
