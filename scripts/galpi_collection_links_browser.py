"""Exercise the real guest landing pages, access controls and Excel download."""
from datetime import timedelta
from secrets import token_hex
from urllib.parse import urlsplit
from zipfile import ZipFile

from openpyxl import load_workbook
from playwright.sync_api import expect

from galpi import collection
from galpi_collection_mail_browser import _page
from galpi_panel_browser import btn
from galpi_works_browser import _member


def verify_links(browser, host, code, site, out, fixture):
    email = "owner@example.org"
    page = _member(browser, host, code, "취합 담당자", email, enter=False)
    page.set_default_timeout(10000)
    print("Chrome", browser.version, flush=True)
    with site.db() as db:
        owner = db.execute("SELECT workspace FROM galpi_accounts WHERE email=?", (email,)).fetchone()[0]
    job = collection.create(site.work.state.onedit.store, owner, collection.Start(
        requestId="links", title="교육 조사", names=["가람시", "누리군"],
        deadline=collection.today() + timedelta(days=7)
    ), "교육 조사.hwpx", fixture.read_bytes())
    btn(page.locator("#chat-sidebar"), "문서 취합").click()
    page.locator(".collection-job").filter(has_text="교육 조사").click()
    board = page.locator(".collection-board")
    links = board.get_by_role("link", name="제출 화면", exact=True)
    expect(links).to_have_count(2)
    controls = board.locator(".intake-controls")
    controls.locator("summary").click()
    mode = controls.get_by_role("checkbox", name="PC 한/글 파일로만 제출받기")
    original = links.first.get_attribute("href")

    def excel():
        with page.expect_download() as wait:
            btn(board, "제출 현황 Excel").click()
        file = wait.value
        print("suggested_filename", file.suggested_filename, flush=True)
        assert file.suggested_filename == "교육 조사_제출현황.xlsx"
        path = out / file.suggested_filename
        file.save_as(path)
        with ZipFile(path) as archive:
            assert archive.testzip() is None
        book = load_workbook(path, read_only=True)
        try:
            rows = list(book["기관별 현황"].values)
            assert rows[0][1:3] == ("기관", "제출 상태")
            assert [r[1:3] for r in rows[1:]] == [("가람시", "미제출"), ("누리군", "미제출")]
        finally:
            book.close()
        print("PASS xlsx contents", flush=True)

    def enter(link, label, pc, password=None):
        guest = _page(browser)
        try:
            guest.goto(link)
            expect(btn(guest, "PC 한/글 파일 제출" if pc else "서식 채우기로 작성")).to_be_visible(timeout=15000)
            expect(btn(guest, "참여하기")).to_have_count(0 if pc else 1)
            expect(guest.locator("input[type=password]")).to_have_count(1 if password else 0)
            guest.screenshot(path=out / (label + ".png"))
            if pc:
                if password:
                    guest.locator('input[type=password]').fill(password)
                btn(guest, "PC 한/글 파일 제출").click()
                frame = guest.frame_locator("dialog iframe")
                expect(btn(frame, "작성본 선택")).to_be_visible(timeout=20000)
                expect(btn(frame, "바로 작성")).to_have_count(0)
                expect(btn(frame, "온편집에서 열기")).to_have_count(0)
                guest.screenshot(path=out / (label + "-files.png"))
            print("PASS", label, flush=True)
        except Exception:
            guest.screenshot(path=out / "guest-failure.png")
            raise
        finally:
            guest.context.close()

    def claim(link, secret):
        guest = _page(browser)
        try:
            guest.goto(link)
            for field, value in dict(name="담당", dept="기획팀", email="staff@example.org", password=secret).items():
                guest.locator(f'input[name="{field}"]').fill(value)
            btn(guest, "개인 제출 링크 받기").click()
            expect(btn(guest, "PC 한/글 파일 제출")).to_be_visible(timeout=15000)
            return guest.url
        finally:
            guest.context.close()

    def revoked(link):
        guest = _page(browser)
        try:
            guest.goto(link)
            expect(guest.get_by_role("alert")).to_contain_text("만료")
            expect(btn(guest, "참여하기")).to_have_count(0)
        finally:
            guest.context.close()

    changes, dialogs = [], []

    def track(request):
        path = urlsplit(request.url).path
        if path.endswith("/reissue") or path.endswith("/replace"):
            changes.append("target")
        if path.endswith("/access") and request.post_data_json["action"] != "read":
            changes.append(request.post_data_json["action"])

    page.on("request", track)
    page.on("dialog", lambda d: (dialogs.append(d.type), d.dismiss()))
    modal = page.locator("dialog.collection-link-dialog")
    detail = page.locator("dialog.collection-detail")

    def cancel(trigger, key=False):
        count = len(changes)
        trigger.click()
        expect(btn(modal, "취소")).to_be_focused()
        if key:
            page.keyboard.press("Escape")
        else:
            btn(modal, "취소").click()
        expect(modal).to_have_count(0)
        assert len(changes) == count

    def accept(label, suffix):
        with page.expect_response(lambda r: r.url.endswith(suffix)) as response:
            btn(modal, label).click()
        assert response.value.ok
        expect(modal).to_have_count(0)

    def copy_public():
        btn(controls, "공용 링크 복사 · 암호 있음").click()
        expect(controls).to_contain_text("공용 링크 복사됨")
        return page.evaluate("navigator.clipboard.readText()")

    secret = token_hex(8)
    try:
        excel()
        enter(original, "normal", False)
        cancel(btn(controls, "공용 링크 발급"), True)
        btn(controls, "공용 링크 발급").click()
        modal.locator("input").fill("abc")
        btn(modal, "공용 링크 발급").click()
        expect(modal).to_be_visible()
        assert not changes
        modal.locator("input").fill(secret)
        page.screenshot(path=out / "group-password.png")
        accept("공용 링크 발급", "/access")
        group = copy_public()
        cancel(btn(controls, "공용 링크 재발급"))
        assert group == copy_public()
        mode.click()
        expect(mode).to_be_checked()
        enter(original, "existing-pc", True)
        child = claim(group, secret)
        enter(child, "public-pc", True, secret)
        cancel(btn(controls, "공용 링크 회수"), True)
        btn(controls, "공용 링크 회수").click()
        page.screenshot(path=out / "group-stop.png")
        accept("공용 링크 회수", "/access")
        agency = board.locator(".intake-row").filter(has_text="가람시")
        agency.locator(".target-detail").click()
        manage = detail.locator("details").filter(has_text="링크 관리").first
        manage.locator("summary").first.click()
        protect = btn(detail, "암호 설정 후 새 링크 발급")
        detail.locator("input[name=linkPassword]").fill(secret)
        cancel(protect)
        detail.locator("input[name=linkPassword]").fill(secret)
        protect.click()
        accept("암호 링크 발급", "/reissue")
        btn(detail, "상세 닫기").click()
        protected = links.first.get_attribute("href")
        assert protected != original
        enter(protected, "protected-pc", True, secret)
        agency.locator(".target-detail").click()
        cancel(btn(detail, "링크 재발급"), True)
        btn(detail, "링크 재발급").click()
        expect(modal).to_contain_text("기존 암호가 유지")
        page.screenshot(path=out / "reissue.png")
        accept("링크 재발급", "/reissue")
        btn(detail, "상세 닫기").click()
        renewed = links.first.get_attribute("href")
        assert renewed != protected
        enter(renewed, "reissued-pc", True, secret)
        mode.click()
        expect(mode).not_to_be_checked()
        enter(renewed, "restored", False, secret)
        agency.locator("summary").first.click()
        stop = btn(agency, "링크 회수")
        cancel(stop)
        stop.click()
        accept("링크 사용 중지", "/reissue")
        expect(agency.get_by_role("link")).to_have_count(0)
        for link in (child, original, protected, renewed):
            revoked(link)
        assert not dialogs
        assert changes == ["issue", "mode", "stop", "target", "target", "mode", "target"]
        with site.db() as db:
            assert db.execute("SELECT count(*) FROM hwpx_targets WHERE collection=? AND applied IS NOT NULL",
                              (job,)).fetchone()[0] == 0
        print("PASS complete, cancelled writes 0, native dialogs 0, revoked links 4", flush=True)
    except Exception:
        page.screenshot(path=out / "failure.png")
        raise
    finally:
        page.context.close()
