"""Signed-in chat, document citations and discovery. Local synthetic fixtures only."""
import json

from playwright.sync_api import expect
from galpi.backend import runs
from galpi.backend.store import uid, now
from scripts.galpi_studio_sharing_browser import signup, btn
from galpi.onedit.reading import render


def verify(p, code, out, site, luna):
    p.set_default_timeout(6500)
    signup(p, code, "alerts@example.org", "시험 사용자")
    p.on("response",lambda r:print(r.status,r.url.split("/")[-1]) if "/references/" in r.url or r.status>=400 else None)
    try:
        msg=p.get_by_label("메시지",exact=True)
        with site.work.state.store.db() as db:
            owner, epoch = db.execute("SELECT id,epoch FROM users WHERE id LIKE '@account-%'").fetchone()
            # Simulate a pre-rollout account and a completed task in another conversation.
            from galpi.experience import _key
            db.execute("DELETE FROM settings WHERE name=?",(_key(owner.removeprefix("@account-")),))
            cid, tid = uid("C"), uid("T")
            db.execute("INSERT INTO chats VALUES(?,?,?,?,?)",(cid,owner,"검토 자료 정리",tid,now()))
            db.execute("""INSERT INTO turns(id,owner,parent,question,answer,status,attachments,epoch,provider,created,workspace)
                          VALUES(?,?,null,?,?,'completed','[]',?,?,?,'')""",
                       (tid,owner,"정리","정리 완료",epoch,luna.key+"/history=1/web=0",now()))
            runs.watch(db, owner, cid, tid, None)
        p.reload()
        expect(btn(p,"온AI 체험하기 예시")).to_be_visible()
        bell=p.locator(".desk-alert:visible").first
        expect(bell.locator("b")).to_have_text("1")
        p.mouse.move(1,1)
        p.screenshot(path=out/"home.png")
        bell.click()
        alerts=p.locator("dialog.alert-center")
        expect(alerts).to_contain_text("검토 자료 정리")
        p.screenshot(path=out/"alerts.png")
        btn(alerts,"모두 읽음").click()
        expect(alerts).not_to_contain_text("검토 자료 정리")
        p.keyboard.press("Escape")
        p.reload()
        expect(bell).to_be_visible()
        expect(bell.locator("b")).to_have_count(0)
        print("PASS existing member, task count, mark all, reload")
        p.set_viewport_size(dict(width=375,height=812))
        btn(p,"문안 검토").click()
        expect(msg).to_have_value("아래 문안에서 모호한 표현이나 앞뒤가 맞지 않는 내용을 찾아 수정 전후를 비교해 줘.\n\n")
        expect(btn(p,"전송")).to_be_in_viewport()
        for width in (320,375,640):
            p.set_viewport_size(dict(width=width,height=812 if width!=640 else 360))
            expect(btn(p,"전송")).to_be_in_viewport()
            toolbar=p.locator(".toolbar.direct").first
            assert toolbar.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            assert abs(btn(p,"첨부").bounding_box()["y"]-btn(p,"전송").bounding_box()["y"])<10
            p.screenshot(path=out/f"mobile-{width}.png")
        msg.fill("")
        p.set_viewport_size(dict(width=1280,height=712))
        body="\n\n".join("가상 문단 "+str(i)+" 도서관 시범 운영 자료" for i in range(1,6))
        p.locator('input[type=file][multiple]').first.set_input_files({"name":"도서관.hwpx","mimeType":"application/octet-stream","buffer":render(body)})
        expect(p.locator(".uploads")).to_contain_text("도서관.hwpx",timeout=20000)
        msg.fill("이문서에 적힌 도서관 계획을 요약해 줘.")
        luna.replies=["도서관 [S1] 시범 운영 [S2] [S3] [S4] [S5] [S6]"]
        btn(p,"전송").click()
        expect(p.locator("article .markdown")).to_contain_text("시범 운영",timeout=30000)
        with site.work.state.store.db() as db:
            owner,refs=db.execute("SELECT owner,refs FROM turns ORDER BY created DESC LIMIT 1").fetchone()
            print("refs", [r["location"] for r in json.loads(refs)])
            db.execute("UPDATE sources SET approved=1 WHERE owner=?", (owner,))
            site.work.state.store.invalidate(db,owner)
        p.reload()
        p.locator(".inline-citation").first.click()
        expect(p.locator(".evidence pre")).to_contain_text("가상 문단",timeout=4000)
        p.screenshot(path=out/"source.png")
        p.keyboard.press("Escape")
        p.locator(".source-group summary").click()
        for i in range(1,6):
            p.locator(".source-group .ref").nth(i).click()
            expect(p.locator(".evidence pre")).to_contain_text("가상 문단 "+str(i),timeout=4000)
            p.keyboard.press("Escape")
        print("PASS reauthorized document and five passages")
        p.locator(".desk-alert:visible").first.click()
        expect(p.locator("dialog.alert-center")).to_be_visible()
        p.keyboard.press("Escape")
        btn(p, "첨부").click()
        expect(btn(p,"작성 스킬")).to_be_visible()
        expect(btn(p.locator(".attach-menu"),"파일 합치기")).to_be_visible()
        p.screenshot(path=out/"plus.png")
        btn(p,"작성 스킬").click()
        expect(p.locator("dialog.writing-panel")).to_be_visible()
        p.keyboard.press("Escape")
        for enabled in (False,True):
            btn(p.locator("#chat-sidebar"),"업무도구").click()
            p.get_by_label("업무도구 검색").fill("파일 합치기")
            switch=p.get_by_role("switch",name="파일 합치기 사용").first
            expect(switch).to_have_attribute("aria-checked",str(not enabled).lower())
            switch.click()
            print("switch",enabled)
            p.wait_for_timeout(600)
            p.screenshot(path=out/("on.png" if enabled else "off.png"))
            p.keyboard.press("Escape")
            btn(p,"첨부").click()
            menu=p.locator(".attach-menu")
            expect(btn(menu,"작성 스킬")).to_be_visible()
            p.wait_for_timeout(500)
            expect(btn(menu,"파일 합치기")).to_have_count(int(enabled))
            p.keyboard.press("Escape")
        print("PASS native registration and plus")
    finally:
        p.screenshot(path=out/"last.png")
