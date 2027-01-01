"""Per-process admission, graceful shutdown and opt-in role separation."""
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import logging
import os
from pathlib import Path
import time

from starlette.responses import Response

from .document_workers import DocumentWorkers

log = logging.getLogger(__name__)
PROBES = frozenset(("/health/startup", "/health/live", "/health/ready", "/health/scheduler"))
PROBE_TIMEOUT = 2
ELECTION_INTERVAL = 3


class Node:
    def __init__(self, store):
        self.store = store
        self.role = os.getenv("GALPI_ROLE", "all")
        if self.role not in ("all", "web", "worker", "scheduler"):
            raise ValueError("invalid_galpi_role")
        self.web = self.role in ("all", "web")
        self.worker = self.role in ("all", "worker")
        self.scheduler = self.role in ("all", "scheduler")
        self.grace = int(os.getenv("GALPI_SHUTDOWN_GRACE", "15"))
        if not 0 <= self.grace <= 300:
            raise ValueError("invalid_shutdown_grace")
        self.marker = os.getenv("GALPI_DRAIN_FILE")
        if self.marker and not Path(self.marker).is_absolute():
            raise ValueError("absolute_drain_path_required")
        self.started = self.closing = self.leader = False
        self._probe = None
        self._checked = float("-inf")
        self._ok = False
        self.documents = DocumentWorkers(self.draining) if self.worker else None

    def draining(self):
        # Local per-instance preStop signal. No public state-changing endpoint.
        if self.marker and not self.closing:
            try:
                os.lstat(self.marker)
            except FileNotFoundError:
                pass
            except OSError:
                self.closing = True
            else:
                self.closing = True
        return self.closing

    async def _check(self):
        try:
            await asyncio.to_thread(self.store.check_ready)
        except Exception:
            self._ok = False
        else:
            self._ok = True
        self._checked = time.monotonic()

    async def ready(self):
        if not self.started or self.draining():
            return False
        # A slow volume or saturated pool must not build a queue of probe threads.
        if time.monotonic() - self._checked >= 1:
            if self._probe is None or self._probe.done():
                self._probe = asyncio.create_task(self._check())
            try:
                await asyncio.wait_for(asyncio.shield(self._probe), PROBE_TIMEOUT)
            except TimeoutError:
                return False
        return self._ok and not self.draining()

    async def reject_or_probe(self, scope):
        if scope["type"] == "http" and scope["path"] in PROBES:
            if scope["method"] not in ("GET", "HEAD"):
                return Response(status_code=405, headers={"Allow": "GET, HEAD", "Cache-Control": "no-store"})
            path = scope["path"]
            if path == "/health/ready":
                ok = await self.ready()
            elif path == "/health/scheduler":
                ok = self.started and self.leader and not self.draining()
            else:
                ok = path == "/health/live" or self.started
            return Response(status_code=200 if ok else 503, headers={"Cache-Control": "no-store"})
        if not self.web or self.draining():
            return Response(status_code=503, headers={"Cache-Control": "no-store"})
        return None

    @asynccontextmanager
    async def running(self, site):
        from . import collection_compile, collection_report, weekly_comparison
        stop = asyncio.Event()
        self._checked = float("-inf")
        self._probe = None
        self.closing = False
        async with AsyncExitStack() as stack:
            if site.accounts and self.worker:
                await stack.enter_async_context(weekly_comparison.attached(self.store, limits=self.documents))
                await stack.enter_async_context(collection_compile.attached(site.work.state.onedit, limits=self.documents))
                await stack.enter_async_context(collection_report.attached(site.work.state.onedit, limits=self.documents))
            supervisor = None
            if self.scheduler and site.accounts:
                supervisor = asyncio.create_task(self._supervise(site, stop))
            self.started = True
            try:
                yield
            finally:
                self.closing = True
                stop.set()
                if site.accounts and self.web:
                    # Wait before closing the history index, lease watcher and usage writer.
                    await site.work.state.drain_generations()
                if supervisor:
                    await supervisor
                self.started = False

    async def _supervise(self, site, stop):
        while not stop.is_set() and not self.draining():
            try:
                async with elected(self.store) as connection:
                    if connection is not None and not stop.is_set() and not self.draining():
                        async with scheduled(site):
                            self.leader = True
                            try:
                                while not await paused(stop) and not self.draining():
                                    if not await asyncio.wait_for(asyncio.to_thread(
                                        writer_alive, connection
                                    ), PROBE_TIMEOUT):
                                        break
                            finally:
                                self.leader = False
            except Exception as exc:
                log.warning("Scheduler unavailable (%s)", type(exc).__name__)
            await paused(stop)


def writer_alive(connection):
    return connection.execute(
        "SELECT NOT pg_is_in_recovery() AND current_setting('transaction_read_only')='off'"
    ).fetchone()[0]


async def paused(stop):
    try:
        await asyncio.wait_for(stop.wait(), ELECTION_INTERVAL)
        return True
    except TimeoutError:
        return False


@asynccontextmanager
async def elected(store):
    # Keep the session lock until all of this leader's loops have exited.
    manager = store.scheduler_lock()
    connection = await asyncio.to_thread(manager.__enter__)
    try:
        yield connection
    finally:
        await asyncio.to_thread(manager.__exit__, None, None, None)


@asynccontextmanager
async def scheduled(site):
    from . import card_nightly, collection_weekly
    async with AsyncExitStack() as stack:
        if hasattr(site.legacy.state, "maintenance"):
            await stack.enter_async_context(site.legacy.state.maintenance())
        await stack.enter_async_context(site.work.state.maintenance())
        await stack.enter_async_context(card_nightly.attached(site.work, enabled=True))
        await stack.enter_async_context(site.daily.attached())
        await stack.enter_async_context(site.work.state.collection_mail.attached())
        await stack.enter_async_context(collection_weekly.attached(site.work))
        yield
