"""Disposable PostgreSQL stores for isolated Galpi evaluations."""
import os
from pathlib import Path
from uuid import uuid4

from galpi.pg_primary import _provision, initialize, postgres


def isolated_host():
    # All namespaces disappear with scripts/isolated_postgres.sh. Refuse
    # an inherited user/production DSN even if the test flag was set.
    host = Path(os.getenv("PGHOST", ""))
    if not (os.getenv("GALPI_TEST_PG") == "1" and host.parent == Path("/tmp")
            and host.name.startswith("galpi-check.") and (host / "data/postmaster.pid").is_file()
            and not os.getenv("PGHOSTADDR") and not os.getenv("PGSERVICE")):
        raise RuntimeError("run_with_scripts/isolated_postgres.sh")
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
    os.environ.update(GALPI_SOLAR_STORE=store, GALPI_SOLAR_SERVICE=service)
    return provider(root, **kwargs)
