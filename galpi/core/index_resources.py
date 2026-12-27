"""CPU budget for the local, single background writer. Never pin the ASGI thread."""

import os
from importlib import import_module
from importlib.util import find_spec

from galpi.backend.embeddings import batch_size


def cpu_budget(allowed):
    explicit = os.getenv("GALPI_INDEX_CPUS", "").strip()
    if explicit:
        cpus = {int(i) for i in explicit.split(",")}
        if not cpus <= set(allowed):
            raise ValueError("index_cpu_unavailable")
        return cpus
    # Leave at least half of small machines, and normally three quarters, free.
    count = min(max(1, len(allowed) // 2), max(2, len(allowed) // 4))
    return set(sorted(allowed)[-count:])


def configure():
    allowed = (
        os.sched_getaffinity(0)
        if hasattr(os, "sched_getaffinity")
        else set(range(os.cpu_count() or 1))
    )
    cpus = cpu_budget(allowed)
    if hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(0, cpus)
    if os.getenv("CHATNEXT_EMBED_DEVICE") == "api" or find_spec("torch") is None:
        # Lightweight backends may have no PyTorch runtime. The actual
        # Nemotron loader still checks its runtime and all pinned assets.
        return sorted(cpus)
    torch = import_module("torch")

    # New OpenMP threads inherit this worker's CPU mask. Don't change the
    # process environment or CPU affinity of an unrelated request.
    torch.set_num_threads(len(cpus))
    return sorted(cpus)


def quantum(cuda):
    # One forward pass is the longest uninterruptible unit. CUDA keeps the
    # configured larger batches; small CPU hosts yield earlier to search.
    configured = int(os.getenv("GALPI_INDEX_BATCH", "8" if cuda else "2"))
    if configured < 1:
        raise ValueError("invalid_index_batch")
    return min(batch_size(), configured)


def file_quantum(batch, cpus):
    # On larger, quiet CPU hosts amortize inference overhead without ever
    # borrowing a core outside the writer's budget or overriding a fixed cap.
    if (
        batch == 2
        and len(cpus) >= 4
        and not os.getenv("GALPI_INDEX_BATCH")
        and hasattr(os, "getloadavg")
        and os.getloadavg()[0] < len(cpus)
    ):
        return min(4, batch_size())
    return batch
