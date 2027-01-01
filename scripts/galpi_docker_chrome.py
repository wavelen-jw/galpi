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
                    "-nodes", "-subj", "/CN=galpi.test", "-addext", "subjectAltName=DNS:galpi.test",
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
        f"--host-resolver-rules=MAP galpi.test 127.0.0.1:{server.server_address[1]}, MAP * ~NOTFOUND"])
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

    return check
