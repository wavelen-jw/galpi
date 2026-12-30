"""Authenticated document-first paths, through the real Galpi host and Onedit frames."""
import hashlib
from zipfile import ZipFile

from playwright.sync_api import expect

from galpi_panel_browser import btn, find, title


def expect_chat_only(page):
    expect(page.locator("#chat-sidebar")).to_be_visible()
    chat = page.locator("#chat-workspace")
    expect(chat).to_be_visible()
    expect(page.locator(".document-divider")).to_have_count(0)
    expect(page.locator(".onedit-pane")).to_be_hidden()
    expect(btn(page, "온편집 열기")).to_have_attribute("aria-expanded", "false")
    bounds = chat.bounding_box()
    assert abs(bounds["x"] + bounds["width"] - page.viewport_size["width"]) < 2


def personal(page, out):
    calls = []
    page.on("request", lambda r: calls.append(r.url) if r.url.endswith("/send") else None)
    expect_chat_only(page)
    expect(page.locator(".onedit-pane.tucked")).to_have_attribute("data-editor-ready", "true", timeout=30000)
    expect_chat_only(page)
    page.screenshot(path=out / "start.png")
    btn(page, "온편집 열기").click()
    pane = page.locator(".onedit-pane")
    frame = page.frame_locator('iframe[title="온편집"]')
    expect(btn(page, "저장")).to_be_enabled(timeout=22000)
    chat = page.locator("#chat-workspace")
    expect(chat).to_be_visible()
    expect(page.locator("#chat-sidebar")).to_be_visible()
    expect(page.locator(".document-divider")).to_be_visible()
    assert pane.bounding_box()["width"] > chat.bounding_box()["width"]
    expect(page.get_by_placeholder("문서 작성을 요청하거나 편집할 내용을 선택하세요")).to_be_visible()
    page.screenshot(path=out / "personal.png")
    pane.locator(".editor-status").screenshot(path=out / "toolbar.png")

    def save(name):
        btn(page, "저장").click()
        modal = page.get_by_role("dialog", name="문서 저장")
        modal.get_by_label("파일명").fill(name)
        btn(modal, "저장").click()
        expect(modal).to_have_count(0, timeout=18000)
        expect(btn(pane, "저장")).to_be_disabled()

    save("공백")
    btn(page, "업무공간").click()
    with page.expect_download() as download:
        btn(page, "원본 다운로드 · 공백.hwpx v1").click()
    blank = out / "공백.hwpx"
    download.value.save_as(blank)
    print("blank download", hashlib.sha256(blank.read_bytes()).hexdigest())
    page.keyboard.press("Escape")
    title(page, frame)
    page.keyboard.type("Galpi First Document")
    expect(pane.locator(".editor-status")).to_contain_text("임시 저장됨", timeout=15000)
    # Simulate a suspended tab returning after a missed renewal tick.
    with page.expect_response(lambda r: r.url.endswith("/onedit/renew")) as renewal:
        page.evaluate("""() => {
          const now = Date.now;
          try {
            Date.now = () => now() + 240000;
            document.dispatchEvent(new Event("visibilitychange"));
          } finally { Date.now = now; }
        }""")
    assert renewal.value.ok
    expect(btn(page, "저장")).to_be_enabled()
    page.locator(".document-divider").press("ArrowRight")
    width = chat.bounding_box()["width"]
    original = page.locator('iframe[title="온편집"]').element_handle().content_frame()
    controls = pane.get_by_role("group", name="편집창 조작")
    expect(page.get_by_label("화면 배치", exact=True)).to_have_count(0)
    expect(page.locator(".topbar .editor-toggle")).to_have_count(0)
    assert controls.locator("button").evaluate_all("list=>list.map(b=>b.ariaLabel)") == [
        "편집창 접기", "문서만 보기", "문서 닫기"
    ]
    btn(controls, "문서만 보기").click()
    expect(chat).to_be_hidden()
    btn(page, "분할 보기로 돌아가기").click()
    expect(chat).to_be_visible()
    btn(controls, "문서만 보기").click()
    btn(controls, "편집창 접기").click()
    expect_chat_only(page)
    btn(page, "온편집 열기").click()
    expect(chat).to_be_visible()
    expect(controls).to_be_visible()
    assert not original.is_detached()
    assert abs(chat.bounding_box()["width"] - width) < 1
    find(page, frame, "Galpi First Document")
    btn(page,"저장").click()
    expect(pane.locator(".editor-status")).to_contain_text("v2", timeout=18000)
    expect(page.locator("#chat-workspace")).to_be_visible()
    expect(page.locator(".thread-item[data-anchor] .chat-row")).to_have_text("새 대화")
    expect(page.locator(".thread-item.recent-file")).to_contain_text("공백.hwpx")
    expect(page.locator("#chat-workspace article")).to_have_count(0)
    find(page, frame, "Galpi First Document")
    btn(page, "문서만 보기").click()
    find(page, frame, "Galpi First Document")
    page.reload()
    expect_chat_only(page)
    btn(page, "업무공간").click()
    with page.expect_download() as download:
        btn(page, "원본 다운로드 · 공백.hwpx v2").click()
    final = out / "개인문서.hwpx"
    download.value.save_as(final)
    with ZipFile(final) as z:
        assert z.testzip() is None
        assert b"Galpi First Document" in z.read("Contents/section0.xml")
    btn(page, "온편집에서 열기 · 공백.hwpx v2").click()
    expect(btn(page, "문서만 보기")).to_be_visible(timeout=16000)
    find(page, frame, "Galpi First Document")
    btn(page, "문서 닫기").click()
    expect_chat_only(page)
    expect(page.locator(".doc-selection")).to_have_count(0)
    btn(page, "업무공간").click()
    btn(page, "온편집에서 열기 · 공백.hwpx v2").click()
    expect(btn(page, "문서만 보기")).to_be_visible(timeout=16000)
    find(page, frame, "Galpi First Document")
    page.set_viewport_size({"width": 390, "height": 844})
    expect(chat).to_be_hidden()
    btn(page, "대화로 돌아가기").click()
    expect(chat).to_be_visible()
    btn(page, "온편집 열기").click()
    page.screenshot(path=out / "mobile.png")
    title(page, frame)
    page.keyboard.type("Pending")
    expect(pane.locator(".editor-status")).to_contain_text("임시 저장됨", timeout=15000)
    page.set_viewport_size({"width": 1340, "height": 860})
    page.reload()
    btn(page, "업무공간").click()
    page.locator(".workspace-drafts summary").click()
    page.locator(".workspace-drafts button").first.click()
    btn(page, "임시본 복원").click(timeout=18000)
    find(page, frame, "Pending")
    find(page, frame, "Galpi First Document")
    assert not calls
    print("PASS blank, personal v2, reopen, mobile draft recovery. No AI turns.")


def joint(a, b, c, out):
    from galpi_panel_browser import enter

    b.reload()
    btn(b, "업무공간").click()
    btn(b.get_by_role("dialog"), "공유 문서함").click()
    btn(b, "수락").click()
    c.reload()
    btn(c, "업무공간").click()
    btn(c.get_by_role("dialog"), "공유 문서함").click()
    btn(c, "수락").click()
    btn(a, "새 공동 문서").click()
    a.get_by_label("새 공동 문서 이름").fill("공동계획")
    btn(a, "만들고 열기").click()
    expect(a.locator(".shared-pane .editor-status")).to_contain_text("동기화됨", timeout=24000)
    f = a.frame_locator('iframe[title="온편집 공동편집"]')
    b.get_by_label("공유 문서함 새로고침").click()
    g = enter(b)
    c.get_by_label("공유 문서함 새로고침").click()
    expect(btn(c, "공동편집")).to_be_visible()
    expect(btn(c, "새 공동 문서")).to_have_count(0)
    title(a, f)
    a.keyboard.type("NewJoint", delay=36)
    find(b, g, "NewJoint")
    title(b, g)
    b.keyboard.press("End")
    b.keyboard.type("ByPeer", delay=36)
    find(a, f, "ByPeer")
    btn(a, "버전 저장").click()
    expect(a.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨", timeout=15000)
    if "정식 저장본" in a.locator(".shared-pane .editor-status").inner_text():
        b.bring_to_front()
        expect(b.locator(".shared-pane .editor-status")).to_contain_text("정식 저장본 v2 저장됨", timeout=15000)
        a.bring_to_front()
    a.screenshot(path=out / "new-team.png")
    btn(a, "문서 닫기").click()
    btn(a, "문서 관리").click()
    btn(a, "저장하고 모두의 편집 종료").click()
    btn(a, "저장 후 편집 종료").click()
    expect(btn(a, "저장하고 모두의 편집 종료")).to_have_count(0)
    history = a.locator(".team-history")
    expect(history.locator("summary")).to_be_visible()
    if not history.evaluate("el => el.open"):
        history.locator("summary").click()
    with a.expect_download() as download:
        btn(a, "v2 원본 다운로드").click()
    path = out / "공동계획.hwpx"
    download.value.save_as(path)
    with ZipFile(path) as z:
        assert z.testzip() is None
        for token in (b"NewJoint", b"ByPeer"):
            assert token in z.read("Contents/section0.xml")
    new = enter(a)
    find(a, new, "NewJoint")
    find(a, new, "ByPeer")
    print("PASS joint blank v1, two writers, reviewer, save, download and reopen v2")
