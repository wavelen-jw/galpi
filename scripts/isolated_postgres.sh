#!/usr/bin/env bash
# Disposable local integration tests. No TCP or externally supplied database.
set -euo pipefail
umask 077
# Check the shared user's budget before starting PostgreSQL or Chrome. The
# monitor also covers initdb, the test itself and this shell's EXIT cleanup.
if [[ ${GALPI_QA_SUPERVISED:-} != 1 ]]; then
    exec python3 "$(dirname "$0")/qa_memory.py" bash "$0" "$@"
fi
unset GALPI_QA_SUPERVISED
bin=${GALPI_TEST_PG_BIN:-/usr/lib/postgresql/16/bin}
dir=$(mktemp -d /tmp/galpi-check.XXXXXXXX)
cleanup() {
    if [[ -f "$dir/data/postmaster.pid" ]]; then
        "$bin/pg_ctl" -D "$dir/data" -m fast -w stop || return 1
    fi
    python3 -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$dir"
}
trap cleanup EXIT
unset PGSERVICE PGHOSTADDR PGUSER PGOPTIONS PGPORT
export PATH="$bin:$PATH"
export PGHOST="$dir" PGDATABASE=postgres GALPI_TEST_PG=1
"$bin/initdb" -D "$dir/data" -A trust -E UTF8 --no-locale >/dev/null
"$bin/pg_ctl" -D "$dir/data" -l "$dir/server.log" -o "-c listen_addresses='' -k $dir" -w start
.venv/bin/python - <<'PY'
import psycopg
with psycopg.connect("") as db:
    db.execute("CREATE EXTENSION pg_trgm")
    db.execute("CREATE EXTENSION vector")
PY
"$@"
