"""Real form controls, clipboard, original HWPX and a fixture chat response."""

import json
import sys
from playwright.sync_api import expect
from galpi_panel_browser import btn
from galpi_collection_review_browser import _native
from galpi_works_browser import AGENCIES
from tests.galpi.test_application import action


def verify(page, site, out, form, model, dispatch=None):
    checks = []
    names = [name for name, _ in AGENCIES]
    letter = _native(site.work.state.onedit.assets, """
import {readFileSync,writeFileSync} from "node:fs";
import {initSync,HwpDocument} from "./engine.mjs";
initSync({module:readFileSync("engine.wasm")});
const doc=HwpDocument.createEmpty();
doc.createBlankDocument();
doc.insertText(0,0,0,readFileSync(0,"utf8"));
writeFileSync("request.hwpx",doc.exportHwpx());
doc.free();
""", ("수신처 : "+", ".join(names)).encode(), ["request"])["request"]
    (out/"letter.hwpx").write_bytes(letter)
    dialog = page.get_by_role("dialog", name="자료 취합", exact=True)
    field = dialog.get_by_label("대상 기관", exact=True)
    modal = page.get_by_role("region", name="대상 기관 확인", exact=True)
    total = dialog.locator(".collection-total")

    def shot(label):
        page.screenshot(path=out/(label+".png"))
        checks.append(label)
        print("PASS", label, flush=True)

    def start(title):
        dialog.get_by_label("취합명", exact=True).fill(title)
        dialog.get_by_label("제출 기한", exact=True).fill("2027-04-30")
        btn(dialog, "취합 시작").click()
        expect(total).to_have_text("0/47", timeout=120000)
        with site.db() as db:
            rows = db.execute("""SELECT t.name,t.doc,t.link_seed,t.applied FROM hwpx_targets t
                JOIN hwpx_collections c ON t.collection=c.id WHERE c.title=? ORDER BY t.ordinal""",(title,)).fetchall()
        assert [r["name"] for r in rows] == names
        assert all(r["doc"] and r["link_seed"] and not r["applied"] for r in rows)
        assert len({r["link_seed"] for r in rows})==47
        return {r["doc"] for r in rows}

    def new():
        btn(page,"자료 취합").click()
        btn(dialog,"새 한글 서식으로 요청하기").click()

    new()
    expect(dialog.locator("input:visible,textarea:visible")).to_have_count(0)
    shot("16-pick")
    with page.expect_file_chooser() as picker:
        btn(dialog,"기기에서 선택").click()
    picker.value.set_files(out/form)
    if "--agent-directory" in sys.argv:
        from galpi_directory_browser import select_directory
        select_directory(page, site, out, dialog, field)
    else:
        page.evaluate("(s)=>navigator.clipboard.writeText(s)", "기관명\n"+"\n".join(names))
        field.focus()
        page.keyboard.press("Control+v")
        expect(modal).to_contain_text("대상 47곳")
        expect(page.get_by_role("dialog")).to_have_count(1)
        btn(modal,"취합 작성으로 돌아가기").click()
        expect(field).to_have_value("")
        table = "번호\t기관명\t담당자\t이메일\n"+"\n".join(
            f"{i}\t{name}\t담당\t{email}" for i,(name,email) in enumerate((*AGENCIES,AGENCIES[0]),1))
        page.evaluate("(s)=>navigator.clipboard.writeText(s)",table)
        field.focus()
        page.keyboard.press("Control+v")
        expect(modal).to_contain_text("중복 1개 제외")
        shot("01-sheet")
        btn(modal,"명단 가져오기").click()
    expect(field).to_have_value("\n".join(names))
    expect(field).not_to_be_visible()
    expect(btn(dialog,"취합 시작")).to_be_disabled()
    shot("02-ready")
    page.set_viewport_size({"width":390,"height":844})
    expect(btn(dialog,"취합 시작")).to_be_in_viewport(ratio=1)
    assert dialog.evaluate("el=>el.scrollWidth<=el.clientWidth")
    shot("16-ready-mobile")
    page.set_viewport_size({"width":1366,"height":768})
    dialog.locator(".roster-summary").click()
    expect(field).to_be_visible()
    expect(field).to_have_value("\n".join(names))
    btn(dialog,"명단 접기").click()
    expect(field).not_to_be_visible()
    first = start("교육 조사 1차")
    shot("16-board")
    links = dialog.locator(".collection-links")
    if links.get_attribute("open") is None:
        links.locator("summary").click()
    btn(dialog,"기관명·메일·링크 복사").click()
    expect(dialog).to_contain_text("링크 47개를 복사했습니다.")
    lines=page.evaluate("navigator.clipboard.readText()").splitlines()
    assert len(lines)==47 and all(line.startswith(name+"\t"+address+"\t") for line,(name,address) in zip(lines,AGENCIES))
    shot("03-sheet-board")
    if dispatch is not None:
        from galpi_dispatch_browser import verify as send
        return send(page, site, out, lines, dispatch, first)
    btn(dialog,"닫기").click()

    btn(page,"자료 취합").click()
    btn(dialog,"이전 취합의 명단·서식으로 새로 시작").click()
    reuse=page.get_by_role("region",name="이전 취합에서 가져오기")
    reuse.locator(".collection-job").filter(has_text="교육 조사 1차").click()
    reuse.get_by_role("checkbox").uncheck()
    btn(reuse,"명단만 가져오기").click()
    expect(field).to_have_value("\n".join(names))
    expect(btn(dialog,"취합 시작")).to_be_disabled()
    expect(btn(dialog,"주소 제외")).to_have_count(0)
    btn(dialog,"닫기").click()
    page.locator("#chat-sidebar .new-chat").click()
    page.get_by_role("combobox", name="대화 모델").select_option("luna")
    model.replies=[action("prepare_collection","again",title="",deadline="금요일",names=[],count=0,
                          mail=False,report=False,roster_change="replace",roster_source="previous"),
                   "이전 취합을 골라 주세요."]
    page.get_by_label("메시지", exact=True).fill("지난번 교육 조사와 같은 명단과 서식으로 금요일까지 받아 줘")
    btn(page,"전송").click()
    btn(page,"취합 내용 확인").click()
    reuse=page.get_by_role("region",name="이전 취합에서 가져오기")
    reuse.locator(".collection-job").filter(has_text="교육 조사 1차").click()
    expect(reuse).to_contain_text("대상 47곳")
    shot("04-reuse")
    btn(reuse,"명단과 원본 서식 가져오기").click()
    expect(field).to_have_value("\n".join(names))
    second=start("교육 조사 2차")
    assert first.isdisjoint(second)
    shot("05-repeat-board")
    btn(dialog,"닫기").click()

    page.set_viewport_size({"width":390,"height":844})
    btn(page,"대화 목록").click()
    new()
    with page.expect_file_chooser() as picker:
        btn(dialog,"기기에서 선택").click()
    picker.value.set_files(out/form)
    btn(dialog,"공문·명단에서 가져오기").click()
    with page.expect_file_chooser() as picker:
        btn(modal,"공문·명단 HWPX 선택").click()
    picker.value.set_files(out/"letter.hwpx")
    expect(modal).to_contain_text("대상 47곳")
    shot("06-letter")
    btn(modal,"명단 가져오기").click()
    expect(field).to_have_value("\n".join(names))
    third=start("교육 조사 3차")
    assert third.isdisjoint(first|second)
    shot("07-mobile-board")
    (out/"results.json").write_text(json.dumps(dict(checks=checks,unique_documents=len(first|second|third))))
