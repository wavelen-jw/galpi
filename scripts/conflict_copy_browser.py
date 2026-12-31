"""Exercise ConflictCopy with a mock host, zero network and optional local W38 inputs."""

import argparse
from base64 import b64encode
from io import BytesIO
from pathlib import Path
import struct
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile
from zlib import compress, crc32

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
HOST = "https://localhost"
HARNESS = """
import {createRoot} from "react-dom/client";
import {ConflictCopy} from "./web/ConflictCopy";
import "./web/style.css";
import "./web/navigation.css";
const root=createRoot(document.getElementById("root"));
window.paint=(base64,stale=false)=>{
  window.receipt={release:0};
  const binding={documentInstanceId:"1",documentId:"doc",workingCopyId:"draft",hostVersion:"v1",mutationRevision:3};
  const e={source:"v1",state:{binding},name:"draft.hwpx",privateRecovery:{slot:"S"},
    export:async()=>({binding:stale?{...binding,mutationRevision:4}:binding,
      bytes:Uint8Array.from(atob(base64),c=>c.charCodeAt(0)).buffer}),
    releaseExport:async()=>window.receipt.release++,
    workingContext:async()=>({binding,body:{entries:[{text:"plain draft"}]}})};
  const d={auth:{apiRoot:"/api",headers:{"X-Scope":"test"}},
    read:async(path,verb)=>{
      if(path!=="/files/v1/versions/latest-text"||verb!=="GET")throw Error();
      return {name:"saved.hwpx",version:2,id:"v2",lines:["plain saved"],partial:true};
    },
    setConflict:()=>window.receipt.closed=true,
    openRecovery:r=>window.receipt.recovery=r.slot,
    saveMarkdown:(file,name)=>{const a=document.createElement("a");a.href=URL.createObjectURL(file);a.download=name;a.click();}};
  root.render(<ConflictCopy key={crypto.randomUUID()} d={d} e={e}
    copy={(latest,text)=>window.receipt.transfer=[latest,text]}/>);
};
"""


def png(rgb):
    def part(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc32(tag + data))

    hdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", hdr) + part(b"IDAT", compress(b"\0" + rgb)) + part(b"IEND", b"")


def fixture(style, color, rows):
    def para(text):
        return f'<p><run charPrIDRef="1"><t>{text}</t></run></p>'

    def cell(r, c, text):
        return f'<tc><subList>{para(text)}</subList><cellAddr rowAddr="{r}" colAddr="{c}"/></tc>'

    grid = "".join("<tr>" + cell(i, 0, a) + cell(i, 1, b) + "</tr>" for i, (a, b) in enumerate(rows))
    buf = BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("Contents/header.xml", f'<head><charPr id="1">{style}</charPr></head>')
        z.writestr("Contents/content.hpf", '<package><item id="p" href="BinData/p.png"/></package>')
        z.writestr("BinData/p.png", png(color))
        z.writestr("Contents/section0.xml",
                   f'<section>{para("Same title")}<p><run><pic><img binaryItemIDRef="p"/></pic>'
                   f'<tbl rowCnt="{len(rows)}" colCnt="2">{grid}</tbl></run></p><footer/></section>')
    return buf.getvalue()


def run(browser, args, js, css):
    page = browser.new_page(viewport={"width": 1350, "height": 920}, permissions=["clipboard-read", "clipboard-write"])
    page.set_default_timeout(4000)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    saved = b""

    def route(r):
        if r.request.url == HOST + "/":
            return r.fulfill(body='<div id="root"></div>', content_type="text/html")
        if (r.request.url == HOST + "/api/files/v2/download" and r.request.method == "GET"
                and r.request.headers.get("x-scope") == "test"):
            return r.fulfill(body=saved, content_type="application/octet-stream", headers={"content-length": str(len(saved))})
        errors.append(r.request.url)
        return r.abort()

    page.route("**/*", route)
    page.goto(HOST + "/")
    page.add_style_tag(path=str(css))
    page.add_script_tag(path=str(js))
    modal = page.get_by_role("dialog")
    btn = lambda name: modal.get_by_role("button", name=name, exact=True)

    def paint(left, right, stale=False):
        nonlocal saved
        saved = left
        page.evaluate("([v,stale])=>window.paint(v,stale)", [b64encode(right).decode(), stale])
        page.wait_for_function("() => receipt.release === 1")
        expect(modal).to_contain_text("문서를 비교할 수 없습니다" if stale else "최신 저장본 v2")
        assert page.evaluate("receipt.release") == 1

    def image_count(n):
        images = modal.locator(".conflict-sheet img")
        expect(images).to_have_count(n)
        page.wait_for_function("() => [...document.images].every(i=>i.complete && i.naturalWidth)")

    rows = [("First", "1"), ("Second", "2")]
    a = fixture('<underline type="BOTTOM"/>', b"\x00\x00\xff", rows + [("LAST", "888")])
    b = fixture("<bold/>", b"\xff\x00\x00", rows)
    paint(a, b)
    image_count(2)
    for label in ("글자 서식 차이", "그림 1 · 이미지 파일 다름", "표 1 · 3행 2열 → 2행 2열", "꼬리말"):
        expect(modal).to_contain_text(label)
    assert modal.locator(".conflict-sheet").first.locator("tbody tr").last.locator("td").all_text_contents() == ["LAST", "888"]
    expect(modal.locator(".diff-before").first).to_contain_text("밑줄")
    expect(modal.locator(".diff-after").first).to_contain_text("굵게")
    modal.locator(".diff-after").first.get_by_text("이 문구 복사").click()
    expect(modal).to_contain_text("복사했습니다")
    assert page.evaluate("navigator.clipboard.readText()") == "Same title"
    modal.locator(".diff-after").first.get_by_text("최신본에 가져오기").click()
    btn("사본 저장 후 최신본 열기").click()
    assert page.evaluate("receipt.transfer") == [True, "Same title"]
    paint(a, a)
    expect(modal.locator(".diff-pair")).to_have_count(0)
    expect(modal.locator(".conflict-summary")).to_have_count(0)
    btn("개인 복구본 열기").click()
    assert page.evaluate("receipt.recovery") == "S"
    paint(a, b, True)
    expect(btn("사본 저장 후 최신본 열기")).to_have_count(0)
    paint(b"invalid", b"invalid")
    expect(modal).to_contain_text("추출 순서로만 비교")
    expect(modal).to_contain_text("plain draft")
    btn("사본으로 저장").click()
    assert page.evaluate("receipt.transfer") == [False, None]
    if args.evidence:
        left = (args.evidence / "07_v2.hwpx").read_bytes()
        right = (args.evidence / "12_local.hwpx").read_bytes()
        paint(left, right)
        image_count(1)
        for label in ("표 1 · 3행 2열 → 2행 3열", "본문 그림 참조 1개 → 0개", "밑줄", "굵게"):
            expect(modal).to_contain_text(label)
        assert modal.locator(".conflict-sheet").first.locator("tbody tr").last.locator("td").all_text_contents() == ["LAST", "888"]
        for title, file in (("최신 저장본 v2", left), ("내 작업본", right)):
            with page.expect_download() as started:
                btn(title + " 전체 파일 받기").click()
            assert started.value.path().read_bytes() == file
        for width in (1350, 390):
            page.set_viewport_size({"width": width, "height": 920})
            assert modal.locator(".panel-body").evaluate("e=>e.scrollWidth <= e.clientWidth+1")
            if args.output:
                args.output.mkdir(parents=True, exist_ok=True)
                modal.screenshot(path=str(args.output / f"conflict-{width}.png"))
        restored = (args.evidence / "03_restored.hwpx").read_bytes()
        paint(left, restored)
        image_count(2)
        expect(modal).to_contain_text("그림 1 · 이미지 파일 다름")
    assert not errors, errors
    print("PASS ConflictCopy", browser.version, "W38 inputs" if args.evidence else "synthetic")
    page.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chrome", default="/opt/google/chrome/chrome")
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        js = Path(tmp) / "app.js"
        subprocess.run([ROOT / "node_modules/.bin/esbuild", "--bundle", "--loader=tsx", "--loader:.svg=dataurl",
                        "--jsx=automatic", '--define:import.meta.url="https://localhost/app.js"', f"--outfile={js}"], cwd=ROOT, input=HARNESS, text=True, check=True)
        browser = pw.chromium.launch(executable_path=args.chrome)
        try:
            run(browser, args, js, js.with_suffix(".css"))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
