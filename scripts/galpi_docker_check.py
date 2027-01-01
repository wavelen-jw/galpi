"""Isolated Compose rehearsal. Uses local images, a new internal bridge and disposable data."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
APPS = ("web-a", "web-b", "worker-a", "worker-b", "scheduler-a", "scheduler-b")
LABEL = "org.galpi.rehearsal"


def command(*args, env=None, check=True):
    result = subprocess.run(["docker", *args], env=env, check=check, text=True,
                            stdout=subprocess.PIPE, timeout=210)
    return result.stdout.strip()


def until(test, name, timeout=60):
    start = time.monotonic()
    while not test():
        if time.monotonic() - start > timeout:
            raise RuntimeError("timeout: " + name)
        time.sleep(.5)
    print(f"PASS {name} after {time.monotonic() - start:.2f}s", flush=True)


def checkout_config(folder):
    """Mirror the package loader's bind permissions even on a 0077 checkout."""
    source = ROOT / "deploy/compose"
    for name in ("compose.yaml", "db.yaml", "link.yaml", "haproxy.cfg", "link-web.py"):
        path = folder / name
        shutil.copyfile(source / name, path)
        if name in ("haproxy.cfg", "link-web.py"):
            path.chmod(0o644)
    return folder / "compose.yaml"


def rehearsal(args, stack, folder):
    run = "galpiqa" + secrets.token_hex(6)
    network, volume, db = run + "-net", run + "-data", run + "-db"
    for image in (args.image, args.proxy, args.db, args.previous, args.link_image):
        if image:
            command("image", "inspect", "--format", "{{.Id}}", "--", image)
    if args.previous and command("image", "inspect", "-f", "{{.Id}}", args.previous) == command(
            "image", "inspect", "-f", "{{.Id}}", args.image):
        raise ValueError("expected distinct images")
    label = LABEL + "=" + run
    subnet = f"172.31.{secrets.randbelow(240) + 10}."
    gateway = subnet + "250"
    command("network", "create", "--internal", "--subnet", subnet + "0/24", "--label", label, network)
    stack.callback(command, "network", "rm", network)
    if command("network", "inspect", "-f", "{{.Internal}}", network) != "true":
        raise RuntimeError("external network refused")
    volumes = stack.enter_context(ExitStack())

    def fresh(name):
        command("volume", "create", "--label", label, name)
        if command("volume", "inspect", "-f", '{{index .Labels "org.galpi.rehearsal"}}', name) != run:
            raise RuntimeError("refusing existing volume")
        volumes.callback(command, "volume", "rm", name)
        return name

    fresh(volume)
    password = secrets.token_hex(24)
    app_password = secrets.token_hex(24)
    runtime = folder / "runtime.env"
    runtime.write_text(f"""PGUSER=galpi_qa
PGHOST=db
PGDATABASE=galpi_qa
PGPASSWORD={password}
CHATNEXT_EMBEDDING=lexical
GALPI_DOCKER_QA=1
GALPI_ACCOUNT_DELIVERY=screen
GALPI_ONEDIT_HOST_ORIGIN=https://galpi.test
GALPI_ONEDIT_EDITOR_ORIGIN=https://editor.galpi.test
GALPI_REPORT_WORKER=0
OMP_NUM_THREADS=1
OPENBLAS_NUM_THREADS=1
""")
    pg = folder / "db.env"
    pg.write_text("POSTGRES_USER=galpi_qa\nPOSTGRES_DB=galpi_qa\nPOSTGRES_PASSWORD=" + password + "\nQA_PASSWORD=" + app_password + "\n")
    fixture = folder / "fixture.py"
    shutil.copyfile(ROOT / "scripts/galpi_docker_fixture.py", fixture)
    fixture.chmod(0o644)
    override = folder / "test.json"
    services = {role: {
        "mem_limit": "512m", "volumes": [str(fixture) + ":/app/scripts/galpi_docker_fixture.py:ro"]
    } for role in APPS}

    def configure(*, swap=False):
        # Only this disposable /24. After the crash, give the old web address
        # to a healthy worker while HAProxy still has the previous DNS answer.
        if args.reuse_web_ip:
            for name, last in (("web-a", 241 if swap else 240), ("worker-a", 240 if swap else 241)):
                services[name]["networks"] = {"closed": {"ipv4_address": subnet + str(last)}}
        override.write_text(json.dumps({"services": services}))

    configure()
    env = {k: os.environ[k] for k in ("HOME", "PATH", "XDG_RUNTIME_DIR") if k in os.environ}
    env.update(GALPI_NETWORK=network, GALPI_VOLUME=volume, GALPI_RUNTIME_ENV=str(runtime),
               GALPI_POOL_BUDGET="96", GALPI_GATEWAY_IP=gateway,
               GALPI_IMAGE=args.previous or args.image, GALPI_PROXY_IMAGE=args.proxy,
               COMPOSE_DISABLE_ENV_FILE="1")

    overlays = []
    if args.persistent:
        env.update(GALPI_DB_VOLUME=fresh(run + "-pg"), GALPI_DB_ENV=str(pg),
                   GALPI_DB_IMAGE=args.db, GALPI_DB_BOOTSTRAP="1")
        overlays += ["-f", str(args.compose.resolve().with_name("db.yaml"))]
    if args.link_image:
        env.update(GALPI_LINK_VOLUME=fresh(run + "-link"), GALPI_LINK_IMAGE=args.link_image)
        overlays += ["-f", str(args.compose.resolve().with_name("link.yaml"))]

    def compose(*cmd, check=True):
        return command("compose", "-p", run, "-f", str(args.compose.resolve()), *overlays, "-f", str(override),
                       *cmd, env=env, check=check)

    def fixture_cmd(service, task, target="local"):
        print(compose("exec", "-T", service, "python", "-m", "scripts.galpi_docker_fixture",
                      task, target), flush=True)

    def up(*roles):
        compose("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "100", *roles)

    def status(service, probe):
        code = ("from http.client import HTTPConnection; c=HTTPConnection('127.0.0.1',8000,timeout=4);"
                f"c.request('HEAD','/health/{probe}'); print(c.getresponse().status)")
        return compose("exec", "-T", service, "python", "-ISc", code)

    def cleanup_project():
        # The QA guard gives SIGTERM a short grace window. Do not spend it on
        # pre_stop sleeps, or leave the daemon running a partially created lab.
        ids = command("ps", "-aq", "--filter", "label=com.docker.compose.project=" + run).split()
        if ids:
            command("rm", "-fv", *ids)

        transient = command("volume", "ls", "-q", "--filter", "label=com.docker.compose.project=" + run)
        if transient:
            command("volume", "rm", *transient.split())

    compose("config", "--quiet")
    stack.callback(cleanup_project)
    if args.persistent:
        up("db")
        env["GALPI_DB_BOOTSTRAP"] = "0"
        up("db")
        db = compose("ps", "-q", "db")
    else:
        command("run", "-d", "--pull=never", "--network", network, "--network-alias", "db",
                "--name", db, "--label", label, "--env-file", str(pg), "--memory=512m",
                "--tmpfs", "/var/lib/postgresql/data:size=256m", args.db)
        stack.callback(command, "rm", "-fv", db)
        until(lambda: command("exec", db, "pg_isready", "-h", "127.0.0.1", "-U", "galpi_qa",
                              check=False).endswith("accepting connections"), "new PostgreSQL")
    print(compose("run", "--rm", "-T", "--no-deps", "--pull", "never", "worker-a",
                  "python", "-m", "scripts.galpi_docker_fixture", "init"), flush=True)
    # Only the initializer owns schemas. Account creation and writes use the runtime grants.
    subprocess.run(["docker", "exec", "-i", db, "psql", "-X", "-v", "ON_ERROR_STOP=1",
                    "-U", "galpi_qa", "-d", "galpi_qa"], input=r"""
\getenv pw QA_PASSWORD
CREATE ROLE galpi_qa_app LOGIN PASSWORD :'pw';
CREATE SCHEMA galpi_qa_work_ops AUTHORIZATION galpi_qa_app;
GRANT USAGE ON SCHEMA galpi_qa_work, galpi_qa_preview TO galpi_qa_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA galpi_qa_work, galpi_qa_preview TO galpi_qa_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA galpi_qa_work, galpi_qa_preview TO galpi_qa_app;
""", text=True, check=True, capture_output=True, timeout=15)
    if args.persistent:
        command("exec", db, "psql", "-X", "-v", "ON_ERROR_STOP=1", "-U", "galpi_qa",
                "-c", "CREATE EXTENSION vector")
    runtime.write_text(runtime.read_text().replace("PGUSER=galpi_qa\n", "PGUSER=galpi_qa_app\n")
                       .replace(password, app_password))
    if args.link_image:
        env["GALPI_LINK_BOOTSTRAP"] = "1"
        up("link")
        env["GALPI_LINK_BOOTSTRAP"] = "0"
    up()
    for cid in compose("ps", "-q").splitlines():
        if args.link_image and cid == compose("ps", "-q", "link"):
            if command("inspect", "-f", "{{.HostConfig.NetworkMode}}", cid) != "none":
                raise RuntimeError("Link must not have network access")
            continue
        if command("inspect", "-f", "{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}", cid) != network:
            raise RuntimeError("unexpected network")
    compose("exec", "-T", "web-a", "python", "-ISc",
            "import pathlib; routes=pathlib.Path('/proc/net/route').read_text().splitlines()[1:]; "
            "raise SystemExit(int(any(r.split()[1]=='00000000' for r in routes)))")
    print("PASS internal networks only, no default IPv4 route")
    until(lambda: sorted(status(s, "scheduler") for s in APPS[-2:]) == ["200", "503"],
          "one elected scheduler")
    if args.report_monitor:
        # Only this synthetic schema, before any user or report has been created.
        result = compose("exec", "-T", "web-b", "/bin/sh", "-c",
                         'python -m galpi.report_worker status || test "$?" = 1')
        if json.loads(result) != dict(online=False, heartbeatAgeSeconds=None,
                                      pending=0, leased=0, oldestSeconds=0):
            raise RuntimeError("unexpected report worker or pending jobs")
        print("PASS report monitor detects disabled queue without blocking web", flush=True)
    fixture_cmd("web-a", "seed")
    fixture_cmd("web-b", "verify")
    fixture_cmd("web-b", "verify", "gateway")
    if args.chrome:
        from scripts.galpi_docker_chrome import browser_check
        check, collaboration = browser_check(stack, folder, gateway, compose)
        check()
    if args.link_image:
        collaboration("create")
        fixture_cmd("web-b", "checkpoint")
    leader = next(s for s in APPS[-2:] if status(s, "scheduler") == "200")
    other = next(s for s in APPS[-2:] if s != leader)
    if args.persistent:
        # Hide only the test mount identity, never the files, on this ephemeral volume.
        marker = "/data/galpi/work/files/.galpi-volume"
        compose("exec", "-T", "web-b", "mv", marker, marker + ".hidden")
        until(lambda: status("web-b", "ready") == "503", "missing file volume rejected")
    failed = ["web-a", leader]
    if args.persistent:
        failed.extend(["db", "worker-a"])
    if args.link_image:
        failed.append("link")
    compose("kill", "-s", "SIGKILL", *failed)
    if args.reuse_web_ip:
        configure(swap=True)
    if args.persistent:
        if status("web-b", "live") != "200" or status("web-b", "ready") != "503":
            raise RuntimeError("web liveness and readiness not isolated")
        up("db")
        if args.link_image:
            # Keep Link offline until ordinary file access has recovered.
            print("PASS Link held offline during database recovery", flush=True)
        if status("web-b", "ready") != "503":
            raise RuntimeError("unavailable storage accepted")
        compose("exec", "-T", "web-b", "mv", marker + ".hidden", marker)
        until(lambda: status("web-b", "ready") == "200", "original DB and volume recovered", 90)
        if args.link_image:
            fixture_cmd("web-b", "verify")
            up("link")
        up("worker-a")
    until(lambda: status(other, "scheduler") == "200", "scheduler takeover")
    # A recovered web process may still be outside HAProxy's rotation. Probe
    # the proxy itself without replaying any authenticated or mutating request.
    if args.persistent:
        def gateway_ready():
            return compose("exec", "-T", "gateway", "sh", "-c",
                           "wget -q -O /dev/null http://127.0.0.1:8080/_gateway_ready && echo ready || echo waiting") == "ready"

        until(gateway_ready, "proxy has a ready backend after recovery", 30)
    else:
        # If the other web stayed ready, the proxy never loses its last server.
        time.sleep(5)
    if set(compose("ps", "--status", "running", "--services").split()) & {"web-a", leader}:
        raise RuntimeError("failed nodes returned before takeover verification")
    if args.reuse_web_ip:
        address = command("inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                          compose("ps", "-q", "worker-a"))
        if address != subnet + "240":
            raise RuntimeError("web address reuse not exercised")
        # A failed TCP check is expected only on the external worker interface.
        # Its own readiness and the surviving web must still be healthy.
        if status("worker-a", "ready") != "200":
            raise RuntimeError("worker lost local readiness")
        compose("exec", "-T", "web-b", "python", "-ISc",
                "import socket, errno; s=socket.socket(); s.settimeout(3); "
                f"raise SystemExit(s.connect_ex(('{address}',8000)) != errno.ECONNREFUSED)")
        print("PASS old web address refuses proxy traffic, worker ready locally", flush=True)
        fixture_cmd("web-b", "sessions", "gateway")
    fixture_cmd("web-b", "verify", "gateway")
    if args.chrome:
        check()
    if args.link_image:
        collaboration("reopen")
    up("web-a", leader)
    until(lambda: sorted(status(s, "scheduler") for s in APPS[-2:]) == ["200", "503"],
          "one elected scheduler after rejoin")
    fixture_cmd("web-a", "verify")
    if args.previous:
        for phase, image in (("update", args.image), ("rollback", args.previous)):
            env["GALPI_IMAGE"] = image
            for group in (APPS[::2], APPS[1::2]):
                up(*group)
                expected = command("image", "inspect", "-f", "{{.Id}}", image)
                for role in group:
                    if command("inspect", "-f", "{{.Image}}", compose("ps", "-q", role)) != expected:
                        raise RuntimeError("image replacement failed: " + role)
                fixture_cmd(group[0], "verify")
                fixture_cmd("web-a", "verify", "gateway")
            until(lambda: sorted(status(s, "scheduler") for s in APPS[-2:]) == ["200", "503"],
                  phase + " scheduler")
            if args.chrome:
                check()
            print("PASS", phase, flush=True)
    if args.restore:
        # Stop all writers before the database. Do not reuse the old socket volume.
        compose("stop", "--timeout", "30", "gateway", *APPS)
    compose("down", "--timeout", "30")
    if args.restore and args.link_image:
        cleanup_project()
    if args.restore:
        tool = args.compose.resolve().with_name("galpi_docker_db.py")
        if not tool.exists():
            tool = ROOT / "scripts" / "galpi_docker_db.py"
        options = {"--db-volume": "GALPI_DB_VOLUME", "--data-volume": "GALPI_VOLUME"}
        if args.link_image:
            options["--link-volume"] = "GALPI_LINK_VOLUME"

        def backup(action, *flags):
            names = [arg for flag, key in options.items() for arg in (flag, env[key])]
            return subprocess.check_output([sys.executable, str(tool), action,
                                            "--image", args.db, *names, *flags], text=True, env=env)

        dest = str(folder / "snapshot")
        result = backup("snapshot", "--out", dest)
        sha = next(line[7:] for line in result.splitlines() if line.startswith("SHA256="))
        for key in options.values():
            env[key] += "-recovered"
        backup("restore", "--source", dest, "--sha256", sha)
        for key in options.values():
            volumes.callback(command, "volume", "rm", env[key])
        volume = env["GALPI_VOLUME"]
        print("PASS offline restore to new database, file and configured Link volumes", flush=True)
    if args.persistent:
        up("db")
        proof = compose("exec", "-T", "db", "psql", "-XAt", "-U", "galpi_qa", "-c",
                        "SELECT '[1,2]'::vector <-> '[1,2]'::vector")
        if proof != "0":
            raise RuntimeError("vector extension lost")
    up()
    fixture_cmd("web-b", "verify", "gateway")
    if args.chrome:
        check()
    if args.link_image:
        collaboration("restored")
    print("PASS complete recreation", "on restored volumes" if args.restore else "on original volume", flush=True)
    # No Compose role settings or command override. Check the image healthcheck and
    # the original single-process path with the same DB, session and file volume.
    compose("down", "--timeout", "15")
    if args.persistent:
        up("db")
    solo = run + "-solo"
    command("run", "-d", "--pull=never", "--name", solo, "--network", network,
            "--label", label, "--env-file", str(runtime), "-e", "GALPI_CLOSED_MODE=1",
            "-e", "GALPI_CONNECTORS_MODE=closed", "-e", "GALPI_TOOL_BUNDLES=0",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory=768m",
            "--volume", volume + ":/data", "--volume", str(fixture) + ":/app/scripts/galpi_docker_fixture.py:ro",
            args.image)
    stack.callback(command, "rm", "-fv", solo)
    until(lambda: command("inspect", "-f", "{{.State.Health.Status}}", solo) == "healthy",
          "single Docker default startup")
    print(command("exec", solo, "python", "-m", "scripts.galpi_docker_fixture", "verify"), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--proxy", required=True)
    parser.add_argument("--db", default="pgvector/pgvector:pg16")
    parser.add_argument("--previous")
    parser.add_argument("--persistent", action="store_true")
    parser.add_argument("--link-image")
    parser.add_argument("--restore", action="store_true")
    parser.add_argument("--chrome", action="store_true")
    parser.add_argument("--report-monitor", action="store_true")
    parser.add_argument("--reuse-web-ip", action="store_true",
                        help="assign the stopped web address to a worker after compound failure")
    parser.add_argument("--compose", type=Path)
    args = parser.parse_args()
    if args.link_image and not (args.persistent and args.chrome):
        parser.error("Link requires --persistent --chrome")
    if args.reuse_web_ip and not args.persistent:
        parser.error("--reuse-web-ip requires --persistent")
    if args.restore and not args.persistent:
        parser.error("--restore requires --persistent")
    if command("context", "show") != "default" or os.getenv("DOCKER_HOST"):
        raise RuntimeError("use a local default Docker engine only")
    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
        if args.compose is None:
            args.compose = checkout_config(Path(folder))
        rehearsal(args, stack, Path(folder))


if __name__ == "__main__":
    main()
