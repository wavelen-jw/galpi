"""Synthetic HWPX inputs, actual Galpi controls and Onedit, mock providers only."""
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from playwright.sync_api import expect

from galpi.backend.store import digest
from galpi.onedit import weekly
from scripts.galpi_chat_browser import button
from scripts.qa_tools import qa_tool


def _inputs(assets):
    # Generate two originals with the same runtime as the host. Never modify
    # the saved/downloaded files to achieve a layout or count.
    seed = """
        import {readFileSync, writeFileSync} from 'node:fs';
        import {initSync, HwpDocument} from './engine.mjs';
        initSync({module: readFileSync('engine.wasm')});
        for (const [team, count] of [['가상기획과', 12], ['가상운영과', 13]]) {
            const d = HwpDocument.createEmpty();
            d.createBlankDocument();
            d.insertText(0, 0, 0, team + ' 주간업무보고');
            d.splitParagraph(0, 0, d.getParagraphLength(0, 0));
            d.createTable(0, 1, 0, 2, 2);
            for (const [i, text] of ['부서', '신청', team, count+'명'].entries())
                d.insertTextInCell(0, 1, 0, i, 0, 0, text);
            writeFileSync(team+'.hwpx', d.exportHwpx());
            d.free();
        }
    """
    with TemporaryDirectory() as work:
        root = Path(work)
        weekly._engine(assets, root)
        subprocess.run([qa_tool("node"), "--input-type=module", "-e", seed], cwd=root, check=True, timeout=30)
        return [dict(name=f.name, mimeType="application/hwp+zip", buffer=f.read_bytes())
                for f in sorted(root.glob("*.hwpx"))]


def _downloaded(download, directory, report):
    file = directory / download.suggested_filename
    download.save_as(file)
    raw = file.read_bytes()
    assert digest(raw) == report["sha256"]
    print(f"{file.name} {report['pages']}p SHA256 {digest(raw)}", flush=True)
    return file, weekly._content(raw)[1]


def check_weekly_merge(page, bridge, sends, luna, others, out):
    out.mkdir(exist_ok=True, parents=True)
    status = page.locator(".editor-status")
    dialog = page.locator(".weekly-compile")
    menu = page.locator("dialog.tool-market")
    pages = page.frame_locator("iframe:visible").locator("#pages .page")

    def details():
        button(page, "업무도구").click()
        button(menu, "플러그인").click()
        button(menu.locator(".tm-grid"), "파일 합치기").click()

    def verify_open(reopened=False):
        expect(status).to_contain_text("저장한 원본을 열었습니다", timeout=60000)
        expect(pages).to_have_count(2)
        for i, (team, count) in enumerate([("가상운영과", "13명"), ("가상기획과", "12명")]):
            sheet = pages.nth(i)
            # Fit-to-width may replace the initial page elements. Scroll the
            # current page in one browser task, then check the re-resolved view.
            sheet.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
            expect(sheet).to_be_in_viewport()
            for text in (team, count):
                # One SVG text element per glyph on some editor builds.
                expect(sheet.locator("svg").first).to_contain_text(re.compile(r"\s*".join(text)))
            if reopened:
                page.screenshot(path=out / f"reopen-{i + 1}.png")
        button(page, "문서 닫기").click()
        expect(page.locator("iframe:visible")).to_have_count(0)

    page.get_by_role("combobox", name="대화 모델").select_option("luna")
    parts = _inputs(bridge.assets)
    assert len(parts) == 2
    details()
    expect(button(menu.locator(".tm-actions"), "파일 합치기")).to_be_enabled()
    page.screenshot(path=out / "plugin.png")
    with page.expect_response("**/work/plugins") as opened:
        button(menu.locator(".tm-actions"), "파일 합치기").click()
    native = opened.value.json()
    assert native == {"id": "weekly-compilation", "operation": "compile-hwpx", "version": native["version"]}
    assert opened.value.request.post_data_json == {
        "action": "open-native", "id": native["id"], "version": native["version"]
    }
    expect(dialog).to_be_visible()
    dialog.locator("input[type=file]").set_input_files(parts)
    button(dialog, "가상운영과.hwpx 위로").click()
    expect(dialog.locator("li").first).to_contain_text("가상운영과.hwpx")
    # Preserve the user's new order. The raw merged file, workspace file
    # and the last two pages after adding a cover must have identical content.
    original = [part for source in reversed(parts) for part in weekly._content(source["buffer"])[1]]
    assert original.count("tbl") == 2 and original.count("tc") == 8
    endpoint = "**/weekly-compile"
    with page.expect_response(endpoint) as event:
        button(dialog, "문서 합치기").click()
    report = event.value.json()
    assert report["pages"] == 2 and "cover" not in event.value.request.post_data_json
    expect(dialog).to_contain_text("합치기 완료 · 총 2쪽")
    expect(dialog).not_to_contain_text("취합")
    page.screenshot(path=out / "merge.png")
    with page.expect_download() as download:
        button(dialog, "다운로드").click()
    file, combined = _downloaded(download.value, out, report)
    assert file.name == "합친 문서.hwpx"
    assert combined == original
    button(dialog, "업무공간에 저장하고 열기").click()
    button(page, "승인하고 열기").click(timeout=60000)
    verify_open()
    with bridge.store.db() as db:
        saved = db.execute("SELECT hash FROM sources WHERE name=?", (file.name,)).fetchall()
    assert len(saved) == 1 and saved[0][0] == report["sha256"]
    assert (bridge.store.file_dir / report["sha256"]).read_bytes() == file.read_bytes()
    button(page, "업무공간").click()
    page.locator("#library .file-line").filter(has_text=file.name).first.locator(".file-open").click()
    verify_open(reopened=True)
    assert not sends and not any(m.inputs for m in [luna, *others])
    print("PASS 2 pages, 2 tables, 8 cells, stored bytes match download, re-open in order, zero model calls", flush=True)

    # Select the two originals from the workspace in the same order, on a
    # new chat so the pending merge cannot be reused from the prior screen.
    button(page, "새 대화 시작").click()
    page.get_by_role("combobox", name="대화 모델").select_option("luna")
    composer = page.get_by_label("메시지", exact=True)
    composer.fill("@파일 합치기")
    expect(page.locator(".plugin-shortcuts button[aria-current=true]")).to_contain_text("파일 합치기")
    composer.press("Enter")
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(composer).to_have_value("")
    button(page, "첨부").click()
    button(page.locator(".attach-menu"), "파일 합치기").click()
    expect(dialog).to_be_visible()
    for source in reversed(parts):
        dialog.locator("select").select_option(label=source["name"]+" · v1")
    with page.expect_response(endpoint):
        button(dialog, "문서 합치기").click()
    button(dialog, "첫 쪽 요약 추가").click()
    expect(dialog).to_have_count(0)
    expect(page.locator(".uploads .remove-attachment")).to_have_count(2)
    button(page.locator(".uploads"), "파일 합치기").click()
    expect(dialog.locator("li")).to_have_count(2)
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(button(page, "전송")).to_be_enabled()
    assert not sends and not any(m.inputs for m in [luna, *others])
    luna.replies = ["## 주간업무보고 요약\n\n□ 신청 현황\n\n○ 가상운영과 13명, 가상기획과 12명 등 총 25명 신청"]
    button(page, "전송").click()
    card = page.locator("article .doc-card")
    expect(card).to_be_enabled()
    assert len(sends) == len(luna.inputs) == 1 and "첫 장의 전체 요약" in str(luna.inputs[0])
    with bridge.store.db() as db:
        turn, = db.execute("SELECT id, receipts FROM turns WHERE status='completed'").fetchall()
    receipt = next(r["writingSkill"] for r in json.loads(turn[1]) if r.get("writingSkill"))
    assert receipt["key"] == "weekly-compilation"
    assert receipt["submissions"] == event.value.request.post_data_json["files"]
    # A saved answer retains its submission binding after plugin removal.
    details()
    button(menu, "내 도구에서 제거").click()
    expect(button(menu, "내 도구에 등록")).to_be_visible()
    page.reload()
    card.click()
    cover = button(status, "요약 저장 후 합치기")
    approve = button(page, "승인하고 새 문서 열기")
    expect(approve.or_(cover)).to_be_visible(timeout=60000)
    if approve.is_visible():
        expect(page.locator("dialog.doc-review")).to_contain_text("원본 2개")
        approve.click()
    # The automatic chat link must not hide the only way to request the
    # combined file while the user is reviewing their new cover.
    expect(button(page, "문서 연결 해제")).to_be_visible()
    expect(cover).to_be_enabled()
    page.screenshot(path=out / "before-cover.png")
    with page.expect_download() as download:
        with page.expect_response(endpoint) as event:
            cover.click()
        report = event.value.json()
        assert report.get("pages") == 3, {k: v for k, v in report.items() if k != "hwpx"}
    request = event.value.request.post_data_json
    assert request["cover"]["turn"] == turn[0] and request["files"] == receipt["submissions"]
    assert [r["start"] for r in report["files"]] == [1, 2, 3]
    _, covered = _downloaded(download.value, out, report)
    assert covered[-len(original):] == original
    with bridge.store.db() as db:
        summary = db.execute(
            "SELECT hash FROM sources WHERE id=? AND version=?",
            (request["cover"]["id"], request["cover"]["version"]),
        ).fetchone()
    cover_bytes = (bridge.store.file_dir / summary[0]).read_bytes()
    assert digest(cover_bytes) == summary[0]
    assert weekly._content(cover_bytes)[1] == covered[:-len(original)]
    assert "25명" in str(covered[:-len(original)])
    assert len(sends) == len(luna.inputs) == 1 and not any(m.inputs for m in others)
    expect(button(status, "요약 포함 합치기")).to_be_enabled()
    page.screenshot(path=out / "cover.png")
    print("PASS original file versions restored from the saved receipt, 1 explicit summary call", flush=True)

    # The same library still previews and runs a user upload only in the
    # isolated application frame. No document or model access is requested.
    button(page, "문서 닫기").click()
    expect(status).to_have_count(0)
    button(page, "새 대화 시작").click()
    button(page, "업무도구").click()
    button(page, "등록·관리").click()
    button(page, "플러그인 등록").click()
    page.get_by_label("플러그인 파일", exact=True).set_input_files({
        "name": "isolation-qa.html", "mimeType": "text/html",
        "buffer": b"<!doctype html><html><body><p>Fixture application</p></body></html>",
    })
    frame = page.locator('iframe.plugin-frame[title="isolation-qa"]')
    button(page.locator("dialog"), "미리보기").click()
    expect(frame).to_have_attribute("sandbox", "allow-scripts")
    button(page, "등록하기").click()
    expect(button(page, "대화에서 실행")).to_be_enabled()
    with page.expect_response(lambda r: r.url.endswith("/work/plugins")
                              and r.request.headers.get("content-type", "").startswith("application/json")
                              and r.request.post_data_json.get("action") == "run") as opened:
        button(page, "대화에서 실행").click()
    assert opened.value.ok and opened.value.json()["src"].startswith("/work/plugin-frame/")
    expect(frame).to_have_attribute("sandbox", "allow-scripts")
    expect(frame.content_frame.locator("p")).to_have_text("Fixture application")
    expect(dialog).to_have_count(0)
    ticket = opened.value.json()["run"]
    with page.expect_response(lambda r: r.url.endswith("/work/plugins")
                              and r.request.headers.get("content-type", "").startswith("application/json")
                              and r.request.post_data_json == {"action": "release", "run": ticket}) as released:
        button(page, "플러그인 닫기").click()
    assert released.value.ok
    expect(frame).to_have_count(0)
    assert len(sends) == len(luna.inputs) == 1 and not any(m.inputs for m in others)
    print("PASS uploaded HTML still runs in an isolated frame without extra permissions", flush=True)
