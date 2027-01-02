"""Native PostgreSQL backups. Only restore administrator-authenticated archives."""

import argparse
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from .backend.postgres import select_schema
from .backend.objects import object_mount, root_for
from .backend.runs import ABANDON
from .pg_primary import MARKER, check_work_store
from .pg_transfer import postgres
from .storage import checksum, copy_objects, destination, manifest, tree


def _run_client(name, args):
    """Select the operator's PostgreSQL tools without searching the caller's PATH."""
    from psycopg.pq import Conninfo

    directory = os.environ.get("GALPI_PG_BIN")
    if os.environ.get("GALPI_TEST_PG") == "1":
        directory = os.environ.get("GALPI_TEST_PG_BIN", directory)
    if directory is None:
        default = Path("/usr/lib/postgresql/16/bin")
        directory = default if default.is_dir() else Path("/usr/bin")
    executable = Path(directory) / name
    if not executable.is_absolute():
        raise ValueError("absolute_pg_bin_required")

    # Keep libpq routing, TLS and authentication consistent with the parent.
    # Service files and Kerberos are resolved outside PQconndefaults.
    keys = {"HOME", "LANG", "LC_ALL", "PGSERVICEFILE", "PGSYSCONFDIR",
            "KRB5_CONFIG", "KRB5CCNAME", "KRB5_CLIENT_KTNAME"}
    keys.update(opt.envvar.decode() for opt in Conninfo.get_defaults() if opt.envvar)
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env["PATH"] = "/usr/bin:/bin"
    setting = {"pg_dump": "GALPI_PG_DUMP_TIMEOUT", "pg_restore": "GALPI_PG_RESTORE_TIMEOUT"}[name]
    seconds = int(os.environ.get(setting, "3600" if name == "pg_dump" else "7200"))
    if not 1 <= seconds <= 604800:
        raise ValueError(f"{setting} must be between 1 and 604800 seconds")
    try:
        subprocess.run([str(executable), *args], check=True, env=env, timeout=seconds)
    except subprocess.TimeoutExpired:
        # A restore may have committed just before the client lost its reply.
        # Do not automatically retry or expose the original command line.
        raise TimeoutError(f"{name} timed out after {seconds}s. Verify database state before retry.") from None


def _links(pg, links, quiesced):
    nodes = {r[0] for r in pg.execute("SELECT DISTINCT node FROM team_routes")}
    if not links:
        if nodes or pg.execute("SELECT 1 FROM team_rooms LIMIT 1").fetchone():
            raise ValueError("missing_link_snapshot")
        return
    if not quiesced:
        raise ValueError("stop_web_workers_and_link")
    for link in links:
        if link.is_symlink() or not link.is_dir():
            raise ValueError("invalid_link_directory")
        for _ in tree(link):
            pass
        token = json.loads((link / "private.json").read_bytes())["token"]
        nodes.discard(sha256(token.encode()).hexdigest())
    if nodes:
        raise ValueError("missing_link_peer")


# A restored client must reauthenticate and make a new selection. The
# confirmed file history is independent of the live room's transient state.
TRANSIENT = (
    "editor_transient",
    "galpi_connector_results",
    "galpi_connector_metrics",  # ephemeral counters, never carry over to another installation
    "galpi_connector_logins",
    "galpi_oauth",
    "team_live_approvals",
    "team_panels",
    "team_entries",
    "team_connections",
)
LIVE = (
    "team_live_binding",
    "team_room_access",
    "team_rooms",
    "team_routes",
    "team_seats",
    "team_unconfirmed",
)


def backup(root, dest, links=(), *, quiesced=False, saved_only=False):
    if saved_only and links:
        raise ValueError("choose_one_snapshot_mode")
    check_work_store(root)
    if (root / ".galpi").is_symlink() or not (root / ".galpi").is_file():
        raise ValueError("invalid_work_identity")
    marker = json.loads((root / MARKER).read_bytes())
    with postgres() as pg:
        pg.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        select_schema(pg, marker)
        if not saved_only:
            _links(pg, links, quiesced)
        files = root_for(pg, object_mount(root))
        ns = marker["schema"]
        snapshot = pg.execute("SELECT pg_export_snapshot()").fetchone()[0]
        with destination(dest, root, files, *links) as stage:
            work = stage / "work"
            work.mkdir(mode=0o700)
            for name in (MARKER, ".galpi"):
                shutil.copyfile(root / name, work / name)
            # Share the exact DB snapshot with the file enumeration above/below.
            _run_client(
                "pg_dump",
                [
                    "-w",
                    "-Fc",
                    "--schema",
                    ns,
                    "--strict-names",
                    *(
                        "--exclude-table-data=" + ns + "." + table
                        for table in TRANSIENT + (LIVE if saved_only else ())
                    ),
                    "--snapshot",
                    snapshot,
                    "--file",
                    str(stage / "primary.dump"),
                ],
            )
            copy_objects(pg, files, work)
            for i, link in enumerate(links):
                shutil.copytree(link, stage / "link" / str(i))
            (stage / "scope.json").write_text(
                json.dumps(
                    {
                        "scope": "saved" if saved_only else "full",
                        "link_nodes": len(links),
                    }
                )
            )
            (stage / "manifest.json").write_text(
                json.dumps(manifest(stage), sort_keys=True)
            )
    return checksum(dest / "manifest.json")


def restore(src, dest, expected):
    # Snapshots preserve the volume ID. Do not accidentally reuse a live
    # installation's files when restoring into a new directory.
    if "GALPI_OBJECT_ROOT" in os.environ:
        raise ValueError("unset_object_root_before_restore")
    receipt = src / "manifest.json"
    if (
        receipt.is_symlink()
        or checksum(receipt) != expected
        or manifest(src) != json.loads(receipt.read_bytes())
    ):
        raise ValueError("snapshot_mismatch")
    marker = json.loads((src / "work" / MARKER).read_bytes())
    with postgres() as pg, destination(dest, src) as stage:
        if pg.execute(
            "SELECT 1 FROM pg_namespace WHERE nspname=%s", (marker["schema"],)
        ).fetchone():
            raise ValueError("restore_requires_unused_schema")
        shutil.copyfile(src / "scope.json", stage / "scope.json")
        for name in ("work", "link"):
            if (src / name).exists():
                shutil.copytree(src / name, stage / name)
        if manifest(stage) != {
            k: v
            for k, v in json.loads(receipt.read_bytes()).items()
            if k != "primary.dump"
        }:
            raise ValueError("restored_bytes_mismatch")
        # No clean/overwrite. pg_restore rolls back DDL on conflicts.
        _run_client(
            "pg_restore",
            [
                "-w",
                "--no-owner",
                "--no-privileges",
                "--single-transaction",
                "--dbname",
                pg.info.dbname,
                str(src / "primary.dump"),
            ],
        )
        select_schema(pg, marker)
        from .vector_pool import verify
        verify(pg)
        copy_objects(pg, stage / "work")
        # Server credentials are not part of the object snapshot. Require an
        # operator to bind a fresh credential and test it before reuse.
        if pg.execute("SELECT to_regclass('galpi_connectors')").fetchone()[0]:
            for key, raw in pg.execute("SELECT id,config FROM galpi_connectors").fetchall():
                item = json.loads(raw)
                if item.get("_managed"):
                    # A restored database must not authorize an untested route in
                    # a different installation. Preserve explicit operator pauses.
                    if item["enabled"]:
                        item["_managed"] = ""  # provision from the receiving server file
                    item.update(enabled=False, tested=False, checked_at=0, revision=item["revision"]+1,
                                error="복원 후 서버 설정과 연결을 확인하세요.")
                elif item.pop("_secret", None):
                    item.update(enabled=False, tested=False, has_secret=False, revision=item["revision"]+1,
                                error="복원 후 인증정보를 다시 입력하고 연결을 시험하세요.")
                else:
                    continue
                pg.execute("UPDATE galpi_connectors SET config=%s WHERE id=%s", (json.dumps(item), key))
        if pg.execute("SELECT to_regclass('galpi_oauth')").fetchone()[0]:
            pg.execute("DELETE FROM galpi_oauth")
        # A snapshot may predate a suspension, emergency block or access
        # withdrawal. Require a site operator to reconcile before reopening.
        if pg.execute("SELECT to_regclass('galpi_market')").fetchone()[0]:
            pg.execute("""INSERT INTO settings VALUES('market.recovery','1')
                          ON CONFLICT(name) DO UPDATE SET value='1'""")
            if pg.execute("SELECT to_regclass('galpi_connector_logins')").fetchone()[0]:
                pg.execute("DELETE FROM galpi_connector_logins")
        # A private IP can identify an entirely different service on another network.
        from .plugin_admin import SETTING as web_apps
        row = pg.execute("SELECT value FROM settings WHERE name=%s", (web_apps,)).fetchone()
        if row:
            profiles = json.loads(row[0])
            for app in profiles.values():
                app.update(enabled=False, tested=False, revision=app["revision"]+1,
                           error="복원 후 내부 주소와 인증서를 확인하고 연결을 시험하세요.")
            pg.execute("UPDATE settings SET value=%s WHERE name=%s", (json.dumps(profiles), web_apps))
        # A snapshot cannot cover spending or tighter limits set after it was
        # taken. Freeze a pre-existing ledger without changing any of its rows.
        # Older archives can predate both ledger tables.
        if pg.execute("SELECT to_regclass('galpi_solar_ceiling')").fetchone()[0]:
            pg.execute(
                """INSERT INTO settings(name,value)
                   SELECT 'galpi.solar.reconcile','1'
                   WHERE EXISTS (SELECT 1 FROM galpi_solar_ceiling)
                      OR EXISTS (SELECT 1 FROM galpi_solar_spend)
                   ON CONFLICT(name) DO NOTHING"""
            )
        pg.execute(
            "UPDATE settings SET value=%s WHERE name='objects.path'",
            (str((dest / "work").resolve()),),
        )
        pg.execute(
            "DELETE FROM settings WHERE name LIKE 'work.account-session.%' "
            "OR name LIKE 'work.session.%' OR name LIKE 'work.browser.%' "
            "OR name LIKE 'work.legacy.%' OR name LIKE 'work.email-otp.%' OR name LIKE 'work.device-info.%'"
        )
        # A restored installation must not inherit AI activation or cutover sign-off.
        from .closed_models import SETTING
        closed = pg.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
        if closed:
            wizard = json.loads(closed[0])
            wizard.update(active={}, tests={}, done=[], revision="", install="")
            pg.execute("UPDATE settings SET value=%s WHERE name=%s", (json.dumps(wizard), SETTING))
        pg.execute(ABANDON)
        pg.execute("DELETE FROM run_leases")
        if json.loads((src / "scope.json").read_bytes())["scope"] == "saved":
            # Without the room snapshot a link must never create a different session.
            pg.execute("DELETE FROM settings WHERE name LIKE 'galpi.guest.%'")
        pg.commit()


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    modes = cli.add_mutually_exclusive_group(required=True)
    modes.add_argument("--backup-dir", type=Path)
    modes.add_argument("--restore-to", type=Path)
    cli.add_argument("--sha256")
    cli.add_argument("--link", action="append", type=Path, default=[])
    cli.add_argument("--quiesced", action="store_true")
    cli.add_argument(
        "--saved-only",
        action="store_true",
        help="Online backup of persisted data without active Link rooms",
    )
    args = cli.parse_args()
    if args.backup_dir:
        prefix = "galpi-saved-" if args.saved_only else "galpi-full-"
        dest = args.backup_dir / datetime.now(timezone.utc).strftime(
            prefix + "%Y%m%dT%H%M%SZ"
        )
        digest = backup(
            args.root,
            dest,
            args.link,
            quiesced=args.quiesced,
            saved_only=args.saved_only,
        )
        print(dest.name, digest)
    elif args.sha256 and not (args.saved_only or args.link or args.quiesced):
        restore(args.root, args.restore_to, args.sha256)
    else:
        cli.error("restore requires --sha256")


if __name__ == "__main__":
    main()
