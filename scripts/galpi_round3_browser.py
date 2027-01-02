"""Isolated Chrome recovery and keyboard checks."""
from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import btn, signup


def verify(p, code, out):
    p.set_default_timeout(6500)
    try:
        for fragment in ("join", "invite"):
            tab = p.context.new_page()
            tab.goto("https://galpi.test/#" + fragment + "=invalid_token_test")
            tab.wait_for_timeout(650)
            home = tab.get_by_role("link", name="온AI 홈으로 돌아가기")
            print("R3", fragment, home.count())
            home.click()
            expect(tab.locator(".intro-nav")).to_be_visible()
            tab.close()
        tab = p.context.new_page()
        response = tab.goto("https://galpi.test/nonexistent-page-404")
        print("R3 404",response.status, response.headers.get("content-type"))
        assert response.status==404 and "온AI 홈으로 돌아가기" in tab.content()
        tab.close()
        signup(p, code, "qa3@example.org", "단풍 시험자")
        p.set_viewport_size(dict(width=768,height=1024))
        p.wait_for_timeout(450)
        expect(p.locator(".side-foot .identity")).not_to_be_visible()
        print("R3 sidebar", p.locator(".side-foot .identity").is_visible())
        p.set_viewport_size(dict(width=640,height=360))
        message = p.get_by_label("메시지", exact=True)
        message.fill("검토 요청")
        p.wait_for_timeout(450)
        send = btn(p, "전송")
        expect(send).to_be_in_viewport(ratio=1)
        send.click(trial=True)
        print("R3 send",send.bounding_box())
        p.screenshot(path=out/"compact.png")
        p.set_viewport_size(dict(width=1280,height=712))
        identity=p.locator(".side-foot .identity")
        identity.click()
        btn(p,"개인화").click()
        dialog=p.get_by_role("dialog",name="개인화")
        expect(dialog).to_be_visible()
        escaped = []
        for _ in range(25):
            p.keyboard.press("Tab")
            if not dialog.evaluate("d=>d.contains(document.activeElement)"):
                escaped.append(_)
        p.keyboard.press("Escape")
        p.wait_for_timeout(200)
        assert not escaped
        expect(identity).to_be_focused()
        print("R3 focus",escaped, identity.evaluate("e=>e===document.activeElement"))
        scope=p.locator(".scope-trigger")
        scope.click()
        p.keyboard.press("Escape")
        p.wait_for_timeout(180)
        expect(scope).to_have_attribute("aria-expanded","false")
        print("R3 scope",scope.get_attribute("aria-expanded"))
        message.fill("긴 초안\n"*18)
        p.set_viewport_size(dict(width=640,height=360))
        p.wait_for_timeout(300)
        p.screenshot(path=out/"long.png")
        p.set_viewport_size(dict(width=1280,height=712))
        send.click(trial=True)
        expect(scope).to_be_in_viewport(ratio=1)
        for name, selector in [("문서함","#library"),("업무도구","dialog.tool-market"),("문서 취합","dialog.collection"),("서식 채우기","dialog.form-agent")]:
            btn(p,name).click()
            view=p.locator(selector).first
            expect(view).to_be_visible()
            if name=="문서함":
                search=p.get_by_label("파일명 또는 본문 검색",exact=True)
                search.fill("없는문서xyz")
                expect(view).to_contain_text("일치하는 파일이 없습니다")
                expect(view).not_to_contain_text("공동작업 문서 검색 중")
                print("R3 search empty")
            p.wait_for_timeout(300)
            p.evaluate("history.back()")
            expect(view).to_be_hidden(timeout=3500)
            expect(message).to_have_value("긴 초안\n"*18)
            print("R3 back",name)
            p.wait_for_timeout(160)
        message.fill("")
        btn(p,"한글문서 편집").click()
        btn(p,"새 빈 문서로 시작하기").click()
        svg=p.frame_locator("iframe").locator("#pages svg").first
        expect(svg).to_be_visible(timeout=35000)
        p.wait_for_timeout(900)
        p.frame_locator("iframe").locator(".page").first.click(position=dict(x=145,y=220))
        p.keyboard.type("StayHere")
        p.wait_for_timeout(450)
        assert "StayHere" in "".join(svg.locator("text").all_text_contents())
        events=[]
        def dismiss(d):
            events.append(d.type)
            d.dismiss()
        p.on("dialog",dismiss)
        p.evaluate("setTimeout(()=>location.reload(),50)")
        p.wait_for_timeout(2200)
        print("R3 reload",events,svg.is_visible(),p.locator(".editor-status").all_text_contents())
        assert events == ["beforeunload"]
        assert "StayHere" in "".join(svg.locator("text").all_text_contents())
        p.screenshot(path=out/"reload.png")
        p.evaluate("history.back()")
        p.wait_for_timeout(700)
        assert events[-1]=="confirm" and svg.is_visible(), events
        assert "StayHere" in "".join(svg.locator("text").all_text_contents())
        print("R3 unsaved protected")
    except Exception:
        p.screenshot(path=out/"failure.png")
        raise
