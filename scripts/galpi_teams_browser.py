"""Run with a pinned Onedit Link ZIP and a Galpi development build, in temporary local storage."""

import os
import tarfile
import sys
import tempfile
import subprocess
import time
import json
import zipfile
import hashlib
import threading
import socket
import shutil
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect
import uvicorn
from tests.core.test_app import Recorder
from galpi.backend import api
from galpi.backend.preview import ConversationArchive, new_access_codes
from galpi.backend.runtime import Luna
from galpi.website import Site, private

OUT = Path(os.getenv("GALPI_QA_OUT", "output/playwright/galpi-teams")).resolve()
KIT = Path(sys.argv[1]).resolve()
TEST_PG = os.getenv("GALPI_TEST_PG") == "1"
LINK_205 = "b1a69b12aa611572ad2ba0cb148aee2636bef85dcf7347cb7647e76334bf7165"
LINK_204 = "6d295b1c129c215a45396a56eecf63a1869fdae6c683324f7f2f91dfcbbf9c92"
LINK_202 = "6b40e5d628582b6c58ef605700f2f202a00351739c4b588774c7c29094576a59"
LINK_200 = "94b290f428715f7004a48a9c3f354877dbbe8fefd730a76f0225c8ece467816a"
FIXTURE = Path(
    os.environ.get(
        "GALPI_LINK_FIXTURE",
        (KIT if (KIT / "fixtures").is_dir() else KIT.parent.parent)
        / "fixtures/team-v1.hwpx",
    )
).resolve()
assert (OUT / "dist" / "index.html").is_file(), "Build Galpi first"
for env_key in tuple(os.environ):
    if env_key.startswith(("CHATNEXT_", "GALPI_", "ASTRA_", "OPENAI_", "UPSTAGE_")):
        del os.environ[env_key]


@contextmanager
def init(tmp):
    if KIT.is_dir():
        path = KIT / "onedit-link-workspace.tar.gz"
        public = path.is_file()
        if public:
            assert hashlib.sha256(path.read_bytes()).hexdigest() in (
                LINK_205,
                LINK_204,
                LINK_202,
                LINK_200,
                "a2277ecfe9209bec0bdf1ddfba986fc7c5bc1fd06fc92f4e83a2126b364bbf54",
                "63536b412cafc8f12bb03a8ca45412e9d873b72e51a95184b8fa553307bcdfdf",
            )
        else:
            meta = json.loads((KIT / "READY.json").read_bytes())
            path = KIT / "link-workspace.tar.gz"
            key = hashlib.sha256(path.read_bytes()).hexdigest()
            assert key in {
                "b05af523fe64acf350c5586726f6183206d652a2dfc713d4c24493b714e21d3a",
                "8212c8cc576ecac77397269460929f79a24e2b332ced3863479c2676b007cbce",
                "606e81915bbed15b2aae4832a2f689af301da472bee0ba446c5914bf05a13471",
            }
            assert key == meta["artifacts"][path.name]
        with tarfile.open(path) as archive:
            archive.extractall(tmp / "server" if public else tmp, filter="data")
        kit = tmp / "server"
        subprocess.run(
            ["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=kit, check=True
        )
        original = FIXTURE.read_bytes()
        assert (
            hashlib.sha256(original).hexdigest()
            == "20c60c2b7fb844fa779d168a7658a443a4625b517a82e8067fbd66bbdabb15f8"
        )
        (kit / "공동작성.hwpx").write_bytes(original)
        (OUT / "공동작성-v1.hwpx").write_bytes(original)
    else:
        kit = legacy(tmp)
    js = kit / "test-only.mjs"
    js.write_text("""import {startWorkspace} from './workspace-server.mjs';
import {createInterface} from 'node:readline';
const open=resume=>startWorkspace('./local-runs',{workers:1,cacheMiB:64,resume});
let s=await open(false); console.log('started');
for await (const line of createInterface({input:process.stdin})){
  await s.close();
  if(line!=='restart')process.exit(0);
  s=await open(true);console.log('resumed')
}""")
    dev = (
        KIT.is_dir()
        and public
        and hashlib.sha256(path.read_bytes()).hexdigest()
        in (
            LINK_204,
            LINK_202,
            LINK_200,
            "a2277ecfe9209bec0bdf1ddfba986fc7c5bc1fd06fc92f4e83a2126b364bbf54",
        )
    )
    if dev:
        from galpi_panel_181 import workspace

        runner = workspace(kit)
        private_file, restart_link = next(runner)
    else:
        proc = subprocess.Popen(
            ["node", str(js)], cwd=kit, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        private_file = kit / "local-runs/private.json"
    try:
        if not dev:
            assert proc.stdout and proc.stdout.readline() == b"started\n"
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        host = "https://galpi.test:" + str(port)
        os.environ.update(
            GALPI_LINK_PRIVATE=str(private_file),
            GALPI_LINK_RUNTIME=str(kit / "runtime"),
            GALPI_ONEDIT_HOST_ORIGIN=host,
            GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.galpi.test:" + str(port),
            CHATNEXT_EMBEDDING="lexical",
        )
        os.chdir(tmp)
        (tmp / "dist").symlink_to(OUT / "dist")
        subprocess.run(
            [
                "openssl",
                "req",
                "-new",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-x509",
                "-days",
                "1",
                "-subj",
                "/CN=galpi.test",
                "-keyout",
                "k.pem",
                "-out",
                "c.pem",
            ],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        one, two = Recorder(), Recorder()
        one.key, two.key = Luna.key, "comparison/solar-mini-4-5-261203/fixture"
        if TEST_PG:
            from galpi.pg_primary import initialize, postgres
            from uuid import uuid4

            with postgres() as pg:
                initialize(tmp / "work", pg, "galpi_browser" + uuid4().hex)
        work = private(tmp / "work", one, two)
        config, codes = new_access_codes()
        auth = tmp / "access.json"
        auth.write_text(json.dumps(config))
        data = tmp / "archive.json"
        data.write_text(
            json.dumps([{"kind": "reference", "turns": [{"archive_files": []}]}])
        )
        os.environ.update(
            CHATNEXT_PREVIEW_EXAMPLES=str(data),
            CHATNEXT_PREVIEW_ARCHIVE=str(data),
            CHATNEXT_ARCHIVE_ACCESS_FILE=str(auth),
        )
        site = Site.members(
            api.create_app(tmp / "guest", Recorder()),
            work,
            ConversationArchive(data, auth),
        )
        site.recorders = (one, two)

        def restart():
            import select

            proc.stdin.write(b"restart\n")
            proc.stdin.flush()
            assert (
                select.select([proc.stdout], [], [], 24)[0]
                and proc.stdout.readline() == b"resumed\n"
            )

        site.restart = restart_link if dev else restart
        server = uvicorn.Server(
            uvicorn.Config(
                site,
                host="127.0.0.1",
                port=port,
                access_log=False,
                log_level="warning",
                ssl_keyfile="k.pem",
                ssl_certfile="c.pem",
                lifespan="off",
                ws="websockets-sansio",
            )
        )
        thr = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thr.start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.04)
        assert server.started
        try:
            yield kit, host, codes["invite"], site
        finally:
            server.should_exit = True
            thr.join(6)
    finally:
        if dev:
            runner.close()
        elif proc.poll() is None:
            proc.communicate(b"q\n", timeout=8)


def legacy(tmp):
    assert (
        hashlib.sha256(KIT.read_bytes()).hexdigest()
        == "91524c6f8689e03163e19570368e26e2e552df45651c54ae1d4c802027c36b53"
    )
    with zipfile.ZipFile(KIT) as z:
        root = tmp.resolve()
        for entry in z.infolist():
            target = (root / entry.filename).resolve()
            if not target.is_relative_to(root):
                raise ValueError("invalid_kit_path")
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(entry) as src, target.open("xb") as dest:
                    shutil.copyfileobj(src, dest)
    kit = tmp / "Onedit-Link-Lab-1.7.16"
    return kit


def btn(p, label):
    return p.get_by_role("button", name=label, exact=True)


def watch(p):
    p.set_default_timeout(13500)
    p.on("pageerror", lambda e: print("pageerror", str(e)[:130]))
    p.on(
        "response",
        lambda r: (
            print("step", r.status, urlsplit(r.url).path.split("/")[-1])
            if r.request.method == "POST"
            and any(x in r.url for x in ("/panel/", "/shared/", "/link/open"))
            else None
        ),
    )

    def dialog(d):
        if getattr(p, "protect_private", False):
            p.private_prompt = d.message
            d.dismiss()
        else:
            d.accept()

    p.on("dialog", dialog)
    p.on(
        "response",
        lambda r: (
            print("HTTP", r.status, urlsplit(r.url).path.split("/")[-1][:50])
            if r.status >= 400
            else None
        ),
    )


def run(kit, host, code, site, browser):
    def user(i):
        c = browser.new_context(
            ignore_https_errors=True,
            viewport={"width": 390, "height": 844}
            if "--mobile-save" in sys.argv
            else {"width": 1340, "height": 860},
            accept_downloads=True,
        )
        c.on("page", watch)
        p = c.new_page()
        if (
            (KIT / "READY.json").is_file()
            and json.loads((KIT / "READY.json").read_bytes()).get("version") == "1.8.1"
            and i == "a"
        ):
            from galpi_panel_181 import inventory

            inventory(p, OUT, KIT)
        p.goto(host + "/", wait_until="domcontentloaded")
        r = p.evaluate(
            """async data=>(await fetch('/work/account/register',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})).status""",
            {
                "email": i + "@example.org",
                "name": {"a": "김하늘", "b": "이강민", "c": "정수진"}[i],
                "code": code,
            },
        )
        assert r == 201, r
        p.goto(host + "/", wait_until="domcontentloaded")
        if "--mobile-save" in sys.argv:
            return p
        launcher = btn(p, "업무공간")
        launcher.press("Enter")
        if i == "a":
            expect(btn(p, "공유 업무공간")).to_be_visible()
            p.keyboard.press("Escape")
            expect(launcher).to_be_focused()
            launcher.press("Enter")
        btn(p, "공유 업무공간").click()
        return p

    if "--mobile-save" in sys.argv:
        from galpi_panel_181 import personal_save

        page = user("a")
        try:
            return personal_save(page, OUT, site)
        except Exception:
            page.screenshot(path=OUT / "error.png")
            raise
    if "--personal" in sys.argv:
        from galpi_documents_browser import personal

        page = user("a")
        try:
            return personal(page, OUT)
        except Exception:
            page.screenshot(path=OUT / "personal-error.png")
            print(page.locator("body").inner_text()[-440:])
            raise
    a, b, c = user("a"), user("b"), user("c")
    expect(a.get_by_text("공유 공간을 만들고 동료를 초대하세요.")).to_be_visible()
    btn(a, "＋ 새 공유 공간").click()
    name = a.get_by_label("공유 공간 이름")
    name.fill("   ")
    btn(a, "만들기").click()
    expect(name).to_be_focused()
    expect(name).to_have_accessible_description("공유 공간 이름을 입력해 주세요.")
    name.fill("행정혁신팀")
    btn(a, "만들기").click()
    a.get_by_role("button", name="구성원", exact=False).click()
    expect(a.get_by_text("이 공간의 모든 문서와 이전 버전", exact=False)).to_be_visible()
    expect(a.get_by_label("초대 권한")).to_have_value("read")
    for email, role in [("b", "edit"), ("c", "read")]:
        a.get_by_label("초대할 이메일").fill(email + "@example.org")
        a.get_by_label("초대 권한").select_option(role)
        btn(a, "공간에 초대").click()
        expect(a.get_by_text(email + "@example.org", exact=True)).to_be_visible()
    a.get_by_role("button", name="구성원", exact=False).click()
    if "--joint" in sys.argv:
        from galpi_documents_browser import joint

        try:
            return joint(a, b, c, OUT)
        except Exception:
            a.screenshot(path=OUT / "joint-error.png")
            print(a.locator("body").inner_text()[-440:])
            raise
    a.get_by_label("팀 파일 선택").set_input_files(str(kit / "공동작성.hwpx"))
    expect(a.get_by_text("공동작성.hwpx", exact=True)).to_be_visible()
    a.get_by_text("공동작성.hwpx", exact=True).click()
    expect(btn(a, "v1 본문 보기")).to_be_visible()
    btn(a, "공동작성.hwpx 저장본 다운로드").press("Tab")
    expect(btn(a, "새 버전 올리기")).to_be_focused()
    a.get_by_text("공동작성.hwpx", exact=True).click()
    print("created + invited + file")
    b.bring_to_front()
    b.reload()
    btn(b, "공유 초대 1건 보기").press("Enter")
    expect(b.get_by_text("받은 초대", exact=True)).to_be_visible()
    expect(btn(b, "수락")).to_have_accessible_description(
        "수락하면 미확정 이전 버전까지 내려받고 기존 검토 의견을 읽을 수 있습니다."
    )
    btn(b, "수락").click()
    expect(b.locator(".team-badge")).to_have_count(0)
    expect(btn(b, "공동편집")).to_be_visible()
    c.get_by_label("공유 업무공간 새로고침").click()
    btn(c, "수락").click()
    c.get_by_text("공동작성.hwpx", exact=True).click()
    assert not btn(c, "공동편집").count()
    c.get_by_label("검토 의견").fill("추진일정을 확인해 주세요.")
    for _ in range(2):
        c.get_by_text("공동작성.hwpx", exact=True).click()
    expect(c.get_by_label("검토 의견")).to_have_value("추진일정을 확인해 주세요.")
    btn(c, "등록").click()
    expect(c.get_by_text("추진일정을 확인해 주세요.", exact=True)).to_be_visible()
    c.set_viewport_size({"width": 390, "height": 844})
    c.screenshot(path=OUT / "review-mobile.png")
    print("read-only review")

    if KIT.is_dir():
        from galpi_panel_browser import verify

        return verify(a, b, c, site, OUT)

    def enter(p, again=False):
        with p.context.expect_page() as pop:
            btn(p, "공동편집").click()
        page = pop.value
        page.wait_for_url("**/link/?room=**", timeout=30000)
        print(
            "popup",
            urlsplit(page.url).path,
            page.locator("body").inner_text()[-165:],
            p.locator(".team-panel").inner_text()[:130],
        )
        page.locator("#co-join").click(timeout=26000)
        page.locator("#co-bar[data-mode=live]").wait_for(timeout=26000)
        page.wait_for_timeout(1600)
        print("state", page.locator("#co-bar").inner_text()[:190])
        page.screenshot(path=OUT / ("edit" + str(again) + ".png"))
        return page

    with a.expect_request(
        lambda req: "/live?" in req.url and "action=join" in req.url
    ) as opening:
        p = enter(a)
    # A stale tab cannot end this room, even with an administrator session.
    opening_request = opening.value
    bad = opening_request.url.replace("action=join", "action=end")
    response = a.evaluate(
        """async ([url,w])=> (await fetch(url, {method:'POST',
      headers:{'X-Galpi-Workspace':w}})).status""",
        [bad, opening_request.headers["x-galpi-workspace"]],
    )
    assert response == 409
    print("stale end rejected")
    q = enter(b, True)
    print("team sessions connected")
    for page, t in [(p, "Alpha"), (q, "Beta")]:
        page.locator("#pages .page").first.click(position={"x": 134, "y": 130})
        page.keyboard.press("Home" if t == "Alpha" else "End")
    for page, t in [(p, "Alpha"), (q, "Beta")]:
        page.keyboard.insert_text(t)
    for page in (p, q):
        expect(page.locator("#co-bar")).to_contain_text("버전 2", timeout=15000)
        print("edit", page.locator("#co-bar").inner_text()[:160])
    p.screenshot(path=OUT / "together.png")
    a.screenshot(path=OUT / "library.png")
    btn(a, "버전 저장").click()
    a.wait_for_timeout(900)
    print("save", a.locator(".team-panel").inner_text()[:225])
    expect(a.get_by_text("저장본 v2", exact=False)).to_be_visible()
    btn(a, "버전 저장").click()
    expect(a.get_by_text("이미 저장된 버전입니다.")).to_be_visible()

    def download(ver):
        with a.expect_download() as dl:
            btn(a, "공동작성.hwpx 저장본 다운로드").click()
        f = OUT / ("team-v%d.hwpx" % ver)
        dl.value.save_as(str(f))
        with zipfile.ZipFile(f) as z:
            assert z.testzip() is None
            raw = z.read("Contents/section0.xml").decode()
            print("snapshot", ver, "Alpha" in raw, "Beta" in raw)
            return raw

    raw = downloaded_second = download(2)
    assert "Alpha" in raw and "Beta" in raw
    # The reviewer's signed-in browser cannot use a copied editing address.
    copied = c.context.new_page()
    assert copied.goto(q.url).status == 403
    copied.close()
    q.close()
    b.get_by_label("공유 업무공간 새로고침").click()
    expect(b.get_by_text("저장본 v2", exact=False)).to_be_visible()
    q = enter(b, True)
    q.locator("#pages .page").first.click(position={"x": 134, "y": 130})
    q.keyboard.press("Control+z")
    q.wait_for_timeout(800)
    btn(a, "버전 저장").click()
    expect(a.get_by_text("저장본 v3", exact=False)).to_be_visible()
    raw = download(3)
    assert "Alpha" in raw and "Beta" not in raw
    a.get_by_role("button", name="구성원", exact=False).click()
    a.get_by_label("이강민 권한").select_option("read")
    q.wait_for_timeout(1800)
    print("revoked", q.locator("#co-bar").inner_text()[:150])
    assert q.reload().status == 403
    btn(a, "문서 관리").click()
    btn(a, "저장하고 모두의 편집 종료").click()
    expect(btn(a, "버전 저장")).to_have_count(0)
    a.get_by_text("공동작성.hwpx", exact=True).click()
    expect(a.get_by_text("추진일정을 확인해 주세요.", exact=True)).to_be_visible()
    btn(a, "v2 확정본 지정").click()
    expect(a.get_by_text("저장본 v3 · 확정 v2", exact=False)).to_be_visible()
    a.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=host)
    a.bring_to_front()
    btn(a, "v2 링크 복사").click()
    expect(a.get_by_text("v2 링크를 복사했습니다.", exact=False)).to_be_visible()
    link = a.evaluate("navigator.clipboard.readText()")
    assert link.startswith(host + "/#team=")
    target = c.context.new_page()
    target.goto(link, wait_until="domcontentloaded")
    expect(target.get_by_text("v2 저장본 · 추출 본문")).to_be_visible(timeout=20000)
    expect(target.locator(".team-text")).to_contain_text("Beta")
    assert not btn(target, "공동편집").count()
    with target.expect_download() as dl:
        btn(target, "v2 다운로드").click()
    assert dl.value.path().read_bytes() == (OUT / "team-v2.hwpx").read_bytes()
    target.screenshot(path=OUT / "shared-version.png")
    target.close()
    print("recipient opened v2 while latest was v3")
    btn(a, "v2 새 버전으로 복원").click()
    expect(a.get_by_text("저장본 v4 · 확정 v2", exact=False)).to_be_visible()
    assert download(4) == downloaded_second
    assert (OUT / "team-v4.hwpx").read_bytes() == (OUT / "team-v2.hwpx").read_bytes()
    a.screenshot(path=OUT / "history.png")
    p.close()
    p = enter(a)
    expect(p.locator("#co-bar[data-mode=live]")).to_be_visible()
    btn(a, "문서 관리").click()
    btn(a, "저장하고 모두의 편집 종료").click()
    expect(btn(a, "버전 저장")).to_have_count(0)
    expect(a.get_by_text("저장본 v4 · 확정 v2", exact=False)).to_be_visible()
    print("restored bytes and reopened")
    print("PASS")


with (
    tempfile.TemporaryDirectory(prefix="galpi-test-") as tmp,
    init(Path(tmp)) as args,
    sync_playwright() as pw,
):
    browser = pw.chromium.launch(
        executable_path=os.environ.get("CHROME_BIN", "/usr/bin/google-chrome"),
        args=[
            "--host-resolver-rules=MAP *.galpi.test 127.0.0.1,MAP galpi.test 127.0.0.1",
            "--no-proxy-server",
        ],
    )
    try:
        run(*args, browser)
    finally:
        browser.close()
