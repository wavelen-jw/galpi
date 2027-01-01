"""Process-local limits for background document jobs, before taking a DB lease."""
import asyncio
from contextlib import asynccontextmanager
import os

QUEUES = frozenset(("ocr", "compile", "report", "comparison"))


def _limit(name, maximum, default):
    value = os.getenv(name)
    if value is None:
        return default
    if not (1 <= len(value) <= 3 and value.isascii() and value.isdecimal()
            and 1 <= int(value) <= maximum):
        raise ValueError(f"{name} must be between 1 and {maximum}")
    return int(value)


class DocumentWorkers:
    def __init__(self, draining=lambda: False):
        names = os.getenv("GALPI_WORKER_QUEUES")
        self.queues = QUEUES if names is None else frozenset(item.strip() for item in names.split(","))
        if not self.queues <= QUEUES:
            raise ValueError("invalid GALPI_WORKER_QUEUES")
        self.batch = _limit("GALPI_WORKER_BATCH", 256, None)
        self._slots = asyncio.Semaphore(_limit("GALPI_WORKER_SLOTS", len(QUEUES), len(QUEUES)))
        self.draining = draining

    @asynccontextmanager
    async def slot(self, stop=None):
        def stopped():
            return self.draining() or (stop is not None and stop.is_set())

        if not self._slots.locked():
            async with self._slots:
                yield not stopped()
            return

        # There is at most one waiter per queue, holding neither a DB
        # connection nor a lease. Preserve FIFO order across stop checks.
        waiter = asyncio.create_task(self._slots.acquire())
        try:
            while not waiter.done() and not stopped():
                await asyncio.wait((waiter,), timeout=.25)
            yield waiter.done() and not waiter.cancelled() and not stopped()
        finally:
            if not waiter.done():
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
            if not waiter.cancelled() and waiter.result():
                self._slots.release()


class Batch:
    """Read a bounded page in stable order without blocking behind a busy first job."""

    def __init__(self, limit=None):
        self.limit = limit
        self._through = None
        self._after = ()

    def params(self, through, initial=(-(2**63), 0)):
        # Freeze the upper bound for one pass. Even a continuous stream of new
        # submissions must not keep a deferred or recently unlocked job waiting.
        if self._through is None:
            self._through = through
            self._after = initial
        return self._through, *self._after, self.limit

    def advance(self, rows, key=lambda row: row[-2:]):
        if len(rows) == self.limit:
            self._after = key(rows[-1])
        else:
            self._through = None
