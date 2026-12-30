"""Joined from galpi_teams_browser on the live-embed kit. No external provider."""

import re

from playwright.sync_api import expect


def btn(p, label):
    return p.get_by_role("button", name=label, exact=True)


def enter(p, viewer=False):
    p.bring_to_front()
    btn(p, "문서 열람" if viewer else "공동편집").click()
    stage = p.locator(".shared-pane")
    try:
        expect(stage.locator(".editor-status")).to_contain_text("동기화됨", timeout=24000)
    except AssertionError:
        print("screen", p.locator("body").inner_text()[-270:])
        raise
    assert len(p.context.pages) == 1
    return p.frame_locator('iframe[title="온편집 공동편집"]')


def title(p, frame):
    p.bring_to_front()
    frame.locator("#pages .page").first.click(position={"x": 135, "y": 133})
    p.keyboard.press("Control+Home")
    p.keyboard.press("Home")


def text(frame):
    return frame.locator("body").evaluate(
        "()=>JSON.stringify(window.studioNext.inspect().semantic)"
    )


def find(p, frame, token, ok=True):
    for _ in range(100):
        if (token in text(frame)) == ok:
            return
        p.wait_for_timeout(75)
    raise AssertionError((token, ok, text(frame)[:240]))


def check_participants(p, frame, out):
    """An unopened or dismissed directory must not cover the editor."""
    directory = frame.locator("#co-directory")
    page = frame.locator("#pages .page").first
    expect(page).to_be_visible()
    for width in (390, 1340, 1001, 1000, 900):
        p.set_viewport_size({"width": width, "height": 860})
        expect(p.locator(".shared-pane iframe")).to_have_js_property("clientWidth", width)
        expect(directory).to_be_hidden()
        frame.locator("#co-people").click()
        expect(directory).to_be_visible()
        expect(frame.locator("#co-sync-number")).to_be_hidden()
        expect(directory).to_contain_text("이름을 눌러 위치로 이동")
        rect = directory.bounding_box()
        assert rect
        p.screenshot(path=out / f"participants-{width}.png")
        p.keyboard.press("Escape")
        expect(directory).to_be_hidden()
        if width <= 1000:
            # Click the document inside the former popover, without forcing a hit.
            body = page.bounding_box()
            assert body
            x = max(rect["x"], body["x"]) + 12
            y = max(rect["y"], body["y"]) + 12
            assert x < rect["x"] + rect["width"] and y < rect["y"] + rect["height"]
            page.click(position={"x": x - body["x"], "y": y - body["y"]}, timeout=4000)
        print("PASS participant panel", width)


def verify(a, b, c, site, out):
    import sys
    a.add_init_script("""window.addEventListener('pagehide',()=>{window.exitStarted=true},{capture:true});""")
    if "--multi-entry" in sys.argv:
        personal = a.context.new_page()
        personal.goto(a.url, wait_until="domcontentloaded")
        btn(personal, "온편집 열기").click()
        expect(btn(personal, "저장")).to_be_enabled(timeout=45000)
        a.bring_to_front()
        joins = []
        a.on("request", lambda r: joins.append(1) if r.url.endswith("/panel/join") else None)
        a.route("**/ai/live/", lambda route: route.fulfill(
            content_type="text/html", body="<script>parent.postMessage({type:'galpi-denied'},'*')</script>"
        ), times=1)
        btn(a, "공동편집").click()
        btn(a, "다시 연결").click()
        expect(a.locator(".shared-pane .editor-status")).to_contain_text("동기화됨", timeout=60000)
        assert len(joins) == 1 and len(a.context.pages)==2
        print("PASS simulated bootstrap denial, one join with another editor tab",
              a.evaluate("performance.getEntriesByType('measure').filter(m=>m.name.startsWith('공동편집')).map(m=>[m.name,Math.round(m.duration)])"))
        personal.close()
        f = a.frame_locator('iframe[title="온편집 공동편집"]')
    else:
        f = enter(a)
    before = geometry(f)
    print("owner connected")
    if "--duplicate-read" in sys.argv:
        tab=a.context.new_page()
        tab.goto(a.url.split("#")[0])
        btn(tab,"업무공간").click()
        btn(tab.get_by_role("dialog"),"공유 문서함").click()
        tab.locator(".team-open").filter(has_text="행정혁신팀").click()
        btn(tab,"공동편집").click()
        btn(tab,"저장본 v1 읽기").click()
        expect(tab.get_by_text("v1 저장본 · 추출 본문",exact=True)).to_be_visible()
        expect(tab.locator(".shared-pane iframe")).to_have_count(0)
        expect(tab.locator(".team-text")).to_contain_text("시설팀")
        tab.close()
        a.bring_to_front()
        title(a,f)
        a.keyboard.type("Original25")
        find(a,f,"Original25")
        print("PASS duplicate saved preview and original tab editing")
        return
    if "--participants" in sys.argv:
        b.set_viewport_size({"width": 390, "height": 860})
        peer = enter(b)
        check_participants(b, peer, out)
        title(a, f)
        a.keyboard.press("End")
        b.bring_to_front()
        people = peer.locator("#co-people")
        directory = peer.locator("#co-directory")
        people.click()
        directory.locator('[title="편집 위치로 이동"]').first.click()
        expect(directory).to_be_hidden()
        people.click()
        directory.get_by_text("따라가기", exact=True).first.click()
        stop = peer.locator("#co-stop-follow")
        stop.click()
        expect(stop).to_be_hidden()
        print("PASS participant jump, follow and stop")
        return
    g = enter(b)
    print("editor connected")
    c.get_by_label("공유 문서함 새로고침").click()
    h = enter(c, True)
    print("reviewer connected")
    if "--menu" in sys.argv:
        h.get_by_text("파일",exact=True).first.click()
        entries=h.locator('[role="menuitem"]:visible').evaluate_all(
            "els=>els.map(e=>[e.querySelector('.menu-row-label')?.textContent || e.innerText,e.disabled])")
        print("viewer file menu",entries)
        c.screenshot(path=out/"viewer-menu.png")
        c.keyboard.press("Escape")
        assert ["저장하기",False] not in entries
        assert ["인쇄…",False] not in entries
        assert ["불러오기…",False] in entries
        h.locator("#host-open-button").click()
        dialog=c.get_by_role("dialog",name="불러오기",exact=True)
        expect(dialog).to_be_visible()
        btn(dialog,"닫기").click()
    assert not btn(c, "선택한 글로 대화").count() and not btn(c, "버전 저장").count()
    title(a, f)
    btn(a, "선택한 글로 대화").click()
    expect(a.locator(".shared-pane .editor-status")).to_contain_text("먼저 선택")
    title(a, f)
    if "--pending-exit" in sys.argv:
        f.locator("body").evaluate("""()=>{
          const send=WebSocket.prototype.send, held=[];
          WebSocket.prototype.send=function(data){held.push([this,data]);};
          window.resumeTestSocket=()=>{
            WebSocket.prototype.send=send;
            held.forEach(([socket,data])=>send.call(socket,data));
          };
        }""")
        a.keyboard.type("Alpha", delay=28)
        expect(a.locator(".shared-pane .editor-status")).to_contain_text("입력 동기화 중")
        expect(a.locator(".shared-pane .editor-status")).to_contain_text("전송 대기 4 · 응답 대기 1")
        expect(btn(a, "버전 저장")).to_be_disabled()
        with a.expect_download() as download:
            f.locator("#co-unsent").click()
        assert "Alpha" in download.value.path().read_text(encoding="utf8")
        print("PASS queued, awaiting acknowledgement and input backup")
        btn(a,"문서 닫기").click()
        expect(btn(a,"계속 편집")).to_be_visible()
        find(b,g,"Alpha",False)
        a.screenshot(path=out/"pending-exit.png")
        btn(a,"계속 편집").click()
        f.locator("body").evaluate("()=>window.resumeTestSocket()")
        print("PASS actual typing with delayed socket, pending exit protected")
    else:
        a.keyboard.type("Alpha", delay=28)
    expect(a.locator(".shared-pane .editor-status")).not_to_contain_text("먼저 선택")
    find(b, g, "Alpha")
    find(c, h, "Alpha")
    title(b, g)
    b.keyboard.press("End")
    b.keyboard.type("Beta", delay=28)
    find(a, f, "Beta")
    find(c, h, "Beta")
    title(c, h)
    c.keyboard.type("READONLY")
    c.wait_for_timeout(500)
    for p, frame in ((c, h), (a, f), (b, g)):
        find(p, frame, "READONLY", False)
    print("viewer keyboard writes blocked")
    a.screenshot(path=out / "pair.png")
    c.screenshot(path=out / "viewer.png")
    print("three views synchronized")
    expect(a.locator("#chat-workspace")).to_be_visible()
    btn(a, "문서만 보기").click()
    expect(a.locator("#chat-workspace")).to_be_hidden()
    btn(a, "분할 보기로 돌아가기").click()
    expect(a.locator("#chat-workspace")).to_be_visible()
    find(a, f, "Beta")
    btn(a, "편집창 접기").click()
    btn(a, "온편집 열기").click()
    find(a, f, "Beta")
    btn(c, "대화로 돌아가기").click()
    btn(c, "온편집 열기").click()
    find(c, h, "Beta")
    print("desktop/mobile hide and resume")
    title(b, g)
    b.keyboard.press("Control+z")
    find(a, f, "Beta", False)
    find(a, f, "Alpha")
    b.keyboard.press("Control+y")
    find(a, f, "Beta")
    print("Undo/Redo preserved peer")

    if "--peer-redo" in sys.argv:
        for i in range(2):
            title(b,g)
            b.keyboard.press("End")
            b.keyboard.insert_text("Redo"+str(i))
            find(a,f,"Redo"+str(i))
            b.keyboard.press("Control+z")
            find(a,f,"Redo"+str(i),False)
            title(a,f)
            if i:a.keyboard.press("ArrowDown")
            a.keyboard.insert_text("Peer"+str(i))
            find(b,g,"Peer"+str(i))
            b.bring_to_front()
            b.keyboard.press("Control+y")
            for p,frame in ((a,f),(b,g)):
                find(p,frame,"Peer"+str(i))
                find(p,frame,"Redo"+str(i))
            print("PASS Redo peer preserved",i)
        if "--redo-conflict" in sys.argv:
            title(b,g)
            b.keyboard.press("Shift+ArrowRight")
            b.keyboard.insert_text("SoloUndo")
            find(a,f,"SoloUndo")
            b.keyboard.press("Control+z")
            find(a,f,"SoloUndo",False)
            title(a,f)
            a.keyboard.press("Shift+ArrowRight")
            a.keyboard.insert_text("PeerGuard")
            find(b,g,"PeerGuard")
            b.bring_to_front()
            b.keyboard.press("Control+y")
            review=g.locator("#co-redo-review")
            expect(review).to_be_visible()
            values=review.locator("textarea").evaluate_all("els=>els.map(el=>el.value)")
            assert any("PeerGuard" in v for v in values) and any("SoloUndo" in v for v in values)
            btn(review,"닫기").click()
            for page,view in ((a,f),(b,g),(c,h)):
                find(page,view,"PeerGuard")
                find(page,view,"SoloUndo",False)
            print("PASS conflicting replacement blocked and compared")
            return
        title(a,f)
        for _ in range(3):a.keyboard.press("Shift+ArrowRight")
        btn(a,"선택한 글로 대화").click()
        msg=a.get_by_label("메시지",exact=True)
        msg.fill("QA28")
        btn(a,"선택 영역 해제").click()
        a.protect_private=True
        with a.expect_event("dialog",timeout=6000):msg.press("Enter")
        a.protect_private=False
        expect(msg).to_have_value("QA28")
        print("PASS cancelling a detached question retains input")
        btn(a,"문서 닫기").click()
        a.get_by_role("button",name="구성원",exact=False).click()
        def visible_docs():
            return b.evaluate("""async ()=>{
              const {workspace}=await (await fetch('/work/session')).json();
              const headers={'X-Galpi-Workspace':workspace};
              const result=await fetch('/work/luna/api/teams/search?q=공동작성',{headers});
              return (await result.json()).items;
            }""")
        hits=visible_docs()
        assert hits
        if "--pin-revoke" in sys.argv:
            device=b.context.browser.new_context(ignore_https_errors=True,storage_state=b.context.storage_state())
            tab=device.new_page()
            tab.goto(b.url.split("/work/")[0].split("?")[0],wait_until="domcontentloaded")
            rail=tab.locator("#chat-sidebar")
            btn(rail,"문서").click(timeout=8000)
            btn(rail,"공동작성.hwpx 고정").first.click(timeout=8000)
            expect(btn(rail,"공동작성.hwpx 고정 해제").first).to_be_visible()
            print("PASS second browser pinned shared doc")
            a.bring_to_front()
        print("before downgrade",b.evaluate("Date.now()"))
        if "--pending-role" in sys.argv:
            title(b,g)
            g.locator("body").evaluate("()=>{WebSocket.prototype.send=function(){};}")
            b.keyboard.insert_text("HeldRole")
            find(b,g,"HeldRole")
            print("pending",b.evaluate("Date.now()"))
            a.bring_to_front()
        a.get_by_label("이강민 권한").select_option("view")
        if "--pending-role" in sys.argv:
            expect(b.locator(".shared-pane .editor-status")).to_contain_text("입력 백업",timeout=20000)
            b.bring_to_front()
            # Playwright treats the inert body as inherited even for a modal.
            # Verify browser hit testing and use a real mouse click.
            target=g.locator("dialog:modal #co-unsent")
            expect(target).to_be_visible()
            assert target.evaluate("""el=>{const r=el.getBoundingClientRect();
                return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===el}""")
            rect=target.bounding_box()
            assert rect
            with b.expect_download() as backup:
                b.mouse.click(rect["x"]+rect["width"]/2,rect["y"]+rect["height"]/2)
            assert backup.value.path().read_text(encoding="utf-8-sig").splitlines()[1:]==["HeldRole"]
            print("PASS download while revoked", b.evaluate("Date.now()"))
            btn(b,"문서 닫기").click()
            if btn(b,"공유 문서함 새로고침").is_visible():
                btn(b,"공유 문서함 새로고침").click()
            enter(b,viewer=True)
        else:
            expect(b.locator(".shared-pane .editor-status")).to_contain_text("읽기 전용으로 변경되었습니다",timeout=20000)
        expect(btn(b,"버전 저장")).to_have_count(0)
        if "--pending-role" in sys.argv:
            find(c,h,"HeldRole",False)
            print("PASS untransmitted text absent after downgrade",b.evaluate("Date.now()"))
        btn(a.locator(".team-member").filter(has_text="이강민"),"내보내기").click()
        expect(b.locator(".shared-pane iframe")).to_have_count(0,timeout=12000)
        assert not visible_docs()
        if "--pin-revoke" in sys.argv:
            tab.bring_to_front()
            expect(rail.locator(".recent-file").filter(has_text="공동작성.hwpx")).to_have_count(0,timeout=66000)
            tab.reload()
            expect(btn(rail,"문서")).to_be_visible()
            expect(rail.locator(".recent-file").filter(has_text="공동작성.hwpx")).to_have_count(0)
            print("PASS revoked pin removed on return or periodic refresh and reload")
            device.close()
        statuses=b.evaluate("""async h=>{
            const {workspace}=await (await fetch('/work/session')).json();
            const headers={'X-Galpi-Workspace':workspace};
            const path='/work/luna/api/teams/'+h.team+'/docs/'+h.doc+'/'+h.source;
            return Promise.all(['/text','/download'].map(async suffix=>(await fetch(path+suffix,{headers})).status))
        }""", hits[0])
        assert all(s in (403,404) for s in statuses)
        print("PASS editor downgraded and removed",b.evaluate("Date.now()"),statuses)
        return
    if "--auth-expired" in sys.argv:
        if "--pending-auth" in sys.argv:
            title(b,g)
            g.locator("body").evaluate("()=>{WebSocket.prototype.send=function(){};}")
            b.keyboard.insert_text("HeldAuth")
            find(b,g,"HeldAuth")
        b.context.clear_cookies()
        a.bring_to_front()
        b.bring_to_front()
        expect(b.locator(".shared-pane .editor-status")).to_contain_text("로그인이 만료",timeout=10000)
        expect(b.locator(".shared-pane button[aria-label='버전 저장']:enabled")).to_have_count(0)
        expect(b.locator(".shared-pane .frame-stage")).to_have_attribute("inert","")
        if "--suspend" in sys.argv:
            expect(b.locator(".shared-pane .editor-status")).to_contain_text("전송 중지 · 대기",timeout=12000)
            print("PASS runtime suspend receipt")
        if "--pending-auth" in sys.argv:
            expect(b.locator(".shared-pane .editor-status")).to_contain_text("임시 보관됨")
            find(a,f,"HeldAuth",False)
            print("PASS outstanding edit backed up on expiry")
        print("PASS expired login visible, edit and save locked")
        if "--viewer-after-expiry" in sys.argv:
            b.context.add_cookies(c.context.cookies())
            btn(c,"문서 닫기").click()
            expect(c.locator(".shared-pane iframe")).to_have_count(0)
            b.reload(wait_until="domcontentloaded")
            expect(b.get_by_text("정수진",exact=True).first).to_be_visible()
            btn(b,"업무공간").click()
            btn(b.get_by_role("dialog"),"공유 문서함").click()
            if not btn(b,"문서 열람").is_visible():
                b.locator(".team-open").first.click()
            if not btn(b,"문서 열람").is_visible():
                b.get_by_text("공동작성.hwpx",exact=True).click()
            reopened=enter(b,viewer=True)
            find(b,reopened,"HeldAuth",False)
            find(a,f,"HeldAuth",False)
            expect(btn(b,"버전 저장")).to_have_count(0)
            print("PASS separate viewer session cannot replay previous writer input")
        return
    if "--overlap" in sys.argv:
        import zipfile
        from defusedxml import ElementTree as ET

        # Hold outbound frames long enough to make the two real keystrokes concurrent.
        tokens=["Alpha","Beta"]
        for i in range(2):
            title(a,f)
            f.locator("body").evaluate("""()=>{
              const send=WebSocket.prototype.send, held=[];
              WebSocket.prototype.send=function(data){held.push([this,data]);};
              window.flushPeer=()=>{WebSocket.prototype.send=send;held.forEach(([s,d])=>send.call(s,d));};
            }""")
            a.keyboard.insert_text("CX"+str(i))
            title(b,g)
            if i:
                b.keyboard.press("ArrowDown")
            b.keyboard.press("End")
            b.keyboard.insert_text("CY"+str(i))
            f.locator("body").evaluate("()=>window.flushPeer()")
            tokens.extend(["CX"+str(i),"CY"+str(i)])
            for p,frame in ((a,f),(b,g),(c,h)):
                for token in tokens:
                    find(p,frame,token)
            print("PASS overlap",i)
        a.bring_to_front()
        btn(a,"버전 저장").click()
        expect(a.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨",timeout=16000)
        btn(a,"문서 닫기").click()
        with a.expect_download() as download:
            btn(a,"공동작성.hwpx 저장본 다운로드").click()
        with zipfile.ZipFile(download.value.path()) as z:
            assert z.testzip() is None
            root=ET.fromstring(z.read("Contents/section0.xml"))
            paragraphs=["".join(n.itertext()) for n in root.iter() if n.tag.endswith("}p")]
            body="".join(root.itertext())
            assert all(body.count(token)==1 for token in tokens)
            assert any("CX0" in line and "CY0" in line for line in paragraphs)
            assert not any("CX1" in line and "CY1" in line for line in paragraphs)
        reopened=enter(a)
        for token in tokens:find(a,reopened,token)
        print("PASS v2 six unique markers in HWPX and reentry")
        return
    if "--qa27" in sys.argv:
        title(a,f)
        a.keyboard.type("FIRST29 LAST29 ")
        find(b,g,"LAST29")
        message=a.get_by_label("메시지",exact=True)
        for token,offset in (("FIRST29",0),("LAST29",8)):
            title(a,f)
            for _ in range(offset):
                a.keyboard.press("ArrowRight")
            for _ in token:
                a.keyboard.press("Shift+ArrowRight")
            btn(a,"선택한 글로 대화").click()
            expect(a.locator(".doc-selection p")).to_have_text(token)
            expect(btn(a.locator(".doc-selection"),"질문")).to_have_attribute("aria-pressed","true")
            if not offset:
                message.fill("이 문단의 끝에 있는 영문과 숫자로 된 식별자는 무엇인가요? 식별자만 답하고, 문단을 확인할 수 없으면 확인 불가라고 답하세요.")
        site.recorders[0].replies.append("LAST29")
        message.press("Enter")
        expect(a.locator("article .markdown").last).to_contain_text("LAST29",timeout=10000)
        expect(a.locator(".team-change")).to_have_count(0)
        find(b,g,"FIRST29 LAST29")
        print("PASS question after reselection, unchanged peer")
    if "--lost-send" in sys.argv or "--receipts" in sys.argv:
        return changes(a, b, c, f, g, h, site, out)
    if "--finish-race" in sys.argv:
        return finish_race(a, b, c, g, h, site, out)
    if "--join-only" in sys.argv:
        print("PASS P1")
        return
    if "--rich" in sys.argv:
        return rich(a, b, c, f, g, h, site, out)
    changes(a, b, c, f, g, h, site, out)
    btn(a, "문서 닫기").click()
    a.get_by_role("button", name="구성원", exact=False).click()
    if "--remove-editor" in sys.argv:
        member = a.locator(".team-member").filter(has_text="이강민")
        btn(member, "내보내기").click()
        expect(member).to_have_count(0)
    else:
        a.get_by_label("이강민 권한").select_option("view")
    if "--remove-editor" in sys.argv:
        expect(b.locator(".shared-pane .editor-status")).to_contain_text("권한 변경", timeout=8500)
        expect(b.locator(".shared-pane iframe")).to_have_count(0)
    else:
        expect(b.locator(".shared-pane .editor-status")).to_contain_text("읽기 전용으로 변경되었습니다", timeout=20000)
        expect(b.locator(".shared-pane iframe")).to_be_visible()
    expect(btn(b, "버전 저장")).to_have_count(0)
    print("role change confirmed, save access removed")
    saved(a, out, before)
    private_switch(a)
    print("PASS")


def changes(a, b, c, f, g, h, site, out):
    import json

    sent = []
    a.on(
        "request",
        lambda req: sent.append(1) if req.url.endswith("/shared/apply") else None,
    )
    recorder = site.recorders[0]

    def propose(original, result, cell=False):
        a.bring_to_front()
        if cell:
            page = f.locator("#pages .page").first
            box = page.bounding_box()
            # First data row, second column of this synthetic fixture at fit width.
            page.click(position={"x": box["width"] * 0.443, "y": box["height"] * 0.305})
            a.keyboard.press("Home")
        else:
            title(a, f)
        for _ in original:
            a.keyboard.press("Shift+ArrowRight")
        btn(a, "선택한 글로 대화").click()
        try:
            expect(a.locator(".doc-selection p")).to_have_text(original, timeout=4500)
            btn(a.locator(".doc-selection"),"수정").click()
            recorder.replies.append(result)
            chat = a.get_by_label("메시지", exact=True)
            chat.fill("이 부분만 더 간결하게 다듬어 줘.")
            chat.press("Enter")
            expect(a.locator(".team-change")).to_be_visible(timeout=8500)
        except AssertionError:
            print("current", a.locator("body").inner_text()[-420:])
            a.screenshot(path=out / "issue.png")
            raise
        assert a.locator(".team-change p").all_text_contents() == [original, result]
        raw = json.dumps(recorder.inputs[-1], ensure_ascii=False)
        assert original in raw and "current_document" in raw
        assert not any(
            key in raw
            for key in [
                "sessionProof",
                "sessionId",
                "targetId",
                "snapshotId",
                "operationId",
                "credential",
            ]
        )
        assert not btn(b, "적용").count() and not btn(c, "적용").count()
        find(b, g, result, False)

    import sys

    if "--receipts" in sys.argv:
        from galpi_panel_181 import receipts

        return receipts(a, b, f, g, site, out, propose)
    if "--lost-send" in sys.argv:
        import asyncio
        import httpx
        from starlette.exceptions import HTTPException

        count = len(recorder.inputs)
        propose("Alpha", "안건")
        # A delayed request reaches the relay after the iframe's four-second
        # deadline. Reconciliation must invalidate it, even after reapproval.
        http = site.team_link.http
        late = []

        async def slow_first(req):
            if req.url.path.endswith("/shared/apply") and not late:
                await req.body()
                late.append("delayed")
                await asyncio.sleep(6)
                try:
                    return await http(req)
                except HTTPException as e:
                    late.append(e.status_code)
                    raise
            return await http(req)

        site.team_link.http = slow_first
        btn(a, "적용").click()
        retry = btn(a, "다시 승인하고 적용")
        expect(retry).to_be_enabled(timeout=19000)
        assert a.locator(".team-change p").all_text_contents() == ["Alpha", "안건"]
        find(b, g, "Alpha")
        find(b, g, "안건", False)
        assert len(sent) == 1 and len(recorder.inputs) == count + 1
        a.screenshot(path=out / "renewed.png")
        retry.click()
        expect(a.locator(".team-change")).to_have_count(0, timeout=16000)
        find(b, g, "안건")
        find(c, h, "안건")
        for _ in range(100):
            if len(late) > 1:
                break
            a.wait_for_timeout(50)
        site.team_link.http = http
        assert late == ["delayed", 409]
        assert len(sent) == 2 and len(recorder.inputs) == count + 1
        print("PASS lost send, exact same answer, fresh review and explicit approval")

        # Lose the receipt after a real commit. Simulate delayed visibility on
        # the read paths, including a temporary outage on the first lookup.
        post = site.team_link.post
        writes, lookups = [], []

        async def delayed(path, *args, **kwargs):
            if path.endswith("/shared/operation"):
                return httpx.Response(200, json={"status": "unknown"})
            if path.endswith("/shared/lookup"):
                lookups.append(1)
                if len(lookups) == 1:
                    raise httpx.ReadTimeout("temporary")
            response = await post(path, *args, **kwargs)
            if path.endswith("/shared/apply"):
                assert response.is_success
                writes.append(1)
                return httpx.Response(502)
            return response

        propose("안건", "결재")
        site.team_link.post = delayed
        try:
            btn(a, "적용").click()
            expect(a.locator(".shared-pane .editor-status")).to_contain_text(
                "공동 문서에 반영됨", timeout=19000
            )
        finally:
            site.team_link.post = post
        assert len(writes) == 1 and len(lookups) == 2 and len(sent) == 3
        find(b, g, "결재")
        find(c, h, "결재")
        title(a, f)
        a.keyboard.press("Control+z")
        find(b, g, "안건")
        a.keyboard.press("Control+y")
        find(b, g, "결재")
        btn(a, "버전 저장").click()
        expect(a.locator(".shared-pane .editor-status")).to_contain_text(
            "v2 저장됨", timeout=18000
        )
        a.screenshot(path=out / "saved.png")
        print(
            "PASS committed with receipt loss, lookup retry, one write, undo/redo, save"
        )
        propose("결재", "취소예정")
        a.route("**/shared/apply", lambda route: route.abort("failed"), times=1)
        a.route("**/panel/reconcile", lambda route: route.abort("failed"), times=3)
        btn(a, "적용").click()
        expect(btn(a, "결과 확인")).to_be_enabled(timeout=18000)
        expect(btn(a, "버전 저장")).to_be_disabled()
        btn(a, "결과 확인").click()
        expect(retry).to_be_enabled(timeout=18000)
        btn(a, "취소").click()
        expect(btn(a, "버전 저장")).to_be_enabled()
        find(b, g, "결재")
        find(c, h, "취소예정", False)
        assert len(sent) == 4 and len(recorder.inputs) == count + 3
        print(
            "PASS unresolved while offline, manual recovery, cancellation without resend"
        )
        return

    propose("Alpha", "취소시험")
    a.screenshot(path=out / "review.png")
    btn(a, "취소").click()
    expect(a.locator(".team-change")).to_have_count(0)
    find(b, g, "Alpha")
    assert not sent
    print("proposed and cancelled, not broadcast")
    propose("Alpha", "시범")
    btn(a, "적용").click()
    find(b, g, "시범")
    find(c, h, "시범")
    find(b, g, "Beta")
    assert len(sent) == 1
    print("body applied once")
    title(a, f)
    a.keyboard.press("Control+z")
    find(b, g, "Alpha")
    find(b, g, "Beta")
    a.keyboard.press("Control+y")
    find(b, g, "시범")
    print("AI Undo/Redo")
    propose("안내문", "안내서", True)
    a.screenshot(path=out / "cell-review.png")
    # Inject loss only after the live server really commits the requested edit.
    import httpx

    post = site.team_link.post

    async def lose_response(path, *args, **kwargs):
        response = await post(path, *args, **kwargs)
        if path.endswith("/shared/apply") and response.status_code == 200:
            return httpx.Response(502)
        return response

    site.team_link.post = lose_response
    try:
        with a.expect_response(lambda r: r.url.endswith("/shared/operation")) as check:
            btn(a, "적용").click()
    finally:
        site.team_link.post = post
    assert check.value.json()["status"] == "committed"
    expect(a.locator(".team-change")).to_have_count(0)
    find(b, g, "안내서")
    find(c, h, "안내서")
    assert len(sent) == 2
    print("cell applied, lost response recovered by lookup, reviewer sees update")
    a.set_viewport_size({"width": 390, "height": 844})
    propose("시범", "미반영")
    a.screenshot(path=out / "mobile-review.png")
    title(b, g)
    b.keyboard.type("Z")
    find(a, f, "Z시범")
    # The Link server decides whether the pinned paragraph survived.
    btn(a, "적용").click()
    expect(a.locator(".team-change")).to_have_count(0)
    if btn(a, "미반영 요청 취소").count():
        expect(btn(a, "버전 저장")).to_be_disabled()
        btn(a, "미반영 요청 취소").click()
        expect(a.locator(".shared-pane .editor-status")).to_contain_text("미반영 확정")
    expect(a.locator(".shared-pane .editor-status")).to_contain_text("다시")
    a.screenshot(path=out / "stale.png")
    a.set_viewport_size({"width": 1340, "height": 860})
    find(b, g, "미반영", False)
    assert len(sent) in (2, 3)
    print("stale proposal not applied")
    # Reproduce a stale writer even when the normal peer refresh is active.
    b.route("**/panel/checkpoint", lambda route: route.fulfill(json={}))
    a.bring_to_front()
    btn(a, "버전 저장").click()
    expect(a.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨")
    a.screenshot(path=out / "saved.png")
    with a.expect_response(lambda r: "action=save" in r.url) as res:
        btn(a, "버전 저장").click()
    assert res.value.json()["number"] == 2
    print("idempotent version save")
    b.bring_to_front()
    with b.expect_response(lambda r: "action=save" in r.url) as outdated:
        btn(b, "버전 저장").click()
    assert outdated.value.status == 200 and outdated.value.json()["number"] == 2
    expect(b.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨")
    b.unroute("**/panel/checkpoint")
    print("peer save conflict resolved without overwriting")
    a.bring_to_front()


def geometry(frame):
    texts = frame.locator("#pages .page").first.locator("svg text")
    expect(texts.first).to_be_visible()
    return texts.evaluate_all("""items=>items.map(t=>{
        const r=t.getBoundingClientRect(), p=t.closest('.page').getBoundingClientRect();
        return [t.textContent, Math.round((r.left-p.left)/p.width*1000),
            Math.round((r.top-p.top)/p.height*1000)]
    })""")


def saved(a, out, before):
    import json
    import zipfile
    from defusedxml import ElementTree as ET

    a.get_by_role("button", name="구성원", exact=False).click()
    btn(a, "문서 관리").click()
    btn(a, "저장하고 모두의 편집 종료").click()
    btn(a, "저장 후 편집 종료").click()
    expect(btn(a, "버전 저장")).to_have_count(0)
    with a.expect_download() as download:
        btn(a, "공동작성.hwpx 저장본 다운로드").click()
    path = out / "공동작성-v2.hwpx"
    download.value.save_as(str(path))
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        data = z.read("Contents/section0.xml")
        root = ET.fromstring(data)
        content = "".join(root.itertext())
        assert all(
            s in content
            for s in ["Z시범", "Beta", "안내서", "시설팀", "장비 점검", "12월 21일"]
        )
        assert all(s not in content for s in ["취소시험", "미반영", "Alpha"])
    j = enter(a)
    for token in ("Z시범", "Beta", "안내서"):
        find(a, j, token)
    a.screenshot(path=out / "reopened.png")
    after = geometry(j)
    (out / "positions.json").write_text(json.dumps([before, after], ensure_ascii=False))
    check_copy(out, before, after)
    print("saved original reopened as new room")


def check_copy(out, before, after):
    """Read the two original archives without rewriting either document."""
    import hashlib
    import json
    import zipfile
    from defusedxml import ElementTree as ET

    def read(number):
        path = out / f"공동작성-v{number}.hwpx"
        with zipfile.ZipFile(path) as z:
            assert z.testzip() is None
            root = ET.fromstring(z.read("Contents/section0.xml"))
            assert len(root) == 7 and len(root.findall(".//{*}tc")) == 15
            return (
                root,
                hashlib.sha256(path.read_bytes()).hexdigest(),
                {n: hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist()},
            )

    first, src, original = read(1)
    last, dest, final = read(2)
    assert original.keys() == final.keys()
    changed = [n for n in original if original[n] != final[n]]
    assert set(changed) <= {"Contents/section0.xml", "Preview/PrvText.txt"}
    positions = []
    texts = []
    for idx, (p, q) in enumerate(zip(first.iter(), last.iter(), strict=True)):
        assert p.tag == q.tag and p.tail == q.tail
        if p.text != q.text:
            texts.append((p.text, q.text))
        for key in set(p.attrib) | set(q.attrib):
            if p.get(key) != q.get(key):
                assert key == "vertpos" and p.tag.endswith("}lineseg")
                positions.append([idx, p.get(key), q.get(key)])
    assert texts == [
        (None, "Z시범"),
        ("12월 주간업무계획", "12월 주간업무계획Beta"),
        ("안내문", "안내서"),
    ]

    # Compare all rendered labels after the edited title, including the table and last note.
    def body(items):
        return items[next(i for i, t in enumerate(items) if t[0] == "□") :]

    untouched = 0
    for u, v in zip(body(before), body(after), strict=True):
        if u[0] != v[0]:
            assert (u[0], v[0]) == ("문", "서")
        else:
            assert u == v
            untouched += 1
    (out / "preservation.json").write_text(
        json.dumps(
            dict(
                source=src,
                saved=dest,
                changed=changed,
                texts=texts,
                vertpos=positions,
                unchangedBodyGlyphs=untouched,
                cells=15,
                paragraphs=7,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


def private_switch(a):
    btn(a, "문서 닫기").click()
    expect(btn(a, "공동편집")).to_be_visible()
    a.keyboard.press("Escape")
    btn(a, "온편집 열기").click()
    expect(btn(a, "저장")).to_be_enabled(timeout=20000)
    blank = a.frame_locator("iframe").locator("#pages svg").first
    blank.click(position={"x": 140, "y": 130}, force=True)
    a.keyboard.type("Galpi memo")
    expect(a.locator(".editor-status")).to_contain_text("임시 저장됨", timeout=12000)
    btn(a, "편집창 접기").click()
    btn(a, "업무공간").click()
    btn(a.get_by_role("dialog"), "공유 문서함").click()
    a.get_by_text("행정혁신팀", exact=True).first.click()
    a.protect_private = True
    with a.expect_event("dialog"):
        btn(a, "공동편집").click()
    assert "임시본" in a.private_prompt
    a.protect_private = False
    assert not a.locator(".shared-pane").count()
    assert "Galpi" in "".join(blank.locator("text").all_text_contents())
    live = enter(a)
    find(a, live, "Z시범")
    find(a, live, "Galpi", False)
    print("private draft survives cancelled transition and is absent in shared room")


def rich(a, b, c, f, g, h, site, out):
    """Real input against the known team-v1 fixture. The chat provider is a recorder."""
    import json
    import sys

    recorder = site.recorders[0]
    sent = []
    a.on(
        "request", lambda r: sent.append(1) if r.url.endswith("/shared/apply") else None
    )

    def select(original):
        a.bring_to_front()
        a.keyboard.press("Home")
        for _ in original:
            a.keyboard.press("Shift+ArrowRight")
        btn(a, "선택한 글로 대화").click()
        expect(a.locator(".doc-selection p")).to_have_text(original)
        assert a.locator(".doc-selection p").inner_text().strip() == original

    def review(replacement, invalid=False):
        a.bring_to_front()
        btn(a.locator(".doc-selection"),"수정").click()
        recorder.replies.append(replacement)
        chat = a.get_by_label("메시지", exact=True)
        chat.fill("선택한 부분만 다듬고 문단 순서와 수를 유지해 줘.")
        chat.press("Enter")
        if invalid:
            expect(a.locator(".shared-pane .editor-status")).to_contain_text("문단 수")
            assert not a.locator(".team-change").count()
            return
        expect(a.locator(".team-change")).to_be_visible(timeout=10000)
        assert a.locator(".team-change p").last.text_content() == replacement
        expect(a.locator(".team-change")).to_contain_text("1쪽 → 1쪽")
        assert not btn(b, "적용").count() and not btn(c, "적용").count()
        raw = json.dumps(recorder.inputs[-1])
        assert "current_document" in raw and not any(
            s in raw
            for s in (
                "snapshotId",
                "targetId",
                "operationId",
                "credential",
                "sessionProof",
            )
        )

    def apply(token):
        a.bring_to_front()
        previous = len(sent)
        btn(a, "적용").dblclick()
        expect(a.locator(".team-change")).to_have_count(0)
        for p, frame in ((a, f), (b, g), (c, h)):
            find(p, frame, token)
        assert len(sent) == previous + 1

    def undo_redo(token, other):
        title(a, f)
        a.keyboard.press("Control+z")
        find(b, g, token, False)
        find(b, g, other)
        a.keyboard.press("Control+y")
        find(b, g, token)
        find(b, g, other)

    def point(x, y):
        a.bring_to_front()
        page = f.locator("#pages .page").first
        box = page.bounding_box()
        page.click(position={"x": box["width"] * x, "y": box["height"] * y})

    try:
        point(0.27, 0.204)
        select("지원대상")
        a.locator(".doc-selection").get_by_role("button", name="질문").click()
        recorder.replies.append("대상자 자격에 관한 문구입니다.")
        chat = a.get_by_label("메시지", exact=True)
        expect(chat).to_have_attribute("placeholder", "선택한 부분에서 무엇이 궁금하세요?")
        chat.fill("선택한 항목은 무슨 뜻인가요?")
        chat.press("Enter")
        expect(a.get_by_text("대상자 자격에 관한 문구입니다.", exact=True)).to_be_visible(timeout=15000)
        expect(a.locator(".doc-selection .selection-mode")).to_have_count(0)
        assert not sent and not a.locator(".team-change").count()
        payload = json.dumps(recorder.inputs[-1], ensure_ascii=False)
        assert "지원대상" in payload and "targetId" not in payload
        f.locator("body").evaluate("""body=>{
            new MutationObserver(()=>{
              const node=body.querySelector('#co-help');
              if(node&&!node.hidden&&node.textContent.includes('미확정 입력')){
                console.warn(window.exitStarted?'runtime-pagehide-warning':'runtime-disconnect-warning');
                requestAnimationFrame(()=>{
                  if(!window.exitStarted&&!node.hidden)console.warn('false-exit-warning');
                });
              }
            }).observe(body,{childList:true,subtree:true,attributes:true});
        }""")
        warnings = []
        a.on("console", lambda event: warnings.append(event.text) if event.text.endswith("warning") else None)
        btn(a, "문서 닫기").click()
        print("Onedit exit events", warnings, "apply", len(sent), flush=True)
        assert "false-exit-warning" not in warnings and not sent
        f = enter(a)
        expect(a.locator("#chat-workspace")).to_be_visible()
        print("PASS shared selection question, clean exit, return to team, no warning or apply")
        title(a, f)
        select("Alpha")
        title(b, g)
        b.keyboard.press("ArrowRight")
        b.keyboard.type("X")
        find(a, f, "AXlpha")
        count = len(recorder.inputs)
        a.bring_to_front()
        chat.fill("이 단어만 수정해 줘")
        chat.press("Enter")
        expect(a.locator(".doc-selection")).to_contain_text("다시 선택")
        assert len(recorder.inputs) == count and not sent
        btn(a, "선택 영역 해제").click()
        chat.fill("")
        b.bring_to_front()
        b.keyboard.press("Control+z")
        find(a, f, "Alpha")
        print("PASS changed selection stopped before sending text, peer undo restored original")
        point(0.27, 0.204)
        select("지원대상")
        title(b, g)
        b.keyboard.type("Q")
        find(a, f, "QAlpha")
        expect(a.locator(".doc-selection")).to_contain_text("선택 이후 변경 있음")
        review("신청대상")
        expect(a.locator(".team-change")).to_contain_text("공동 문서가 변경")
        title(b, g)
        b.keyboard.type("Y")
        find(a, f, "YQAlpha")
        a.screenshot(path=out / "rebase.png")
        apply("신청대상")
        undo_redo("신청대상", "YQAlpha")
        print(
            "peer title edits during compose and review retained, one apply, local history"
        )
        title(a, f)
        first, second = json.loads(text(f))["body"][:2]
        assert first["chars"][0]["bold"] != first["chars"][7]["bold"]
        original = first["text"] + "\n" + second["text"]
        select(original)
        review("한 문단", invalid=True)
        assert len(sent) == 1
        review(first["text"].replace("Alpha", "Gamma") + "\n□ 주요 운영 사항")
        a.screenshot(path=out / "rich.png")
        apply("주요 운영 사항")
        undo_redo("주요 운영 사항", "신청대상")
        head, next_p = json.loads(text(g))["body"][:2]
        assert (
            head["chars"] == first["chars"]
            and next_p["properties"] == second["properties"]
        )
        print("mixed body paragraphs preserved, refused LF mismatch, undo redo")
        point(0.443, 0.305)
        a.keyboard.press("End")
        a.keyboard.press("Enter")
        a.keyboard.type("ABC", delay=40)
        find(b, g, "ABC")
        a.keyboard.press("Home")
        a.keyboard.press("ArrowUp")
        select("안내문\nABC")
        review("안내서\nABCD")
        a.screenshot(path=out / "rich-cell.png")
        if "--recovery" in sys.argv:
            import httpx

            post = site.team_link.post

            async def lose_apply(path, *args, **kwargs):
                response = await post(path, *args, **kwargs)
                if path.endswith("/shared/apply") and response.is_success:
                    return httpx.Response(502)
                return response

            site.team_link.post = lose_apply
            try:
                apply("ABCD")
                expect(a.locator(".shared-pane .editor-status")).to_contain_text(
                    "공동 문서에 반영됨"
                )
            finally:
                site.team_link.post = post
        else:
            apply("ABCD")
        undo_redo("ABCD", "YQGamma")
        assert len(sent) == 3
        print("PASS P2 multiline cell, one apply per double click")
        if "--recovery" in sys.argv:
            recovery(a, b, c, f, g, h, site, out, select, review)
    except Exception:
        a.screenshot(path=out / "issue.png")
        print("last UI state", a.locator(".shared-pane .editor-status").all_inner_texts())
        raise


def recovery(a, b, c, f, g, h, site, out, select, review):
    import asyncio, hashlib, threading, zipfile
    from starlette.exceptions import HTTPException

    post = site.team_link.post
    captured = []
    release = threading.Event()

    async def interrupt(path, *args, **kwargs):
        response = await post(path, *args, **kwargs)
        if path.endswith("/shared/export"):
            captured.append(hashlib.sha256(response.content).hexdigest())
            if len(captured) == 1:
                raise HTTPException(503, "link_unavailable")
            for _ in range(500):
                if release.is_set():
                    break
                await asyncio.sleep(0.04)
            assert release.is_set()
        return response

    import sys

    hosted = "--host-save" in sys.argv
    requests = []
    if hosted:
        a.on(
            "request", lambda r: requests.append(1) if "action=save" in r.url else None
        )
        expect(h.locator("#save")).to_be_hidden()
        expect(f.locator("#save")).to_be_hidden()
        expect(btn(a, "버전 저장")).to_be_visible()
        title(c, h)
        c.keyboard.press("Control+s")
        c.wait_for_timeout(350)
        assert not btn(c, "버전 저장").count()
    site.team_link.post = interrupt
    try:
        a.bring_to_front()
        with a.expect_response(lambda r: "action=save" in r.url) as failed:
            btn(a, "버전 저장").click()
        assert failed.value.status == 503
        expect(a.locator(".shared-pane .editor-status")).to_contain_text("다시")
        a.screenshot(path=out / "save-failed.png")
        print("save failure confirmed")
        with a.expect_response(
            lambda r: "action=save" in r.url, timeout=30000
        ) as saved_n:
            if hosted:
                title(a, f)
                a.keyboard.press("Control+s")
            else:
                btn(a, "버전 저장").click()
            for _ in range(160):
                if len(captured) == 2:
                    break
                a.wait_for_timeout(50)
            assert len(captured) == 2
            title(b, g)
            b.keyboard.type("N")
            find(a, f, "NYQGamma")
            release.set()
        assert saved_n.value.json()["number"] == 2
        expect(a.locator(".shared-pane .editor-status")).to_contain_text("이후 변경 있음")
        a.screenshot(path=out / "race.png")
        if hosted:
            assert len(requests) == 2
            print(
                "PASS viewer save hidden, toolbar failed, shortcut v2, exactly 2 requests"
            )
        print("N saved v2, N+1 retained")
    finally:
        release.set()
        site.team_link.post = post

    title(a, f)
    select("NYQGamma")
    review("보류문구")
    site.restart()
    print("restarted workspace")
    a.reload(wait_until="domcontentloaded")

    def library():
        btn(a, "업무공간").click()
        btn(a.get_by_role("dialog"), "공유 문서함").click()
        a.get_by_text("행정혁신팀", exact=True).first.click()

    library()
    f = enter(a)
    with site.team_link.store.db() as db:
        assert not db.execute("SELECT 1 FROM team_unconfirmed").fetchone()
    print("no unresolved write after restart")
    for token in ("NYQGamma", "ABCD", "신청대상"):
        find(a, f, token)
    find(a, f, "보류문구", False)
    assert not btn(a, "적용").count()
    if hosted:
        expect(a.locator(".shared-pane .editor-status")).to_contain_text(
            "마지막 저장본 v2 · 이후 변경 있음"
        )
        title(a, f)
        a.keyboard.press("Control+s")
    else:
        btn(a, "버전 저장").click()
    expect(a.locator(".shared-pane .editor-status")).to_contain_text("v3 저장됨")
    if hosted:
        assert len(requests) == 3
    a.screenshot(path=out / "resumed.png")
    print("v3 after restart, pending review gone")
    btn(a, "문서 닫기").click()
    history = a.locator(".team-history")
    expect(history.locator("summary")).to_be_visible()
    if not history.evaluate("el => el.open"):
        history.locator("summary").click()
    expect(a.locator(".team-version").first).to_contain_text("한국시간")
    btn(a, "문서 관리").click()
    btn(a, "저장하고 모두의 편집 종료").click()
    btn(a, "저장 후 편집 종료").click()
    expect(btn(a, "버전 저장")).to_have_count(0)

    def download(number, contains):
        row = a.locator(".team-version").filter(has_text="v" + str(number))
        with a.expect_download() as dl:
            btn(row, f"v{number} 원본 다운로드").click()
        path = out / f"rich-v{number}.hwpx"
        dl.value.save_as(str(path))
        with zipfile.ZipFile(path) as z:
            assert z.testzip() is None
            from defusedxml import ElementTree as ET

            txt = "".join(ET.fromstring(z.read("Contents/section0.xml")).itertext())
            assert (
                ("NYQGamma" in txt) == contains
                and "YQGamma" in txt
                and "ABCD" in txt
                and "보류문구" not in txt
            )
        return hashlib.sha256(path.read_bytes()).hexdigest()

    prior = download(2, False)
    assert prior == captured[1] and prior != download(3, True)
    btn(a.locator(".team-version").filter(has_text="v2"), "v2 새 버전으로 복원").click()
    expect(a.get_by_text("저장본 v4", exact=False).first).to_be_visible()
    assert download(4, False) == prior
    a.screenshot(path=out / "restored.png")
    a.locator(".workspace-folder").filter(has_text="모든 파일").click()
    a.get_by_text("모든 파일", exact=True).first.click()
    a.get_by_label("파일명 또는 본문 검색", exact=True).fill("공동작성")
    hit = a.get_by_label("공유 문서 검색 결과").locator("button").first
    expect(hit).to_contain_text("v4")
    expect(hit).to_contain_text("본문 보기")
    expect(hit).to_contain_text("공동편집에서 글을 선택해 질문")
    expect(a.get_by_label("공유 문서 검색 결과")).to_contain_text("개인 0건 · 공유 1건")
    expect(a.get_by_text("일치하는 개인 파일이 없습니다")).to_have_count(0)
    expect(a.get_by_label("공유 문서 검색 결과")).to_contain_text("공유 1건")
    a.screenshot(path=out / "found.png")
    hit.click()
    btn(a, "v3 최신본과 비교").press("Enter")
    close_compare = btn(a, "v3 비교 닫기")
    expect(close_compare).to_have_attribute("aria-expanded", "true")
    close_compare.press("Space")
    expect(btn(a, "v3 최신본과 비교")).to_have_attribute("aria-expanded", "false")
    btn(a, "v3 최신본과 비교").click()
    expect(a.locator(".diff-before").first).to_contain_text("NYQGamma")
    expect(a.locator(".diff-after").first).to_contain_text("YQGamma")
    expect(a.locator(".diff-before").first).to_be_in_viewport()
    a.screenshot(path=out / "compared.png")
    print("PASS shared library search, reopen v4 and compare v3")
    btn(a, "v2 본문 보기").click()
    target = a.get_by_label("의견 대상 버전")
    version = target.input_value()
    a.get_by_label("검토 의견", exact=True).fill("이전 판본 의견")
    btn(a, "등록").click()
    expect(a.get_by_text("이전 판본 의견", exact=True)).to_be_visible()
    expect(a.get_by_text("미해결 의견 ·", exact=False).first).to_contain_text("v2 1개")
    expect(target).to_have_value(version)
    note=a.locator(".team-comment").filter(has_text="이전 판본 의견")
    btn(note,re.compile("^v2 의견 .* 해결$")).click()
    expect(note).to_contain_text("해결됨")
    btn(note,re.compile("^v2 의견 .* 다시 열기$")).click()
    expect(a.get_by_text("미해결 의견 ·", exact=False).first).to_contain_text("v2 1개")
    draft=a.get_by_label("검토 의견",exact=True)
    draft.fill("초안만 보관")
    btn(a,"v4 본문 보기").click()
    expect(draft).to_have_value("")
    btn(a,"v2 본문 보기").click()
    expect(draft).to_have_value("초안만 보관")
    draft.fill("")
    a.screenshot(path=out/"notes.png")
    print("PASS v2-only note count, resolve, reopen and independent draft")
    independent = enter(a)
    find(a, independent, "YQGamma")
    find(a, independent, "NYQGamma", False)
    find(a, independent, "ABCD")
    assert not btn(a, "적용").count()
    a.screenshot(path=out / "independent.png")
    print("PASS P3 restored v4 equals v2, v3 retained, independent reopen")


def finish_race(a, b, c, g, h, site, out):
    """Let the second editor type after the owner's snapshot, before the real finish."""
    import asyncio, threading

    btn(a, "문서 닫기").click()
    post = site.team_link.post
    from galpi_panel_181 import room_row, closed_checks, sync

    old = room_row(site.team_link)
    reached, release = threading.Event(), threading.Event()

    async def late_finish(path, *args, **kwargs):
        if path.endswith("/shared/finish"):
            reached.set()
            for _ in range(500):
                if release.is_set():
                    break
                await asyncio.sleep(0.04)
            assert release.is_set()
        return await post(path, *args, **kwargs)

    site.team_link.post = late_finish
    try:
        with a.expect_response(lambda r: "action=end" in r.url, timeout=30000) as end:
            btn(a, "문서 관리").click()
            btn(a, "저장하고 모두의 편집 종료").click()
            btn(a, "저장 후 편집 종료").click()
            for _ in range(240):
                if reached.is_set():
                    break
                a.wait_for_timeout(50)
            assert reached.is_set()
            title(b, g)
            b.keyboard.type("Late")
            find(c, h, "LateAlpha")
            release.set()
        assert end.value.status == 409
    finally:
        release.set()
        site.team_link.post = post
    a.bring_to_front()
    expect(a.get_by_text("저장본 v2", exact=False).first).to_be_visible()
    btn(a, "문서 관리").click()
    expect(btn(a, "저장하고 모두의 편집 종료")).to_be_enabled()
    a.screenshot(path=out / "finish-conflict.png")
    btn(a, "저장하고 모두의 편집 종료").click()
    btn(a, "저장 후 편집 종료").click()
    expect(btn(a, "저장하고 모두의 편집 종료")).to_have_count(0)
    expect(a.get_by_text("저장본 v3", exact=False).first).to_be_visible()
    new = enter(a)
    find(a, new, "LateAlpha")
    find(a, new, "Beta")
    print(
        "PASS P3 stale finish 409, explicit save-and-finish retained peer input in v3"
    )
    sync(closed_checks(site.team_link, old))
