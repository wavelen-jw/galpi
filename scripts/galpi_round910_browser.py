"""Round 9/10. Disposable member and local model only."""
from playwright.sync_api import expect

from scripts.galpi_studio_sharing_browser import btn, signup


def verify(p, code, out, luna):
    p.set_default_timeout(7500)
    signup(p, code, "qa910@example.org", "가상 담당자")
    try:
        p.set_viewport_size(dict(width=640, height=360))
        send = btn(p, "전송")
        chips = p.locator(".quick-actions button")
        expect(chips.last).to_be_visible()
        for state in ("first", "normal"):
            p.wait_for_timeout(350)
            p.screenshot(path=out/f"landscape-{state}.png")
            footer = p.locator(".bottom-note").bounding_box()["y"]
            visible = [b.evaluate("""e=>{
              const r=e.getBoundingClientRect();
              return [r.bottom,e.contains(document.elementFromPoint(r.x+r.width/2,r.bottom-2))]
            }""") for b in [send, *chips.all()]]
            print("QA9", state, footer, visible)
            assert all(hit and bottom <= footer + 1 for bottom, hit in visible)
            if state == "first":
                p.locator(".privacy-first button").click()
        p.set_viewport_size(dict(width=1280, height=712))
        identity = p.locator("#chat-sidebar .identity")
        identity.click()
        btn(p, "개인화").click()
        dialog = p.get_by_role("dialog", name="개인화")
        add = dialog.locator("#memory-new")
        add.click()
        field = dialog.locator(".preference-form textarea")
        field.fill("임시 선호")
        field.press("Escape")
        expect(add).to_be_focused(timeout=3000)
        p.keyboard.press("Escape")
        expect(identity).to_be_focused()
        print("PASS QA9 preference escape x2")
        msg = p.get_by_label("메시지", exact=True)
        msg.fill("임시 질문 보호")
        btn(p.locator("#chat-sidebar"), "문서함").click()
        btn(p, "지원 형식").click()
        expect(p.locator("dialog.desk-formats")).to_be_visible()
        p.go_back()
        expect(p.locator("dialog.desk-formats")).to_have_count(0, timeout=3500)
        expect(p.locator("#library")).to_be_visible()
        p.go_back()
        expect(p.locator("#library")).to_be_hidden(timeout=3500)
        expect(msg).to_have_value("임시 질문 보호")
        print("PASS QA10 nested back and unsent text")
        p.set_viewport_size(dict(width=375,height=812))
        btn(p, "대화 목록").click()
        btn(p.locator("#chat-sidebar"), "업무도구").click()
        market = p.locator("dialog.tool-market")
        expect(market).to_be_visible()
        p.go_back()
        expect(market).to_be_hidden(timeout=3500)
        expect(msg).to_have_value("임시 질문 보호")
        print("PASS QA10 mobile market back")
        p.set_viewport_size(dict(width=1280,height=712))
        msg.fill("행사 장소 확인")
        luna.replies = ["이번 행사는 **솔바람누리관**에서 진행합니다."]
        send.click()
        expect(p.locator("article .markdown")).to_contain_text("솔바람누리관", timeout=25000)
        btn(p,"대화 검색").click()
        p.locator("#chat-search").fill("솔바람누리관")
        expect(p.locator(".search-row mark")).to_have_text("솔바람누리관")
        p.locator("#chat-search").press("Enter")
        expect(p.locator(".chat-search")).to_have_count(0)
        row = p.locator("#chat-sidebar .chat-row").filter(has_text="행사 장소").locator("..")
        for value in ("true","false"):
            row.hover()
            row.locator(".row-pin").click()
            expect(row.locator(".row-pin")).to_have_attribute("aria-pressed", value)
        row.hover()
        row.locator(".row-more").click()
        p.once("dialog",lambda d:d.accept())
        btn(p,"대화 삭제").click()
        expect(row).to_have_count(0)
        identity.click()
        btn(p,"휴지통").click()
        trash = p.get_by_role("dialog", name="휴지통")
        btn(trash.locator(".trash-row").filter(has_text="행사 장소"),"복구").click()
        p.keyboard.press("Escape")
        expect(row).to_be_visible()
        print("PASS QA9 message search, pin/unpin, trash and restore")
        tab = p.context.new_page()
        assert tab.goto("https://galpi.test/404").status == 404
        expect(tab.get_by_role("link", name="온AI 홈으로 돌아가기")).to_be_visible(timeout=3500)
        tab.close()
        for key in ("join", "invite"):
            tab = p.context.new_page()
            tab.goto(f"https://galpi.test/#{key}=invalid")
            tab.get_by_role("link", name="온AI 홈으로 돌아가기").click(timeout=5000)
            expect(tab.locator("#chat-sidebar")).to_be_visible(timeout=5000)
            tab.close()
        print("PASS QA9 signed-in invalid join and invite")
    finally:
        p.screenshot(path=out/"last910.png")
