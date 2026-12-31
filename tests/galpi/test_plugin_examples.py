"""Examples stay synthetic. Compatibility checks run on previews, never ordinary launches."""
from base64 import b64decode
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile

import pytest

from galpi import plugin_package
from galpi.plugin_examples import example
from galpi.plugins import _WORK_CLIENT
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_plugins import URL, upload
from tests.galpi.test_website import site


def test_examples_are_fixed_and_reusable(browsers):
    member = browsers()

    def sample(kind):
        return member.post(URL, json=dict(action="example", kind=kind))

    assert sample("html").status_code == 403
    register(member)
    for value in ("../config", "other", ["zip"], None):
        assert sample(value).status_code == 400
    assert json.loads(b64decode(sample("url").json()["base64"]))["allow_public"] is False
    for kind, name in (("html", "checklist.html"), ("zip", "agenda.zip"), ("bridge", "handoff.html")):
        payload = sample(kind).json()
        assert payload["filename"] == name
        body = b64decode(payload["base64"], validate=True)
        if kind == "zip":
            with ZipFile(BytesIO(body)) as zipfile:
                assert set(zipfile.namelist()) == {"index.html", "agenda.css", "agenda.js"}
        preview = upload(member, "preview", kind="zip" if kind == "zip" else "html", body=body)
        assert preview.json()["issues"] == []
    assert member.post(URL, json=dict(action="list")).json()["items"] == []


def test_preview_reports_locations_and_fixes_without_requesting_dependencies(browsers):
    member = browsers()
    register(member)
    body = b"""<title>Demo</title>
<script src="https://cdn.example.invalid/library.js?key=confidential"></script>
<link rel="stylesheet" href="missing.css">
<script>localStorage.setItem("draft","confidential")</script>"""
    preview = upload(member, "preview", body=body)
    assert "confidential" not in preview.text
    issues = preview.json()["issues"]
    assert {(row["code"], row["line"]) for row in issues} == {("external", 2), ("missing", 3), ("storage", 4)}
    assert all(row["file"] == "index.html" and row["reason"] and row["fix"] for row in issues)
    malformed = upload(member, "preview", kind="zip", body=b"invalid")
    assert malformed.status_code == 400 and "index.html" in malformed.json()["error"]
    item = upload(member, "create").json()
    ticket = member.post(URL, json=dict(action="run", id=item["id"], version=1)).json()
    assert "run" in ticket and "issues" not in ticket


@pytest.fixture
def sandbox():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as runtime:
        chrome = os.getenv("CHROME_BIN") or runtime.chromium.executable_path
        if not Path(chrome).is_file():
            pytest.skip("requires Chrome or CHROME_BIN")
        browser = runtime.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.route("**/*", lambda route: route.abort())
        page.route("https://galpi.test/host", lambda route: route.fulfill(content_type="text/html", body='''
            <iframe sandbox="allow-scripts" width="620" height="480"></iframe>
            <script>window.draft={}; window.restored=0;
            window.workBus=new EventTarget();
            window.publicWork=[];
            addEventListener("message", ({data,source,origin,ports}) => {
              if(source!==document.querySelector("iframe").contentWindow || origin!=="null") return;
              if(data?.type==="galpi.work.connect" && ports.length===1) {
                window.workPort?.close();
                window.workPort=ports[0];
                workPort.onmessage=event=>workBus.dispatchEvent(new MessageEvent("message",{data:event.data}));
                return;
              }
              publicWork.push(data?.type);
            });
            workBus.addEventListener("message", ({data}) => {
              if (data.type === "galpi.work.v1") Object.assign(draft, data.fields);
              if (data.type === "galpi.restored.v1") window.restored=data.count;
            });</script>'''))
        page.goto("https://galpi.test/host")

        def open_files(files):
            def serve(route):
                body, mime = plugin_package.resource(files, route.request.url.rsplit("/", 1)[1])
                if mime == "text/html":
                    body = _WORK_CLIENT + body
                route.fulfill(body=body, content_type=mime+"; charset=utf-8")

            page.route("https://galpi.test/frame/*", serve)
            # A visible control can precede its ZIP script. Wait for the new
            # document, not the previous frame's completed about:blank load.
            url = "https://galpi.test/frame/index.html"
            with page.expect_event("framenavigated", predicate=lambda frame: frame.url == url) as nav:
                page.locator("iframe").evaluate("(frame, url) => frame.src = url", url)
            nav.value.wait_for_load_state("load")
            return page.frame_locator("iframe")

        try:
            yield page, open_files
        finally:
            browser.close()


@pytest.mark.parametrize("kind", ["html", "zip"])
def test_example_controls_work_without_form_submission(sandbox, kind):
    _, open_files = sandbox
    files = plugin_package.files(None, kind, b64decode(example(kind)["base64"]))
    frame = open_files(files)
    if kind == "html":
        frame.get_by_label("준비물", exact=True).fill("명패")
        frame.get_by_role("button", name="추가").click()
        frame.get_by_label("명패", exact=True).check()
        assert frame.locator("output").inner_text() == "1 / 4개 완료"
    else:
        frame.get_by_label("안건", exact=True).fill("운영 계획")
        frame.get_by_label("담당자").fill("지원팀")
        frame.get_by_role("button", name="추가").click()
        assert frame.locator("textarea").input_value() == "1. 운영 계획 (지원팀)"


def test_work_uses_a_private_channel(sandbox):
    page, open_files = sandbox
    frame = open_files({"index.html": b"<input id=topic>"})
    frame.locator("#topic").fill("synthetic")
    page.wait_for_function("publicWork.length || draft['text:id:topic']")
    assert page.evaluate("publicWork") == []
    assert page.evaluate("draft['text:id:topic']") == "synthetic"
    page.evaluate("""() => workPort.postMessage({
        type:"galpi.restore.v1", fields:{"text:id:topic":"resumed"}
    })""")
    page.wait_for_function("restored === 1")
    assert frame.locator("#topic").input_value() == "resumed"
    assert page.evaluate("publicWork") == []


def test_real_work_host_rotates_port_and_rechecks_permission(sandbox):
    page, _ = sandbox
    root = Path(__file__).resolve().parents[2]
    esbuild = root / "node_modules/.bin/esbuild"
    if not esbuild.is_file():
        pytest.skip("requires installed web dependencies")
    bundle = subprocess.run(
        [str(esbuild), "--bundle", "--loader=tsx", "--loader:.css=empty", "--jsx=automatic",
         '--define:import.meta.url="https://galpi.test/demo.js"'],
        cwd=root, check=True, capture_output=True, text=True, input="""
        import {useState,useRef} from 'react';
        import {createRoot} from 'react-dom/client';
        import {PluginFrame} from './web/PluginFrame';
        import {PluginWork} from './web/PluginWork';
        function Demo(){
          const frame=useRef(null);
          const [generation,change]=useState(0);
          const [ready,setReady]=useState(false);
          const restart=()=>{setReady(false);change(n=>n+1)};
          return <>
            <PluginWork frame={frame} generation={generation} ready={ready} restart={restart}
              account="local" run="demo" resume="sheet" version={1} blocked={false}
              standalone packaged hasAccountWork={false} expired={()=>window.expired=true}/>
            <PluginFrame frame={frame} key={generation} account="local" run="demo" title="test"
              src="/frame/index.html" onReady={()=>setReady(true)}/>
            <button onClick={restart}>Replace frame</button>
          </>;
        }
        createRoot(document.body).render(<Demo/>);
        """)
    checks = []

    def authorize(route):
        checks.append(route.request.post_data_json)
        route.fulfill(json=len(checks) == 1)

    page.route("https://galpi.test/work/plugins", authorize)
    page.route("https://galpi.test/frame/index.html", lambda route: route.fulfill(
        content_type="text/html", body=_WORK_CLIENT + b'<input id="topic">'))
    page.route("https://galpi.test/demo.js", lambda route: route.fulfill(
        content_type="text/javascript", body=bundle.stdout))
    errors = []
    page.on("pageerror", lambda error: errors.append(error.message))
    page.route("https://galpi.test/demo", lambda route: route.fulfill(content_type="text/html", body="""
        <!doctype html><body><script>
        window.events=[];
        addEventListener("message", e=>{
          if(e.source===document.querySelector('iframe')?.contentWindow)events.push(e.data?.type);
        });
        </script><script src="/demo.js"></script></body>"""))
    page.goto("https://galpi.test/demo")
    assert not errors
    field = page.frame_locator("iframe").locator("#topic")
    key = "galpi:plugin-work:v1:local:sheet"
    page.wait_for_function("events.length===1")
    page.get_by_text("Replace frame").click()
    page.wait_for_function("events.length===2")
    field.fill("synthetic")
    page.wait_for_function("key=>!!sessionStorage.getItem(key)", arg=key)
    assert page.evaluate("events") == ["galpi.work.connect"] * 2
    # Reloading in place keeps the WindowProxy but does not authorize a new port.
    page.locator("iframe").evaluate("frame=>{frame.src=frame.src}")
    page.wait_for_function("events.length===3")
    page.get_by_text("작업 연결 대기 중", exact=False).wait_for()
    assert page.get_by_role("button", name="이어서 작업").is_disabled()
    assert page.get_by_role("button", name="작업 관리").is_enabled()
    for allowed in (True, False):
        page.reload()
        page.wait_for_function("events.length===1")
        assert field.input_value() == ""
        page.get_by_role("button", name="이 탭 복원").click()
        if allowed:
            page.wait_for_function("!document.querySelector('.plugin-work-pending')")
            assert field.input_value() == "synthetic"
        else:
            page.wait_for_function("window.expired===true")
            assert field.input_value() == ""
        assert page.evaluate("events") == ["galpi.work.connect"]
    assert checks == [{"action": "check", "run": "demo"}] * 2
    assert not errors


def test_only_explicit_edits_resume_without_replaying_events(sandbox):
    page, open_files = sandbox
    frame = open_files({"index.html": b'''
      <textarea id=work></textarea><input id=token><input type=password><input autocomplete=off>
      <select name=dept><option>one</option><option>two</option></select>
      <script>window.changes=0; oninput=()=>window.changes++;</script>'''})
    frame.locator("#work").fill("임시 메모")
    for selector in ("#token", "[type=password]", "[autocomplete=off]"):
        frame.locator(selector).fill("excluded")
    frame.locator("select").press("ArrowDown")
    page.wait_for_function("Object.keys(draft).length>=2")
    assert sorted(page.evaluate("Object.values(draft)")) == ["two", "임시 메모"]
    frame.locator("#work").evaluate("e=>{e.value=''; window.changes=0;}")
    page.evaluate('''workPort.postMessage({type:"galpi.restore.v1", fields:window.draft})''')
    page.wait_for_function("window.restored===2")
    assert frame.locator("#work").input_value() == "임시 메모"
    assert frame.locator("#work").evaluate("()=>window.changes") == 0


def test_private_labels_are_excluded_from_automatic_capture(sandbox):
    page, open_files = sandbox
    frame = open_files(plugin_package.files(None, "html", """
      <label>주민등록번호<input id="a"></label>
      <span id="caption">휴대전화 번호</span><input aria-labelledby="caption" id="b">
      <input placeholder="담당자 이메일" id="c">
      <input id="d" name="bank_account_number">
      <label>연락처<input id="e"></label>
      <label>처리 건수<input id="total"></label>
    """.encode()))
    for key in ["a", "b", "c", "d", "e", "total"]:
        frame.locator("#" + key).fill("synthetic")
    page.wait_for_function("draft['text:id:total']")
    assert page.evaluate("Object.keys(draft)") == ["text:id:total"]


def test_portable_browser_patterns_in_real_frame(sandbox):
    """Synthetic handoff fixtures with no Galpi SDK, HTML and nested ZIP packages."""
    page,open_files=sandbox
    examples=[
        ("합산","<input id=x value=50>",'Number(x.value)+1',"51"),
        ("기한","<input id=x type=date value=2026-10-01>",'x.value.slice(0,7)',"2026-10"),
        ("분류","<select id=x><option>인사</option></select>",'x.value',"인사"),
        ("체크","<input id=x type=checkbox checked>",'x.checked?"검토":"대기"',"검토"),
        ("집계","<table id=x><tr><td>가</td><td>나</td></tr></table>",'x.rows[0].cells.length',"2"),
        ("그래프","<canvas id=x></canvas>",'x.getContext("2d")?"도표":"실패"',"도표"),
        ("공문","<textarea id=x>업무 안내</textarea>",'x.value.replace("업무","교육")',"교육 안내"),
        ("계획","<ul id=x><li>가</li><li>나</li></ul>",'Array.from(x.children,e=>e.textContent).join("/")',"가/나"),
        ("도면",'<svg><rect id=x width="5"/></svg>','x.getAttribute("width")',"5"),
        ("통계",'<input id=x value="2,5,7">','Math.max(...x.value.split(","))',"7"),
    ]
    for i,(name,html,expr,expected) in enumerate(examples):
        script=f'document.querySelector("button").onclick=()=>document.querySelector("output").textContent={expr}'
        source=f'<!doctype html><title>{name}</title>{html}<button type="button">{name}</button><output></output>'
        if i%2:
            buf=BytesIO()
            with ZipFile(buf,"w") as archive:
                archive.writestr("app/index.html",source+'<script src="./run.js"></script>')
                archive.writestr("app/run.js",script)
            files=plugin_package.files(None,"zip",buf.getvalue())
        else:
            files=plugin_package.files(None,"html",(source+"<script>"+script+"</script>").encode())
        f=open_files(files)
        f.get_by_role("button",name=name,exact=True).click()
        assert f.locator("output").inner_text()==expected
        page.locator("iframe").evaluate("f=>f.src='about:blank'")
