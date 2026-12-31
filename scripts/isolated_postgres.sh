#!/usr/bin/env bash
# Disposable local integration tests. No TCP or externally supplied database.
set -euo pipefail
umask 077
bin=${GALPI_TEST_PG_BIN:-/usr/lib/postgresql/16/bin}
if [[ "$bin" != /* || "$bin" == *:* ]]; then
    echo "absolute_pg_bin_required" >&2
    exit 1
fi
export GALPI_TEST_PG_BIN="$bin"
# Check the shared user's budget before starting PostgreSQL or Chrome. The
# monitor also covers initdb, the test itself and this shell's EXIT cleanup.
if [[ ${GALPI_QA_SUPERVISED:-} != 1 ]]; then
    exec python3 "$(dirname "$0")/qa_memory.py" bash "$0" "$@"
fi
unset GALPI_QA_SUPERVISED
dir=$(mktemp -d /tmp/galpi-check.XXXXXXXX)
cleanup() {
    if [[ -f "$dir/data/postmaster.pid" ]]; then
        "$bin/pg_ctl" -D "$dir/data" -m fast -w stop >&2 || return 1
    fi
    python3 -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$dir"
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
unset PGSERVICE PGHOSTADDR PGUSER PGOPTIONS PGPORT GALPI_SOLAR_SERVICE GALPI_SOLAR_STORE GALPI_WORK_DATA CHATNEXT_DATA
export PATH="$bin:$PATH"
export PGHOST="$dir" PGDATABASE=postgres GALPI_TEST_PG=1
# Each test builds fresh schemas. Durability beyond this process is unnecessary.
# Catalog scans in pg_dump can hit the JIT threshold after many synthetic schemas.
# Keep short-lived test databases independent of optional LLVM libraries.
"$bin/initdb" -D "$dir/data" -A trust -E UTF8 --no-locale --no-sync >/dev/null
"$bin/pg_ctl" -D "$dir/data" -l "$dir/server.log" -o "-F -c jit=off -c listen_addresses='' -k $dir" -w start >&2 || {
    tail -20 "$dir/server.log" >&2
    exit 1
}
.venv/bin/python - <<'PY'
import psycopg
with psycopg.connect("") as db:
    db.execute("CREATE EXTENSION pg_trgm")
    db.execute("CREATE EXTENSION vector")
PY
"$@"
