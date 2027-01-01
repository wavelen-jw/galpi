"""One measured load stage on disposable, loopback-only Chrome and PostgreSQL.

The per-account streams use the same opening receipt, retry and download code
as the packaged client. Change only --users between otherwise identical stages.
"""
import argparse
import asyncio
from contextlib import ExitStack
from hashlib import sha256
import json
from math import ceil
import multiprocessing
import os
from pathlib import Path
import socket
from socketserver import ThreadingTCPServer
import threading
from time import monotonic, sleep

import httpx
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
import uvicorn

from scripts.galpi_multi_browser import LOCAL, Relay, application, prepare, stop, wait
from scripts.galpi_pg_failover_check import clone, control, pair
from tests.core.test_app import Recorder
from tests.galpi.ha_soak import ARMED, READ, WRITE, BrowserLoad, Counted, disrupt
from tests.galpi.test_accounts import register
from tests.galpi.test_sharing import upload
from tests.galpi.test_website import LUNA


# The first three cells are the disruption flags. Each workspace also has
# one in-memory receipt fingerprint for the operation crossing the switch.
SOURCE, TARGET, RECEIVED, FINGERPRINT = 3, 4, 5, 6


def observe_post(flags, number, receipt):
    if not receipt:
        raise AssertionError("missing browser opening receipt")
    if flags[ARMED]:
        flags[SOURCE:] = [number+1, 0, 0, *sha256(receipt).digest()]
    elif number > 0 and flags[SOURCE] == number:
        # Count arrivals at the next server independently of JS fetch calls.
        # Never log a request ID, digest, account or body.
        if flags[FINGERPRINT:] == list(sha256(receipt).digest()):
            flags[RECEIVED] += 1
            if flags[TARGET] == 0:
                flags[TARGET] = number+1
        elif not flags[TARGET]:
            flags[TARGET] = -1


def web(sock, number, counters, cuts, pool, profile):
    class Model(Counted):
        def __init__(self):
            super().__init__(counters)

        async def stream(self, inputs, *args):
            await asyncio.sleep(.12)
            async for result in super().stream(inputs, *args):
                yield result

    site = application(Model())
    timings = None
    if profile:
        from scripts.galpi_capacity_profile import WebTimings
        timings = WebTimings(site, number)
    # Measure the actual wait for pool admission. Exclude database queries.
    slots = site.work.state.store.connections.slots
    acquire = slots.acquire

    def measure(*args, **kwargs):
        start = monotonic()
        ok = acquire(*args, **kwargs)
        elapsed = monotonic() - start
        with pool.get_lock():
            pool[0] += 1
            pool[1] += int(elapsed >= .001)
            pool[2] += int(not ok)
            pool[3] = max(pool[3], elapsed)
        return ok

    slots.acquire = measure
    routes = {user: disrupt(site, flags, number) for user, flags in cuts.items()}

    async def wire(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            workspace = headers.get(b"x-galpi-workspace")
            if workspace in routes:
                if timings is not None:
                    timings.start()
                if scope["method"] == "POST" and b"x-soak" in headers:
                    observe_post(cuts[workspace], number, headers.get(b"x-galpi-request"))
                return await routes[workspace](scope, receive, send)
        await site(scope, receive, send)

    config = uvicorn.Config(wire, access_log=False, log_level="critical", ws="none", lifespan="on",
                            ssl_keyfile="key.pem", ssl_certfile="cert.pem")
    uvicorn.Server(config).run(sockets=[sock])


def summary(rows):
    def p95(values):
        ordered = sorted(values)
        return round(ordered[ceil(len(ordered)*.95)-1], 2) if ordered else None

    return dict(operations=len(rows), failed=sum(not r["ok"] for r in rows),
                attempts=sum(r["attempts"] for r in rows), retried=sum(r["attempts"] > 1 for r in rows),
                p95_ms=p95(r["ms"] for r in rows), max_ms=round(max(r["ms"] for r in rows), 2),
                first_text_p95_ms=p95(r["first"]-r["start"] for r in rows if "first" in r),
                first_attempt_p95_ms=p95(r["ms"] for r in rows if r["attempts"] == 1 and r["ok"]))


def verify(members, counters, seconds, profile=False):
    data = {"read": [], "write": []}
    durations, expected = [], set()
    for load, account in members:
        durations.append(load.tab.evaluate("finished"))
        rows = load.tab.evaluate("stats")
        for kind in data:
            data[kind].extend(rows[kind])
            assert rows[kind] and rows[kind][-1]["start"] > seconds*1000-16000
            if any(not r["ok"] for r in rows[kind]):
                print("unsuccessful", kind, summary(rows[kind]),
                      [(r.get("status"), r.get("error")) for r in rows[kind] if not r["ok"]][:5], flush=True)
                raise AssertionError("incomplete browser operation")
        n = len(rows["write"])
        offset = load.params["offset"]
        with account.app.db() as db:
            stored = {r[0]: r[1:] for r in db.execute(
                "SELECT t.id,c.id,t.question,t.answer,t.status FROM turns t JOIN chats c ON c.head=t.id WHERE t.owner=? AND c.owner=t.owner", (load.owner,))}
            assert len(stored) == n == db.execute("SELECT count(*) FROM chats WHERE owner=?",
                                                  (load.owner,)).fetchone()[0]
            for i, row in enumerate(rows["write"], 1):
                seq = offset + i
                expected.add(seq)
                assert tuple(stored[row["turn"]]) == (row["chat"], f"load {seq}", "기본 응답", "completed")
            usage = db.execute("""SELECT sum(calls),sum(input_tokens),sum(output_tokens),sum(missing_usage)
                                  FROM galpi_model_usage WHERE account_id=?""",
                               (load.owner.removeprefix("@account-"),)).fetchone()
            assert tuple(usage) == (n, (11+offset)*n + n*(n+1)//2, 3*n, 0)
            assert not db.execute("SELECT 1 FROM settings WHERE name LIKE 'usage.attempt.%'").fetchone()
        if len(members) > 1:
            other = next(client for _, client in members if client is not account)
            assert other.get(LUNA + "/chats/" + rows["write"][-1]["chat"]).status_code == 404
            assert other.get(LUNA + "/files/" + load.params["sid"] + "/download").status_code == 404
    if profile:
        from scripts.galpi_capacity_profile import browser_timings
        print("browser sample", json.dumps({k: browser_timings(v) for k,v in data.items()}), flush=True)
    assert min(durations) >= seconds*1000
    assert sum(counters[:]) == len(expected) and all(counters[n] == 1 for n in expected)
    return dict(min_duration_ms=round(min(durations), 1), calls=len(expected), verified_turns=len(expected),
                verified_usage=len(expected), foreign_denials=2*len(members) if len(members)>1 else 0,
                read=summary(data["read"]), write=summary(data["write"]))


def run(users, seconds, profile=False):
    root, tls, codes = prepare()
    writer, standby = root / "writer", root / "standby"
    os.environ.update(GALPI_PG_POOL="6", GALPI_PG_WAITERS="12", GALPI_PG_WAIT_MS="1500",
                      GALPI_CHAT_USER_LIMIT="1", GALPI_CHAT_ORG_LIMIT="4", GALPI_CHAT_MODEL_LIMIT="4")
    ctx = multiprocessing.get_context("spawn")
    stride = seconds+1
    counters = ctx.Array("i", users*stride+1)
    pool = ctx.Array("d", 4)
    with ExitStack() as stack:
        clone(stack, root, writer, standby=False)
        pair(stack, writer, standby)
        os.environ["PGHOST"] = f"{writer},{standby}"
        relay = stack.enter_context(ThreadingTCPServer((LOCAL, 0), Relay))
        relay.daemon_threads = True
        host = f"https://{LOCAL}:{relay.server_address[1]}"
        os.environ["GALPI_ONEDIT_HOST_ORIGIN"] = host
        app = application(Recorder())
        cuts, accounts = {}, []
        for i in range(users):
            client = TestClient(app, base_url=host, headers={"Origin": host})
            stack.callback(client.close)
            client.invite = codes["invite"]
            register(client, f"load{i}@example.org")
            fixture = f"load fixture {i}"
            sid = upload(client, "traffic.txt", fixture)
            flags = ctx.RawArray("i", FINGERPRINT + 32)
            cuts[client.headers["X-Galpi-Workspace"].encode()] = flags
            accounts.append((client, flags, sid, fixture))

        probes = stack.enter_context(httpx.Client(verify=tls, timeout=4, trust_env=False))

        servers = set()

        def launch(index):
            with socket.socket() as sock:
                sock.bind((LOCAL, 0))
                port = sock.getsockname()[1]
                proc = ctx.Process(target=web, args=(sock, index, counters, cuts, pool, profile))
                proc.start()
                servers.add(proc.pid)
                stack.callback(stop, proc)

            def ready():
                if not proc.is_alive():
                    raise RuntimeError("web startup failed")
                try:
                    return probes.get(f"https://{LOCAL}:{port}/health/ready").status_code == 200
                except httpx.TransportError:
                    return False

            wait(ready, "web readiness", 60)
            return proc, port

        active, relay.backend = launch(0)
        reserve, alternate = launch(1)
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        stack.callback(relay.shutdown)
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(channel="chrome", chromium_sandbox=True, args=[
            "--no-proxy-server", "--disable-background-networking", "--disable-extensions",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        stack.callback(browser.close)
        members = []
        for i, (client, flags, sid, fixture) in enumerate(accounts):
            load = BrowserLoad(browser, host, client, sid, None, flags, counters)
            stack.callback(load.close)
            load.params.update(offset=i*stride, fixture=fixture)
            members.append((load, client))
        print("stage start", users, seconds, "Chrome", browser.version, flush=True)
        for load, _ in members:
            load.begin(seconds)
        start = monotonic()
        if profile:
            from scripts.galpi_capacity_profile import sampling
            stack.enter_context(sampling(servers))

        def until(delta):
            while (left := delta - (monotonic()-start)) > 0:
                sleep(min(30, left))
                print("elapsed", round(monotonic()-start, 1), "calls", sum(counters[:]), flush=True)

        events = []
        for stage, fraction in enumerate((.22, .65)):
            until(seconds*fraction)
            for flags in cuts.values():
                flags[:3] = [1, 0, 0]
            wait(lambda: all(flags[READ] and flags[WRITE] for flags in cuts.values()), "interleaved transfers", 14)
            wait(lambda: all(load.tab.evaluate("partialReads") == stage+1
                             for load, _ in members), "Chrome received the partial body", 12)
            per_user = [load.tab.evaluate("stats.write.length") for load, _ in members]
            per_read = [load.tab.evaluate("stats.read.length") for load, _ in members]

            def held():
                with app.db() as db:
                    done = db.execute("SELECT count(*) FROM turns WHERE status='completed'").fetchone()[0]
                return done == sum(per_user) + (0 if stage else users) == sum(counters[:])

            wait(held, "commit boundary")
            for flags in cuts.values():
                assert flags[SOURCE:RECEIVED+1] == [stage+1, 0, 0]
                flags[ARMED] = 0
            then = monotonic()
            relay.backend = alternate
            active.kill()
            active.join(5)
            assert active.exitcode == -9
            if stage == 0:
                files = root / "work/files"
                offline = root / "detached"
                files.rename(offline)
                try:
                    control(writer, "-m", "immediate", "stop")
                    assert not (writer / "data/postmaster.pid").exists()
                    sleep(1.1)
                    assert probes.get(host + "/health/ready").status_code == 503
                    assert probes.get(host + "/health/live").status_code == 200
                    control(standby, "promote")
                finally:
                    offline.rename(files)
            wait(lambda: probes.get(host + "/health/ready").status_code == 200, "replacement ready")
            active = reserve
            event = dict(after_commit=stage == 0, ready_ms=round(1000*(monotonic()-then), 1))
            wait(lambda: all(load.tab.evaluate("stats.write.length") > n
                             for (load, _), n in zip(members, per_user)), "browser retries")
            event["all_replied_ms"] = round(1000*(monotonic()-then), 1)
            wait(lambda: all(load.tab.evaluate("stats.read.length") > n
                             for (load, _), n in zip(members, per_read)), "download retries")
            event["all_transfers_ms"] = round(1000*(monotonic()-then), 1)
            event["single_fetch_replays"] = 0
            event["matching_posts_on_replacement"] = 0
            for (load, _), rd, wr in zip(members, per_read, per_user):
                evidence = load.tab.evaluate("""([rd,wr]) => {
                  const r=stats.read[rd], w=stats.write[wr];
                  return [r.partial,r.attempts,w.attempts,r.ok,w.ok];
                }""", [rd, wr])
                assert evidence[0] == 4 and evidence[1] >= 2 and all(evidence[3:]), (stage, evidence)
                assert load.flags[TARGET] == stage+2 and load.flags[RECEIVED] >= 1, "receipt not replayed"
                event["matching_posts_on_replacement"] += load.flags[RECEIVED]
                assert evidence[2] >= 1
                event["single_fetch_replays"] += int(evidence[2] == 1)
            event["verified_receipts"] = len(members)
            event["verified_partial_reads"] = len(members)
            events.append(event)
            print("switched", event, flush=True)
            if not stage:
                reserve, alternate = launch(2)
        until(seconds)
        report = verify(members, counters, seconds, profile)
        report.update(users=users, seconds=seconds, chrome=browser.version, events=events,
                      pool=dict(checkouts=int(pool[0]), waited_1ms=int(pool[1]), denied=int(pool[2]),
                                max_ms=round(1000*pool[3], 2)))
        print("PASS stage", json.dumps(report), flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without Python optimization")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, required=True, choices=range(1, 5))
    parser.add_argument("--seconds", type=int, default=601)
    parser.add_argument("--profile", action="store_true", help="aggregate timings and private QA scope memory")
    args = parser.parse_args()
    if args.seconds < 55:
        parser.error("at least 55 seconds for the short functional check")
    run(args.users, args.seconds, args.profile)
