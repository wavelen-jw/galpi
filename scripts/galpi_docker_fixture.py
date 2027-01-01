"""Synthetic data for the isolated Compose rehearsal. Mount only in test containers."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path

from galpi import closed_env, pg_primary, standalone
from galpi.pg_transfer import postgres

HOME = Path("/data/galpi")
STATE = HOME / ".docker-qa"
ORIGIN = "https://galpi.test"
EMAIL = "docker-fixture@example.org"
API = "/work/offline/api"
DATA = b"Galpi Docker synthetic persistence test\n"


def require(ok, reason):
    if not ok:
        raise SystemExit("FAIL " + reason)


def guard(action):
    expected = dict(GALPI_DOCKER_QA="1", GALPI_HOME=str(HOME), GALPI_CLOSED_MODE="1",
                    GALPI_ONEDIT_HOST_ORIGIN=ORIGIN, CHATNEXT_EMBEDDING="lexical",
                    PGHOST="db", PGDATABASE="galpi_qa", PGUSER="galpi_qa" if action == "init" else "galpi_qa_app")
    require(all(os.getenv(k) == v for k, v in expected.items())
            and os.getenv("PGPORT", "5432") == "5432"
            and os.getenv("GALPI_ACCOUNT_DELIVERY", "screen") == "screen"
            and os.getenv("GALPI_TOOL_BUNDLES", "0") == "0"
            and not any(os.getenv(k) for k in (
                "PGHOSTADDR", "PGSERVICE", "PGOPTIONS", "GALPI_OBJECT_ROOT",
                "GALPI_CLOSED_MODELS_FILE", "GALPI_CONNECTORS_FILE", "GALPI_INSTITUTION_FILE"))
            and os.geteuid() == 10001 and HOME.resolve() == HOME, "isolated Docker QA only")
    closed_env.validate_environment()


def init():
    require(not os.path.lexists(HOME), "need unused GALPI_HOME")
    with postgres() as db:
        require(db.execute("""
            SELECT current_database() = 'galpi_qa' AND current_user = 'galpi_qa'
                AND NOT EXISTS (SELECT FROM pg_namespace WHERE nspname LIKE 'galpi%')
                AND NOT EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public')
        """).fetchone()[0], "need unused synthetic DB")
        db.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
        db.commit()
        codes = standalone.initialize()
        pg_primary.initialize(HOME / "work", db, "galpi_qa_work")
        pg_primary._provision(HOME / "preview", db, "galpi_qa_preview")
    with STATE.open("x") as out:
        json.dump({"invite": codes["invite"]}, out)
    print("PASS synthetic home and two fresh schemas")


def request(target, step, path, headers=None, *, post=None, expected=200):
    # Simulate a trusted TLS terminator. Never forward cookies to arbitrary hosts.
    host, port = {"local": ("127.0.0.1", 8000), "gateway": ("gateway", 8080)}[target]
    conn = HTTPConnection(host, port, timeout=15)
    values = {"Host": ORIGIN[8:], "Origin": ORIGIN, "X-Forwarded-Proto": "https",
              "User-Agent": "Galpi-Docker-QA", **(headers or {})}
    if isinstance(post, dict):
        values["Content-Type"] = "application/json"
        post = json.dumps(post).encode()
    try:
        conn.request("GET" if post is None else "POST", path, body=post, headers=values)
        response = conn.getresponse()
        payload = response.read()
        require(response.status == expected, f"{step} HTTP {response.status}")
        return payload, response.headers.get_all("Set-Cookie", [])
    finally:
        conn.close()


def seed(target, state):
    require(set(state) == {"invite"}, "seed only once")
    _, cookies = request(target, "register", "/work/account/register", expected=201,
                         post={"name": "Docker QA", "email": EMAIL, "code": state["invite"]})
    require(len(cookies) == 2 and all("secure" in c.lower() and "httponly" in c.lower()
                                     for c in cookies), "registration cookies")
    headers = {"Cookie": "; ".join(c.split(";", 1)[0] for c in cookies)}
    info = json.loads(request(target, "session", "/work/session", headers)[0])
    require(info["email"] == EMAIL and info["models"] == ["offline"], "offline user")
    headers["X-Galpi-Workspace"] = info["workspace"]
    chat = json.loads(request(target, "chat", API + "/chats", headers, post=b"")[0])
    upload = json.loads(request(target, "upload", API + "/files",
                                {**headers, "X-Filename": "docker-qa.txt"}, post=DATA)[0])
    # Keep just this temporary session on the disposable private volume, never the password.
    state = dict(headers=headers, chat=chat["id"], file=upload["id"])
    STATE.write_text(json.dumps(state))
    print("PASS synthetic registration, chat and upload")
    return state


def verify_session(target, state):
    headers = state["headers"]
    info = json.loads(request(target, "session", "/work/session", headers)[0])
    require(info["workspace"] == headers["X-Galpi-Workspace"] and info["email"] == EMAIL
            and info["models"] == ["offline"], "offline session")


def verify(target, state, checkpoint=False):
    verify_session(target, state)
    headers = state["headers"]
    chat = API + "/chats/" + state["chat"]
    request(target, "saved chat", chat, headers)
    request(target, "AI disabled", chat + "/send", headers, post={}, expected=403)
    files = json.loads(request(target, "files", API + "/files", headers)[0])
    ids = [row["id"] for row in files]
    require(ids.count(state["file"]) == 1, "one original upload")
    ids.remove(state["file"])
    if checkpoint or "document" in state:
        editions = sorted((row["version"], row["id"]) for row in files if row["id"] in ids)
        require([v for v, _ in editions] == [1, 2] and len(set(ids)) == 2,
                f"expected v1 and v2, found {len(ids)} editions")
        document = []
        for version, sid in editions:
            saved, _ = request(target, "saved version", API + "/files/" + sid + "/download", headers)
            require(saved.startswith(b"PK"), "saved HWPX")
            document.append([version, sid, hashlib.sha256(saved).hexdigest()])
        require(document[0][2] != document[1][2], "unchanged edit")
        if checkpoint:
            require("document" not in state, "repeated checkpoint")
            state["document"] = document
            STATE.write_text(json.dumps(state))
        require(document == state["document"], "saved version ID or checksum mismatch")
        print("PASS saved HWPX v1 and v2, distinct SHA-256")
    else:
        require(not ids, "unexpected files")
    path = API + "/files/" + state["file"] + "/download"
    download, _ = request(target, "download", path, headers)
    require(hashlib.sha256(download).digest() == hashlib.sha256(DATA).digest(), "file checksum")
    request(target, "anonymous download", path, expected=401)
    print("PASS", target, "original session and chat, offline AI refused, single file SHA-256, anonymous denied")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "seed", "checkpoint", "verify", "sessions"))
    parser.add_argument("target", choices=("local", "gateway"), default="local", nargs="?")
    args = parser.parse_args()
    guard(args.action)
    if args.action == "init":
        return init()
    require(not STATE.is_symlink() and STATE.is_file() and not STATE.stat().st_mode & 0o077,
            "missing private fixture")
    state = json.loads(STATE.read_text())
    if args.action == "sessions":
        # Cover both round-robin positions. The first failure ends the test.
        for _ in range(4):
            verify_session(args.target, state)
        print("PASS four session reads after web address reuse")
        return
    if args.action == "seed":
        state = seed(args.target, state)
    verify(args.target, state, args.action == 'checkpoint')


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Never include the response, DSN, SQL or account details in test logs.
        raise SystemExit("FAIL fixture " + type(exc).__name__) from None
