"""Focused Chrome regression on the isolated Galpi HTTPS host and its editor origin."""

import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import ZipFile

from PIL import Image
from playwright.sync_api import expect

if __package__:
    from .qa_tools import qa_tool
else:
    from qa_tools import qa_tool


def check_limits(kit):
    """Run the two public open paths on the same pinned binary, with no user data."""
    with TemporaryDirectory() as tmp:
        def fixture(name, size, count=1, fmt="PNG"):
            data = BytesIO()
            Image.new("RGB", size, "blue").save(data, fmt)
            source = Path(__file__).resolve().parents[1] / "galpi/onedit/blank-1.8.0.hwpx"
            with ZipFile(source) as src, ZipFile(Path(tmp) / name, "w") as doc:
                ext = fmt.lower()
                names = [f"BinData/img{i}.{ext}" for i in range(count)]
                tags = "".join(f'<opf:item id="img{i}" href="{path}" media-type="image/{ext}" isEmbeded="1"/>'
                               for i, path in enumerate(names))
                for item in src.infolist():
                    raw = src.read(item)
                    if item.filename == "Contents/content.hpf":
                        raw = raw.replace(b"</opf:manifest>", tags.encode() + b"</opf:manifest>")
                    doc.writestr(item, raw)
                for path in names:
                    doc.writestr(path, data.getvalue())

        fixture("old", (4096, 575))
        fixture("wide", (4550, 575))
        fixture("tall", (575, 4550), fmt="JPEG")
        fixture("max", (12288, 48))
        fixture("edge", (12289, 48))
        fixture("pixels", (5020, 1000))
        fixture("total", (4500, 1000), count=2)
        subprocess.run([qa_tool("node"), "--input-type=module", "-e", """
            import {initSync, HwpDocument as H} from './rhwp.js';
            import assert from 'node:assert/strict';
            import {readFileSync} from 'node:fs';
            initSync({module:readFileSync('rhwp_bg.wasm')});
            const bytes = key => readFileSync(process.argv[1]+'/'+key);
            const host = key => H.openExternalDocument(bytes(key),'hwpx');
            for(const key of ['old','wide','tall','max']){
                const a=host(key), b=H.openWorkspaceOwnerHwpx(bytes(key));
                assert.equal(a.pageCount(),b.pageCount());
                a.free(); b.free();
            }
            assert.throws(()=>host('edge'),/OPEN_RESOURCE_LIMIT/);
            assert.throws(()=>host('pixels'),/OPEN_IMAGE_PIXEL_LIMIT/);
            assert.throws(()=>host('total'),/OPEN_IMAGE_TOTAL_LIMIT/);
        """, tmp], cwd=kit / "app/development/core", check=True, timeout=30)
    print("PASS paired HWPX opens and strict image limits", flush=True)


def check_drop(page, source, out):
    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    uploads = []
    page.on("request", lambda r: uploads.append(r) if r.method == "POST"
            and urlsplit(r.url).path.endswith("/files") else None)
    button("온편집 열기").click()
    expect(button("저장")).to_be_enabled(timeout=45000)
    frame = page.frame_locator("iframe:visible")
    sheet = frame.locator("#pages .page").first
    expect(sheet).to_be_visible()
    dialog = page.get_by_role("dialog", name="불러오기", exact=True)
    session = page.context.new_cdp_session(page)

    def drop(target, x, y):
        rect = target.bounding_box()
        for kind in ("dragEnter", "dragOver", "drop"):
            session.send("Input.dispatchDragEvent", dict(
                type=kind, x=int(rect["x"] + x), y=int(rect["y"] + y),
                data=dict(items=[], files=[str(source)], dragOperationsMask=1),
            ))
        expect(dialog).to_contain_text(source.name)

    drop(sheet, 100, 110)
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    assert not uploads
    drop(page.locator("iframe:visible"), 40, 8)
    page.screenshot(path=out / "drop-confirm.png")
    assert not uploads
    dialog.get_by_role("button").filter(has_text="올려 열기").click()
    expect(page.locator(".doc-selection")).to_contain_text(source.name, timeout=45000)
    expect(sheet).to_be_visible()
    assert len(uploads) == 1
    page.screenshot(path=out / "drop-open.png")
    count = frame.locator("#pages .page").count()
    print("PASS confirmed pages", count, flush=True)
    print("PASS dropped file, cancel, ribbon drop and confirmed upload", flush=True)

    with TemporaryDirectory() as tmp:
        with page.expect_download() as download:
            button("한글 파일 받기").click()
        target = Path(tmp) / "재열기.hwpx"
        download.value.save_as(target)
        with ZipFile(source) as before, ZipFile(target) as after:
            def images(z):
                return {z.read(n) for n in z.namelist() if n.lower().startswith("bindata/")}
            assert images(before) <= images(after)
            print("PASS download, embedded images retained", len(images(before)), flush=True)
        button("문서 닫기").click()
        expect(page.locator("iframe:visible")).to_have_count(0)
        button("첨부").click()
        button("한글 문서 열기").click()
        dialog.locator('input[type=file]').set_input_files(source)
        expect(page.locator(".doc-selection")).to_contain_text(source.name, timeout=45000)
        expect(frame.locator("#pages .page")).to_have_count(count)
        expect(sheet).to_be_visible()
        page.screenshot(path=out / "picker-original.png")
        print("PASS file picker original, pages", count, flush=True)
        button("문서 닫기").click()
        expect(page.locator("iframe:visible")).to_have_count(0)
        button("첨부").click()
        button("한글 문서 열기").click()
        dialog.locator('input[type=file]').set_input_files(target)
        expect(page.locator(".doc-selection")).to_contain_text(target.name, timeout=45000)
        expect(sheet).to_be_visible()
        expect(frame.locator("#pages .page")).to_have_count(count)
        print("PASS file picker reopened download, pages", frame.locator("#pages .page").count(), flush=True)
        sheet.click(position={"x": 120, "y": 121})
        page.keyboard.type("123")
        expect(page.locator(".editor-status .save-summary")).to_contain_text("저장 전")
        drop(sheet, 100, 110)
        dialog.get_by_role("button").filter(has_text="올려 열기").click()
        expect(dialog).to_contain_text("먼저 저장")
        assert len(uploads) == 3
        page.keyboard.press("Escape")
        expect(page.locator(".doc-selection")).to_contain_text(target.name)
        print("PASS unsaved edits protected", flush=True)
