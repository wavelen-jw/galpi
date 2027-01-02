"""Chrome verification for skill studio resets and form downloads on a local test account."""
from hashlib import sha256
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from playwright.sync_api import expect

from scripts.galpi_studio_sharing_browser import btn, signup


def download(page, out):
    btn(page, "서식 채우기").click()
    frame = page.frame_locator('iframe[title="서식 채우기"]')
    btn(frame, "사업 계획 예시로 체험 →").click()
    title = frame.get_by_label("제목", exact=True)
    expect(title).to_be_enabled(timeout=60000)
    save = btn(frame, "HWPX 사본 저장")
    expect(save).to_be_disabled()
    text = "가상 교육 운영계획 416"
    title.fill(text)
    expect(save).to_be_enabled(timeout=45000)
    page.screenshot(path=out/"download.png")
    with page.expect_download(timeout=15000) as event:
        save.click()
    file = event.value
    print("suggested_filename", file.suggested_filename, flush=True)
    assert file.suggested_filename == "작성본.hwpx" and not file.failure()
    target = out / file.suggested_filename
    file.save_as(target)
    digest = sha256(target.read_bytes()).hexdigest()
    assert digest == sha256(file.path().read_bytes()).hexdigest()
    with ZipFile(target) as doc:
        assert doc.testzip() is None
        assert doc.read("mimetype").strip() == b"application/hwp+zip"
        for part in ("Contents/content.hpf", "Contents/header.xml", "META-INF/manifest.xml"):
            ET.fromstring(doc.read(part))
        assert text in "".join(ET.fromstring(doc.read("Contents/section0.xml")).itertext())
    print("PASS HWPX ZIP, XML, title and SHA256", target.stat().st_size, digest, flush=True)


def verify(page, code, out):
    page.set_default_timeout(8000)
    page.set_viewport_size(dict(width=1280, height=712))
    signup(page, code, "qa4-plugin@example.org", "가상교육")
    studio = page.locator("dialog.skill-studio")
    name = studio.get_by_label("스킬 이름")
    rule = studio.get_by_label("지침 1", exact=True)
    native = []

    def dismissed(dialog):
        native.append(dialog.type)
        dialog.dismiss()

    page.on("dialog", dismissed)
    btn(page, "업무도구").click()
    btn(page, "등록·관리").click()
    btn(page, "스킬 만들기").click()
    expect(name).to_be_enabled()
    name.fill("가상 안내")
    btn(studio, "다음").click()
    rule.fill("일정부터 작성하세요.")
    btn(studio, "상세 편집").click()
    reset = btn(studio, "새 초안")
    reset.click()
    confirm = page.locator("dialog.organize")
    expect(btn(confirm, "취소")).to_be_focused()
    page.screenshot(path=out/"reset.png")
    btn(confirm, "취소").click()
    expect(reset).to_be_focused()
    expect(rule).to_have_value("일정부터 작성하세요.")
    btn(studio, "임시저장").click()
    expect(studio).to_contain_text("임시저장했습니다.", timeout=6000)
    page.reload()
    btn(page, "첨부").click()
    btn(page, "작성 스킬").click()
    btn(page, "스킬 만들기").click()
    expect(rule).to_have_value("일정부터 작성하세요.")
    expect(name).to_have_value("가상 안내")
    page.set_viewport_size(dict(width=375, height=812))
    reset.click()
    expect(confirm).to_be_visible()
    assert confirm.locator(".organize-actions button").evaluate_all(
        "buttons=>buttons.length===2 && buttons.every(b=>b.offsetHeight>=39 && b.getBoundingClientRect().right<=innerWidth)")
    page.screenshot(path=out/"mobile.png")
    page.keyboard.press("Escape")
    expect(confirm).to_have_count(0)
    expect(name).to_have_value("가상 안내")
    page.set_viewport_size(dict(width=1280, height=712))
    page.screenshot(path=out/"restored.png")
    print("PASS reset cancellation, focus, reload and mobile Escape", flush=True)

    request = studio.get_by_label("만들 스킬 설명")
    if not request.is_visible():
        studio.locator("summary").filter(has_text="초안 자료").click()
    request.fill("가상 교육 안내문")
    btn(studio, "AI 초안 작성").click()
    expect(confirm).to_contain_text("다시 작성")
    btn(confirm, "취소").click()
    expect(rule).to_have_value("일정부터 작성하세요.")
    style = studio.get_by_label("한/글 서식", exact=True)
    style.select_option("public-report")
    editor = studio.get_by_label("2차 편집", exact=True)
    editor.fill("추가 지침 보존")
    style.select_option("")
    btn(confirm, "취소").click()
    expect(style).to_have_value("public-report")
    expect(editor).to_have_value("추가 지침 보존")
    style.select_option("")
    btn(confirm, "서식 변경").click()
    expect(rule).to_have_value("일정부터 작성하세요.")
    print("PASS AI replacement canceled, document style cancel and confirm", flush=True)

    def unavailable(route):
        route.fulfill(status=503, json={"error": "가상 저장 실패"})

    page.route("**/onedit/studio-checkpoint", unavailable)
    rule.fill("장애 중 미저장 지침")
    btn(studio, "스킬 목록").click()
    expect(confirm).to_contain_text("저장하지 않고 나갈까요?")
    btn(confirm, "취소").click()
    expect(rule).to_have_value("장애 중 미저장 지침")
    page.unroute("**/onedit/studio-checkpoint", unavailable)
    reset.click()
    btn(confirm, "새 초안 시작").click()
    expect(name).to_have_value("")
    expect(rule).to_have_value("")
    expect(request).to_have_value("")
    name.fill("가상 출결 요약")
    rule.fill("참석 인원을 구분하세요.")
    with page.expect_request(lambda r: r.url.endswith("/personal-save")) as saved:
        btn(studio, "내 스킬로 저장").click()
    assert saved.value.post_data_json["audience"] == "private"
    expect(page.locator(".skill-details")).to_contain_text("참석 인원을 구분하세요.")
    btn(page, "만들기에서 편집").click()
    expect(rule).to_have_value("참석 인원을 구분하세요.")
    rule.fill("비공개 변경 내용")
    btn(studio, "편집 초기화").click()
    btn(confirm, "취소").click()
    expect(rule).to_have_value("비공개 변경 내용")
    btn(studio, "편집 초기화").click()
    btn(confirm, "편집 초기화").click()
    expect(rule).to_have_value("참석 인원을 구분하세요.")
    assert not native, native
    print("PASS checkpoint failure cancellation, reset, private save and edit revert", flush=True)
    page.reload()
    download(page, out)
    page.reload()
    btn(page.locator("#chat-sidebar"), "한글문서 편집").click()
    # The intercepted HTTP transport needs in-memory bytes for a local file upload.
    with page.expect_response(lambda r: "/files?workspace=" in r.url and r.request.method == "POST") as upload:
        page.get_by_role("dialog",name="불러오기").locator("input[type=file]").set_input_files(
            {"name":"작성본.hwpx", "mimeType":"application/hwp+zip", "buffer":(out / "작성본.hwpx").read_bytes()})
    assert upload.value.ok, (upload.value.status, upload.value.json().get("detail"))
    expect(page.locator(".doc-selection")).to_contain_text("작성본.hwpx",timeout=20000)
    sheet = page.frame_locator('iframe[title="온편집"]').locator("#pages .page").first
    expect(sheet).to_be_visible(timeout=45000)
    expect(sheet).to_contain_text("6")
    assert "가상교육운영계획416" in "".join(sheet.text_content().split())
    page.screenshot(path=out/"opening-skill_reset.png")
    print("PASS reopened filled HWPX with edited title")
    btn(page,"문서 닫기").click()
    expect(page.locator('iframe[title="온편집"]')).to_have_count(0)
    page.wait_for_timeout(700)
