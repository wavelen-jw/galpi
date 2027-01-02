"""Confirm synthetic recipients before creating a collection."""
from datetime import timedelta

from playwright.sync_api import expect

from galpi import collection
from galpi_panel_browser import btn
from galpi_works_browser import _member
from tests.galpi.test_collection_review import form


def verify_recipients(browser, host, code, site, out, fixture):
    page = _member(browser, host, code, "취합 담당자", "roster@example.org", enter=False)
    page.set_default_timeout(10000)
    print("Chrome", browser.version, flush=True)
    previews = []
    page.on("request", lambda request: previews.append(request.method)
            if request.url.endswith("/collections/roster") else None)
    picker = page.get_by_role("region", name="대상 기관 확인")
    field = page.get_by_label("대상 기관", exact=True)
    start = btn(page, "취합 시작")

    def shot(name):
        page.screenshot(path=out / (name + ".png"))
        print("PASS", name, flush=True)

    def paste(value):
        page.evaluate("s => navigator.clipboard.writeText(s)", value)
        field.focus()
        page.keyboard.press("Control+v")

    def import_file(title):
        btn(page, "공문·명단에서 가져오기").click()
        with page.expect_file_chooser() as choice:
            btn(picker, "공문·명단 HWPX 선택").click()
        choice.value.set_files(dict(name="공문.hwpx", mimeType="application/hwp+zip", buffer=form(title=title)))

    def edit():
        page.locator(".roster-summary").click()

    try:
        btn(page.locator("#chat-sidebar"), "문서 취합").click()
        btn(page, "새 한글 서식으로 요청하기").click()
        with page.expect_file_chooser() as choice:
            btn(page, "기기에서 선택").click()
        choice.value.set_files(fixture)
        page.get_by_label("제출 기한", exact=True).fill((collection.today() + timedelta(days=7)).isoformat())
        field.fill("수신: 가람시(기획과, 운영과; 누리군")
        expect(start).to_be_disabled()
        expect(field).to_have_attribute("aria-invalid", "true")
        expect(btn(page, "수신처 확인")).to_be_disabled()
        alert = page.locator("#roster-bracket-error")
        expect(alert).to_contain_text("닫는 괄호 ‘)’")
        shot("typed-invalid")
        field.fill("가람시\n누리군（기획과)")
        expect(alert).to_contain_text("2번째 줄")
        field.fill("가람시【기획과(총무, 서무)】")
        expect(alert).to_have_count(0)
        expect(btn(page, "수신처 확인")).to_be_enabled()
        field.fill("")
        paste("수신: 가람시(기획과, 운영과; 누리군")
        expect(picker.get_by_role("alert")).to_contain_text("괄호")
        shot("paste-invalid")
        print("invalid preview requests", len(previews), flush=True)
        assert not previews
        btn(picker, "취합 작성으로 돌아가기").click()
        raw = "수신처: 가람시(기획과, 운영과); 누리군, 누리군"
        field.fill(raw)
        expect(start).to_be_disabled()
        btn(page, "수신처 확인").click()
        expect(picker.locator("li")).to_have_count(2)
        assert previews == ["POST"]
        expect(picker).to_contain_text("중복 기관")
        shot("typed")
        btn(picker, "취합 작성으로 돌아가기").click()
        expect(field).to_have_value(raw)
        btn(page, "수신처 확인").click()
        btn(picker, "확인 후 반영").click()
        edit()
        first = "가람시(기획과, 운영과)\n누리군"
        expect(field).to_have_value(first)
        paste("수신자： 동부청(1팀; 2팀), 누리군")
        expect(picker).to_contain_text("중복 기관")
        shot("paste")
        btn(picker, "명단 가져오기").click()
        edit()
        expected = first + "\n동부청(1팀; 2팀)"
        expect(field).to_have_value(expected)
        paste("수신: 잘못된(기관, 다음기관")
        expect(picker.get_by_role("alert")).to_contain_text("괄호")
        btn(picker, "취합 작성으로 돌아가기").click()
        expect(field).to_have_value(expected)
        import_file("수 신 : 남부청), 북부청")
        expect(picker.get_by_role("alert")).to_contain_text("괄호")
        assert len(previews) == 4  # typed twice, valid paste and invalid HWPX
        shot("brackets")
        btn(picker, "취합 작성으로 돌아가기").click()
        expect(field).to_have_value(expected)
        import_file("수 신 : 남부청（행정과，지원과）；북부청")
        expect(picker.locator("li")).to_have_count(2)
        shot("hwpx")
        btn(picker, "명단 가져오기").click()
        edit()
        paste('기관명,이메일,비고\n"중부청, 별관",a@example.org,메모(\n"중부청, 별관",b@example.org,')
        expect(picker.locator("li")).to_have_count(1)
        expect(picker).to_contain_text("b@example.org")
        shot("csv")
        btn(picker, "명단 가져오기").click()
        edit()
        expected += "\n남부청（행정과，지원과）\n북부청\n중부청, 별관"
        expect(field).to_have_value(expected)
        field.fill(expected + "\n수신자: 서부청; 누리군")
        btn(page, "수신처 확인").click()
        expect(picker.locator("li")).to_have_count(7)
        btn(picker, "확인 후 반영").click()
        edit()
        expected += "\n서부청"
        expect(field).to_have_value(expected)
        shot("csv-edited")
        with site.db() as db:
            assert db.execute("SELECT count(*) FROM hwpx_targets").fetchone()[0] == 0
        start.click()
        expect(page.locator(".intake-row:not(.intake-head)")).to_have_count(7, timeout=30000)
        with site.db() as db:
            names = [r[0] for r in db.execute("SELECT name FROM hwpx_targets ORDER BY ordinal").fetchall()]
        assert names == expected.splitlines()
        shot("complete")
    except Exception:
        page.screenshot(path=out / "failure.png")
        raise
    finally:
        page.context.close()
