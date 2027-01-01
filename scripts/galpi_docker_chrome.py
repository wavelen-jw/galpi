"""Exercise the isolated Compose edge via an ephemeral loopback TLS terminator."""
from contextlib import suppress
import json
import select
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import ssl
import subprocess
import threading

from playwright.sync_api import expect, sync_playwright
from scripts.galpi_docker_fixture import DATA
from scripts.qa_tools import qa_tool


def browser_check(stack, folder, gateway, compose):
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run([qa_tool("openssl"), "req", "-newkey", "rsa:2048", "-x509", "-days", "1",
                    "-nodes", "-subj", "/CN=galpi.test", "-addext", "subjectAltName=DNS:galpi.test,DNS:editor.galpi.test",
                    "-keyout", str(key), "-out", str(cert)], stderr=subprocess.DEVNULL, check=True)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)

    class Relay(BaseRequestHandler):
        def handle(self):
            with suppress(OSError), tls.wrap_socket(self.request, server_side=True) as browser:
                with socket.create_connection((gateway, 8080), timeout=10) as upstream:
                    browser.settimeout(10)
                    peers = {browser: upstream, upstream: browser}
                    while True:
                        ready = [browser] if browser.pending() else select.select(list(peers), [], [], 30)[0]
                        if not ready:
                            return
                        for source in ready:
                            chunk = source.recv(65536)
                            if not chunk:
                                return
                            peers[source].sendall(chunk)

    server = stack.enter_context(ThreadingTCPServer(("127.0.0.1", 0), Relay))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stack.callback(server.shutdown)
    pw = stack.enter_context(sync_playwright())
    browser = pw.chromium.launch(channel="chrome", chromium_sandbox=True, args=[
        "--no-proxy-server", "--disable-background-networking", "--disable-extensions",
        f"--host-resolver-rules=MAP galpi.test 127.0.0.1:{server.server_address[1]}, "
        f"MAP editor.galpi.test 127.0.0.1:{server.server_address[1]}, MAP * ~NOTFOUND"])
    stack.callback(browser.close)
    context = browser.new_context(ignore_https_errors=True, service_workers="block")
    stack.callback(context.close)
    # These cookies never leave the ephemeral test context or appear on the command line.
    state = json.loads(compose("exec", "-T", "web-b", "cat", "/data/galpi/.docker-qa"))
    origin = "https://galpi.test"
    for cookie in state["headers"]["Cookie"].split("; "):
        name, value = cookie.split("=", 1)
        context.add_cookies([dict(name=name, value=value, url=origin, httpOnly=True, secure=True)])
    page = context.new_page()

    def check():
        page.goto(origin + "/work/", wait_until="domcontentloaded")
        notice = page.get_by_text("현재 사용할 수 있는 내부 AI가 없습니다.", exact=False)
        expect(notice.first).to_be_visible(timeout=15000)
        field = page.get_by_placeholder("질문을 미리 작성할 수 있습니다")
        field.fill("Docker QA")
        expect(field).to_have_value("Docker QA")
        field.clear()
        page.get_by_role("button", name="문서함", exact=True).click()
        original = page.get_by_role("button", name="원본 다운로드 · docker-qa.txt v1", exact=True)
        expect(original).to_have_count(1)
        with page.expect_download(timeout=15000) as received:
            original.click()
        download = received.value
        if download.suggested_filename != "docker-qa.txt" or download.path().read_bytes() != DATA:
            raise RuntimeError("Chrome attachment mismatch")
        download.delete()
        page.keyboard.press("Escape")
        print("PASS Chrome", browser.version, "offline mode, input, single original download", flush=True)

    invite = ""

    def collaboration(phase):
        from scripts.galpi_panel_browser import btn, text, title
        nonlocal invite
        step = "create"
        try:
            if phase == "create":
                btn(page, "공동편집").click()
                btn(page, "새 문서").click()
                page.get_by_placeholder("예시  1월 업무계획").fill("Docker협업")
                btn(page, "공동편집 링크 만들기").click()
                invite = page.get_by_label("공동편집 초대 링크").input_value()
                if not invite.startswith((origin + "/#join=", origin + "/work/#join=")):
                    raise ValueError("unexpected invitation")
                step = "owner sync"
                btn(page, "문서 열기").click()
                status = page.locator(".shared-pane .editor-status")
                expect(status).to_contain_text("동기화됨", timeout=30000)
            step = "invite"
            guest = browser.new_page(ignore_https_errors=True, service_workers="block")
            guest.goto(invite)
            guest.get_by_label("이름", exact=True).fill("도커")
            btn(guest, "참여하기").click()
            step = "guest sync"
            expect(guest.get_by_role("status")).to_have_text("동기화됨", timeout=25000)
            frame = guest.frame_locator("iframe")
            step = "content"
            if phase == "create":
                title(guest, frame)
                guest.keyboard.type("DockerPair")
                frame = page.frame_locator(".shared-pane iframe")
            for _ in range(120):
                if "DockerPair" in text(frame):
                    break
                guest.wait_for_timeout(100)
            else:
                raise AssertionError("missing edit")
            if phase == "create":
                step = "save"
                page.bring_to_front()
                btn(page, "버전 저장").click()
                expect(status).to_contain_text("v2", timeout=20000)
                page.goto("about:blank")
            guest.close()
        except Exception as exc:
            # Invitation fragments and cookies must never appear in tracebacks.
            raise RuntimeError(f"Link {phase} {step} failed ({type(exc).__name__})") from None
        print("PASS Chrome shared document", phase, flush=True)

    return check, collaboration
