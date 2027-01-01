"""Optional, aggregate-only diagnostics for the disposable Chrome capacity lab."""
import asyncio
from collections import defaultdict
from contextlib import contextmanager
import json
from math import ceil
import os
from pathlib import Path
from threading import Event, Thread, get_ident
from time import monotonic

from scripts.qa_memory import current_group, pressure, user_slice


def distribution(times):
    values = sorted(times)
    if not values:
        return None
    n = len(values)
    return dict(n=n, sum=round(sum(values), 2), p50=round(values[(n-1)//2], 2),
                p95=round(values[ceil(.95*n)-1], 2), maximum=round(values[-1], 2))


def browser_timings(rows):
    # Only uninterrupted requests have a meaningful single header response.
    ordinary = [r for r in rows if r["ok"] and r["attempts"] == 1 and r["headers"] == 1]
    return dict(to_headers=distribution(r["received"]-r["sent"] for r in ordinary),
                in_web=distribution(r["server"] for r in ordinary),
                outside_web=distribution(r["received"]-r["sent"]-r["server"] for r in ordinary),
                after_headers=distribution(r["start"]+r["ms"]-r["received"] for r in ordinary),
                windows=[distribution(r["ms"] for r in ordinary if start <= r["start"] < start+30000)
                         for start in range(0, int(max(r["start"] for r in rows))+1, 30000)])


class WebTimings:
    """Instrument only this lab's spawned server, never record SQL or parameters."""

    def __init__(self, site, number):
        from galpi.backend.postgres import Session
        from galpi.core.engine import Run
        self.number = number
        self.window = defaultdict(list)
        self.thread = get_ident()
        self.active = False
        self.track(site, "who")
        self.track(Run, "__init__")
        for method in ("_write", "execute", "thread_scope", "release_scope", "commit"):
            self.track(Session, method)

    def track(self, target, name):
        original = getattr(target, name)

        def timed(*args, **kwargs):
            start = monotonic()
            try:
                return original(*args, **kwargs)
            finally:
                key = name if get_ident() == self.thread else name + "_worker"
                self.window[key].append((monotonic()-start)*1000)
        setattr(target, name, timed)

    def start(self):
        if self.active:
            return
        self.active = True
        loop = asyncio.get_running_loop()
        last = loop.time()
        start = last

        def tick():
            nonlocal last, start
            now = loop.time()
            self.window["loop_lag"].append(max(0., (now-last-.025)*1000))
            last = now
            if now-start >= 10:
                window, self.window = self.window, defaultdict(list)
                print("web sample", json.dumps(dict(server=self.number,
                      ms={k: distribution(v) for k,v in window.items()})), flush=True)
                start = now
            loop.call_later(.025, tick)
        loop.call_later(.025, tick)


def _pss(scope, servers):
    # Sum proportional resident memory inside this transient QA scope only.
    mib = defaultdict(float)
    for pid in (scope / "cgroup.procs").read_text().split():
        proc = Path("/proc") / pid
        try:
            name = (proc / "comm").read_text().strip()
            if int(pid) in servers:
                kind = "web"
            elif name.startswith("postgres"):
                kind = "db"
            elif name.startswith("chrome"):
                kind = "chrome"
            else:
                kind = "harness"
            for line in (proc / "smaps_rollup").read_text().splitlines():
                if line.startswith("Pss:"):
                    mib[kind] += int(line.split()[1])/1024
                    break
        except (OSError, ValueError):
            continue  # short-lived helpers and processes at the switch
    return {k: round(v, 1) for k,v in mib.items()}


@contextmanager
def sampling(servers):
    scope, parent = current_group(), user_slice()
    if not scope or not parent or not scope.name.startswith("run-") or not scope.name.endswith(".scope"):
        raise RuntimeError("profile requires a private QA systemd scope")
    if str(os.getpid()) not in (scope / "cgroup.procs").read_text().split():
        raise RuntimeError("wrong QA scope")
    start = monotonic()
    stop = Event()

    def sample():
        while not stop.is_set():
            try:
                psi = {k: pressure(path) for k,path in (
                    ("host",Path("/proc/pressure/memory")), ("user",parent / "memory.pressure"),
                    ("scope",scope / "memory.pressure"))}
                events = dict(line.split() for line in (scope / "memory.events").read_text().splitlines())
                cpu = dict(line.split() for line in (scope / "cpu.stat").read_text().splitlines())
                info = dict(cpu_us=int(cpu["usage_usec"]), throttled_us=int(cpu.get("throttled_usec", 0)),
                            t=round(monotonic()-start, 2), pressure=psi,
                            mib=round(int((scope / "memory.current").read_text())/1048576, 1),
                            high=int(events["high"]), oom=int(events["oom"]), pss=_pss(scope, servers))
                print("memory sample", json.dumps(info), flush=True)
            except OSError:
                print("memory sample unavailable", flush=True)
            stop.wait(10)

    thread = Thread(target=sample, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(3)
