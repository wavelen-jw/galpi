"""Two local web processes, real Chrome and one disposable PostgreSQL cluster.

Run with scripts/isolated_postgres.sh after building dist/. All user sessions,
certificates and data are generated inside the disposable test directory.
"""
import asyncio
from contextlib import ExitStack
import json
import multiprocessing
import os
from pathlib import Path
import select
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import ssl
import subprocess
import threading
from time import monotonic, sleep
from urllib.parse import urlsplit

import httpx
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from starlette.applications import Starlette
import uvicorn

from galpi.backend.preview import ConversationArchive, new_access_codes
from galpi.backend.runtime import Luna
from galpi.website import Site, private
from scripts.galpi_eval_store import isolated_host, provision
from scripts.qa_tools import qa_tool
from tests.core.test_app import Recorder
from tests.galpi.ha_screen import member_page
from tests.galpi.test_accounts import register, SECOND
from tests.galpi.test_website import LUNA, SOLAR


ROOT = Path(__file__).resolve().parents[1]
LOCAL = "127.0.0.1"
OPEN = "/chats/new/once/send"
FILE = b"multinode synthetic attachment"


def application(model):
    model.key = Luna.key
    second = type(model)()
    second.key = "comparison/solar-mini-4-5-261203/fixture"
    work = private(Path.cwd() / "work", model, second)
    assert work.state.store.object_mount == Path(os.environ["GALPI_OBJECT_ROOT"])
    return Site.members(Starlette(), work, ConversationArchive("archive.json", "access.json"))


def serve(sock, index, counts, pending, release):
    os.environ["GALPI_DRAIN_FILE"] = str(isolated_host() / f"drain-{index}")

    class Model(Recorder):
        async def stream(self, *args):
            counts[index] += 1
            if not index and not await asyncio.to_thread(release.wait, 30):
                raise TimeoutError("duplicate while running")
            async for event, data in super().stream(*args):
                if event == "response":
                    data = dict(data, usage=dict(input_tokens=17, output_tokens=3))
                yield event, data

    app = application(Model())

    async def wire(scope, receive, send):
        if scope["type"] != "http" or not scope["path"].endswith(OPEN):
            return await app(scope, receive, send)
        counts[2 + index] += 1

        async def hold(message):
            if not index and message["type"] == "http.response.start":
                # Leave the model task running, but lose the entire HTTP reply.
                pending.set()
                await asyncio.sleep(90)
            await send(message)

        await app(scope, receive, hold)

    config = uvicorn.Config(wire, access_log=False, log_level="critical", lifespan="on",
                            ssl_keyfile="key.pem", ssl_certfile="cert.pem", ws="none")
    uvicorn.Server(config).run(sockets=[sock])


class Relay(BaseRequestHandler):
    """Select the backend per TCP connection without inspecting cookies or replaying requests."""

    def handle(self):
        try:
            with socket.create_connection((LOCAL, self.server.backend), timeout=5) as upstream:
                upstream.settimeout(None)
                sockets = self.request, upstream
                while True:
                    readers, _, _ = select.select(sockets, (), (), 60)
                    if not readers:
                        return
                    for reader in readers:
                        chunk = reader.recv(65536)
                        if not chunk:
                            return
                        (upstream if reader is self.request else self.request).sendall(chunk)
        except OSError:
            return


def wait(check, stage, limit=30):
    end = monotonic() + limit
    while not check():
        if monotonic() > end:
            raise TimeoutError(stage)
        sleep(.08)


def stop(proc):
    if proc.is_alive():
        proc.terminate()
        proc.join(8)
    if proc.is_alive():
        proc.kill()
    proc.join(5)
    assert not proc.is_alive()


def prepare():
    if not __debug__:
        raise RuntimeError("run without Python optimization")
    root = isolated_host()
    os.chdir(root)
    # Strip inherited provider settings and user configuration before starting
    # web services. No public endpoint, production DB, proxy or paid model.
    keep = {name: os.environ[name] for name in ("PATH", "GALPI_TEST_PG", "PGHOST", "PGDATABASE")}
    if "GALPI_TEST_PG_BIN" in os.environ:
        keep["GALPI_TEST_PG_BIN"] = os.environ["GALPI_TEST_PG_BIN"]
    os.environ.clear()
    os.environ.update(keep, LANG="C.UTF-8", HOME=str(root), PYTHONDONTWRITEBYTECODE="1",
                      CHATNEXT_EMBEDDING="lexical", GALPI_ONEDIT_OFFLINE="1",
                      GALPI_TOOL_BUNDLES="0", GALPI_ROLE="web", OPENBLAS_NUM_THREADS="1",
                      GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.galpi.test")
    Path("dist").symlink_to(ROOT / "dist")
    config, codes = new_access_codes()
    Path("access.json").write_text(json.dumps(config))
    Path("archive.json").write_text("[]")
    subprocess.run([qa_tool("openssl"), "req", "-newkey", "rsa:2048", "-nodes", "-x509",
                    "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", "key.pem", "-out", "cert.pem"], check=True, stderr=subprocess.DEVNULL)
    tls = ssl.create_default_context(cafile="cert.pem")
    provision(root / "work")
    os.environ["GALPI_OBJECT_ROOT"] = str((root / "work").resolve())
    return root, tls, codes


def main():
    root, tls, codes = prepare()
    os.environ.update(GALPI_CHAT_USER_LIMIT="1", GALPI_CHAT_MODEL_RPM="1")
    ctx = multiprocessing.get_context("spawn")
    counts = ctx.Array("i", 4)
    pending = ctx.Event()
    release = ctx.Event()
    with ExitStack() as stack:
        relay = stack.enter_context(ThreadingTCPServer((LOCAL, 0), Relay))
        relay.daemon_threads = True
        host = f"https://{LOCAL}:{relay.server_address[1]}"
        os.environ["GALPI_ONEDIT_HOST_ORIGIN"] = host
        print("provisioned synthetic DB", flush=True)
        app = application(Recorder())

        def account(email):
            client = TestClient(app, base_url=host, headers={"Origin": host})
            stack.callback(client.close)
            client.invite = codes["invite"]
            register(client, email)
            return client

        member = account("owner@example.org")
        other = account(SECOND)
        probes = stack.enter_context(httpx.Client(verify=tls, timeout=4, trust_env=False))

        def start(index):
            with socket.socket() as sock:
                sock.bind((LOCAL, 0))
                port = sock.getsockname()[1]
                proc = ctx.Process(target=serve, args=(sock, index, counts, pending, release))
                proc.start()
                stack.callback(stop, proc)

            def ready():
                if not proc.is_alive():
                    raise RuntimeError("web startup failed")
                try:
                    return probes.get(f"https://{LOCAL}:{port}/health/ready").status_code == 200
                except httpx.TransportError:
                    return False

            wait(ready, "web readiness", 60)
            print("web", index, "ready", flush=True)
            return proc, port

        first, relay.backend = start(0)
        second, standby_port = start(1)
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        stack.callback(relay.shutdown)
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(channel="chrome", chromium_sandbox=True, args=[
            "--no-proxy-server", "--disable-background-networking", "--disable-extensions",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        stack.callback(browser.close)
        print("Chrome", browser.version, "two web processes ready", flush=True)
        context, page = member_page(browser, host, member)
        stack.callback(context.close)
        page.goto(host + "/work/")
        field = page.get_by_label("메시지", exact=True)
        expect(field).to_be_enabled(timeout=15000)
        page.locator('input[type=file][multiple]').first.set_input_files(
            dict(name="proof.txt", mimeType="text/plain", buffer=FILE))
        expect(page.locator(".uploads .upload")).to_be_visible(timeout=15000)
        # The same signed-in user opens a different composer on web B.
        # Prime it before the original message is accepted on A.
        original_port = relay.backend
        relay.backend = standby_port
        peer_context, peer = member_page(browser, host, member)
        stack.callback(peer_context.close)
        peer.goto(host + "/work/")
        editor = peer.get_by_label("메시지", exact=True)
        expect(editor).to_be_enabled(timeout=15000)
        editor.fill("다른 요청")
        relay.backend = original_port
        field.fill("첨부 확인")
        with page.expect_request(lambda req: req.url.endswith(OPEN)) as capture:
            page.get_by_role("button", name="전송", exact=True).click()
        request = capture.value
        assert pending.wait(15)
        relay.backend = standby_port
        with peer.expect_response(lambda r: r.url.endswith(OPEN)) as refused:
            peer.get_by_role("button", name="전송", exact=True).click()
        assert refused.value.status == 429 and refused.value.headers.get("retry-after") == "2"
        expect(peer.get_by_text("동시에 처리할 수 있는 요청 수에 도달했습니다.", exact=False).first).to_be_visible()
        expect(editor).to_have_value("다른 요청")
        assert counts[2:] == [1, 1]
        print("PASS distinct submission 429 on peer, draft retained", flush=True)

        def committed():
            with app.db() as db:
                return db.execute("SELECT count(*) FROM turns WHERE status='completed'").fetchone()[0] == 1

        wait(lambda: counts[0] == 1, "first provider call", 15)
        # Replay on B during generation and again after commit. Neither a
        # replay nor the automatic browser retry may generate another turn.
        headers = {"Origin": host, "Host": urlsplit(host).netloc,
                   "X-Galpi-Workspace": request.headers["x-galpi-workspace"],
                   "X-Galpi-Request": request.headers["x-galpi-request"],
                   "Content-Type": "application/json"}
        with httpx.Client(verify=tls, cookies=dict(member.cookies), trust_env=False, timeout=10) as client:
            def duplicate(expected):
                response = client.post(f"https://{LOCAL}:{standby_port}" + urlsplit(request.url).path,
                                       headers=headers, content=request.post_data_buffer)
                assert response.status_code == 200, response.status_code
                events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
                assert events[-1] == {"type": "done", "value": {"status": expected,
                                                                "turn": response.headers["x-galpi-turn"]}}
                return response

            running = duplicate("running")
            assert counts[:] == [1, 0, 1, 2], counts[:]
            with app.db() as db:
                rows = db.execute("SELECT id,status FROM turns").fetchall()
                assert len(rows) == 1 and rows[0]["status"] == "running"
                assert rows[0]["id"] == running.headers["x-galpi-turn"]
            release.set()
            wait(committed, "first answer commit")
            replay = duplicate("completed")
            assert replay.headers["x-galpi-turn"] == running.headers["x-galpi-turn"]
            assert replay.headers["x-galpi-chat"] == running.headers["x-galpi-chat"]
        assert counts[:] == [1, 0, 1, 3], counts[:]
        start_time = monotonic()
        relay.backend = standby_port
        first.kill()
        first.join(5)
        assert first.exitcode == -9
        answer = page.locator(".transcript article .markdown").last
        expect(answer).to_have_text("기본 응답", timeout=30000)
        recovered = round(monotonic() - start_time, 3)
        assert counts[3] == 4 and second.is_alive()
        button = page.get_by_role("button", name="proof.txt · 원본 다운로드")
        with page.expect_download(timeout=15000) as event:
            button.click()
        assert event.value.path().read_bytes() == FILE
        # The active-turn slot has been returned. Only the per-model minute
        # limit applies to a new send, while the receipt above still works.
        with peer.expect_response(lambda r: r.url.endswith(OPEN)) as limited:
            peer.get_by_role("button", name="전송", exact=True).click()
        response = limited.value
        assert response.status == 429 and 1 <= int(response.headers["retry-after"]) <= 60
        expect(peer.get_by_text("선택한 모델이 분당 처리할 수 있는 요청 수에 도달했습니다.", exact=False).first).to_be_visible()
        expect(editor).to_have_value("다른 요청")
        assert counts[2:] == [1, 5]
        print("PASS minute limit 429 after recovery, draft retained", flush=True)
        with app.db() as db:
            usage = db.execute("""SELECT sum(calls),sum(input_tokens),sum(output_tokens),sum(missing_usage)
                                  FROM galpi_model_usage""").fetchone()
            assert tuple(usage) == (1, 17, 3, 0)
            assert db.execute("SELECT count(*) FROM chats").fetchone()[0] == 1
            rows = db.execute("SELECT id,status,answer FROM turns").fetchall()
            assert len(rows) == 1 and rows[0]["status"] == "completed"
            assert rows[0]["id"] == replay.headers["x-galpi-turn"]
            assert rows[0]["answer"] == answer.inner_text()
        api = urlsplit(request.url).path.removesuffix(OPEN)
        assert api in (LUNA, SOLAR)
        chat = api + "/chats/" + replay.headers["x-galpi-chat"]
        source = member.get(chat).json()["turns"][0]["attachments"][0]
        download = api + "/files/" + source + "/download"
        with httpx.Client(base_url=host, verify=tls, cookies=dict(member.cookies), trust_env=False,
                          headers={"Origin": host, "X-Galpi-Workspace": member.headers["X-Galpi-Workspace"]}) as owner:
            assert owner.get(chat).status_code == 200
            assert owner.get(download).content == FILE
        with httpx.Client(base_url=host, verify=tls, cookies=dict(other.cookies), trust_env=False,
                          headers={"Origin": host, "X-Galpi-Workspace": other.headers["X-Galpi-Workspace"]}) as client:
            assert client.get(chat).status_code == 404
            assert client.get(download).status_code == 404
        (root / "drain-1").touch()
        assert probes.get(host + "/health/ready").status_code == 503
        assert probes.get(host + "/health/live").status_code == 200
        assert probes.get(host + "/work/").status_code == 503
        assert counts[:2] == [1, 0]
        print(json.dumps(dict(recovery_seconds=recovered, calls=counts[:2], posts=counts[2:], refused=2, usage=1,
                              chats=1, turns=1, attachment_bytes=len(FILE), foreign_denials=2)), flush=True)


if __name__ == "__main__":
    main()
