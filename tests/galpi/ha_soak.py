"""Browser traffic for the disposable HTTPS lab, using the actual web client."""
import json
from pathlib import Path
import re
import subprocess
from time import monotonic, sleep
import asyncio

from tests.core.test_app import Recorder
from tests.galpi.test_website import LUNA

ROOT = Path(__file__).resolve().parents[2]
ARMED, READ, WRITE = range(3)


class Counted(Recorder):
    def __init__(self, counts):
        super().__init__()
        self.counts = counts

    async def stream(self, inputs, *args):
        seq, = set(re.findall(r"load (\d+)", json.dumps(inputs)))
        with self.counts.get_lock():
            self.counts[int(seq)] += 1
        async for event, data in super().stream(inputs, *args):
            if event == "response":
                # The ordinal lets the final check catch a dropped report
                # replaced by a duplicate even when the call count matches.
                data = dict(data, usage=dict(input_tokens=11+int(seq), output_tokens=3))
            yield event, data


def disrupt(app, flags, index):
    async def wrapped(scope, receive, send):
        if b"x-soak" not in dict(scope["headers"]):
            return await app(scope, receive, send)
        if not flags[ARMED]:
            started = monotonic()

            async def timed(message):
                if message["type"] == "http.response.start":
                    elapsed = f"{1000*(monotonic()-started):.3f}".encode()
                    message["headers"].append((b"x-soak-server-ms", elapsed))
                await send(message)
            return await app(scope, receive, timed)
        if scope["method"] == "POST":
            if index == 1:  # second replacement, before admission
                flags[WRITE] = 1
                await asyncio.sleep(90)
                return

            async def hold(message):
                if message["type"] == "http.response.start":
                    assert message["status"] == 200
                    flags[WRITE] = 1
                    await asyncio.sleep(90)
                await send(message)
            return await app(scope, receive, hold)

        async def partial(message):
            if message["type"] == "http.response.start":
                message["headers"].append((b"x-soak-partial", b"1"))
            if message.get("body"):
                await send(dict(type="http.response.body", body=message["body"][:4], more_body=True))
                flags[READ] = 1
                await asyncio.sleep(90)
                return
            await send(message)
        await app(scope, receive, partial)
    return wrapped


def timings(stats):
    """Sanitized per-operation clocks. Never save receipts, IDs or request bodies."""
    samples = {}
    for mode, rows in stats.items():
        samples[mode] = []
        for row in rows:
            sample = {k: row[k] for k in ("start", "ms", "attempts")}
            if row["attempts"] == 1 and row["ok"]:
                # Server clock ends at ASGI response.start, not at completion
                # of the stream. Browser and server clocks need no common epoch.
                sample.update(before=row["sent"]-row["start"], server=row["server"],
                              fetch=row["received"]-row["sent"], after=row["ms"]+row["start"]-row["received"])
                if mode == "read":
                    sample["blob"] = row["verified"]-row["received"]
                else:
                    sample["first"] = row["first"]-row["start"]
            samples[mode].append({k: round(v, 3) for k, v in sample.items()})
    return samples


class BrowserLoad:
    def __init__(self, browser, host, account, sid, seconds, flags, counts, *, client=ROOT):
        self.flags, self.counts = flags, counts
        self.owner = "@account-" + account.headers["X-Galpi-Workspace"]
        self.context = browser.new_context(ignore_https_errors=True)
        self.context.add_cookies([dict(name=k,value=v,url=host,secure=True) for k,v in account.cookies.items()])
        self.tab = self.context.new_page()
        self.tab.route(host+"/soak", lambda route: route.fulfill(content_type="text/html", body="<title>Load</title>"))
        self.tab.goto(host+"/soak")
        source = subprocess.check_output(["node", "-e",
            "const contents=\"export * from './web/turnStream.ts'; export {composerDrafts} from './web/composerDraft.ts'\";"
            "process.stdout.write(require('esbuild').buildSync({stdin:{contents,resolveDir:process.argv[1]},"
            "bundle:true,globalName:'app',write:false}).outputFiles[0].text)",str(client)], cwd=ROOT, text=True)
        self.tab.add_script_tag(content=source)
        self.params = dict(api=LUNA, sid=sid, workspace=account.headers["X-Galpi-Workspace"])
        if seconds is not None:
            self.begin(seconds)

    def begin(self, seconds):
        self.started = monotonic()
        self.timed = bool(seconds)
        self.tab.evaluate(Path(__file__).with_suffix(".js").read_text(), dict(self.params, seconds=seconds))

    def arm(self, stage, account):
        self.flags[:] = [1,0,0]
        self.wait_for_cut(stage, account)

    def wait_for_cut(self, stage, account):
        limit = monotonic()+12
        while not self.flags[READ] or not self.flags[WRITE]:
            assert monotonic()<limit, self.flags[:]
            sleep(.05)
        self.flags[ARMED] = 0
        n = self.tab.evaluate("stats.write.length")+1
        # Response headers can be ready while generation is still running.
        # Hold them until the independent DB read confirms completion.
        while True:
            with account.app.db() as db:
                row = db.execute("SELECT status FROM turns WHERE owner=? AND question=?",
                                 (self.owner, f"load {n}")).fetchone()
            if stage == 1:
                assert not row and self.counts[n] == 0
                break
            if row and row[0] == "completed":
                assert self.counts[n] == 1
                break
            assert monotonic() < limit
            sleep(.05)
        print("disconnect at stage",stage,"write",n,"model calls",self.counts[n],flush=True)

    def report(self):
        print("browser load",round(monotonic()-self.started,1),
              self.tab.evaluate("Object.values(stats).map(a=>[a.length,a.filter(x=>!x.ok).length])"),flush=True)

    def close(self):
        self.context.close()

    def verify(self, account, *, paired=None):
        if self.timed:
            print("duration ms",self.tab.evaluate("finished"),flush=True)
        stats = self.tab.evaluate("stats")
        samples = timings(stats)
        name = "load-latency" if paired is None else "load-paired-" + paired
        (ROOT/"output"/(name+".json")).write_text(json.dumps(samples, separators=(",", ":")))
        for mode, rows in stats.items():
            times = sorted(r["ms"] for r in rows)
            recovered = [r for r in rows if r["attempts"]>1]
            print(mode,len(rows),"attempts",sum(r["attempts"] for r in rows),
                  "p95 ms",round(times[int(.95*len(times))],1),"retries",
                  [(r["attempts"],r["headers"],round(r["ms"])) for r in recovered],
                  "failed",sum(not r["ok"] for r in rows),flush=True)
            assert (len(recovered)>=2 if self.timed else not recovered) and all(r["ok"] for r in rows)
            stable = [s for s in samples[mode] if s["attempts"] == 1]
            if stable:
                print(mode, "single attempt p95 ms", {k: round(sorted(s[k] for s in stable)[int(.95*len(stable))], 1)
                      for k in stable[0] if k not in ("start", "attempts")}, flush=True)
        n = len(stats["write"])
        for i, r in enumerate(stats["write"],1):
            turn, = account.get(LUNA+"/chats/"+r["chat"]).json()["turns"]
            assert turn["id"]==r["turn"] and turn["question"]==f"load {i}"
            assert turn["status"]=="completed" and turn["answer"]=="기본 응답"
        with account.app.db() as db:
            for table in ("chats","turns"):
                assert db.execute(f"SELECT count(*) FROM {table} WHERE owner=?", (self.owner,)).fetchone()[0]==n
            usage = db.execute("""SELECT sum(calls),sum(input_tokens),sum(output_tokens),
                                  sum(total_tokens),sum(missing_usage)
                                  FROM galpi_model_usage WHERE account_id=?""",
                               (self.owner.removeprefix("@account-"),)).fetchone()
            assert not db.execute("SELECT 1 FROM settings WHERE name LIKE 'usage.attempt.%'").fetchone()
        print("reopened",n,"chats and turns",n,"provider calls",sum(self.counts[:]),
              "monthly calls/input/output/total/unreported",list(map(int,usage)),flush=True)
        assert self.counts[1:n+1]==[1]*n and sum(self.counts[:])==n
        inputs = 11*n + n*(n+1)//2
        assert tuple(usage) == (n, inputs, 3*n, inputs+3*n, 0)
        return samples
