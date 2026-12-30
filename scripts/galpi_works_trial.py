"""Loopback-only Galpi member site with a disposable isolated_postgres.sh database.

smoke uses a local HTTPS OAuth fixture. serve requires intentional member login
with the dedicated test application and mailbox. Neither mode sends email.
"""

import argparse
import base64
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import uvicorn

from scripts import galpi_works_setup as setup
from scripts.stage_onedit import read_workspace_archive, unpack_local_tree
from scripts.qa_tools import qa_tool

HOST, EDITOR = setup.HOST, setup.EDITOR
PORT = urlsplit(HOST).port


def isolate():
    # Require the temporary, local-only PostgreSQL cluster, never an inherited database URL.
    pg = Path(os.getenv("PGHOST", ""))
    if (
        pg.parent != Path(tempfile.gettempdir())
        or not re.fullmatch(r"galpi-check\.[a-zA-Z0-9]+", pg.name)
        or os.getenv("GALPI_TEST_PG") != "1"
    ):
        raise RuntimeError("isolated_postgres.sh required")
    setup.private(pg, folder=True)
    if not (pg / ".s.PGSQL.5432").is_socket():
        raise RuntimeError("local socket required")
    for name in list(os.environ):
        if name.startswith(("PG", "CHATNEXT_", "GALPI_", "ONEDIT_", "OPENAI_", "UPSTAGE_", "ASTRA_")):
            del os.environ[name]
    os.environ.update(
        PGHOST=str(pg),
        PGDATABASE="postgres",
        CHATNEXT_EMBEDDING="lexical",
        HF_HUB_OFFLINE="1",
        GALPI_ONEDIT_HOST_ORIGIN=HOST,
        GALPI_ONEDIT_EDITOR_ORIGIN=EDITOR,
    )


def pin(certificate):
    cert = x509.load_pem_x509_certificate(certificate.read_bytes())
    public = cert.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(public).digest()).decode()


def tls(tmp):
    cert, key = tmp / "trial.crt", tmp / "trial.key"
    subprocess.run(
        [
            qa_tool("openssl"),
            "req",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-x509",
            "-days",
            "1",
            "-subj",
            "/CN=galpi.localhost",
            "-addext",
            "basicConstraints=critical,CA:FALSE",
            "-addext",
            "subjectAltName=DNS:galpi.localhost,DNS:editor.galpi.localhost",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


def verified_version(dist, payload):
    """Check the built editor and the exact server bytes before extracting or running anything."""
    from galpi.team_panel import KITS
    from scripts.stage_onedit import DEV_LINKS

    version = json.loads((dist / "onedit.json").read_bytes())["version"]
    app = (dist / "onedit-live.app").read_text().strip()
    manifest = (dist / "onedit-live.sha256").read_text().strip()
    if not any(
        (app, manifest, version) == (key[0], pin[0], pin[2]) for key, pin in KITS.items()
    ) or hashlib.sha256(payload).hexdigest() != DEV_LINKS.get(version):
        raise ValueError("Onedit build and server must use the same verified collaboration kit")
    return version


@contextmanager
def onedit(tmp, archive):
    payload = read_workspace_archive(archive)
    version = verified_version(tmp / "dist", payload)
    work = tmp / "onedit"
    unpack_local_tree(payload, work)
    del payload
    child = subprocess.Popen(
        [qa_tool("node"), "start-workspace.mjs", "--new"],
        cwd=work,
        env={"PATH": os.environ["PATH"], "ONEDIT_HIDE_OWNER_URL": "1", "ONEDIT_WORKERS": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(300):
            files = list(work.glob("local-runs/work-*/private.json"))
            if files:
                os.environ.update(GALPI_LINK_PRIVATE=str(files[0]), GALPI_LINK_RUNTIME=str(work / "runtime"))
                yield version
                return
            if child.poll() is not None:
                break
            time.sleep(0.1)
        raise RuntimeError("Onedit failed to start")
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=20)


def member_site(tmp):
    from galpi.backend import api
    from galpi.backend.preview import ConversationArchive, new_access_codes
    from galpi.backend.runtime import Luna
    from galpi.pg_primary import initialize, postgres
    from galpi.website import Site, private
    from tests.core.test_app import Recorder

    with postgres() as pg:
        initialize(tmp / "work", pg, "galpi_trial_" + uuid4().hex)
    one, two = Recorder(), Recorder()
    one.key, two.key = Luna.key, "comparison/solar-mini-4-5-261203/fixture"
    work = private(tmp / "work", one, two)
    config, codes = new_access_codes()
    auth, data = tmp / "access.json", tmp / "archive.json"
    auth.write_text(json.dumps(config))
    data.write_text("[]")
    os.environ.update(
        CHATNEXT_PREVIEW_EXAMPLES=str(data),
        CHATNEXT_PREVIEW_ARCHIVE=str(data),
        CHATNEXT_ARCHIVE_ACCESS_FILE=str(auth),
    )
    site = Site.members(api.create_app(tmp / "guest", Recorder()), work, ConversationArchive(data, auth))
    if not getattr(site.team_link, "panel", False):
        raise RuntimeError("Onedit not available")
    return site, codes["invite"]


@contextmanager
def https(site, cert, key):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", PORT))
        server = uvicorn.Server(
            uvicorn.Config(
                site,
                host="127.0.0.1",
                port=PORT,
                access_log=False,
                log_level="warning",
                ssl_keyfile=str(key),
                ssl_certfile=str(cert),
                lifespan="on",
                ws="websockets-sansio",
                proxy_headers=False,
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(150):
                if server.started:
                    yield thread
                    return
                if not thread.is_alive():
                    break
                time.sleep(0.1)
            raise RuntimeError("HTTPS not available")
        finally:
            server.should_exit = True
            thread.join(10)


def smoke(lab, cert, invite, version):
    from playwright.sync_api import sync_playwright, expect

    pins = pin(cert) + "," + pin(Path(lab.ca))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROME_BIN", "/usr/bin/google-chrome"),
            args=["--ignore-certificate-errors-spki-list=" + pins, "--no-proxy-server"],
        )
        try:
            page = browser.new_page()
            page.goto(HOST + "/")
            page.get_by_role("link", name="회원가입", exact=True).click()
            page.locator("#account-email").fill("trial@example.org")
            page.locator("#account-name").fill("시험 총괄자")
            page.locator("#signup-code").fill(invite)

            def button(label):
                return page.get_by_role("button", name=label, exact=True)

            button("가입하고 비밀번호 받기").click()
            button("보관했어요. 시작하기").click()
            button("자료 취합").click()
            start = button("보낸 메일에서 회신 모으기")
            picker = page.get_by_role("dialog", name="보낸 요청 메일 선택", exact=True)
            account = page.locator(".collection-account")
            settings = account.locator("details")

            def manage():
                # A completed grant replaces the pending controls with a collapsed menu.
                expect(settings).to_be_visible(timeout=15000)
                expect(picker).to_have_count(0)
                if settings.get_attribute("open") is None:
                    settings.locator("summary").click()
                expect(button("네이버웍스 재인증")).to_be_enabled()

            # A provider can sever the opener's window reference before the user approves.
            def pause_login(route):
                route.fulfill(
                    content_type="text/html; charset=utf-8",
                    headers={
                        "Cross-Origin-Opener-Policy": "same-origin",
                        "Cache-Control": "no-store",
                        "Referrer-Policy": "no-referrer",
                    },
                    body='<button onclick="location.reload()">계속</button>',
                )

            page.context.route(
                lambda url: url.startswith(lab.settings["authorize_url"] + "?"), pause_login, times=1
            )
            expect(start).to_contain_text("네이버웍스에 연결")
            with page.expect_popup() as opened:
                start.click()
            popup = opened.value
            proceed = popup.get_by_role("button", name="계속", exact=True)
            expect(proceed).to_be_visible()
            page.bring_to_front()
            for _ in range(2):
                response = page.wait_for_event(
                    "response", predicate=lambda r: r.url.endswith("/collections/mail"), timeout=10000
                )
                if not response.ok or lab.calls["authorize"]:
                    raise RuntimeError("OAuth waiting check failed")
                expect(account.get_by_role("status")).to_contain_text("인증 결과를 기다리고 있습니다.")
                expect(account.get_by_role("alert")).to_have_count(0)
                expect(account.get_by_role("button", name="인증 다시 시작", exact=True)).to_be_enabled()
            popup.bring_to_front()
            proceed.click()
            if not popup.is_closed():
                popup.wait_for_event("close", timeout=15000)
            page.bring_to_front()
            # Only a sign-in started from the task card should open the sent-mail picker.
            expect(picker).to_be_visible(timeout=15000)
            expect(picker).to_contain_text("선택할 수 있는 요청 메일이 없습니다.")
            picker.get_by_role("button", name="닫기", exact=True).click()
            manage()
            # A retry must replace the old state. A late redirect from the
            # abandoned window cannot exchange a second code or undo success.
            page.context.route(
                lambda url: url.startswith(lab.settings["authorize_url"] + "?"), pause_login, times=1
            )
            with page.expect_popup() as stale:
                button("네이버웍스 재인증").click()
            late = stale.value.get_by_role("button", name="계속", exact=True)
            expect(late).to_be_visible()
            page.bring_to_front()
            with page.expect_popup() as current:
                button("인증 다시 시작").click()
            if not current.value.is_closed():
                current.value.wait_for_event("close", timeout=15000)
            page.bring_to_front()
            manage()
            late.click()
            expect(stale.value.locator("body[data-error]")).to_be_visible()
            stale.value.close()
            expect(account).to_contain_text("네이버웍스 연결됨")
            expect(account.get_by_role("alert")).to_have_count(0)
            page.once("dialog", lambda event: event.accept())
            with page.expect_response(lambda r: r.url.endswith("/mail/works/disconnect")) as outcome:
                button("네이버웍스 연결 해제").click()
            if not outcome.value.ok:
                raise RuntimeError("disconnect_failed")
            expect(start).to_contain_text("네이버웍스에 연결", timeout=15000)
            expect(settings).to_have_count(0)
            if (lab.calls["authorize"], lab.calls["authorization_code"], lab.calls["revoke"]) != (3, 2, 2):
                raise RuntimeError("OAuth lifecycle failed")
            print(
                json.dumps(
                    dict(
                        redirect=lab.redirect,
                        editor=EDITOR,
                        database="isolated PostgreSQL",
                        browser=browser.version,
                        onedit=version,
                        provider="local HTTPS mock",
                        login="PASS",
                        coop_wait="PASS",
                        retry_and_late_callback="PASS",
                        callback="PASS",
                        revoke="PASS",
                        live_provider="NOT_RUN",
                    )
                )
            )
        finally:
            browser.close()


def startup_message(public_pin, invite):
    # PTY clients consume one value per line. Keep separators out of the values.
    return (
        f"갈피 시험용 웹 {HOST}\n"
        f"인증서 공개키 핀 {public_pin}\n"
        f"이번 실행의 갈피 가입 코드 {invite}"
    )


def launch(options):
    isolate()
    archive = options.archive.resolve()
    dist = options.dist.resolve()
    config = options.directory.resolve()
    os.umask(0o077)
    if options.action == "smoke":
        from scripts.galpi_test_works import WorksLab

        context = WorksLab()
    else:
        setup.status(config, HOST)
        context = nullcontext()
    with tempfile.TemporaryDirectory(prefix="galpi-works-trial-") as temporary, context as lab:
        tmp = Path(temporary)
        if lab is not None:
            lab.configure(HOST)
            setup.status(lab.path.parent, HOST)
        (tmp / "dist").symlink_to(dist)
        os.chdir(tmp)
        cert, key = tls(tmp)
        with onedit(tmp, archive) as version:
            site, invite = member_site(tmp)
            with https(site, cert, key) as running:
                if lab is not None:
                    smoke(lab, cert, invite, version)
                else:
                    with open("/dev/tty", "w", encoding="utf-8") as tty:
                        print(startup_message(pin(cert), invite), file=tty, flush=True)
                    print(
                        "전용 시험 계정만 사용하세요. 연결 해제 후 Ctrl+C로 종료하면 시험 DB와 문서가 삭제됩니다.",
                        flush=True,
                    )
                    running.join()


def main():
    parser = argparse.ArgumentParser(description="네이버웍스 연동용 임시 회원 웹")
    parser.add_argument("action", choices=("smoke", "serve"))
    parser.add_argument("--archive", type=Path, required=True, help="웹 빌드와 같은 키트의 온편집 공동편집 서버 압축 파일")
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--directory", type=Path, default=setup.directory())
    try:
        launch(parser.parse_args())
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        # Never report request URLs or credential contents.
        print("시험 환경을 확인해 주세요.", type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
