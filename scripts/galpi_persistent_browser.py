"""Isolated Chrome regression for --persistent-link [--renew] in galpi_teams_browser.py."""

import json
import re
import secrets
import time
import zipfile
from urllib.parse import urlsplit

from playwright.sync_api import expect

from galpi_panel_181 import explicit_room_status, room_row, sync
from galpi_panel_browser import btn, find, title
from galpi_file_menu_check import check_frame_policy, check_guest_commands


def check_renewal(site):
    """Advance the renewal window only. Verify the actual host and persisted leases."""
    from galpi import team_link

    def leases():
        with site.db() as db:
            member = {row[0]: row[1] for row in db.execute("SELECT sid,expires FROM team_panels")}
            guest = {}
            for row in db.execute("SELECT value FROM settings WHERE name LIKE 'galpi.guest.%'"):
                record = json.loads(row[0])
                assert record["expires"] is None
                guest.update((sid, m["until"]) for sid, m in record["sessions"].items())
            return member, guest

    original = team_link.REFRESH_WINDOW_SECONDS
    before = leases()
    assert tuple(map(len, before)) == (2, 1)
    try:
        team_link.REFRESH_WINDOW_SECONDS = 3599
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            after = leases()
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


def verify_persistent_link(browser, host, code, site, out, watch, renew):
    def page():
        ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1340, "height": 860})
        ctx.on("page", watch)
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
        btn(d, "초대 링크 만들기").click()
        url = d.get_by_label("공동작성 초대 링크").input_value()
        assert url.startswith(host + "/#join=")
        expect(d).to_contain_text("종료")
        d.screenshot(path=out / (name + "-invite.png"), mask=[d.get_by_label("공동작성 초대 링크")])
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
        expect(btn(p, "공동작성 링크")).to_have_count(0)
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
    b, login = account("b@example.org", "이강민")
    g = page()
    name = "지속참여.hwpx"
    password = secrets.token_urlsafe(12)
    url, fa = create(name, password)
    fb = join(b, url, password=password)
    fg = join(g, url, guest=True, password=password)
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

    a.bring_to_front()
    btn(a, "공동작성 링크").click()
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
    b.screenshot(path=out / "member-rejoined.png")
    print("PASS link revoked, guest blocked, member returns via inbox in a fresh login")

    a.bring_to_front()
    btn(a, "공동작성 링크").click()
    a.get_by_label("입장 방식").select_option("open")
    btn(a, "링크 만들기").click()
    second_url = a.get_by_label("공동작성 초대 링크").input_value()
    assert second_url.startswith(host + "/#join=") and second_url != url
    a.keyboard.press("Escape")
    fg = join(g, second_url, guest=True)
    find(g, fg, "MemberDraft")
    tab, d = finish(name)
    expect(g.get_by_role("status")).not_to_have_text("동기화됨", timeout=10000)
    expect(b.locator(".shared-pane .editor-status")).not_to_contain_text("동기화됨", timeout=10000)
    with tab.expect_download() as download:
        btn(d, name + " 저장본 다운로드").click()
    with zipfile.ZipFile(download.value.path()) as doc:
        assert doc.testzip() is None
        text = doc.read("Contents/section0.xml")
        assert text.count(b"GuestDraft") == text.count(b"MemberDraft") == 1
    tab.screenshot(path=out / "ended-saved.png")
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

    btn(a, "공동작성 링크").click()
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
