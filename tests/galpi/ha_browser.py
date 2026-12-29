"""Loopback-only Chromium recovery lab for isolated_postgres.sh."""
import argparse
import asyncio
from contextlib import ExitStack
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import multiprocessing
import os
from pathlib import Path
import socket
import subprocess
from threading import Event
from time import monotonic, sleep

import httpx
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright, expect
import uvicorn

from galpi.backend.preview import new_access_codes
from scripts.galpi_eval_store import isolated_host, provision
from scripts.galpi_pg_failover_check import clone, pair, control
from tests.core.test_app import Recorder
from tests.galpi.ha_lab import server
from tests.galpi.test_accounts import register
from tests.galpi.test_sharing import upload
from tests.galpi.test_website import LUNA

ROOT = Path(__file__).resolve().parents[2]
PROOF = ["tangerine", "blueberry", "pineapple"]
PARTS = [" ".join(f"항목{i:03d}" for i in range(n, n+24)) for n in (1,25,49)]
PARTS = [PARTS[0]+" [S", "2] "+PARTS[1]+" [S4] ", PARTS[2]+" [S6]"]


def serve(port, index, calls, ready, delivery=None, soak=None, members=None, outage=None, storage=None):
    class Model(Recorder):
        async def stream(self, inputs, *args):
            if delivery is not None:
                from tests.galpi.ha_delivery import CALLS
                delivery[CALLS] += 1
                async for item in super().stream(inputs, *args):
                    yield item
                return
            calls[index] += 1
            text = "".join(PARTS[:index])[-120:] + PARTS[index]
            yield "delta", text[:-8]
            await asyncio.sleep(.36)
            yield "delta", text[-8:]
            if index < 2:
                await asyncio.sleep(90)
            yield "response", dict(status="completed", output=[dict(type="message", role="assistant",
                                  content=[dict(type="output_text", text=text, annotations=[])])])

    if storage:
        from tests.galpi.ha_storage import StorageModel, disrupt
        os.environ["GALPI_ONEDIT_HOST_ORIGIN"] = f"https://127.0.0.1:{port}"
        app = server(StorageModel(storage), StorageModel(storage))
        target = disrupt(app, storage, index)
    elif outage:
        from tests.galpi.ha_outage import OutageModel, disrupt
        os.environ["GALPI_ONEDIT_HOST_ORIGIN"] = f"https://127.0.0.1:{port}"
        app = server(OutageModel(outage), OutageModel(outage))
        target = disrupt(app, outage, index)
    elif members:
        from tests.galpi.ha_members import MemberModel, disrupt
        app = server(MemberModel(members, index))
        target = disrupt(app, members, index)
    elif soak:
        from tests.galpi.ha_soak import Counted, disrupt
        app = server(Model(), Counted(soak[1]))
        target = disrupt(app, soak[0], index)
    elif delivery is not None:
        from tests.galpi.ha_delivery import disrupt
        app = server(Model())
        target = disrupt(app, delivery)
    else:
        target = app = server(Model())

    async def web(scope, receive, send):
        if scope["type"] == "lifespan":
            return await app.work(scope, receive, send)
        await target(scope, receive, send)

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            if self.started:
                ready.set()

    Server(uvicorn.Config(web, host="127.0.0.1", port=port, access_log=False, log_level="critical",
                          ssl_keyfile="k.pem", ssl_certfile="c.pem", lifespan="on", ws="none")).run()


def kill(proc):
    if proc.is_alive():
        proc.kill()
    proc.join(5)
    assert not proc.is_alive()


class Load:
    """A separate synthetic member, fresh HTTPS requests and no write retries."""
    def __init__(self, host, account, sid):
        self.host = host
        self.headers = {"Origin":host, "X-Galpi-Workspace":account.headers["X-Galpi-Workspace"]}
        self.cookies = dict(account.cookies)
        self.url = LUNA + "/files/" + sid + "/download"
        self.started = monotonic()
        self.stop = Event()
        self.stats = Counter()
        self.latency = []
        self.saved = {}
        self.pool = ThreadPoolExecutor(2)
        self.jobs = [self.pool.submit(self.run, mode) for mode in ("read", "write")]

    def run(self, mode):
        with httpx.Client(base_url=self.host, headers=self.headers, cookies=self.cookies, verify=False,
                          timeout=5, trust_env=False) as client:
            seq = 0
            while not self.stop.is_set():
                start = monotonic()
                try:
                    if mode == "read":
                        res = client.get(self.url)
                        if res.status_code == 200:
                            assert res.content == b"load fixture"
                    else:
                        seq += 1
                        res = client.post(LUNA+"/chats/new/send",json=dict(
                            text=f"load {seq}", model="solar", approve=True))
                        if res.status_code == 200:
                            events = [json.loads(line[6:]) for line in res.text.splitlines()
                                      if line.startswith("data: ")]
                            assert events[-1]["value"]["status"] == "completed"
                            cid = res.headers["X-Galpi-Chat"]
                            assert cid not in self.saved
                            self.saved[cid] = seq
                    assert res.status_code in (200,502,503,504), res.status_code
                    self.stats[(mode,res.status_code)] += 1
                    if mode == "read" and res.status_code==200:
                        self.latency.append(monotonic()-start)
                except httpx.TransportError:
                    self.stats[(mode,"disconnect")] += 1
                self.stop.wait(.2 if mode=="read" else 5)

    def close(self):
        self.stop.set()
        self.pool.shutdown()
        for job in self.jobs:
            job.result()

    def report(self):
        for job in self.jobs:
            if job.done():
                job.result()
        times = sorted(self.latency)
        print("load",round(monotonic()-self.started,1),dict(self.stats),
              "read p95 ms", round(times[int(.95*len(times))]*1000,1) if times else None, flush=True)

    def verify(self, account):
        self.close()
        self.report()
        assert self.saved and self.latency
        for cid, seq in self.saved.items():
            rows = account.get(LUNA+"/chats/"+cid).json()["turns"]
            assert len(rows)==1 and rows[0]["question"]==f"load {seq}"
            assert rows[0]["status"]=="completed" and rows[0]["answer"]=="기본 응답"
        with account.app.db() as db:
            stored = [r[0] for r in db.execute(
                "SELECT question FROM turns WHERE owner=?",
                ("@account-" + self.headers["X-Galpi-Workspace"],))]
        assert len(set(stored)) == len(stored)
        assert {f"load {seq}" for seq in self.saved.values()} <= set(stored)
        print("confirmed writes reopened",len(self.saved),"all stored",len(stored),flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seconds", type=int, nargs="?", default=0)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--members", type=int, metavar="N", help="concurrent members (at least 3)")
    mode.add_argument("--outage", type=int, choices=(30, 60, 180), help="seconds without a writable DB")
    mode.add_argument("--storage", nargs="?", const="deferred", choices=("deferred", "checkout"),
                      help="attachment outage and web process death during usage accounting")
    mode.add_argument("--delivery", action="store_true")
    mode.add_argument("--browser-load", action="store_true")
    args = parser.parse_args()
    seconds = args.seconds
    if args.members is not None and args.members < 3:
        parser.error("--members needs at least three members")
    if seconds < 0 or (args.browser_load and seconds < 45):
        parser.error("invalid load duration (browser load requires at least 45 seconds)")
    if seconds and (args.members or args.delivery or args.outage or args.storage):
        parser.error("duration only applies to load tests")

    root = isolated_host()
    os.chdir(root)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    host = f"https://127.0.0.1:{port}"
    os.environ.update(CHATNEXT_EMBEDDING="lexical", GALPI_TOOL_BUNDLES="0",
                      GALPI_ONEDIT_HOST_ORIGIN=host, GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.galpi.test")
    Path("dist").symlink_to(ROOT / "dist")
    config, codes = new_access_codes()
    Path("access.json").write_text(json.dumps(config))
    Path("archive.json").write_text("[]")
    subprocess.run(["openssl","req","-newkey","rsa:2048","-nodes","-x509","-days","1",
                    "-subj","/CN=127.0.0.1","-keyout","k.pem","-out","c.pem"],
                   check=True, stderr=subprocess.DEVNULL)
    provision(root / "work")
    writer, replica = root / "primary", root / "standby"
    with ExitStack() as stack:
        clone(stack, root, writer, standby=False)
        pair(stack, writer, replica)
        os.environ["PGHOST"] = f"{writer},{replica}"
        app = server(Recorder())
        c = TestClient(app, base_url=host, headers={"Origin":host})
        stack.callback(c.close)
        c.invite = codes["invite"]
        register(c)
        ctx = multiprocessing.get_context("spawn")
        calls = ctx.Array("i", 3)
        delivery = ctx.Array("i", 7) if args.delivery else None
        members = None
        if args.members:
            from tests.galpi.ha_members import setup
            members = setup(ctx, args.members)
        soak = None
        if args.browser_load:
            soak = ctx.RawArray("i", 3), ctx.Array("i", seconds+1)

        outage = None
        if args.outage:
            from tests.galpi.ha_outage import setup
            outage = setup(ctx)

        storage = None
        if args.storage:
            from tests.galpi.ha_storage import setup
            storage = setup(ctx, args.storage)

        def launch(index, listen=port):
            ready = ctx.Event()
            proc = ctx.Process(target=serve, args=(listen, index, calls, ready, delivery, soak, members, outage, storage))
            proc.start()
            stack.callback(kill, proc)
            assert ready.wait(20), "web startup"
            return proc

        proc = launch(0)
        pw = stack.enter_context(sync_playwright())
        shell = os.getenv("GALPI_TEST_CHROMIUM")
        browser = pw.chromium.launch(executable_path=shell, channel=None if shell else "chrome", args=[
            "--no-proxy-server", "--disable-background-networking", "--disable-extensions", "--disable-gpu"])
        stack.callback(browser.close)
        print("Chromium",browser.version, flush=True)

        def replace(index, promote):
            nonlocal proc
            kill(proc)
            if promote:
                control(writer, "-m", "immediate", "stop")
                control(replica, "promote")
            proc = launch(index)

        if storage:
            from tests.galpi.ha_storage import run
            run(stack, browser, host, c, storage, writer, replica, launch, proc, kill)
            return
        if outage:
            from tests.galpi.ha_outage import run
            run(stack, browser, host, c, outage, args.outage, writer, replica, launch, lambda: kill(proc))
            return
        if members:
            from tests.galpi.ha_members import run
            run(stack, browser, host, c, members, replace)
            return
        context = browser.new_context(ignore_https_errors=True,viewport={"width":1360,"height":920})
        context.add_cookies([dict(name=k,value=v,url=host,secure=True) for k,v in c.cookies.items()])
        page = context.new_page()
        page.set_default_timeout(12000)
        page.on("dialog", lambda d: d.accept())
        page.on("pageerror", lambda e: print("JS error", e.name, flush=True))
        if delivery is not None:
            from tests.galpi.ha_delivery import run
            run(context, page, host, c, delivery, lambda phase: replace(phase, phase == 2))
            return
        other = TestClient(app, base_url=host, headers={"Origin":host})
        stack.callback(other.close)
        other.invite = codes["invite"]
        register(other, "other@example.org")
        sid = upload(other, "traffic.txt", "load fixture")
        if seconds:
            if soak:
                from tests.galpi.ha_soak import BrowserLoad
                load = BrowserLoad(browser, host, other, sid, seconds, *soak)
            else:
                load = Load(host, other, sid)
            stack.callback(load.close)
        page.goto(host+"/work/")
        message = page.get_by_label("메시지", exact=True)
        live = page.locator(".transcript article .markdown").last
        resume = page.get_by_role("button",name="이어서 작성",exact=True)
        whole = page.get_by_role("button",name="이어 쓴 답변 전체 보기",exact=True).last
        try:
            expect(message).to_be_enabled()
            page.locator('input[type=file][multiple]').first.set_input_files([
                dict(name=f"lab{i}.txt", mimeType="text/plain", buffer=value.encode())
                for i,value in enumerate(PROOF)])
            for i in range(3):
                expect(page.locator(".uploads .upload").filter(has_text=f"lab{i}.txt")).to_be_visible()
            message.fill("첨부 파일의 시험 항목 확인")
            page.get_by_role("button",name="전송",exact=True).click()
            for i in range(2):
                expect(live).to_have_text(PARTS[i],timeout=12000)
                page.evaluate("() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r())))")
                visible = live.inner_text()
                chats = c.get(LUNA+"/chats").json()
                path = LUNA+"/chats/"+chats[0]["id"]
                saved = c.get(path).json()["turns"][-1]["answer"]
                print("stage",i,"rendered",len(visible),"saved",len(saved),"calls",calls[:], flush=True)
                assert saved == PARTS[i] and visible == saved.rstrip()
                live.screenshot(path=ROOT/f"output/segment-{i}.png")
                if soak:
                    load.arm(i, other)
                start = monotonic()
                kill(proc)
                if i == 0:
                    control(writer, "-m", "immediate", "stop")
                    sleep(1)
                    control(replica,"promote")
                proc = launch(i+1)
                print("web ready",round(monotonic()-start,3),flush=True)
                expect(page.locator(".transcript article .markdown")).to_have_count(i+1, timeout=18000)
                expect(resume).to_be_enabled(timeout=18000)
                rows = c.get(path).json()["turns"]
                assert len(rows)==i+1 and rows[-1]["answer"]==saved
                print("refs",len(rows[-1]["refs"]), "status", rows[-1]["status"], flush=True)
                assert rows[-1]["status"]=="interrupted"
                print("resume visible",round(monotonic()-start,3),flush=True)
                resume.click()
            whole.click()
            combined = page.locator('dialog .markdown').last
            print("combined",len(combined.inner_text()),"targets",combined.locator(".inline-citation").count(), flush=True)
            rows = c.get(path).json()["turns"]
            assert [r["answer"] for r in rows]==PARTS and calls[:]==[1,1,1]
            expected = "".join(PARTS)
            sources = rows[0]["attachments"]
            assert len(sources)==3
            lookup = {r["id"]:r["name"] for r in c.get(LUNA+"/files").json()}
            assert combined.inner_text()==expected
            combined.screenshot(path=ROOT/"output/combined.png")
            def open_source(i, allowed):
                endpoint = LUNA + "/turns/" + rows[i]["id"] + f"/references/{(i+1)*2}"
                assert other.get(endpoint).status_code == 404
                with page.expect_response(lambda r: r.url.endswith(endpoint)) as event:
                    combined.locator(".inline-citation").nth(i).click()
                assert event.value.status in ((200,) if allowed else (403,404))
                dialog = page.get_by_role("dialog", name="출처 원문")
                proof = PROOF[int(lookup[sources[i]][3])]
                expect(dialog).to_contain_text(proof if allowed else "원문을 열 수 없습니다")
                if not allowed:
                    assert proof not in dialog.inner_text()
                dialog.get_by_role("button",name="원문 닫기").click()
                print("reference",i,event.value.status,flush=True)

            for i in range(3):
                open_source(i,True)
            if seconds:
                load.report()
                while monotonic()-load.started < seconds:
                    page.wait_for_timeout(min(30000, max(1, int((seconds+load.started-monotonic())*1000))))
                    load.report()
                    assert combined.inner_text()==expected
                    open_source(1,True)
                load.verify(other)
            for i in reversed(range(3)):
                c.put(LUNA+"/files/"+sources[i]+"/permission",json={"enabled":False}).raise_for_status()
                open_source(i,False)
            assert combined.inner_text()==expected
            assert [t["answer"] for t in c.get(path).json()["turns"]] == PARTS
            print("PASS recovered, joined, rechecked and revoked", flush=True)
        except Exception:
            print("state", page.locator("article").count(), page.locator(".markdown").count(),
                  "calls", calls[:], flush=True)
            page.screenshot(path=ROOT/"output/diagnostic.png")
            raise


if __name__ == "__main__":
    main()
