"""Disposable PostgreSQL stores for isolated Galpi evaluations."""
import os
import re
from pathlib import Path
from uuid import uuid4

from galpi.pg_primary import _provision, initialize, postgres


def isolated_host():
    # All namespaces disappear with scripts/isolated_postgres.sh. Refuse
    # an inherited user/production DSN even if the test flag was set.
    raw = os.getenv("PGHOST", "")
    host = Path(raw)
    if (os.getenv("GALPI_TEST_PG") != "1" or os.getenv("PGDATABASE") != "postgres"
            or os.getenv("PGHOSTADDR") or os.getenv("PGSERVICE")
            or os.getenv("PGPORT") not in (None, "", "5432")
            or not re.fullmatch(r"^/tmp/galpi-check\.[A-Za-z0-9]{8}$", raw)):
        raise RuntimeError("run_with_scripts/isolated_postgres.sh")

    # Match the private directory and live Unix socket created by the wrapper.
    # Never follow a link out of the disposable cluster.
    socket = host / ".s.PGSQL.5432"
    pid = host / "data/postmaster.pid"
    try:
        info = host.lstat()
        if (info.st_uid != os.getuid() or info.st_mode & 0o077
                or host.is_symlink() or not host.is_dir()
                or socket.is_symlink() or not socket.is_socket()
                or pid.parent.is_symlink() or pid.is_symlink() or not pid.is_file()):
            raise RuntimeError("run_with_scripts/isolated_postgres.sh")
    except OSError as error:
        raise RuntimeError("run_with_scripts/isolated_postgres.sh") from error
    return host


def provision(root: Path, *, private=False):
    isolated_host()
    with postgres() as pg:
        setup = _provision if private else initialize
        setup(root, pg, "galpi_eval_" + uuid4().hex)
    return root


def evaluation_provider(root, **kwargs):
    """Real calls always use an explicitly selected persistent evaluation ledger."""
    from galpi.core.solar import provider
    host = isolated_host()
    service = os.getenv("GALPI_EVAL_SOLAR_SERVICE")
    store = os.getenv("GALPI_EVAL_SOLAR_STORE")
    if not service or not store or Path(store).resolve().is_relative_to(host):
        raise RuntimeError("persistent_evaluation_solar_store_and_service_required")
    return provider(root, store=store, service=service, **kwargs)
