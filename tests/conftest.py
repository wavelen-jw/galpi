"""Use the real Galpi schema for each temporary store in the disposable PG server."""
import os
from pathlib import Path
from queue import Empty
from uuid import uuid4

import pytest

from galpi.backend.store import Store
from galpi.pg_primary import _provision
from galpi.pg_transfer import postgres, statement
from scripts.galpi_eval_store import isolated_host, provision


@pytest.fixture(scope="session")
def schema_admin():
    # Retain the same disposable-server connection for setup and cleanup.
    # A test may subsequently change the service or other connection settings.
    isolated_host()
    with postgres() as pg:
        pg.autocommit = True
        pg.execute("SET lock_timeout='5s'")
        yield pg


@pytest.fixture(autouse=True)
def temporary_stores(monkeypatch, tmp_path_factory, request):
    # Direct Store fixtures and app factories share this entry point. The app's
    # directory permissions and provider binding are checked before it runs.
    open_store = Store.__init__
    pools, schemas = [], []

    def initialize(self, root):
        path = Path(root)
        # Never repair a damaged store or follow a linked root.
        if (not path.is_symlink() and not os.path.lexists(path / ".galpi-primary")
                and not (path / "drafts").exists()
                and path.resolve().is_relative_to(tmp_path_factory.getbasetemp().resolve())):
            pg = request.getfixturevalue("schema_admin")
            name = "galpi_test_" + uuid4().hex
            _provision(path, pg, name)
            schemas.append((pg, name))
        open_store(self, root)
        pools.append(self.connections.idle)

    monkeypatch.setattr(Store, "__init__", initialize)
    yield
    # App contexts and background workers have shut down. Do not wait for
    # cyclic GC to release sockets or leave hundreds of catalogs behind.
    for idle in pools:
        while True:
            try:
                idle.get_nowait().close()
            except Empty:
                break
    for pg, name in schemas:
        # Hosted fixtures can also create a metrics schema with this suffix.
        pg.execute(statement("DROP SCHEMA IF EXISTS {}, {} CASCADE", name, name + "_ops"))


@pytest.fixture
def pg_session(tmp_path):
    with Store(tmp_path / "data").db() as db:
        yield db


@pytest.fixture
def solar_store(tmp_path, monkeypatch):
    monkeypatch.delenv("GALPI_SOLAR_SERVICE", raising=False)
    root = provision(tmp_path / "meter-store")
    with Store(root).db() as db:
        db.pg.execute((Path(__file__).resolve().parents[1] / "scripts/galpi_solar_budget_upgrade.sql").read_text())
    monkeypatch.setenv("GALPI_SOLAR_STORE", str(root))
    return root
