"""Synthetic QA307 via the isolated browser smoke harness."""
import os
import runpy
from playwright.sync_api import expect
from scripts import galpi_studio_sharing_browser as sharing
from scripts.galpi_studio_sharing_browser import btn, signup
from scripts.galpi_chat_browser import open_writing_skills


def verify(page, visit, invite_code, luna, out, save_doc):
    page.set_default_timeout(9000)
    before = os.getenv("QA_VARIANT") == "before"
    direct = "https://galpi.test/work/forms/index.html"
    page.goto(direct)
    expect(page.locator("#form-start")).to_contain_text("이 주소로는")
    page.get_by_role("link", name="홈으로 돌아가기").click()
    expect(page.get_by_role("link", name="로그인", exact=True)).to_be_visible()
    page.goto(direct)
    page.get_by_role("link", name="온AI에서 서식 채우기 열기").click()
    expect(page.get_by_role("link", name="로그인", exact=True)).to_be_visible()
    expect(page.locator('iframe[title="서식 채우기"]')).to_have_count(0)
    page.screenshot(path=out/"anonymous.png")
    print("PASS anonymous home and sign-in gate")
    page.goto("https://galpi.test/")
    signup(page, invite_code, "qa307@example.org", "합성부서")
    open_writing_skills(page)
    btn(page, "스킬 만들기").click()
    studio = page.locator("dialog.skill-studio")
    title = "가상교육"*20
    name = studio.get_by_label("스킬 이름")
    name.fill(title)
    for index in range(3):
        if index:
            btn(page, "새 초안으로 복제").click()
            btn(page.locator("dialog.organize"), "새 초안으로 복제").click()
            suffix = " (사본)" if index == 1 else " (사본 2)"
            expect(name).to_have_value(title[:77]+" 사본" if before else title[:80-len(suffix)]+suffix)
            page.screenshot(path=out/f"copy{index}.png")
            print("PASS title", name.input_value()[-9:], name.evaluate("e=>[e.selectionStart,e.selectionEnd]"))
            if before:
                break
            expect(name).to_be_focused()
            assert name.evaluate("e=>e.selectionStart===0 && e.selectionEnd===80")
            if index == 2:
                break
        btn(studio, "다음").click()
        studio.get_by_label("지침 1", exact=True).fill("일정을 정리합니다.")
        btn(studio, "다음").click()
        btn(studio, "시험 건너뛰기").click()
        btn(studio, "내 스킬로 저장").click()
        expect(page.locator(".skill-details")).to_contain_text("일정")
        if index:
            btn(page, "스킬 목록").click()
            btn(page, title).click()
    page.goto(direct)
    expect(page.locator("#form-start")).to_contain_text("이 주소로는")
    page.screenshot(path=out/"direct.png")
    page.get_by_role("link", name="온AI에서 서식 채우기 열기").click()
    expect(page.frame_locator('iframe[title="서식 채우기"]').locator(".library")).to_be_visible()
    page.screenshot(path=out/"open.png")
    print("PASS forms")


if __name__ == "__main__":
    if not os.getenv("CHECK_STUDIO_SHARING"):
        raise SystemExit("Set CHECK_STUDIO_SHARING to the isolated output directory.")
    sharing.verify = verify
    runpy.run_module("scripts.galpi_browser_smoke", run_name="__main__")
