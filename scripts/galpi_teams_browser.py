"""Run with the pinned Onedit 2.1 kit and a Galpi development build, in temporary local storage."""

import asyncio
import os
import re
import sys
import tempfile
import subprocess
import time
import json
import zipfile
import hashlib
import select
import threading
import socket
from pathlib import Path
from contextlib import contextmanager, nullcontext
from urllib.parse import urlsplit

from defusedxml import ElementTree as ET
from playwright.sync_api import sync_playwright, expect
import uvicorn
from tests.core.test_app import Recorder
from scripts.stage_onedit import DEV_LINKS, LIVE_KITS, read_workspace_archive, unpack_local_tree
from galpi.backend import api
from galpi.backend.preview import ConversationArchive, new_access_codes
from galpi.backend.runtime import Luna
from galpi.website import Site, private
from scripts.qa_tools import qa_tool

OUT = Path(os.getenv("GALPI_QA_OUT", "output/playwright/galpi-teams")).resolve()
TEAM_TIMINGS = os.getenv("GALPI_TEAM_TIMINGS") == "1"
REPORT = "--collection-report" in sys.argv
REVIEW = "--collection-review" in sys.argv
AGENT = "--collection-agent" in sys.argv or "--dispatch-compact" in sys.argv
OFFICE = "--weekly-office" in sys.argv
CHAIN = OFFICE or "--weekly-chain" in sys.argv
REPEAT = "--weekly-repeat" in sys.argv
MANAGER_CORRECTION = "--weekly-manager-correction" in sys.argv
WEEKLY_MANAGER = "--weekly-manager" in sys.argv or MANAGER_CORRECTION
WEEKLY_DISCOVERY = "--weekly-discovery" in sys.argv
WEEKLY_AUTO = "--weekly-auto" in sys.argv or WEEKLY_DISCOVERY or WEEKLY_MANAGER
REVISION = "--weekly-revision" in sys.argv
PLAN = "--weekly-plan" in sys.argv
PLAN_LEVEL = next((level for level in ("department", "bureau", "agency") if "--weekly-" + level in sys.argv), None)
COMPARE = "--weekly-compare" in sys.argv
WEEKLY = "--collection-weekly" in sys.argv or COMPARE or PLAN_LEVEL is not None
WORKS = REPORT or REVIEW or AGENT or WEEKLY or "--collection-works" in sys.argv
if WORKS:
    from galpi_test_works import WorksLab
if WORKS or "--collection-mail" in sys.argv:
    COLLECTION_FILES = Path(os.getenv("GALPI_COLLECTION_FIXTURES", OUT.parent / "collection-final")).resolve()
KIT = Path(sys.argv[1]).resolve()
KIT_VERSION = json.loads((OUT / "dist/onedit.json").read_bytes())["version"]
assert KIT_VERSION in LIVE_KITS
pin = json.loads((KIT / "PIN.json").read_bytes())
assert pin["app"] == pin["sdkEditor"] == (OUT / "dist/onedit-live.app").read_text().strip()
if "--open" in sys.argv:
    plain_hwp = (Path(".onedit/releases") / KIT_VERSION / "sdk/fixtures/plain.hwp").read_bytes()
DROP_FILE = Path(os.environ["GALPI_EDITOR_DROP_FILE"]).resolve() if "--editor-drop" in sys.argv and os.getenv("GALPI_EDITOR_DROP_FILE") else None
TEST_PG = os.getenv("GALPI_TEST_PG") == "1"
WEB_SWITCH = "--web-switch" in sys.argv
if WEB_SWITCH:
    from scripts.galpi_eval_store import isolated_host
    isolated_host()
    if not __debug__ or set(sys.argv[2:]) != {"--web-switch", "--open", "--https-only", "--coauthor"}:
        raise ValueError("web switch requires only the isolated coauthor HTTPS lab")
FIXTURE = Path(
    os.environ.get(
        "GALPI_LINK_FIXTURE",
        (KIT if (KIT / "fixtures").is_dir() else KIT.parent.parent)
        / "fixtures/team-v1.hwpx",
    )
).resolve()
assert (OUT / "dist" / "index.html").is_file(), "Build Galpi first"
FIXTURE_SHA256 = "20c60c2b7fb844fa779d168a7658a443a4625b517a82e8067fbd66bbdabb15f8"
if "--presence" in sys.argv and os.environ.get("GALPI_LINK_FIXTURE"):
    FIXTURE_SHA256 = os.environ.get("GALPI_PRESENCE_FIXTURE_SHA256", FIXTURE_SHA256)
keep_for_report = {"GALPI_SYNTHETIC_WORKS_FIXTURES"} if REPORT else set()
if "--live-synthetic" in sys.argv:
    flags = set(sys.argv[2:])
    if not TEST_PG or not (
        flags == {"--open", "--weekly-compare", "--live-synthetic"}
        or flags == {"--open", "--weekly-plan", "--live-synthetic"}
        or flags == {"--open", "--weekly-chain", "--live-synthetic"}
        or flags == {"--open", "--weekly-repeat", "--live-synthetic"}
        or flags == {"--open", "--weekly-auto", "--live-synthetic"}
        or flags == {"--open", "--weekly-discovery", "--live-synthetic"}
        or flags == {"--open", "--weekly-manager", "--live-synthetic"}
        or flags == {"--open", "--weekly-manager-correction", "--live-synthetic"}
        or flags == {"--open", "--weekly-revision", "--live-synthetic"}
        or flags == {"--open", "--weekly-department", "--live-synthetic"}
        or flags == {"--open", "--weekly-bureau", "--live-synthetic"}
        or flags == {"--open", "--weekly-agency", "--live-synthetic"}
        or flags - {"--field-notes"} == {"--open", "--collection-report", "--live-synthetic"}
        or flags - {"--agent-document"} == {"--open", "--collection-agent", "--live-synthetic"}
        or flags - {"--agent-mixed"} == {"--open", "--collection-agent", "--live-synthetic"}
        or flags - {"--agent-followup"} == {"--open", "--collection-agent", "--live-synthetic"}
    ):
        raise ValueError("Only isolated synthetic collection scenarios may use the model")
    keep_for_report.update({"GALPI_TEST_PG", "CHATNEXT_APPROVED_KEY_FILE"})
for env_key in tuple(os.environ):
    if env_key == "GALPI_TEST_PG" or env_key in keep_for_report:
        continue
    if env_key.startswith(("CHATNEXT_", "GALPI_", "ASTRA_", "OPENAI_", "UPSTAGE_")):
        del os.environ[env_key]


if WEB_SWITCH:
    os.environ.update(GALPI_ROLE="web", GALPI_LIVE_SHARED="1", GALPI_TOOL_BUNDLES="0")


def _workspace_ready(proc, expected):
    assert proc.stdout is not None
    if not select.select([proc.stdout], [], [], 24)[0]:
        raise TimeoutError("Timed out waiting for the test workspace")
    if proc.stdout.read1(len(expected)) != expected:
        raise RuntimeError("Unexpected test workspace startup response")


def _stop_workspace(proc):
    try:
        proc.communicate(b"q\n" if proc.poll() is None else None, timeout=8)
    except subprocess.TimeoutExpired:
        # Reap only the child launched by this test, even if close() hangs.
        proc.terminate()
        try:
            proc.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        raise
    if proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, proc.args)


@contextmanager
def init(tmp, wrap=None, *, lab=None):
    path = KIT / "onedit-link-workspace.tar.gz"
    payload = read_workspace_archive(path)
    if hashlib.sha256(payload).hexdigest() != DEV_LINKS[KIT_VERSION]:
        raise ValueError("Onedit workspace digest mismatch")
    kit = tmp / "server"
    unpack_local_tree(payload, kit)
    del payload
    subprocess.run([qa_tool("sha256sum"), "--quiet", "-c", "SHA256SUMS"], cwd=kit, check=True)
    original = FIXTURE.read_bytes()
    assert hashlib.sha256(original).hexdigest() == FIXTURE_SHA256
    (kit / "공동작성.hwpx").write_bytes(original)
    (OUT / "공동작성-v1.hwpx").write_bytes(original)
    js = kit / "test-only.mjs"
    warm = "--warm" in sys.argv
    if warm:
        assert LIVE_KITS[KIT_VERSION].get("coreCache") == "shared-sha256-v1"
    js.write_text("""import {startWorkspace} from './workspace-server.mjs';
import {createInterface} from 'node:readline';
const warm=process.argv.includes('--warm')?{warmIdleMs:300000,warmReserveMiB:1024,warmRssMiB:768}:{};
const open=resume=>startWorkspace('./local-runs',{workers:1,cacheMiB:64,resume,...warm});
// Watch the pipe even during startup. If the parent dies, nobody else can
// enforce a deadline on a stuck open() or close().
const lines=createInterface({input:process.stdin})[Symbol.asyncIterator]();
process.stdin.once('end',()=>setTimeout(()=>process.exit(1),10000).unref());
for(let resume=false;;resume=true){
  const s=await open(resume);
  try {
    if(!process.stdin.readableEnded)console.log(resume?'resumed':'started');
    const {done,value}=await lines.next();
    if(done||value!=='restart')break;
  } finally {
    await s.close();
  }
}
process.exit(0);""")
    proc = subprocess.Popen(
        [qa_tool("node"), str(js), *(["--warm"] if warm else [])],
        cwd=kit, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    private_file = kit / "local-runs/private.json"
    try:
        _workspace_ready(proc, b"started\n")
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        host = "https://galpi.test:" + str(port)
        if lab:
            lab.configure(host)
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
                qa_tool("openssl"),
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
        if WEEKLY_MANAGER:
            from galpi_weekly_manager_browser import ManagerTrialModel

            one = ManagerTrialModel(OUT, live="--live-synthetic" in sys.argv)
        elif WEEKLY_DISCOVERY:
            from galpi_weekly_discovery_browser import DiscoveryTrialModel

            one = DiscoveryTrialModel(OUT, live="--live-synthetic" in sys.argv)
        elif WEEKLY_AUTO:
            from galpi_weekly_auto_browser import AutoTrialModel

            one = AutoTrialModel(OUT, live="--live-synthetic" in sys.argv)
        elif REVISION:
            from galpi_weekly_revision_browser import RevisionTrialModel

            one = RevisionTrialModel(OUT, live="--live-synthetic" in sys.argv)
        elif REPEAT:
            from galpi_weekly_repeat_browser import RepeatTrialModel

            one = RepeatTrialModel(OUT, live="--live-synthetic" in sys.argv)
        elif CHAIN:
            from galpi_weekly_chain_browser import ChainTrialModel

            one = ChainTrialModel(OUT, live="--live-synthetic" in sys.argv)
        elif PLAN:
            from galpi_weekly_plan_model import PlanTrialModel

            one = PlanTrialModel(OUT, live="--live-synthetic" in sys.argv)
        elif PLAN_LEVEL:
            from galpi_weekly_department_model import DepartmentTrialModel

            one = DepartmentTrialModel(OUT, live="--live-synthetic" in sys.argv)
        elif COMPARE:
            from galpi_weekly_model import WeeklyTrialModel

            one = WeeklyTrialModel(OUT, live="--live-synthetic" in sys.argv)
        elif AGENT and "--live-synthetic" in sys.argv:
            from galpi_collection_agent_browser import SyntheticChatModel

            one = SyntheticChatModel(OUT)
        elif "--live-synthetic" in sys.argv:
            from galpi_collection_report_probe import SyntheticReportModel

            one = SyntheticReportModel(OUT)
        elif "--page-review" in sys.argv:
            for model in (one,two):
                model.replies=["## 검토안\n\n|구분|금액|\n|---|---|\n|합계|950|\n\n"+
                               "\n\n".join(f"○ 제{i}항의 시행 시기는 장소 협의 전까지 미정" for i in range(46))]
        one.key, two.key = Luna.key, "comparison/solar-mini-4-5-261203/fixture"
        from scripts.galpi_eval_store import provision
        provision(tmp / "work")
        provision(tmp / "guest", private=True)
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
        site.works_lab = lab

        def restart():
            proc.stdin.write(b"restart\n")
            proc.stdin.flush()
            _workspace_ready(proc, b"resumed\n")

        site.restart = restart
        if WEEKLY or REPEAT or WEEKLY_AUTO:
            from galpi import collection_weekly
            collection_weekly.POLL_SECONDS = 1

        def launch(site):
            application = wrap(site) if wrap else site
            if "--https-only" in sys.argv or "--stalled-ws" in sys.argv:
                # Simulate a gateway that passes HTTPS but cannot upgrade WebSocket.
                # Never intercept the authenticated Galpi-to-Onedit connection.
                downstream = application

                async def gateway(scope, receive, send):
                    if scope["type"] == "websocket":
                        print("gateway: no WebSocket upgrade")
                        if "--stalled-ws" in sys.argv:
                            await asyncio.sleep(4)
                        return await send({"type": "websocket.close", "code": 1008})
                    return await downstream(scope, receive, send)

                application = gateway

            server = uvicorn.Server(
                uvicorn.Config(
                    application,
                    host="127.0.0.1",
                    port=port,
                    access_log=False,
                    log_level="critical" if WEB_SWITCH else "warning",
                    timeout_graceful_shutdown=2 if WEB_SWITCH else None,
                    ssl_keyfile="k.pem",
                    ssl_certfile="c.pem",
                    # The HTTP fallback client is created by live_proxy.attached at startup.
                    lifespan="on" if (
                        WORKS or REPEAT or WEEKLY_AUTO
                        or {"--ops", "--collection-mail", "--https-only", "--stalled-ws"}.intersection(sys.argv)
                    ) else "off",
                    ws="websockets-sansio",
                )
            )
            thr = threading.Thread(
                target=server.run, kwargs={"sockets": [sock.dup()]}, daemon=True
            )
            thr.start()
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.04)
            assert server.started
            return server, thr

        def restart_web(while_offline):
            nonlocal server, thr
            started_close = time.monotonic()
            server.should_exit = True
            thr.join(5)
            if thr.is_alive():
                print("Waiting for test server shutdown", len(server.server_state.connections),
                      "connections", len(server.server_state.tasks), "tasks", flush=True)
                # Idle HTTPS sockets can take the asyncio TLS shutdown timeout
                # (30 s) to close even after the last request finished.
                thr.join(35 if not server.server_state.tasks else 15)
                print("Test server shutdown wait (s)", round(time.monotonic() - started_close, 1), flush=True)
            assert not thr.is_alive(), "Test server still running before restart"
            while_offline()
            # Follow the initial boot order. Preview configuration belongs
            # to the guest app only, never to the member store.
            preview = os.environ.pop("CHATNEXT_PREVIEW_EXAMPLES")
            try:
                member_app = private(tmp / "work", one, two)
            finally:
                os.environ["CHATNEXT_PREVIEW_EXAMPLES"] = preview
            reopened = Site.members(
                api.create_app(tmp / "guest", Recorder()),
                member_app,
                ConversationArchive(data, auth),
            )
            reopened.works_lab = lab
            server, thr = launch(reopened)
            return reopened

        server, thr = launch(site)
        if WEEKLY or REPEAT or WEEKLY_AUTO or WEB_SWITCH:
            site.restart_web = restart_web
        try:
            yield kit, host, codes["invite"], site
        finally:
            server.should_exit = True
            thr.join(6)
            sock.close()
    finally:
        failure = sys.exception()
        try:
            _stop_workspace(proc)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
            if failure is None:
                raise
            failure.add_note(f"Test workspace shutdown failed: {exc}")


def btn(p, label):
    return p.get_by_role("button", name=label, exact=True)


def file_action(scope, label, name=".+"):
    import re
    pattern = re.escape(name) if name != ".+" else ".+"
    return scope.get_by_label(re.compile("^" + pattern + r" v[1-9][0-9]* " + re.escape(label) + "$"))


def watch(p):
    p.set_default_timeout(13500)
    if WEB_SWITCH:
        p.on("dialog", lambda dialog: dialog.accept())
        return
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


def seed_team(a):
    # Seed a pre-existing team through the retained account API.
    assert a.evaluate("""async () => {
        const {workspace}=await (await fetch('/work/session')).json();
        return (await fetch('/work/luna/api/teams',{method:'POST',
            headers:{'Content-Type':'application/json','X-Galpi-Workspace':workspace},
            body:JSON.stringify({title:'행정혁신팀'})})).ok;
    }""")
    btn(a,"공유 문서함 새로고침").click()


def team_timings(p, fixture):
    """Time verified owner reads on a synthetic v1 and a three-agency collection."""
    def measure(trigger, selector, endpoint):
        # Both clocks start at the click. Keep request URLs and document contents in Chrome.
        p.evaluate("""([selector, endpoint]) => {
          if (document.querySelector(selector)) throw Error("Result already mounted");
          const path = new RegExp("/teams/" + endpoint + "$");
          performance.clearResourceTimings();
          let readySample;
          window.teamSample = new Promise(resolve => { readySample = resolve; });
          window.addEventListener("click", () => {
            const start = performance.now();
            function frame() {
              const ready = document.querySelector(selector);
              if (ready?.getClientRects().length) {
                const entry = performance.getEntriesByType("resource").find(r =>
                  r.startTime >= start && path.test(new URL(r.name).pathname));
                if (entry) {
                  readySample({responseMs:entry.responseEnd-start, readyMs:performance.now()-start});
                  return;
                }
              }
              requestAnimationFrame(frame);
            }
            requestAnimationFrame(frame);
          }, {once:true, capture:true});
        }""", [selector, endpoint])
        trigger.click()
        return p.evaluate("""() => Promise.race([
            window.teamSample, new Promise((_, reject) =>
              setTimeout(() => reject(Error("Team response or view missing")), 15000))
        ])""")

    seed_team(p)
    folder = p.locator(".team-open").filter(has_text="행정혁신팀")
    folder.click()
    p.get_by_label("팀 파일 선택", exact=True).set_input_files(fixture)
    title = p.locator(".team-title")
    expect(title).to_contain_text(fixture.name)
    btn(p, "‹ 공유 문서함").click()
    samples = [{} for _ in range(6)]
    for row in samples:
        row["folder"] = measure(folder, ".team-title", "W[0-9a-f]+")
        expect(title).to_contain_text("최신 저장본 v1")
        row["history"] = measure(title, ".team-history summary", "[^/]+/docs/[^/]+")
        p.locator(".team-history summary").click()
        row["text"] = measure(btn(p, "v1 본문 보기"), ".team-text", "[^/]+/docs/[^/]+/[^/]+/text")
        expect(p.locator(".team-text")).to_contain_text("주간업무계획")
        btn(p, "‹ 공유 문서함").click()
    p.keyboard.press("Escape")
    btn(p, "자료 취합").click()
    dialog = p.get_by_role("dialog", name="자료 취합", exact=True)
    expect(dialog.locator(".collection-empty")).to_be_visible()
    btn(dialog, "새 한글 서식으로 요청하기").click()
    with p.expect_file_chooser() as choose:
        btn(dialog, "기기에서 선택").click()
    choose.value.set_files(fixture)
    expect(dialog.get_by_label("취합명", exact=True)).to_have_value(fixture.stem)
    dialog.get_by_label("대상 기관", exact=True).fill("가람시\n누리군\n다온구")
    dialog.get_by_role("button", name="다음 영업일").click()
    btn(dialog, "취합 시작").click()
    tally = dialog.locator(".collection-total")
    expect(tally).to_have_text("0/3", timeout=60000)
    for row in samples:
        row["jobs"] = measure(btn(dialog, "취합 목록"), ".collection-jobs .collection-job", "collections")
        job = dialog.locator(".collection-job").filter(has_text=fixture.stem)
        row["board"] = measure(job, ".collection-total", "collections/[^/]+")
        expect(tally).to_have_text("0/3")
        expect(dialog.locator(".collection-row")).to_have_count(3)
    (OUT / "team-timings.json").write_text(json.dumps({
        "chrome": p.context.browser.version, "first": samples[0], "samples": samples[1:],
    }, indent=2))
    print("PASS Chrome shared folder, v1 history and source, collection list and board timings")


def run(kit, host, code, site, browser):
    if "--collection-scale" in sys.argv:
        from galpi_collection_scale_browser import verify_scale
        verify_scale(browser, host, code, site, OUT)
        return
    if "--collection-recipients" in sys.argv:
        from galpi_collection_recipients_browser import verify_recipients
        verify_recipients(browser, host, code, site, OUT, FIXTURE)
        return
    if "--collection-links" in sys.argv:
        from galpi_collection_links_browser import verify_links
        verify_links(browser, host, code, site, OUT, FIXTURE)
        return
    if "--collection-entry" in sys.argv:
        from galpi_collection_entry_browser import verify_entry
        verify_entry(browser, host, code, site, OUT, FIXTURE)
        return
    if {"--collection-reader", "--collection-reader-retry"}.intersection(sys.argv):
        from galpi_collection_reader_browser import verify_reader
        verify_reader(browser, host, code, site, OUT, FIXTURE, retry="--collection-reader-retry" in sys.argv)
        return
    def user(i, existing=None):
        c = existing.context if existing else browser.new_context(
            ignore_https_errors=True,
            viewport={"width": 390, "height": 844}
            if "--mobile-save" in sys.argv
            else {"width": 1340, "height": 860},
            accept_downloads=True,
        )
        if not existing:
            c.on("page", watch)
            if "--presence" in sys.argv:
                from galpi_presence_browser import METER
                c.add_init_script(METER)
        p = existing or c.new_page()
        p.goto(host + "/", wait_until="domcontentloaded")
        r = p.evaluate(
            """async data=>(await fetch('/work/account/register',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})).status""",
            {
                "email": i + "@example.org",
                "name": {"a": "김하늘", "b": "이강민", "c": "정수진"}.get(i, "시험"+i),
                "code": code,
            },
        )
        assert r == 201, r
        p.goto(host + "/", wait_until="domcontentloaded")
        if existing or "--link7" in sys.argv or "--form-handoff" in sys.argv or "--hub" in sys.argv or "--recents" in sys.argv or "--coauthor" in sys.argv or "--mobile-save" in sys.argv or "--personal" in sys.argv or "--editor-drop" in sys.argv or "--stream-cancel" in sys.argv:
            return p
        launcher = btn(p, "업무공간")
        launcher.press("Enter")
        if i == "a":
            dialog = p.get_by_role("dialog", name="업무공간", exact=True)
            expect(dialog.locator(".workspace-rail")).to_be_visible()
            p.screenshot(path=OUT / "personal-space.png")
            btn(dialog, "공유 문서함").click()
            shared = p.get_by_role("dialog", name="업무공간", exact=True)
            expect(shared.locator(".workspace-rail")).to_be_visible()
            shared.locator(".workspace-folder").filter(has_text="모든 파일").click()
            expect(dialog.locator(".workspace-rail")).to_be_visible()
            p.keyboard.press("Escape")
            expect(launcher).to_be_focused()
            btn(p, "업무공간").click()
            btn(p.get_by_role("dialog"), "공유 문서함").click()
        else:
            btn(p.get_by_role("dialog"), "공유 문서함").click()
        shared = p.get_by_role("dialog", name="업무공간", exact=True)
        expect(shared.locator(".team-panel")).to_be_visible()
        expect(shared.locator(".workspace-rail")).to_be_visible()
        return p

    if "--form-handoff" in sys.argv:
        if not TEST_PG or set(sys.argv[2:]) != {"--open", "--form-handoff"}:
            raise ValueError("Run --open --form-handoff alone with isolated PostgreSQL")
        page = user("a")
        rail = page.locator("#chat-sidebar")
        for label in ("업무도구", "문서 취합", "서식 채우기"):
            btn(rail, label).click()
            expect(btn(rail, label)).to_have_attribute("aria-current", "page")
            expect(page.locator("dialog.tool-page[open]:not(:modal)")).to_have_count(1)
            expect(page.locator(".work-panes[inert]")).to_have_count(1)
        form = page.frame_locator('iframe[title="서식 채우기"]')
        expect(form.locator(".lab-brand")).to_have_text("서식 채우기")
        btn(form, "서식 관리").click()
        expect(form.locator(".lab-brand")).to_have_text("서식 관리")
        btn(form, "서식 채우기").click()
        btn(form, "사업 계획 예시로 체험 →").click()
        fields = form.locator(".field :is(textarea,input)")
        field = fields.first
        field.wait_for()
        viewport = page.viewport_size
        for width, height in ((1280, 712), (375, 812)):
            page.set_viewport_size({"width": width, "height": height})
            expect(btn(form, "HWPX 사본 저장")).to_be_disabled()
            for state in ("empty", "last", "filled"):
                if state == "last":
                    fields.last.click()
                elif state == "filled":
                    field.fill("가상 시험")
                    expect(btn(form, "온편집에서 바로 다듬기")).to_be_enabled(timeout=20000)
                # A partially clipped scroll child alone is not an overlap.
                # Check the clipping boundary, visible actions and focused control.
                assert form.locator(".fill-grid").evaluate("""(grid, state) => {
                    const box = selector => grid.querySelector(selector).getBoundingClientRect();
                    const scroll = box('.form-scroll'), footer = box('.save-row');
                    const focus = document.activeElement.getBoundingClientRect();
                    return scroll.bottom < footer.top && footer.bottom <= innerHeight &&
                        footer.left >= 0 && footer.right <= innerWidth &&
                        (state === 'empty' || (focus.top >= scroll.top && focus.bottom <= scroll.bottom));
                }""", state), (width, height, state)
            field.fill("")
            expect(btn(form, "HWPX 사본 저장")).to_be_disabled()
        page.set_viewport_size(viewport)
        field.fill("가상 시험")
        btn(rail, "문서함").click()
        btn(page.get_by_role("dialog", name="작성 화면을 닫을까요?", exact=True), "취소").click()
        expect(field).to_have_value("가상 시험")
        decision = page.get_by_role("dialog", name="온편집에서 다듬을까요?", exact=True)
        uploads = []
        page.on("request", lambda r: uploads.append(1)
                if r.method == "POST" and urlsplit(r.url).path.endswith("/files") else None)
        btn(form, "온편집에서 바로 다듬기").click()
        btn(decision, "취소").click()
        expect(field).to_have_value("가상 시험")
        assert not uploads
        # A failed draft check must keep the form usable and retry the same copy.
        page.route("**/onedit/workspace-drafts",
                   lambda r: r.fulfill(status=403, json={"detail": "editor_denied"}), times=1)
        btn(form, "온편집에서 바로 다듬기").click()
        btn(decision, "온편집에서 열기").click()
        expect(decision.get_by_role("alert")).to_be_visible(timeout=15000)
        expect(field).to_have_value("가상 시험")
        btn(decision, "온편집에서 열기").click()
        expect(page.locator(".form-agent")).to_have_count(0, timeout=30000)
        expect(page.locator('iframe[title="온편집"]:visible').first).to_be_visible(timeout=30000)
        page.get_by_text("서식 작성본.hwpx").first.wait_for(timeout=30000)
        editor = page.locator('iframe[title="온편집"]:visible').first.element_handle().content_frame()
        btn(rail, "업무도구").click()
        btn(rail, "편집으로 돌아가기").click()
        expect(page.locator('iframe[title="온편집"]:visible').first).to_be_visible()
        assert not editor.is_detached()
        assert len(uploads) == 1
        page.screenshot(path=OUT / "form-handoff.png")
        print("PASS form handoff cancel, denied draft lookup, retry with one upload")
        return

    if "--stream-cancel" in sys.argv:
        from scripts.galpi_chat_browser import check_stream_cancellation
        if not TEST_PG or set(sys.argv[2:]) - {"--open", "--stream-cancel"}:
            raise ValueError("Run --stream-cancel alone with isolated PostgreSQL")
        page = user("a")
        try:
            check_stream_cancellation(page, *site.recorders, OUT)
        finally:
            page.context.close()
        return

    if TEAM_TIMINGS:
        if not TEST_PG or set(sys.argv[2:]) - {"--open"}:
            raise ValueError("Run GALPI_TEAM_TIMINGS alone with isolated PostgreSQL")
        team_timings(user("d"), kit / "공동작성.hwpx")
        return

    if "--editor-drop" in sys.argv:
        from scripts.galpi_editor_drop import check_drop, check_limits

        check_limits(kit)
        check_drop(user("a"), DROP_FILE or FIXTURE, OUT)
        return

    if WEEKLY_MANAGER:
        from galpi_weekly_manager_browser import verify_manager

        verify_manager(browser, host, code, site, OUT, correction_only=MANAGER_CORRECTION)
        return

    if WEEKLY_DISCOVERY:
        from galpi_weekly_discovery_browser import verify_discovery

        verify_discovery(browser, host, code, site, OUT)
        return

    if WEEKLY_AUTO:
        from galpi_weekly_auto_browser import verify_auto

        verify_auto(browser, host, code, site, OUT)
        return

    if REVISION:
        from galpi_weekly_revision_browser import verify_revision

        verify_revision(browser, host, code, site, OUT, office=OFFICE)
        return

    if REPEAT:
        from galpi_weekly_repeat_browser import verify_repeat

        verify_repeat(browser, host, code, site, OUT)
        return

    if CHAIN:
        from galpi_weekly_chain_browser import verify_weekly_chain

        verify_weekly_chain(browser, host, code, site, OUT, office=OFFICE)
        return

    if PLAN:
        from galpi_weekly_plan_browser import verify_weekly_plan

        verify_weekly_plan(browser, host, code, site, OUT)
        return

    if PLAN_LEVEL:
        from galpi_weekly_department_browser import verify_weekly_department

        verify_weekly_department(browser, host, code, site, OUT, level=PLAN_LEVEL)
        return

    if COMPARE:
        from galpi_weekly_compare_browser import verify_weekly_compare

        verify_weekly_compare(browser, host, code, site, OUT)
        return

    if WEEKLY:
        from galpi_collection_weekly_browser import verify_weekly

        verify_weekly(browser, host, code, site, OUT)
        return

    if AGENT:
        from galpi_collection_agent_browser import verify_collection_agent

        verify_collection_agent(browser, host, code, site, OUT)
        return

    if REPORT:
        from galpi_collection_report_browser import verify_collection_report

        verify_collection_report(browser, host, code, site, OUT)
        return

    if REVIEW:
        from galpi_collection_review_browser import verify_collection_review

        verify_collection_review(browser, host, code, site, OUT)
        return

    if WORKS:
        from galpi_works_browser import verify_collection_works

        verify_collection_works(browser, host, code, site, OUT, FIXTURE, COLLECTION_FILES)
        return

    if "--collection-mail" in sys.argv:
        from galpi_collection_mail_browser import verify_collection_mail

        verify_collection_mail(browser, host, code, site, OUT, FIXTURE, COLLECTION_FILES)
        return

    if "--collection" in sys.argv:
        from galpi_collection_browser import verify_collection

        verify_collection(browser, host, code, site, OUT, FIXTURE)
        return

    if "--persistent-link" in sys.argv:
        from galpi_persistent_browser import verify_persistent_link

        verify_persistent_link(browser, host, code, site, OUT, watch, "--renew" in sys.argv)
        return

    if "--hub" in sys.argv:
        a,b=user("a"),user("b")
        panel=a.get_by_role("dialog",name="업무공간",exact=True)
        try:
            a.bring_to_front()
            if "--shared-history" in sys.argv:
                trigger=a.locator(".search-trigger").first
                trigger.click()
                expect(a.locator("#chat-search")).to_be_focused()
                a.keyboard.press("Escape")
                expect(trigger).to_be_focused()
                print("PASS chat search restores trigger")
            btn(a,"업무공간").click()
            expect(panel.locator(".hub-empty")).to_be_visible()
            expect(panel.get_by_role("combobox")).to_have_count(0)
            a.screenshot(path=OUT/"first.png")
            with a.expect_file_chooser() as dialog:
                btn(panel,"파일 올리기").click()
            dialog.value.set_files({"name":"첫 자료.txt","mimeType":"text/plain","buffer":b"sample"})
            expect(panel.locator(".file-entry").filter(has_text="첫 자료.txt")).to_be_visible()
            expect(panel.locator(".workspace-folder").filter(has_text="미분류")).to_contain_text("1")
            expect(panel.locator(".file-attach span").first).to_be_visible()
            panel.locator(".file-attach").first.click()
            expect(a.locator(".uploads")).to_contain_text("참고용 첨부 · 미분류")
            expect(a.locator(".uploads").get_by_text("v1",exact=True)).to_be_visible()
            a.locator(".uploads .remove-attachment").click()
            if "--note-flow" in sys.argv:
                btn(a,"첨부").click()
                a.get_by_text("문서함에서 선택",exact=True).click()
                choice=panel.locator(".file-title-open").filter(has_text="첫 자료.txt")
                expect(choice).to_be_visible()
                expect(panel.locator(".file-options,.file-collab")).to_have_count(0)
                if btn(panel,"알림 닫기").is_visible():
                    btn(panel,"알림 닫기").click()
                a.screenshot(path=OUT/"simple-picker.png")
                choice.click()
                expect(a.locator(".uploads")).to_contain_text("첫 자료.txt")
                a.locator(".uploads .remove-attachment").click()
            btn(a,"업무공간").click()
            panel.get_by_role("searchbox").fill("없는자료테스트")
            expect(panel.locator(".file-entry")).to_have_count(0)
            btn(panel,"새 업무공간").click()
            panel.get_by_label("업무공간 이름",exact=True).fill("행정AX 추진")
            btn(panel,"만들기").click()
            expect(panel.get_by_role("heading",name="행정AX 추진")).to_be_visible()
            expect(panel.locator(".hub-empty")).to_be_visible()
            if "--note-flow" in sys.argv:
                import re as regex
                if btn(panel,"알림 닫기").is_visible():
                    btn(panel,"알림 닫기").click()
                memo=panel.get_by_label("업무공간 메모",exact=True)
                note=panel.locator(".workspace-note")
                expect(note.locator(".note-intro")).to_contain_text("업무 메모")
                expect(memo).to_have_value("")
                a.screenshot(path=OUT/"new-space.png")
                a.set_viewport_size({"width":390,"height":844})
                expect(memo).to_be_in_viewport()
                a.screenshot(path=OUT/"new-space-mobile.png")
                a.set_viewport_size({"width":1340,"height":860})
                memo.fill("시범과제 선정 회의")
                memo.press("Control+a")
                btn(note,"제목").click()
                expect(memo).to_have_value("## 시범과제 선정 회의")
                memo.press("Control+End")
                memo.press("Enter")
                btn(note,"굵게").click()
                a.keyboard.insert_text("1월 12일")
                memo.press("Control+End")
                memo.press("Enter")
                btn(note,"할 일").click()
                a.keyboard.insert_text("현장 의견 취합")
                memo.press("Control+End")
                memo.press("Enter")
                expect(memo).to_have_value(regex.compile(r"현장 의견 취합\n- \[ \] $"))
                memo.press("Enter")
                btn(note,"표").click()
                expect(memo).to_have_value(regex.compile(r".*\*\*1월 12일\*\*.*- \[ \] 현장 의견 취합.*\| 항목 \|",regex.DOTALL))
                a.screenshot(path=OUT/"md-edit.png")
                btn(note,"완료").click()
                expect(note.locator(".note-intro")).to_have_count(0)
                expect(note.locator("h2")).to_have_text("시범과제 선정 회의")
                expect(note.locator("table")).to_be_visible()
                note.get_by_role("checkbox").check()
                expect(note).to_contain_text("저장됨")
                panel.locator(".workspace-folder").filter(has_text="미분류").click()
                btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
                expect(note.get_by_role("checkbox")).to_be_checked()
                a.screenshot(path=OUT/"md-read.png")
                a.set_viewport_size({"width":390,"height":844})
                assert panel.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
                a.screenshot(path=OUT/"md-mobile.png")
                a.set_viewport_size({"width":1340,"height":860})
                note.locator("h2").click()
                memo.press("Control+End")
                memo.press("Enter")
                memo.press("Enter")
                a.keyboard.insert_text("회의실 예약")
                btn(note,"현황 정리").click()
                composer=a.get_by_label("메시지",exact=True)
                expect(composer).to_have_value(regex.compile(".*업무 현황.*"))
                for model in site.recorders:
                    model.replies=["## 시범과제 선정 회의\n\n- [x] 현장 의견 취합\n- [ ] 1월 12일 선정 회의"]
                composer.press("Enter")
                review=btn(a,"메모 변경안 보기")
                review.click()
                change_panel=a.get_by_role("dialog",name="업무 메모 변경안")
                assert "회의실 예약" in str([r.inputs for r in site.recorders])
                expect(change_panel.locator("table")).to_be_visible()
                btn(change_panel,"취소").click()
                review.click()
                expect(change_panel.locator("table")).to_be_visible()
                a.screenshot(path=OUT/"md-compare.png")
                btn(change_panel,"메모에 반영").click()
                undo=btn(a,"메모 변경 취소")
                expect(undo).to_be_visible()
                btn(a,"업무공간").click()
                btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
                expect(note.get_by_role("checkbox")).to_have_count(2)
                a.keyboard.press("Escape")
                undo.click()
                expect(a.locator("article").last).to_contain_text("이전 메모로 되돌렸습니다")
                btn(a,"업무공간").click()
                btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
                expect(note.locator("table")).to_be_visible()
                btn(note,"보고서 작성").click()
                expect(composer).to_have_value(regex.compile(".*한글 보고서를 작성해 줘.*"))
                for model in site.recorders:
                    model.replies=["## 시범과제 추진계획\n\n□ 추진일정\n\n ○ 1월 12일 시범과제 선정 회의 개최"]
                composer.press("Enter")
                a.locator("article").last.locator(".doc-card,.to-document").first.click(timeout=20000)
                expect(a.locator(".doc-selection strong")).to_contain_text("편집 중",timeout=20000)
                btn(a,"저장").click()
                dlg=a.get_by_role("dialog",name="문서 저장",exact=True)
                expect(dlg.locator(".save-location option:checked")).to_have_text("행정AX 추진")
                dlg.get_by_label("파일명").fill("시범과제 추진계획")
                btn(dlg,"저장").click()
                expect(a.locator(".editor-status")).to_contain_text("v1 저장됨",timeout=15000)
                a.screenshot(path=OUT/"md-editor.png")
                btn(a,"문서 닫기").click()
                btn(a,"업무공간").click()
                btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
                panel.locator(".file-title-open").filter(has_text="시범과제 추진계획.hwpx").click()
                expect(a.locator(".editor-status")).to_contain_text("v1",timeout=15000)
                from galpi_panel_browser import find
                find(a,a.frame_locator('iframe[title="온편집"]'),"시범과제 선정 회의")
                print("NOTE FLOW OK",flush=True)
                return
            if "--doc-flow" in sys.argv:
                btn(panel,"새 한글 문서").click()
                status=a.locator(".onedit-pane:not(.tucked) .editor-status")
                btn(a,"저장").click()
                dlg=a.get_by_role("dialog",name="문서 저장",exact=True)
                expect(dlg.locator(".save-location option:checked")).to_have_text("행정AX 추진")
                dlg.get_by_label("파일명").fill("시행계획")
                dlg.screenshot(path=OUT/"save-space.png")
                btn(dlg,"저장").click()
                expect(status).to_contain_text("행정AX 추진 · v1 저장됨",timeout=15000)
                if "--recover-device" in sys.argv:
                    from galpi_panel_browser import title,find
                    frame=a.frame_locator('iframe[title="온편집"]')
                    title(a,frame)
                    a.keyboard.type("PrivateCopy",delay=45)
                    find(a,frame,"PrivateCopy")
                    expect(status).to_contain_text("임시 저장됨",timeout=20000)
                    fresh=browser.new_context(ignore_https_errors=True,storage_state={"cookies":a.context.cookies(),"origins":[]})
                    fresh.on("page",watch)
                    second=fresh.new_page()
                    second.goto(host+"/",wait_until="domcontentloaded")
                    btn(second,"업무공간").click()
                    library=second.get_by_role("dialog",name="업무공간",exact=True)
                    btn(second.locator("#chat-sidebar"),"행정AX 추진").click()
                    expect(library.locator(".workspace-drafts")).to_contain_text("임시본 이어서 편집")
                    library.locator(".workspace-drafts summary").click()
                    library.screenshot(path=OUT/"workspace-recovery.png")
                    library.locator(".file-title-open").filter(has_text="시행계획.hwpx").click()
                    pane=second.locator(".onedit-pane:not(.tucked) .editor-status")
                    btn(second,"임시본 복원").click(timeout=20000)
                    expect(pane).to_contain_text("복원한 임시본",timeout=20000)
                    find(second,second.frame_locator('iframe[title="온편집"]'),"PrivateCopy")
                    if "--third" in sys.argv:
                        third=second.context.new_page()
                        watch(third)
                        third.goto(host+"/",wait_until="domcontentloaded")
                        btn(third,"업무공간").click()
                        btn(third.locator("#chat-sidebar"),"행정AX 추진").click()
                        third.locator(".file-title-open").filter(has_text="시행계획.hwpx").click()
                        btn(third,"임시본 복원").click(timeout=20000)
                        third_frame=third.frame_locator('iframe[title="온편집"]')
                        find(third,third_frame,"PrivateCopy")
                        second.bring_to_front()
                    btn(second,"저장").click()
                    expect(pane).to_contain_text("v2 저장됨",timeout=18000)
                    if "--third" in sys.argv:
                        title(third,third_frame)
                        third.keyboard.type("Third37",delay=30)
                        btn(third,"저장").click()
                        expect(third.get_by_role("dialog",name="저장 충돌 · 변경 비교")).to_contain_text("Third37",timeout=15000)
                        print("PASS third tab private conflict")
                        if "--transfer" in sys.argv:
                            third.locator(".diff-after").filter(has_text="Third37").get_by_text("최신본에 가져오기").click()
                        btn(third,"사본 저장 후 최신본 열기").click()
                        cp=third.get_by_role("dialog",name="사본으로 저장",exact=True)
                        btn(cp,"사본으로 저장").click()
                        expect(third.locator(".editor-status")).to_contain_text("v2",timeout=18000)
                        find(third,third_frame,"PrivateCopy")
                        find(third,third_frame,"Third37",False)
                        print("PASS third tab copy and latest")
                        if "--transfer" in sys.argv:
                            third.context.grant_permissions(["clipboard-read","clipboard-write"],origin=host)
                            btn(third,"문구 복사").click()
                            expect(third.get_by_text("복사했습니다. 최신본",exact=False)).to_be_visible()
                            find(third,third_frame,"Third37",False)
                            title(third,third_frame)
                            third.keyboard.press("Shift+End")
                            third.keyboard.press("Control+v")
                            find(third,third_frame,"Third37")
                            third.keyboard.press("Control+z")
                            find(third,third_frame,"Third37",False)
                            print("PASS explicit transfer")
                    a.bring_to_front()
                    title(a,frame)
                    a.keyboard.type("TEMP24",delay=35)
                    find(a,frame,"TEMP24")
                    btn(a,"저장").click()
                    expect(status).to_contain_text("개인 임시본",timeout=15000)
                    compare=a.get_by_role("dialog",name="저장 충돌 · 변경 비교")
                    expect(compare).to_contain_text("최신 저장본 v2")
                    expect(compare).to_contain_text("TEMP24")
                    a.context.grant_permissions(["clipboard-read","clipboard-write"],origin=host)
                    btn(compare,"이 문구 복사").first.click()
                    expect(compare).to_contain_text("복사했습니다")
                    assert "TEMP24" in a.evaluate("navigator.clipboard.readText()")
                    compare.screenshot(path=OUT/"conflict.png")
                    btn(compare,"계속 편집").click()
                    find(a,frame,"PrivateCopy")
                    a.reload(wait_until="domcontentloaded")
                    btn(a,"업무공간").click()
                    btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
                    panel.locator(".workspace-drafts summary").click()
                    panel.locator(".workspace-drafts button").filter(has_text="개인 복구").first.click()
                    btn(a,"임시본 복원").click(timeout=20000)
                    expect(status).to_contain_text("복원한 임시본",timeout=20000)
                    find(a,frame,"TEMP24")
                    find(second,second.frame_locator('iframe[title="온편집"]'),"TEMP24",False)
                    a.screenshot(path=OUT/"recovered-temp24.png")
                    fresh.close()
                    print("PASS document recovery and stale writer rejection",flush=True)
                    return
                btn(a,"저장 옵션").click()
                btn(a,"이름 변경").click()
                rename=a.get_by_role("dialog",name="이름 변경",exact=True)
                rename.get_by_label("파일명").fill("추진방안")
                btn(rename,"저장").click()
                expect(status).to_contain_text("v2 저장됨",timeout=15000)
                btn(a,"저장 옵션").click()
                btn(a,"버전 기록").click()
                history=a.get_by_role("dialog",name="버전 기록",exact=True)
                a.protect_private=True
                btn(history,"확정본 지정").last.click()
                assert "최신 v2" in a.private_prompt and "v1을 확정" in a.private_prompt
                expect(btn(history,"확정 해제")).to_have_count(0)
                a.protect_private=False
                btn(history,"확정본 지정").first.click()
                expect(btn(history,"확정 해제")).to_be_visible()
                btn(history,"본문 비교").click()
                expect(history.locator(".diff-pair")).to_be_visible()
                expect(history.get_by_text("비교 중…")).to_have_count(0)
                history.screenshot(path=OUT/"editor-history.png")
                btn(history,"이 버전으로 복원").click()
                restore = a.get_by_role("dialog", name="v1 복원", exact=True)
                expect(restore).to_be_visible()
                btn(restore,"취소").click()
                expect(status).to_contain_text("v2 저장됨")
                btn(history,"이 버전으로 복원").click()
                btn(restore,"v1 복원").click()
                expect(status).to_contain_text("v3 저장됨",timeout=20000)
                btn(a,"저장 옵션").click()
                btn(a,"사본으로 저장").click()
                copy=a.get_by_role("dialog",name="사본으로 저장")
                copy.locator(".save-location").select_option("")
                btn(copy,"사본으로 저장").click()
                expect(status).to_contain_text("미분류 · v1 저장됨",timeout=15000)
                print("DOC FLOW OK",flush=True)
                return
            picker=panel.get_by_label("업무공간 파일 첨부",exact=True)
            name="행정AX 추진계획.hwpx"
            picker.set_input_files({"name":name,"mimeType":"application/octet-stream","buffer":(kit/"공동작성.hwpx").read_bytes()})
            expect(btn(panel,"공동편집 · "+name)).to_be_visible()
            file_action(panel,"상세 정보 및 관리",name).click()
            btn(panel,"주요 문서 고정").click()
            for i,file_title in enumerate(["부서별 시범과제.txt","현장 의견 정리.txt","회의 준비.txt"],2):
                expect(btn(panel,"파일 올리기")).to_be_enabled()
                expect(panel.locator(".hub-cards")).to_contain_text("주요 문서")
                if i==4:
                    panel.get_by_role("searchbox").fill("없는자료테스트")
                    expect(panel.locator(".file-entry")).to_have_count(0)
                picker.set_input_files({"name":file_title,"mimeType":"text/plain","buffer":file_title.encode()})
                expect(panel.locator(".file-entry")).to_have_count(i)
            btn(panel,"파일 공유 · "+file_title).click()
            invite=a.get_by_role("dialog",name="파일 공유 초대",exact=True)
            expect(invite).to_contain_text("실시간 공동편집은 HWPX")
            expect(invite).to_contain_text("로그인해 수락하면 기존 공동 작업본")
            a.keyboard.press("Escape")
            expect(invite).to_have_count(0)
            print("PASS text sharing")
            file_action(panel,"상세 정보 및 관리",file_title).click()
            file_action(panel,"삭제",file_title).click()
            expect(panel.locator(".file-entry")).to_have_count(3)
            btn(panel,"휴지통").click()
            expect(btn(panel,"복구")).to_be_visible()
            expect(panel.locator(".hub-bin")).to_contain_text("원래 위치 · 행정AX 추진")
            a.screenshot(path=OUT/"bin.png")
            btn(panel,"복구").click()
            expect(btn(panel,"복구")).to_have_count(0)
            btn(panel,"복구 위치 열기").click()
            print("PASS restore to original workspace")
            expect(panel.locator(".file-entry")).to_have_count(4)
            file_action(panel,"상세 정보 및 관리",file_title).click()
            a.protect_private=True
            btn(panel,"보관").click()
            assert "접근 권한" in a.private_prompt and "AI 검색" in a.private_prompt
            a.protect_private=False
            expect(panel.locator(".hub-state").filter(has_text="보관")).to_have_count(0)
            if not btn(panel,"보관").is_visible():
                file_action(panel,"상세 정보 및 관리",file_title).click()
            print("PASS cancel archive")
            btn(panel,"보관").click()
            expect(panel.locator(".hub-state").filter(has_text="보관")).to_be_visible()
            btn(panel,"필터").click()
            panel.get_by_label("파일 상태").select_option("archived")
            expect(panel.locator(".file-entry")).to_have_count(1)
            panel.get_by_label("파일 상태").select_option("all")
            expect(panel.locator(".file-entry")).to_have_count(4)
            from tests.galpi.test_personal import change
            decision="생활민원을 우선 시범과제로 확정했어"
            for model in site.recorders:
                model.replies=[change(decision,kind="adopt"),"시범과제와 현장 의견을 함께 점검합니다."]
            memo=panel.get_by_label("업무공간 메모",exact=True)
            expect(memo).to_have_value("")
            memo.fill("1월 12일 시범과제 선정 회의\n회의 전까지 부서별 의견을 취합하고 검토 순서 정리")
            expect(panel.locator(".workspace-note")).to_contain_text("저장됨")
            btn(panel,"AI 대화 시작").click()
            scope=a.locator(".composer-scope")
            expect(scope.locator(".scope-trigger")).to_contain_text("선택")
            expect(scope.locator(".scope-trigger")).to_have_attribute("title",re.compile(re.escape("행정AX 추진")))
            scope.locator(".scope-trigger").click()
            expect(scope.get_by_role("switch",name="행정AX 추진 전용")).to_be_checked()
            a.keyboard.press("Escape")
            a.get_by_label("메시지",exact=True).fill("행정AX 시범과제의 검토 순서를 정리해 줘. "+decision+". 기억해 줘.")
            a.get_by_label("메시지",exact=True).press("Enter")
            expect(a.locator("article").last).to_contain_text("함께 점검",timeout=20000)
            assert "1월 12일 시범과제" in str([r.inputs for r in site.recorders]), "note missing from workspace context"
            answer=a.locator("article .markdown p:visible").filter(has_text="함께 점검").last
            answer.hover()
            a.wait_for_function("""()=>Array.from(document.querySelectorAll("article .markdown p")).some(el=>el.textContent.includes("함께 점검")&&el.getBoundingClientRect().height>0)""")
            rect=answer.evaluate("""el=>{
                const range=document.createRange();
                const text=el.firstChild;
                range.setStart(text,text.textContent.indexOf('현장'));
                range.setEnd(text,text.textContent.length);
                return range.getClientRects()[0].toJSON()
            }""")
            a.mouse.move(rect["left"]+1,rect["top"]+6)
            a.mouse.down()
            a.mouse.move(rect["right"]-1,rect["top"]+6,steps=18)
            a.mouse.up()
            assert a.evaluate("String(getSelection())")=="현장 의견을 함께 점검합니다."
            a.screenshot(path=OUT/"note-selection.png")
            btn(a,"업무 메모에 추가").click()
            expect(a.locator("article").last).to_contain_text("업무 메모에 추가했습니다.")
            folder=a.locator(".project").filter(has_text="행정AX 추진").first
            expect(folder.locator(".section-threads")).to_contain_text("시범과제")
            a.screenshot(path=OUT/"unified-sidebar.png")
            btn(folder,"행정AX 추진 접기").click()
            expect(folder.locator(".section-threads")).to_have_count(0)
            btn(folder,"행정AX 추진 펼치기").click()
            expect(folder.locator(".section-threads")).to_contain_text("시범과제")
            btn(folder,"행정AX 추진").click()
            expect(panel.locator(".hub-cards")).to_contain_text("시범과제")
            expect(panel.locator(".file-entry")).to_have_count(4)
            expect(panel.locator(".hub-cards")).to_contain_text(decision)
            btn(panel,"메모 편집").click()
            expect(memo).to_have_value("1월 12일 시범과제 선정 회의\n회의 전까지 부서별 의견을 취합하고 검토 순서 정리\n현장 의견을 함께 점검합니다.")
            btn(panel.locator(".workspace-note"),"완료").click()
            a.screenshot(path=OUT/"note-desktop.png")
            a.set_viewport_size({"width":390,"height":844})
            assert panel.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
            expect(panel.locator(".file-entry").first).to_be_in_viewport()
            expect(panel.locator(".hub-cards")).not_to_be_visible()
            expect(panel.locator(".workspace-folders")).not_to_be_visible()
            btn(panel,"내 업무공간").click()
            expect(panel.locator(".workspace-folders")).to_be_visible()
            panel.locator(".workspace-folder").filter(has_text="행정AX 추진").click()
            expect(panel.locator(".workspace-folders")).not_to_be_visible()
            expect(panel.locator(".file-entry")).to_have_count(4)
            a.screenshot(path=OUT/"note-mobile.png")
            btn(panel,"업무 개요").click()
            expect(panel.locator(".hub-cards")).to_be_visible()
            btn(panel,"업무 개요").click()
            a.set_viewport_size({"width":1340,"height":860})
            btn(panel,"공동편집 · "+name).click()
            a.get_by_label("이름 또는 이메일").fill("b@example.org")
            a.get_by_label("초대 권한").select_option("edit")
            btn(a,"파일에 초대").click()
            expect(a.get_by_text("초대를 보냈습니다.",exact=False)).to_be_visible()
            b.bring_to_front()
            b.reload()
            btn(b,"공유 초대 1건 보기").click()
            btn(b,"수락").click()
            expect(btn(b,"수락")).to_have_count(0)
            a.bring_to_front()
            btn(a,"공유 문서함 새로고침").click()
            expect(a.locator(".team-title")).to_be_visible()
            if a.locator(".team-title").get_attribute("aria-expanded")=="false":
                a.locator(".team-title").click()
            if "--mixed-writers" in sys.argv:
                from galpi_panel_browser import enter,title,find
                btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
                panel.locator(".file-title-open").filter(has_text=name).click()
                personal=a.frame_locator('iframe[title="온편집"]')
                expect(personal.locator("#pages .page").first).to_be_visible(timeout=24000)
                frame=enter(b)
                title(b,frame)
                b.keyboard.type("Shared21",delay=20)
                find(b,frame,"Shared21")
                if "--peer-first" in sys.argv:
                    btn(b,"버전 저장").click()
                    expect(b.locator(".editor-status")).to_contain_text("v2 저장됨",timeout=16000)
                title(a,personal)
                a.keyboard.type("Private21",delay=25)
                find(a,personal,"Private21")
                if "--rename-live" in sys.argv:
                    btn(a,"저장 옵션").click()
                    btn(a,"이름 변경").click()
                    rename=a.get_by_role("dialog",name="이름 변경",exact=True)
                    rename.get_by_label("파일명").fill("Renamed38")
                    btn(rename,"저장").click()
                else:
                    btn(a,"저장").click()
                conflict=a.get_by_role("dialog",name="저장 충돌 · 변경 비교")
                expect(conflict).to_contain_text("Private21",timeout=15000)
                if "--peer-first" in sys.argv:
                    expect(conflict).to_contain_text("Shared21")
                else:
                    b.bring_to_front()
                    btn(b,"버전 저장").click()
                    expect(b.locator(".editor-status")).to_contain_text("v2 저장됨",timeout=16000)
                    a.bring_to_front()
                btn(conflict,"사본 저장 후 최신본 열기").click()
                cp=a.get_by_role("dialog",name="사본으로 저장",exact=True)
                btn(cp,"사본으로 저장").click()
                expect(a.locator(".onedit-pane:not(.tucked) .editor-status")).to_contain_text("v2",timeout=20000)
                find(a,personal,"Shared21")
                find(a,personal,"Private21",False)
                print("PASS mixed writer copy then latest", "--peer-first" in sys.argv)
                return
            if "--shared-history" in sys.argv:
                from galpi_panel_browser import enter,title,find
                frame=enter(b)
                title(b,frame)
                b.keyboard.type("Peer17",delay=30)
                find(b,frame,"Peer17")
                a.bring_to_front()
                btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
                row=panel.locator(".file-entry").filter(has_text=name)
                file_action(row,"상세 정보 및 관리",name).click()
                expect(file_action(row,"삭제")).to_have_count(0)
                expect(btn(row,"이름 변경")).to_have_count(0)
                file_action(row,"버전 관리").click()
                expect(btn(row,"새 버전 추가")).to_be_disabled()
                btn(row,"보관").click()
                btn(a.get_by_role("dialog", name="문서를 보관할까요?"),"보관").click()
                expect(row).to_contain_text("보관")
                b.bring_to_front()
                find(b,frame,"Peer17")
                btn(b,"버전 저장").click()
                expect(b.locator(".editor-status")).to_contain_text("v2 저장됨",timeout=18000)
                btn(b,"문서 닫기").click()
                a.bring_to_front()
                btn(panel,"공유 문서함").click()
                btn(a,name+" 상세 보기").click()
                expect(a.locator(".team-title")).to_contain_text("최신 저장본 v2")
                if not a.locator(".team-history summary").is_visible():a.locator(".team-title").click()
                a.locator(".team-history summary").click()
                label=a.locator(".team-version").first
                expect(label).to_contain_text("공동편집 저장 · 이강민")
                stamp=label.locator("small").first.inner_text()
                btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
                file_action(row,"상세 정보 및 관리",name).first.click()
                file_action(row,"버전 관리").first.click()
                meta=row.locator(".version-metadata").first
                expect(meta).to_contain_text("공동편집 저장 · 이강민")
                expect(meta).to_contain_text(stamp)
                with a.expect_download() as received:
                    btn(row,"원본 다운로드 · "+name+" v2").click()
                with zipfile.ZipFile(received.value.path()) as z:
                    assert z.read("Contents/section0.xml").count(b"Peer17")==1
                print("PASS active archive, protected delete, v2 author and timestamp, peer text")
                return
            expect(a.locator(".hub-review")).to_contain_text("이강민")
            expect(a.get_by_label("검토 요청 대상")).to_have_count(0)
            expect(a.get_by_label("의견 대상 버전")).to_have_count(0)
            btn(a,"검토 요청").click()
            expect(a.locator(".team-title")).to_contain_text("검토 중")
            b.bring_to_front()
            b.keyboard.press("Escape")
            btn(b,"업무공간").click()
            btn(b,"알림함").click()
            item=b.locator(".hub-line").filter(has_text="검토 요청").first
            expect(item).to_be_visible()
            b.screenshot(path=OUT/"inbox.png")
            item.click()
            b.get_by_label("의견 알림 대상").select_option(label="김하늘")
            b.get_by_label("검토 의견",exact=True).fill("현장 의견을 시범과제에 반영해 주세요.")
            btn(b,"등록").click()
            expect(b.get_by_text("현장 의견을 시범과제에 반영해 주세요.",exact=True)).to_be_visible()
            b.screenshot(path=OUT/"review.png")
            a.bring_to_front()
            btn(a,"알림함").click()
            expect(a.locator(".hub-line").filter(has_text="이강민").first).to_be_visible()
            a.locator(".hub-line").filter(has_text="이강민").first.click()
            a.locator(".team-history summary").click()
            btn(a,"검토 완료").click()
            expect(a.locator(".team-version").first).to_contain_text("검토 완료")
            btn(a,"v1 확정본 지정").click()
            btn(a.get_by_role("dialog",name="v1 확정본 지정",exact=True),"v1 확정본 지정").click()
            expect(a.locator(".team-title")).to_contain_text("확정 v1")
            expect(a.locator(".version-toast")).to_contain_text("v1 확정본 지정 완료")
            btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
            expect(panel.locator(".hub-feedback")).to_contain_text("문서 1개")
            expect(panel.locator(".file-entry").filter(has_text=name)).to_contain_text("확정본")
            a.screenshot(path=OUT/"final-hub.png")
            file=panel.locator(".file-entry").filter(has_text=name)
            file_action(file,"상세 정보 및 관리",name).click()
            expect(file).to_contain_text("이동·삭제하려면")
            file_action(file,"버전 관리").click()
            expect(file.locator(".version-metadata")).to_contain_text("검토 완료")
            expect(file.locator(".version-metadata")).to_contain_text("김하늘")
            btn(file,"보관").click()
            archive = a.get_by_role("dialog", name="문서를 보관할까요?")
            expect(archive).to_contain_text("기존 공유 대상")
            btn(archive,"취소").click()
            b.bring_to_front()
            btn(b,"공유 문서함 새로고침").click()
            expect(b.locator(".team-title")).to_contain_text("확정 v1")
            a.bring_to_front()
            print("PASS shared archive cancellation, version author and review")
            btn(panel,"최근 파일").click()
            expect(panel.locator(".hub-line").filter(has_text=name)).to_have_count(1)
            expect(panel.locator(".hub-line").filter(has_text="현장 의견 정리.txt")).to_be_visible()
            btn(a.locator("#chat-sidebar"),"행정AX 추진").click()
            requests=[]
            a.on("request",lambda r:requests.append(r.method) if r.url.endswith("/teams/bind") else None)
            btn(panel,"업무공간 초대").click()
            invitation=a.get_by_role("dialog",name="업무공간 초대",exact=True)
            expect(invitation.get_by_label("초대 권한")).to_have_value("edit")
            invitation.screenshot(path=OUT/"workspace-invite-first.png")
            a.keyboard.press("Escape")
            expect(invitation).not_to_be_visible()
            expect(btn(panel,"업무공간 초대")).to_be_focused()
            assert not requests
            btn(panel,"업무공간 초대").click()
            invitation.get_by_label("초대 권한").select_option("view")
            btn(invitation,"링크로 초대").click()
            expect(invitation.get_by_label("링크 참여 권한")).to_have_value("view")
            a.set_viewport_size({"width":390,"height":844})
            expect(invitation).to_contain_text("로그인한 회원 1명이 24시간")
            invitation.get_by_label("링크 참여 권한").select_option("view")
            assert invitation.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
            invitation.screenshot(path=OUT/"workspace-link-mobile.png")
            btn(invitation,"회원 1회 초대 링크 만들기").click()
            url=invitation.get_by_label("초대 링크",exact=True).input_value()
            assert url.startswith(host+"/#invite=")
            assert requests==["POST"]
            b.bring_to_front()
            b.goto("about:blank")
            b.goto(url)
            expect(b.locator(".team-card").first).to_contain_text("열람자")
            btn(b,"초대 수락").click()
            expect(b.locator(".team-open").filter(has_text="현장 의견 정리")).to_be_visible()
            expect(b.locator(".team-panel")).not_to_contain_text("첫 자료.txt")
            shared=b.get_by_label("업무공간 메모",exact=True)
            expect(b.locator(".workspace-note .note-preview")).to_contain_text("시범과제 선정 회의")
            expect(btn(b,"메모 편집")).to_have_count(0)
            b.screenshot(path=OUT/"note-reader.png")
            a.bring_to_front()
            a.keyboard.press("Escape")
            a.set_viewport_size({"width":1340,"height":860})
            expect(btn(panel,"공유 관리")).to_be_visible()
            btn(panel,"새 업무공간").click()
            panel.get_by_label("업무공간 이름",exact=True).fill("정책 검토")
            btn(panel,"만들기").click()
            expect(panel.get_by_role("heading",name="정책 검토")).to_be_visible()
            btn(panel,"업무공간 초대").click()
            invitation.get_by_label("이름 또는 이메일").fill("강")
            result=invitation.locator(".member-result").filter(has_text="이강민")
            expect(result).to_be_visible()
            invitation.screenshot(path=OUT/"member-search.png")
            result.click()
            btn(invitation,"업무공간에 초대").click()
            expect(a.get_by_text("초대를 보냈습니다.",exact=False)).to_be_visible()
            b.bring_to_front()
            b.reload()
            btn(b,"공유 초대 1건 보기").click()
            btn(b,"수락").click()
            expect(b.locator(".team-panel")).to_contain_text("정책 검토")
            expect(shared).to_have_value("")
            a.bring_to_front()
            btn(a.locator("#chat-sidebar"),"정책 검토").click()
            expect(memo).to_have_value("")
            b.bring_to_front()
            shared.fill("현장 의견 취합 완료")
            expect(b.locator(".workspace-note")).to_contain_text("저장됨")
            a.bring_to_front()
            memo.fill("기존 창의 작성 내용")
            expect(panel.locator(".workspace-note")).to_contain_text("다른 곳에서 먼저 수정했습니다")
            expect(memo).to_have_value("기존 창의 작성 내용")
            btn(panel,"최신 메모 열기").click()
            expect(panel.locator(".note-preview")).to_have_text("현장 의견 취합 완료")
            side=a.locator("#chat-sidebar")
            btn(side,"행정AX 추진").click()
            expect(panel.locator(".file-entry")).to_have_count(4)
            assert side.bounding_box()["width"]<=panel.bounding_box()["x"]+1
            btn(panel,"공간 목록").click()
            btn(panel,"행정AX 추진 옵션").click()
            btn(a,"하위 업무공간 만들기").click()
            panel.get_by_label("업무공간 이름",exact=True).fill("현장 의견 수렴")
            btn(panel,"만들기").click()
            expect(panel.get_by_role("heading",name="현장 의견 수렴")).to_be_visible()
            picker.set_input_files({"name":"nested.txt","mimeType":"text/plain","buffer":b"nested"})
            file_action(panel,"상세 정보 및 관리","nested.txt").click()
            file_action(panel,"삭제","nested.txt").click()
            btn(panel,"휴지통").click()
            expect(panel.locator(".hub-bin")).to_contain_text("원래 위치 · 행정AX 추진 › 현장 의견 수렴")
            btn(panel,"복구").click()
            btn(panel,"복구 위치 열기").click()
            expect(panel.locator(".file-entry")).to_contain_text("nested.txt")
            print("PASS nested restore")
            btn(side,"행정AX 추진").click()
            expect(panel.locator(".hub-children")).to_contain_text("현장 의견 수렴")
            expect(panel.locator(".file-entry")).to_have_count(4)
            a.mouse.move(5,10)
            a.screenshot(path=OUT/"workspace-overview.png")
            body=panel.locator(".panel-body").first
            y=body.evaluate("el=>{el.scrollTop=180;return el.scrollTop}")
            assert y>0
            btn(side,"정책 검토").click()
            expect(panel.locator(".note-preview")).to_have_text("현장 의견 취합 완료")
            btn(side,"행정AX 추진").click()
            expect(body).to_have_js_property("scrollTop",y)
            expect(btn(side,"행정AX 추진")).to_have_attribute("aria-current","page")
            side.locator(".project .chat-row").filter(has_text="시범과제").first.click()
            expect(panel).not_to_be_visible()
            btn(side,"행정AX 추진").click()
            expect(panel.locator(".file-entry")).to_have_count(4)
            expect(body).to_have_js_property("scrollTop",y)
            panel.locator(".workspace-folder").filter(has_text="미분류").first.click()
            row=panel.locator(".file-entry").filter(has_text="첫 자료.txt")
            expect(row).to_be_visible()
            file_action(row,"상세 정보 및 관리","첫 자료.txt").click()
            btn(row,"이동").click()
            move=row.get_by_label("첫 자료.txt 업무공간 이동",exact=True)
            move.select_option(label="정책 검토")
            prompt=a.get_by_role("dialog",name="업무공간 이동")
            expect(prompt).to_contain_text("정책 검토")
            expect(prompt).to_contain_text("AI 검색")
            btn(prompt,"취소").click()
            expect(move).to_have_value("")
            btn(side,"정책 검토").click()
            expect(panel.locator(".file-entry").filter(has_text="첫 자료.txt")).to_have_count(0)
            b.reload()
            btn(b,"업무공간").click()
            btn(b.get_by_role("dialog"),"공유 문서함").click()
            b.locator(".team-open").filter(has_text="정책 검토").first.click()
            expect(b.locator(".team-panel")).not_to_contain_text("첫 자료.txt")
            print("PASS cancelled move into shared folder")
            print("HUB OK",flush=True)
        except Exception:
            a.screenshot(path=OUT/"error-a.png")
            b.screenshot(path=OUT/"error-b.png")
            raise
        return

    if "--recents" in sys.argv:
        p=user("a")
        p.set_viewport_size({"width":1440,"height":960})
        rail=p.locator("#chat-sidebar")
        def ask(question,reply):
            for model in site.recorders:
                model.replies=[reply]
            msg=p.get_by_label("메시지",exact=True)
            msg.fill(question)
            msg.press("Enter")
            expect(p.locator("article").last).to_contain_text(reply.splitlines()[-1],timeout=20000)
        try:
            ask("주민교육 일정을 정리해 줘","교육 일정은 4월 6일입니다.")
            btn(p,"새 대화 시작").click()
            ask("행정AX 추진계획을 한글 보고서로 작성해 줘","## 행정AX 추진계획\n\n민원 처리 절차를 점검합니다.")
            p.locator(".doc-card,.to-document").first.click()
            expect(p.locator(".doc-selection strong")).to_contain_text("편집 중",timeout=20000)
            btn(p,"저장").click()
            dialog=p.get_by_role("dialog",name="문서 저장",exact=True)
            dialog.get_by_label("파일명").fill("행정AX 추진계획")
            btn(dialog,"저장").click()
            expect(p.locator(".editor-status")).to_contain_text("v1 저장됨",timeout=15000)
            btn(p,"문서 닫기").click()
            expect(rail.locator(".nested-file")).to_have_count(1)
            btn(p,"공동편집").click()
            btn(p,"새 문서").click()
            p.get_by_placeholder("예시  1월 업무계획").fill("부서별 업무계획")
            btn(p,"공동편집 링크 만들기").click()
            btn(p,"문서 열기").click()
            expect(p.locator(".shared-pane .editor-status")).to_contain_text("동기화됨",timeout=25000)
            btn(p,"문서 닫기").click()
            expect(p.get_by_role("dialog",name="업무공간")).to_be_visible()
            p.keyboard.press("Escape")
            expect(rail.locator(".recent-file")).to_have_count(2)
            btn(p,"새 대화 시작").click()
            ask("회의 안건을 추천해 줘","시범사업 추진 일정을 논의하세요.")
            btn(rail,"회의 안건을 추천해 줘 고정").click()
            expect(btn(rail,"회의 안건을 추천해 줘 고정 해제")).to_be_visible()
            p.mouse.move(600,50)
            rail.screenshot(path=OUT/"sidebar-all.png")
            btn(rail,"대화").click()
            expect(rail.locator(".recent-file")).to_have_count(0)
            btn(rail,"문서").click()
            expect(rail.locator(".recent-file")).to_have_count(2)
            btn(rail,"부서별 업무계획.hwpx 고정").click()
            expect(btn(rail,"부서별 업무계획.hwpx 고정 해제").first).to_be_visible()
            p.mouse.move(600,50)
            rail.screenshot(path=OUT/"sidebar-docs.png")
            p.reload()
            expect(btn(rail,"부서별 업무계획.hwpx 고정 해제").first).to_be_visible()
            rail.locator(".recent-file .chat-row").filter(has_text="부서별").click()
            expect(p.locator(".shared-pane .editor-status")).to_contain_text("동기화됨",timeout=25000)
            btn(p,"문서 닫기").click()
            expect(p.get_by_role("dialog",name="업무공간")).to_be_visible()
            p.keyboard.press("Escape")
            rail.locator(".nested-file .chat-row").click()
            expect(p.locator(".editor-status")).to_contain_text("v1 저장됨",timeout=15000)
            btn(p,"문서 닫기").click()
            expect(p.locator(".editor-status")).to_have_count(0)
            item=rail.locator("[data-anchor]").filter(has_text="행정AX")
            item.hover()
            item.locator(".row-more").click()
            btn(p,"업무공간으로 이동").click()
            btn(p,"새 업무공간 만들기").click()
            p.get_by_placeholder("업무공간 이름").fill("행정AX")
            btn(p,"만들고 이동").click()
            section=rail.locator(".section-threads")
            expect(section.locator(".recent-file")).to_have_count(1)
            expect(section.locator(".recent-file")).to_contain_text("행정AX 추진계획.hwpx")
            section.locator("[data-anchor] .chat-row").click()
            linked=btn(p,"연결 문서 1개")
            expect(linked).to_have_attribute("aria-expanded","false")
            p.mouse.move(600,50)
            p.screenshot(path=OUT/"section-all.png")
            rail.screenshot(path=OUT/"rail-all.png")
            btn(rail,"대화").click()
            expect(section.locator(".recent-file")).to_have_count(0)
            expect(section.locator("[data-anchor]")).to_have_count(1)
            expect(rail.locator(".recent-file")).to_have_count(0)
            p.mouse.move(600,50)
            rail.screenshot(path=OUT/"rail-chats.png")
            btn(rail,"문서").click()
            expect(section.locator("[data-anchor]")).to_have_count(0)
            expect(section.locator(".recent-file")).to_have_count(1)
            expect(rail.locator("[data-anchor]")).to_have_count(0)
            history=rail.locator(".document-history .recent-file")
            expect(history).to_have_count(2)
            expect(rail.locator(".recent-file")).to_have_count(4)
            expect(rail.locator(".recent-switch")).to_have_count(1)
            p.mouse.move(600,50)
            rail.screenshot(path=OUT/"rail-docs.png")
            linked.click()
            expect(p.locator(".linked-entry")).to_contain_text("행정AX 추진계획.hwpx")
            p.screenshot(path=OUT/"section-docs.png")
            p.keyboard.press("Escape")
            expect(linked).to_have_attribute("aria-expanded","false")
            btn(rail,"전체").click()
            linked.click()
            p.locator(".linked-entry").click()
            expect(p.locator(".editor-status")).to_contain_text("v1 저장됨",timeout=15000)
            btn(p,"문서 닫기").click()
            btn(rail,"행정AX 접기").click()
            expect(section).to_have_count(0)
            btn(rail,"대화").click()
            expect(btn(rail,"행정AX")).to_be_visible()
            btn(rail,"행정AX 펼치기").click()
            expect(section.locator("[data-anchor]")).to_have_count(1)
            btn(rail,"전체").click()
            def save_report(name):
                ask(name+"을 별도 한글 보고서로 작성해 줘","## "+name+"\n\n"+name+"을 정리합니다.")
                p.locator("article").last.locator(".doc-card,.to-document").first.click()
                expect(p.locator(".doc-selection strong")).to_contain_text("편집 중",timeout=20000)
                btn(p,"저장").click()
                dialog.get_by_label("파일명").fill(name)
                btn(dialog,"저장").click()
                expect(p.locator(".editor-status")).to_contain_text("v1 저장됨",timeout=15000)
                btn(p,"문서 닫기").click()
            for name in ["민원처리 현황","시범사업 추진일정","부서별 역할"]:
                save_report(name)
            expect(section.locator(".recent-file,[data-anchor]")).to_have_count(3)
            expect(btn(section,"더 보기")).to_be_visible()
            p.mouse.move(600,50)
            rail.screenshot(path=OUT/"rail-more.png")
            btn(section,"더 보기").click()
            expect(section.locator(".recent-file")).to_have_count(4)
            expect(section.locator("[data-anchor]")).to_have_count(1)
            btn(section,"간략히 보기").click()
            expect(section.locator(".recent-file,[data-anchor]")).to_have_count(3)
            btn(rail,"문서").click()
            expect(section.locator(".recent-file")).to_have_count(3)
            btn(section,"더 보기").click()
            expect(section.locator(".recent-file")).to_have_count(4)
            expect(history).to_have_count(5)
            expect(history.first).to_contain_text("부서별 역할")
            expect(history.filter(has_text="부서별 업무계획")).to_have_count(1)
            p.mouse.move(600,50)
            rail.screenshot(path=OUT/"rail-files.png")
            p.screenshot(path=OUT/"document-history.png")
            btn(rail,"전체").click()
            btn(p,"새 대화 시작").click()
            for name in ["주민교육 일정","교육장 배치계획","분기별 예산안","현장점검 계획","협의회 안건","정책간담회 결과","성과지표"]:
                save_report(name)
            btn(rail,"문서").click()
            expect(history).to_have_count(10)
            expect(history.first).to_contain_text("성과지표")
            p.mouse.move(600,50)
            rail.screenshot(path=OUT/"first-ten.png")
            rail.locator("nav").hover()
            p.mouse.wheel(0,1200)
            expect(history).to_have_count(12)
            p.mouse.move(600,50)
            p.mouse.move(110,650)
            p.mouse.wheel(0,1200)
            p.wait_for_timeout(350)
            p.mouse.move(600,50)
            rail.screenshot(path=OUT/"after-scroll.png")
            expect(history.filter(has_text="행정AX 추진계획")).to_have_count(1)
            history.filter(has_text="행정AX 추진계획").locator(".chat-row").click()
            expect(p.locator(".editor-status")).to_contain_text("v1 저장됨",timeout=15000)
            btn(p,"문서 닫기").click()
            expect(history.first).to_contain_text("행정AX 추진계획")
            print("PASS pinned, section, 10 to 12 history, reopen and reorder")
        except Exception:
            p.screenshot(path=OUT/"recent-error.png")
            raise
        return

    if WEB_SWITCH:
        from galpi_collab_failover import verify_switch
        verify_switch(user("a"), browser, site, FIXTURE, host)
        return

    if "--link7job" in sys.argv:
        from galpi_collection_browser import _cell,_rendered
        from datetime import date,timedelta
        p=user("a")
        p.context.grant_permissions(["clipboard-read","clipboard-write"],origin=host)
        p.set_default_timeout(12500)
        btn(p.locator("#chat-sidebar"),"문서 취합").click()
        try:
            btn(p,"새 한글 서식으로 요청하기").click()
            with p.expect_file_chooser() as choice:
                btn(p,"기기에서 선택").click()
            choice.value.set_files(FIXTURE)
            p.get_by_label("취합명",exact=True).fill("가상 업무")
            p.get_by_label("대상 기관",exact=True).fill("가람시\n새봄시")
            p.get_by_label("제출 기한",exact=True).fill((date.today()+timedelta(days=5)).isoformat())
            p.get_by_role("button", name=__import__('re').compile("^(취합 시작|메일 없이 시작)$")).click()
            board=p.locator(".collection-board")
            tally=board.locator(".collection-total")
            expect(tally).to_have_text("0/2",timeout=30000)
            btn(board,"전체 링크 복사").click()
            expect(board.locator(".collection-notice")).to_contain_text("2개")
            url=p.evaluate("navigator.clipboard.readText()").splitlines()[0].split("\t")[-1]
            print("PASS collection invite")
            guest=browser.new_page(ignore_https_errors=True)
            guest.goto(url)
            guest.get_by_placeholder("참여자에게 표시할 이름").fill("나래")
            btn(guest,"참여하기").click()
            expect(guest.locator(".guest-editor .editor-status")).to_contain_text("동기화됨",timeout=35000)
            gf=guest.frame_locator("iframe")
            _cell(guest,gf)
            guest.keyboard.insert_text("교육 20명")
            _rendered(gf,"교육 20명")
            btn(guest,"정식 저장").click()
            expect(guest.locator(".guest-editor .editor-status")).to_contain_text("저장됨",timeout=20000)
            expect(guest.locator(".submission-status")).to_contain_text("미제출")
            expect(tally).to_have_text("0/2")
            guest.screenshot(path=OUT/"pre-submit.png")
            print("PASS save separate")
            btn(guest,"제출하기").click()
            expect(guest.locator(".submission-status")).to_contain_text("제출 완료",timeout=20000)
            p.bring_to_front()
            expect(tally).to_have_text("1/2",timeout=40000)
            p.screenshot(path=OUT/"submitted.png")
            print("PASS submission")
        except Exception:
            p.screenshot(path=OUT/"job-debug.png")
            if 'guest' in locals():
                guest.screenshot(path=OUT/"submit-debug.png")
            raise
        return
    if "--link7" in sys.argv:
        from galpi_panel_browser import title, find
        owner,other=user("a"),user("b")
        btn(owner.locator("#chat-sidebar"),"공동편집").click()
        dialog=owner.get_by_role("dialog",name="공동편집",exact=True)
        btn(dialog,"새 문서").click()
        dialog.get_by_placeholder("예시  1월 업무계획").fill("합동계획")
        expect(dialog.get_by_label("유효기간")).to_have_value("7")
        btn(dialog,"공동편집 링크 만들기").click()
        url=dialog.get_by_label("공동편집 초대 링크").input_value()
        btn(dialog,"문서 열기").click()
        def joined(p):
            expect(p.locator(".shared-pane .editor-status")).to_contain_text("동기화됨",timeout=35000)
            return p.frame_locator(".shared-pane iframe")
        of=joined(owner)
        print("PASS owner")
        btn(other.locator("#chat-sidebar"),"공동편집").click()
        hub=other.get_by_role("dialog",name="공동편집",exact=True)
        hub.get_by_text("초대 링크로 참여",exact=True).click()
        hub.get_by_label("초대 링크",exact=True).fill(url)
        with other.context.expect_page() as launched:
            btn(hub,"새 탭에서 열기").click()
        expect(hub.get_by_label("초대 링크",exact=True)).to_have_value("")
        other=launched.value
        print("PASS join via hub")
        btn(other,"참여하기").click()
        mf=joined(other)
        title(other,mf)
        other.keyboard.type("MemberText")
        find(owner,of,"MemberText")
        print("PASS member")
        guest=browser.new_page(ignore_https_errors=True)
        guest.goto(url)
        guest.get_by_placeholder("참여자에게 표시할 이름").fill("나래")
        btn(guest,"참여하기").click()
        status=guest.locator(".guest-editor [role=status]").first
        expect(status).to_have_text("동기화됨",timeout=35000)
        gf=guest.frame_locator("iframe")
        title(guest,gf)
        guest.keyboard.type("GuestText")
        guest.keyboard.insert_text("공동검토")
        find(owner,of,"GuestText")
        find(other,mf,"GuestText")
        print("PASS guest edit")
        expect(of.locator("#co-list span[title*='이강민']")).to_have_count(1)
        expect(of.locator("#co-list span[title*='나래']")).to_have_count(1)
        owner.screenshot(path=OUT/"peers.png")
        expect(btn(guest,"정식 저장")).to_be_enabled()
        guest.keyboard.press("Control+s")
        expect(status).to_contain_text("저장됨",timeout=15000)
        guest.screenshot(path=OUT/"guest-save.png")
        with guest.expect_download(timeout=12000) as down:
            btn(guest,"한글 파일 받기").click()
        from zipfile import ZipFile
        with ZipFile(down.value.path()) as hwpx:
            contents=hwpx.read("Contents/section0.xml")
            assert b"GuestText" in contents and b"MemberText" in contents
        assert "공동검토".encode() in contents
        print("PASS save download")
        btn(owner,"공유 문서 의견").click()
        review=owner.get_by_role("dialog",name="공유 문서 의견")
        review.get_by_label("검토 의견").fill("저장본 검토 요청")
        btn(review,"의견 등록").click()
        expect(review.get_by_text("저장본 검토 요청",exact=True)).to_be_visible()
        owner.screenshot(path=OUT/"review-link.png")
        owner.keyboard.press("Escape")
        print("PASS owner comment")
        other.bring_to_front()
        btn(other,"공유 문서 의견").click()
        limited=other.get_by_role("dialog",name="공유 문서 의견")
        expect(limited.get_by_label("의견 담당자")).to_have_count(0)
        expect(limited.get_by_text("저장본 검토 요청",exact=True)).to_have_count(0)
        limited.get_by_label("검토 의견").fill("링크 참여 의견")
        btn(limited,"의견 등록").click()
        expect(limited.get_by_text("의견을 등록했습니다.",exact=True)).to_be_visible()
        other.keyboard.press("Escape")
        owner.bring_to_front()
        btn(owner,"공유 문서 의견").click()
        expect(review.get_by_text("링크 참여 의견",exact=True)).to_be_visible()
        owner.keyboard.press("Escape")
        print("PASS room-only current comment")
        for tab,editor in [(owner,of),(other,mf),(guest,gf)]:
            title(tab,editor)
            tab.keyboard.press("Control+End")
        for tab,word in [(owner,"봄날"),(other,"겨울"),(guest,"가을")]:
            tab.keyboard.insert_text(word)
        for tab,editor in [(owner,of),(other,mf),(guest,gf)]:
            for word in ("봄날","겨울","가을"):
                find(tab,editor,word)
        print("PASS three Korean inputs")
        expect(btn(owner,"버전 저장")).to_be_enabled()
        expect(btn(guest,"정식 저장")).to_be_enabled()
        owner.keyboard.press("Control+s")
        guest.keyboard.press("Control+s")
        expect(status).to_contain_text("저장됨",timeout=20000)
        with guest.expect_download(timeout=15000) as saved:
            btn(guest,"한글 파일 받기").click()
        with ZipFile(saved.value.path()) as hwpx:
            body=hwpx.read("Contents/section0.xml").decode()
            assert all(word in body for word in ("봄날","겨울","가을","GuestText","MemberText"))
        print("PASS concurrent save and download")
        if os.getenv("CHECK_FOLLOW_COPY"):
            expect(btn(other.locator(".shared-pane"),"저장 옵션")).to_have_count(0)
            owner.bring_to_front()
            btn(owner.locator(".shared-pane"),"저장 옵션").click()
            copy=owner.get_by_role("dialog",name="사본으로 저장")
            expect(copy).to_contain_text("정식 저장본")
            owner.screenshot(path=OUT/"copy.png")
            with owner.expect_download(timeout=15000) as received:
                btn(copy,"사본으로 저장").click()
            assert received.value.suggested_filename.endswith(".hwpx")
            with ZipFile(received.value.path()) as hwpx:
                assert not hwpx.testzip() and b"MemberText" in hwpx.read("Contents/section0.xml")
            print("PASS member copy download and link-only restriction")
            return
        guest.bring_to_front()
        btn(guest,"의견 작성").click()
        guest.get_by_label("의견",exact=True).fill("검토 완료")
        btn(guest,"의견 등록").click()
        expect(guest.get_by_role("dialog")).to_have_count(0)
        with guest.context.expect_page() as opened:
            guest.get_by_role("link",name="회원가입").click()
        p=opened.value
        p.locator("#account-email").fill("c@example.org")
        p.locator("#account-name").fill("나래")
        p.locator("#signup-code").fill(code)
        btn(p,"가입하고 비밀번호 받기").click()
        btn(p,"보관했어요. 시작하기").click()
        expect(p.locator("#chat-sidebar .identity")).to_be_visible()
        guest.bring_to_front()
        btn(guest,"회원으로 이 문서 다시 열기").click()
        btn(guest,"참여하기").click()
        find(guest,joined(guest),"GuestText")
        guest.screenshot(path=OUT/"rejoined.png")
        print("PASS signup rejoin")
        guest.context.close()
        owner.bring_to_front()
        btn(owner,"공동편집 링크").click()
        btn(owner,"열람 링크").click()
        btn(owner,"링크 만들기").click()
        viewerurl=owner.get_by_label("공동편집 초대 링크").input_value()
        assert viewerurl!=url
        v=browser.new_page(ignore_https_errors=True,viewport={"width":390,"height":844})
        v.goto(viewerurl)
        v.get_by_placeholder("참여자에게 표시할 이름").fill("열람자")
        btn(v,"참여하기").click()
        expect(v.locator(".guest-editor .editor-status")).to_contain_text("동기화됨",timeout=30000)
        expect(btn(v,"정식 저장")).to_have_count(0)
        vf=v.frame_locator("iframe")
        title(v,vf)
        v.keyboard.type("Forbidden")
        v.keyboard.press("Control+s")
        v.wait_for_timeout(500)
        find(v,vf,"Forbidden",False)
        v.screenshot(path=OUT/"viewer.png")
        print("PASS viewer")
        owner.bring_to_front()
        btn(owner,"링크 해제").click()
        expect(btn(owner,"링크 만들기")).to_be_visible()
        v.reload()
        expect(v.get_by_role("alert")).to_be_visible(timeout=15000)
        print("PASS revoke")
        return
    if "--coauthor" in sys.argv:
        from galpi_panel_browser import title, find
        owner = user("a")
        expect(btn(owner, "새 한글 문서")).to_have_count(0)
        btn(owner, "새 업무공간").click()
        owner.get_by_placeholder("업무공간 이름").fill("주간계획")
        btn(owner, "만들기").click()
        expect(btn(owner, "주간계획")).to_be_visible()
        owner.context.grant_permissions(["clipboard-read","clipboard-write"],origin=host)
        expect(btn(owner, "공유 문서함")).to_have_count(0)
        btn(owner, "업무공간").click()
        dialog=owner.get_by_role("dialog",name="업무공간",exact=True)
        btn(dialog,"공유 문서함").click()
        expect(dialog.locator(".team-panel")).to_be_visible()
        dialog.locator(".workspace-folder").filter(has_text="모든 파일").click()
        expect(dialog.locator(".workspace-rail")).to_be_visible()
        owner.keyboard.press("Escape")
        btn(owner, "공동편집").click()
        dialog=owner.get_by_role("dialog",name="공동편집",exact=True)
        expect(btn(owner,"불러오기")).to_have_attribute("aria-pressed","true")
        btn(dialog,"닫기").focus()
        owner.keyboard.press("Shift+Tab")
        assert dialog.evaluate("el=>el.contains(document.activeElement)")
        owner.keyboard.press("Tab")
        expect(btn(dialog,"닫기")).to_be_focused()
        dialog.screenshot(path=OUT/"drop-start.png")
        zone=dialog.locator(".coauthor-drop")
        zone.drop({"files":[FIXTURE,FIXTURE]})
        expect(dialog.get_by_role("alert")).to_contain_text("한 개")
        expect(btn(owner,"공동편집 링크 만들기")).to_be_disabled()
        with owner.expect_file_chooser() as chooser:
            zone.click()
        chooser.value.set_files(str(FIXTURE))
        expect(owner.get_by_placeholder("예시  1월 업무계획")).to_have_value(FIXTURE.stem)
        btn(owner,"새 문서").click()
        owner.get_by_placeholder("예시  1월 업무계획").fill("합동계획")
        btn(owner,"불러오기").click()
        expect(owner.get_by_placeholder("예시  1월 업무계획")).to_have_value(FIXTURE.stem)
        btn(owner,"새 문서").click()
        expect(owner.get_by_placeholder("예시  1월 업무계획")).to_have_value("합동계획")
        owner.get_by_label("입장 암호 설정").check()
        owner.get_by_label("입장 암호",exact=True).fill("      ")
        expect(btn(owner,"공동편집 링크 만들기")).to_be_disabled()
        owner.get_by_label("입장 암호 설정").uncheck()
        btn(owner, "공동편집 링크 만들기").click()
        dialog.screenshot(path=OUT/"guest-invite-ready.png",mask_color="#e9e7f9",mask=[dialog.get_by_label("공동편집 초대 링크")])
        expect(btn(owner,"초대 문구 복사")).to_have_count(0)
        btn(owner, "링크 복사").click()
        expect(owner.get_by_text("링크를 복사했습니다.",exact=True)).to_be_visible()
        btn(owner, "문서 열기").click()
        expect(owner.locator(".shared-pane .editor-status")).to_contain_text("동기화됨",timeout=25000)
        bar=owner.locator(".shared-pane .editor-status")
        expect(btn(bar,"버전 저장")).to_have_text("저장")
        expect(btn(bar,"선택한 글로 대화")).to_be_visible()
        for width in (390,1340):
            owner.set_viewport_size({"width":width,"height":844})
            owner.wait_for_timeout(400)
            assert bar.evaluate("el=>el.scrollWidth<=el.clientWidth+1 && el.offsetHeight<=48")
            bar.screenshot(path=OUT/f"bar-{width}.png")
        frame = owner.frame_locator(".shared-pane iframe")
        def issue(password=""):
            btn(owner,"공동편집 링크").click()
            if password:
                owner.get_by_label("입장 방식").select_option("protected")
                owner.get_by_label("입장 암호").fill(password)
            btn(owner,"링크 만들기").click()
            url = owner.get_by_label("공동편집 초대 링크").input_value()
            owner.keyboard.press("Escape")
            return url

        def guest(url,name,password=""):
            p=browser.new_page(ignore_https_errors=True, viewport={"width":390,"height":844} if password else None)
            watch(p)
            p.goto(url)
            p.get_by_label("이름",exact=True).fill(name)
            if password:
                p.get_by_label("입장 암호").fill("incorrect")
                btn(p,"참여하기").click()
                expect(p.get_by_role("alert")).to_contain_text("암호")
                p.get_by_label("입장 암호").fill(password)
            btn(p,"참여하기").click()
            expect(p.get_by_role("status")).to_have_text("동기화됨",timeout=20000)
            return p

        url=owner.evaluate("navigator.clipboard.readText()")
        assert url.startswith(host+"/#join=")
        btn(owner,"공동편집 링크").click()
        assert owner.get_by_label("공동편집 초대 링크").input_value()==url
        owner.keyboard.press("Escape")
        b=guest(url,"나래")
        c=guest(url,"한울")
        f=b.frame_locator("iframe")
        title(b,f)
        b.keyboard.type("SharedText")
        find(owner,frame,"SharedText")
        find(c,c.frame_locator("iframe"),"SharedText")
        print("two guests and owner synced")
        owner.bring_to_front()
        btn(owner,"버전 저장").click()
        expect(owner.locator(".shared-pane .editor-status")).to_contain_text("v2",timeout=15000)
        btn(owner,"공동편집 링크").click()
        btn(owner,"링크 해제").click()
        expect(owner.get_by_role("dialog")).to_contain_text("해제했습니다")
        owner.keyboard.press("Escape")
        expect(b.get_by_role("status")).not_to_have_text("동기화됨",timeout=10000)
        c.reload()
        expect(c.get_by_role("alert")).to_contain_text("해제")
        # Both former guests have now observed revocation. Retire their
        # isolated profiles before starting the password-protected sessions.
        b.context.close()
        c.context.close()
        d=guest(issue("test-987"),"보람","test-987")
        find(d,d.frame_locator("iframe"),"SharedText")
        d.context.close()
        owner.bring_to_front()
        btn(owner,"공동편집").click()
        zone.drop({"files":FIXTURE})
        dialog.screenshot(path=OUT/"drop-picked.png")
        expect(owner.get_by_placeholder("예시  1월 업무계획")).to_have_value(FIXTURE.stem)
        owner.get_by_label("입장 암호 설정").check()
        owner.get_by_label("입장 암호",exact=True).fill("sample-987")
        btn(owner,"공동편집 링크 만들기").click()
        uploaded=owner.get_by_label("공동편집 초대 링크").input_value()
        expect(btn(owner,"문서 열기")).to_be_visible()
        btn(owner,"링크 복사").click()
        expect(owner.get_by_text("링크를 복사했습니다.",exact=True)).to_be_visible()
        assert owner.evaluate("navigator.clipboard.readText()")==uploaded
        guest(uploaded,"보미","sample-987")
        print("PASS guest links, revocation, password, v2 and HWPX upload")
        return

    if "--mobile-save" in sys.argv:
        from galpi_panel_181 import personal_save

        page = user("a")
        try:
            return personal_save(page, OUT, site)
        except Exception:
            page.screenshot(path=OUT / "error.png")
            raise
    def menu_probe(page, frame, mode):
        pane=page.locator(".onedit-pane:not(.tucked)")
        def check_size(width,height):
            page.set_viewport_size({"width":width,"height":height})
            page.wait_for_timeout(350)
            layout=pane.evaluate("""el=>{
              const bar=el.querySelector(".editor-status");
              if(bar.getBoundingClientRect().bottom>el.querySelector("iframe").getBoundingClientRect().top+1) throw Error("toolbar placement");
              return [el.clientHeight,el.querySelector("iframe").clientHeight,bar.offsetHeight,bar.scrollWidth-bar.clientWidth];
            }""")
            print(mode,width,layout)
            assert layout[3]<=1 and layout[2]<=(44 if width<=960 else 35)
            assert layout[0]-layout[1]==layout[2]
            page.screenshot(path=OUT/f"{mode}-{width}.png")

        if "--fit-width" in sys.argv:
            from galpi_file_menu_check import fit_width
            fit_width(page, frame, mode, OUT)
        for width,height in [(390,844),(1340,860)]:
            check_size(width,height)
        frame.get_by_text("파일",exact=True).first.click(timeout=5000)
        page.screenshot(path=OUT/(mode+"-file-menu.png"))
        entries=frame.locator('[role="menuitem"]:visible').evaluate_all(
            "els=>els.map(e=>[e.querySelector('.menu-row-label')?.textContent || e.innerText,e.disabled])")
        print(mode,entries)
        for label in ("새 문서","다른 이름으로 저장하기…","문서 닫기"):
            assert [label,True] in entries
        for label in ("PDF로 저장…", "불러오기…", "인쇄…"):
            assert [label, False] in entries
        if "--open" in sys.argv:
            dialog=page.get_by_role("dialog",name="불러오기",exact=True)
            frame.get_by_text("불러오기…",exact=True).click(timeout=4000)
            expect(dialog).to_be_visible()
            btn(dialog,"닫기").click()
            title(page,frame)
            page.keyboard.press("Control+o")
            expect(dialog).to_be_visible()
            btn(dialog,"닫기").click()
            frame.locator("#host-open-button").click()
            expect(dialog).to_be_visible()
            btn(dialog,"닫기").click()
            print(mode,"native file menu, toolbar and Ctrl+O passed")
            if "--native-print" in sys.argv:
                from galpi_file_menu_check import print_preview
                print_preview(browser,page,frame,mode,OUT)
            frame.get_by_text("파일",exact=True).first.click()
        assert ["저장하기",False] in entries and ["제품 정보",False] in entries
        if mode=="personal":
            frame.get_by_text("저장하기",exact=True).click(timeout=5000)
            modal=page.get_by_role("dialog",name="문서 저장")
            expect(modal).to_be_visible()
            btn(modal,"취소").click()
            expect(modal).to_have_count(0)
            if "--open" in sys.argv:
                from galpi_file_menu_check import check_save_focus
                check_save_focus(page,frame)
            frame.get_by_text("파일",exact=True).first.click()
            frame.get_by_text("저장하기",exact=True).click()
            modal.get_by_label("파일명").fill("편집창공유")
            btn(modal,"저장").click()
            expect(pane.locator(".editor-status")).to_contain_text("v1 저장됨",timeout=15000)
            if "--open" in sys.argv:
                check_save_focus(page,frame,saved=True)
            print("personal file save → cancel, then v1")
        else:
            with page.expect_response(lambda r: "action=save" in r.url,timeout=12000) as saved:
                frame.get_by_text("저장하기",exact=True).click(timeout=5000)
            assert saved.value.ok
            expect(pane.locator(".editor-status")).to_contain_text("v2 저장됨")
            print("shared file save → official v2")
        page.screenshot(path=OUT/(mode+"-compact.png"))

    if "--unified" in sys.argv:
        from galpi_panel_browser import enter, title, find

        a,b = user("a"),user("b")
        panel=a.get_by_role("dialog")
        def invite(label):
            a.get_by_label("이름 또는 이메일").fill("b@example.org")
            a.get_by_label("초대 권한").select_option("edit")
            btn(a,label).click()
            if label=="파일에 초대":
                expect(a.get_by_text("초대를 보냈습니다.",exact=False)).to_be_visible()
                expect(a.locator(".team-member")).to_have_count(0)
            else:
                expect(a.locator(".team-member").filter(has_text="이강민")).to_be_visible()
            b.bring_to_front()
            b.reload()
            btn(b,"공유 초대 1건 보기").click()
            btn(b,"수락").click()

        try:
            if "--handoff-only" not in sys.argv:
                panel.locator(".workspace-folder").filter(has_text="모든 파일").click()
                btn(panel,"새 업무공간").click()
                panel.get_by_label("업무공간 이름",exact=True).fill("문서검토")
                btn(panel,"만들기").click()
                expect(panel.get_by_role("heading",name="문서검토")).to_be_visible()
                btn(panel,"문서검토 옵션").click()
                btn(a,"하위 업무공간 만들기").click()
                child_name = panel.locator(".space-row:has(.selected) + .workspace-name-form input")
                expect(child_name).to_be_focused()
                child_name.fill("초안")
                btn(panel,"만들기").click()
                expect(panel.get_by_role("heading",name="초안")).to_be_visible()
                btn(panel,"문서검토 접기").click()
                expect(btn(panel,"초안 옵션")).to_have_count(0)
                btn(panel,"문서검토 펼치기").click()
                expect(btn(panel,"초안 옵션")).to_be_visible()
                panel.locator(".workspace-folder").filter(has_text="문서검토").click()
                picker=panel.get_by_label("업무공간 파일 첨부",exact=True)
                picker.set_input_files(str(kit/"공동작성.hwpx"))
                expect(btn(panel,"공동편집 · 공동작성.hwpx")).to_be_visible()
                picker.set_input_files({"name":"추가자료.txt","mimeType":"text/plain","buffer":b"workspace-only"})
                expect(panel.locator(".file-entry")).to_have_count(2)
                a.screenshot(path=OUT/"tree.png")
                a.set_viewport_size({"width":390,"height":844})
                btn(panel,"문서검토 접기").click()
                btn(panel,"문서검토 펼치기").click()
                expect(btn(panel,"초안 옵션")).to_be_visible()
                assert panel.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
                a.screenshot(path=OUT/"tree-mobile.png")
                a.set_viewport_size({"width":1340,"height":860})
                btn(panel,"공동편집 · 공동작성.hwpx").click()
                if "--invite-link" in sys.argv:
                    panel.get_by_text("링크로 초대",exact=True).click()
                    expect(panel.get_by_label("링크 참여 권한")).to_have_value("edit")
                    btn(panel,"회원 1회 초대 링크 만들기").click()
                    url=panel.get_by_label("초대 링크",exact=True).input_value()
                    b.goto("about:blank")
                    b.goto(url)
                    btn(b,"초대 수락").click()
                    expect(btn(b,"공동편집")).to_be_visible()
                    a.reload()
                    btn(a, "업무공간").click()
                    btn(a.get_by_role("dialog"), "공유 문서함").click()
                    expect(a.locator(".team-list-row")).to_have_count(1)
                    btn(a,"공동작성.hwpx 상세 보기").click()
                else:
                    invite("파일에 초대")
                expect(btn(b,"공동편집")).to_be_visible()
                expect(b.locator(".team-panel")).not_to_contain_text("추가자료")
                for page in (a,b):
                    page.bring_to_front()
                    permit=page.locator(".team-panel input[type=checkbox]")
                    permit.click()
                    expect(permit).to_be_checked()
                a.screenshot(path=OUT/"file-invite.png")
                btn(a,"‹ 공유 문서함").click()
                expect(a.locator(".team-list-row")).to_have_count(1)
                expect(a.locator(".team-list-row")).to_contain_text("내 업무공간 · 문서검토")
                a.screenshot(path=OUT/"shared-files.png")
                btn(a,"공동작성.hwpx 상세 보기").click()
                print("file invitation accepted + both permits")
                f=enter(a)
                g=enter(b)
                if "--presence" in sys.argv:
                    from galpi_presence_browser import measure
                    measure(OUT, user, a, b, f, g, ten="--ten" in sys.argv)
                    return
                title(a,f)
                a.keyboard.type("Alpha",delay=40)
                find(b,g,"Alpha")
                title(b,g)
                b.keyboard.type("Beta",delay=40)
                find(a,f,"Beta")
                a.bring_to_front()
                btn(a,"버전 저장").click()
                expect(a.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨",timeout=18000)
                if "--ops" in sys.argv:
                    a.wait_for_timeout(36100)
                    samples=site.ops.report()["latest"]
                    frames=[r for r in samples if r[2]=="browser.live.sdk"]
                    assert len({r[1] for r in frames})>=2
                    print("PASS joint diagnostics",len(frames))
                a.screenshot(path=OUT/"two-account.png")
                btn(b,"문서 닫기").click()
                btn(a,"문서 닫기").click()
                btn(a,"문서 관리").click()
                btn(a,"저장하고 모두의 편집 종료").click()
                btn(a,"저장 후 편집 종료").click()
                expect(btn(a,"저장하고 모두의 편집 종료")).to_have_count(0)
                with a.expect_download() as dl:
                    btn(a,"공동작성.hwpx 저장본 다운로드").click()
                copy=OUT/"공동작성-v2.hwpx"
                dl.value.save_as(str(copy))
                panel.locator(".workspace-folder").filter(has_text="모든 파일").click()
                with a.expect_download() as dl:
                    btn(panel,"원본 다운로드 · 공동작성.hwpx v2").click()
                assert dl.value.path().read_bytes()==copy.read_bytes()
                print("owner v2 identical",hashlib.sha256(copy.read_bytes()).hexdigest())
                panel.locator(".workspace-folder").filter(has_text="문서검토").click()
                btn(panel,"업무공간 초대").click()
                invite("업무공간에 초대")
                expect(b.locator(".team-open")).to_have_count(2)
                btn(b,"‹ 공유 문서함").click()
                btn(b,"바로가기 추가").click()
                b.locator(".workspace-folder").filter(has_text="바로가기").click()
                expect(b.locator(".team-open")).to_have_count(2)
                b.screenshot(path=OUT/"workspace-invite.png")
                b.locator(".team-open").filter(has_text="공동작성").click()
                g=b.frame_locator(".shared-pane iframe")
                for token in ("Beta","Alpha"):
                    find(b,g,token)
                print("workspace invitation + reopen pass")
                btn(b,"문서 닫기").click()
                a.bring_to_front()
                btn(a,"내보내기").click()
                expect(a.locator(".team-member")).to_have_count(1)
                b.reload()
                btn(b, "업무공간").click()
                btn(b.get_by_role("dialog"), "공유 문서함").click()
                expect(b.locator(".team-open")).to_have_count(1)
                expect(b.locator(".team-open")).to_contain_text("공동작성.hwpx")
                expect(b.locator(".team-panel")).not_to_contain_text("추가자료")
                expect(b.locator(".workspace-folder").filter(has_text="바로가기")).to_have_count(0)
                btn(b,"공동작성.hwpx 상세 보기").click()
                expect(btn(b,"공동편집")).to_be_visible()
                a.bring_to_front()
                btn(a,"공동작성.hwpx 상세 보기").click()
                a.get_by_role("button",name="구성원",exact=False).click()
                btn(a,"내보내기").click()
                expect(a.locator(".team-member")).to_have_count(1)
                b.reload()
                btn(b, "업무공간").click()
                btn(b.get_by_role("dialog"), "공유 문서함").click()
                expect(b.locator(".team-empty")).to_be_visible()
                print("inherited removal retained direct grant, direct removal cleared directory")
            if "--inbox" in sys.argv:
                a.bring_to_front()
                btn(a,"‹ 공유 문서함").click()
                seed_team(a)
                a.locator(".team-open").filter(has_text="행정혁신팀").click()
                expect(btn(a,"새 공동 문서")).to_be_visible()
                print("legacy space visible")
                return
            mobile_entry = "--handoff-mobile" in sys.argv and "--fit-width" in sys.argv
            if mobile_entry:
                b.set_viewport_size({"width":390,"height":844})
            b.reload()
            b.bring_to_front()
            if "--document-flow" in sys.argv:
                msg=b.get_by_label("메시지",exact=True)
                original="4월 6일 교육 2회"
                updated=original.replace("6일","9일")
                def ask(question,reply):
                    for model in site.recorders:
                        model.replies=[reply]
                    msg.fill(question)
                    msg.press("Enter")
                def export_doc(name,line):
                    with b.expect_download() as dl:
                        btn(b,"한글 파일 받기").click()
                    dest=OUT/(name+".hwpx")
                    dl.value.save_as(dest)
                    with zipfile.ZipFile(dest) as z:
                        assert not z.testzip()
                        root=ET.fromstring(z.read("Contents/section0.xml"))
                    text="".join(root.itertext())
                    print(name,text[:150])
                    assert all(s in text for s in (line,"정원 48명","장소 미정","315만원 협의 전"))
                    return [(p.get("paraPrIDRef"),[r.get("charPrIDRef") for r in p.findall("{*}run")]) for p in root.findall(".//{*}p")]
                ask("별뜰 주민교육 계획을 한글 보고서로 작성해줘. 제목과 본문 3줄만. 4월 6일 교육 2회, 정원 48명, 장소 미정, 예산 315만원 협의 전.",
                    "## 별뜰 주민교육 계획\n\n"+original+"\n\n정원 48명, 장소 미정\n\n예산 315만원 협의 전")
                b.locator(".doc-card,.to-document").first.click()
                expect(b.locator(".doc-selection strong")).to_contain_text("편집 중",timeout=20000)
                base=export_doc("before",original)
                ask("지금 열린 문서에서 4월 6일을 4월 9일로 바꿔줘. 날짜만 수정해.",updated)
                expect(b.locator(".edit-compare.after p")).to_have_text(updated,timeout=14000)
                b.screenshot(path=OUT/"review.png")
                btn(b,"취소").click()
                assert export_doc("cancel",original)==base
                btn(b,"수정안 다시 보기").click()
                btn(b,"문서에 반영").click()
                expect(b.locator("article").last).to_contain_text("문서에 반영했습니다")
                assert export_doc("approved",updated)==base
                btn(b.locator("article").last,"실행 취소").click()
                expect(b.locator("article").last).to_contain_text("실행 취소됨")
                assert export_doc("undo",original)==base
                btn(b,"다시 실행").click()
                expect(b.locator("article").last).to_contain_text("다시 적용됨")
                btn(b,"저장").click()
                dialog=b.get_by_role("dialog",name="문서 저장",exact=True)
                dialog.get_by_label("파일명").fill("별뜰")
                btn(dialog,"저장").click()
                status=b.locator(".editor-status")
                expect(status).to_contain_text("v1 저장됨",timeout=15000)
                def reopen(version):
                    btn(b,"문서 닫기").click()
                    btn(b,"업무공간").click()
                    if version=="v1":
                        btn(b,"별뜰.hwpx").press("Enter")
                    else:
                        b.get_by_role("searchbox",name="파일명 또는 본문 검색").fill("별뜰")
                        btn(b,"별뜰.hwpx").click()
                    expect(status).to_contain_text(version+" 저장됨",timeout=20000)
                reopen("v1")
                assert export_doc("reopen",updated)==base
                ask("현재 문서에서 4월 9일을 4월 10일로 바꿔줘. 날짜만 수정해.",updated.replace("9일","10일"))
                btn(b,"문서에 반영").click(timeout=13000)
                expect(btn(b,"저장")).to_be_enabled()
                b.route("**/onedit/save",lambda route:route.fulfill(status=503,json={"detail":"editor_index_failed"}),times=1)
                btn(b,"저장").click()
                expect(btn(b,"다시 저장")).to_be_enabled()
                assert export_doc("failed-save","4월 10일 교육 2회")==base
                btn(b,"다시 저장").click()
                expect(status).to_contain_text("v2 저장됨",timeout=15000)
                btn(b,"저장 옵션").click()
                btn(b,"사본으로 저장").click()
                copy=b.get_by_role("dialog",name="사본으로 저장")
                copy.get_by_label("파일명").fill("별뜰 복사")
                btn(copy,"사본으로 저장").click()
                expect(status).to_contain_text("v1 저장됨",timeout=15000)
                reopen("v2")
                export_doc("original-v2","4월 10일 교육 2회")
                print("document approval, cancel, undo, reopen, retry and copy passed")
                import asyncio
                attempted=threading.Event()
                release=threading.Event()
                def delayed(stream):
                    async def gate(*args,**kwargs):
                        attempted.set()
                        for _ in range(180):
                            if release.is_set():
                                break
                            await asyncio.sleep(.1)
                        async for event in stream(*args,**kwargs):
                            yield event
                    return gate
                for model in site.recorders:
                    model.stream=delayed(model.stream)
                ask("4월 10일을 4월 11일로 바꿔줘. 날짜만 수정해.","4월 11일 교육 2회")
                for _ in range(100):
                    if attempted.is_set():
                        break
                    b.wait_for_timeout(80)
                assert attempted.is_set()
                personal=b.frame_locator('iframe[title="온편집"]')
                title(b,personal)
                b.keyboard.type("Manual",delay=40)
                release.set()
                expect(b.locator("article").last).to_contain_text("문서에 반영되지 않았습니다",timeout=12000)
                expect(b.locator(".edit-compare")).to_have_count(0)
                export_doc("stale","4월 10일 교육 2회")
                print("manual change while waiting blocked old edit")
                return
            if "--press-check" in sys.argv:
                from tests.galpi.test_application import action
                # Deliberately use the same automatic lookup for both deliverables.
                msg=b.get_by_label("메시지",exact=True)
                for kind,question in (("notice","주민에게 배포할 안내문을 작성해 줘."),
                                      ("press","언론 배포용 보도자료를 작성해 줘.")):
                    sample = OUT / "sample.md"
                    answer = sample.read_text() if sample.exists() else "## 도서관 이용 안내\n\n정원은 40명이며 신청일은 미정입니다.\n\n문의: 문화과"
                    for recorder in site.recorders:
                        args = {} if recorder.key == Luna.key else {"scope": "document"}
                        recorder.replies = [action("writing_method", kind, method="press-release", **args),
                                            "도서관 정원 40명, 신청일 미정", answer]
                    msg.fill(question)
                    msg.press("Enter")
                    card=b.locator(".doc-card").last
                    expect(card).to_be_enabled(timeout=15000)
                    expect(b.locator("article .applied-writing")).to_have_count(0)
                    card.click()
                    expect(b.locator(".editor-status")).to_contain_text("새 문서를 만들었습니다",timeout=30000)
                    with b.expect_download() as dl:
                        btn(b,"한글 파일 받기").click()
                    out=OUT/(kind+".hwpx")
                    dl.value.save_as(out)
                    with zipfile.ZipFile(out) as archive:
                        assert archive.testzip() is None
                        root=ET.fromstring(archive.read("Contents/section0.xml"))
                        tables=len(root.findall(".//{*}tbl"))
                        body="".join(root.itertext())
                        print(kind,tables,len(body))
                        assert "40명" in body and ("보도시점" in body)==(kind=="press")
                        assert (tables>0)==(kind=="press")
                    if kind=="notice":
                        btn(b,"문서 닫기").click()
                        expect(b.locator(".onedit-pane:visible")).to_have_count(0)
                        b.locator("#chat-sidebar .new-chat").click()
                return
            if "--page-review" in sys.argv:
                msg=b.get_by_label("메시지",exact=True)
                msg.fill("한 쪽 보고서의 표를 유지해 줘")
                msg.press("Enter")
                b.locator(".to-document,.doc-card").first.click(timeout=16000)
                reduce_page=b.get_by_role("button", name="한 쪽으로 줄이기")
                expect(reduce_page).to_be_visible(timeout=18000)
                print("layout",reduce_page.inner_text())
                msg.fill("제목 유지")
                reduce_page.click()
                expect(msg).to_have_value("제목 유지\n직전 보고서를 한 쪽 분량으로 줄여 줘. 표와 수치, 미확정 조건, 핵심 결론을 유지하고 중복된 설명부터 정리해 줘.")
                b.screenshot(path=OUT/"page-review.png")
                print("page review draft passed")
                return
            if "--picker" in sys.argv:
                draft=b.locator("textarea:visible").first
                draft.fill("작성 중인 질문")
                btn(b,"한글문서 편집").click()
                picker=b.get_by_role("dialog",name="불러오기",exact=True)
                for label in ("이 기기에서","문서함에서"):
                    expect(picker.get_by_text(label,exact=True)).to_be_visible()
                btn(picker,"닫기").click()
                expect(draft).to_have_value("작성 중인 질문")
                draft.fill("")
                print("open picker preserved draft")
            btn(b,"온편집 열기").click()
            expect(btn(b,"저장")).to_be_enabled(timeout=22000)
            title(b,b.frame_locator('iframe[title="온편집"]'))
            b.keyboard.type("OwnerDraft",delay=40)
            if "--menu" in sys.argv:
                menu_probe(b,b.frame_locator('iframe[title="온편집"]'),"personal")
            btn(b,"파일 공유").click()
            share=b.get_by_role("dialog",name="파일 공유 시작")
            btn(share, "공유 시작" if "--menu" in sys.argv else "저장하고 공유 시작").click()
            if "--menu" not in sys.argv:
                modal=b.get_by_role("dialog",name="문서 저장")
                modal.get_by_label("파일명").fill("편집창공유")
                btn(modal,"저장 후 공유").click()
            expect(b.get_by_label("이름 또는 이메일")).to_be_visible(timeout=20000)
            expect(b.locator(".team-panel")).to_contain_text("편집창공유.hwpx")
            b.screenshot(path=OUT/"editor-share.png")
            print("private editor save then share passed")
            if site.team_link.panel.get("handoff"):
                import httpx
                start_count=0
                post=site.team_link.post
                async def lost_start(path,*args,**kwargs):
                    nonlocal start_count
                    response=await post(path,*args,**kwargs)
                    if path.endswith("/shared/start"):
                        start_count+=1
                        raise httpx.ReadTimeout("simulated lost start response")
                    return response
                site.team_link.post=lost_start
                personal=b.locator('iframe[title="온편집"]').element_handle().content_frame()
                b.route("**/link/open",lambda route: route.abort())
                with b.expect_response("**/panel/join") as failed_join:
                    btn(b,"공동편집").click()
                expect(b.locator(".workspace-feedback")).to_contain_text("개인 문서를 유지",timeout=30000)
                if "--ops" in sys.argv:
                    trace = failed_join.value.headers["x-galpi-trace"]
                    assert len(trace) == 24
                    for area in (".workspace-feedback", ".editor-alert"):
                        expect(b.locator(area)).to_contain_text("공동편집 작업번호 " + trace)
                assert not personal.is_detached()
                expect(b.locator(".shared-pane")).to_have_count(0)
                b.unroute("**/link/open")
                print("denied open kept personal frame")
                if "--handoff-dirty" in sys.argv:
                    b.keyboard.press("Escape")
                    current=b.frame_locator('iframe[title="온편집"]')
                    title(b,current)
                    b.keyboard.type("PrivateOnly",delay=40)
                    find(b,current,"PrivateOnly")
                    btn(b, "업무공간").click()
                    btn(b.get_by_role("dialog"), "공유 문서함").click()
                    b.locator(".team-open").filter(has_text="편집창공유").click()
                    expect(b.locator(".workspace-feedback")).to_contain_text("개인 문서를 유지")
                    assert not personal.is_detached() and start_count==1
                    expect(b.locator(".shared-pane")).to_have_count(0)
                    b.keyboard.press("Escape")
                    find(b,current,"PrivateOnly")
                    with b.expect_download() as dl:
                        btn(b,"업무공간").click()
                        btn(b,"원본 다운로드 · 편집창공유.hwpx v1").click()
                    with zipfile.ZipFile(dl.value.path()) as saved:
                        xml=saved.read("Contents/section0.xml")
                        assert b"OwnerDraft" in xml and b"PrivateOnly" not in xml
                    print("post-save input retained privately, saved bytes unchanged")
                    return
                if "--handoff-mobile" in sys.argv:
                    b.set_viewport_size({"width":390,"height":844})
                handoff_started=time.monotonic()
                if "--late-handoff" in sys.argv:
                    b.bring_to_front()
                    btn(b, "공동편집").click()
                    expect(b.locator(".shared-pane .editor-status")).to_contain_text("동기화됨", timeout=45000)
                    assert time.monotonic() - handoff_started >= 26
                    g=b.frame_locator('iframe[title="온편집 공동편집"]')
                else:
                    g=enter(b)
                expect(b.locator(".shared-pane .editor-status")).to_contain_text("읽던 위치",timeout=5000)
                expect(b.locator('iframe[title="온편집"]')).to_have_count(0)
                assert personal.is_detached()
                find(b,g,"OwnerDraft")
                b.screenshot(path=OUT/"handoff.png")
                print("same saved file handoff passed")
                print("join ms", b.evaluate("""performance.getEntriesByType('measure')
                    .filter(e=>e.name.startsWith('공동편집 · ')).map(e=>[e.name, Math.round(e.duration)])"""))
                if "--rejoin" in sys.argv:
                    for attempt in range(10):
                        btn(b,"문서 닫기").click()
                        expect(btn(b,"공동편집")).to_be_enabled()
                        started=time.monotonic()
                        g=enter(b)
                        print("rejoin",attempt+1,round(1000*(time.monotonic()-started)),
                              b.evaluate("""performance.getEntriesByType('measure')
                                .filter(e=>e.name.startsWith('공동편집 · ')).slice(-5).map(e=>Math.round(e.duration))"""))
                        find(b,g,"OwnerDraft")
                if "--menu" in sys.argv:
                    title(b,g)
                    b.keyboard.type("Shared",delay=45)
                    find(b,g,"Shared")
                    expect(btn(b,"버전 저장")).to_be_enabled()
                    menu_probe(b,g,"shared")
                    if "--open" in sys.argv:
                        b.set_viewport_size({"width":390,"height":844})
                        dialog=b.get_by_role("dialog",name="불러오기",exact=True)
                        def open_button():
                            b.frame_locator(".onedit-pane:not(.tucked) iframe").locator("#host-open-button").click(timeout=7000)
                            expect(dialog).to_be_visible()
                        def local(data,name="기기원본.hwpx"):
                            with b.expect_file_chooser() as selected:
                                dialog.get_by_text("이 기기에서",exact=True).click()
                            selected.value.set_files({"name":name,"mimeType":"application/octet-stream","buffer":data})
                        open_button()
                        b.screenshot(path=OUT/"open-mobile.png")
                        local(b"invalid")
                        expect(dialog.get_by_role("alert")).to_be_visible()
                        btn(dialog,"닫기").click()
                        expect(b.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨")
                        open_button()
                        local(FIXTURE.read_bytes())
                        expect(b.locator(".shared-pane")).to_have_count(0,timeout=26000)
                        expect(b.locator(".editor-status")).to_contain_text("v1 저장됨")
                        b.screenshot(path=OUT/"opened.png")
                        print("shared cancel, invalid local, checked open OK")
                        b.set_viewport_size({"width":1340,"height":860})
                        open_button()
                        dialog.get_by_text("문서함에서",exact=True).click()
                        picker=b.get_by_role("dialog",name="문서함에서 열기")
                        expect(picker.get_by_text("편집창공유.hwpx",exact=True).first).to_be_visible()
                        b.screenshot(path=OUT/"workspace-picker.png")
                        picker.get_by_text("편집창공유.hwpx",exact=True).first.click()
                        expect(b.locator(".editor-status")).to_contain_text("v2 저장됨",timeout=15000)
                        open_button()
                        local(FIXTURE.read_bytes())
                        expect(b.locator(".editor-status")).to_contain_text("v1 저장됨",timeout=15000)
                        print("workspace v2, identical local reopen v1 OK")
                        open_button()
                        local(plain_hwp,"기기문서.hwp")
                        expect(b.locator(".editor-status")).to_contain_text("HWPX",timeout=20000)
                        b.screenshot(path=OUT/"binary-hwp.png")
                        print("HWP opened for HWPX conversion")
                        if "--switch-account" in sys.argv:
                            b.locator("button.identity").click()
                            btn(b,"로그아웃").click()
                            expect(b.get_by_role("link",name="로그인",exact=True)).to_be_visible()
                            user("c",b)
                            btn(b,"온편집 열기").click()
                            expect(btn(b,"저장")).to_be_enabled(timeout=22000)
                            open_button()
                            dialog.get_by_text("문서함에서",exact=True).click()
                            expect(picker.get_by_text("열 수 있는 한글 문서가 없습니다.")).to_be_visible()
                            expect(picker.locator(".doc-line")).to_have_count(0)
                            b.screenshot(path=OUT/"switched-library.png")
                            btn(picker,"닫기").click()
                            open_button()
                            local(FIXTURE.read_bytes(),"새계정.hwpx")
                            expect(b.locator(".editor-status")).to_contain_text("v1 저장됨",timeout=25000)
                            open_button()
                            dialog.get_by_text("문서함에서",exact=True).click()
                            expect(picker.get_by_text("새계정.hwpx",exact=True)).to_be_visible()
                            expect(picker.locator(".doc-line")).to_have_count(1)
                            print("PASS account switch in the same tab, separate workspace, local open")

                    return
                if "--handoff-mobile" in sys.argv:
                    b.set_viewport_size({"width":1340,"height":860})
                title(b,g)
                b.keyboard.press("Home")
                b.keyboard.down("Shift")
                for _ in range(4):
                    b.keyboard.press("ArrowRight")
                b.keyboard.up("Shift")
                btn(b,"업무공간").click()
                btn(b,"온편집에서 열기 · 편집창공유.hwpx v1").click()
                expect(b.locator(".shared-pane")).to_have_count(0,timeout=24000)
                expect(b.get_by_text("읽던 위치를 이어받았습니다.",exact=False)).to_be_visible()
                expect(btn(b,"AI로 수정")).to_be_visible()
                b.screenshot(path=OUT/"return.png")
                print("returned to personal checked open")
                btn(b,"파일 공유").click()
                g=enter(b)
                expect(b.locator(".shared-pane .editor-status")).to_contain_text("읽던 위치")
                find(b,g,"OwnerDraft")
                print("checked open back to same live room")
                title(b,g)
                b.keyboard.press("End")
                b.keyboard.type("Later",delay=45)
                find(b,g,"Later")
                expect(btn(b,"버전 저장")).to_be_enabled()
                btn(b,"업무공간").click()
                btn(b,"온편집에서 열기 · 편집창공유.hwpx v1").click()
                expect(b.locator(".shared-pane")).to_have_count(0,timeout=24000)
                expect(b.get_by_text("공동 작업 위치는 옮기지 않았습니다.",exact=False)).to_be_visible()
                btn(b,"파일 공유").click()
                g=enter(b)
                expect(b.locator(".shared-pane .editor-status")).to_contain_text("위치는 옮기지")
                find(b,g,"Later")
                print("advanced room retained edits, skipped position")
                b.locator("button.identity").click()
                btn(b,"로그아웃").click()
                expect(b.locator(".shared-pane")).to_have_count(0)
                expect(b.locator('iframe[title^="온편집"]')).to_have_count(0)
                assert start_count==1
                print("logout removed editor frames, lost start reconciled once")
        except Exception:
            for page in [a,b]:
                print(page.locator("body").inner_text()[-430:])
            raise
        return
    if "--spaces" in sys.argv:
        p = user("a")
        dialog = p.get_by_role("dialog")
        dialog.locator(".workspace-folder").filter(has_text="모든 파일").click()
        for name in ("A 기획", "B 예산", "C 총무"):
            btn(dialog, "새 업무공간").click()
            dialog.get_by_label("업무공간 이름", exact=True).fill(name)
            btn(dialog, "만들기").click()
            expect(dialog.get_by_role("heading", name=name)).to_be_visible()
        rows = dialog.locator(".space-row")
        rows.last.drag_to(rows.first, target_position={"x": 34, "y": 6})
        expect(rows.first).to_contain_text("C 총무")
        p.reload()
        btn(p, "업무공간").click()
        expect(rows.first).to_contain_text("C 총무")
        btn(dialog, "A 기획 옵션").click()
        btn(dialog, "이름 변경").click()
        dialog.get_by_label("업무공간 이름", exact=True).fill("기획보고서")
        btn(dialog, "저장").click()
        expect(rows.nth(1)).to_contain_text("기획보고서")
        dialog.get_by_label("업무공간 파일 첨부", exact=True).set_input_files(
            {"name":"보고자료.txt","mimeType":"text/plain","buffer":b"example report"})
        file = dialog.locator(".file-entry").first
        expect(file).to_contain_text("AI 사용 허용")
        file.locator("summary.icon-btn").click()
        expect(file.locator(".account-index")).to_be_hidden()
        p.screenshot(path=OUT / "file-options.png")
        file_action(file, "버전 관리").click()
        expect(btn(file, "확정본 지정")).to_be_visible()
        btn(file, "파일 정보").click()
        expect(file.locator(".account-index")).to_contain_text("개 구간")
        file.locator("summary.icon-btn").click()
        file.locator(".file-line").drag_to(rows.first.locator(".workspace-folder"))
        expect(dialog.locator(".file-entry")).to_have_count(0)
        btn(dialog, "기획보고서 옵션").click()
        btn(dialog, "이름 변경").click(trial=True)
        p.screenshot(path=OUT / "space-options.png")
        btn(dialog, "삭제").click()
        expect(rows).to_have_count(2)
        p.set_viewport_size({"width":390,"height":844})
        btn(dialog, "B 예산 옵션").click()
        btn(dialog, "위로 이동").click()
        expect(rows.first).to_contain_text("B 예산")
        rows.last.locator(".workspace-folder").click()
        file.locator("summary.icon-btn").click()
        btn(file,"이동").click()
        p.screenshot(path=OUT / "file-mobile.png")
        file.get_by_label("보고자료.txt 업무공간 이동").select_option("")
        expect(dialog.locator(".file-entry")).to_have_count(0)
        print("PASS workspace order, reload, rename, file actions, drag, delete and mobile move")
        return
    if "--personal" in sys.argv:
        from galpi_documents_browser import personal

        page = user("a")
        try:
            personal(page, OUT)
            if "--ops" in sys.argv:
                assert TEST_PG
                def read(path):
                    return page.evaluate("async path=> (await fetch(path)).json()",path)
                assert page.evaluate("async ()=> (await fetch('/work/ops')).status")==403
                uid=read("/work/session")["workspace"]
                os.environ["GALPI_OPS_ADMINS"]=uid
                page.wait_for_timeout(36100)
                assert page.goto(host+"/work/ops").status==200
                expect(page.get_by_role("heading",name="운영 요약")).to_be_visible()
                page.get_by_role("link",name="작업 조회",exact=True).click()
                expect(page.locator("article tbody").get_by_text("browser.editor.resume").first).to_be_visible()
                page.screenshot(path=OUT/"ops.png")
                data=read("/work/ops/data")
                assert any(row[2]=="browser.editor.sdk" for row in data["latest"])
                print("PASS personal diagnostics")
                trace=next(row[1] for row in data["latest"] if row[2]=="browser.editor.resume")
                page.locator('input[name="trace"]').fill(trace)
                btn(page,"조회").click()
                expect(page.get_by_text("작업 흐름",exact=False)).to_be_visible()
                rows=read("/work/ops/data?trace="+trace)["rows"]
                assert any(row[2]=="onedit.renew.POST" for row in rows)
                assert "Galpi First Document" not in json.dumps(data)
                print("PASS ops role, timeline, editor renew, no document text")
            return
        except Exception:
            page.screenshot(path=OUT / "personal-error.png")
            print(page.locator("body").inner_text()[-440:])
            raise
    if "--link-renewal" in sys.argv:
        a, b = user("a"), user("b")
        seed_team(a)

        def members(page):
            page.locator(".team-open").filter(has_text="행정혁신팀").click()
            page.get_by_role("button", name="구성원", exact=False).click()
            page.locator(".invite-link summary").click()
            return page.locator(".invite-link")

        invitation = members(a)
        invitation.get_by_label("링크 참여 권한").select_option("view")
        btn(invitation, "회원 1회 초대 링크 만들기").click()
        url = invitation.get_by_label("초대 링크", exact=True)
        original = url.input_value()
        deadline = invitation.locator(".team-bar small").filter(has_text="만료")
        expect(deadline).to_be_visible()
        initial = deadline.inner_text()
        tab = a.context.new_page()
        watch(tab)
        tab.goto(host + "/")
        btn(tab, "업무공간").click()
        btn(tab.get_by_role("dialog"), "공유 문서함").click()
        again = members(tab)
        expect(again.locator(".team-bar small").filter(has_text="만료")).to_have_text(initial)
        expect(again).to_contain_text("열람자 초대 링크")
        again.screenshot(path=OUT / "expiry.png")
        expect(again.get_by_label("초대 링크", exact=True)).to_have_count(0)
        btn(again, "재발급").click()
        refreshed = again.get_by_label("초대 링크", exact=True).input_value()
        assert original != refreshed
        expect(url).to_have_count(0)
        b.goto(original)
        expect(b.get_by_text("유효하지 않거나 이미 사용한 초대 링크입니다.")).to_be_visible()
        btn(b, "목록으로").click()
        b.goto(refreshed)
        expect(b.get_by_text("이 업무공간에 열람자로 참여합니다.")).to_be_visible()
        btn(b, "초대 수락").click()
        expect(b.locator(".team-panel")).to_contain_text("행정혁신팀")
        print("PASS one-time invitation expiry across tabs, reissue and rejection of old link")
        return

    if "--saved-live" in sys.argv:
        from galpi_panel_browser import enter, title, find

        a = user("a")
        expect_https = bool({"--https-only", "--stalled-ws"}.intersection(sys.argv))
        native_transport = LIVE_KITS[KIT_VERSION].get("liveHttps") == "batch-v1"
        handshakes = []

        def inspect_transport(response):
            if response.status == 201 and response.request.headers.get("x-galpi-live") == "enter":
                # Only collect the negotiation bits. Never record the channel or ticket.
                handshakes.append((response.request.headers.get("x-galpi-batch"),
                                   response.headers.get("x-galpi-batch")))

        a.on("response", inspect_transport)
        seed_team(a)
        a.locator(".team-open").filter(has_text="행정혁신팀").click()
        a.get_by_label("팀 파일 선택").set_input_files(str(kit / "공동작성.hwpx"))
        a.get_by_text("공동작성.hwpx", exact=True).click()
        a.get_by_label("검토 의견", exact=True).fill("수정 전 확인할 의견입니다.")
        btn(a, "등록").click()
        expect(a.get_by_text("수정 전 확인할 의견입니다.",exact=True)).to_be_visible()
        frame = enter(a)
        expect(frame.locator("#save")).to_be_hidden()
        frame.locator("#co-people").click()
        expect(frame.locator("#co-directory")).to_be_visible()
        expect(frame.locator("#co-sync-number")).to_be_hidden()
        a.keyboard.press("Escape")
        btn(a, "공유 문서 의견").click()
        review = a.get_by_role("dialog", name="공유 문서 의견")
        expect(review).to_contain_text("수정 전 확인할 의견입니다.")
        a.screenshot(path=OUT / "review.png")
        a.keyboard.press("Escape")
        expect(review).to_have_count(0)
        title(a, frame)
        a.keyboard.type("Together42", delay=35)
        find(a, frame, "Together42")
        btn(a, "버전 저장").click()
        expect(a.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨", timeout=18000)
        expect(a.locator(".shared-pane .action-toast")).to_have_text("v2가 저장되었습니다.")
        a.screenshot(path=OUT / "saved-live.png")
        assert len(site.team_link.channels) == int(expect_https)
        btn(a, "문서 닫기").click()
        deadline = time.monotonic() + 5
        while site.team_link.channels and time.monotonic() < deadline:
            a.wait_for_timeout(50)
        assert not site.team_link.channels, "closed editor retained an HTTPS channel"
        frame = enter(a)
        find(a, frame, "Together42")
        if native_transport:
            assert frame.locator("body").evaluate(
                "() => Function.prototype.toString.call(window.WebSocket).includes('[native code]')")
        handshake = ("1", "1") if native_transport else (None, None)
        assert handshakes == ([handshake, handshake] if expect_https else []), handshakes
        a.screenshot(path=OUT / "reopened.png")
        if "--ops" in sys.argv:
            from galpi.ops_log import FLUSH_SECONDS

            transport = "https" if expect_https else "ws"
            expected = ("live.redeem", f"live.{transport}.ready", "browser.live.startup")
            # Join and readiness can straddle a five-second write batch.
            started = time.monotonic()
            while True:
                report = site.ops.report()
                records = report["latest"]
                joins = [r[1] for r in records if r[2] == "teams.join.POST" and r[3] == 200]
                by_join = [[r[2] for r in records if r[1] == key and r[3] == 200] for key in joins]
                if len(joins) == 2 and all(set(expected).issubset(events) for events in by_join):
                    break
                if time.monotonic() - started > 2 * FLUSH_SECONDS + 1:
                    raise AssertionError(("incomplete entry traces", by_join, report["dropped"], report["failures"]))
                a.wait_for_timeout(300)
            assert len(set(joins)) == len(joins) == 2
            for events in by_join:
                for event in expected:
                    assert events.count(event) == 1, (event, events)
            print("PASS both entry traces, one redemption and transport each", transport,
                  "report wait in seconds", round(time.monotonic() - started, 2))
        print("PASS shared inbox v1, synchronized edit, v2 save and re-entry")
        return
    a, b, c = user("a"), user("b"), user("c")
    seed_team(a)
    a.locator(".team-open").filter(has_text="행정혁신팀").click()
    a.get_by_role("button", name="구성원", exact=False).click()
    expect(a.get_by_text("이 공간의 모든 문서와 이전 버전", exact=False)).to_be_visible()
    expect(a.get_by_label("초대 권한")).to_have_value("edit")
    for email, role in [("b", "edit"), ("c", "view")]:
        a.get_by_label("이름 또는 이메일").fill(email + "@example.org")
        a.get_by_label("초대 권한").select_option(role)
        btn(a, "공간에 초대").click()
        expect(a.get_by_text(email + "@example.org", exact=True)).to_be_visible()
    a.get_by_role("button", name="구성원", exact=False).click()
    btn(a, "‹ 공유 문서함").click()
    expect(a.locator(".team-open")).to_be_visible()
    for width in (1340, 390):
        a.set_viewport_size({"width": width, "height": 844})
        assert a.locator(".panel.library").evaluate("e=>e.scrollWidth<=e.clientWidth")
        a.screenshot(path=OUT / f"team-space-{width}.png")
    a.set_viewport_size({"width": 1340, "height": 860})
    a.locator(".team-open").click()
    if "--accounts" in sys.argv:
        a.context.grant_permissions(["clipboard-read","clipboard-write"],origin=host)
        a.bring_to_front()
        a.get_by_role("button", name="구성원", exact=False).click()
        a.locator(".invite-link summary").click()
        btn(a,"회원 1회 초대 링크 만들기").click()
        expect(a.get_by_label("초대 링크",exact=True)).to_be_visible()
        tab=a.context.new_page()
        watch(tab)
        tab.goto(host+"/")
        btn(tab,"업무공간").click()
        btn(tab.get_by_role("dialog"),"공유 문서함").click()
        tab.locator(".team-open").first.click()
        tab.get_by_role("button", name="구성원", exact=False).click()
        tab.locator(".invite-link summary").click()
        btn(tab,"링크 해제").click()
        expect(a.get_by_label("초대 링크",exact=True)).to_have_count(0)
        expect(btn(a,"링크 해제")).to_have_count(0)
        print("PASS cross-tab revocation")
        tab.close()
        a.bring_to_front()
        a.get_by_role("button", name="구성원", exact=False).click()
        a.get_by_label("팀 파일 선택").set_input_files(dict(name="비교.txt",mimeType="text/plain",buffer=b"shared-notes"))
        a.get_by_text("비교.txt",exact=True).click()
        field=lambda p:p.get_by_label("검토 의견",exact=True)
        field(a).fill("OwnerOnly39")
        a.locator(".team-history summary").click()
        btn(a,"v1 링크 복사").click()
        link=a.evaluate("navigator.clipboard.readText()")
        assert link.startswith(host+"/#team=")
        path="/work/luna/api/teams/%s/docs/%s/%s"%tuple(link.split("#team=")[1].split("."))
        def access(p):
            return p.evaluate("""async path=>{
                const {workspace}=await (await fetch('/work/session')).json();
                return Promise.all(['text','download'].map(async key=>
                    (await fetch(path+'/'+key,{headers:{'X-Galpi-Workspace':workspace}})).status));
            }""",path)
        assert access(a)==[200,200]
        other=user("d")
        other.goto(link)
        assert all(code in (403,404) for code in access(other))
        print("PASS nonmember denied both original text and download")
        b.get_by_label("공유 문서함 새로고침").click()
        btn(b,"수락").click()
        b.get_by_text("비교.txt",exact=True).click()
        expect(field(b)).to_have_value("")
        field(b).fill("PeerOnly39")
        for p,token in ((a,"OwnerOnly39"),(b,"PeerOnly39")):
            p.bring_to_front()
            btn(p,"‹ 공유 문서함").click()
            row=p.locator(".team-open").first
            expect(row).to_be_focused()
            row.click()
            p.get_by_text("비교.txt",exact=True).click()
            expect(field(p)).to_have_value(token)
        btn(b,"등록").click()
        expect(b.get_by_text("PeerOnly39",exact=True)).to_be_visible()
        btn(a,"공유 문서함 새로고침").click()
        expect(a.get_by_text("PeerOnly39",exact=True)).to_be_visible()
        expect(field(a)).to_have_value("OwnerOnly39")
        print("PASS separate drafts on v1, published note shared, list focus restored")
        field(b).fill("Unsubmitted39")
        original=b.context.cookies()
        for cookies in (a.context.cookies(),original):
            b.context.clear_cookies()
            b.context.add_cookies(cookies)
            b.goto(host+"/",wait_until="domcontentloaded")
            btn(b,"업무공간").click()
            btn(b.get_by_role("dialog"),"공유 문서함").click()
            b.locator(".team-open").first.click()
            b.get_by_text("비교.txt",exact=True).click()
            expect(field(b)).to_have_value("")
            expect(b.get_by_text("PeerOnly39",exact=True)).to_be_visible()
        print("PASS same tab account switch")
        search_tab=b.context.new_page()
        search_tab.goto(host+"/",wait_until="domcontentloaded")
        btn(search_tab,"업무공간").click()
        btn(search_tab.get_by_role("dialog"),"공유 문서함").click()
        btn(search_tab,"바로가기 추가").click()
        shortcut=search_tab.locator(".workspace-folder").filter(has_text="행정혁신팀")
        expect(shortcut).to_be_visible()
        search_tab.locator(".workspace-folder").filter(has_text="모든 파일").click()
        if btn(search_tab,"공유 파일 검색").is_visible():btn(search_tab,"공유 파일 검색").click()
        search_tab.get_by_role("searchbox",name="파일명 또는 본문 검색").fill("비교")
        found=search_tab.get_by_label("공유 문서 검색 결과").locator(".doc-line")
        expect(found.first).to_be_visible()
        b.bring_to_front()
        if "--remaining" in sys.argv:
            assert c.evaluate("""async () => {
            const {workspace}=await (await fetch('/work/session')).json();
            return (await fetch('/work/luna/api/teams',{method:'POST',
            headers:{'Content-Type':'application/json','X-Galpi-Workspace':workspace},
            body:JSON.stringify({title:'남은공간'})})).ok;
            }""")
            btn(c,"공유 문서함 새로고침").click()
            c.locator(".team-open").filter(has_text="남은공간").click()
            c.get_by_role("button", name="구성원", exact=False).click()
            c.get_by_label("이름 또는 이메일").fill("b@example.org")
            btn(c,"공간에 초대").click()
            expect(c.get_by_text("b@example.org",exact=True)).to_be_visible()
            btn(b,"‹ 공유 문서함").click()
            btn(b,"공유 문서함 새로고침").click()
            btn(b,"수락").click()
            btn(b,"‹ 공유 문서함").click()
            b.locator(".team-open").filter(has_text="행정혁신팀").click()
            b.get_by_text("비교.txt",exact=True).click()
            expect(field(b)).to_be_visible()
        a.get_by_role("button",name="구성원",exact=False).click()
        btn(a.locator(".team-member").filter(has_text="이강민"),"내보내기").click()
        expect(b.locator(".team-title")).to_have_count(0,timeout=14000)
        assert all(code in (403,404) for code in access(b))
        expect(btn(b,"공유받음")).to_have_attribute("aria-pressed","true")
        expect(b.locator(".team-open").filter(has_text="남은공간") if "--remaining" in sys.argv else btn(b,"공유받음")).to_be_focused()
        print("PASS revocation removes preview and blocks both reads, focus restored")
        search_tab.bring_to_front()
        expect(search_tab.get_by_label("공유 문서 검색 결과")).to_contain_text("문서 0개")
        expect(found).to_have_count(0)
        expect(shortcut).to_have_count(0)
        print("PASS revoked shortcut and search removed on return")
        return
    if "--joint" in sys.argv:
        from galpi_documents_browser import joint

        try:
            return joint(a, b, c, OUT)
        except Exception:
            a.screenshot(path=OUT / "joint-error.png")
            print(a.locator("body").inner_text()[-440:])
            raise
    if "--memo-live" in sys.argv or "--memo-personal" in sys.argv:
        from galpi_panel_browser import enter
        from galpi.document_memos import project
        original = KIT.parent / "input/memo-source.hwpx"
        assert hashlib.sha256(original.read_bytes()).hexdigest()=="6b19b590ba6fe06ae489d06d74de76be5fcdc8cadbff0e1b169c0eecd5d89211"
        shared = "--memo-live" in sys.argv
        stage="shared" if shared else "personal"
        batch="--memo-batch" in sys.argv
        if batch:
            stage+="-batch"
        stale=shared and "--stale-memo" in sys.argv
        if stale:
            stage+="-stale"
        nested="--nested" in sys.argv
        if nested:
            stage+="-nested"
            original=KIT.parent / "input/native-nested3.hwpx"
            assert hashlib.sha256(original.read_bytes()).hexdigest()=="d4836412261b192faec7932914c2609f5e8da514730d9f3315a5e47e3364e187"
        def source_memos(dest):
            data=dest.read_bytes()
            with zipfile.ZipFile(dest) as z:
                assert not z.testzip()
            return [(m["text"],m["target"]["text"]) for m in project("doc",dict(id="qa",number=1,hash=hashlib.sha256(data).hexdigest()),data)["items"]]
        def pick(p,quote):
            btn(p,"메모로 수정").click(timeout=12000)
            card=p.locator(".memo-choice").filter(has_text="NOTEFIRST")
            expect(card).to_contain_text(quote)
            card.click()
            expect(p.locator(".doc-selection p")).to_contain_text(quote,timeout=8000)
            expect(p.locator(".doc-selection")).to_contain_text("NOTEFIRST")
        try:
            a.bring_to_front()
            if shared:
                a.get_by_label("팀 파일 선택").set_input_files(original)
                expect(btn(a,"공동편집")).to_be_visible()
                b.reload()
                btn(b,"공유 초대 1건 보기").click()
                btn(b,"수락").click()
                expect(btn(b,"공동편집")).to_be_visible()
                if batch and "--from-review" in sys.argv:
                    a.get_by_text(original.name, exact=True).click()
                    a.locator(".team-memos summary").click()
                    btn(a,"공동편집에서 메모 검토").click()
                    expect(a.locator(".memo-choice")).to_have_count(2,timeout=24000)
                    a.keyboard.press("Escape")
                    expect(a.locator(".memo-choice")).to_have_count(0)
                    frame=a.frame_locator('iframe[title="온편집 공동편집"]')
                else:
                    frame=enter(a)
                peer=enter(b)
                a.bring_to_front()
            else:
                a.locator(".workspace-folder").filter(has_text="모든 파일").click()
                a.get_by_label("업무공간 파일 첨부",exact=True).set_input_files(original)
                btn(a,original.name).click()
                frame=a.frame_locator('iframe[title="온편집"]')
            expect(frame.locator("#review-memos")).to_be_visible(timeout=16000)
            frame.locator("#review-memos").click()
            item=frame.locator("dialog[open] section").filter(has_text="NOTEFIRST")
            btn(item,"수정·삭제").click()
            note="NOTEFIRST 교육일을 4월 9일로 정정. 날짜만 표시" if batch else "NOTEFIRST revised"
            item.locator("textarea").fill(note)
            btn(item,"수정 적용").click()
            expect(item).not_to_be_visible()
            if shared:
                expect(a.locator(".shared-pane .editor-status")).to_contain_text("동기화됨")
            if batch:
                frame.locator("#review-memos").click()
                second=frame.locator("dialog[open] section").filter(has_text="NOTESECOND")
                note2="NOTESECOND 교육 정원 48명으로 수정. 숫자와 단위만 표시"
                btn(second,"수정·삭제").click()
                second.locator("textarea").fill(note2)
                btn(second,"수정 적용").click()
                expect(second).not_to_be_visible()
                if shared:
                    expect(a.locator(".shared-pane .editor-status")).to_contain_text("동기화됨")
                btn(a,"메모로 수정").click()
                btn(a,"여러 메모 검토").click()
                btn(a,"이 페이지 전체 선택").click()
                btn(a,"선택한 메모 2개 검토").click()
                expect(a.locator(".doc-selection")).to_contain_text("검토 메모 2개")
                for model in site.recorders:
                    model.replies=["1. 4월 9일\n2. 48명"]
                a.get_by_label("메시지",exact=True).press("Enter")
                results=a.locator(".memo-result")
                expect(results).to_have_count(2,timeout=95000)
                print("AI",results.all_inner_texts())
                a.screenshot(path=OUT/(stage+"-plan.png"))
                for idx,value in enumerate(("4월 9일","48명")):
                    expect(results.nth(idx)).to_contain_text(value)
                    if not idx:
                        btn(results.last,"제외").click()
                        expect(btn(results.last,"수정안 확인")).not_to_be_visible()
                        btn(results.last,"제외 취소").click()
                    btn(results.nth(idx),"수정안 확인").click()
                    approval=btn(a,"적용" if shared else "문서에 반영")
                    expect(approval).to_be_visible(timeout=10000)
                    assert value in a.get_by_role("dialog").inner_text()
                    a.screenshot(path=OUT/(stage+f"-approval-{idx}.png"))
                    approval.click()
                    expect(results.nth(idx)).to_contain_text("반영됨",timeout=15000)
                    if shared:
                        b.bring_to_front()
                        peer.locator("#review-memos").click()
                        expect(peer.locator("dialog[open]")).to_contain_text(value)
                        if not idx:
                            expect(peer.locator("dialog[open]")).to_contain_text("ABCD EFGH")
                        b.keyboard.press("Escape")
                        a.bring_to_front()
                btn(a,"검토 끝내기").click()
            elif not nested:
                if "--memo-narrow" in sys.argv:
                    stage+="-narrow"
                    a.set_viewport_size({"width":390,"height":844})
                    a.screenshot(path=OUT/(stage+"-toolbar.png"))
                pick(a,"KEEPWORD")
                print(stage,"memo selected")
                for model in site.recorders:
                    model.replies=["NEXTWORD"]
                a.get_by_label("메시지",exact=True).press("Enter")
                approval=btn(a,"적용" if shared else "문서에 반영")
                expect(approval).to_be_visible(timeout=14000)
                assert "NEXTWORD" in a.get_by_role("dialog").inner_text()
                recorded=json.dumps([r.inputs for r in site.recorders],ensure_ascii=False)
                assert "NOTEFIRST revised" in recorded and "NOTESECOND" not in recorded
                a.screenshot(path=OUT/(stage+"-preview.png"))
                if stale:
                    b.bring_to_front()
                    peer.locator("#review-memos").click()
                    other=peer.locator("dialog[open] section").filter(has_text="NOTESECOND")
                    btn(other,"수정·삭제").click()
                    other.locator("textarea").fill("NOTESECOND by peer")
                    btn(other,"수정 적용").click()
                    a.bring_to_front()
                    expect(approval).to_be_disabled(timeout=12000)
                    expect(a.get_by_role("dialog")).to_contain_text("다시 선택")
                    a.screenshot(path=OUT/(stage+"-blocked.png"))
                    btn(a.get_by_role("dialog"),"취소").click()
                    frame.locator("#review-memos").click()
                    dialog=frame.locator("dialog[open]")
                    expect(dialog).to_contain_text("NOTESECOND by peer")
                    expect(dialog).to_contain_text("KEEPWORD")
                    expect(dialog).not_to_contain_text("NEXTWORD")
                    print("stale proposal blocked, cancellation preserved quote and peer memo")
                    return
                approval.click()
                if shared:
                    expect(a.locator(".shared-pane .editor-status")).to_contain_text("공동 문서에 반영됨",timeout=15000)
                    b.bring_to_front()
                    peer.locator("#review-memos").click()
                    expect(peer.locator("dialog[open]")).to_contain_text("NEXTWORD")
                    b.keyboard.press("Escape")
                    a.bring_to_front()
                else:
                    expect(a.locator("article").last).to_contain_text("문서에 반영했습니다")
            if shared:
                btn(a,"버전 저장").click()
                expect(a.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨",timeout=15000)
                btn(b,"문서 닫기").click()
                btn(a,"문서 닫기").click()
                with a.expect_download() as dl:
                    btn(a,original.name+" 저장본 다운로드").click()
            else:
                btn(a,"저장").click()
                expect(a.locator(".editor-status")).to_contain_text("v2 저장됨",timeout=15000)
                btn(a,"문서 닫기").click()
                if "--memo-narrow" in sys.argv:
                    btn(a,"대화 목록").click()
                btn(a,"업무공간").click()
                btn(a,original.name).click()
                expect(a.locator(".editor-status")).to_contain_text("v2 저장됨",timeout=15000)
                with a.expect_download() as dl:
                    btn(a,"한글 파일 받기").click()
            dest=OUT/(stage+"-v2.hwpx")
            dl.value.save_as(dest)
            if shared:
                frame=enter(a)
            if nested:
                assert source_memos(dest)==[("NOTEFIRST revised","KEEPWORD")]
                frame.locator("#review-memos").click()
                expect(frame.locator("dialog[open]")).to_contain_text("NOTEFIRST revised")
                a.screenshot(path=OUT/(stage+"-reopened.png"))
                print(stage,"nested memo, v2, preserved quote and reopen passed")
                return
            if batch:
                print(source_memos(dest))
                assert source_memos(dest)==[(note,"4월 9일"),(note2,"48명")]
                pick(a,"4월 9일")
                a.screenshot(path=OUT/(stage+"-reopened.png"))
                print(stage,"two approvals, v2, preserved notes and reopen passed")
                return
            assert source_memos(dest)==[("NOTEFIRST revised","NEXTWORD"),("NOTESECOND","ABCD EFGH")]
            pick(a,"NEXTWORD")
            a.screenshot(path=OUT/(stage+"-reopened.png"))
            print(stage,"memo selection, approval, v2, preserved memo and reopen passed")
        except Exception:
            print(a.locator("body").inner_text()[-550:])
            a.screenshot(path=OUT/(stage+"-error.png"))
            raise
        return
    if "--review-flow" in sys.argv:
        a.bring_to_front()
        def upload_revision(i):
            a.get_by_label("팀 파일 선택" if i==1 else "새 버전 파일",exact=True).set_input_files(
                dict(name="검토.txt",mimeType="text/plain",buffer=f"검토 {i}".encode()))
            if i==1:
                a.get_by_text("검토.txt",exact=True).click()
            expect(a.locator(".team-history summary")).to_have_text(f"버전 기록 {i}개",timeout=12000)
        for i in range(1,11):
            upload_revision(i)
            if i not in (2,10):
                continue
            expect(a.locator(".team-version").first).not_to_be_visible()
            field=a.get_by_label("검토 의견",exact=True)
            expect(field).to_be_visible()
            versions=a.get_by_label("의견 대상 버전",exact=True)
            versions.select_option(label="v1")
            expect(a.get_by_text("v1에 의견 남기기",exact=False)).to_be_visible()
            field.fill(f"확인 요청 {i}")
            btn(a,"등록").click()
            expect(a.get_by_text(f"확인 요청 {i}",exact=True)).to_be_visible()
            a.get_by_text("검토.txt",exact=True).click()
            btn(a,"미해결 의견 1개" if i==2 else "미해결 의견 2개").click()
            expect(a.locator(".team-comment:focus")).to_have_count(1)
            a.screenshot(path=OUT/f"notes-{i}.png")
            print("review before history",i)
        a.locator(".team-history summary").click()
        btn(a,"v1 새 버전으로 복원").click()
        restore=a.get_by_role("dialog",name="v1 복원",exact=True)
        expect(btn(restore,"취소")).to_be_focused()
        a.keyboard.press("Escape")
        expect(restore).to_have_count(0)
        btn(a,"v1 확정본 지정").click()
        btn(a.get_by_role("dialog",name="v1 확정본 지정",exact=True),"v1 확정본 지정").click()
        with a.expect_download() as before:
            btn(a,"확정본 v1 받기").click()
        with a.expect_download() as after:
            btn(a,"검토.txt 저장본 다운로드").click()
        assert before.value.path().read_text()=="검토 1"
        assert after.value.path().read_text()=="검토 10"
        print("PASS v1 and v10 separate download contents")
        if "--search-counts" in sys.argv:
            a.locator(".workspace-folder").filter(has_text="모든 파일").click()
            if btn(a,"공유 파일 검색").is_visible():btn(a,"공유 파일 검색").click()
            a.get_by_role("searchbox",name="파일명 또는 본문 검색").fill("검토")
            check=a.get_by_label("최신본 기준 검색")
            check.uncheck()
            hits=a.get_by_label("공유 문서 검색 결과")
            expect(hits).to_contain_text("문서 1개 · 버전 2개")
            expect(hits.locator(".doc-line")).to_have_count(2)
            check.check()
            expect(hits).to_contain_text("문서 1개 · 버전 1개")
            expect(hits.locator(".doc-line")).to_have_count(1)
            print("PASS shared counts")
            hits.locator(".doc-line").first.press("Enter")
            back=btn(a,"‹ 검색 결과로")
            expect(back).to_be_focused()
            expect(a.locator(".team-title")).to_contain_text("검토.txt")
            back.press("Enter")
            expect(hits.locator(".doc-line").first).to_be_focused()
            search=a.get_by_role("searchbox",name="파일명 또는 본문 검색")
            search.press("Escape")
            expect(search).to_be_focused()
            expect(search).to_have_value("")
            print("PASS shared search round trip")
            return
        btn(a,"v10 확정본 지정").click()
        btn(a.get_by_role("dialog",name="v10 확정본 지정",exact=True),"v10 확정본 지정").click()
        expect(btn(a,"v10 확정 해제")).to_be_visible()
        btn(a,"v1 새 버전으로 복원").click()
        btn(restore,"v1 복원").click()
        expect(a.locator(".team-history summary")).to_have_text("버전 기록 11개")
        print("confirm and restore passed")
        from tests.galpi.test_review import doc as memo_doc, memo, run as fragment
        def memo_upload(i):
            a.get_by_label("팀 파일 선택" if i==1 else "새 버전 파일",exact=True).set_input_files(
                dict(name="의견.hwpx",mimeType="application/octet-stream",
                     buffer=memo_doc(fragment(f"계획 {i}")+memo(fragment("일정 확인"))+
                                     fragment("4월 6일")+'<run><ctrl><fieldEnd beginIDRef="77"/></ctrl></run>')))
            if i==1:
                a.get_by_text("의견.hwpx",exact=True).click()
            expect(a.locator(".team-history summary")).to_have_text(f"버전 기록 {i}개",timeout=12000)
        memo_upload(1)
        section=a.locator(".team-memos")
        section.locator("summary").click()
        expect(section.get_by_text("일정 확인",exact=True)).to_be_visible()
        expect(section.locator("blockquote")).to_have_text("4월 6일")
        section.get_by_label("메모 1 답글").fill("일정은 유지합니다")
        btn(section,"답글 등록").click()
        expect(section.locator(".memo-event")).to_contain_text("일정은 유지합니다")
        btn(section,"해결").click()
        expect(btn(section,"다시 열기")).to_be_visible()
        memo_upload(2)
        versions=section.get_by_label("메모를 볼 저장본")
        expect(section.locator("summary")).to_contain_text("v2 미해결 1개")
        expect(section.locator(".memo-event")).to_have_count(0)
        versions.select_option(label="v1")
        expect(section.locator(".memo-event")).to_have_count(2)
        btn(section,"다시 열기").click()
        expect(section.locator("summary")).to_contain_text("v1 미해결 1개")
        section.scroll_into_view_if_needed()
        a.screenshot(path=OUT / "memo-review.png")
        print("memo reply, resolve, separate v2, reopen v1 passed")
        return
    a.get_by_label("팀 파일 선택").set_input_files(str(kit / "공동작성.hwpx"))
    expect(a.get_by_text("공동작성.hwpx", exact=True)).to_be_visible()
    a.get_by_text("공동작성.hwpx", exact=True).click()
    a.locator(".team-history summary").click()
    expect(btn(a, "v1 본문 보기")).to_be_visible()
    expect(btn(a, "새 버전 올리기")).to_be_visible()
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
    if "--manage-live" in sys.argv:
        from galpi_panel_browser import enter,title,find
        a.locator(".team-title").click()
        expect(btn(a,"새 버전 올리기")).to_be_visible()
        frame=enter(b)
        title(b,frame)
        if "--leave-pending" in sys.argv:
            frame.locator("body").evaluate("""()=>{
              const send=WebSocket.prototype.send, held=[];
              WebSocket.prototype.send=function(data){held.push([this,data]);};
              window.flushPending=()=>{WebSocket.prototype.send=send;held.forEach(([s,d])=>send.call(s,d));};
            }""")
        b.keyboard.type("EDIT38",delay=30)
        find(b,frame,"EDIT38")
        if "--leave-pending" in sys.argv:
            peer=b.context.new_page()
            peer.goto(host+"/",wait_until="domcontentloaded")
            btn(peer,"업무공간").click()
            btn(peer.get_by_role("dialog"),"공유 문서함").click()
            if not btn(peer,"공유공간 메뉴").is_visible():
                peer.locator(".team-open").first.click()
            btn(peer,"공유공간 메뉴").click()
            btn(peer,"공유공간 나가기").click()
            warning=peer.get_by_role("dialog",name="공유공간 나가기")
            expect(warning).to_contain_text("같은 브라우저에 미반영 입력")
            expect(btn(warning,"공유공간 나가기")).to_be_disabled()
            b.bring_to_front()
            frame.locator("body").evaluate("()=>window.flushPending()")
            peer.bring_to_front()
            expect(btn(warning,"공유공간 나가기")).to_be_enabled(timeout=10000)
            btn(warning,"취소").click()
            peer.close()
            print("PASS cross-tab leave pending and resume")
        btn(a,"공유 문서함 새로고침").click()
        expect(a.get_by_text("공동편집 중에는 새 버전 업로드",exact=False)).to_be_visible()
        expect(a.get_by_label("새 버전 파일")).to_have_count(0)
        expect(a.locator(".team-title")).to_contain_text("최신 저장본 v1")
        find(b,frame,"EDIT38")
        print("PASS live version replacement rejected, v1 and pending work preserved")
        b.bring_to_front()
        btn(b,"버전 저장").click()
        expect(b.locator(".editor-status")).to_contain_text("v2 저장됨",timeout=16000)
        btn(b,"문서 닫기").click()
        btn(b,"공유공간 메뉴").click()
        btn(b,"공유공간 나가기").click()
        leave=b.get_by_role("dialog",name="공유공간 나가기")
        expect(leave).to_contain_text("다른 창의 전송 상태")
        expect(leave).to_contain_text("마지막 저장본 v2")
        btn(leave,"취소").click()
        btn(a,"공유 문서함 새로고침").click()
        expect(a.locator(".team-title")).to_contain_text("최신 저장본 v2")
        with a.expect_download() as received:
            btn(a,"공동작성.hwpx 저장본 다운로드").click()
        with zipfile.ZipFile(received.value.path()) as z:
            assert z.read("Contents/section0.xml").count(b"EDIT38")==1
        print("PASS leave warning and peer v2 download")
        return
    c.get_by_label("공유 문서함 새로고침").click()
    btn(c, "수락").click()
    c.get_by_text("공동작성.hwpx", exact=True).click()
    assert not btn(c, "공동편집").count()
    expect(c.get_by_label("검토 의견")).to_have_count(0)
    c.set_viewport_size({"width": 390, "height": 844})
    c.screenshot(path=OUT / "review-mobile.png")
    print("read-only review")

    from galpi_panel_browser import verify

    return verify(a, b, c, site, OUT)


def slow_handoff(site):
    """The host has begun the switch, but the SDK's connection clock starts later."""
    ticket = False
    snapshot = False

    async def serve(scope, receive, send):
        async def delayed(event):
            nonlocal ticket, snapshot
            if (not ticket and scope.get("path", "").endswith("/link/open")
                    and event["type"] == "http.response.start" and 200 <= event["status"] < 300):
                ticket = True
                print("hold handoff ticket response")
                await asyncio.sleep(13)
            elif ticket and not snapshot and event["type"] == "websocket.send":
                snapshot = True
                print("hold first handoff socket response")
                await asyncio.sleep(13.4)
            await send(event)

        await site(scope, receive, delayed)

    return serve


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory(prefix="galpi-test-") as tmp,
        WorksLab() if WORKS else nullcontext() as lab,
        init(Path(tmp), slow_handoff if "--late-handoff" in sys.argv else None, lab=lab) as args,
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(
            headless="--native-print" not in sys.argv,
            chromium_sandbox=True if WEB_SWITCH else None,
            executable_path=os.environ.get("CHROME_BIN", "/usr/bin/google-chrome"),
            args=[
                "--host-resolver-rules=MAP *.galpi.test 127.0.0.1,MAP galpi.test 127.0.0.1" +
                (",MAP * ~NOTFOUND,EXCLUDE 127.0.0.1" if WEB_SWITCH else ""),
                *(["--disable-background-networking", "--disable-extensions"] if WEB_SWITCH else []),
                "--no-proxy-server",
            ],
        )
        try:
            run(*args, browser)
        finally:
            browser.close()
