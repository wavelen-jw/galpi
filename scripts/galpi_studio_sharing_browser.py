"""Two isolated browser accounts, fixture model and real HWPX downloads."""
from scripts.galpi_chat_browser import open_writing_skills
from hashlib import sha256
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from playwright.sync_api import expect

SKILL = "시설 현장 점검 회신 작성"
COLLEAGUE = "recipient@example.org"
FORM = "현장 확인서"
HEADING = "제목 입력란"
PLACEHOLDER = "처리 내용 입력란"
REQUEST = (f"{SKILL} 스킬로 현장 점검 회신을 작성해 줘. 가상 자료. 4월 2일 안전표지 7곳 확인, "
           "이 중 2곳 보수 완료. 추가 설치는 4월 8일 검토 예정이며 확정 전.")
RULE = "점검일과 점검 수량, 대상, 조치 결과를 명시한다."
ANSWER = "**[시설 현장 점검 결과 회신]**\n\n4월 2일 안전표지 7곳을 확인하고 2곳을 보수했습니다. 추가 설치는 4월 8일 검토 예정입니다."


def btn(p, name):
    return p.get_by_role("button", name=name, exact=True)


def signup(page, code, address, name):
    page.get_by_role("link", name="회원가입", exact=True).click()
    page.locator("#account-email").fill(address)
    page.locator("#signup-code").fill(code)
    page.get_by_label("이름", exact=True).fill(name)
    btn(page, "가입하고 비밀번호 받기").click()
    btn(page, "보관했어요. 시작하기").click()
    page.get_by_role("combobox", name="대화 모델").select_option("luna")


def download(page, target):
    with page.expect_download(timeout=30000) as received:
        btn(page, "한글 파일 받기").click()
    received.value.save_as(target)
    digest = sha256(target.read_bytes()).hexdigest()
    assert digest == sha256(received.value.path().read_bytes()).hexdigest()
    print(target.name, digest, flush=True)
    with ZipFile(target) as doc:
        assert doc.testzip() is None
        return "".join(ET.fromstring(doc.read("Contents/section0.xml")).itertext())


def make_template(page, model, out, save_doc):
    model.replies = [f"# {HEADING}\n\n{PLACEHOLDER}\n\n시설관리팀"]
    page.get_by_label("메시지", exact=True).fill("점검 회신에 쓸 빈 양식을 작성해 줘.")
    btn(page, "전송").click()
    btn(page, "한글 문서로 열기").click()
    expect(page.frame_locator("iframe").locator("#pages svg").first).to_be_visible(timeout=45000)
    save_doc(page, "검토용")
    target = out / (FORM + ".hwpx")
    text = download(page, target)
    assert HEADING in text and PLACEHOLDER in text and "시설관리팀" in text
    btn(page, "문서 닫기").click()
    btn(page, "새 대화 시작").click()
    return target


def create(page, model, source, out):
    open_writing_skills(page)
    btn(page, "스킬 만들기").click()
    studio = page.locator(".skill-studio")
    btn(studio, "상세 편집").click()
    studio.get_by_label("스킬 이름").fill(SKILL)
    studio.get_by_label("사용 시점").fill("시설 점검 결과 회신")
    studio.get_by_label("지침 1",exact=True).fill(RULE)
    shelf = studio.locator(".template-shelf")
    shelf.locator("summary").first.click()
    # Chromium hides filesystem-backed request bodies from route interception.
    # Use the exact bytes returned by the preceding editor download.
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/files")) as uploaded:
        shelf.locator('input[type=file]').set_input_files(
            {"name": source.name, "mimeType": "application/hwp+zip", "buffer": source.read_bytes()})
    assert uploaded.value.request.post_data_buffer == source.read_bytes()
    expect(shelf.locator(".position-list")).to_be_visible(timeout=6500)
    # Keep model/approval checks independent of the private layout probes.
    before = len(model.inputs)
    for sample,key in [(HEADING,"제목"),(PLACEHOLDER,"본문")]:
        shelf.locator(".position-list label").filter(has_text=sample).locator("input").fill(key)
    btn(shelf,"서식 검사 · 원고 3종").click()
    check = shelf.get_by_test_id("form-check")
    expect(check).to_contain_text("시험 원고 3종 검사 완료",timeout=40000)
    expect(check.get_by_test_id("form-trial")).to_have_count(3)
    for trial in check.get_by_test_id("form-trial").all():
        trial.click()
        expect(check.locator("img").first).to_be_visible()
    page.screenshot(path=out/"01-trials.png")
    btn(check,"원본과 나란히 보기").click()
    expect(check.locator(".form-original")).to_be_visible()
    page.screenshot(path=out/"02-original.png")
    page.set_viewport_size({"width":375,"height":812})
    expect(check).to_be_visible()
    assert check.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    check.scroll_into_view_if_needed()
    page.screenshot(path=out/"02-mobile.png")
    page.set_viewport_size({"width":1440,"height":900})
    slot=shelf.locator(".position-list label").filter(has_text=HEADING).locator("input")
    slot.fill("비우기")
    expect(check).to_have_count(0)
    slot.fill("제목")
    btn(shelf,"위치 확정").click()
    btn(studio,"내 스킬로 저장").click()
    expect(btn(page,"이번 요청에 사용")).to_be_visible()
    assert len(model.inputs)==before
    print("PASS layout tests without model", flush=True)


def share(page, out):
    btn(page.get_by_role("dialog"), "수정").click()
    page.get_by_label("공유 범위").select_option("people")
    page.get_by_label("공유할 이메일", exact=True).fill(COLLEAGUE)
    btn(page, "공유용 서식 검토").click()
    accept = page.get_by_role("checkbox", name="공유용 서식 사본 포함")
    expect(accept).to_be_visible()
    expect(accept).not_to_be_checked()
    fixed = page.locator(".shared-form-review .skill-text")
    expect(fixed).to_contain_text("시설관리팀")
    expect(fixed).not_to_contain_text(PLACEHOLDER)
    expect(fixed).not_to_contain_text(HEADING)
    accept.check()
    page.screenshot(path=out / "03-share.png")
    page.once("dialog", lambda d: d.accept())
    btn(page, "스킬 저장").click()
    expect(btn(page, "이번 요청에 사용")).to_be_visible()


def receive(page, model, out, save_doc, owner):
    open_writing_skills(page)
    page.get_by_label("스킬 분류").select_option(label="받은 공유 스킬")
    btn(page, SKILL).click()
    expect(page.get_by_role("dialog")).to_contain_text("공유용 HWPX")
    btn(page, "내 스킬에 등록").click()
    btn(page, "이번 요청에 사용").click()
    page.get_by_label("메시지", exact=True).fill(REQUEST)
    a = len(model.inputs)
    model.replies = [ANSWER]
    btn(page, "전송").click()
    use = page.get_by_role("button", name="공유 서식으로 작성")
    expect(use).to_be_visible()
    page.screenshot(path=out / "04-colleague.png")
    assert RULE in str(model.inputs[a:])
    assert PLACEHOLDER not in str(model.inputs[a:])
    use.click()
    dialog = page.get_by_role("dialog", name="서식 사본 열기")
    expect(dialog).to_contain_text("답변에서 채운 항목")
    page.screenshot(path=out / "05-approval.png")
    btn(dialog, "승인하고 열기").click()
    frame = page.frame_locator("iframe").locator("#pages svg").first
    expect(frame).to_be_visible()
    expect(frame).to_contain_text(re.compile(r"안\s*전\s*표\s*지"))
    expect(page.get_by_text("온편집을 열고 있습니다", exact=True)).to_be_hidden()
    page.screenshot(path=out / "06-filled.png")
    save_doc(page, "점검결과")
    text = download(page, out / "점검결과.hwpx")
    assert text.count("시설 현장 점검 결과 회신") == 1
    assert all(word in text for word in ("4월 2일", "안전표지 7곳", "2곳", "4월 8일 검토 예정"))
    assert HEADING not in text and PLACEHOLDER not in text and "시설관리팀" in text
    btn(page, "문서 닫기").click()
    expect(use).to_be_visible()
    owner.bring_to_front()
    btn(owner.get_by_role("dialog"), "수정").click()
    owner.get_by_label("공유 범위").select_option("private")
    owner.get_by_role("checkbox", name="공유용 서식 사본 포함").uncheck()
    btn(owner, "스킬 저장").click()
    expect(btn(owner,"이번 요청에 사용")).to_be_visible()
    page.bring_to_front()
    with page.expect_response(lambda r:r.url.endswith("/onedit/plan")) as denied:
        use.click()
    assert denied.value.status in (403,409),denied.value.status
    expect(dialog).to_have_count(0)
    page.screenshot(path=out/"08-revoked.png")
    print("PASS stale share blocked",denied.value.status,flush=True)
    page.reload()
    btn(page, "문서함").click()
    btn(page, "온편집에서 열기 · 점검결과.hwpx v1").click()
    expect(frame).to_contain_text(re.compile(r"안\s*전\s*표\s*지"))
    expect(page.locator(".editor-status")).to_contain_text("저장한 원본을 열었습니다")
    page.screenshot(path=out / "07-reopened.png")
    assert text == download(page, out / "점검결과-재열기.hwpx")
    assert (out/"점검결과.hwpx").read_bytes()==(out/"점검결과-재열기.hwpx").read_bytes()
    btn(page, "문서 닫기").click()
    expect(page.locator("iframe:visible")).to_have_count(0)
    print("PASS recipient HWPX restored", flush=True)


def verify(page, visit, invite_code, luna, out, save_doc):
    out.mkdir(parents=True, exist_ok=True)
    page.set_default_timeout(12000)
    signup(page, invite_code, "author@example.org", "안전관리팀")
    try:
        source = make_template(page, luna, out, save_doc)
        create(page, luna, source, out)
    except Exception:
        page.screenshot(path=out / "failure-author.png")
        raise
    other = visit()
    signup(other, invite_code, COLLEAGUE, "시설점검팀")
    open_writing_skills(other)
    other.get_by_label("스킬 분류").select_option(label="받은 공유 스킬")
    expect(btn(other, SKILL)).to_have_count(0)
    other.keyboard.press("Escape")
    page.bring_to_front()
    try:
        share(page, out)
        other.bring_to_front()
        receive(other, luna, out, save_doc, page)
        other.context.unroute_all(behavior="wait")
        other.context.close()
        page.context.unroute_all(behavior="wait")
    except Exception:
        page.screenshot(path=out / "failure-share.png")
        other.screenshot(path=out / "failure-recipient.png")
        raise
