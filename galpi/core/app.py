"""Private ASGI entry point for an explicitly supplied provider and dedicated store."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from types import FunctionType

from galpi.backend import api
from galpi.backend.compaction import policy
from galpi.backend.store import digest


def _context_settings(provider):
    caps, _, _ = policy(provider)
    return dict(window=caps.window, output=caps.output, mode="originals",
                exact_count=caps.exact_count, native=False, summary=False,
                opaque=False, threshold=None)


def _private_store(root: Path, provider_key: str, marker_name=".astra-agent") -> Path:
    # Store() performs migrations and bind_destination() can revoke grants. Verify
    # ownership before invoking either method, even on an accidental restart.
    if root.is_symlink():
        raise ValueError("private_data_directory_required")
    root = root.resolve()
    public = (Path.cwd() / "dist").resolve()
    built_ui = (Path(api.__file__).resolve().parents[2] / "dist").resolve()
    if root.is_relative_to(public) or root.is_relative_to(built_ui):
        raise ValueError("private_data_directory_required")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    stat = root.stat()
    if stat.st_uid != os.geteuid() or stat.st_mode & 0o077:
        raise ValueError("private_data_directory_required")
    if marker_name not in {".astra-agent", ".galpi"}:
        raise ValueError("unknown_store")
    marker = root / marker_name
    binding = digest(provider_key.encode()) + "\n"
    if not any(root.iterdir()):
        with marker.open("x", encoding="ascii") as handle:
            handle.write(binding)
    else:
        if marker.is_symlink() or not marker.is_file() or marker.read_text() != binding:
            raise ValueError("unrecognized_store_or_provider")
        for entry in root.iterdir():
            if entry.is_symlink() or (entry.is_file() and entry.stat().st_nlink != 1):
                raise ValueError("linked_store_entry")
    return root


def create_app(root: str | Path, provider, *, generator=None, upload=None, marker=".astra-agent"):
    """Reuse the authenticated UI/API without changing any Chat Next process globals."""
    from .engine import generate
    from .nemotron import EmbeddingScope

    if os.getenv("CHATNEXT_PREVIEW_EXAMPLES"):
        raise ValueError("public_preview_not_supported")
    if not provider or not getattr(provider, "key", None):
        raise ValueError("explicit_provider_required")
    folder = _private_store(Path(root), provider.key, marker)
    # The old factory closes over its module's generate symbol. Give just this
    # factory its own namespace so both apps can run concurrently in one process.
    factory = FunctionType(
        api.create_app.__code__, {**vars(api), "generate": generator or generate,
                                  "ingest": upload or api.ingest,
                                  "context_settings": _context_settings}, name="create_app"
    )
    app = factory(folder, provider, direct_chat=marker == ".galpi")
    app.add_middleware(EmbeddingScope)
    lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def with_history_index(app):
        from .indexing import HistoryIndex

        async with lifespan(app) as state:
            store = app.state.store
            preload = None
            if marker == ".galpi" and os.getenv("GALPI_INDEX_MODE") == "worker":
                from .worker import Jobs
                store.history_index = Jobs(store)
                # The separate file indexer cannot warm the web process's
                # query encoder. Do not block readiness or the event loop.
                if os.getenv("GALPI_QUERY_PRELOAD", "1") != "0":
                    from .nemotron import prepare_queries
                    preload = asyncio.create_task(asyncio.to_thread(prepare_queries))
            else:
                store.history_index = HistoryIndex(store, recover=marker == ".galpi")
            if marker == ".galpi":
                from .query_vectors import QueryVectors
                store.history_index.query_vectors = QueryVectors()
            try:
                yield state
            finally:
                index, store.history_index = store.history_index, None
                await asyncio.to_thread(index.close)
                if preload is not None:
                    await preload

    app.router.lifespan_context = with_history_index
    return app
