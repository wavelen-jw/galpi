"""Exercise account-level mixed sidebar pins with real HWPX saves."""
from playwright.sync_api import expect
from galpi.backend.store import uid, now
from scripts.galpi_studio_sharing_browser import signup, btn


def verify(p, code, out, site, save_doc):
    p.set_default_timeout(9000)
    signup(p, code, "pins@example.org", "시험 담당")
    with site.work.state.store.db() as db:
        owner = db.execute("SELECT id FROM users WHERE id LIKE '@account-%'").fetchone()[0]
        db.execute("INSERT INTO chats VALUES(?,?,?,?,?)", (uid("C"), owner, "기획 회의", None, now()))
    p.reload()
    rows = p.locator('.thread-item[data-group="pinned"]')
    titles = rows.locator(".chat-row")
    def move(i, j, y):
        with p.expect_response(lambda r:r.url.endswith("/work/sidebar") and r.request.method=="POST") as req:
            rows.nth(i).drag_to(rows.nth(j), target_position={"x":40,"y":y})
        assert req.value.ok, req.value.status
    try:
        p.locator('.thread-item').filter(has_text="기획 회의").hover()
        btn(p,"기획 회의 고정").click()
        expect(titles).to_have_text(["기획 회의"])
        p.get_by_text("한글문서 편집",exact=True).first.click()
        btn(p,"새 빈 문서로 시작하기").click()
        expect(p.locator(".doc-selection strong")).to_contain_text("편집 중",timeout=45000)
        save_doc(p,"회의 결과")
        editor = p.locator(".editor-status")
        expect(editor).to_contain_text("회의 결과.hwpx")
        pin=editor.locator(".document-pin")
        pin.click()
        expect(pin).to_have_attribute("aria-pressed","true")
        p.screenshot(path=out/"editor.png")
        pin.click()
        expect(pin).to_have_attribute("aria-pressed","false")
        btn(p,"문서 닫기").click()
        p.locator(".library-trigger").first.click()
        card=p.locator(".document-tile").filter(has_text="회의 결과.hwpx").locator(".document-pin").first
        card.click()
        expect(card).to_have_attribute("aria-pressed","true")
        p.screenshot(path=out/"card.png")
        btn(p,"목록").click()
        expect(card).to_have_attribute("aria-pressed","true")
        p.screenshot(path=out/"list.png")
        card.click()
        expect(card).to_have_attribute("aria-pressed","false")
        card.click()
        expect(titles).to_have_text(["회의 결과.hwpx","기획 회의"])
        print("PASS editor and library toggle")
        move(0,1,29)
        expect(titles).to_have_text(["기획 회의","회의 결과.hwpx"])
        p.reload()
        expect(titles).to_have_text(["기획 회의","회의 결과.hwpx"])
        p.screenshot(path=out/"order.png")
        move(0,1,29)
        expect(titles).to_have_text(["회의 결과.hwpx","기획 회의"])
        p.reload()
        expect(titles).to_have_text(["회의 결과.hwpx","기획 회의"])
        expect(p.locator('.thread-item[data-group="recent"].recent-file')).to_have_count(0)
        print("PASS mixed drag both directions and reload")
        titles.first.click()
        expect(editor).to_contain_text("회의 결과.hwpx",timeout=45000)
        expect(pin).to_have_attribute("aria-pressed","true")
        print("PASS open pinned document")
        btn(p,"문서 닫기").click()
        rows.first.hover()
        btn(p,"회의 결과.hwpx 고정 해제").click()
        expect(titles).to_have_text(["기획 회의"])
        p.reload()
        expect(titles).to_have_text(["기획 회의"])
        print("PASS sidebar unpin")
        p.locator(".library-trigger").first.click()
        p.get_by_label("업무공간 파일 첨부", exact=True).set_input_files(
            {"name":"일반자료.txt", "mimeType":"text/plain", "buffer":"일반 문서".encode()})
        txt=p.locator(".document-tile").filter(has_text="일반자료.txt").first
        expect(txt).to_be_visible(timeout=20000)
        expect(txt.locator(".document-pin")).to_have_count(0)
        expect(card).to_be_visible()
        expect(card).to_have_attribute("aria-pressed","false")
        expect(titles).to_have_text(["기획 회의"])
        p.wait_for_load_state("networkidle")
        p.screenshot(path=out/"formats.png")
        print("PASS HWPX pin only, TXT visible in library")
    except Exception:
        p.screenshot(path=out/"failure.png")
        raise
