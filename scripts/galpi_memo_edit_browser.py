"""Use the isolated smoke site's mock provider and the actual personal editor."""

from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

from playwright.sync_api import expect

from galpi.document_memos import project
from scripts.galpi_chat_browser import button


def check_memo_edit(page, model):
    """Create a native memo in Galpi and verify its anchor before and after approval."""
    name = "가상_실습메모"
    original = "교육 장소는 미정입니다."
    revised = "교육 장소는 누리관입니다."
    neighbor = "교육 인원은 38명입니다."
    note = "미정만 누리관으로 바꾸고 나머지 글자는 유지하세요."
    message = page.get_by_label("메시지", exact=True)
    status = page.locator(".editor-status")
    editor = page.frame_locator("iframe:visible")
    glyphs = editor.locator("#pages svg text")

    def reopen(version, target):
        expect(status).to_contain_text(f"v{version} 저장됨")
        button(page, "문서 닫기").click()
        expect(page.locator("iframe:visible")).to_have_count(0)
        button(page, "업무공간").click()
        page.locator("#library .file-line").filter(has_text=name).first.locator(".file-open").click()
        expect(page.locator(".doc-selection strong")).to_contain_text(f"{name}.hwpx · v{version}")
        expect(status).to_contain_text("저장한 원본을 열었습니다")
        expect(glyphs.first).to_be_visible(timeout=45000)
        body = "".join(glyphs.all_text_contents())
        assert target in body and neighbor in body
        with page.expect_download() as download:
            button(page, "한글 파일 받기").click()
        data = download.value.path().read_bytes()
        with ZipFile(BytesIO(data)) as archive:
            assert archive.testzip() is None
        projected = project(name, {"id": str(version), "number": version, "hash": sha256(data).hexdigest()}, data)
        assert [(m["text"], m["target"]["text"]) for m in projected["items"]] == [(note, target)]
        print(f"Memo v{version} reopened, verified HWPX {sha256(data).hexdigest()}", flush=True)

    page.set_viewport_size({"width": 1363, "height": 936})
    page.get_by_role("combobox", name="대화 모델").select_option("luna")
    model.replies = [f"# 실습교육 안내\n\n{original}\n\n{neighbor}"]
    message.fill("실습교육 안내 문구를 작성해 줘.")
    button(page, "전송").click()
    button(page, "한글 문서로 열기").last.click()
    expect(status).to_contain_text("저장 전", timeout=60000)
    button(status, "저장").click()
    save = page.get_by_role("dialog", name="문서 저장", exact=True)
    save.get_by_label("파일명").fill(name)
    button(save, "저장").click()
    expect(status).to_contain_text("v1 저장됨")

    # Keyboard selection stays inside a single paragraph. Add a memo through
    # the host UI, without prebuilding or altering the saved HWPX bytes.
    glyphs.filter(has_text="미").first.click(force=True)
    page.keyboard.press("Home")
    page.keyboard.press("Shift+End")
    expect(page.locator(".auto-selection p")).to_have_text(original)
    button(page, "메모 추가").click()
    add = page.get_by_role("dialog", name="메모 추가", exact=True)
    add.get_by_label("검토 메모").fill(note)
    button(add, "메모 넣기").click()
    # The editor requires its own approval before editMemo changes the document.
    confirm = editor.get_by_role("dialog", name="메모 추가", exact=True)
    expect(confirm.locator("blockquote")).to_have_text(original)
    expect(confirm.get_by_text(note, exact=True)).to_be_visible()
    button(confirm, "승인").click()
    expect(confirm).to_have_count(0)
    expect(button(status, "저장")).to_be_enabled()
    button(status, "저장").click()
    reopen(2, original)

    button(page, "메모로 수정").click()
    choice = page.locator(".memo-choice").filter(has_text=note)
    expect(choice).to_contain_text(original)
    choice.click()
    expect(page.locator(".doc-selection p")).to_have_text(original)
    expect(page.locator(".doc-selection")).to_contain_text(note)
    expect(message).to_have_value("검토 메모를 반영해 선택한 글만 수정해 줘.")
    before = len(model.inputs)
    model.replies = [revised]
    button(page, "전송").click()
    review = page.get_by_role("dialog", name="선택한 부분 수정")
    expect(review.locator(".edit-compare:not(.after) p")).to_have_text(original)
    expect(review.locator(".edit-compare.after p")).to_have_text(revised)
    assert len(model.inputs) == before + 1 and note in str(model.inputs[-1])
    assert original in "".join(glyphs.all_text_contents())
    button(review, "문서에 반영").click()
    expect(button(status, "저장")).to_be_enabled()
    button(status, "저장").click()
    reopen(3, revised)
    button(page, "문서 닫기").click()
    expect(page.locator("iframe:visible")).to_have_count(0)
    print("PASS personal memo creation, selection, approval, v2/v3 anchors and HWPX reopen", flush=True)
