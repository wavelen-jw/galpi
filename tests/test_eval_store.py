"""Only the disposable cluster created by scripts/isolated_postgres.sh is eligible."""
import os
from pathlib import Path

import pytest

from scripts.galpi_eval_store import isolated_host


def test_disposable_database_is_accepted():
    assert isolated_host() == Path(os.environ["PGHOST"])


@pytest.mark.parametrize(("key", "value"), [
    ("GALPI_TEST_PG", "0"),
    ("PGHOST", "localhost"),
    ("PGHOST", "/tmp/galpi-check.invalid/extra"),
    ("PGDATABASE", "different"),
    ("PGHOSTADDR", "127.0.0.1"),
    ("PGSERVICE", "different"),
    ("PGPORT", "5433"),
])
def test_refuse_inherited_connection_overrides(monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(RuntimeError, match="isolated_postgres"):
        isolated_host()


def test_refuse_multiple_hosts_or_missing_local_socket(monkeypatch):
    host = isolated_host()
    with monkeypatch.context() as change:
        change.setenv("PGHOST", f"{host},{host}")
        with pytest.raises(RuntimeError, match="isolated_postgres"):
            isolated_host()
    monkeypatch.setattr(Path, "is_socket", lambda path: False)
    with pytest.raises(RuntimeError, match="isolated_postgres"):
        isolated_host()


def test_refuse_linked_data_directory(monkeypatch):
    host = isolated_host()
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == host / "data" or original(path))
    with pytest.raises(RuntimeError, match="isolated_postgres"):
        isolated_host()
