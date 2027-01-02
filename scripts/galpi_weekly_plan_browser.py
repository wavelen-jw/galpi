"""Personal planning acceptance test. Use the account UI and synthetic HWPX only."""

from datetime import date
from hashlib import sha256
import json
import re
import time
from unittest.mock import patch
from zipfile import ZipFile

from playwright.sync_api import expect

from galpi import collection, collection_text, collection_weekly
from galpi.onedit.weekly_plan import render
from galpi_collection_browser import _rendered
from galpi_collection_review_browser import _native, _REOPEN
from galpi_panel_browser import btn, find, title
from galpi_weekly_plan_model import PERIOD
from galpi_works_browser import _member

SPACE = "디지털기획"
BASE = "주간업무계획.hwpx"
DECOY = "지역축제.hwpx"
MARK = " [검토본]"

# Generate the supporting memos from their manuscripts in the pinned engine.
_MEMOS = """
import {readFileSync,writeFileSync} from "node:fs";
import {initSync,HwpDocument} from "./engine.mjs";
initSync({module: readFileSync("engine.wasm")});
for(const [key,lines] of Object.entries(JSON.parse(readFileSync(0,"utf8")))){
    const doc=HwpDocument.createEmpty();
    doc.createBlankDocument();
    for(const [index,line] of lines.entries()) {
        if(index)doc.splitParagraph(0,index-1,doc.getParagraphLength(0,index-1));
        if(typeof line==="string")doc.insertText(0,index,0,line);
        else {
            doc.createTable(0,index,0,line.length/2,2);
            for(const [i,v] of line.entries())doc.insertTextInCell(0,index,0,i,0,0,v);
        }
    }
    writeFileSync(key+".hwpx",doc.exportHwpx());
    doc.free();
}
"""


def examples(bridge):
    prior, _ = render(bridge, None, "주간업무계획", "2027. 1. 4. ~ 1. 10.", [
        dict(title="민원 안내 서비스 품질 점검", details=[
            "누리집 안내 문구 정비(1.5.)",
            "후속 일정으로 1월 13일 다국어 안내문 점검 예정",
        ]),
        dict(title="청사 출입증 일제 정비", details=["1월 6일 구형 출입증 회수 완료"]),
    ])
    memos = {
        "plan": ["행정AI 시범운영 추진계획", "시범기관 담당자가 작성할 활용과제의 범위를 안내한다.",
                 ["구분", "세부 일정", "안내", "1월 12일 시범기관 담당자 설명회 개최",
                  "제출", "1월 14일 기관별 수요조사 마감", "차기 일정", "2월 4일 성과발표회 개최"]],
        "meeting": ["디지털기획과 회의 결과(2027. 1. 6.)",
                    "행정AI 시범운영 수요조사는 1월 14일 마감으로 재확인함.",
                    "1월 15일 민원 안내 누리집 접근성 검사 실시. 키보드 이용 시 불편 사항을 점검한다.",
                    "다음 주 유관기관 협의회 개최 여부와 일자는 조율 중으로 미확정."],
        "other": ["문화행사과 운영계획", "1월 12일 지역축제 발대식 개최"],
    }
    made = _native(bridge.assets, _MEMOS, json.dumps(memos).encode(), list(memos))
    return {BASE: prior, "기획보고서.hwpx": made["plan"], "회의결과.hwpx": made["meeting"]}, made["other"]


def folder(page, name, docs):
    if btn(page.locator("#library"), "내 업무공간").is_visible():
        btn(page.locator("#library"), "내 업무공간").click()
    library = page.locator("#library")
    btn(library, "새 업무공간").click()
    library.get_by_label("업무공간 이름", exact=True).fill(name)
    btn(library, "만들기").click()
    expect(library.get_by_role("heading", name=name, exact=True)).to_be_visible()
    with page.expect_file_chooser() as chooser:
        btn(library, "파일 올리기").click()
    chooser.value.set_files([
        dict(name=key, mimeType="application/hwp+zip", buffer=value) for key, value in docs.items()
    ])
    for key in docs:
        expect(library.get_by_text(key, exact=True)).to_be_visible()


def check_document(path, assets):
    with ZipFile(path) as archive:
        assert archive.testzip() is None
    raw = path.read_bytes()
    lines = collection_text.paragraphs(collection_text.roots(raw))
    text = "\n".join(lines)
    path.with_suffix(".txt").write_text(text)
    compact = re.sub(r"\s", "", text)
    for keyword in ("다국어", "설명회", "수요조사", "접근성"):
        assert keyword in compact, keyword
    assert all(str(day) in compact for day in range(12, 16))
    assert compact.count("수요조사") == 1
    assert not any(word in compact for word in ("지역축제", "출입증", "성과발표회", "발대식", "협의회"))
    pages = _native(assets, _REOPEN, raw)
    return dict(sha256=sha256(raw).hexdigest(), pages=len(pages), lines=lines)


def _request(page, host, out, template, open_weekly):
    panel = open_weekly()
    btn(panel, "담당자·부서에 제출 요청").click()
    with page.expect_file_chooser() as chooser:
        btn(panel, "기기에서 선택").click()
    chooser.value.set_files(dict(name="교통 주간보고.hwpx", mimeType="application/hwp+zip", buffer=template))
    names = ["김가람", "교통정책과"]
    panel.get_by_label("제출할 담당자·부서", exact=True).fill("\n".join(names))
    panel.get_by_label("제출 시각", exact=True).fill("15:30")
    page.screenshot(path=out / "request.png")
    btn(panel, "주간보고 시작").click()
    board = panel.locator(".collection-board")
    expect(board.locator(".collection-total")).to_have_text("0/2")
    expect(board).to_contain_text("15:30")

    def links():
        result = []
        for name in names:
            row = board.locator(".collection-row").filter(has_text=name)
            page.evaluate("navigator.clipboard.writeText('')")
            btn(row, "링크 복사").click()
            expect(board.locator(".collection-notice")).to_contain_text(name + " 링크를 복사했습니다")
            link = page.evaluate("navigator.clipboard.readText()")
            assert link.startswith(host + "/#join=")
            result.append(link)
        page.evaluate("navigator.clipboard.writeText('')")
        assert len(set(result)) == len(names)
        return result

    original = links()
    page.reload()
    panel = open_weekly()
    btn(panel.locator('.weekly-task[data-kind="manage"]'), "제출 현황").click()
    expect(board.locator(".collection-total")).to_have_text("0/2")
    expect(board).to_contain_text("15:30")
    page.screenshot(path=out / "request-reopened.png")
    assert links() == original



def verify_weekly_plan(browser, host, code, site, out):
    assert site.works_lab is None
    expect.set_options(timeout=30000)
    bridge = site.work.state.onedit
    files, decoy = examples(bridge)
    model = site.recorders[0]
    model.allow_plan(files, BASE)
    inputs = out / "inputs"
    inputs.mkdir(exist_ok=True)
    for name, raw in files.items():
        (inputs / name).write_bytes(raw)
    page = _member(browser, host, code, "김하늘", "planner@example.org", enter=False, login_form=out/"00-login.png")
    checks = []

    def passed(message):
        checks.append(message)
        print("PASS", message, flush=True)

    def shot(label):
        page.screenshot(path=out/(label + ".png"))

    panel = page.locator("dialog.collection")
    def open_weekly():
        btn(page, "문서 취합").click()
        btn(panel, "주간업무보고").click()
        return panel

    today = date.fromisoformat(PERIOD["today"])
    with patch.object(collection_weekly, "today", return_value=today), patch.object(collection, "today", return_value=today):
        page.set_viewport_size({"width": 1440, "height": 1000})
        if not model.live:
            _request(page, host, out, files[BASE], open_weekly)
            passed("weekly staff and department links and deadline persisted after reload")
            assert not model.calls
            page.reload()
        open_weekly()
        if not model.live:
            panel.locator(".weekly-other summary").first.click()
        btn(panel, "내 다음 주 계획 작성").click()
        btn(panel, "업무공간 열기").click()
        if model.live:
            folder(page, "문화행사", {DECOY: decoy})
        else:
            # Return one standard server overload response for the decoy only.
            # A manual click may not mask a failed automatic retry.
            attempts = []
            pattern = re.compile(r"/files[?]workspace=")

            def busy_once(route):
                req = route.request
                if req.method == "POST" and req.post_data_buffer == decoy:
                    attempts.append(time.monotonic())
                    if len(attempts) == 1:
                        route.fulfill(status=503, headers={"Retry-After": "1"},
                                      json={"detail": "office_extraction_busy"})
                        return
                route.continue_()

            page.route(pattern, busy_once)
            try:
                folder(page, "문화행사", {DECOY: decoy})
            finally:
                page.unroute(pattern, busy_once)
            assert len(attempts) == 2 and attempts[1] - attempts[0] >= 0.95
            passed("transient office extraction overload retried after Retry-After, no manual interaction")
        folder(page, SPACE, files)
        shot("01-workspace")
        btn(page, "주간계획으로 돌아가기").click()
        expect(panel.get_by_label("내 업무공간", exact=True).locator("option:checked")).to_have_text(SPACE)
        passed("fresh account, two workspaces, four HWPX uploads and return to selected workspace")
        prior = panel.get_by_label("지난주 계획", exact=True)
        expect(prior.locator("option:checked")).to_have_text(BASE)
        passed("previous plan automatically selected for the chosen workspace")
        prior.select_option(label=BASE)
        details = panel.locator(".weekly-plan .plan-files")
        if details.get_attribute("open") is None:
            details.locator("summary").click()
        for filename in files:
            if filename != BASE:
                expect(details).to_contain_text(filename)
        expect(panel).not_to_contain_text(DECOY)
        create = btn(panel, "초안 작성")
        expect(create).to_be_disabled()
        shot("02-scope")
        panel.get_by_role("checkbox", name="전문 전송 동의", exact=True).check()
        assert not model.calls
        passed("explicit consent required, disclosure of selected documents only")
        started = time.monotonic()
        create.click()
        result = panel.locator(".weekly-plan-result")
        expect(result.or_(panel.locator(".weekly-plan [role=alert]"))).to_be_visible(timeout=300000)
        if not result.is_visible():
            shot("draft-error")
            raise AssertionError(panel.locator(".weekly-plan [role=alert]").inner_text())
        elapsed = round(time.monotonic() - started, 2)
        assert len(model.calls) == 1
        expect(result).to_contain_text("지난주 계획 서식")
        expect(result.locator(".plan-review p").filter(has_text="협의회").first).to_be_visible()
        shot("03-result")
        passed("one model response using exactly the previous plan and two approved references")

        for summary in result.locator("details > summary").all():
            summary.click()
        for filename in files:
            expect(result).to_contain_text(filename)
        shot("04-evidence")
        passed("citations from previous plan and both work documents in review")
        with page.expect_response(lambda r: "/files/" in r.url and r.url.endswith("/download")) as reply, \
                page.expect_download() as download:
            btn(result, "HWPX 다운로드").click()
        draft = out / "weekly-plan.hwpx"
        name = result.locator(".plan-document b").inner_text()
        download.value.save_as(draft)
        generated = check_document(draft, bridge.assets)
        assert reply.value.ok and generated["sha256"] == sha256(reply.value.body()).hexdigest()
        passed("reopened downloaded HWPX, retained upcoming work and excluded expired work and decoys")

        btn(result, "온편집에서 열기").click()
        pane = page.locator(".onedit-pane")
        frame = page.frame_locator('iframe[title="온편집"]')
        expect(pane.locator(".editor-status")).to_contain_text("v1", timeout=30000)
        btn(page, "문서만 보기").click()
        _rendered(frame, "설명회")
        find(page, frame, "다국어")
        find(page, frame, "접근성")
        shot("05-onedit")
        # Fit only the editor's viewing scale. Leave the downloaded HWPX untouched.
        frame.locator("#status-fit-page").click()
        expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "page")
        expect(frame.locator("#pages .page").first).to_be_in_viewport(ratio=0.999999)
        shot("05-onedit-full")
        frame.locator("#status-fit-width").click()
        expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "width")
        title(page, frame)
        page.keyboard.press("End")
        page.keyboard.insert_text(MARK)
        find(page, frame, MARK.strip())
        expect(btn(page, "저장")).to_be_enabled()
        btn(page, "저장").click()
        expect(pane.locator(".editor-status")).to_contain_text("v2", timeout=30000)
        shot("06-saved")
        passed("personal Onedit manual edit saved as v2")

        page.reload()
        page.locator("#chat-sidebar .chat-row").filter(has_text=SPACE).first.click()
        library = page.locator("#library")
        btn(library, f"{name} v2 상세 정보 및 관리").click()
        drawer = page.locator("dialog.file-drawer")
        with page.expect_download() as download:
            btn(drawer, f"원본 다운로드 · {name} v2").click()
        page.keyboard.press("Escape")
        edited = out / "edited.hwpx"
        download.value.save_as(edited)
        after = check_document(edited, bridge.assets)
        assert MARK.strip() in " ".join(after["lines"]) and after["sha256"] != generated["sha256"]
        btn(library, f"{BASE} v1 상세 정보 및 관리").click()
        drawer = page.locator("dialog.file-drawer")
        with page.expect_download() as download:
            btn(drawer, f"원본 다운로드 · {BASE} v1").click()
        page.keyboard.press("Escape")
        assert download.value.path().read_bytes() == files[BASE]
        passed("original previous plan still byte-identical after draft and edit")
        btn(library, f"온편집에서 열기 · {name} v2").click()
        expect(pane.locator(".editor-status")).to_contain_text("v2", timeout=30000)
        find(page, frame, MARK.strip())
        shot("07-reopened")
        passed("v2 manual text persisted after reload and fresh open from workspace")
        page.reload()
        open_weekly()
        btn(panel.locator('.weekly-task[data-kind="saved"]'), "저장본 열기").click()
        expect(result).to_contain_text("수정한 주간업무계획")
        with page.expect_download() as download:
            btn(result, "HWPX 다운로드").click()
        assert sha256(download.value.path().read_bytes()).hexdigest() == after["sha256"]
        assert len(model.calls) == 1
        shot("08-history")
        passed("plan history restored with no extra model call")

        (out / "plan.json").write_text(json.dumps(dict(
            chrome=browser.version, checks=checks, model=model.calls[0]["model"], modelCalls=len(model.calls),
            secondsToDraft=elapsed, originals={k: sha256(v).hexdigest() for k, v in files.items()},
            generated=generated, edited=after, email=False,
        ), ensure_ascii=False, indent=2))
    page.context.close()
