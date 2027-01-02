"""QA5: real browser, synthetic account and local provider."""

import os
import subprocess
from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import btn, signup


def verify(p, code, out, solar, luna):
    before = bool(os.getenv("QA5_BEFORE"))
    p.set_default_timeout(12000)
    if os.getenv("CHECK_QA5_LINKS"):
        for key in ("join", "invite"):
            tab = p.context.new_page()
            tab.goto(f"https://galpi.test/#{key}=invalid_token_test")
            tab.get_by_role("link", name="온AI 홈으로 돌아가기").click()
            expect(tab.locator(".intro-nav")).to_be_visible()
            tab.close()
        response = p.goto("https://galpi.test/nonexistent-page-404")
        assert response.status == 404 and "온AI 홈으로 돌아가기" in p.content()
        p.goto("https://galpi.test/work/forms/index.html")
        expect(p.get_by_role("link", name="홈으로 돌아가기")).to_be_visible()
        print("QA5 invalid join/invite, HTML 404 and form recovery")
        return
    signup(p, code, "maple5@example.org", "단풍 시험자")
    if os.getenv("CHECK_VDI"):
        cdp = p.context.new_cdp_session(p)
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})
        for i in range(5):
            p.reload(wait_until="domcontentloaded")
            expect(p.get_by_label("메시지", exact=True)).to_be_editable(timeout=30000)
            print("QA5 CPU4x reload ms", round(p.evaluate("performance.now()")))
        return
    if os.getenv("CHECK_TABS"):
        tabs(p, out)
        return
    message = p.get_by_label("메시지", exact=True)
    p.set_viewport_size(dict(width=812, height=375))
    message.fill("가상 업무 검토")
    p.wait_for_timeout(650)
    send = btn(p, "전송")
    print(
        "QA5 sidebar",
        p.locator(".side-foot .identity").is_visible(),
        "send",
        send.bounding_box(),
    )
    p.screenshot(path=out / "landscape.png")
    if not before:
        expect(send).to_be_in_viewport(ratio=1)
        send.click(trial=True)
        expect(p.locator(".side-foot .identity")).not_to_be_visible()
    p.set_viewport_size(dict(width=1280, height=712))
    answer = (
        "BEGIN5\n\n|항목|인원|\n|---|---|\n|가상|38|\n\n"
        + "\n\n".join(f"항목 {i} 가상 기관 업무 보고" for i in range(100))
        + "\n\nEND5"
    )
    for model in (solar, luna):
        model.replies = [answer]
    send.click()
    expect(p.locator(".transcript")).to_contain_text("END5", timeout=25000)
    p.wait_for_timeout(500)

    def pdf(name):
        file = out / (name + ".pdf")
        p.pdf(path=str(file), format="A4")
        text = subprocess.check_output(["pdftotext", str(file), "-"]).decode()
        print("QA5", name, text.count("\f"), "pages", "BEGIN5" in text, "END5" in text)
        if not before:
            assert "38" in text and all(
                f"항목 {i} 가상 기관 업무 보고" in text for i in range(100)
            )
        return text

    printed = pdf("conversation")
    if not before:
        assert "BEGIN5" in printed and "END5" in printed and "가상 업무 검토" in printed
        p.evaluate("window.print=()=>{}")
        btn(p, "이 답변 인쇄").click()
        single = pdf("single")
        assert (
            "BEGIN5" in single and "END5" in single and "가상 업무 검토" not in single
        )
        p.evaluate('window.dispatchEvent(new Event("afterprint"))')
    message.fill("")
    p.set_viewport_size(dict(width=1024, height=768))
    btn(p.locator("#chat-sidebar"), "한글문서 편집").click()
    btn(p, "새 빈 문서로 시작하기").click()
    frame = p.locator('iframe[title="온편집"]')
    expect(frame.content_frame.locator("#pages .page").first).to_be_visible(
        timeout=40000
    )
    p.wait_for_timeout(500)
    print("QA5 editor width", frame.bounding_box()["width"])
    p.screenshot(path=out / "editor.png")
    if not before:
        assert frame.bounding_box()["width"] > 900
        frame.content_frame.locator("#pages .page").first.click(
            position={"x": 130, "y": 170}
        )
        p.keyboard.type("ABC")
        btn(p.locator(".editor-status"), "저장").click()
        dialog = p.get_by_role("dialog", name="문서 저장")
        name = dialog.get_by_label("파일명", exact=True)
        for invalid in ("bad/name", "bad:name", "bad?name", "bad*name", ".hwpx"):
            name.fill(invalid)
            expect(btn(dialog, "저장")).to_be_disabled()
            expect(dialog.get_by_role("alert")).to_be_visible()
        name.fill("가상 업무.hwpx")
        expect(btn(dialog, "저장")).to_be_enabled()
        btn(dialog, "취소").click()
        print("QA5 invalid filenames blocked and valid allowed")
        view = frame.content_frame.locator("#viewport")
        p.set_viewport_size(dict(width=1280, height=712))
        expect(message).to_be_visible()
        p.set_viewport_size(dict(width=812, height=375))
        expand = frame.content_frame.get_by_role(
            "button", name="도구 펼치기", exact=True
        )
        expect(expand).to_be_visible()
        p.wait_for_timeout(500)
        height = view.bounding_box()["height"]
        p.screenshot(path=out / "compact.png")
        expand.tap()
        expect(
            frame.content_frame.get_by_role("button", name="도구 접기", exact=True)
        ).to_be_visible()
        p.wait_for_timeout(500)
        expanded = view.bounding_box()["height"]
        print("QA5 touch compact", height, "expanded", expanded)
        assert height > expanded
        p.set_viewport_size(dict(width=1280, height=712))
        status = p.locator(".editor-status")
        btn(status, "저장").click()
        expect(dialog).to_be_visible()
        name.fill("가상 업무.hwpx")
        btn(dialog, "저장").click()
        expect(dialog).to_have_count(0, timeout=25000)
        btn(status, "저장 옵션").click()
        btn(status, "이름 변경").click()
        rename = p.get_by_role("dialog", name="이름 변경", exact=True)
        field = rename.get_by_label("파일명")
        field.fill("bad/name")
        expect(btn(rename, "저장")).to_be_disabled()
        p.screenshot(path=out / "rename.png")
        field.fill("교육 일지.hwpx")
        btn(rename, "저장").click()
        expect(rename).to_have_count(0, timeout=25000)
        expect(status).to_contain_text("교육 일지.hwpx")
        expect(status).not_to_contain_text(".hwpx.hwpx")
        print("QA5 rename valid extension and reject bad name")


def tabs(p, out):
    btn(p, "새 업무공간").click()
    p.get_by_placeholder("업무공간 이름").fill("다중 탭 업무")
    btn(p, "만들기").click()
    expect(btn(p, "다중 탭 업무")).to_be_visible()
    b = p.context.new_page()
    b.goto("https://galpi.test/")
    expect(btn(b, "다중 탭 업무")).to_be_visible()
    p.locator("#chat-sidebar .identity").click()
    p.get_by_role("button", name="화면 테마").click()
    expect(b.locator("html")).to_have_attribute("data-theme", "dark")
    print("QA5 theme sync")
    a, other = [x.get_by_label("업무공간 메모", exact=True) for x in (p, b)]
    for tab in (p, b):
        btn(tab, "다중 탭 업무").click()
        expect(tab.locator(".workspace-note")).to_be_visible()
    a.fill("일정 초안")
    a.press("Control+Enter")
    expect(b.locator(".workspace-note")).to_contain_text("일정 초안")
    btn(b, "메모 편집").click()
    btn(p, "메모 편집").click()
    a.fill("일정 확정")
    other.fill("두 번째 탭의 초안")
    a.press("Control+Enter")
    expect(b.locator(".workspace-note")).to_contain_text("다른 곳에서 먼저 수정")
    expect(other).to_have_value("두 번째 탭의 초안")
    expect(p.locator(".workspace-note")).to_contain_text("일정 확정")
    b.screenshot(path=out / "tabs.png")
    b.close()
    print("QA5 memo sync and conflict protection")

    path = ["다중 탭 업무"]
    for child in ("하위 1팀", "하위 2파트 장기 사업관리 자료와 기타 계획서"):
        btn(p, "업무공간 옵션").click()
        btn(p, "하위 업무공간 만들기").click()
        form = p.get_by_role("dialog", name="새 업무공간")
        form.get_by_label("업무공간 이름").fill(child)
        btn(form, "만들기").click()
        expect(p.locator(".desk-heading h3")).to_contain_text(child)
        path.append(child)
    leaf = btn(p.locator("#chat-sidebar"), path[-1])
    expect(leaf).to_have_attribute("title", " › ".join(path))
    expect(leaf).to_have_attribute("aria-description", " › ".join(path))
    p.screenshot(path=out / "tree.png")
    print("QA5 nested workspace breadcrumb")
