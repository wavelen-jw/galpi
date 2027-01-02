"""Local synthetic account, no provider calls."""
import os

from playwright.sync_api import expect

from scripts.galpi_studio_sharing_browser import btn, signup


def verify(page, site, code, out):
    page.set_default_timeout(9000)
    page.set_viewport_size(dict(width=1280, height=712))
    signup(page, code, "qa5-plugin@example.org", "가상교육")
    calls = []
    page.on("request", lambda r: calls.append(1) if r.url.endswith("/receive") else None)
    btn(page, "서식 채우기").click()
    frame = page.frame_locator('iframe[title="서식 채우기"]')
    frame.locator(".invitation-choice summary").click()
    url = frame.get_by_label("취합 작성 링크", exact=True)
    fragment = "#join=T"+"a"*16+"."+"b"*64
    origin = page.evaluate("location.origin")
    url.fill(origin+"/bad"+fragment)
    btn(frame, "작성 링크 열기").click()
    if os.getenv("QA_VARIANT") == "before":
        page.wait_for_timeout(800)
        page.screenshot(path=out/"before.png")
        print("requests", len(calls), flush=True)
        assert calls and not frame.locator(".invitation-choice [role=alert]").count()
        print("PASS reproduced invalid path sent and no adjacent error")
        return
    error = frame.locator(".invitation-choice [role=alert]")
    expect(error).to_contain_text("형식")
    for value, reason in [
        ("https://other.invalid/"+fragment, "다른 사이트"),
        (origin+"/?q=1"+fragment, "형식"),
        (origin.replace("://", "://user@")+"/"+fragment, "형식"),
        (origin+"/#join=broken", "형식"),
        ("잘못된 주소", "형식"),
    ]:
        url.fill(value)
        expect(error).to_have_count(0)
        url.press("Enter")
        expect(error).to_contain_text(reason)
    page.screenshot(path=out/"invalid.png")
    assert not calls
    url.fill(origin+"/"+fragment)
    btn(frame, "작성 링크 열기").click()
    expect(error).to_contain_text("제출 권한")
    assert len(calls) == 1
    page.screenshot(path=out/"denied.png")
    from base64 import b64encode
    from pathlib import Path
    packet = dict(version="b"*64, name="가상 부서", title="교육 계획", portable=False,
                  file=b64encode(Path("scripts/form_lab/examples/plan.hwpx").read_bytes()).decode())
    page.route("**/teams/forms/receive", lambda route: route.fulfill(json=packet))
    page.route("**/teams/forms/status", lambda route: route.fulfill(json={"version": packet["version"]}))
    frame.get_by_label("작성 링크 암호").fill("synthetic")
    expect(error).to_have_count(0)
    btn(frame, "작성 링크 열기").click()
    expect(btn(frame, "바로 작성")).to_be_visible()
    page.screenshot(path=out/"valid.png")
    print("PASS six invalid links blocked, denied link, corrected input and mocked packet")
    page.reload()
    btn(page, "첨부").click()
    btn(page, "작성 스킬").click()
    btn(page, "스킬 만들기").click()
    studio = page.locator("dialog.skill-studio")
    name = studio.get_by_label("스킬 이름")
    rule = studio.get_by_label("지침 1", exact=True)
    saves = []
    page.on("request", lambda r: saves.append(r.post_data_json) if r.url.endswith("/personal-save") else None)
    for copy in (False, True):
        if copy:
            btn(page, "새 초안으로 복제").click()
            dialog = page.locator("dialog.organize")
            btn(dialog, "취소").click()
            expect(studio).to_have_count(0)
            btn(page, "새 초안으로 복제").click()
            page.screenshot(path=out/"confirm.png")
            btn(dialog, "새 초안으로 복제").click()
            expect(name).to_have_value("가상 교육 (사본)")
        else:
            name.fill("가상 교육")
        btn(studio, "다음").click()
        if copy:
            expect(rule).to_have_value("일정부터 작성하세요.")
            assert len(saves) == 1
            page.screenshot(path=out/"draft.png")
            rule.fill("장소부터 작성하세요.")
        else:
            rule.fill("일정부터 작성하세요.")
        btn(studio, "다음").click()
        btn(studio, "시험 건너뛰기").click()
        btn(studio, "내 스킬로 저장").click()
        expect(page.locator(".skill-details")).to_contain_text("장소부터" if copy else "일정부터")
    assert len(saves) == 2
    data = saves[-1]
    assert not data.get("key") and data["audience"] == "private" and not data["emails"]
    assert not data["attachments"] and not data.get("sharedFormId") and not data.get("connection")
    page.screenshot(path=out/"saved.png")
    print("PASS cancellation, independent draft, edited private save")
