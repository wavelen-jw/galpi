"""Paired loopback Chromium measurements on the same synchronous PostgreSQL pair.

Use trusted local revisions only. Each worker imports its own product code.
Both use this checkout's driver, fixture, identities and accounting assertions.
"""
import argparse
from collections import Counter
from contextlib import ExitStack, chdir
from contextvars import ContextVar
from io import BytesIO
import json
import multiprocessing
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tarfile
from time import monotonic, sleep
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def product(folder, rev, *, screens):
    if not rev:
        return ROOT
    if not re.fullmatch("[0-9a-f]{7,40}", rev):
        raise ValueError("expected_local_commit_hash")
    files = ["galpi", "web"]
    if screens:
        files.extend(["vite.config.mjs", "index.html", "package.json", "tsconfig.json", "public"])
    archive = subprocess.check_output(["git", "archive", "--format=tar", rev, *files], cwd=ROOT)
    path = folder/"version"
    with tarfile.open(fileobj=BytesIO(archive)) as tar:
        tar.extractall(path, filter="data")
    if screens:
        # Build the full foreground UI from this exact revision. Reuse the
        # installed dependencies and SDK without fetching anything.
        vite = subprocess.check_output(["node", "-p", "require.resolve('vite/package.json')"],
                                       cwd=ROOT, text=True).strip()
        modules = Path(vite).parents[1]
        (path / "node_modules").symlink_to(modules)
        (path / ".onedit").symlink_to(ROOT / ".onedit")
        subprocess.run([modules / ".bin/vite", "build", "--base=/work/", "--configLoader", "native"],
                       cwd=path, stdout=subprocess.DEVNULL, check=True)
    return path


def profile(stack):
    """Optional in-process probes. No SQL, file paths, identities or content."""
    import psycopg
    from galpi import model_usage, website
    from galpi.backend import api, postgres
    from tests.galpi import ha_soak

    current = ContextVar("probe", default=None)
    disrupt = ha_soak.disrupt
    output = stack.enter_context(open("profile.jsonl", "x", buffering=1))

    def observe(app, flags, index):
        target = disrupt(app, flags, index)

        async def sampled(scope, receive, send):
            if b"x-soak" not in dict(scope["headers"]):
                return await target(scope, receive, send)
            times = Counter()
            token = current.set(times)
            try:
                await target(scope, receive, send)
            finally:
                current.reset(token)
                print(json.dumps([scope["method"], times]), file=output)
        return sampled

    def measure(obj, name):
        fn = getattr(obj, name)

        def timed(*args, **kw):
            times = current.get()
            if times is None:
                return fn(*args, **kw)
            start = monotonic()
            try:
                return fn(*args, **kw)
            finally:
                times[name+"Ms"] += 1000*(monotonic()-start)
                times[name] += 1

        # _settle has no implicit receiver, unlike the other attempt methods.
        wrapper = staticmethod(timed) if isinstance(vars(obj).get(name), staticmethod) else timed
        stack.enter_context(patch.object(obj, name, wrapper))

    stack.enter_context(patch.object(ha_soak, "disrupt", observe))
    measure(postgres, "postgres")
    measure(postgres.Session, "thread_scope" if hasattr(postgres.Session, "thread_scope") else "scope")
    measure(psycopg.Connection, "wait")
    measure(website.Site, "who")
    measure(api, "attachment_response")
    measure(os, "fsync")
    if hasattr(model_usage, "Attempts"):
        for name in ("start", "complete", "_preserve", "_settle"):
            measure(model_usage.Attempts, name)


def worker(folder, version, host, port, ready, flags, counts, calls, index, probes):
    os.chdir(folder)
    sys.path.insert(0, str(version))
    os.environ["GALPI_ONEDIT_HOST_ORIGIN"] = host
    import galpi
    from tests.galpi.ha_browser import serve
    assert Path(galpi.__file__).resolve().parent == version/"galpi"
    with ExitStack() as stack:
        if probes:
            profile(stack)
        serve(port, index, calls, ready, soak=(flags, counts))


class Arm:
    def __init__(self, stack, browser, ctx, folder, version, invite, args):
        from tests.galpi.ha_browser import TestClient, Recorder, register, server, upload
        from tests.galpi.ha_soak import BrowserLoad

        self.stack, self.ctx = stack, ctx
        self.folder, self.version, self.probes = folder, version, args.profile
        self.flags = ctx.RawArray("i", 3)
        self.counts = ctx.Array("i", (args.seconds or args.rounds)+1)
        self.calls = ctx.Array("i", 3)
        self.screen = None
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.host = f"https://127.0.0.1:{self.port}"
        with chdir(folder), patch.dict(os.environ, GALPI_ONEDIT_HOST_ORIGIN=self.host):
            app = server(Recorder())

            def member():
                client = TestClient(app, base_url=self.host, headers={"Origin": self.host})
                stack.callback(client.close)
                client.invite = invite
                return client

            self.account = member()
            if args.screens:
                from tests.galpi.ha_screen import RecoveryScreen, member_page
                owner = member()
                register(owner)
                register(self.account, "other@example.org")
                context, page = member_page(browser, self.host, owner)
                stack.callback(context.close)
                self.screen = RecoveryScreen(page, self.host, owner, self.account, self.calls,
                                             ROOT/"output"/("paired-"+folder.name), folder.name)
            else:
                register(self.account)
            sid = upload(self.account, "traffic.txt", "load fixture")
        self.launch(0)
        assert self.ready.wait(45), "web startup"
        self.load = BrowserLoad(browser, self.host, self.account, sid, None, self.flags, self.counts, client=version)
        stack.callback(self.load.close)

    def launch(self, index):
        from tests.galpi.ha_browser import kill
        self.ready = self.ctx.Event()
        self.proc = self.ctx.Process(target=worker, args=(
            self.folder, self.version, self.host, self.port, self.ready, self.flags, self.counts,
            self.calls, index, self.probes))
        self.proc.start()
        self.stack.callback(kill, self.proc)


def timed(clients, seconds, writer, replica):
    from tests.galpi.ha_browser import control, kill

    screens = [arm.screen for arm in clients if arm.screen is not None]
    for screen in screens:
        screen.send()
    for stage in (0, 1):
        # Arm both workers before waiting for either. Hold both replies until
        # each independent check finds the same dispatch and persistence state.
        if screens:
            for screen in screens:
                screen.checkpoint(stage)
        else:
            clients[0].load.tab.wait_for_timeout(1000 if not stage else 8000)
        for arm in clients:
            arm.flags[:] = [1, 0, 0]
        for arm in clients:
            arm.load.wait_for_cut(stage, arm.account)
        start = monotonic()
        for arm in clients:
            kill(arm.proc)
        if not stage:
            control(writer, "-m", "immediate", "stop")
            sleep(1)
            control(replica, "promote")
        for arm in clients[::(-1 if stage else 1)]:
            arm.launch(stage+1)
        for arm in clients:
            assert arm.ready.wait(45), "web restart"
        for screen in screens:
            screen.resume(stage, start)
    for screen in screens:
        screen.join()
    end = clients[-1].load.started + seconds
    while monotonic() < end:
        clients[0].load.tab.wait_for_timeout(max(1, min(30000, int((end-monotonic())*1000))))
        for arm in clients:
            arm.load.report()
        for screen in screens:
            screen.recheck()


def quantiles(values):
    ordered = sorted(values)
    return [round(ordered[int(p*len(ordered))], 2) for p in (.5, .95)]


def report(folder, samples, probes):
    by_mode = {"read alone": [r for i,r in enumerate(samples["read"]) if i%3 != 1],
               "read after POST": samples["read"][1::3], "write": samples["write"]}
    for mode, rows in by_mode.items():
        print(folder.name, mode, "n", len(rows), "p50/p95 ms",
              {k:quantiles([r[k] for r in rows]) for k in rows[0] if k not in ("start","attempts")}, flush=True)
    if probes:
        events = [json.loads(line) for line in (folder/"profile.jsonl").read_text().splitlines()]
        for method, mode in (("GET", "read"), ("POST", "write")):
            rows = [r for m,r in events if m==method]
            assert len(rows) == len(samples[mode]), "incomplete probe sample"
            print(folder.name, method, "probes p50/p95", {
                k:quantiles([r.get(k,0) for r in rows]) for k in sorted(set().union(*rows))}, flush=True)


def main():
    from scripts.galpi_eval_store import isolated_host, provision
    from scripts.galpi_pg_failover_check import clone, pair
    from tests.galpi.ha_browser import new_access_codes, sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline")
    parser.add_argument("candidate", nargs="?", help="defaults to the working tree")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rounds", type=int, default=120, help="alternate AB and BA with a GET 30 ms after POST")
    mode.add_argument("--seconds", type=int, help="concurrent normal browser load with two web cuts and promotion")
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--screens", action="store_true",
                        help="also compare the two built chat UIs, interrupted answers and citations")
    args = parser.parse_args()
    if args.rounds < 2 or args.rounds % 2:
        parser.error("use an even number of rounds")
    if args.seconds is not None and (args.seconds < 45 or args.profile):
        parser.error("timed runs need at least 45 seconds without probes")
    if args.screens and not args.seconds:
        parser.error("screens require a timed run")
    root = isolated_host()
    (ROOT / "output").mkdir(exist_ok=True)
    ctx = multiprocessing.get_context("spawn")
    os.environ.update(CHATNEXT_EMBEDDING="lexical", GALPI_TOOL_BUNDLES="0",
                      GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.galpi.test")
    arms = {}
    for tag, rev in (("before", args.baseline), ("after", args.candidate)):
        folder = root/tag
        folder.mkdir()
        config, codes = new_access_codes()
        version = product(folder, rev, screens=args.screens)
        arms[folder] = version, codes["invite"]
        with chdir(folder):
            Path("dist").symlink_to((version if args.screens else ROOT)/"dist")
            Path("access.json").write_text(json.dumps(config))
            Path("archive.json").write_text("[]")
            subprocess.run(["openssl","req","-newkey","rsa:2048","-nodes","-x509","-days","1",
                            "-subj","/CN=127.0.0.1","-keyout","k.pem","-out","c.pem"],
                           check=True, stderr=subprocess.DEVNULL)
            provision(folder/"work")
    writer, replica = root/"writer", root/"replica"
    with ExitStack() as stack:
        clone(stack, root, writer, standby=False)
        pair(stack, writer, replica)
        os.environ["PGHOST"] = f"{writer},{replica}"
        pw = stack.enter_context(sync_playwright())
        shell = os.getenv("GALPI_TEST_CHROMIUM")
        browser = pw.chromium.launch(executable_path=shell, channel=None if shell else "chrome", args=[
            "--no-proxy-server", "--disable-background-networking", "--disable-extensions", "--disable-gpu"])
        stack.callback(browser.close)
        print("Chromium", browser.version, args.baseline, args.candidate or "working-tree", flush=True)
        clients = [Arm(stack, browser, ctx, folder, version, invite, args)
                   for folder, (version, invite) in arms.items()]
        for arm in clients:
            arm.load.begin(args.seconds or 0)
        if args.seconds:
            timed(clients, args.seconds, writer, replica)
        else:
            for i in range(args.rounds):
                for arm in clients[::(-1 if i%2 else 1)]:
                    arm.load.tab.evaluate("round()")
                if i%20 == 19:
                    print("paired rounds", i+1, flush=True)
        for arm in clients:
            with chdir(arm.folder):
                print(arm.folder.name, flush=True)
                samples = arm.load.verify(arm.account, paired=arm.folder.name)
                if arm.screen:
                    arm.screen.revoke()
                if not args.seconds:
                    assert len(samples["write"]) == args.rounds and len(samples["read"]) == args.rounds*3
                    report(arm.folder, samples, args.profile)
        print("PASS paired Chromium", flush=True)


if __name__ == "__main__":
    main()
