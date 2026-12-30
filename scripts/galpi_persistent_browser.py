"""Isolated --persistent-link [--renew] [--download-during-edit] Chrome regression."""

import hashlib
import json
import re
import secrets
import sys
import time
import zipfile
from urllib.parse import urlsplit

from playwright.sync_api import expect

from galpi_panel_181 import explicit_room_status, room_row, sync
from galpi_panel_browser import btn, find, text as document_text, title
from galpi_file_menu_check import check_frame_policy, check_guest_commands


def leases(site):
    with site.db() as db:
        member = {row[0]: row[1] for row in db.execute("SELECT sid,expires FROM team_panels")}
        guest = {}
        for row in db.execute("SELECT value FROM settings WHERE name LIKE 'galpi.guest.%'"):
            record = json.loads(row[0])
            assert record["expires"] is None
            guest.update((sid, m["until"]) for sid, m in record["sessions"].items())
        return member, guest


def check_renewal(site):
    """Advance the renewal window only. Verify the actual host and persisted leases."""
    from galpi import team_link

    original = team_link.REFRESH_WINDOW_SECONDS
    before = leases(site)
    assert tuple(map(len, before)) == (2, 1)
    try:
        team_link.REFRESH_WINDOW_SECONDS = 3599
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            after = leases(site)
            counts = tuple(
                sum(new.get(k, 0) > expiry for k, expiry in old.items())
                for old, new in zip(before, after, strict=True)
            )
            if counts == (2, 1):
                print("PASS host session renewal persisted for both members and the guest")
                return
            time.sleep(0.25)
        raise AssertionError(("renewed member and guest counts", counts))
    finally:
        team_link.REFRESH_WINDOW_SECONDS = original


def edit_across_expiry(site, participants):
    """Opt-in, real elapsed time. Keep the standard leases and same three tabs."""
    before = leases(site)
    assert tuple(map(len, before)) == (2, 1)
    start = time.monotonic()
    tokens = []
    for i in range(62):
        page, frame = participants[i % len(participants)]
        remaining = start + 60 * i - time.monotonic()
        if remaining > 0:
            page.wait_for_timeout(remaining * 1000)
        title(page, frame)
        token = f"Q{i:02}x"
        page.keyboard.type(token, delay=35)
        for tab, view in participants:
            find(tab, view, token)
        tokens.append(token)
        if not i % 10 or i == 61:
            print("soak synchronized", i + 1, "elapsed", round(time.monotonic()-start, 1), flush=True)
    now = time.time() * 1000
    for old, new in zip(before, leases(site), strict=True):
        assert set(old) == set(new)
        assert all(expiry < now < new[sid] for sid, expiry in old.items())
    print("PASS all three original leases renewed under normal timing after explicit edits")
    return tokens


def download_during_edit(tab, dialog, name, participants, out):
    """Delay delivery of a real saved version while the guest edits the live draft."""
    token = "DuringDownload"
    denied = []

    def observe(response):
        if response.status in (401, 403):
            denied.append(response.status)

    pages = [tab, *(page for page, _ in participants)]
    for page in pages:
        page.on("response", observe)
    try:
        # Save the first guest edit so the downloaded file has a positive marker.
        with tab.expect_response(lambda r: "action=save" in r.url) as saved:
            btn(dialog, "버전 저장").click()
        assert saved.value.ok
        receive = btn(dialog, name + " 저장본 다운로드")
        expect(receive).to_have_attribute("title", "최신 저장본 v2 다운로드")

        # Chrome owns the local *.galpi.test mapping and authenticated request.
        # Hold the native response before Teams reads it, without a second GET.
        tab.evaluate(r"""() => {
            const original = window.fetch;
            window.fetch = async (...args) => {
                const response = await original.apply(window, args);
                const url = new URL(response.url);
                if (url.origin === location.origin && /\/docs\/[^/]+\/[^/]+\/download$/.test(url.pathname)) {
                    window.fetch = original;
                    await new Promise(resolve => { window.releaseSavedVersion = resolve; });
                }
                return response;
            };
        }""")
        with tab.expect_download(timeout=40000) as download:
            with tab.expect_response(lambda r: urlsplit(r.url).path.endswith("/download")) as received:
                receive.click()
            response = received.value
            assert response.ok, response.status
            tab.wait_for_function("typeof window.releaseSavedVersion === 'function'")
            guest, frame = participants[-1]
            title(guest, frame)
            guest.keyboard.type(token, delay=35)
            for page, view in participants:
                find(page, view, token)
            tab.bring_to_front()
            tab.evaluate("window.releaseSavedVersion()")

        path = out / "download-before-edit.hwpx"
        download.value.save_as(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == hashlib.sha256(response.body()).hexdigest()
        with zipfile.ZipFile(path) as doc:
            assert doc.testzip() is None
            text = doc.read("Contents/section0.xml")
            assert text.count(b"GuestDraft") == 1 and token.encode() not in text
        for page, _ in participants:
            status = page.locator(".editor-status:visible")
            expect(status).to_contain_text("동기화됨", timeout=10000)
            expect(status).not_to_contain_text("권한")
        assert not denied, denied
        print("PASS downloaded v2 unchanged while guest edit reached both members", digest, flush=True)
        return token
    finally:
        for page in pages:
            page.remove_listener("response", observe)
        tab.close()


def verify_persistent_link(browser, host, code, site, out, watch, renew):
    startup = "--startup" in sys.argv
    engines = []

    def page():
        ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1340, "height": 860})
        ctx.on("page", watch)
        if startup:
            # Record only timestamps and public engine counts, never room URLs.
            ctx.add_init_script("""if(location.pathname==='/ai/live/'){
              window.firstLiveSocket=0;
              window.WebSocket=new Proxy(window.WebSocket,{construct(target,args){
                if(!window.firstLiveSocket)window.firstLiveSocket=performance.now();
                return Reflect.construct(target,args);
              }});
            }""")
            ctx.on("request", lambda r: engines.append(True)
                   if urlsplit(r.url).path.endswith("-rhwp_bg.wasm") else None)
        return ctx.new_page()

    def account(email, name, password=None):
        p = page()
        p.goto(host + "/")
        p.get_by_role("link", name="로그인" if password else "회원가입", exact=True).click()
        p.locator("#account-email").fill(email)
        if password:
            p.locator("#account-password").fill(password)
            btn(p, "로그인").click()
        else:
            p.locator("#account-name").fill(name)
            p.locator("#signup-code").fill(code)
            btn(p, "가입하고 비밀번호 받기").click()
            password = p.locator("#issued-password").input_value()
            btn(p, "보관했어요. 시작하기").click()
        expect(p.locator("#chat-sidebar .identity")).to_contain_text(name)
        return p, password

    def editor(p):
        expect(p.locator(".editor-status:visible")).to_contain_text("동기화됨", timeout=25000)
        frame = p.frame_locator('iframe[title="온편집 공동편집"]')
        check_frame_policy(frame)
        return frame

    def create(name, password=""):
        a.bring_to_front()
        btn(a, "함께 쓰기").click()
        d = a.get_by_role("dialog", name="함께 쓰기", exact=True)
        btn(d, "새 문서").click()
        d.get_by_label("문서 제목").fill(name)
        if password:
            d.get_by_label("입장 암호 설정").check()
            d.get_by_label("입장 암호", exact=True).fill(password)
        btn(d, "게스트 참여 링크 만들기").click()
        url = d.get_by_label("함께 쓰기 초대 링크").input_value()
        assert url.startswith(host + "/#join=")
        expect(d).to_contain_text("종료")
        d.screenshot(path=out / (name + "-invite.png"), mask=[d.get_by_label("함께 쓰기 초대 링크")])
        btn(d, "문서 열기").click()
        return url, editor(a)

    def join(p, url, guest=False, password=""):
        p.bring_to_front()
        p.goto("about:blank")
        p.goto(url, wait_until="domcontentloaded")
        expect(btn(p, "참여하기")).to_be_visible()
        if guest:
            p.get_by_label("이름", exact=True).fill("참여자")
        else:
            expect(p.get_by_label("이름", exact=True)).to_have_count(0)
        if password:
            field = p.get_by_label("입장 암호", exact=True)
            field.fill("incorrect")
            btn(p, "참여하기").click()
            expect(p.get_by_role("alert")).to_contain_text("암호")
            expect(p.locator("iframe")).to_have_count(0)
            field.fill(password)
        else:
            expect(p.get_by_label("입장 암호", exact=True)).to_have_count(0)
        btn(p, "참여하기").click()
        frame = editor(p)
        if guest:
            expect(p.locator(".guest-editor")).to_be_visible()
            expect(btn(p, "업무공간")).to_have_count(0)
        expect(btn(p, "함께 쓰기 링크")).to_have_count(0)
        return frame

    def inbox(p, side):
        p.bring_to_front()
        btn(p, "업무공간").click()
        d = p.get_by_role("dialog", name="업무공간", exact=True)
        btn(d, "공유 문서함").click()
        btn(d, side).click()
        return d

    def manage(name, *, as_member=False):
        tab = (b if as_member else a).context.new_page()
        tab.goto(host + "/")
        d = inbox(tab, "공유받음" if as_member else "내가 공유함")
        btn(d, name + " 상세 보기").click()
        expect(btn(d, "문서 관리")).to_be_enabled()
        return tab, d

    def finish(name, *, as_member=False):
        tab, d = manage(name, as_member=as_member)
        if not as_member:
            heading = d.locator(".team-title").filter(has_text=name)
            if heading.get_attribute("aria-expanded") == "false":
                heading.click()
            expect(d).to_contain_text("시작자나 관리자가 종료할 때까지")
        btn(d, "문서 관리").click()
        with tab.expect_response(lambda r: "action=end" in r.url) as ended:
            btn(d, "저장하고 모두의 편집 종료").click()
            btn(tab, "저장 후 편집 종료").click()
        assert ended.value.ok
        expect(btn(d, "문서 관리")).to_have_count(0)
        return tab, d

    def denied(p, url):
        p.goto("about:blank")
        p.goto(url, wait_until="domcontentloaded")
        expect(p.get_by_role("alert")).to_contain_text(re.compile("해제|종료|유효하지"))
        expect(btn(p, "참여하기")).to_have_count(0)
        expect(p.locator("iframe")).to_have_count(0)

    def no_recent(p, name):
        p.goto("about:blank")
        p.goto(host + "/")
        with p.expect_response(
            lambda r: urlsplit(r.url).path.endswith("/teams/link-documents") and r.request.method == "GET"
        ) as recent:
            btn(p, "함께 쓰기").click()
        assert recent.value.ok and all(item["doc"]["name"] != name for item in recent.value.json()["items"])
        expect(btn(p, name + " 다시 열기")).to_have_count(0)
        p.keyboard.press("Escape")

    a, _ = account("a@example.org", "김하늘")
    if startup:
        a.bring_to_front()
        idle = a.locator('iframe[title="온편집 공동편집"][hidden][inert]')
        expect(idle).to_have_count(1, timeout=20000)
        frame = idle.element_handle().content_frame()
        frame.wait_for_selector("#pages svg", state="attached", timeout=20000)
        assert frame.evaluate("()=>!performance.getEntriesByType('resource').some("
                              "r=>/[/]r[/]|[/]link[/]open/.test(new URL(r.name).pathname))")
        with site.db() as db:
            assert not db.execute("SELECT 1 FROM team_panels").fetchone()
            assert not db.execute("SELECT 1 FROM team_entries").fetchone()
            assert not db.execute("SELECT 1 FROM team_rooms").fetchone()
        if site.team_link.shared_core:
            assert len(engines) == 1, "personal standby and live frame fetched the same engine twice"
            print("PASS personal standby then live startup transferred one verified engine")
        print("PASS idle blank frame created without any admission, room or document")
        idle_handle = idle.element_handle()
    b, login = account("b@example.org", "이강민")
    g = page()
    if startup:
        reads = []

        def focused(request):
            url = urlsplit(request.url)
            if "/teams/" in url.path and "focus=" in url.query:
                reads.append(True)

        for participant in (a, b):
            participant.on("request", focused)
    name = "지속참여.hwpx"
    password = secrets.token_urlsafe(12)
    url, fa = create(name, password)
    if startup:
        assert idle_handle.evaluate("el=>el.isConnected&&!el.hidden&&!el.inert")
        assert idle_handle.content_frame() is frame
        print("PASS adopted the existing blank frame without a second navigation")
        # Pause the real editor boot. Membership and room preparation may run now,
        # but neither the editor cookie nor the document may be redeemed yet.
        held = []
        redeemed = []

        def capture(request):
            if urlsplit(request.url).path.endswith(("/link/open", "/shared/redeem")):
                redeemed.append(1)

        b.bring_to_front()
        b.goto("about:blank")
        b.route("**/ai/live/assets/*-workspace-startup-*.js", lambda r: held.append(r), times=1)
        b.on("request", capture)
        b.goto(url, wait_until="domcontentloaded")
        b.get_by_label("입장 암호", exact=True).fill(password)
        with b.expect_response(lambda r: urlsplit(r.url).path.endswith("/panel/join")) as preparing:
            btn(b, "참여하기").click()
        assert preparing.value.ok
        expect(b.locator(".shared-pane .joint-close")).to_be_enabled()
        # Server admission and the iframe boot in parallel. A fast admission
        # can complete before Playwright has dispatched the intercepted script.
        deadline = time.monotonic() + 5
        if not held:
            print("join response preceded the browser's startup script interception")
        while not held and not redeemed and time.monotonic() < deadline:
            b.wait_for_timeout(20)
        assert len(held) == 1 and not redeemed, (len(held), len(redeemed))
        with b.expect_response(lambda r: urlsplit(r.url).path.endswith("/panel/leave")) as leaving:
            b.locator(".shared-pane .joint-close").click()
        assert leaving.value.ok and not redeemed
        # Reverse the race. The editor is already ready, but the browser has
        # not received the server's successful approval. Closing must release
        # only this seat when the delayed response eventually arrives.
        b.goto("about:blank")
        b.goto(url, wait_until="domcontentloaded")
        b.get_by_label("입장 암호", exact=True).fill(password)
        b.evaluate("""() => {
          const original=window.fetch;
          window.fetch=async (...args)=>{
            const res=await original.apply(window,args);
            if(new URL(res.url).pathname.endsWith('/panel/join')){
              window.fetch=original;
              window.granted=res.ok;
              await new Promise(resolve=>{window.releaseGrant=resolve});
            }
            return res;
          };
        }""")
        btn(b, "참여하기").click()
        expect(b.locator(".shared-pane .editor-status")).to_contain_text("입장 권한 확인 중")
        close = b.locator(".shared-pane .joint-close")
        expect(close).to_be_enabled()
        b.wait_for_function("window.granted === true")
        assert not redeemed
        close.click()
        expect(b.locator(".shared-pane")).to_have_count(0)
        with b.expect_response(lambda r: urlsplit(r.url).path.endswith("/panel/leave")) as leaving:
            b.evaluate("() => window.releaseGrant()")
        assert leaving.value.ok and not redeemed
        print("PASS close while approval pending releases the delayed grant without opening a document")
        b.remove_listener("request", capture)
        with site.db() as db:
            assert db.execute("SELECT count(*) FROM team_entries").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM team_panels").fetchone()[0] == 1
        print("PASS join overlaps real boot, early close retires unused admission without redemption")
    fb = join(b, url, password=password)
    if startup:
        for participant in (a, b):
            participant.remove_listener("request", focused)
        assert not reads, "redundant team read on new or invited document"
        print("PASS opened new and accepted documents without an extra team listing")
    fg = join(g, url, guest=True, password=password)
    if startup:
        for label, view in (("owner", fa), ("member", fb), ("guest", fg)):
            timing = view.locator("body").evaluate("""()=>{
              const redeem=performance.getEntriesByType("resource")
                .filter(t=>new URL(t.name).pathname.endsWith("/shared/redeem"));
              return [redeem.length,window.firstLiveSocket,redeem[0]?.responseEnd,
                !!document.head.querySelector('meta[name="onedit-live-transport"]')];
            }""")
            count, socket, received, opted_in = timing
            parallel = site.team_link.parallel_redeem and label != "guest"
            assert count == 1 and socket > 0 and received > 0, (label, timing)
            assert opted_in == parallel and (socket < received) == parallel, (label, timing)
            print("PASS transport", label, "parallel" if parallel else "sequential",
                  "socket minus receipt ms", round(socket-received, 1))
    room = room_row(site.team_link)
    assert sync(explicit_room_status(site.team_link, room))["closed"] is False
    if renew:
        check_renewal(site)
        assert sync(explicit_room_status(site.team_link, room))["closed"] is False
    check_guest_commands(g, fg)
    find(a, fa, "GuestDraft")
    find(b, fb, "GuestDraft")
    g.screenshot(path=out / "guest.png")
    print("PASS two signed-in accounts and guest, password rejection, guest edit and sync")

    if "--same-position" in sys.argv:
        participants = [(a, fa), (b, fb), (g, fg)]
        expect(btn(g, "공유 문서 의견")).to_have_count(0)
        for p, frame in participants:
            title(p, frame)
        for _, frame in participants:
            expect(frame.locator("#co-peers span:visible")).to_have_count(2, timeout=12000)
        g.screenshot(path=out / "same-cursors.png")
        # Key events in separate tabs. Do not wait for a peer ack before typing.
        for (p, _), symbol in zip(participants, "甲乙丙"):
            p.keyboard.insert_text(symbol)
        for p, frame in participants:
            for symbol in "甲乙丙":
                find(p, frame, symbol)
        marks = [re.findall("[甲乙丙]", document_text(frame)) for _, frame in participants]
        assert all(m == marks[0] and len(m) == 3 for m in marks), marks
        g.screenshot(path=out / "same-result.png")
        print("PASS 3 simultaneous inputs at the same caret, 2 peer labels in each, common order", marks[0])

    tokens = []
    if "--download-during-edit" in sys.argv:
        tab, dialog = manage(name)
        tokens.append(download_during_edit(tab, dialog, name, [(a, fa), (b, fb), (g, fg)], out))
    if "--lease-soak" in sys.argv:
        assert not renew, "real-time lease test cannot use the accelerated renewal window"
        tokens.extend(edit_across_expiry(site, [(a, fa), (b, fb), (g, fg)]))

    a.bring_to_front()
    btn(a, "함께 쓰기 링크").click()
    btn(a, "링크 해제").click()
    expect(a.get_by_role("dialog")).to_contain_text("해제했습니다")
    expect(a.get_by_role("dialog")).to_contain_text("현재 사용 중인 초대 링크가 없습니다")
    expect(btn(a, "이강민님 참여 해제")).to_be_visible()
    a.get_by_role("dialog").screenshot(path=out / "members-after-revoke.png")
    a.keyboard.press("Escape")
    expect(g.get_by_role("status")).not_to_have_text("동기화됨", timeout=10000)
    denied(g, url)
    title(b, fb)
    b.keyboard.type("MemberDraft")
    find(a, fa, "MemberDraft")
    b.context.close()

    # Neither the invitation nor any browser state from first participation is available.
    b, _ = account("b@example.org", "이강민", login)
    assert not urlsplit(b.url).fragment.startswith("join=")
    d = inbox(b, "공유받음")
    expect(btn(d, name + " 다시 열기")).to_be_visible()
    expect(d.locator(".inbox-row")).to_have_count(0)
    field = d.get_by_role("searchbox", name="공유받은 문서·폴더 검색")
    field.fill("없는제목")
    expect(btn(d, name + " 다시 열기")).to_have_count(0)
    field.fill("지속참여")
    expect(btn(d, name + " 다시 열기")).to_be_visible()
    field.fill("김하늘")
    expect(btn(d, name + " 다시 열기")).to_contain_text("김하늘")
    field.clear()
    print("PASS received document search filters by file name and inviter")
    d.screenshot(path=out / "member-inbox.png")
    btn(d, name + " 다시 열기").click()
    fb = editor(b)
    find(b, fb, "MemberDraft")
    find(b, fb, "GuestDraft")
    if tokens:
        find(b, fb, tokens[0])
    b.screenshot(path=out / "member-rejoined.png")
    print("PASS link revoked, guest blocked, member returns via inbox in a fresh login")

    a.bring_to_front()
    btn(a, "함께 쓰기 링크").click()
    a.get_by_label("입장 방식").select_option("open")
    btn(a, "링크 만들기").click()
    second_url = a.get_by_label("함께 쓰기 초대 링크").input_value()
    assert second_url.startswith(host + "/#join=") and second_url != url
    invitation = a.get_by_role("dialog", name="함께 쓰기 링크")
    btn(invitation, "게스트 링크 재발급").click()
    invitation.get_by_label("입장 방식").select_option("protected")
    btn(invitation, "취소").click()
    assert invitation.get_by_label("함께 쓰기 초대 링크").input_value() == second_url
    btn(invitation, "게스트 링크 재발급").click()
    expect(invitation.get_by_label("입장 방식")).to_have_value("open")
    btn(invitation, "링크 새로 만들기").click()
    previous = second_url
    second_url = invitation.get_by_label("함께 쓰기 초대 링크").input_value()
    assert second_url != previous
    a.keyboard.press("Escape")
    denied(g, previous)
    print("PASS guest link replacement cancellation, new link and previous guest link refusal")
    # A blocked module cannot be replayed as a transient asset failure.
    blocked = page()
    blocked.bring_to_front()
    attempts = []

    def forbidden(route):
        attempts.append("blocked")
        route.fulfill(status=403, body="Denied", content_type="text/plain")

    blocked.route("**/ai/live/assets/*-workspace-startup-*.js", forbidden)
    blocked.on("request", lambda r: attempts.append("redeem") if urlsplit(r.url).path.endswith("/shared/redeem") else None)
    blocked.goto(second_url, wait_until="domcontentloaded")
    blocked.get_by_label("이름", exact=True).fill("테스트")
    btn(blocked, "참여하기").click()
    expect(blocked.get_by_role("status")).to_contain_text("승인이 거절", timeout=15000)
    expect(blocked.locator("iframe")).to_have_count(0)
    expect(btn(blocked, "다시 참여")).to_be_visible()
    assert attempts == ["blocked"]
    blocked.context.close()
    print("PASS startup denied without retry or proof redemption")

    # Inject a transient failure in the verified entry module. A retry must
    # reload only the blank frame, never resubmit an invitation or a grant.
    g.context.close()
    g = page()
    verdict = []
    admitted = []

    def unavailable(route):
        verdict.append(503)
        route.fulfill(status=503, body="Unavailable", content_type="text/plain")

    g.route("**/ai/live/assets/*-workspace-startup-*.js", unavailable, times=1)
    g.on("request", lambda r: admitted.append(1) if urlsplit(r.url).path.endswith("/shared/redeem") else None)
    started = time.monotonic()
    fg = join(g, second_url, guest=True)
    assert verdict == [503] and admitted == [1] and time.monotonic() - started < 45
    print("PASS transient startup failure recovered with one admission", round(time.monotonic()-started, 2))
    find(g, fg, "MemberDraft")
    if tokens:
        find(g, fg, tokens[0])
        find(g, fg, tokens[-1])
    tab, d = finish(name)
    expect(g.get_by_role("status")).not_to_have_text("동기화됨", timeout=10000)
    expect(b.locator(".shared-pane .editor-status")).not_to_contain_text("동기화됨", timeout=10000)
    with tab.expect_download() as download:
        btn(d, name + " 저장본 다운로드").click()
    with zipfile.ZipFile(download.value.path()) as doc:
        assert doc.testzip() is None
        text = doc.read("Contents/section0.xml")
        assert text.count(b"GuestDraft") == text.count(b"MemberDraft") == 1
        if "--same-position" in sys.argv:
            assert all(text.count(symbol.encode()) == 1 for symbol in "甲乙丙")
        if tokens:
            assert all(text.count(token.encode()) == 1 for token in tokens)
            if "--download-during-edit" in sys.argv:
                download.value.save_as(out / "download-after-end.hwpx")
                print("PASS final download after re-entry", hashlib.sha256(download.value.path().read_bytes()).hexdigest())
            print("PASS all", len(tokens), "edits retained exactly once after revocation and re-entry")
    tab.screenshot(path=out / "ended-saved.png")
    if not tokens:
        heading = d.locator(".team-title").filter(has_text=name)
        if heading.get_attribute("aria-expanded") == "false":
            heading.click()
        history = d.locator(".team-history")
        expect(history.locator("summary")).to_have_text("버전 기록 2개")
        if not history.evaluate("el=>el.open"):
            history.locator("summary").click()
        with tab.expect_download() as original:
            btn(d, "v1 원본 다운로드").click()
        btn(d, "v1 새 버전으로 복원").click()
        expect(history.locator("summary")).to_have_text("버전 기록 3개")
        with tab.expect_download() as restored:
            btn(d, name + " 저장본 다운로드").click()
        assert restored.value.path().read_bytes() == original.value.path().read_bytes()
        tab.screenshot(path=out / "restored-v3.png")
        print("PASS restored v1 as v3 after closing room, identical downloaded bytes",flush=True)
    tab.close()
    denied(g, second_url)
    denied(b, second_url)
    no_recent(b, name)
    print("PASS manual end persisted edits once, ended both sessions and blocked re-entry")

    # Start a second room and prove that explicit file membership survives termination.
    a.goto(host + "/")
    other = "지정초대.hwpx"
    third_url, _ = create(other)
    tab, d = manage(other)
    btn(d, "구성원 1 · 초대").click()
    d.get_by_label("이름 또는 이메일").fill("b@example.org")
    btn(d, "파일에 초대").click()
    expect(d.locator(".team-member").filter(has_text="이강민")).to_be_visible()
    tab.close()
    b.bring_to_front()
    b.reload()
    btn(b, "공유 초대 1건 보기").click()
    btn(b, "수락").click()
    expect(btn(b, "공동편집")).to_be_visible()
    join(b, third_url)
    tab, _ = finish(other)
    tab.close()
    b.goto("about:blank")
    b.goto(host + "/")
    d = inbox(b, "공유받음")
    expect(d.locator(".team-list-row")).to_have_count(1)
    expect(d.locator(".team-list-row")).to_contain_text(other)
    expect(d).not_to_contain_text(name)
    btn(d, other + " 상세 보기").click()
    expect(btn(d, "공동편집")).to_be_enabled()
    d.screenshot(path=out / "retained-file-access.png")
    print("PASS pre-existing file grant survives manual end, no unrelated document access")
    btn(d, "공동편집").click()
    fb = editor(b)
    title(b, fb)
    b.keyboard.type("EditorStarted")
    find(b, fb, "EditorStarted")
    tab, d = finish(other, as_member=True)
    with tab.expect_download() as download:
        btn(d, other + " 저장본 다운로드").click()
    with zipfile.ZipFile(download.value.path()) as doc:
        assert b"EditorStarted" in doc.read("Contents/section0.xml")
    tab.close()
    print("PASS a non-owner editor can end their own new room and save edits")

    # Close every editor, restart the isolated Onedit process, then re-enter
    # without the original link. Explicit per-member removal is independent.
    a.goto("about:blank")
    a.goto(host + "/")
    last = "개별참여.hwpx"
    last_url, fa = create(last)
    fb = join(b, last_url)
    title(b, fb)
    b.keyboard.type("RetainedDraft")
    find(a, fa, "RetainedDraft")
    for p in (a, b):
        p.goto("about:blank")
    site.restart()
    b.goto(host + "/")
    btn(b, "함께 쓰기").click()
    btn(b, last + " 다시 열기").click()
    fb = editor(b)
    find(b, fb, "RetainedDraft")
    fg = join(g, last_url, guest=True)
    find(g, fg, "RetainedDraft")
    a.goto(host + "/")
    a.bring_to_front()
    btn(a, "함께 쓰기").click()
    a.locator(".coauthor .move-to").filter(has_text=last).click()
    fa = editor(a)
    find(a, fa, "RetainedDraft")
    print("PASS all tabs closed, Onedit restarted, draft and original guest link retained")

    btn(a, "함께 쓰기 링크").click()
    btn(a, "이강민님 참여 해제").click()
    expect(a.get_by_role("dialog")).to_contain_text("참여를 해제했습니다")
    a.keyboard.press("Escape")
    expect(b.locator(".shared-pane .editor-status")).not_to_contain_text("동기화됨", timeout=10000)
    no_recent(b, last)
    b.goto("about:blank")
    b.goto(last_url)
    btn(b, "참여하기").click()
    expect(b.get_by_role("alert")).to_be_visible()
    expect(b.locator(".shared-pane")).to_have_count(0)
    title(g, fg)
    g.keyboard.type("StillActive")
    find(a, fa, "StillActive")
    tab, _ = finish(last)
    tab.close()
    print("PASS removed member blocked even with link, independent guest still synchronized")
