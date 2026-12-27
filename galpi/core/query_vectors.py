"""Bounded, per-index reuse of exact local query vectors. Never cache source hits."""
from hashlib import sha256
from threading import Lock
from time import monotonic

from galpi.backend import embeddings, materials
from . import nemotron

try:
    import resource
except ImportError:  # Windows
    resource = None


def _major_faults():
    # Per-thread only: a different account's concurrent requests or the
    # background indexer must not get counted as part of this computation.
    if resource is not None and hasattr(resource, "RUSAGE_THREAD"):
        try:
            return resource.getrusage(resource.RUSAGE_THREAD).ru_majflt
        except (OSError, ValueError):
            pass
    return None


class QueryVectors:
    limit = 64
    lifetime = 120

    def __init__(self):
        self._entries = {}
        self.skill_vectors = {}  # Pinned title/description embeddings, no hits or text.
        self.passage_vectors = {}  # Authorized asset + digest only, guarded by query_slot.
        self._lock = Lock()

    def _lookup(self, key):
        with self._lock:
            now = monotonic()
            while self._entries:
                oldest = next(iter(self._entries))
                if self._entries[oldest][0] > now:
                    break
                del self._entries[oldest]
            found = self._entries.get(key)
            return found[1].copy() if found is not None else None

    def get(self, scope, query, timing, index):
        # The backend is selected per request. Only the pinned local encoder
        # can populate this cache. Scope includes owner, workspace, destination
        # and personalization epoch. Never retain the raw question here.
        if embeddings.local_backend.get() != (nemotron.CONTRACT, nemotron.load):
            with index.foreground(None):
                return materials.embed([query], "query")[0]
        key = (scope, sha256(query.encode()).digest())
        start = monotonic()
        vector = self._lookup(key)
        if vector is not None:
            timing["queryCacheHit"] = True
            return vector
        timing["queryModelCold"] = not nemotron.load.cache_info().currsize
        with index.foreground(None), embeddings.query_slot():
            timing["queryQueueSeconds"] = round(monotonic() - start, 4)
            # An identical foreground request may have finished while waiting.
            vector = self._lookup(key)
            if vector is not None:
                timing["queryCacheHit"] = True
                return vector
            timing["queryCacheHit"] = False
            faults = _major_faults()
            start = monotonic()
            try:
                vector = materials.embed([query], "query")[0]
            finally:
                timing["queryEncodeSeconds"] = round(monotonic() - start, 4)
                after = _major_faults()
                if faults is not None and after is not None:
                    timing["queryMajorFaults"] = after - faults
            if vector is not None:
                with self._lock:
                    if len(self._entries) >= self.limit:
                        del self._entries[next(iter(self._entries))]
                    self._entries[key] = (monotonic() + self.lifetime, vector.copy())
            return vector
