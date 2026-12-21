"""Authenticated document-first paths, through the real Galpi host and Onedit frames."""
import hashlib
from zipfile import ZipFile

from playwright.sync_api import expect

from galpi_panel_browser import btn, find, title


def personal(page, out):
    calls = []
    page.on("request", lambda r: calls.append(r.url) if r.url.endswith("/send") else None)
    page.keyboard.press("Escape")
    page.screenshot(path=out / "start.png")
    btn(page, "새 한글 문서").click()
    pane = page.locator(".onedit-pane")
    frame = page.frame_locator('iframe[title="온편집"]')
    expect(btn(page, "저장")).to_be_enabled(timeout=22000)
    expect(page.locator("#chat-workspace")).to_be_hidden()
    page.screenshot(path=out / "personal.png")

    def save(name):
        btn(page, "저장").click()
        modal = page.get_by_role("dialog", name="문서 저장")
        modal.get_by_label("파일명").fill(name)
        btn(modal, "저장").click()
        expect(modal).to_have_count(0, timeout=18000)
        expect(btn(page, "저장")).to_be_disabled()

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
    save("공백")
    btn(page, "AI와 대화").click()
    expect(page.locator("#chat-workspace")).to_be_visible()
    expect(page.locator(".thread-item")).to_have_count(0)
    find(page, frame, "Galpi First Document")
    btn(page, "문서만 보기").click()
    find(page, frame, "Galpi First Document")
    page.reload()
    btn(page, "업무공간").click()
    with page.expect_download() as download:
        btn(page, "원본 다운로드 · 공백.hwpx v2").click()
    final = out / "개인문서.hwpx"
    download.value.save_as(final)
    with ZipFile(final) as z:
        assert z.testzip() is None
        assert b"Galpi First Document" in z.read("Contents/section0.xml")
    btn(page, "온편집에서 열기 · 공백.hwpx v2").click()
    expect(btn(page, "AI와 대화")).to_be_visible(timeout=16000)
    find(page, frame, "Galpi First Document")
    page.set_viewport_size({"width": 390, "height": 844})
    page.screenshot(path=out / "mobile.png")
    title(page, frame)
    page.keyboard.type("Pending")
    expect(pane.locator(".editor-status")).to_contain_text("임시 저장됨", timeout=15000)
    page.reload()
    page.set_viewport_size({"width": 1340, "height": 860})
    btn(page, "업무공간").click()
    page.locator(".workspace-drafts summary").click()
    page.locator(".workspace-drafts button").first.click()
    btn(page, "승인하고 복원").click(timeout=18000)
    find(page, frame, "Pending")
    find(page, frame, "Galpi First Document")
    assert not calls
    print("PASS blank, personal v2, reopen, mobile draft recovery. No AI turns.")


def joint(a, b, c, out):
    from galpi_panel_browser import enter

    b.reload()
    btn(b, "공동작업").click()
    btn(b, "수락").click()
    c.reload()
    btn(c, "공동작업").click()
    btn(c, "수락").click()
    btn(a, "새 공동 문서").click()
    a.get_by_label("새 공동 문서 이름").fill("공동계획")
    btn(a, "만들고 열기").click()
    expect(a.locator(".shared-pane footer")).to_contain_text("동기화됨", timeout=24000)
    f = a.frame_locator('iframe[title="온편집 공동편집"]')
    b.get_by_label("공유 업무공간 새로고침").click()
    g = enter(b)
    c.get_by_label("공유 업무공간 새로고침").click()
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
    expect(a.locator(".shared-pane footer")).to_contain_text("v2 저장됨", timeout=15000)
    if "정식 저장본" in a.locator(".shared-pane footer").inner_text():
        b.bring_to_front()
        expect(b.locator(".shared-pane footer")).to_contain_text("정식 저장본 v2 저장됨", timeout=15000)
        a.bring_to_front()
    a.screenshot(path=out / "new-team.png")
    btn(a, "문서 닫기").click()
    btn(a, "문서 관리").click()
    btn(a, "저장하고 모두의 편집 종료").click()
    expect(btn(a, "저장하고 모두의 편집 종료")).to_have_count(0)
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
