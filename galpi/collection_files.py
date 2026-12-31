"""Collection ingestion runs in worker threads before the receipt write lock."""
from fastapi import HTTPException

from .backend import materials
from .backend.extraction import ExtractionBusy


class Busy(HTTPException):
    def __init__(self):
        super().__init__(429, "collection_busy", headers={"Retry-After": "2"})


def ingest(*args, **kwargs):
    # A burst of small submissions should wait briefly for a parser, never
    # increase parser concurrency or rerun a reservation after an ambiguous write.
    try:
        return materials.ingest(*args, office_wait=0.75, **kwargs)
    except ExtractionBusy:
        raise Busy() from None


def shutting_down(exc):
    # ThreadPoolExecutor rejects work during loop/interpreter shutdown. This
    # is neither malformed content nor a failed attempt to render the report.
    return isinstance(exc, RuntimeError) and str(exc) in (
        "cannot schedule new futures after shutdown",
        "cannot schedule new futures after interpreter shutdown",
        "Executor shutdown has been called",
    )
