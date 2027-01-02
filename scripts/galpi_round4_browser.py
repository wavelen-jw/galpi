"""Real downloads and navigation on a synthetic account."""
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree
from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import btn, signup


def verify(p, code, out):
    p.set_default_timeout(12000)
    signup(p, code, "qa4@example.org", "단풍 시험자")
    message = p.get_by_label("메시지", exact=True)
    counter = p.locator(".message-count")
    message.fill("간단한 질문")
    expect(counter).to_have_count(0)
    message.fill("가"*29999+"🌿")
    expect(counter).to_have_text("30,000자")
    p.set_viewport_size(dict(width=375,height=812))
    expect(btn(p,"전송")).to_be_in_viewport()
    message.fill("가"*200001)
    expect(counter).to_have_text("1자를 줄여 주세요")
    expect(btn(p,"전송")).to_be_disabled()
    assert len(message.input_value())==200001
    message.fill("")
    p.set_viewport_size(dict(width=1366,height=820))
    print("PASS mobile 30000, over 200000 retained and disabled")
    btn(p.locator("#chat-sidebar"), "공동편집").click()
    hub = p.get_by_role("dialog",name="공동편집",exact=True)
    hub.get_by_text("초대 링크로 참여",exact=True).click()
    hub.get_by_label("초대 링크",exact=True).fill("https://example.invalid/#join=T"+"a"*16+"."+"b"*64)
    btn(hub,"새 탭에서 열기").click()
    expect(hub.get_by_role("alert")).to_contain_text("이 온AI 서비스")
    assert len(p.context.pages)==1
    btn(hub, "공유 문서함 전체 보기").click()
    expect(p.locator(".team-panel")).to_be_visible()
    btn(p.locator("#library"), "최근 파일").click()
    library = p.locator("#library")
    name = "가상 업무 (초안) 4.hwpx"
    raw = (out / "sample.hwpx").read_bytes()
    library.get_by_label("업무공간 파일 첨부", exact=True).set_input_files(
        {"name":name, "mimeType":"application/hwp+zip", "buffer":raw})
    card = library.locator(".document-tile").filter(has_text=name)
    card.locator(".tile-face").click()
    drawer = p.locator(".file-drawer")
    with p.expect_download() as first:
        drawer.locator('[aria-label^="원본 다운로드"]').first.click()
    assert first.value.suggested_filename == name
    assert first.value.path().read_bytes() == raw
    print("PASS original HWPX", first.value.suggested_filename)
    btn(drawer, "버전 관리").click()
    drawer.get_by_label("새 버전 파일",exact=True).set_input_files(
        {"name":"다른 문서.hwpx","mimeType":"application/hwp+zip","buffer":raw})
    version = p.get_by_role("dialog",name="다른 이름의 파일을 추가할까요?")
    expect(version).to_contain_text(name)
    btn(version,"취소").click()
    expect(drawer.locator(".edition-list button")).to_have_count(1)
    print("PASS changed name cancellation")
    btn(drawer, "관리 · 공유").click()
    btn(drawer, "팀 공간에 복사").click()
    team = p.locator(".team-panel")
    btn(team, "새 공유 공간 만들기").click()
    modal = p.get_by_role("dialog", name="새 공유 공간")
    modal.get_by_label("공유 공간 이름").fill("  ")
    expect(btn(modal, "만들기")).to_be_disabled()
    modal.get_by_label("공유 공간 이름").fill("가상 공유 공간")
    btn(modal, "만들기").click()
    target = team.locator(".team-open").filter(has_text="가상 공유 공간")
    target.click()
    confirm = p.get_by_role("dialog", name="공유 공간에 복사할까요?")
    expect(confirm).to_contain_text(name)
    btn(confirm, "취소").click()
    target.click()
    btn(confirm, "사본 추가").click()
    expect(team).to_contain_text("팀 문서 v1으로 공유했습니다")
    print("PASS create private team, cancel and copy")
    btn(library, "최근 파일").click()
    card.locator(".tile-face").click()
    drawer.locator('[aria-label^="온편집에서 열기"]').first.click()
    frame = p.frame_locator('iframe[title="온편집"]')
    expect(frame.locator("#pages svg").first).to_be_visible(timeout=45000)
    with p.expect_download() as second:
        btn(p, "한글 파일 받기").click()
    filename = second.value.suggested_filename
    print("editor filename", filename)
    assert filename.endswith(".hwpx") and "가상 업무" in filename
    second.value.save_as(out / filename)
    with ZipFile(out / filename) as z:
        assert z.testzip() is None
        ElementTree.fromstring(z.read("Contents/section0.xml"))
    print("PASS editor HWPX", filename)
    p.wait_for_timeout(1100)
