"""Local HTTPS origins intercepted by Playwright. No listener or live provider."""

import os
import re
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import ZipFile

for key in tuple(os.environ):
    if key != "GALPI_TEST_PG" and key.startswith(("CHATNEXT_", "GALPI_", "ASTRA_", "OPENAI_", "UPSTAGE_")):
        del os.environ[key]
from fastapi.testclient import TestClient
from PIL import Image
from defusedxml import ElementTree as ET
from playwright.sync_api import sync_playwright, expect
from galpi.standalone import initialize
from scripts.galpi_chat_browser import open_writing_skills
from galpi.website import create_site
from galpi.writing.directory import published_key
from galpi.writing.profiles import POLICY_SHAPE
from galpi.models import LUNA, SOLAR, Model
from galpi.backend import runs
from galpi.backend.store import uid, now, dump
from galpi.core.gemma import GemmaEditor
from tests.core.test_app import Recorder
from tests.galpi.test_application import action, result as call_result
from tests.galpi.test_personal import change
from tests.galpi.test_projection import package

SITE = "https://galpi.test"
EDITOR = "https://edit.galpi.test"
EMAIL = "member@example.org"
DOC = "# 독서 모임\n\n토요일 오후 두 시에 책방에서 만납니다.\n\n참여 신청은 금요일까지 받습니다."
WORK_NOTE = "온AI 베타 인터넷 시범 환경에서는 가상 자료만 사용하세요. 이용 안내"


def btn(p, name):
    return p.get_by_role("button", name=name, exact=True)


def click_row_action(row, selector):
    # A pin change moves the row. Reveal its desktop buttons at the new position.
    row.hover()
    row.locator(selector).click()


def check_signup_codes(page, workspace):
    """Only this temporary, already verified account is an administrator."""
    from unittest.mock import patch

    with patch.dict(os.environ, GALPI_OPS_ADMINS=workspace):
        page.set_viewport_size(dict(width=1363, height=936))
        page.reload()
        page.locator(".side-foot .identity").click()
        page.route("**/work/account/manage", lambda route: route.fulfill(status=503, json={}), times=1)
        btn(page,"회원 관리").click()
        panel = page.locator("dialog.member-panel")
        expect(panel).to_contain_text("목록을 불러오지 못했습니다")
        btn(panel, "다시 시도").click()
        btn(panel, "초대·가입 설정").click()
        expect(panel.locator("select[name=mode]")).to_have_value("code")
        empty = panel.get_by_text("유효한 관리자 발급 코드가 없습니다.", exact=True)
        expect(empty).to_be_visible()
        panel.get_by_label("유효 일수").fill("7")
        panel.get_by_label("사용 횟수").fill("3")
        if dest := os.getenv("CHECK_SIGNUP_PANEL"):
            page.screenshot(path=Path(dest)/"signup-manage.png")
        btn(panel, "가입코드 생성").click()
        expect(panel.get_by_text("한 번만 표시됩니다.", exact=False)).to_be_visible()
        expect(btn(panel, "폐기")).to_be_visible()
        page.reload()
        page.locator(".side-foot .identity").click()
        btn(page,"회원 관리").click()
        btn(panel, "초대·가입 설정").click()
        expect(panel.get_by_text("한 번만 표시됩니다.", exact=False)).to_have_count(0)
        expect(panel).to_contain_text("만료 · 3회 남음")
        page.once("dialog", lambda d:d.accept())
        btn(panel,"폐기").click()
        expect(empty).to_be_visible()
        print("PASS membership settings, failure recovery, active codes and revocation",flush=True)


def check_memory_import(p, dest, luna, sends):
    """Synthetic account only. Check the wire payload as well as the restored UI."""
    p.context.grant_permissions(["clipboard-read", "clipboard-write"])
    imports = []
    p.on("request", lambda req: imports.append(req.post_data_json)
         if req.url.endswith("/memories/import") else None)
    btn(p, "새 업무공간").click()
    p.get_by_placeholder("업무공간 이름").fill("독서회")
    btn(p, "만들기").click()
    expect(btn(p, "독서회")).to_be_visible()
    p.locator("#chat-sidebar .identity").click()
    btn(p, "개인화").click()
    launch = btn(p, "기억 가져오기")
    launch.click()
    modal = p.locator("dialog.memory-transfer")
    btn(modal, "요청문 복사").click()
    prompt = p.evaluate("navigator.clipboard.readText()")
    assert "1. 인구통계 정보" in prompt and "5. 요청 사항" in prompt and "가져온 위치" in prompt
    pasted = modal.locator("#memory-paste")
    pasted.fill("평범한 대화문을 기억으로 저장하지 않는다.")
    btn(modal, "기억 검토").click()
    expect(modal.get_by_role("alert")).to_contain_text("분류")
    sample = """## 1. 인구통계 정보
* 사용자의 별칭은 가람입니다.
  * 증거: 사용자가 "가람으로 불러 주세요"라고 했습니다. 날짜: [2026-12-25].
2. 관심분야 및 선호 사항
* 매주 독서 모임에 참여합니다.
3. 인간관계
* 동료는 가상인물입니다.
4. 날짜가 지정된 이벤트, 프로젝트, 계획
* 봄 독서 행사 준비 중입니다.
5. 요청 사항
* 항상 결론을 먼저 적어 주세요.
가져온 위치: ChatGPT"""

    def review():
        p.evaluate("text=>navigator.clipboard.writeText(text)", sample)
        pasted.focus()
        pasted.press("Control+a")
        pasted.press("Control+v")
        expect(pasted).to_have_value(sample)
        btn(modal, "기억 검토").click()
        expect(modal.get_by_role("checkbox")).to_have_count(5)
        expect(btn(modal, "0개 저장")).to_be_disabled()

    review()
    modal.get_by_label("인구통계 정보 기억 1 활용 방식").select_option("default")
    btn(modal, "정보 전체 선택").click()
    expect(modal.get_by_role("checkbox").first).not_to_be_checked()
    expect(modal.get_by_role("checkbox").last).not_to_be_checked()
    p.keyboard.press("Escape")
    expect(launch).to_be_focused()
    launch.click()
    expect(pasted).to_have_value("")
    modal.screenshot(path=dest / "memory-paste.png")
    review()
    modal.locator("summary").first.click()
    expect(modal.locator("blockquote")).to_contain_text("가람으로 불러 주세요")
    modal.get_by_role("checkbox").first.check()
    modal.get_by_role("checkbox").last.check()
    modal.get_by_role("textbox").first.fill("별칭은 가람입니다.")
    modal.get_by_label("인구통계 정보 기억 1 적용 범위").select_option(label="독서회")
    btn(modal, "다시 붙여넣기").click()
    expect(pasted).to_have_value(sample)
    btn(modal, "기억 검토").click()
    expect(modal.get_by_role("textbox").first).to_have_value("별칭은 가람입니다.")
    expect(modal.get_by_label("인구통계 정보 기억 1 적용 범위")).to_have_value("독서회")
    expect(btn(modal, "2개 저장")).to_be_enabled()
    modal.locator("summary").first.click()
    modal.get_by_role("combobox", name="가져온 위치").focus()
    modal.screenshot(path=dest / "memory-review.png")
    p.set_viewport_size({"width": 390, "height": 844})
    assert modal.evaluate("el=>el.scrollWidth<=el.clientWidth+1 && el.querySelector('.panel-body').scrollWidth<=el.clientWidth+1")
    modal.screenshot(path=dest / "memory-mobile.png")
    assert not imports
    p.route("**/memories/import", lambda route: route.fulfill(status=503, json={"detail": "storage_unavailable"}), times=1)
    btn(modal, "2개 저장").click()
    expect(modal.get_by_role("alert")).to_contain_text("저장소")
    expect(modal.get_by_role("textbox").first).to_have_value("별칭은 가람입니다.")
    btn(modal, "2개 저장").click()
    expect(p.get_by_text("기억 2개를 저장했습니다.", exact=True)).to_be_visible()
    assert imports == 2 * [dict(source="ChatGPT", items=[
        dict(section=1, body="별칭은 가람입니다.", workspace="독서회"), dict(section=5, body="항상 결론을 먼저 적어 주세요.")])]
    expect(btn(p, "가져온 기억 2")).to_have_attribute("aria-pressed", "true")
    p.set_viewport_size({"width": 1363, "height": 936})
    p.reload()
    p.locator("#chat-sidebar .identity").click()
    btn(p, "개인화").click()
    records = p.locator("#memories .data-row").filter(has_text="가져온 기억 · ChatGPT")
    expect(records).to_have_count(2)
    expect(records.filter(has_text="별칭은 가람입니다.")).to_have_count(1)
    btn(p, "가져온 기억 2").click()
    expect(p.locator(".memory-group")).to_have_count(2)
    p.locator(".memory-heading").evaluate("e=>e.scrollIntoView()")
    p.locator("dialog.memories").screenshot(path=dest / "memory-list.png")
    query = p.get_by_label("기억 검색", exact=True)
    query.fill("독서회")
    expect(records).to_have_count(1)
    query.fill("")
    p.get_by_label("기억 분류", exact=True).select_option("1")
    expect(records).to_have_count(1)
    btn(records, "수정").click()
    form = p.locator(".preference-form")
    form.get_by_label("기억 활용 방식").select_option("default")
    form.locator("textarea").fill("별칭은 가람으로 씁니다.")
    btn(form, "저장").click()
    expect(records).to_contain_text("직접 수정")
    expect(records).to_contain_text("독서회에서만")
    expect(p.locator(".memory-group")).to_have_text("기본으로 참고 1")
    p.get_by_label("기억 분류", exact=True).select_option("")
    launch.click()
    review()
    expect(modal.get_by_role("checkbox").last).to_be_disabled()
    btn(modal, "취소").click()
    expect(launch).to_be_focused()
    assert len(imports) == 2 and not sends
    p.keyboard.press("Escape")
    p.get_by_role("combobox", name="대화 모델").select_option("luna")
    luna.replies = ["회의 일정은 내일입니다."]
    p.get_by_label("메시지", exact=True).fill("회의 일정 확인")
    btn(p, "전송").click()
    evidence = p.locator("article .memory-sources")
    expect(evidence).to_have_count(1, timeout=20000)
    assert "결론을 먼저" in str(luna.inputs[-1]) and "가람으로" not in str(luna.inputs[-1])
    evidence.locator("summary").click()
    expect(evidence).to_contain_text("가져온 기억 1개 전달됨")
    evidence.screenshot(path=dest / "memory-delivery.png")
    evidence.get_by_role("button").filter(has_text="ChatGPT").click()
    expect(p.locator("dialog.evidence")).to_contain_text("결론을 먼저")
    p.keyboard.press("Escape")
    btn(evidence, "가져온 기억 관리").click()
    expect(btn(p, "가져온 기억 2")).to_have_attribute("aria-pressed", "true")
    btn(records.filter(has_text="결론을 먼저"), "사용 중지").click()
    expect(records.filter(has_text="결론을 먼저")).to_contain_text("다시 사용")
    p.keyboard.press("Escape")
    expect(evidence).to_have_count(0)
    print("PASS memory import, mobile, retry, dedup, scope, edit, mock input, answer references and deactivation")


def check_editor_clipboard(p):
    from scripts.galpi_file_menu_check import check_frame_policy

    frame = p.frame_locator("iframe")
    check_frame_policy(frame)
    # Exercise Chrome's real clipboard across tabs. A failed copy can otherwise
    # look successful when paste reuses the previous clipboard contents.
    pad = p.context.new_page()
    try:
        pad.set_content("<textarea>한글</textarea>")
        field = pad.locator("textarea")
        field.press("Control+a")
        field.press("Control+c")
        p.bring_to_front()
        frame.locator("#pages .page").first.click(position={"x": 120, "y": 121})
        p.keyboard.press("Control+v")
        expect(frame.locator("#pages svg text").filter(has_text="글").first).to_be_visible()
        p.keyboard.type("123")
        p.keyboard.press("Shift+Home")
        p.keyboard.press("Control+c")
        pad.bring_to_front()
        field.fill("")
        field.press("Control+v")
        expect(field).to_have_value("한글123")
    finally:
        pad.close()
        p.bring_to_front()
    print("PASS personal editor cross-tab paste and copy", flush=True)


def check_editor_http(context):
    # Fail the module itself, before Onedit can announce startup success or
    # failure. Only the empty editor GET may be repeated, never the ticket.
    for codes in ([502], [502, 504], [403]):
        p = context.new_page()
        paths, failed = [], []

        def fault(route):
            req = route.request
            path = urlsplit(req.url).path
            paths.append((req.method, path))
            if (path.startswith("/ai/editor/assets/") and "workspace-startup-" in path
                    and len(failed) < len(codes)):
                failed.append(codes[len(failed)])
                return route.fulfill(status=failed[-1], body="")
            route.fallback()

        p.route("**/*", fault)
        if codes == [502]:
            p.goto(SITE)
            expect(p.locator(".onedit-pane.tucked")).to_have_attribute("data-editor-ready", "true")
            btn(p,"온편집 열기").click()
            expect(p.frame_locator("iframe").locator("#pages svg").first).to_be_visible()
            check_editor_clipboard(p)
        else:
            with p.expect_request(lambda req: req.url.endswith("/onedit/close")):
                p.goto(SITE)
            expect(p.locator("iframe")).to_have_count(0)
        assert failed == codes
        assert paths.count(("GET", "/ai/editor/")) == (1 if codes == [403] else 2)
        assert paths.count(("POST", "/galpi-connect")) == 1
        assert sum(path.endswith("/onedit/session") for _, path in paths) == 1
        p.close()
    print("PASS editor startup 502 recovers once, repeated failure stops, 403 never retries", flush=True)

    # A fresh tab for the library does not need an editor. Hold the startup
    # script on return to chat and check the frame is gone *before* DELETE.
    p = context.new_page()
    held, leaving, errors, frames = [], [], [], []
    def leave(route):
        req = route.request
        path = urlsplit(req.url).path
        if "workspace-startup-" in path:
            frames.append(req.frame)
            if not held:
                held.append(route)
                return
        if path == "/work/session" and req.method == "DELETE":
            leaving.append(frames[-1].is_detached())
            if len(leaving) == 1:
                return route.fulfill(status=503, body="{}")
        route.fallback()

    p.route("**/*", leave)
    p.on("response", lambda r: errors.append(r.status) if r.status in (401,403) else None)
    p.goto(SITE)
    btn(p,"문서함").click()
    expect(p.locator("#library")).to_be_visible()
    p.wait_for_timeout(500)
    assert not held and not p.locator("iframe").count()
    with p.expect_request(lambda req:"workspace-startup-" in req.url):
        p.keyboard.press("Escape")
    for attempt in range(2):
        p.locator("#chat-sidebar .identity").click()
        with p.expect_response(lambda r:r.request.method=="DELETE" and urlsplit(r.url).path=="/work/session"):
            btn(p,"로그아웃").click()
        if attempt == 0:
            assert leaving == [True]
            held[0].abort()
            expect(p.locator(".onedit-pane.tucked")).to_have_attribute("data-editor-ready","true")
    expect(p.get_by_role("link",name="로그인",exact=True)).to_be_visible()
    assert leaving == [True, True] and not errors, (leaving, errors)
    p.close()
    print("PASS library defers preload, logout cancels startup before DELETE and failed logout restores preload", flush=True)


def save_doc(page, name=None, before_confirm=None):
    if btn(page,"저장 옵션").count():
        if not name:
            btn(page,"저장").click()
            return
        btn(page,"저장 옵션").click()
        btn(page,"이름 변경").click()
        dialog=page.get_by_role("dialog",name="이름 변경",exact=True)
    else:
        btn(page,"저장").click()
        dialog=page.get_by_role("dialog",name="문서 저장",exact=True)
    expect(dialog).to_be_visible()
    if name is not None:
        dialog.get_by_label("파일명").fill(name)
    if before_confirm:
        before_confirm()
    btn(dialog,"저장").click()
    expect(dialog).to_have_count(0)



def check_versions(page,library,visits,workspace_title):
    picker=library.get_by_label("업무공간 파일 첨부",exact=True)
    def sample(name,price):
        return {"name":name, "mimeType":"text/plain",
                "buffer":f"야간 개장\n입장료 {price}원\n매주 수요일".encode()}
    before="도서관 운영계획_v1.txt"
    after="도서관 운영계획_v2.txt"
    cards=library.locator(".document-tile").filter(has_text="도서관 운영계획")
    doc=page.locator(".file-drawer")
    def inspect(version):
        cards.locator(".tile-face").click()
        expect(doc).to_be_visible()
        btn(doc,"버전 관리").click()
        if version>1:
            expect(doc.locator(".edition-list button")).to_have_count(version)
    def leave():
        page.keyboard.press("Escape")
        expect(doc).not_to_be_visible()
    start=len(visits)
    picker.set_input_files(sample(before,400))
    expect(cards).to_have_count(1)
    assert not [(m,u) for m,u in visits[start:] if m=="GET" and u.endswith(("/files","/memories","/me","/versions"))]
    inspect(1)
    # Version management must not depend on unrelated personalization reads.
    checkpoint=len(visits)
    btn(doc,"확정본 지정").click()
    expect(cards).to_contain_text("확정본")
    expect(library.locator(".version-toast")).to_contain_text("v1 확정본 지정 완료")
    assert not any(url.endswith("/memories") for _,url in visits[checkpoint:])
    picker.set_input_files(sample(after,500))
    expect(cards).to_have_count(2)
    expect(library.locator(".version-hint")).to_be_visible()
    if os.getenv("VERSION_CAPTURES"):
        page.screenshot(path=str(Path(os.environ["VERSION_CAPTURES"])/"suggestion.png"))
    hint = btn(library.locator(".version-hint"),"묶기")
    hint.click()
    preview = page.get_by_role("dialog",name="한 문서로 묶을까요?")
    expect(preview.locator("h3")).to_have_text(after)
    expect(preview.locator("li").first).to_contain_text(after)
    expect(preview.locator("li").last).to_contain_text(before)
    btn(preview,"취소").click()
    expect(cards).to_have_count(2)
    hint.click()
    btn(preview,"문서 묶기").click()
    expect(cards).to_have_count(1)
    expect(cards).to_contain_text("이전 버전 확정")
    anchor=len(visits)

    def check_access(allowed):
        inspect(2)
        # Independent uploads retain their original version numbers after grouping.
        for name in (before,after):
            doc.locator(".edition-list button").filter(has_text=name).click()
            expect(doc.locator("h3").first).to_have_text(name)
            attach=btn(doc,"대화에 첨부 · v1")
            if allowed:
                expect(attach).to_be_enabled()
            else:
                expect(attach).to_be_disabled()
                assert "업무 범위와 다릅니다" in attach.get_attribute("title")
    def discovery(notice):
        leave()
        library.get_by_role("switch",name=workspace_title+" 일반 대화에서도 자동 참조").click()
        expect(library.locator(".workspace-feedback")).to_contain_text(notice)
    check_access(False)
    discovery("일반 대화에서도 이 공간의 자료를 참조합니다.")
    check_access(True)
    btn(doc,"관리 · 공유").click()
    if os.getenv("CHECK_VERSION_ACCESS"):
        btn(doc,"보관").click()
        archive=page.get_by_role("dialog",name="문서를 보관할까요?",exact=True)
        expect(archive).to_contain_text(after)
        expect(archive).to_contain_text("AI 검색")
        btn(archive,"취소").click()
        expect(archive).not_to_be_visible()
        assert not any(u.endswith("/workspace-hub/archive") for _,u in visits[start:])
        print("PASS archive cancellation did not write or change access")
    btn(doc,"이동").click()
    doc.get_by_label(after+" 업무공간 이동",exact=True).select_option("")
    confirm=page.get_by_role("dialog",name="업무공간 이동",exact=True)
    expect(confirm).to_contain_text("모든 버전")
    btn(confirm,"취소").click()
    expect(btn(doc,"대화에 첨부 · v1")).to_be_enabled()
    discovery("일반 대화에서 자동 참조를 껐습니다.")
    check_access(False)
    print("PASS both versions outside scope, enabled after permission and cancellation, blocked after revocation")
    assert any(u.endswith("/versions") for m,u in visits[anchor:] if m=="GET")
    assert not any(u.endswith("/versions/compare") for _,u in visits[start:])
    btn(doc,"변경 내용 비교").click()
    expect(doc.locator(".diff-before")).to_contain_text("400원")
    expect(doc.locator(".diff-after mark")).to_contain_text("500원")
    btn(doc,"숫자가 바뀐 부분만 보기 (1)").click()
    expect(doc.locator(".diff-before mark")).to_contain_text("400원")
    btn(doc,"전체 변경 보기").click()
    assert sum(u.endswith("/versions/compare") for _,u in visits[start:])==1
    assert library.evaluate("el=>el.scrollWidth<=el.clientWidth")
    if os.getenv("VERSION_CAPTURES"):
        page.screenshot(path=str(Path(os.environ["VERSION_CAPTURES"])/"workspace.png"))
    page.set_viewport_size({"width":390,"height":844})
    doc.locator(".diff-after").scroll_into_view_if_needed()
    assert library.evaluate("el=>el.scrollWidth<=el.clientWidth")
    if os.getenv("VERSION_CAPTURES"):
        page.screenshot(path=str(Path(os.environ["VERSION_CAPTURES"])/"mobile.png"))
    btn(doc,"비교 닫기").click()
    if os.getenv("CHECK_VERSION_ACCESS") and not os.getenv("CHECK_VERSION_ADD"):
        doc.locator(".edition-list button").filter(has_text="확정본").click()
        compare=btn(doc,"변경 내용 비교")
        meta=doc.locator(".version-help")
        expect(meta).to_be_visible()
        pos=compare.bounding_box()
        assert pos["y"]+pos["height"]<=meta.bounding_box()["y"]
        btn(doc,"이 버전으로 복원").click()
        modal=page.get_by_role("dialog",name="v1 복원",exact=True)
        colors=btn(modal,"v1 복원").evaluate("(b)=>[getComputedStyle(b).color,getComputedStyle(b).backgroundColor]")
        assert colors==["rgb(255, 255, 255)", "rgb(23, 76, 164)"],colors
        btn(modal,"취소").click()
        btn(doc,"확정 해제").click()
        modal=page.get_by_role("dialog",name="v1의 확정을 해제할까요?",exact=True)
        btn(modal,"취소").click()
        btn(doc,"확정 해제").click()
        btn(modal,"확정 해제").click()
        expect(library.locator(".version-toast")).to_contain_text("v1 확정 해제 완료")
        expect(doc).not_to_be_visible()
        cards.locator(".tile-face").click()
        btn(doc,"버전 관리").click()
        doc.locator(".edition-list button").last.click()
        btn(doc,"관리 · 공유").click()
        delete=btn(doc,before+" v1 삭제")
        delete.click()
        confirm=page.get_by_role("dialog",name="v1을 휴지통으로 옮길까요?",exact=True)
        btn(confirm,"취소").click()
        delete.click()
        btn(confirm,"휴지통으로 이동").click()
        expect(confirm).not_to_be_visible()
        expect(doc).not_to_be_visible()
        assert any(m=="POST" and u.endswith("/workspace-bin") for m,u in visits[start:])
        print("PASS version layout, restore contrast, unconfirm and trash confirmations")
        page.set_viewport_size({"width":1440,"height":900})
        return
    doc.locator(".edition-list button").filter(has_text=before).click()
    btn(doc,"이 버전으로 복원").click()
    restore = page.get_by_role("dialog", name="v1 복원", exact=True)
    expect(restore).to_be_visible()
    expect(btn(restore,"취소")).to_be_focused()
    page.keyboard.press("Escape")
    expect(restore).to_have_count(0)
    expect(btn(doc,"이 버전으로 복원")).to_be_visible()
    btn(doc,"이 버전으로 복원").click()
    btn(restore, "v1 복원").click()
    expect(doc).not_to_be_visible()
    inspect(3)
    btn(doc,"개요 · AI 설정").click()
    expect(doc.locator(".drawer-info")).to_contain_text("이전 버전 복원")
    btn(doc,"버전 관리").click()
    for decision_label in ("취소", "버전 추가"):
        doc.get_by_label("새 버전 파일",exact=True).set_input_files(sample("도서관 운영계획 최종.txt",600))
        approval = page.get_by_role("dialog", name="다른 이름의 파일을 추가할까요?")
        expect(approval).to_contain_text("도서관 운영계획 최종.txt")
        btn(approval, decision_label).click()
        if decision_label == "취소":
            expect(doc.locator(".edition-list button")).to_have_count(3)
    expect(doc).not_to_be_visible()
    inspect(4)
    btn(doc,"따로 분리").click()
    decision=page.get_by_role("dialog",name="이 버전만 별도 문서로 분리할까요?")
    expect(decision).to_contain_text("도서관 운영계획 최종.txt")
    btn(decision,"취소").click()
    expect(doc.locator(".edition-list button")).to_have_count(4)
    btn(doc,"따로 분리").click()
    btn(decision,"분리").click()
    expect(cards).to_have_count(2)
    cards.filter(has_text=before).locator(".tile-face").click()
    btn(doc,"버전 관리").click()
    expect(doc.locator(".edition-list button")).to_have_count(3)
    leave()
    page.set_viewport_size({"width":1440,"height":900})
    print("PASS suggested version merge, confirmation, desktop/mobile compare, restore, add, split",flush=True)


def watch_document_previews(page):
    page.evaluate("""() => {
      window.previewProbe?.disconnect();
      window.previewHits = 0;
      window.previewProbe = new MutationObserver(records => {
        for (const record of records) for (const node of record.addedNodes) {
          if (node instanceof Element && (node.matches('dialog.doc-review,dialog.press-panel') ||
              node.querySelector('dialog.doc-review,dialog.press-panel'))) window.previewHits++;
        }
      });
      window.previewProbe.observe(document.body,{childList:true,subtree:true});
    }""")


def expect_no_document_previews(page):
    assert page.evaluate("window.previewHits") == 0
    page.evaluate("window.previewProbe.disconnect()")
    expect(page.locator(".doc-review,.press-panel")).to_have_count(0)


class RecordedEditor(GemmaEditor):
    """Preserve the editor-only accounting route without a network transport."""
    key = "fixture/editor"

    def __init__(self):
        self.inputs = []
        self.replies = []

    def client(self, **kwargs):
        raise AssertionError("browser_fixture_is_offline")

    def format_stream(self, inputs, cap):
        return Recorder.stream(self, inputs, [], True, cap)


def check_formatted_manuscript(p, solar, editor, site, manual=False):
    def calls():
        with site.work.state.store.db() as db:
            return dict(db.pg.execute("""
                SELECT model, sum(calls) FROM galpi_model_usage
                WHERE account_id = (SELECT workspace FROM galpi_accounts WHERE email = %s)
                GROUP BY model""", (EMAIL,)))

    msg = p.get_by_label("메시지", exact=True)
    combo = p.get_by_role("combobox", name="대화 모델")
    btn(p, "새 대화 시작").click()
    combo.select_option("solar")
    report = "## 독서 모임 운영 계획\n\n### 추진 방향\n\n○ **(운영)** 12월 시범 적용\n\n### 추진일정\n\n| 시기 | 주요 내용 |\n| --- | --- |\n| 12월 | 모임 접수 |"
    manuscript = "12월 시범 운영을 위해 독서 모임 신청을 받습니다."
    start, edits = len(solar.inputs), len(editor.inputs)
    solar.replies = [manuscript]
    editor.replies = [report]
    if manual:
        report_option = p.get_by_role("listbox", name="스킬 바로가기").get_by_role("option", name="보고서", exact=True)
        for shortcut in ("/policy-report", "/기획보고서", "/보고서"):
            msg.fill(shortcut)
            expect(report_option).to_be_visible()
        report_option.click()
    else:
        solar.replies.insert(0, action("writing_method", "fixture-method", method=published_key("policy-report")))
    count_before = p.locator(".doc-card").count()
    before = calls()
    msg.fill("독서 모임 기획보고서를 작성해 줘.")
    btn(p, "전송").click()
    expect(p.locator(".doc-card")).to_have_count(count_before+1)
    expect(p.locator("article .applied-writing")).to_have_count(0)
    expect(p.locator("article .author").last).to_have_text("온AI · Gemma 4 편집")
    assert len(solar.inputs)-start == (1 if manual else 2)
    assert len(editor.inputs) == edits + 1
    after = calls()
    delta = {m: int(after.get(m, 0) - before.get(m, 0)) for m in before.keys() | after.keys()}
    assert {m: n for m, n in delta.items() if n} == {
        "solar": len(solar.inputs) - start, "gemma": len(editor.inputs) - edits,
    }, delta
    print("PASS recorded calls match usage", "solar", delta["solar"], "gemma", delta["gemma"])
    assert POLICY_SHAPE.splitlines()[0] not in str(solar.inputs[-1])
    assert POLICY_SHAPE in editor.inputs[-1][-1]["content"]
    assert [item["role"] for item in editor.inputs[-1]]==["user","assistant","user"]
    assert editor.inputs[-1][1]["content"] == manuscript
    expect(p.locator("article .markdown").last).to_contain_text("독서 모임 운영 계획")
    btn(p,"최초 원고 보기").click()
    draft = p.get_by_role("dialog",name="최초 원고",exact=True)
    original = draft.locator("section").filter(has=p.get_by_role("heading", name="최초 원고", exact=True))
    edited = draft.locator("section").filter(has=p.get_by_role("heading", name="편집 결과", exact=True))
    expect(original.locator(".markdown")).to_have_text(manuscript)
    expect(edited.locator(".markdown")).to_contain_text("독서 모임 운영 계획")
    p.keyboard.press("Escape")
    expect(draft).to_have_count(0)
    expect(btn(p,"공공보고서 미리보기")).to_have_count(0)
    print("PASS first draft available separately from final report", "manual" if manual else "auto",flush=True)


def check_recoverable_manuscript(p, solar, editor, sends):
    msg = p.get_by_label("메시지", exact=True)
    combo = p.get_by_role("combobox", name="대화 모델")
    # An acknowledgement from the formatting stage is not a final document.
    # The original can still be recovered by the user after reopening the chat.
    p.locator("#chat-sidebar .new-chat").click()
    combo.select_option("solar")
    case = "통행로 개방 기획보고서 작성"
    answer = "통행로는 점검 후 다시 엽니다."
    solar.replies = [action("writing_method", "format-test", method=published_key("policy-report")),
                     answer]
    editor.replies = ["확인했습니다."]
    msg.fill(case)
    btn(p,"전송").click()
    expect(p.locator("article .notice").last).to_contain_text("최초 원고 보기")
    p.reload()
    expect(msg).to_be_enabled()
    p.locator("#chat-sidebar .chat-row").filter(has_text=case).click()
    expect(p.locator("article .notice").last).to_contain_text("최초 원고 보기")
    expect(p.locator("article .markdown, article .doc-card")).to_have_count(0)
    assert not solar.replies
    offset = len(sends)
    msg.fill("보내지 않은 내용")
    btn(p,"최초 원고 보기").click()
    draft = p.get_by_role("dialog",name="최초 원고",exact=True)
    expect(draft.locator(".markdown")).to_have_text(answer)
    p.once("dialog",lambda dialog:dialog.dismiss())
    btn(draft,"입력창으로 복구").click()
    expect(msg).to_have_value("보내지 않은 내용")
    p.once("dialog",lambda dialog:dialog.accept())
    btn(draft,"입력창으로 복구").click()
    expect(draft).to_have_count(0)
    expect(msg).to_have_value(answer)
    expect(msg).to_be_focused()
    assert len(sends)==offset
    msg.fill("")
    print("PASS incomplete formatting preserves a recoverable manuscript without resending",flush=True)


def check_speaking_notes(p, luna, editor):
    msg = p.get_by_label("메시지", exact=True)
    p.locator("#chat-sidebar .new-chat").click()
    p.get_by_role("combobox", name="대화 모델").select_option("luna")
    msg.fill("/말씀자료")
    p.get_by_role("listbox", name="스킬 바로가기").get_by_role("option", name="말씀자료", exact=True).click()
    manuscript = "시민 여러분, 반갑습니다. 우리 도서관의 개관을 진심으로 축하합니다."
    start, edits = len(luna.inputs), len(editor.inputs)
    luna.replies = [manuscript]
    msg.fill("개관식에서 낭독할 90초 축사를 작성해 줘.")
    btn(p, "전송").click()
    expect(p.locator(".speech-time").last).to_contain_text("배정 1분 30초")
    expect(p.locator("article .markdown").last).to_have_text(manuscript)
    assert len(luna.inputs) == start + 1 and len(editor.inputs) == edits
    assert "375~412자" in str(luna.inputs[-1])
    expect(btn(p, "최초 원고 보기")).to_have_count(0)
    print("PASS speaking notes single author and separate speech time", flush=True)


def check_press_release(p, luna, editor):
    msg = p.get_by_label("메시지", exact=True)
    combo = p.get_by_role("combobox", name="대화 모델")
    p.locator("#chat-sidebar .new-chat").click()
    combo.select_option("luna")
    press="## 지역 도서관, 주말 독서 프로그램 확대\n\n- 시민의 독서 기회 확대\n\n시립도서관은 12월부터 주말 독서 프로그램을 확대한다. 시민 누구나 참여할 수 있다."
    start, edits = len(luna.inputs), len(editor.inputs)
    luna.replies = [action("writing_method", "press-opening", method=published_key("press-release")), press]
    editor.replies = []
    count_before = p.locator(".doc-card").count()
    msg.fill("도서관 프로그램 확대 보도자료 작성")
    btn(p,"전송").click()
    expect(p.locator(".doc-card")).to_have_count(count_before+1)
    expect(p.locator("article .applied-writing")).to_have_count(0)
    expect(btn(p,"보도자료 서식")).to_have_count(0)
    assert len(luna.inputs) == start + 2 and len(editor.inputs) == edits and not luna.replies
    assert "## 출력 서식" in str(luna.inputs[-1])
    expect(btn(p, "최초 원고 보기")).to_have_count(0)
    watch_document_previews(p)
    p.locator(".doc-card").last.click()
    expect(p.locator(".editor-status")).to_contain_text("새 문서를 만들었습니다",timeout=60000)
    expect_no_document_previews(p)
    expect(p.frame_locator("iframe").locator("#pages svg").first).to_be_visible()
    save_doc(p,"보도자료 직접 열기")
    expect(p.locator(".editor-status")).to_contain_text("저장했습니다")
    print("PASS press-release template opens and saves directly without either preview",flush=True)
    btn(p,"문서 닫기").click()


def check_delivery(page, model, directory):
    """Provider fixtures, real Chromium editor and downloaded files. No XML edits."""
    directory.mkdir(exist_ok=True,parents=True)
    notice="현재 이 대화에서는 .hwp 파일을 직접 첨부할 수 없습니다. 아래는 최종안 본문입니다."
    cases=[
        ("푸른창구 시범운영 검토","전액 시비. 시민협력과 2월 말 선정. 2027년 4~6월 5개 동. 목표치 미정.",
         ["항목|만원","장비|1,350","인력|800","운영|300","합계|2,450"]),
        ("한울과","**정정본 수치**",["구분|금액|인원|담당","가|120|4|가팀","나|90|1|나팀","소계|210|5|1부",
            "다|240|5|다팀","라|100|4|라팀","합계|550|14|전체"]),
        ("누리과","**정정본 수치**",["구분|금액|인원|담당","가|100|4|가팀","나|90|1|나팀","소계|190|5|1부",
            "다|110|6|다팀","라|100|5|라팀","합계|400|16|전체"]),
    ]
    for index,(title,note,rows) in enumerate(cases):
        if index:
            page.locator("#chat-sidebar .new-chat").click()
        page.locator('input[type=file][multiple]').first.set_input_files({
            "name":f"근거{index}.txt","mimeType":"text/plain","buffer":"\n".join(rows).encode()})
        expect(page.locator(".uploads")).to_contain_text(f"근거{index}.txt")
        lines=["| "+rows[0].replace("|"," | ")+" |","| "+" | ".join(["---"]*len(rows[0].split("|")))+" |"]
        for i,row in enumerate(rows[1:]):
            lines.append("| "+" | ".join(cell+(" [S1]" if index and i<5 else "") for cell in row.split("|"))+" |")
        model.replies=[(notice+"\n\n" if not index else "")+"# "+title+"\n\n"+note+"\n\n"+"\n".join(lines)]
        page.get_by_label("메시지",exact=True).fill("첨부 표를 유지해서 한글 파일로 만들어 줘. 별도 안내 문장은 넣지 마.")
        btn(page,"전송").click()
        if index:
            expect(page.locator("details.context-sources").filter(has_text="근거 출처").last).to_be_visible()
        btn(page,"한글 문서로 열기").last.click()
        status=page.locator(".editor-status")
        expect(status.locator(".save-summary")).to_have_text("저장 전")
        btn(page,"저장").click()
        dialog=page.get_by_role("dialog",name="문서 저장")
        name=dialog.get_by_label("파일명").input_value()
        assert name.removesuffix(".hwpx")==title, name
        btn(dialog,"저장").click()
        expect(status).to_contain_text("v1 저장됨")
        with page.expect_download() as download:
            btn(page,"한글 파일 받기").click()
        out=directory/(title+".hwpx")
        download.value.save_as(out)
        with ZipFile(out) as z:
            root=ET.fromstring(z.read("Contents/section0.xml"))
            header=ET.fromstring(z.read("Contents/header.xml"))
        text="".join(root.itertext())
        assert notice not in text and title in text and "[S" not in text and "**" not in text, text[:400]
        tbl=root.find(".//{*}tbl")
        cells=["".join(c.itertext()).strip() for c in tbl.iterfind(".//{*}tc")]
        assert cells==[v for row in rows for v in row.split("|")], cells
        if index:
            bold={c.get("id") for c in header.iterfind(".//{*}charPr") if c.find("{*}bold") is not None}
            assert any("정정본 수치" in "".join(c.itertext()) and c.get("charPrIDRef") in bold for c in root.iterfind(".//{*}run"))
        page.screenshot(path=directory/(title+".png"))
        print("PASS",name,len(cells),"cells",flush=True)
        btn(page,"문서 닫기").click()
        expect(page.locator("iframe:visible")).to_have_count(0)
    page.context.unroute_all(behavior="wait")
    page.context.close()


def check_download_edit(p, faults, held_download):
    blank=p.frame_locator("iframe").locator("#pages svg").first
    blank.click(position={"x":140,"y":130},force=True)
    p.keyboard.type("Galpi memo")
    expect(blank.locator("text").filter(has_text="G").first).to_be_visible()
    assert "Galpi" in "".join(blank.locator("text").all_text_contents())
    expect(p.locator(".editor-status")).to_contain_text("임시 저장됨")
    faults.add("watch_export")
    with p.expect_download() as earlier:
        btn(p,"한글 파일 받기").click()
    for _ in range(100):
        if held_download:
            break
        p.wait_for_timeout(20)
    assert held_download
    blank.click(position={"x":140,"y":130},force=True)
    p.keyboard.press("Home")
    p.keyboard.type("RaceMarker ")
    held_download.pop()()
    expect(btn(p,"한글 파일 받기")).to_be_enabled()
    expect(p.locator(".editor-status")).to_contain_text("임시 저장됨")
    expect(p.locator(".editor-status")).not_to_contain_text("권한")
    with p.expect_download() as later:
        btn(p,"한글 파일 받기").click()
    for download, changed in ((earlier, False), (later, True)):
        with ZipFile(download.value.path()) as z:
            assert z.testzip() is None
            section = z.read("Contents/section0.xml")
            assert b"Galpi" in section and (b"RaceMarker" in section) == changed
    expect(btn(p,"한글 파일 받기")).to_be_enabled()
    print("PASS typing during download cleanup preserves both snapshots and draft saving",flush=True)
    return blank


def check_saved_selection(page, model):
    """Exercise the hosted-account path, including the scoped model retrieval view."""
    import json

    status = page.locator(".editor-status")
    input_box = page.get_by_label("메시지", exact=True)
    glyphs = page.frame_locator("iframe:visible").locator("#pages svg text")
    name = "가상_민원상담"
    page.set_viewport_size({"width":1363, "height":936})
    page.evaluate("localStorage.setItem('galpi-document-split','1')")
    original = "다음 달 미달 원인 분석"
    replacement = "다음 달 전화상담 미달 원인을 분석하고 보완책을 마련"
    report = """# 민원 상담 시범운영 결과보고

## 운영 실적

○ 전화 상담은 **90%**를, 방문 상담은 **105%**를 달성

| 구분 | 목표 | 실적 | 달성률 |
| --- | --- | --- | --- |
| 전화 | 80건 | 72건 | 90% |
| 방문 | 40건 | 42건 | 105% |
| 합계 | 120건 | 114건 | 95% |

## 후속 조치

○ **(미달 원인 분석)** 다음 달 미달 원인 분석

○ 교육 장소는 미정이며, 일정은 추후 안내."""

    def request(question, answer):
        # This fixture supplies replies on Luna only, including after library navigation.
        page.get_by_role("combobox", name="대화 모델").select_option("luna")
        model.replies = [answer]
        input_box.fill(question)
        btn(page, "전송").click()

    def snapshot():
        with page.expect_download() as download:
            btn(page, "한글 파일 받기").click()
        with ZipFile(download.value.path()) as archive:
            assert archive.testzip() is None
            section = ET.fromstring(archive.read("Contents/section0.xml"))
        assert len(section.findall(".//{*}tbl")) == 1
        return [(el.tag, el.text, el.attrib) for el in section.iter()
                if el.tag.endswith(("}t", "}run", "}p", "}cellSpan", "}cellAddr"))]

    def close():
        btn(page, "문서 닫기").click()
        expect(page.locator("iframe:visible")).to_have_count(0)

    def reopen(version):
        close()
        btn(page, "문서함").click()
        page.locator("#library .document-tile").filter(has_text=name).first.locator(".file-open").click()
        expect(page.locator(".doc-selection strong")).to_contain_text(f"{name}.hwpx · v{version}")
        expect(status).to_contain_text("저장한 원본을 열었습니다")
        expect(glyphs.first).to_be_visible()

    def select(text, mode=None):
        # Use the actual glyphs and mouse. Capturing the selection moves focus
        # out of the iframe before the user types the question.
        letters = glyphs.all_text_contents()
        start = "".join(letters).index(text)
        offsets = [0]
        for part in letters:
            offsets.append(offsets[-1] + len(part))
        left = glyphs.nth(offsets.index(start))
        right = glyphs.nth(offsets.index(start + len(text)) - 1)
        left.evaluate('(glyph) => glyph.scrollIntoView({block: "nearest", inline: "nearest"})')
        # Width fitting replaces SVG nodes. Wait for both glyphs to keep
        # the same screen coordinates across two browser paints.
        previous = None
        for _ in range(30):
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
            a, b = left.bounding_box(), right.bounding_box()
            if a and b and (a, b) == previous:
                break
            previous = a, b
        else:
            raise AssertionError("Unstable selection coordinates")
        page.mouse.move(a["x"] + 1, a["y"] + a["height"]/2)
        page.mouse.down()
        page.mouse.move(b["x"] + b["width"] - 1, b["y"] + b["height"]/2, steps=12)
        page.mouse.up()
        if mode is None:
            expect(page.locator(".auto-selection p")).to_have_text(text)
            return
        btn(page, "AI로 수정" if mode=="수정" else "질문하기").click()
        expect(page.locator(".doc-selection p")).to_have_text(text)
        expect(btn(page.locator(".doc-selection"), mode)).to_have_attribute("aria-pressed","true")

    page.get_by_role("combobox", name="대화 모델").select_option("luna")
    request("민원 상담 시범운영 결과보고를 표 포함 한글 문서로 작성해 줘", report)
    percentages = page.locator("article .markdown strong").filter(has_text="%")
    expect(percentages).to_have_text(["90%", "105%"])
    btn(page, "한글 문서로 열기").last.click()
    expect(status.locator(".save-summary")).to_have_text("저장 전", timeout=60000)
    if os.getenv("CHECK_SELECTION_STAGES"):
        for step in ("저장 전", "저장 직후", "재열기"):
            before = snapshot()
            select(original, "수정")
            request(f"선택한 부분을 ‘{replacement}’으로 교체해 줘.", replacement)
            expect(page.locator(".edit-compare.after p")).to_have_text(replacement)
            assert original in "".join(glyphs.all_text_contents())
            btn(page, "문서에 반영").click()
            expect(page.get_by_text("문서에 반영했습니다", exact=True).last).to_be_visible()
            if step=="저장 전" and os.getenv("CHECK_EDITOR_KEYS"):
                # Check the physical shortcut before any click (including download).
                expect(page.locator("iframe:visible")).to_be_focused()
                for shortcut, expected in [("z", original), ("y", replacement), ("z", original)]:
                    page.keyboard.press("Control+"+shortcut)
                    for _ in range(40):
                        page.wait_for_timeout(80)
                        if expected in "".join(glyphs.all_text_contents()):
                            break
                    else:
                        raise AssertionError((shortcut, "".join(glyphs.all_text_contents())[-140:]))
                print("PASS Ctrl+Z/Y/Z after approval without a click",flush=True)
            else:
                expect(status).to_contain_text("임시 저장됨",timeout=20000)
                assert snapshot() == [(k,t.replace(original, replacement) if t else t,a) for k,t,a in before]
                if step == "재열기":
                    save_doc(page)
                    expect(status).to_contain_text("v2 저장됨")
                    reopen(2)
                    assert replacement in "".join(glyphs.all_text_contents())
                    break
                btn(page, "실행 취소").last.click()
                expect(page.get_by_text("실행 취소됨", exact=True).last).to_be_visible()
            assert snapshot() == before
            if step == "저장 전":
                save_doc(page, name)
                expect(status).to_contain_text("v1 저장됨")
            else:
                expect(status).to_contain_text("변경 없음", timeout=20000)
                reopen(1)
        print("PASS selected edits before save, immediately after save and on reopen",flush=True)
        if os.getenv("CHECK_EDITOR_KEYS"):
            mixed = "(미달 원인 분석) "+replacement
            revised = mixed.replace("전화상담", "방문상담")
            before = snapshot()
            select(mixed, "수정")
            request("전화상담만 방문상담으로 변경", revised)
            expect(page.locator(".edit-compare.after p")).to_have_text(revised)
            assert mixed in "".join(glyphs.all_text_contents())
            btn(page, "문서에 반영").click()
            expect(page.get_by_text("문서에 반영했습니다", exact=True).last).to_be_visible()
            expect(status).to_contain_text("임시 저장됨",timeout=20000)
            after=snapshot()
            assert after == [(k,t.replace("전화상담","방문상담") if t else t,a) for k,t,a in before]
            save_doc(page)
            expect(status).to_contain_text("v3 저장됨")
            reopen(3)
            assert revised in "".join(glyphs.all_text_contents())
            print("PASS mixed selection edit, approval, styles and table, v3 reopen",flush=True)
            glyphs.filter(has_text="구").first.click(force=True)
            for key in ("F5","F5","ArrowRight","ArrowRight"):
                page.keyboard.press(key)
            expect(btn(page,"질문하기")).to_be_enabled()
            expect(btn(page,"AI로 수정")).to_be_disabled()
            btn(page,"질문하기").click()
            expect(page.locator(".doc-selection p")).to_contain_text("구분 목표 실적")
            request("선택한 세 셀의 내용을 설명해 줘.", "세 셀 질문 확인")
            expect(page.locator("article .markdown").last).to_have_text("세 셀 질문 확인", timeout=6000)
            assert 'columnSpan' in str(model.inputs[-1])
            print("PASS 3 cell selection for questions only",flush=True)
            if os.getenv("EDITOR_EVIDENCE"):
                dest=Path(os.environ["EDITOR_EVIDENCE"])
                page.screenshot(path=dest/"cell.png")
                with page.expect_download() as download:
                    btn(page,"한글 파일 받기").click()
                download.value.save_as(dest/"mixed.hwpx")
        return
    save_doc(page, name)
    expect(status).to_contain_text("v1 저장됨")
    glyphs.filter(has_text="민").first.click(force=True)
    page.keyboard.press("Control+Home")
    page.keyboard.insert_text("[검토용] ")
    expect(status).to_contain_text("임시 저장됨")
    save_doc(page)
    expect(status).to_contain_text("v2 저장됨")
    saved = snapshot()
    close()
    btn(page,"새 대화 시작").click()
    page.locator("#chat-sidebar .thread-item").filter(has_text="시범운영").first.locator("button").first.click()
    expect(percentages).to_have_text(["90%", "105%"])
    btn(page, "이 대화의 저장본 v1 열기").click()
    expect(page.locator(".doc-selection strong")).to_have_text(f"대화 연결됨 · {name}.hwpx · v1")
    expect(glyphs.first).to_be_visible()
    assert "[검토용]" not in "".join(glyphs.all_text_contents())
    reopen(2)
    pane = page.locator(".onedit-pane:visible")
    expect(status.locator(".save-summary")).to_have_text("v2 저장됨 · 미분류")
    info = status.locator(".editor-info")
    info.click()
    expect(info).to_contain_text("v2", use_inner_text=True)
    info.click()
    expect(page.get_by_label("화면 배치", exact=True)).to_have_count(0)
    expect(page.locator(".topbar .editor-toggle")).to_have_count(0)
    original_width = pane.bounding_box()["width"]
    assert 1363*.55 <= original_width <= 1363*.65
    btn(pane, "문서만 보기").click()
    expect(page.locator("#chat-workspace")).to_be_hidden()
    btn(pane, "분할 보기로 돌아가기").click()
    expect(page.locator("#chat-workspace")).to_be_visible()
    assert abs(pane.bounding_box()["width"] - original_width) < 2
    select("[검토용]", "질문")
    request("선택한 다섯 글자 그대로 답해 줘", "[검토용]")
    expect(page.locator("article .markdown").last).to_have_text("[검토용]")
    assert "[검토용]" in str(model.inputs[-1])
    if btn(page, "선택 영역 해제").count():
        btn(page, "선택 영역 해제").click()
    select(original, "수정")
    request(f"‘{replacement}’으로 교체해 줘", replacement)
    expect(page.locator(".edit-compare.after p")).to_have_text(replacement)
    btn(page.get_by_role("dialog", name="선택한 부분 수정"), "취소").click()
    assert snapshot() == saved
    reopen(2)
    request(f"표 뒤 후속 조치에서 “{original}”을 “{replacement}”으로 교체해 줘.", replacement)
    expect(page.locator(".edit-compare.after p")).to_have_text(replacement)
    btn(page, "문서에 반영").click()
    expect(page.get_by_text("문서에 반영했습니다", exact=True)).to_be_visible()
    save_doc(page)
    expect(status).to_contain_text("v3 저장됨")
    reopen(3)
    assert replacement in "".join(glyphs.all_text_contents())
    assert any(original in (t or "") for _, t, _ in saved)
    assert snapshot() == [(k, t.replace(original, replacement) if t else t, a) for k, t, a in saved]
    calls = len(model.inputs)
    request("표 뒤 후속 조치에서 “미달 원인”을 “점검 사항”으로 교체해 줘.", "점검 사항")
    expect(page.get_by_text("수정할 위치를 한 곳으로 확인하지 못해", exact=False).first).to_be_visible()
    assert len(model.inputs) == calls
    assert "점검 사항" not in "".join(glyphs.all_text_contents())
    reopen(3)
    current = snapshot()
    select("[검토용]", "수정")
    request("선택한 부분을 [시범용]으로 바꿔 줘", "[시범용]")
    expect(page.locator(".edit-compare.after p")).to_have_text("[시범용]")
    btn(page, "문서에 반영").click()
    expect(page.get_by_text("문서에 반영했습니다", exact=True)).to_be_visible()
    save_doc(page)
    expect(status).to_contain_text("v4 저장됨")
    reopen(4)
    assert "[시범용]" in "".join(glyphs.all_text_contents())
    assert snapshot() == [(k, t.replace("[검토용]", "[시범용]") if t else t, a) for k, t, a in current]
    sentence = "교육 장소는 미정이며, 일정은 추후 안내."
    before = snapshot()
    calls = len(model.inputs)
    select(sentence)
    btn(page, "선택 영역 해제").click()
    expect(page.locator(".auto-selection")).to_have_count(0)
    select("[시범용]")
    select(sentence)
    assert len(model.inputs) == calls
    request("장소가 정해졌나요? 원문 두 글자로 답해 줘.", "미정")
    expect(page.locator("article .markdown").last).to_have_text("미정")
    expect(page.locator(".edit-compare")).to_have_count(0)
    assert snapshot() == before
    select("[시범용]")
    select(sentence)
    updated = sentence.replace("미정", "제1교육장")
    request("미정만 제1교육장으로 바꿔 줘. 나머지 글자와 기호는 그대로 둬.",
            json.dumps({"selectionReplacement":updated}, ensure_ascii=False))
    expect(page.locator(".edit-compare.after p")).to_have_text(updated)
    btn(page, "문서에 반영").click()
    expect(status.locator(".save-summary")).to_have_text("저장 전 · 마지막 저장본 v4 · 미분류")
    save_doc(page)
    expect(status).to_contain_text("v5 저장됨")
    reopen(5)
    assert updated in "".join(glyphs.all_text_contents())
    assert snapshot() == [(k, t.replace(sentence, updated) if t else t, a) for k, t, a in before]
    print("PASS layouts, both selection actions, cancellation, ambiguity, precise edit and v3/v4/v5 reopen", flush=True)


def check_original(page, model, directory):
    """Synthetic model output, actual editor, private account and downloaded HWPX."""
    directory.mkdir(exist_ok=True, parents=True)
    msg = page.get_by_label("메시지", exact=True)
    status = page.locator(".editor-status")
    def request(text, answer):
        model.replies = [answer]
        msg.fill(text)
        btn(page,"전송").click()

    def open_library():
        if btn(page,"불러오기").is_visible():
            btn(page,"불러오기").click()
        else:
            page.frame_locator("iframe:visible").locator("#host-open-button").click()
        page.get_by_role("dialog",name="불러오기").get_by_text("문서함에서",exact=True).click()

    def receive(name):
        with page.expect_download() as download:
            btn(page,"한글 파일 받기").click()
        download.value.save_as(directory/name)

    def inspect(name):
        with ZipFile(directory/name) as z:
            root = ET.fromstring(z.read("Contents/section0.xml"))
        assert len(list(root.iterfind(".//{*}tbl")))==1
        return [(i.text,i.attrib) for i in root.iter() if i.tag.endswith(("}t","}run","}p","}cellSpan","}cellAddr"))]

    def close():
        btn(page,"문서 닫기").click()
        expect(page.locator("iframe:visible")).to_have_count(0)

    request("독서회 안내 작성", "## 독서회 안내\n\n모집 정원은 36명입니다.\n\n작년 참석자는 36명입니다.\n\n| 담당 | 일시 |\n| --- | --- |\n| 사서팀 | 4월 8일 |")
    btn(page,"한글 문서로 열기").click()
    expect(status.locator(".save-summary")).to_have_text("저장 전")
    save_doc(page,"독서회")
    expect(status).to_contain_text("v1 저장됨")
    receive("original.hwpx")
    close()
    btn(page,"새 대화 시작").click()
    q = "지금 첨부한 파일에서 모집 정원 36명만 40명으로 바꿔서 한글 파일로 줘. 다른 건 그대로 둬."
    msg.fill(q)
    btn(page,"전송").click()
    btn(page.locator(".compose-help"),"문서함에서 선택").click()
    picked=page.locator("#library .file-entry").filter(has_text="독서회").first
    expect(picked.locator(".file-attach")).to_be_visible()
    page.keyboard.press("Escape")
    btn(page,"문서함").click()
    tile=page.locator("#library .document-tile").filter(has_text="독서회").first
    expect(tile.locator(".file-open")).to_be_visible()
    expect(tile.locator(".file-attach")).to_be_visible()
    tile.locator(".tile-face").click()
    entry=page.locator(".file-drawer")
    btn(entry,"버전 관리").click()
    btn(entry,"확정본 지정").click()
    expect(tile).to_contain_text("확정본")
    tile.locator(".file-attach").click()
    expect(msg).to_have_value(q)
    page.locator(".uploads .remove-attachment").first.click()
    btn(page,"전송").click()
    btn(page.locator(".compose-help"),"문서함에서 선택").click()
    picked.locator(".file-attach").click()
    expect(msg).to_have_value(q)
    print("PASS no substitute file, preserved question, attach and detach v1",flush=True)
    request(q, "직접 수정할 수 없습니다. **40명**으로 수정해 주세요. [S1] [S2] [S3] [S4] [S5] [S6]")
    change=page.get_by_role("button", name="수정본 만들기 · 36명 → 40명")
    expect(change).to_be_visible()
    expect(btn(page,"한글 문서로 열기")).to_have_count(0)
    citation=page.locator("article").last.locator('details.context-sources:has(> summary:text("참고한 자료"))').first
    citation.locator("summary").click()
    print("evidence candidates",citation.locator("button").all_text_contents(),flush=True)
    citation.locator("button").filter(has_text="2번째 문단").first.click()
    origin=page.get_by_role("dialog",name="출처 원문")
    expect(origin.locator("pre")).to_contain_text("미분류 · v1 · 확정본")
    expect(origin.locator("pre")).to_contain_text("모집 정원은 36명입니다.")
    expect(origin.locator("pre")).not_to_contain_text("Contents/section")
    expect(origin.locator("details:not([open]) code")).to_contain_text("Contents/section")
    expect(btn(origin,"이 버전 원본 다운로드")).to_be_visible()
    page.screenshot(path=directory/"evidence.png")
    btn(page,"원문 닫기").click()
    change.click()
    candidates=page.get_by_role("dialog",name="바꿀 위치 선택")
    expect(candidates.or_(page.locator(".edit-compare.after"))).to_be_visible()
    expect(candidates.get_by_role("button",name="본문 문단")).to_have_count(2)
    candidates.get_by_role("button",name="본문 문단").filter(has_text="모집 정원").click()
    try:
        expect(page.locator(".edit-compare.after")).to_contain_text("40명")
    except Exception:
        print(status.inner_text(),page.locator("[role=dialog]").all_inner_texts(),flush=True)
        raise
    expect(page.locator(".edit-compare").first).to_contain_text("36명")
    page.screenshot(path=directory/"proposal.png")
    btn(page.get_by_role("dialog",name="선택한 부분 수정"),"취소").click()
    btn(page,"수정안 다시 보기").click()
    expect(page.locator(".edit-compare.after")).to_contain_text("40명")
    btn(page,"문서에 반영").click()
    expect(page.get_by_text("문서에 반영했습니다",exact=True)).to_be_visible()
    for command,label in (("실행 취소","실행 취소됨"),("다시 실행","다시 적용됨")):
        btn(page,command).click()
        expect(page.get_by_text(label,exact=True)).to_be_visible()
    print("PASS named paragraph only, cancelled proposal re-opened, undo and redo",flush=True)
    expect(status).to_contain_text("편집 중 · 마지막 저장본 v1")
    open_library()
    picker=page.get_by_role("dialog",name="문서함에서 열기")
    expect(picker.locator(".doc-line")).to_have_count(1)
    expect(btn(picker,"저장본 v1 다시 열기")).to_be_visible()
    picker.get_by_text("편집 중 · 돌아가기").click()
    msg.fill("오른쪽에 열린 문서를 내 컴퓨터에 한글 파일로 받으려면 어디 눌러야 돼?")
    btn(page, "전송").click()
    with page.expect_download() as download:
        btn(page.locator(".compose-help"),"한글 파일 받기").click()
    assert "수정본" in download.value.suggested_filename
    download.value.save_as(directory/"working.hwpx")
    msg.fill("")
    expect(status).to_contain_text("편집 중 · 마지막 저장본 v1")
    btn(page,"저장").click()
    dialog=page.get_by_role("dialog",name="문서 저장")
    expect(dialog).to_contain_text("미분류에 새 버전으로 저장 · 확정본 v1 유지")
    page.screenshot(path=directory/"save.png")
    btn(dialog,"저장").click()
    expect(status).to_contain_text("v2 저장됨")
    btn(page,"편집창 접기").click()
    expect(page.get_by_text("다시 적용됨",exact=True)).to_be_visible()
    btn(page,"온편집 열기").click()
    expect(page.get_by_text("수정할 부분을 다시 선택하세요.",exact=False)).to_have_count(0)
    receive("saved.hwpx")
    open_library()
    btn(picker,"저장본 v2 다시 열기").click()
    expect(picker).to_have_count(0)
    expect(status).to_contain_text("v2 저장됨")
    receive("reopen.hwpx")
    before=inspect("original.hwpx")
    assert str(before).count("36명")==2 and "사서팀" in str(before)
    for name in ("working.hwpx","saved.hwpx","reopen.hwpx"):
        assert str(inspect(name))==str(before).replace("36명","40명",1)
    print("PASS approval, title, table, unchanged paragraphs and styles, working download, saved v2 and reopen",flush=True)
    close()
    btn(page,"문서함").click()
    library=page.locator("#library")
    entry=library.locator(".document-tile").filter(has_text="독서회").first
    expect(entry).to_contain_text("v2")
    entry.locator(".tile-face").click()
    history=page.locator(".file-drawer")
    btn(history,"버전 관리").click()
    expect(history.locator(".edition-list button")).to_have_count(2)
    btn(history,"변경 내용 비교").click()
    expect(history.locator(".diff-before mark strong")).to_have_text("36명")
    expect(history.locator(".diff-after mark strong")).to_have_text("40명")
    page.screenshot(path=directory/"compare.png")
    btn(history,"관리 · 공유").click()
    btn(history,"팀 공간에 복사").click()
    # Seed a pre-existing team through the retained account API.
    assert page.evaluate("""async () => {
        const {workspace}=await (await fetch('/work/session')).json();
        return (await fetch('/work/luna/api/teams',{method:'POST',
            headers:{'Content-Type':'application/json','X-Galpi-Workspace':workspace},
            body:JSON.stringify({title:'도서관'})})).ok;
    }""")
    btn(page,"공유 문서함 새로고침").click()
    library.locator(".team-open").filter(has_text="도서관").click()
    copy_dialog=page.get_by_role("dialog",name="공유 공간에 복사할까요?")
    for word in ("도서관","v2","미저장","개인 대화","사본"):
        expect(copy_dialog).to_contain_text(word)
    btn(copy_dialog,"사본 추가").click()
    expect(library.locator(".team-title")).to_contain_text("독서회")
    library.get_by_label("팀 파일 선택").set_input_files(
        {"name":"second.txt","mimeType":"text/plain","buffer":b"team only"})
    expect(library.locator(".team-title")).to_have_count(2)
    library.get_by_role("button",name="구성원").click()
    expect(library.get_by_text("이 공간의 모든 문서와 이전 버전",exact=False)).to_be_visible()
    expect(library.get_by_label("초대 권한")).to_have_value("read")
    page.screenshot(path=directory/"invite.png")
    with page.expect_download() as copied:
        library.get_by_role("button",name="독서회.hwpx 저장본 다운로드").click()
    copied.value.save_as(directory/"shared.hwpx")
    assert inspect("shared.hwpx")==inspect("saved.hwpx")
    print("PASS personal v2 to independent team copy, two files and visible invite scope",flush=True)
    page.keyboard.press("Escape")
    expect(library).to_be_hidden()
    btn(page,"온편집 열기").click()
    expect(btn(page,"저장")).to_be_enabled(timeout=25000)
    open_library()
    picker.locator(".doc-line").filter(has_text="독서회").filter(has_text="v2").first.click()
    expect(btn(page,"승인하고 열기").or_(status.filter(has_text="v2 저장됨"))).to_be_visible()
    if btn(page,"승인하고 열기").is_visible():
        btn(page,"승인하고 열기").click()
    expect(status).to_contain_text("v2 저장됨")
    frame=page.frame_locator("iframe:visible")
    expect(frame.locator("#pages svg text").filter(has_text="사서팀").first).to_be_visible()
    frame.locator("#pages svg text").filter(has_text="40명").first.click(force=True)
    page.keyboard.press("Home")
    page.keyboard.press("Shift+End")
    btn(page,"AI로 수정").click()
    expect(page.locator(".doc-selection")).to_contain_text("40명")
    btn(page.locator(".doc-selection"),"수정").click()
    request("정원만 48명으로 수정해줘","모집 정원은 48명입니다.")
    btn(page.get_by_role("dialog",name="선택한 부분 수정"),"취소").click()
    expect(btn(page,"수정안 다시 보기")).to_be_visible()
    frame=page.frame_locator("iframe:visible")
    frame.locator("#pages .page").first.click(position={"x":135,"y":118})
    page.keyboard.press("Control+Home")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("End")
    page.keyboard.type("manual",delay=40)
    expect(btn(page,"수정안 다시 보기")).to_have_count(0)
    btn(page,"요청 복원 후 다시 선택").click()
    expect(msg).to_have_value("정원만 48명으로 수정해줘")
    expect(btn(page,"문서에 반영")).to_have_count(0)
    receive("manual.hwpx")
    assert "manual" in str(inspect("manual.hwpx")) and "48명" not in str(inspect("manual.hwpx"))
    print("PASS table text, selected original, manual change invalidates cancelled edit, request retained",flush=True)
    page.context.close()


def close_profile(page):
    # Release inactive editor frames before the next mobile or clipboard
    # case. Drain intercepted requests so teardown cannot race a response.
    page.context.unroute_all(behavior="wait")
    page.context.close()


def check_tool_flow(p):
    composer = p.get_by_label("메시지", exact=True)
    composer.fill("가상 연수계획 검토")
    open_writing_skills(p)
    picker = p.locator("dialog.writing-panel")
    search = picker.get_by_role("searchbox", name="스킬 검색")
    expect(btn(picker, "보고서")).to_be_visible()
    expect(btn(picker, "파일 합치기")).to_have_count(0)
    search.fill("현황 정리·분석·기획")
    category = picker.get_by_label("스킬 분류")
    category.select_option(label="추가한 공유 스킬")
    expect(btn(picker, "보고서")).to_be_visible()
    expect(picker.get_by_role("group", name="스킬 탐색")).to_have_count(0)
    btn(picker, "보고서").click()
    btn(picker, "스킬 목록").click()
    expect(btn(picker, "보고서")).to_be_focused()
    browse = btn(picker, "업무도구에서 찾기")
    browse.click()
    market = p.locator("dialog.tool-market")
    expect(market.get_by_role("searchbox", name="업무도구 검색")).to_have_value("현황 정리·분석·기획")
    expect(btn(market, "스킬")).to_have_attribute("aria-pressed", "true")
    expect(btn(market, "보고서")).to_be_enabled()
    expect(btn(market, "문서 취합 열기")).to_have_count(0)
    p.keyboard.press("Escape")
    expect(market).to_have_count(0)
    expect(browse).to_be_focused()
    expect(search).to_have_value("현황 정리·분석·기획")
    expect(category).to_have_value("추가한 공유 스킬")

    browse.click()
    from galpi.tool_market_store import PUBLISHER_NAME
    report = btn(market.locator(".tm-grid"), "보고서")
    expect(report.locator(".tool-mark")).to_have_attribute("data-mark", "report")
    assert PUBLISHER_NAME not in report.evaluate("element => element.outerHTML")
    report.click()
    expect(market.locator(".tm-title")).to_contain_text(PUBLISHER_NAME)
    expect(market.locator(".tm-prompt")).to_have_count(3)
    auto = btn(market, "자동 선택")
    manual = btn(market, "직접 선택만")
    expect(auto).to_have_attribute("aria-pressed", "true")
    manual.click()
    expect(manual).to_have_attribute("aria-pressed", "true")
    btn(market, "내 스킬에서 제거").click()
    expect(btn(market, "대화에 적용")).to_have_count(0)
    btn(market, "내 스킬에 등록").click()
    expect(manual).to_have_attribute("aria-pressed", "true")
    auto.click()
    expect(auto).to_have_attribute("aria-pressed", "true")
    btn(market, "대화에 적용").click()
    expect(btn(p, "작성 스킬 해제")).to_be_visible()
    expect(composer).to_have_value("가상 연수계획 검토")
    expect(picker).to_have_count(0)
    btn(p, "업무도구").click()
    btn(market.locator(".tm-grid"), "보고서").click()
    btn(market, "내 스킬에서 제거").click()
    expect(btn(market, "내 스킬에 등록")).to_be_visible()
    p.reload()
    expect(composer).to_have_value("가상 연수계획 검토")
    expect(btn(p, "작성 스킬 해제")).to_have_count(0)
    expect(btn(p, "전송")).to_be_disabled()
    btn(p, "자동으로 전환").click()
    open_writing_skills(p)
    search.fill("행사계획")
    # Speaking notes also mention event plans. Removing the report should
    # hide only that skill, not an independent match in another description.
    expect(btn(picker, "말씀자료")).to_be_visible()
    expect(btn(picker, "보고서")).to_have_count(0)
    search.fill("현황 정리·분석·기획")
    expect(picker.locator(".skill-empty")).to_be_visible()
    btn(picker, "닫기").click()
    expect(picker).to_have_count(0)
    btn(p, "업무도구").click()
    btn(market.locator(".tm-grid"), "보고서").click()
    btn(market, "내 스킬에 등록").click()
    expect(auto).to_have_attribute("aria-pressed", "true")
    p.keyboard.press("Escape")
    if market.is_visible():
        p.keyboard.press("Escape")
    btn(p, "업무도구").click()
    btn(market, "스킬").click()
    expect(btn(market.locator(".tm-grid"), "보고서")).to_be_visible()
    expect(btn(market.locator(".tm-grid"), "파일 합치기")).to_have_count(0)
    btn(market, "플러그인").click()
    btn(market.locator(".tm-grid"), "파일 합치기").click()
    btn(market, "즐겨찾기 추가").click()
    expect(btn(market, "즐겨찾기 해제")).to_be_visible()
    btn(market, "내 도구에서 제거").click()
    expect(btn(market, "내 도구에 등록")).to_be_visible()
    expect(btn(market.locator(".tm-actions"), "파일 합치기")).to_have_count(0)
    btn(market, "내 도구에 등록").click()
    btn(market.locator(".tm-actions"), "파일 합치기").click()
    expect(p.locator(".weekly-compile")).to_be_visible()
    expect(btn(p, "문서 합치기")).to_be_disabled()
    p.keyboard.press("Escape")
    expect(p.locator(".weekly-compile")).to_have_count(0)
    btn(p, "업무도구").click()
    btn(market, "에이전트").click()
    btn(market, "내 도구").click()
    card = btn(market.locator(".tm-grid"), "문서 취합")
    card.click()
    p.set_viewport_size({"width": 320, "height": 690})
    expect(btn(market, "문서 취합 열기")).to_be_in_viewport(ratio=1)
    btn(market, "내 도구에서 제거").click()
    expect(btn(market, "내 도구에 등록")).to_be_visible()
    expect(btn(market, "문서 취합 열기")).to_have_count(0)
    btn(market, "뒤로").click()
    expect(card).to_have_count(0)
    weekly = btn(market.locator(".tm-grid"), "주간업무보고")
    # Form filling is independently installed and stays visible.
    expect(btn(market.locator(".tm-grid"), "서식 채우기")).to_be_visible()
    expect(weekly).to_have_count(0)
    btn(market, "둘러보기").click()
    expect(btn(market, "에이전트")).to_have_attribute("aria-pressed", "true")
    weekly.click()
    btn(market, "내 도구에 등록").click()
    expect(btn(market, "주간업무보고 열기")).to_be_enabled()
    btn(market, "뒤로").click()
    market.get_by_role("searchbox", name="업무도구 검색").fill("자료취합")
    card.click()
    btn(market, "내 도구에 등록").click()
    expect(btn(market, "문서 취합 열기")).to_be_enabled()
    btn(market, "뒤로").click()
    btn(market, "내 도구").click()
    card.click()
    p.set_viewport_size({"width": 1363, "height": 936})
    btn(market, "문서 취합 열기").click()
    expect(btn(p, "새 한글 서식으로 요청하기")).to_be_enabled()
    expect(market).to_have_count(0)
    p.keyboard.press("Escape")
    expect(p.locator("dialog.collection")).to_have_count(0)
    expect(composer).to_have_value("가상 연수계획 검토")


def check_composer_return(p, luna, solar, editor):
    m=p.get_by_role("combobox",name="대화 모델")
    msg=p.get_by_label("메시지",exact=True)
    new=btn(p,"새 대화 시작")
    rows=p.locator("#chat-sidebar .thread-item[data-anchor] .chat-row")
    for key,rec in [("luna",luna),("solar",solar)]:
        m.select_option(key)
        rec.replies=[key+" 답변"]
        msg.fill(key+" 검토")
        btn(p,"전송").click()
        expect(p.locator("article .markdown").last).to_contain_text(key+" 답변",timeout=15000)
        expect(new).to_be_enabled()
        if key=="luna":new.click()
    expect(rows).to_have_count(2)
    rows.filter(has_text="luna").first.click()
    expect(m).to_have_value("luna")
    new.click()
    expect(msg).to_be_enabled()
    expect(m).to_have_value("solar")
    rows.filter(has_text="luna").first.click()
    expect(p.locator("article .markdown").last).to_contain_text("luna 답변")
    m.select_option("inkling")
    msg.fill("가상 연수 운영안")
    open_writing_skills(p)
    search=p.get_by_role("searchbox",name="스킬 검색")
    create=btn(p,"스킬 만들기")
    search.fill("기획보고서")
    category=p.get_by_label("스킬 분류")
    category.select_option(label="추가한 공유 스킬")
    for mode in ["escape","close"]:
        create.click()
        expect(search).to_have_count(0)
        if mode=="escape":p.keyboard.press("Escape")
        else:btn(p.locator(".skill-studio"),"닫기").click()
        expect(search).to_have_value("기획보고서")
        expect(category).to_have_value("추가한 공유 스킬")
        expect(create).to_be_focused()
        expect(p.locator(".skill-row")).to_have_count(1)
    p.locator(".skill-row").first.click()
    btn(p,"이번 요청에 사용").click()
    active=btn(p,"작성 스킬 해제")
    expect(active).to_be_visible()
    rows.filter(has_text="solar").first.click()
    expect(m).to_have_value("solar")
    expect(msg).to_have_value("")
    expect(active).to_have_count(0)
    rows.filter(has_text="luna").first.click()
    expect(msg).to_have_value("가상 연수 운영안")
    expect(active).to_be_visible()
    expect(m).to_have_value("inkling")
    p.reload()
    expect(msg).to_have_value("가상 연수 운영안")
    expect(active).to_be_visible()
    expect(m).to_have_value("inkling")
    # Reload away from the draft so the in-memory copy cannot mask a lost skill.
    rows.filter(has_text="solar").first.click()
    expect(m).to_have_value("solar")
    p.reload()
    expect(m).to_have_value("solar")
    new.click()
    expect(m).to_have_value("inkling")
    rows.filter(has_text="luna").first.click()
    expect(active).to_be_visible()
    m.select_option("luna")
    manuscript = "가상 연수 운영안입니다."
    luna.replies=[manuscript]
    editor.replies=["## 가상 연수 운영안\n\n○ **(운영)** 연수 추진"]
    with p.expect_request(lambda r:r.method=="POST" and "가상 연수 운영안" in (r.post_data or "")) as req:
        btn(p,"전송").click()
    assert req.value.post_data_json["onedit"]["writing"]["key"]
    expect(active).to_have_count(0)
    expect(p.locator("article .markdown").last).to_contain_text("가상 연수 운영안", timeout=20000)
    assert editor.inputs[-1][1]["content"] == manuscript
    assert not luna.replies and not editor.replies
    print("PASS draft skill, explicit model preference and studio cancellation", flush=True)


def check_skill_wizard(page, solar, models, out):
    """Exercise both entry points with the isolated host and its model recorders."""
    out.mkdir(parents=True, exist_ok=True)

    def calls():
        return sum(len(model.inputs) for model in models)

    studio = page.locator("dialog.skill-studio")
    name = studio.get_by_label("스킬 이름")
    usage = studio.get_by_label("사용 시점")
    rule = studio.get_by_label("지침 1", exact=True)
    question = studio.get_by_label("시험 질문", exact=True)
    events = []

    def capture(request):
        if request.url.endswith("/skill-studio/run"):
            events.append(request.post_data_json["onedit"]["writing"]["studio"])
        if request.url.endswith(("/personal-save", "/personal-add", "/personal-copy")):
            events.append("save")

    def screen(stage):
        expect(studio.locator('[aria-current="step"] span')).to_have_text(str(stage))
        assert studio.evaluate("""e => e.scrollWidth<=e.clientWidth+1 &&
            e.querySelector('.wizard-body').scrollWidth<=e.querySelector('.wizard-body').clientWidth+1 &&
            e.querySelector('.wizard-footer').getBoundingClientRect().bottom<=innerHeight+1"""), stage
        page.screenshot(path=out/f"{width}-{case}-{stage}.png")

    page.on("request", capture)
    for width,height in [(1280,712),(375,812)]:
        for case in ("trial","skip"):
            page.set_viewport_size({"width":width,"height":height})
            if width == 375 and case == "trial":
                # The previous case just reloaded at desktop width. Do not reload to hide a stale sidebar.
                btn(page,"첨부").click()
                expect(btn(page, "작성 스킬")).to_be_visible()
                page.keyboard.press("Escape")
                expect(page.locator("#chat-sidebar")).to_have_count(0)
                page.set_viewport_size({"width": 761, "height": height})
                expect(page.locator("#chat-sidebar")).to_be_visible()
                page.set_viewport_size({"width": width, "height": height})
                expect(page.locator("#chat-sidebar")).to_have_count(0)
            title = f"교육 안내 {width} {case}"
            body = "교육 일정과 장소를 먼저 적으세요."
            task = "교육 신청 안내를 쓸 때"
            events.clear()
            start = calls()
            if width == 1280 and case == "trial":
                btn(page,"업무도구").click()
                market=page.locator("dialog.tool-market")
                btn(market,"등록·관리").click()
                btn(market,"스킬 만들기").click()
            else:
                open_writing_skills(page)
                btn(page,"스킬 만들기").click()
            expect(name).to_be_focused()
            expect(name).to_have_value("")
            expect(rule).to_have_count(0)
            expect(btn(studio,"다음")).to_be_disabled()
            name.fill(title)
            usage.fill(task)
            screen(1)
            btn(studio,"다음").press("Enter")
            expect(btn(studio,"다음")).to_be_disabled()
            expect(rule).to_be_visible()
            expect(studio.locator(".wizard-body > h3")).to_be_focused()
            if case=="trial":
                studio.locator("summary").filter(has_text="AI로 지침 초안").click()
                studio.get_by_label("만들 스킬 설명").fill("교육 자료를 활용한 안내문")
                studio.get_by_label("초안 모델").select_option("solar")
                solar.replies=["# 임의 제안\n사용 시점: 제안된 설명\n\n## 지침\n- "+body]
                btn(studio,"AI 초안 작성").click()
                expect(rule).to_have_value(body)
                studio.locator(".studio-materials input[type=file]").set_input_files(
                    {"name":"agenda.txt","mimeType":"text/plain","buffer":"가상 교육은 별관에서 합니다.".encode()})
                studio.get_by_label("agenda.txt 연결").check()
            else:
                rule.fill(body)
                btn(studio,"상세 편집").click()
                expect(rule).to_have_value(body)
                expect(name).to_have_value(title)
                btn(studio,"한글 서식 사용법").click()
                help_dialog = page.locator("dialog.skill-form-help")
                for i in range(1, 7):
                    expect(help_dialog.locator("h3[aria-live]")).to_contain_text(f"{i}.")
                    assert help_dialog.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
                    if i == 1:
                        page.screenshot(path=out/f"{width}-form-guide.png")
                    if i < 6:
                        help_dialog.locator("footer .primary").click()
                btn(help_dialog,"작성 화면으로 돌아가기").click()
                expect(rule).to_have_value(body)
                btn(studio,"간편 모드").click()
                expect(rule).to_have_value(body)
                expect(studio.locator(".wizard-body > h3")).to_be_focused()
            screen(2)
            btn(studio,"이전").click()
            expect(name).to_have_value(title)
            expect(usage).to_have_value(task)
            btn(studio,"다음").click()
            expect(rule).to_have_value(body)
            btn(studio,"취소").click()
            expect(studio).to_have_count(0)
            page.reload()
            open_writing_skills(page)
            btn(page,"스킬 만들기").click()
            expect(rule).to_have_value(body)
            if case=="trial":
                expect(studio.get_by_label("agenda.txt 연결")).to_be_checked()
            btn(studio,"다음").click()
            expect(question).to_be_focused()
            question.fill("가상 교육을 안내해 줘")
            btn(studio,"이전").click()
            btn(studio,"다음").click()
            expect(question).to_have_value("가상 교육을 안내해 줘")
            if case=="trial":
                assert events==["create"], events
                studio.locator("summary").filter(has_text="시험 설정").click()
                studio.get_by_label("시험 모델").select_option("solar")
                studio.get_by_role("checkbox",name="적용 전후 비교").check()
                solar.replies=["교육을 합니다.","별관에서 교육을 합니다."]
                btn(studio,"시험 실행").click()
                expect(studio.get_by_role("article",name="초안 적용")).to_contain_text("별관에서")
                screen(3)
                btn(studio,"다음").click()
                assert events==["create","control","test"], events
            else:
                screen(3)
                btn(studio,"시험 건너뛰기").click()
                assert not events,events
            expect(studio.locator(".wizard-body > h3")).to_be_focused()
            if case=="trial":
                page.keyboard.press("Escape")
                expect(studio).to_have_count(0)
                btn(page,"스킬 만들기").click()
                expect(studio.locator(".wizard-summary")).to_contain_text("agenda.txt")
                btn(studio,"이전").click()
                expect(studio.get_by_role("article",name="초안 적용")).to_contain_text("별관에서")
                btn(studio,"다음").click()
                assert events==["create","control","test"], events
            screen(4)
            assert calls() - start == (3 if case=="trial" else 0)
            expect(studio).to_contain_text(title)
            expect(studio).to_contain_text(body)
            with page.expect_request(lambda r:r.url.endswith("/personal-save")) as save:
                btn(studio,"내 스킬로 저장").click()
            saved=save.value.post_data_json
            assert saved["audience"]=="private" and saved["title"]==title
            assert len(saved["attachments"])==int(case=="trial")
            assert not saved["emails"] and all(not a["share"] for a in saved["attachments"])
            assert events.count("save")==1
            expect(page.locator(".skill-details")).to_contain_text(body)
            btn(page,"스킬 목록").click()
            page.get_by_role("searchbox",name="스킬 검색").fill(title)
            btn(page,title).click()
            btn(page,"만들기에서 편집").click()
            expect(rule).to_have_value(body)
            expect(studio.locator(".wizard-progress")).to_have_count(0)
            rule.fill(body+" 담당 부서를 확인하세요.")
            btn(studio,"변경 사항 저장").click()
            expect(page.locator(".skill-details")).to_contain_text("담당 부서를 확인하세요.")
            page.screenshot(path=out/f"{width}-{case}-saved.png")
            btn(page,"이번 요청에 사용").click()
            page.get_by_label("메시지",exact=True).fill("교육 일정과 장소를 공지해 줘")
            answer=f"교육 공지 {width} {case}"
            solar.replies=[answer]
            btn(page,"전송").click()
            expect(page.get_by_text(answer,exact=True)).to_be_visible()
            assert "담당 부서를 확인하세요." in str(solar.inputs[-1])
            assert calls() - start == (4 if case=="trial" else 1)
            assert events.count("save") == 2
            page.screenshot(path=out/f"{width}-{case}-used.png")
            print("PASS skill wizard",width,case,events,flush=True)
            page.reload()


def check_personal_skills(page, visit, invite_code, luna, solar):
    """Two real browser contexts, a fresh account store and synthetic model outputs."""
    page.get_by_role("combobox", name="대화 모델").select_option("solar")
    composer = page.get_by_label("메시지", exact=True)
    title = "독서모임 안내"
    recipient = "bookclub@example.org"
    dest = os.getenv("SKILL_CAPTURES")
    studio = page.locator(".skill-studio")
    rule = studio.get_by_label("지침 1", exact=True)
    open_writing_skills(page)
    btn(page, "스킬 만들기").click()
    btn(studio, "상세 편집").click()
    studio.get_by_label("스킬 이름").fill(title)
    studio.get_by_label("사용 시점").fill("독서모임 회원에게 알릴 때")
    rule.fill("시간과 장소를 먼저 제시합니다.")
    studio.locator(".studio-materials input[type=file]").set_input_files(
        {"name":"bookclub.txt", "mimeType":"text/plain", "buffer":"독서모임 장소는 별관".encode()})
    expect(studio.get_by_label("bookclub.txt 용도")).to_have_value("knowledge")
    studio.get_by_label("bookclub.txt 연결").check()
    btn(studio, "내 스킬로 저장").click()
    btn(page, "이번 요청에 사용").click()
    composer.fill("독서모임 공지")
    solar.replies = ["독서모임은 별관에서 엽니다."]
    btn(page, "전송").click()
    expect(page.get_by_text("독서모임은 별관에서 엽니다.", exact=True)).to_be_visible()
    assert "독서모임 장소는 별관" in str(solar.inputs[-1])
    expect(btn(page, "복사")).to_be_enabled()
    btn(page,"첨부").click()
    expect(btn(page, "작성 스킬")).to_be_enabled()
    page.keyboard.press("Escape")
    composer.fill("/독서모임 제목 수정")
    expect(page.get_by_role("option",name=title)).to_be_visible()
    composer.press("Enter")
    expect(composer).to_have_value("제목 수정")
    btn(page, "작성 스킬 해제").click()
    # Ordinary chat stays on the usual send path even when a message asks for a skill.
    for request, answer in [
        ("공지 첫 줄에 날짜를 적어 줘.", "중간 답변 초록문 719"),
        ("접수 절차도 담아 줘.", "채택본은 토요일에 현장 접수합니다."),
        ("이대로 스킬로 만들어줘", "일반 대화의 후속 답변입니다."),
    ]:
        solar.replies = [answer]
        composer.fill(request)
        with page.expect_request(lambda r:r.url.endswith("/send")) as sent:
            btn(page, "전송").click()
        expect(page.get_by_text(answer, exact=True)).to_be_visible()
        assert "draft" not in str(sent.value.post_data_json.get("onedit"))
    expect(btn(page, "작성 스킬 검토")).to_have_count(0)
    expect(page.get_by_role("dialog")).to_have_count(0)
    print("PASS personal skill upload, direct use, slash and ordinary chat", flush=True)

    open_writing_skills(page)
    search = page.get_by_role("searchbox", name="스킬 검색")
    search.fill("회원에게 알릴")
    expect(btn(page, title)).to_be_visible()
    search.fill("없는 스킬 953")
    expect(page.get_by_text("일치하는 스킬이 없습니다.", exact=True)).to_be_visible()
    btn(page, "전체 보기").click()
    page.get_by_label("스킬 분류").select_option(label="내 스킬")
    expect(btn(page, title)).to_be_visible()
    btn(page, "스킬 만들기").click()
    btn(studio, "상세 편집").click()
    studio.get_by_label("초안 모델").select_option("solar")
    if not studio.get_by_label("시험 모델").is_visible():
        studio.locator("summary").filter(has_text="시험 설정").click()
    studio.get_by_label("시험 모델").select_option("solar")
    studio.get_by_label("기존 스킬 추가").select_option(published_key("policy-report"))
    expect(studio.get_by_role("button", name="보고서 제외")).to_be_visible()
    principle = "신청 기한과 담당자 연락처를 확인한 뒤 표로 작성해 줘."
    studio.get_by_label("만들 스킬 설명").fill("모임을 인계할 때 필요한 절차를 정리해 줘. " + principle)
    source = studio.locator(".skill-sources")
    source.locator("summary").first.click()
    source.get_by_label("기존 대화 검색").fill("접수 절차도")
    expect(source.get_by_text("검색 결과 1건")).to_be_visible()
    expect(source.locator("button.source-row mark")).to_have_text("접수 절차도")
    expect(source.locator("button.source-row")).to_contain_text("내 질문")
    if dest:
        studio.screenshot(path=Path(dest)/"conversation-search.png")
    source.locator("button.source-row").click()
    expect(btn(source, "대화 추가 · 4개 항목")).to_be_enabled()
    btn(source, "일부 구간").click()
    source.get_by_label("끝 문답").select_option("1")
    expect(btn(source, "대화 추가 · 2개 항목")).to_be_enabled()
    btn(source, "업무 흐름").click()
    expect(btn(source, "대화 추가 · 1개 항목")).to_be_disabled()
    source.get_by_label("최종 채택 답변").select_option("2")
    source.get_by_role("checkbox", name="접수 절차도").check()
    source.get_by_role("checkbox", name="공지 첫 줄").check()
    btn(source, "대화 추가 · 4개 항목").click()
    expect(source.get_by_text("기존 대화 · 1건 선택")).to_be_visible()
    source.locator("summary").first.click()

    for name, role, text in [("format.txt","template","[일자] [신청 방법]"), ("manual.txt","knowledge","기록은 파란 보관함에 넣습니다.")]:
        studio.locator(".studio-materials input[type=file]").set_input_files(
            {"name":name, "mimeType":"text/plain", "buffer":text.encode()})
        studio.get_by_label(name+" 용도").select_option(role)
    if dest:
        studio.screenshot(path=Path(dest)/"setup.png")
    solar.replies = ["# 모임 인계표\n사용 시점: 모임을 인계할 때\n\n## 지침\n"
                     "- 날짜와 신청 방법을 씁니다. [T1, T2, D1] «T1|독서모임 공지» "
                     "«T2|공지 첫 줄에 날짜를 적어 줘.» «D1|[일자] [신청 방법]»\n"
                     "- 삭제할 지침입니다. [P1] «P1|모임을 인계할 때»"]
    with page.expect_request(lambda r:r.url.endswith("/skill-studio/run")) as sent:
        btn(studio, "AI 초안 작성").click()
    expect(studio.get_by_label("스킬 이름")).to_have_value("모임 인계표")
    expect(studio.get_by_label("사용 시점")).to_have_value("모임을 인계할 때")
    expect(rule).to_have_value("날짜와 신청 방법을 씁니다.")
    spec = sent.value.post_data_json["onedit"]["writing"]
    assert spec["studio"] == "create" and spec["roles"] == ["template","knowledge"]
    assert spec["skills"][0]["key"] == published_key("policy-report")
    assert [t["role"] for t in spec["turns"]] == ["request","revision","revision","final"]
    assert all(set(t)=={"chat","id","role"} for t in spec["turns"])
    generation = str(solar.inputs[-1])
    assert all(x in generation for x in ("공지 첫 줄", "접수 절차도", "채택본", "파란 보관함"))
    assert all(x not in generation for x in ("초록문", "별관", "일반 대화의 후속"))
    proof = studio.locator(".proof-list").first
    heading = proof.locator("summary")
    heading.click()
    expect(proof.locator("mark")).to_have_text(["독서모임 공지","공지 첫 줄에 날짜를 적어 줘.","[일자] [신청 방법]"])
    expect(proof).to_contain_text("format.txt")
    expect(studio.locator(".proof-unused")).to_contain_text("근거로 연결되지 않은 자료")
    btn(proof, "근거 확인").click()
    expect(heading).to_contain_text("확인함")
    btn(studio, "지침 2 삭제").click()
    expect(studio.get_by_label("지침 2", exact=True)).to_have_count(0)
    edited = "참가 신청 기한을 첫 문장에 적습니다."
    rule.fill(edited)
    expect(heading).to_contain_text("다시 확인 필요")
    btn(proof.locator(".rule-proof").filter(has_text="T1 ·"), "근거 해제").click()
    expect(heading).to_contain_text("2건")
    btn(proof.locator(".rule-proof").filter(has_text="T2 ·"), "근거 변경").click()
    proof.get_by_label("근거 자료").select_option("P1")
    span = proof.get_by_label("원문 구간")
    span.fill("실제 지침에 없는 구절")
    expect(proof.get_by_text("원문에 일치하는 구간이 없습니다.")).to_be_visible()
    expect(btn(proof, "변경 적용")).to_be_disabled()
    span.fill(principle)
    btn(proof, "변경 적용").click()
    confirmed = [principle, "[일자] [신청 방법]"]
    expect(proof.locator("mark")).to_have_text(confirmed)
    btn(proof, "근거 확인").click()
    expect(heading).to_contain_text("확인함")
    studio.get_by_label("manual.txt 연결").check()
    if dest:
        studio.screenshot(path=Path(dest)/"review.png")
    print("PASS search, whole/range/workflow picks, source roles, evidence and draft editing",flush=True)

    # The test starts empty. Replaying a selected request is explicit and brings in no answer.
    question = studio.get_by_label("시험 질문", exact=True)
    expect(question).to_have_value("")
    studio.get_by_label("기존 업무 재현").select_option(index=1)
    expect(question).to_have_value("독서모임 공지")
    accepted = studio.locator(".skill-trial summary").filter(has_text="채택 답변 대조")
    accepted.click()
    expect(accepted.locator("..").get_by_text("채택본은 토요일에 현장 접수합니다.")).to_be_visible()
    btn(studio, "새 소재로 시작").click()
    expect(studio.locator(".skill-trial")).not_to_contain_text("채택본")
    sample = "산책 프로그램을 인계해 줘. 기록 보관함도 알려 줘."
    question.fill(sample)
    studio.locator(".skill-trial input[type=file]").set_input_files(
        {"name":"walk.txt", "mimeType":"text/plain", "buffer":"산책길 장소는 은빛공원".encode()})
    expect(btn(studio, "walk.txt 시험에서 제외")).to_be_visible()
    comparison = studio.get_by_role("checkbox", name="적용 전후 비교")
    comparison.check()
    calls = len(solar.inputs)
    runs = []

    def capture(request):
        if request.url.endswith("/skill-studio/run"):
            runs.append(request.post_data_json)

    page.on("request", capture)
    wide_table = "| 대상 | 장소 | 접수 | 기한 | 기록 보관 |\n|---|---|---|---|---|\n| 주민 | 은빛공원 | 현장 | 금요일 | 파란 보관함 |"
    solar.replies = ["산책 프로그램 개요", "산책 참가 신청 기한\n\n" + wide_table]
    btn(studio, "시험 실행").click()
    unapplied = studio.get_by_role("article", name="스킬 미적용")
    expect(unapplied).to_contain_text("산책 프로그램 개요")
    applied = studio.get_by_role("article", name="초안 적용")
    expect(applied).to_contain_text("산책 참가 신청 기한")
    expect(btn(applied, "온편집에서 열기")).to_be_visible()
    expect(unapplied).not_to_contain_text("파란 보관함")
    evidence = applied.locator("summary").filter(has_text="스킬 자료 · ")
    evidence.click()
    expect(evidence.locator("..")).to_contain_text("manual.txt")
    expect(evidence.locator("..")).to_contain_text("기록은 파란 보관함에 넣습니다.")
    assert [r["onedit"]["writing"]["studio"] for r in runs] == ["control","test"]
    assert runs[0]["files"] and all(runs[0][key]==runs[1][key] for key in ("model","text","files"))
    control, test = map(str, solar.inputs[calls:])
    assert edited not in control and edited in test and "산책 프로그램 개요" not in test
    assert "파란 보관함" not in control and "기록은 파란 보관함에 넣습니다." in test
    for data in (control,test):
        assert sample in data and "은빛공원" in data
        assert all(x not in data for x in ("독서모임 공지","채택본","[일자] [신청 방법]",principle,"초록문","삭제할 지침"))
    def verify_table():
        assert applied.locator(".table-view").evaluate("el=>el.scrollWidth<=el.clientWidth")
    verify_table()
    if dest:
        studio.screenshot(path=Path(dest)/"trial.png")
    btn(studio, "결과 넓게 보기").click()
    expect(studio.locator(".studio-edit")).not_to_be_visible()
    verify_table()
    if dest:
        studio.screenshot(path=Path(dest)/"trial-wide.png")
    btn(studio, "편집 함께 보기").click()
    expect(rule).to_be_visible()
    final = "신청 기한과 담당자 연락처를 표로 정리합니다."
    rule.fill(final)
    expect(heading).to_contain_text("다시 확인 필요")
    btn(proof, "근거 확인").click()
    solar.replies = ["산책 프로그램 재시험 개요", "기한 및 연락처 재시험 결과"]
    btn(studio, "다시 시험").click()
    expect(applied).to_contain_text("기한 및 연락처 재시험 결과")
    page.remove_listener("request", capture)
    assert len(runs)==4 and all(r[key]==runs[0][key] for r in runs for key in ("model","text","files"))
    assert final in str(solar.inputs[-1]) and edited not in str(solar.inputs[-1])
    btn(studio, "직전 결과와 비교").click()
    expect(studio.get_by_role("article", name="직전 적용")).to_contain_text("산책 참가 신청 기한")
    btn(studio, "적용 전후 비교").click()
    expect(unapplied).to_contain_text("산책 프로그램 재시험 개요")
    page.keyboard.press("Escape")
    expect(studio).to_have_count(0)
    expect(btn(page, "모임 인계표")).to_have_count(0)
    # A new tab has no composer/sessionStorage checkpoint. Close it after
    # autosave without invoking Escape, then resume in the original page.
    other = page.context.new_page()
    other.goto(SITE)
    open_writing_skills(other)
    btn(other, "스킬 만들기").click()
    other_studio = other.locator(".skill-studio")
    expect(other_studio.get_by_label("지침 1", exact=True)).to_have_value(final)
    expect(other_studio.get_by_role("article", name="초안 적용")).to_contain_text("기한 및 연락처 재시험 결과")
    other.set_viewport_size(dict(width=390, height=844))
    btn(other_studio, "시험 실행으로 이동").click()
    expect(other_studio.get_by_label("시험 질문", exact=True)).to_be_in_viewport()
    expect(other_studio.locator(".skill-trial")).to_contain_text("일반 대화에서는")
    if dest:
        other.screenshot(path=Path(dest)/"mobile-test.png")
    btn(other_studio, "지침 검토로 이동").click()
    expect(other_studio.get_by_label("지침 1", exact=True)).to_be_in_viewport()
    updated_usage = "모임 업무를 인계할 때"
    with other.expect_response(lambda r:r.url.endswith("/studio-checkpoint") and r.ok):
        other_studio.get_by_label("사용 시점").fill(updated_usage)
    if dest:
        other.screenshot(path=Path(dest)/"mobile-review.png")
    other.close()
    page.reload()
    expect(composer).to_be_enabled()
    expect(page.locator("#chat-sidebar")).not_to_contain_text("스킬 시험 ·")
    expect(page.locator("#chat-sidebar")).not_to_contain_text("스킬 초안 ·")
    open_writing_skills(page)
    btn(page, "스킬 만들기").click()
    expect(rule).to_have_value(final)
    expect(applied).to_contain_text("기한 및 연락처 재시험 결과")
    btn(studio, "직전 결과와 비교").click()
    expect(studio.get_by_role("article", name="직전 적용")).to_contain_text("산책 참가 신청 기한")
    expect(studio.get_by_label("사용 시점")).to_have_value(updated_usage)
    history = studio.locator("summary").filter(has_text="제작 기록")
    history.click()
    expect(history.locator("..")).to_contain_text("스킬 시험 ·")
    expect(history.locator("..")).to_contain_text("스킬 초안 ·")
    with page.expect_response(lambda r:r.url.endswith("/personal-save")) as published:
        btn(studio, "내 스킬로 저장").click()
    created_key = published.value.json()["key"]
    payload = published.value.request.post_data_json
    assert payload["audience"] == "private" and len(payload["attachments"])==1
    assert payload["attachments"][0]["role"]=="knowledge" and not payload["attachments"][0]["share"]
    assert final in payload["prompt"] and all(x not in str(payload) for x in ("채택본","파란 보관함","은빛공원",principle,"[일자]"))
    expect(page.locator(".skill-details")).to_contain_text(final)
    btn(page, "만들기에서 편집").click()
    expect(rule).to_have_value(final)
    expect(heading).to_contain_text("확인함")
    heading.click()
    expect(proof.locator("mark")).to_have_text(confirmed)
    expect(question).to_have_value(sample)
    expect(studio.locator(".trial-stale")).to_have_count(0)
    expect(applied).to_contain_text("기한 및 연락처 재시험 결과")
    btn(studio, "스킬 목록").click()
    expect(page.locator(".skill-details")).to_contain_text(final)
    btn(page, "스킬 목록").click()
    expect(btn(page, "모임 인계표")).to_be_visible()
    print("PASS isolated comparison, retest, temporary restore and private save",flush=True)

    # Use the just-authored skill in separate new chats. The recorder
    # simulates method selection only when the model sees a matching option.
    handover = "모임 인계표를 작성해 줘. 신청 기한은 금요일이고 기록 보관함도 안내해 줘."
    for mode in ("direct", "auto"):
        fresh = page.context.new_page()
        fresh.goto(SITE)
        fresh.get_by_role("combobox", name="대화 모델").select_option("solar")
        if mode=="direct":
            open_writing_skills(fresh)
            btn(fresh, "모임 인계표").click()
            btn(fresh, "이번 요청에 사용").click()
        before = len(solar.inputs)
        solar.replies = ([] if mode=="direct" else [
            action("writing_method", "write", method=created_key)
        ]) + ["| 신청 기한 | 기록 보관 |\n|---|---|\n| 금요일 | 파란 보관함 |"]
        fresh.get_by_label("메시지", exact=True).fill(handover)
        btn(fresh, "전송").click()
        expect(fresh.locator("article table")).to_contain_text("파란 보관함")
        expect(btn(fresh, "복사")).to_be_enabled()
        if mode=="auto":
            expect(fresh.get_by_text("자동 선택한 스킬 · 모임 인계표", exact=True)).to_be_visible()
            assert len(solar.inputs) - before == 2
            assert final not in str(solar.inputs[before])
        else:
            assert len(solar.inputs) - before == 1
        data = str(solar.inputs[-1])
        assert final in data and "기록은 파란 보관함에 넣습니다." in data
        assert all(x not in data for x in ("채택본", "초록문", "재시험 결과", "은빛공원", principle))
        if dest:
            fresh.screenshot(path=Path(dest)/("new-chat-"+mode+".png"))
        fresh.close()
    print("PASS new chats with the newly authored skill, direct and automatic", flush=True)

    phone = visit(mobile=True)
    phone.get_by_role("link", name="회원가입").click()
    phone.locator("#account-email").fill(recipient)
    phone.locator("#signup-code").fill(invite_code)
    phone.get_by_label("이름", exact=True).fill("모임 회원")
    btn(phone, "가입하고 비밀번호 받기").click()
    btn(phone, "보관했어요. 시작하기").click()
    btn(page, title).click()
    btn(page.get_by_role("dialog"), "수정").click()
    page.get_by_label("공유 범위").select_option("people")
    page.get_by_placeholder("온AI에 가입한 이메일", exact=False).fill(recipient)
    page.get_by_label("bookclub.txt 공유").check()
    btn(page, "스킬 저장").click()
    expect(btn(page, "이번 요청에 사용")).to_be_visible()
    # Editing an owned skill preserves the recipient list and explicit file grants.
    btn(page, "만들기에서 편집").click()
    original = "시간과 장소를 먼저 제시합니다."
    expect(rule).to_have_value(original)
    rule.fill("보관 위치를 먼저 씁니다.")
    expect(studio.locator(".skill-compare")).to_contain_text(original)
    btn(studio, "기존 스킬로 되돌리기").click()
    expect(rule).to_have_value(original)
    updated = original + " 준비물은 마지막에 씁니다."
    rule.fill(updated)
    if dest:
        studio.screenshot(path=Path(dest)/"compare-skill.png")
    with page.expect_request(lambda r:r.url.endswith("/personal-save")) as shared_save:
        btn(studio, "변경 사항 저장").click()
    retained = shared_save.value.post_data_json
    assert retained["emails"] == [recipient] and retained["audience"] == "people"
    assert len(retained["attachments"]) == 1 and retained["attachments"][0]["share"]
    expect(page.locator(".skill-details")).to_contain_text(updated)
    open_writing_skills(phone)
    btn(phone, "스킬 만들기").click()
    mobile = phone.locator(".skill-studio")
    expect(mobile.get_by_label("스킬 이름")).to_have_value("")
    expect(mobile).not_to_contain_text("기한 및 연락처 재시험 결과")
    btn(mobile, "상세 편집").click()
    assert mobile.locator(".studio-columns").evaluate("el=>el.scrollWidth<=el.clientWidth")
    if dest:
        phone.screenshot(path=Path(dest)/"studio-mobile.png")
    btn(mobile, "스킬 목록").click()
    expect(btn(phone, "모임 인계표")).to_have_count(0)
    phone.get_by_label("스킬 분류").select_option(label="받은 공유 스킬")
    if dest:
        phone.get_by_role("dialog").screenshot(path=Path(dest)/"catalog-mobile.png")
    btn(phone, title).click()
    expect(btn(phone, "만들기에서 편집")).to_have_count(0)
    with phone.expect_request(lambda r: r.url.endswith("/personal-add")) as add:
        btn(phone, "내 스킬에 등록").click()
    shared = add.value.post_data_json["key"]
    manual = btn(phone, "직접 선택만")
    manual.click()
    expect(manual).to_have_attribute("aria-pressed", "true")
    btn(phone, "내 스킬에서 제거").click()
    btn(phone, "내 스킬에 등록").click()
    expect(manual).to_have_attribute("aria-pressed", "true")
    btn(phone, "자동 선택").click()
    expect(btn(phone, "자동 선택")).to_have_attribute("aria-pressed", "true")
    btn(phone, "내 스킬로 복제").click()
    dlg = phone.get_by_role("dialog")
    expect(dlg.get_by_label("공유 범위")).to_have_value("private")
    assert dlg.evaluate("el=>el.scrollWidth<=el.clientWidth")
    dlg.get_by_label("스킬 이름").fill("회원 안내")
    dlg.get_by_label("지침").fill("신청 일정을 덧붙입니다.")
    btn(dlg, "스킬 저장").click()
    btn(phone, "이번 요청에 사용").click()
    phone.get_by_label("메시지", exact=True).fill("독서모임 안내를 써 줘")
    btn(phone, "전송").click()
    expect(phone.locator("article p").filter(has_text="기본 응답")).to_be_visible()
    expect(btn(phone, "전송")).to_be_visible()
    assert any("신청 일정을 덧붙입니다." in str(x) and "별관" in str(x) for x in [*solar.inputs, *luna.inputs])
    phone.get_by_role("combobox", name="대화 모델").select_option("solar")
    solar.replies = [action("writing_method", "write", method=shared), "모임 일정 안내입니다."]
    phone.get_by_label("메시지", exact=True).fill("독서모임 회원에게 알릴 공지를 써 줘")
    btn(phone, "전송").click()
    expect(phone.get_by_text("자동 선택한 스킬 · " + title, exact=True)).to_be_visible()
    assert "시간과 장소를 먼저" in str(solar.inputs[-1]) and "시간과 장소를 먼저" not in str(solar.inputs[-2])
    print("PASS mobile specific-recipient share, auto opt-in, private copy, edit and automatic reuse", flush=True)

    # Share the exact skill generated above, with only the chosen file.
    btn(page, "스킬 목록").click()
    btn(page, "모임 인계표").click()
    btn(page.get_by_role("dialog"), "수정").click()
    page.get_by_label("공유 범위").select_option("people")
    page.get_by_placeholder("온AI에 가입한 이메일", exact=False).fill(recipient)
    page.get_by_label("manual.txt 공유").check()
    if dest:
        page.get_by_role("dialog").screenshot(path=Path(dest)/"share.png")
    btn(page, "스킬 저장").click()
    expect(btn(page, "이번 요청에 사용")).to_be_visible()
    colleague = phone.context.new_page()
    colleague.goto(SITE)
    open_writing_skills(colleague)
    btn(colleague, "모임 인계표").click()
    expect(colleague.locator(".skill-details")).to_contain_text(final)
    expect(colleague.get_by_role("dialog")).to_contain_text("manual.txt")
    expect(colleague.get_by_role("dialog")).not_to_contain_text("format.txt")
    btn(colleague, "내 스킬로 복제").click()
    expect(colleague.get_by_label("공유 범위")).to_have_value("private")
    colleague.get_by_label("스킬 이름").fill("회원 모임 인계표")
    if dest:
        colleague.screenshot(path=Path(dest)/"mobile-copy.png")
    btn(colleague, "스킬 저장").click()
    btn(colleague, "만들기에서 편집").click()
    copied = colleague.locator(".skill-studio")
    expect(copied.get_by_label("지침 1", exact=True)).to_have_value(final)
    expect(copied.get_by_label("시험 질문", exact=True)).to_have_value("")
    expect(copied).not_to_contain_text("채택본")
    expect(copied.locator(".proof-list").first).to_contain_text("근거 연결")
    colleague.close()
    print("PASS private evidence isolation in mobile recipient copy",flush=True)
    btn(page, "스킬 목록").click()
    btn(page, title).click()

    # A different test model can hand a completed answer to the actual editor.
    btn(page, "만들기에서 편집").click()
    if not studio.get_by_label("시험 모델").is_visible():
        studio.locator("summary").filter(has_text="시험 설정").click()
    studio.get_by_label("시험 모델").select_option("luna")
    studio.locator(".studio-setup > summary").filter(has_text="초안 자료").click()
    select = studio.locator(".studio-materials select[aria-label='자료 선택']")
    manual_id = select.locator("option").filter(has_text="manual.txt").get_attribute("value")
    select.select_option(manual_id)
    studio.get_by_label("manual.txt 연결").check()
    question.fill("다음 독서모임 장소와 기록 보관함 안내를 문서로 만들어 줘.")
    luna.replies = [DOC]
    with page.expect_request(lambda r:r.url.endswith("/skill-studio/run")) as sent:
        btn(studio, "시험 실행").click()
    expect(applied).to_contain_text("토요일")
    assert sent.value.post_data_json["model"] == "luna"
    assert updated in str(luna.inputs[-1]) and "독서모임 장소는 별관" in str(luna.inputs[-1])
    evidence.click()
    expect(evidence.locator("..")).to_contain_text("독서모임 장소는 별관")
    expect(evidence.locator("..")).to_contain_text("기록은 파란 보관함에 넣습니다.")
    assert "기록은 파란 보관함에 넣습니다." in str(luna.inputs[-1])
    btn(applied, "온편집에서 열기").click()
    frame = page.frame_locator("iframe:visible")
    expect(frame.locator("#pages svg text").filter(has_text="토").first).to_be_visible(timeout=60000)
    expect(page.locator(".frame-stage .editor-placeholder:visible")).to_have_count(0, timeout=60000)
    assert "토요일" in "".join(frame.locator("#pages svg").first.text_content().split())
    if dest:
        page.screenshot(path=Path(dest)/"trial-document.png")
    expect(composer).to_have_count(0)
    expect(btn(page.locator(".example-footer"), "스킬 만들기")).to_have_count(1)
    expect(btn(page, "재생성")).to_have_count(0)
    print("PASS test answer rendered in Onedit",flush=True)
    page.on("dialog", lambda d:d.accept())
    btn(page.locator(".example-footer"), "스킬 만들기").click()
    expect(rule).to_have_value(updated)
    expect(question).to_have_value("다음 독서모임 장소와 기록 보관함 안내를 문서로 만들어 줘.")
    expect(applied).to_contain_text("토요일")
    if dest:
        studio.screenshot(path=Path(dest)/"onedit-return.png")
    btn(studio, "스킬 목록").click()
    btn(page, "이번 요청에 사용").click()
    expect(composer).to_be_enabled()
    expect(btn(page, "작성 스킬 해제")).to_be_visible()
    print("PASS back from Onedit to original studio and usable composer",flush=True)
    for p in (phone, page):
        close_profile(p)


def check_draft_library(p):
    lib=p.locator("#library")
    btn(p,"문서함").click()
    search=p.get_by_label("파일명 또는 본문 검색")
    expect(search).to_be_visible(timeout=8000)
    summary=lib.locator(".workspace-drafts > summary")
    expect(summary).to_contain_text("45개")
    y=search.bounding_box()['y']
    summary.click()
    expect(lib.locator(".draft-preview .doc-line")).to_have_count(5)
    y2=search.bounding_box()['y']
    print("PASS layout",y,y2)
    assert abs(y2-y)<3
    search.fill("교육훈련 44차")
    expect(lib.locator(".draft-preview .doc-line")).to_have_count(1)
    expect(lib.locator(".draft-preview")).to_contain_text("44차.hwpx")
    expect(lib.locator(".team-bar").last).to_contain_text("공유",timeout=4000)
    expect(lib.get_by_text("일치하는 파일이 없습니다",exact=True)).to_have_count(0)
    btn(lib,"미분류").click()
    expect(lib.locator(".draft-preview")).to_have_count(0)
    btn(lib,"임시 문서함").click()
    name=lib.get_by_label("임시본 파일명 검색")
    expect(name).to_have_value("교육훈련 44차")
    name.fill("")
    expect(lib.locator(".workspace-drafts .doc-line")).to_have_count(45)
    name.fill("교육훈련 32차.HWPX")
    expect(lib.locator(".workspace-drafts .doc-line")).to_have_count(1)
    name.press("Escape")
    expect(lib.locator(".workspace-drafts .doc-line")).to_have_count(45)
    print("PASS draft search and recovery list")
    nav=p.locator("#chat-sidebar")
    expect(nav.get_by_role("group",name="목록 필터")).to_have_count(0)
    expect(nav.locator(".recent-file")).to_have_count(0)
    expect(lib.locator(".box-tabs button")).to_have_count(6)
    btn(lib,"최근 파일").click()
    lib.locator(".recent-edits summary").click()
    expect(lib.locator(".recent-open")).to_have_count(15)
    btn(lib,"최근 편집 더 보기").click()
    expect(lib.locator(".recent-open")).to_have_count(45)
    expect(nav.locator(".recent-file")).to_have_count(0)
    print("PASS recent edits separated from the conversation list")


def check_press_fields(p, luna, editor):
    import zipfile
    title="새봄시 공무원 87명, 3월 실습교육 받는다"
    sub="누리관서 1·2차 진행…1인당 교육 단가 3만원"
    body="새봄시는 3월 공무원 실습교육을 1차 41명, 2차 46명 등 총 87명을 대상으로 누리관에서 진행한다. 총예산은 261만원이다."
    answer=f"**{title}**\n\n- {sub}\n\n{body}"
    p.get_by_role("combobox",name="대화 모델").select_option("luna")
    start, edits = len(luna.inputs), len(editor.inputs)
    luna.replies = [action("writing_method", "press-opening", method=published_key("press-release")), answer]
    editor.replies = []
    p.get_by_label("메시지",exact=True).fill("공무원 실습교육 보도자료 작성")
    btn(p,"전송").click()
    card=p.locator(".doc-card").last
    expect(card).to_contain_text("새봄시 공무원 87명",timeout=15000)
    assert len(luna.inputs) == start + 2 and len(editor.inputs) == edits and not luna.replies
    assert "## 출력 서식" in str(luna.inputs[-1])
    card.click()
    panel=p.get_by_role("dialog",name="보도자료 서식")
    expect(panel).to_be_visible(timeout=55000)
    field=lambda label:panel.get_by_label(label,exact=True)
    expect(field("제목")).to_have_value(title)
    expect(field("부제")).to_have_value(sub)
    expect(field("본문")).to_have_value(body)

    field("본문").fill(answer)
    expect(btn(panel,"한글 문서 열기")).to_be_disabled()
    btn(panel,"본문에서 중복 제거").click()
    expect(field("본문")).to_have_value(body)
    btn(panel,"한글 문서 열기").click()
    expect(btn(p,"한글 파일 받기")).to_be_enabled(timeout=50000)
    expect(p.frame_locator("iframe").locator("#pages svg").first).to_be_visible()
    with p.expect_download(timeout=30000) as dl:
        btn(p,"한글 파일 받기").click()
    with zipfile.ZipFile(dl.value.path()) as z:
        text="".join(ET.fromstring(z.read("Contents/section0.xml")).itertext())
    assert text.count(title)==1 and text.count(sub)==1 and body in text
    print("PASS press headline, subheading, duplicate cleanup and HWPX export")


def check_report_copy(p, luna):
    msg=p.get_by_label("메시지",exact=True)
    p.get_by_role("combobox",name="대화 모델").select_option("luna")
    luna.replies=["실습 장소는 미정이며 교육 인원은 38명입니다.\n\n"
                  "[안내](https://example.test/guide?a=1&b=2) · [내부](https://staff@example.test/document)"]
    def check_picker():
        if not os.getenv("CHECK_MODEL_PICKER"):
            return
        model=p.get_by_role("combobox",name="대화 모델")
        expect(p.locator(".auto-first")).to_have_count(0)
        model.click()
        expect(model.locator("option").first).to_be_visible()
        anchor=model.bounding_box()
        choice=model.locator("option").first.bounding_box()
        p.keyboard.press("Escape")
        assert choice and anchor and abs(anchor["x"]-choice["x"])<16
    check_picker()
    msg.fill("교육 계획을 간부 보고용으로 요약해 줘")
    btn(p,"전송").click()
    expect(p.locator("article .markdown").last).to_contain_text("38명",timeout=15000)
    # Check link handling separately from the document converter's supported subset.
    first=p.locator("article").first
    expect(btn(first,"복사")).to_be_enabled(timeout=12000)
    check_picker()
    p.context.grant_permissions(['clipboard-read','clipboard-write'])
    p.evaluate("navigator.clipboard.writeText('QA')")
    btn(first,"복사").click()
    for _ in range(100):
        copied=p.evaluate("navigator.clipboard.readText()")
        if "안내 · 내부" in copied:
            break
        p.wait_for_timeout(50)
    assert "안내 · 내부" in copied
    links=p.evaluate("async () => (await (await navigator.clipboard.read())[0].getType('text/html')).text()")
    assert "staff@" not in copied and "staff@" not in links
    assert 'href="https://example.test/guide?a=1&amp;b=2"' in links
    p.locator('input[type=file][multiple]').first.set_input_files({"name":"교육안.txt","mimeType":"text/plain","buffer":"교육 인원은 38명입니다. 장소는 미정입니다.".encode()})
    expect(p.locator(".uploads")).to_contain_text("교육안.txt")
    answer="""| 항목 | 표현 | 구분 | 해석 |
|---|---|---|---|
| 인원 | **38명** | 본문 | 교육 인원으로 기재됨. [S1] |
| 장소 | 미정 | 본문 | 확인 필요 [S1] |
| 보완 | 검토 | [참고] | 확인 [S1] |
| 비고 | 미정 | [자료 1] | 검토 [S1] |

주의사항은 원문을 확인하세요. [S1]"""
    luna.replies=[answer]
    msg.fill("본문과 검토 메모의 인원과 장소를 표로 구분해 줘")
    btn(p,"전송").click()
    expect(p.locator("article")).to_have_count(2,timeout=12000)
    article=p.locator("article").last
    report=article.locator(".actions button[aria-label^=복사]")
    expect(btn(article,"복사")).to_be_enabled(timeout=12000)
    expect(report).to_be_visible(timeout=15000)
    p.evaluate("navigator.clipboard.writeText('QA')")
    def wait_copy(report_mode):
        # A Promise returned by wait_for_function can resolve before the
        # clipboard changes. Check the resolved value on every read instead.
        for _ in range(100):
            value=p.evaluate("navigator.clipboard.readText()")
            if "38명" in value and ("[S1]" not in value)==report_mode:
                return value
            p.wait_for_timeout(50)
        raise AssertionError("clipboard did not switch format")

    expect(btn(article,"재생성")).to_have_count(0)
    with p.expect_download() as result:
        btn(article,"텍스트 저장(.md)").click()
    raw=Path(result.value.path()).read_text()
    assert raw.count("[S1]")==5 and "**38명**" in raw
    report.click()
    plain=wait_copy(True)
    expect(report).to_have_text("복사됨")
    expect(report.locator("svg")).to_be_visible()
    expect(report).to_have_accessible_name("복사됨")
    expect(p.locator(".action-toast").filter(has_text="복사됨")).to_be_visible()
    html=p.evaluate("async () => (await (await navigator.clipboard.read())[0].getType('text/html')).text()")
    assert all(x not in plain for x in ["[S1]","**","---","|"])
    assert "인원\t38명\t본문\t교육 인원으로 기재됨." in plain
    assert "[자료 1]" in plain and "[참고]" in plain and "주의사항" in plain
    assert "<table" in html and "<strong>38명</strong>" in html and "[S1]" not in html
    expect(report).to_have_text("복사",timeout=4000)
    expect(p.locator(".copy-toast")).to_have_count(0)
    cite=article.locator("td .inline-citation").nth(2)
    for mode in ["esc","close"]:
        cite.click()
        modal=p.get_by_role("dialog",name="출처 원문")
        expect(modal).to_be_visible()
        if mode=="esc":p.keyboard.press("Escape")
        else:btn(modal,"원문 닫기").click()
        expect(cite).to_be_focused(timeout=2200)
    card=btn(article,"한글 문서로 열기")
    card.click()
    expect(p.locator(".editor-status .save-summary")).to_contain_text("저장 전",timeout=45000)
    expect(p.locator(".doc-selection")).to_contain_text("본문과 검토 메모의 인원과 장소 구분.hwpx")
    print("PASS report clipboard, citation focus and follow-up document name")
    if os.getenv("CHECK_SPLIT_ATTACHMENTS"):
        p.set_viewport_size({"width":1363,"height":936})
        p.locator('input[type=file][multiple]').first.set_input_files([
            {"name": f"가상자료장문파일명{i}.txt", "mimeType":"text/plain", "buffer":f"local {i}".encode()}
            for i in range(5)
        ])
        labels=p.locator(".uploads .attachment-caption span[title]")
        expect(labels).to_have_count(5,timeout=15000)
        expect(p.locator(".editor-status")).to_be_visible()
        widths=labels.evaluate_all("els=>els.map(el=>el.getBoundingClientRect().width)")
        expect(p.frame_locator("iframe").locator("#pages svg").first).to_be_visible(timeout=30000)
        print("split labels",widths,"iframe",p.locator("iframe").bounding_box(),"uploads",p.locator(".uploads").bounding_box())
        for i in range(5):
            expect(btn(p,f"가상자료장문파일명{i}.txt v1 제외")).to_be_enabled()
        assert p.locator(".uploads").evaluate("el=>el.scrollWidth<=el.clientWidth")
        assert labels.evaluate_all("els=>els.every(el=>el.scrollWidth<=el.clientWidth+1)")
        assert min(widths)>30
        expect(p.frame_locator("iframe").locator("#workspace-save-state")).to_be_hidden()
        expect(p.frame_locator("iframe").locator("#main-menu")).to_be_visible()
        expect(p.frame_locator("iframe").locator("#format-bar")).to_be_visible()
        btn(p,"첨부").click()
        expect(btn(p, "작성 스킬")).to_be_in_viewport()
        p.keyboard.press("Escape")
        metrics=msg.evaluate("""el=>({
          client:el.clientHeight, scroll:el.scrollHeight, line:parseFloat(getComputedStyle(el).lineHeight)
        })""")
        assert metrics["client"] >= metrics["line"]*2 and metrics["scroll"]<=metrics["client"]+1,metrics
        expect(p.locator(".auto-first")).to_have_count(0)
        open_writing_skills(p)
        btn(p,"취소").click()
        expect(p.locator(".doc-selection")).to_contain_text("본문과 검토 메모")
        assert p.locator(".doc-selection, .doc-selection strong").evaluate_all(
            "els=>els.every(el=>el.scrollWidth<=el.clientWidth+1)")
        expect(labels).to_have_count(5)
        print("PASS split draft, skill cancellation retains linked file",metrics)
        print("PASS iframe document visible, no horizontal clipping, named controls")


def run(root, browser):
    os.environ.update(
        GALPI_HOME=str(root),
        GALPI_PREVIEW_DIR=str(Path.cwd()),
        CHATNEXT_PREVIEW_EXAMPLES=str(root / "empty.json"),
        CHATNEXT_PREVIEW_ARCHIVE=str(root / "empty.json"),
        CHATNEXT_ARCHIVE_ACCESS_FILE=str(root / "access.json"),
        CHATNEXT_DATA=str(root / "preview"),
        GALPI_WORK_DB="postgres",
        GALPI_WORK_DATA=str(root / "work"),
        CHATNEXT_EMBEDDING="lexical",
        GALPI_ONEDIT_HOST_ORIGIN=SITE,
        GALPI_ONEDIT_EDITOR_ORIGIN=EDITOR,
    )
    invite_code = initialize()["invite"]
    from scripts.galpi_eval_store import provision
    provision(root / "work")
    provision(root / "preview", private=True)
    luna, solar = Recorder(), Recorder()
    luna.key, solar.key = LUNA.destination, SOLAR.destination + "fixture"
    inkling = Recorder()
    inkling.key = "fixture/inkling-account"
    private_inkling = Model("inkling","Inkling 2 Small","OpenRouter",inkling.key,accounts=frozenset({EMAIL}))
    mock_editor = RecordedEditor()
    site = create_site(editor=mock_editor, bindings=[(LUNA, luna), (SOLAR, solar), (private_inkling, inkling)])
    institution = None
    if os.getenv("CHECK_INSTITUTION"):
        from scripts.galpi_institution_browser import InstitutionCheck
        institution = InstitutionCheck(site, SITE, invite_code, root)
    if os.getenv("CHECK_EMAIL_PASSWORD"):
        from tests.galpi.test_email_login import Mail
        from tests.galpi.test_accounts import register
        from tests.galpi.test_email_login import verify
        legacy_email = "existing-member@example.org"
        legacy = TestClient(site, base_url=SITE, headers={"Origin":SITE})
        legacy.invite = invite_code
        previous_password = register(legacy, legacy_email)
        previous_uid = legacy.headers["X-Galpi-Workspace"]
        mail = Mail()
        a = site.accounts
        site.accounts = type(a)(a.db, a.archive, a.models, mailer=mail)
        args = verify(legacy, legacy_email, mail)
        assert legacy.post("/work/account/complete",json=dict(args,password=previous_password)).is_success
        mail.sent.clear()
        legacy.close()
    issues = []
    faults = set()
    held_sidebar = []
    held_preload = []
    early = None
    created = []
    held_download = []
    sends = []
    increments = []
    visits = []
    availability = "/work/guest/forms/trial/available"

    def check_public_preview():
        assert not sends and not issues
        assert all(m == "GET" or (m, path) == ("POST", availability) for m, path in visits)

    with TestClient(institution or site, base_url=SITE) as client:

        hint_space=dict(name="가상기획",discoverable=False)
        def dispatch(route):
            req = route.request
            u = urlsplit(req.url)
            visits.append((req.method,u.path))
            if u.path == availability and (req.url != SITE + availability or req.post_data != "{}"):
                issues.append("unexpected public form availability payload")
                return route.abort()
            if u.scheme + "://" + u.netloc not in (SITE, EDITOR):
                issues.append("unexpected origin")
                return route.abort()
            if os.getenv("CHECK_ACCESS_HINTS") and u.path.endswith("/workspaces/discovery") and req.method=="PUT":
                assert req.post_data_json["workspace"]==hint_space["name"]
                hint_space["discoverable"]=req.post_data_json["enabled"]
                return route.fulfill(status=200,json=[hint_space])
            if u.path=="/work/sidebar" and req.method=="POST" and "hold_sidebar" in faults:
                faults.remove("hold_sidebar")
                held_sidebar.append(route)
                return
            if u.path.endswith("/onedit/session") and "hold_preload" in faults and req.frame.page==early:
                faults.remove("hold_preload")
                held_preload.append(route)
                return
            if u.path.endswith("/chats") and u.query and "search" in faults:
                faults.remove("search")
                return route.fulfill(status=503, body="{}")
            if u.path.endswith("/files") and req.method == "POST" and "upload" in faults:
                faults.remove("upload")
                return route.fulfill(status=503, body="{}")
            client.cookies.clear()
            headers = {
                k: v
                for k, v in req.all_headers().items()
                if k not in ("host", "content-length", "accept-encoding")
            }
            # Interception happens before Chromium adds Fetch Metadata. Mirror
            # the loopback HTTPS request only for the host's own child navigation.
            if (u.path.startswith("/work/plugin-frame/") and req.is_navigation_request()
                    and req.url.startswith(SITE + "/") and req.frame.parent_frame
                    and req.frame.parent_frame.url.startswith(SITE + "/")):
                headers.setdefault("sec-fetch-dest", "iframe")
                headers.setdefault("sec-fetch-site", "same-origin")
            res = client.request(
                req.method,
                req.url,
                headers=headers,
                content=req.post_data_buffer,
                follow_redirects=False,
            )
            if u.path.endswith("/onedit/session") and req.frame.page == early and res.status_code == 200:
                created.append(bool(res.json().get("sessionId")))
            response = {
                k: v
                for k, v in res.headers.items()
                if k not in ("transfer-encoding", "content-length", "content-encoding")
            }
            if "set-cookie" in response:
                response["set-cookie"] = "\n".join(res.headers.get_list("set-cookie"))
            body = res.content
            if (os.getenv("CHECK_MODEL_PICKER") and u.path=="/work/connectors" and req.method=="POST"
                    and req.post_data_json.get("action")=="auto.get"):
                pending=dict(groups=[dict(id="law",name="법령",enabled=True)],consent="pending",chatGroups=None)
                return route.fulfill(status=200,headers=response,body=dump(pending))
            if os.getenv("CHECK_ACCESS_HINTS") and res.status_code == 200:
                if u.path.endswith("/me"):
                    body=dump({**res.json(),"workspaces":[hint_space],"personalize":True}).encode()
                if u.path.endswith("/memories") and req.method=="GET":
                    body=dump([dict(id="M1",kind="preference",body="가상 선호 가나다",active=1,confirmed=1,scope="global")]).encode()
                if u.path.endswith("/account/library/page"):
                    body=dump({"docs":[dict(id="D"+str(i),name=name,version=1,archived=True,workspace="가상기획",
                        status="extracted",warnings="[]",approved=int(i!=1),onlyModel="solar" if i==2 else None)
                        for i,name in enumerate(["보관예시.txt","차단예시.txt","이전모델.txt"])]}).encode()
            if os.getenv("CHECK_DRAFT_LIBRARY") and res.status_code == 200:
                # Synthetic metadata only, after authenticating against the isolated site.
                if u.path.endswith("/workspace-drafts") and req.post_data_json == {}:
                    body = dump([dict(name=f"교육훈련 {i:02}차.hwpx", touched=1798390000000-i*60000,
                                      slot=f"draft{i}", chat=f"chat{i}", version=1,
                                      workspace="" if i%2 else "교육기획") for i in range(45)]).encode()
                if u.path.endswith("/recent-documents"):
                    page=range(15,45) if "before=" in u.query else range(15)
                    body = dump([dict(key=f"doc{i}", name=f"보고서{i:02}.hwpx", touched=1798390000000-i,
                                      source=f"src{i}", pinned=False,more=i==14) for i in page]).encode()
            if u.path == "/api/onedit-ai/authorize" and req.method == "POST":
                method = req.post_data_json.get("method")
                if "watch_export" in faults and method == "exportDocument":
                    faults.remove("watch_export")
                    faults.add("delay_export_cleanup")
                elif "delay_export_cleanup" in faults and method == "getState":
                    # Hold the real decision after the server saw the old revision.
                    faults.remove("delay_export_cleanup")
                    held_download.append(lambda: route.fulfill(status=res.status_code, headers=response, body=body))
                    return
            if "/chats/" in u.path and u.query.startswith("after="):
                increments.append(res.json())
            if u.path.endswith("/send"):
                sends.append(u.path)
                if "drop" in faults:
                    faults.remove("drop")
                    frames = body.rstrip().split(b"\n\n")
                    assert b'"done"' in frames[-1]
                    body = b"\n\n".join(frames[:-1]) + b"\n\n"
            route.fulfill(status=res.status_code, headers=response, body=body)

        def visit(mobile=False):
            ctx = browser.new_context(
                viewport=dict(width=390 if mobile else 1440, height=900),
                is_mobile=mobile,
                has_touch=mobile or bool(os.getenv("QA5_TOUCH")),
                service_workers="block",
            )
            ctx.route("**/*", dispatch)
            page = ctx.new_page()
            page.on("pageerror", lambda error: issues.append(error.name))
            page.goto(SITE)
            # Inspect effective permissions without requesting access to devices.
            assert page.evaluate("""() => ['camera','microphone','geolocation'].every(
                feature => !document.featurePolicy.allowsFeature(feature))""")
            return page

        p = visit()
        if os.getenv("CHECK_ROUND8_MAIL") and os.getenv("CHECK_EMAIL_PASSWORD"):
            from galpi import web_access
            p.get_by_role("link",name="로그인",exact=True).click()
            btn(p,"비밀번호를 잊으셨나요?").click()
            expect(btn(p,"인증번호 받기")).to_be_disabled()
            p.locator("input[name=email]").fill(legacy_email)
            expect(btn(p,"인증번호 받기")).to_be_enabled()
            btn(p,"아이디 복구 코드").click()
            submit=btn(p,"새 비밀번호 발급받기")
            expect(submit).to_be_disabled()
            p.locator("input[name=email]").fill("qauser")
            p.locator("input[name=recovery]").fill("sample")
            expect(submit).to_be_enabled()
            p.locator("input[name=recovery]").fill(" ")
            expect(submit).to_be_disabled()
            btn(p,"이메일 인증").click()
            p.locator("input[name=email]").fill(legacy_email)
            with site.accounts.db() as db:
                db.execute("DELETE FROM settings WHERE name=?", (web_access.key("email-otp", legacy_email),))
            btn(p,"인증번호 받기").click()
            otp=p.locator("input[name=otp]")
            expect(otp).to_be_visible()
            expect(submit).to_be_disabled()
            otp.fill("12")
            expect(submit).to_be_disabled()
            otp.fill(mail.sent.pop(legacy_email))
            submit.click()
            expect(p.locator("#issued-password")).to_be_visible()
            assert not issues and not sends
            print("PASS mail and offline recovery buttons")
            return
        if dest := os.getenv("CHECK_MEDIA_CARDS"):
            from scripts.galpi_media_browser import verify as verify_cards
            verify_cards(p, invite_code, Path(dest), site)
            assert not issues and not sends, issues
            return
        if dest := os.getenv("CHECK_PINS"):
            from scripts.galpi_pins_browser import verify as verify_pins
            verify_pins(p, invite_code, Path(dest), site, save_doc)
            assert not issues and not sends, issues
            return
        if dest := os.getenv("CHECK_PRELOAD_CHANGE"):
            from scripts.galpi_preload_browser import verify as verify_preload
            verify_preload(p, invite_code, Path(dest), site, save_doc)
            assert not issues and not sends, issues
            return
        if dest := os.getenv("CHECK_CHATUX"):
            from scripts.galpi_chatux_browser import verify as verify_chatux
            verify_chatux(p, invite_code, Path(dest), site, luna)
            assert not issues, issues
            return
        if dest := os.getenv("CHECK_FOLLOW"):
            from scripts.galpi_follow_browser import verify as verify_follow
            verify_follow(p, invite_code, Path(dest), site, save_doc)
            assert not issues and not sends, issues
            return
        if dest := os.getenv("CHECK_EXPERIENCE"):
            from scripts.galpi_experience_browser import verify as verify_practice
            verify_practice(p, visit, invite_code, Path(dest), site, luna)
            assert not issues and len(sends) == 1, (issues, sends)
            return
        if dest := os.getenv("CHECK_QA307"):
            from scripts.galpi_qa307_browser import verify as verify_qa307
            verify_qa307(p, invite_code, Path(dest), luna, save_doc)
            assert not issues, issues
            return
        if dest := os.getenv("CHECK_ROUND910"):
            from scripts.galpi_round910_browser import verify as verify_round910
            verify_round910(p, invite_code, Path(dest), luna)
            assert not issues, issues
            return
        if dest := os.getenv("CHECK_ROUND8"):
            from scripts.galpi_round8_browser import verify as verify_round8
            verify_round8(p, visit, invite_code, Path(dest), luna)
            assert not issues and len(sends)==1, (issues, sends)
            return
        if dest := os.getenv("CHECK_ROUND7"):
            from scripts.galpi_round7_browser import verify as verify_round7
            verify_round7(p, visit, invite_code, Path(dest), site)
            assert not issues and not sends, issues
            return
        if dest := os.getenv("CHECK_ROUND6"):
            from scripts.galpi_round6_browser import verify as verify_round6
            verify_round6(p, invite_code, Path(dest))
            assert not issues and not sends, issues
            return
        if dest := os.getenv("CHECK_ROUND5"):
            from scripts.galpi_round5_browser import verify as verify_round5
            verify_round5(p, invite_code, Path(dest), solar, luna)
            assert not issues, issues
            return
        if dest := os.getenv("CHECK_ROUND4"):
            from scripts.galpi_round4_browser import verify as verify_round4
            verify_round4(p, invite_code, Path(dest))
            assert not issues and not sends and not luna.inputs and not solar.inputs, issues
            return
        if dest := os.getenv("CHECK_ROUND3"):
            from scripts.galpi_round3_browser import verify
            verify(p, invite_code, Path(dest))
            assert not issues, issues
            return
        if dest := os.getenv("CHECK_QA7_PLUGIN"):
            from scripts.galpi_qa7_tabs import verify
            verify(p, invite_code, Path(dest))
            assert not issues and not sends and not luna.inputs and not solar.inputs, issues
            return
        if dest := os.getenv("CHECK_QA6_PLUGIN"):
            from scripts.galpi_qa6_links import verify
            verify(p, invite_code, Path(dest), site.work.state.store)
            assert not issues and not sends and not luna.inputs and not solar.inputs, issues
            return
        if dest := os.getenv("CHECK_QA5_PLUGIN"):
            from scripts.galpi_qa5_browser import verify
            verify(p, SITE, invite_code, Path(dest))
            assert not issues and not sends and not luna.inputs and not solar.inputs, issues
            return
        if dest := os.getenv("CHECK_QA4_PLUGIN"):
            from scripts.galpi_skill_reset_browser import verify
            verify(p, invite_code, Path(dest))
            assert not issues and not sends and not luna.inputs and not solar.inputs, issues
            return
        if dest := os.getenv("CHECK_MARKET_FIELDS"):
            from scripts.galpi_market_fields_browser import verify
            verify(p, visit, SITE, invite_code, Path(dest))
            assert not issues and not sends and not luna.inputs and not solar.inputs, issues
            return
        if dest := os.getenv("CHECK_FORM_SESSION"):
            from scripts.galpi_form_session_browser import verify
            verify(p, SITE, invite_code, Path(dest))
            assert not issues and not sends and not luna.inputs and not solar.inputs, issues
            return
        if dest := os.getenv("CHECK_STUDIO_SHARING"):
            from scripts.galpi_studio_sharing_browser import verify
            verify(p, visit, invite_code, luna, Path(dest), save_doc)
            assert not issues, issues
            return
        if institution:
            institution.check(p)
            close_profile(p)
            assert not issues and not sends, issues
            return
        name = "별빛 시험자"
        expect(p).to_have_title("온AI 베타")
        expect(p.locator(".intro-nav .wordmark")).to_have_text("온AI BETA")
        lab = p.get_by_alt_text("AI정부실험실 시범 서비스")
        expect(p.locator(".intro-brand .lab-cross")).to_have_text("×")
        expect(lab).to_be_visible()
        lab.evaluate("image => image.decode()")
        expect(lab).to_have_css("object-fit", "cover")
        expect(p.locator(".intro-nav nav")).to_have_count(0)
        expect(p.locator(".intro-foot a[href='/about/#product']")).to_be_visible()
        guide = p.context.new_page()
        guide.goto(SITE)
        expect(guide.locator(".intro-nav a[href='/about/']")).to_have_count(0)
        expect(guide.locator(".intro-foot a")).to_have_text([
            "서비스 소개", "제품 정보 및 오픈소스", "서비스 이용약관", "개인정보 처리방침"])
        guide.locator(".intro-foot a[href='/about/']").click()
        expect(guide.locator(".hero")).to_contain_text("AI정부실험실")
        expect(guide.locator("#product:visible, #privacy:visible, #terms:visible")).to_have_count(0)
        for width in (1366, 390):
            guide.set_viewport_size({"width": width, "height": 860})
            expect(guide.locator(".wrap.hero")).to_have_css("display", "grid")
            assert guide.evaluate("document.documentElement.scrollWidth <= innerWidth")
        for anchor in ("features", "edit", "together"):
            guide.locator(f"#structure a[href='#{anchor}']").click()
            expect(guide.locator("#" + anchor)).to_be_visible()
            guide.locator("nav a[href='#structure']").click()
        for anchor in ("product", "terms", "privacy"):
            guide.goto(SITE)
            guide.locator(f".intro-foot a[href='/about/#{anchor}']").click()
            expect(guide.locator("#" + anchor)).to_be_visible()
            expect(guide.locator(".hero")).to_be_hidden()
        guide.close()
        preview = p.locator(".intro-hero")
        expect(preview.locator("h1")).to_contain_text("최종본이 세 개다")
        expect(p.locator("#account-email")).to_have_count(0)
        p.emulate_media(reduced_motion="no-preference")
        btn(p, "예시 일시정지").click()
        progress = preview.locator(".story-track i")
        expect(progress).to_have_css("animation-play-state", "paused")
        choices = preview.locator(".intro-features button")
        expect(choices).to_have_text(["공동편집", "서식 채우기", "문서 취합"])
        for index, (scene, label, before) in enumerate([
                ("coauthor", "공동편집", "오후 6시"),
                ("forms", "서식 채우기", "주요 성과 요약.hwpx"),
                ("collection", "문서 취합", "온누리시")]):
            choices.nth(index).click()
            expect(choices.nth(index)).to_have_attribute("aria-pressed", "true")
            expect(preview).to_have_attribute("data-scene", scene)
            expect(preview.locator(".story-paper")).to_contain_text(before)
            btn(preview, label+" 화면 보기").click()
            expect(preview).to_have_attribute("data-step", "1")
            screen = preview.locator(".story-screen")
            screen.locator("img").evaluate("img=>img.decode()")
            screen.click()
            expect(p.get_by_role("dialog", name=label+" 화면 예시")).to_be_visible()
            p.keyboard.press("Escape")
            expect(screen).to_be_focused()
            expect(progress).to_have_css("animation-play-state", "paused")
        btn(preview, "처음부터 다시 보기").click()
        expect(preview.locator(".story-paper")).to_contain_text("오후 6시")
        btn(p, "예시 재생").click()
        expect(progress).to_have_css("animation-play-state", "running")
        check_public_preview()
        expect(btn(p,"로그인 없이 대화 체험")).to_have_count(0)
        expect(btn(p,"코드 없이 체험하기")).to_have_count(0)
        expect(p.get_by_label("메시지",exact=True)).to_have_count(0)
        preview.get_by_role("link", name="로그인하고 시작", exact=True).click()
        expect(p.locator(".account-entry .wordmark")).to_have_text("온AI BETA")
        expect(p.locator("#account-name")).to_have_count(0)
        p.go_back()
        p.get_by_role("link", name="회원가입").click()
        print("PASS public landing, report examples and account navigation",flush=True)
        if os.getenv("CHECK_EMAIL_PASSWORD"):
            expect(btn(p, "비밀번호 발급")).to_have_attribute("aria-pressed","true")
            expect(p.get_by_text("소속 기관이 승인한 공무원만",exact=False)).to_be_visible()
            btn(p,"이메일 인증").click()
            expect(p.get_by_text("소속 기관이 승인한 공무원만",exact=False)).to_contain_text("소속 기관 담당자")
            btn(p,"비밀번호 발급").click()
            expect(p.get_by_text("소속 기관 담당자에게 받은",exact=False)).to_be_visible()
            for label in ["서비스 이용약관","개인정보 처리방침"]:
                expect(p.locator("form").get_by_role("link",name=label,exact=True)).to_be_visible()
            p.get_by_label("아이디", exact=True).fill("local_123")
            p.get_by_label("이름", exact=True).fill(name)
            p.get_by_label("가입코드", exact=True).fill(invite_code)
            btn(p, "가입하고 비밀번호 받기").click()
            generated = p.locator("#issued-password").input_value()
            btn(p, "비밀번호 분실에 대비해 복구 코드 받기").click()
            backup = p.get_by_label("일회용 복구 코드",exact=False).input_value()
            assert backup.startswith("RK-")
            btn(p, "보관했어요. 시작하기").click()
            expect(p.get_by_label("메시지",exact=True)).to_be_visible()
            def workspace(page):
                return page.evaluate("async()=> (await (await fetch('/work/session')).json()).workspace")
            local_uid = workspace(p)
            assert local_uid and local_uid != previous_uid
            p.context.close()
            for identifier, secret, expected_uid in [("local_123",generated,local_uid),(legacy_email,previous_password,previous_uid)]:
                logged = visit(True)
                logged.get_by_role("link",name="로그인",exact=True).click()
                logged.get_by_label("아이디 또는 이메일",exact=True).fill(identifier)
                logged.get_by_label("비밀번호", exact=True).fill("invalid-local-credential")
                btn(logged, "로그인").click()
                expect(logged.get_by_role("alert")).to_have_text("아이디 또는 이메일과 발급 비밀번호를 확인하세요.")
                assert not workspace(logged)
                logged.get_by_label("비밀번호",exact=True).fill(secret)
                btn(logged,"로그인").click()
                expect(logged.get_by_label("메시지",exact=True)).to_be_visible()
                assert workspace(logged) == expected_uid and not mail.sent and not sends
                if identifier==legacy_email and os.getenv("CHECK_SIGNUP_PANEL"):
                    check_signup_codes(logged,expected_uid)
                logged.context.close()
            recovery = visit()
            recovery.get_by_role("link",name="로그인",exact=True).click()
            recovery.get_by_label("아이디 또는 이메일",exact=True).fill("local_123")
            btn(recovery,"비밀번호를 잊으셨나요?").click()
            recovery.get_by_label("일회용 복구 코드",exact=True).fill(backup)
            btn(recovery,"새 비밀번호 발급받기").click()
            assert recovery.locator("#issued-password").input_value() != generated
            assert workspace(recovery) == local_uid and not mail.sent
            recovery.context.close()
            print("PASS ID signup, recovery, new device ID and verified legacy password login")
            p=visit()
            p.get_by_role("link",name="회원가입",exact=True).click()
            btn(p, "이메일 인증").click()
            for label in ["서비스 이용약관","개인정보 처리방침"]:
                expect(p.locator("form").get_by_role("link",name=label,exact=True)).to_be_visible()
            p.get_by_label("이메일", exact=True).fill(EMAIL)
            btn(p, "인증번호 받기").click()
            otp = p.locator("input[name=otp]")
            expect(otp).to_be_visible()
            otp.fill(mail.sent.pop(EMAIL))
            btn(p, "이메일 인증하기").click()
            p.get_by_label("이름", exact=True).fill(name)
            p.get_by_label("가입코드", exact=True).fill(invite_code)
            btn(p, "가입하고 비밀번호 받기").click()
            issued = p.locator("#issued-password").input_value()
            assert len(issued) == 23
            btn(p, "보관했어요. 시작하기").click()
            expect(p.locator(".topbar .page-title")).to_have_text("새 대화")
            p.context.close()
            phone = visit(True)
            phone.emulate_media(color_scheme="dark")
            phone.reload()
            expect(phone.locator("html")).to_have_attribute("data-theme","dark")
            phone.get_by_role("link", name="로그인", exact=True).click()
            expect(btn(phone, "비밀번호")).to_have_attribute("aria-pressed","true")
            expect(phone.get_by_role("checkbox")).to_have_count(1)
            expect(phone.get_by_label("비밀번호",exact=True)).to_have_attribute("type","password")
            btn(phone,"비밀번호 보기").click()
            expect(phone.get_by_label("비밀번호",exact=True)).to_have_attribute("type","text")
            btn(phone,"비밀번호 숨기기").click()
            assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
            phone.get_by_label("아이디 또는 이메일", exact=True).fill(EMAIL)
            phone.get_by_label("비밀번호", exact=True).fill(issued)
            btn(phone, "로그인").click()
            expect(phone.get_by_label("메시지", exact=True)).to_be_visible()
            assert not mail.sent and not issues and not sends
            from galpi import web_access
            with site.accounts.db() as db:
                db.execute("DELETE FROM settings WHERE name=?", (web_access.key("email-otp", EMAIL),))
            phone.context.close()
            otp_login = visit()
            otp_login.get_by_role("link", name="로그인", exact=True).click()
            btn(otp_login,"이메일 인증번호").click()
            expect(otp_login.locator("input[name=password]")).to_have_count(0)
            expect(otp_login.get_by_role("checkbox")).to_have_count(0)
            otp_login.get_by_label("이메일",exact=True).fill(EMAIL)
            btn(otp_login,"인증번호 받기").click()
            otp = otp_login.locator("input[name=otp]")
            expect(otp).to_be_visible()
            otp.fill(mail.sent.pop(EMAIL))
            btn(otp_login,"로그인").click()
            expect(otp_login.get_by_label("메시지",exact=True)).to_be_visible()
            expect(otp_login.locator("#issued-password")).to_have_count(0)
            with site.accounts.db() as db:
                db.execute("DELETE FROM settings WHERE name=?", (web_access.key("email-otp", EMAIL),))
            otp_login.context.close()
            reset = visit()
            reset.get_by_role("link", name="로그인", exact=True).click()
            expect(reset.get_by_role("heading",name="로그인",exact=True)).to_be_visible()
            reset.get_by_label("아이디 또는 이메일", exact=True).fill(EMAIL)
            btn(reset, "비밀번호를 잊으셨나요?").click()
            expect(reset.get_by_role("heading",name="비밀번호 재발급")).to_be_visible()
            expect(reset.get_by_role("checkbox")).to_have_count(0)
            expect(reset.get_by_label("이메일",exact=True)).to_have_value(EMAIL)
            btn(reset, "인증번호 받기").click()
            otp = reset.locator("input[name=otp]")
            expect(otp).to_be_visible()
            otp.fill(mail.sent.pop(EMAIL))
            btn(reset, "새 비밀번호 발급받기").click()
            assert reset.locator("#issued-password").input_value() != issued
            btn(reset, "보관했어요. 시작하기").click()
            expect(reset.locator(".topbar .page-title")).to_have_text("새 대화")
            assert not sends and not issues
            reset.context.unroute_all(behavior="wait")
            reset.context.close()
            print("PASS email proof, generated password, email code login, independent mobile login and password reset")
            other=visit()
            other.get_by_role("link",name="회원가입",exact=True).click()
            btn(other,"이메일 인증").click()
            email="code-only@example.org"
            other.get_by_label("이메일",exact=True).fill(email)
            btn(other,"인증번호 받기").click()
            expect(other.locator("input[name=otp]")).to_be_visible()
            other.locator("input[name=otp]").fill(mail.sent.pop(email))
            btn(other,"이메일 인증하기").click()
            other.get_by_label("이름",exact=True).fill("인증번호 시험자")
            other.get_by_label("가입코드",exact=True).fill(invite_code)
            btn(other,"이메일 인증번호만 사용해 가입").click()
            expect(other.get_by_label("메시지",exact=True)).to_be_visible()
            expect(other.locator("#issued-password")).to_have_count(0)
            assert not sends and not issues
            other.context.unroute_all(behavior="wait")
            other.context.close()
            print("PASS email-only signup")
            return
        if timings := os.getenv("CHECK_SIGNIN_TIMINGS"):
            from scripts.galpi_signin_browser import benchmark
            benchmark(p, invite_code, timings)
            close_profile(p)
            assert not issues and not sends, issues
            return
        if os.getenv("CHECK_LOCAL_ID"):
            p.get_by_label("이름",exact=True).fill(name)
            p.get_by_label("아이디 또는 이메일",exact=True).fill("Trial_26")
            p.locator("#signup-code").fill(invite_code)
            btn(p,"가입하고 비밀번호 받기").click()
            issued = p.locator("#issued-password").input_value(timeout=6000)
            btn(p,"비밀번호 분실에 대비해 복구 코드 받기").click()
            proof = p.locator("#account-backup").input_value(timeout=6000)
            assert proof.startswith("RK-")
            btn(p,"보관했어요. 시작하기").click()
            expect(p.get_by_label("메시지",exact=True)).to_be_enabled()
            def signin(secret):
                mobile = visit(True)
                mobile.get_by_role("link", name="로그인", exact=True).click()
                mobile.locator("#account-email").fill("trial_26")
                mobile.locator("#account-password").fill("invalid-local-credential")
                btn(mobile, "로그인").click()
                expect(mobile.get_by_role("alert")).to_have_text("계정과 비밀번호를 확인해 주세요.")
                mobile.locator("#account-password").fill(secret)
                btn(mobile,"로그인").click()
                expect(mobile.get_by_label("메시지",exact=True)).to_be_enabled()
                mobile.context.close()
            signin(issued)
            reset = visit()
            reset.get_by_role("link",name="로그인",exact=True).click()
            btn(reset,"비밀번호를 잊으셨나요?").click()
            reset.locator("#account-email").fill("trial_26")
            reset.locator("#recovery-key").fill(proof)
            btn(reset,"복구하고 새 비밀번호 받기").click()
            replacement=reset.locator("#issued-password").input_value(timeout=6000)
            assert replacement!=issued
            signin(replacement)
            assert not sends and not issues and not any("send-code" in path for _,path in visits)
            print("PASS local ID desktop signup, mobile password login, recovery and repeat login without email")
            return
        p.locator("#account-email").fill(EMAIL)
        p.locator("#signup-code").fill(invite_code)
        btn(p, "가입하고 비밀번호 받기").click()
        expect(p.locator("#account-name:invalid")).to_have_count(1)
        assert "이름" in p.locator("#account-name").evaluate("el=>el.validationMessage")
        p.get_by_label("이름", exact=True).fill(name)
        btn(p, "가입하고 비밀번호 받기").click()
        password = p.locator("#issued-password").input_value()
        btn(p, "보관했어요. 시작하기").click()
        expect(p.locator("#chat-sidebar .identity > span:nth-child(2)")).to_have_text(name)
        expect(p.locator("#chat-sidebar .wordmark")).to_have_text("온AI BETA")
        expect(p.locator(".topbar .page-title")).to_have_text("새 대화")
        expect(p.locator(".bottom-note")).to_have_text(WORK_NOTE)

        def mobile_preload(delay=0, cancel=False):
            nonlocal early
            created.clear()
            # Hold the unbound session response so the first editor click races
            # startup. The existing preload must be reused even on mobile.
            early=visit(True)
            early.get_by_role("link",name="로그인",exact=True).click()
            faults.add("hold_preload")
            requests = []
            responses = []
            def record(request):
                if urlsplit(request.url).path.endswith("/onedit/session"):
                    requests.append("preload" if request.post_data_json.get("preload") else "direct")
            early.on("request", record)
            early.on("response", lambda response: responses.append(response.status)
                     if urlsplit(response.url).path.endswith("/onedit/session") else None)
            early.locator("#account-email").fill(EMAIL)
            early.locator("#account-password").fill(password)
            with early.expect_request(lambda request:urlsplit(request.url).path.endswith("/onedit/session"),timeout=30000):
                btn(early,"로그인").click()
            expect(early.get_by_label("메시지",exact=True)).to_be_enabled()
            assert len(held_preload)==1
            if cancel:
                held_preload.pop().abort()
                close_profile(early)
                assert requests == ["preload"] and not responses and not created
                print("PASS cancelled mobile preload before admission", flush=True)
                return
            btn(early,"온편집 열기").click()
            opening = btn(early, "온편집 열기")
            expect(opening).to_be_disabled()
            status = opening.get_by_role("status")
            expect(status).to_be_visible()
            expect(status).to_have_text("온편집에서 문서를 여는 중…")
            if delay:
                early.wait_for_timeout(delay)
                expect(opening).to_be_disabled()
            dispatch(held_preload.pop())
            expect(early.locator(".onedit-pane")).to_have_attribute("data-editor-ready","true",timeout=60000)
            expect(early.locator(".editor-placeholder")).to_have_count(0,timeout=60000)
            expect(early.frame_locator("iframe").locator("#pages svg").first).to_be_visible()
            expect(early.frame_locator("iframe").locator("#view-status")).to_have_attribute("data-view-mode","width")
            print("Mobile preload", delay, requests, responses, "created", len(created), flush=True)
            assert requests == ["preload"] and responses == [200] and created == [True]
            print("PASS mobile opening during preload uses one editor session and frame",flush=True)
            close_profile(early)

        if os.getenv("CHECK_MOBILE_PRELOAD"):
            mobile_preload(cancel=True)
            for delay in (0, 500, 2000):
                mobile_preload(delay)
            close_profile(p)
            print("PASS delayed mobile preload and cancellation", flush=True)
            return
        if dest:=os.getenv("CHECK_QUICK_START"):
            quick = p.locator(".quick-start")
            composer = p.locator(".composer")
            model_picker=p.get_by_role("combobox",name="대화 모델")
            expect(model_picker).to_have_value("solar")
            box = p.get_by_label("메시지",exact=True)
            expect(box).to_be_focused()
            p.keyboard.press("Tab")
            expect(p.get_by_role("link", name="본문으로 건너뛰기")).to_be_focused()
            p.keyboard.press("Enter")
            expect(p.locator("#chat-workspace")).to_be_focused()
            p.get_by_role("link", name="입력창으로 건너뛰기").focus()
            p.keyboard.press("Enter")
            expect(box).to_be_focused()
            expect(p.locator(".side-library button")).to_have_text(["한글문서 편집","공동편집","서식 채우기","문서 취합","문서함","업무도구"])
            p.locator(".toolbar .attach").focus()
            p.keyboard.press("Tab")
            expect(model_picker).to_be_focused()
            assert model_picker.evaluate("e=>getComputedStyle(e.parentElement).outlineWidth==='2px'")
            p.locator(".library-trigger").focus()
            p.keyboard.press("/")
            expect(box).to_be_focused()
            box.press("/")
            expect(box).to_have_value("/")
            box.press("Escape")
            box.fill("")
            attach = btn(composer,"첨부")
            expect(composer.locator(".auto-first")).to_have_count(0)
            expect(composer.locator(".toolbar .scope-trigger")).to_have_text("AI 검색 범위 기본")
            for mid,desc in [("luna","GPT-6 루나"),("inkling","상세하게 - 잉클링2 스몰"),("solar","간결하게 - 솔라 4.5 미니")]:
                expect(composer.locator(f'option[value="{mid}"]')).to_have_text(desc)
                model_picker.select_option(mid)
                expect(model_picker).to_have_value(mid)
                expect(composer.locator(".work-model > span")).to_have_text(desc)
            expect(composer).not_to_contain_text("문서 편집 · Gemma 4")
            for width,height in ((1363,936),(390,844),(320,660)):
                p.set_viewport_size(dict(width=width,height=height))
                expect(quick.locator("button")).to_have_text(["회의록으로 보고서 초안","자료 핵심 요약","문안 검토"])
                p.mouse.move(1,1)
                p.wait_for_timeout(400)
                assert quick.evaluate("e=>getComputedStyle(e).overflowY==='visible' && e.scrollHeight<=e.clientHeight+1")
                before = composer.bounding_box()
                assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
                p.screenshot(path=Path(dest)/f"home-{width}.png")
                assert composer.locator(".work-model > span").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                if width==1363:
                    model_picker.click()
                    p.screenshot(path=Path(dest)/"model-choices.png")
                    p.keyboard.press("Escape")
                attach.click()
                menu = p.get_by_role("group",name="첨부 및 자료")
                expect(menu).to_be_visible()
                expect(menu.locator(".attach-notice,.attachment-formats")).to_have_count(0)
                for name in ("자료원 검색","플러그인"):
                    expect(btn(menu,name)).to_have_count(0)
                assert abs(composer.bounding_box()["y"]-before["y"])<1
                expect(btn(menu,"파일 첨부")).to_be_focused()
                assert menu.evaluate("el=>el.scrollWidth<=el.clientWidth")
                p.screenshot(path=Path(dest)/f"menu-{width}.png")
                p.keyboard.press("Escape")
                expect(attach).to_be_focused()
                trigger=composer.locator(".scope-trigger")
                trigger.click()
                panel=p.get_by_role("group",name="AI 검색 범위",exact=True)
                expect(panel).to_be_in_viewport(ratio=1)
                expect(panel.locator("summary")).to_contain_text("외부 자료원")
                assert abs(composer.bounding_box()["y"]-before["y"])<1
                assert panel.evaluate("el=>el.scrollWidth<=el.clientWidth")
                p.screenshot(path=Path(dest)/f"scope-{width}.png")
                p.keyboard.press("Escape")
                expect(trigger).to_be_focused()
                print("PASS stable menus",width)
            p.set_viewport_size(dict(width=1363,height=936))
            p.wait_for_timeout(400)
            attach.click()
            expect(btn(menu,"한글 문서 열기")).to_have_count(0)
            expect(btn(menu,"파일 합치기").locator("small")).to_contain_text("HWPX")
            p.screenshot(path=Path(dest)/"plus.png")
            btn(menu,"파일 합치기").click()
            expect(p.locator(".weekly-compile")).to_be_visible()
            p.keyboard.press("Escape")
            rail=p.locator("#chat-sidebar")
            btn(rail,"한글문서 편집").click()
            expect(p.get_by_role("dialog",name="불러오기",exact=True)).to_be_visible()
            p.keyboard.press("Escape")
            for name in ["가상기획","예산 검토","교육 지원","운영 현황","현장 점검","교통 대책","추진 실적"]:
                btn(rail,"새 업무공간").click()
                p.get_by_placeholder("업무공간 이름").fill(name)
                btn(p,"만들기").click()
                expect(btn(rail,name)).to_be_visible()
            scope=composer.locator(".composer-scope")
            scope.locator(".scope-trigger").click()
            spaces=scope.locator(".scope-list")
            assert spaces.evaluate("e=>e.scrollHeight>e.clientHeight")
            def choose_space(name,enabled):
                toggle=spaces.get_by_role("switch",name=name,exact=True)
                toggle.click()
                expect(toggle).to_be_checked(checked=enabled)
            choose_space("가상기획",True)
            choose_space("예산 검토",True)
            expect(scope.locator(".scope-trigger")).to_contain_text("선택")
            expect(scope.locator(".scope-trigger")).to_have_attribute("title",re.compile(re.escape("2개 공간")))
            expect(btn(scope,"이 대화만")).to_have_count(0)
            scope.locator("summary").click()
            switches=scope.locator(".scope-connectors").get_by_role("switch")
            expect(switches.first).to_be_visible()
            expect(switches).to_have_count(3)
            p.once("dialog",lambda d:d.accept())
            switches.first.click()
            expect(switches.first).to_be_checked()
            expect(switches.nth(1)).not_to_be_checked()
            expect(switches.nth(2)).not_to_be_checked()
            p.screenshot(path=Path(dest)/"connectors.png")
            p.set_viewport_size(dict(width=390,height=844))
            expect(spaces).to_be_visible()
            expect(switches.last).to_be_in_viewport()
            p.screenshot(path=Path(dest)/"mobile-switches.png")
            p.set_viewport_size(dict(width=1363,height=936))
            switches.first.click()
            expect(switches.first).not_to_be_checked()
            p.keyboard.press("Escape")
            for button in quick.locator("button").all():
                button.hover()
                p.wait_for_timeout(350)
                assert button.evaluate("b=>getComputedStyle(b,'::after').visibility==='visible'")
            for label,title in [("한글문서 편집","불러오기"),("공동편집","공동편집")]:
                btn(rail,label).click()
                dialog=p.get_by_role("dialog",name=title,exact=True)
                expect(dialog).to_be_visible()
                if title=="공동편집":
                    expect(btn(dialog,"새 문서")).to_have_attribute("aria-pressed","true")
                if title=="불러오기":
                    expect(dialog.locator("select")).to_have_count(0)
                    expect(dialog.locator(".workspace-open")).to_be_visible()
                    p.screenshot(path=Path(dest)/"open.png")
                    with p.expect_file_chooser():
                        dialog.locator(".device-open").click()
                p.keyboard.press("Escape")
                expect(dialog).to_have_count(0)
                print("PASS",label)
            p.get_by_role("combobox", name="대화 모델").select_option("luna")
            luna.replies=["예시 보고서 확인"]
            btn(quick,"회의록으로 보고서 초안").click()
            expect(box).to_be_focused()
            assert "회의록" in box.input_value() and "보고서" in box.input_value() and not sends
            p.locator('input[type=file][multiple]').first.set_input_files({
                "name":"회의록.txt","mimeType":"text/plain","buffer":"가상 회의에서 시범 운영을 결정함.".encode()})
            expect(p.locator(".uploads")).to_contain_text("회의록.txt")
            expect(btn(composer,"전송")).to_be_enabled()
            p.screenshot(path=Path(dest)/"report.png")
            box.press("Enter")
            expect(p.locator("article .markdown")).to_contain_text("예시 보고서 확인",timeout=15000)
            expect(btn(composer,"중지")).to_have_count(0)
            p.wait_for_timeout(750)
            scope.locator(".scope-trigger").click()
            expect(btn(scope,"대화 연결 변경")).to_have_count(0)
            expect(scope.locator(".scope-trigger")).to_contain_text("선택")
            expect(scope.locator(".scope-trigger")).to_have_attribute("title",re.compile(re.escape("2개 공간")))
            choose_space("예산 검토",False)
            expect(scope.locator(".scope-trigger")).to_contain_text("선택")
            expect(scope.locator(".scope-trigger")).to_have_attribute("title",re.compile(re.escape("가상기획")))
            p.keyboard.press("Escape")
            assert len(sends)==1 and not issues
            print("PASS draft only, Enter sends once", flush=True)
            row=p.locator("#chat-sidebar .thread-item[data-anchor]").first
            actions=row.locator(".row-actions")
            expect(actions).to_have_css("opacity","0")
            row.hover()
            expect(actions).to_have_css("opacity","1")
            p.mouse.move(1,1)
            row.locator(".chat-row").focus()
            p.keyboard.press("Tab")
            expect(row.locator(".row-pin")).to_be_focused()
            expect(actions).to_have_css("opacity","1")
            assert p.locator("#chat-sidebar button:visible").evaluate_all(
                "els=>els.every(e=>e.offsetWidth>=24 && e.offsetHeight>=24)")
            p.screenshot(path=Path(dest)/"sidebar-focus.png")
            btn(p,"업무도구").click()
            market=p.locator("dialog.tool-market")
            btn(market,"둘러보기").click()
            market.get_by_role("searchbox",name="업무도구 검색").fill("주간업무보고")
            btn(market.locator(".tm-grid"),"주간업무보고").click()
            btn(market,"내 도구에 등록").click()
            expect(btn(market,"주간업무보고 열기")).to_be_enabled()
            expect(p.locator(".weekly-shortcut")).to_have_count(0)
            btn(market,"왼쪽 메뉴에 표시").click()
            expect(p.locator(".weekly-shortcut")).to_have_count(1)
            btn(market,"내 도구에서 제거").click()
            expect(btn(market,"내 도구에 등록")).to_be_visible()
            expect(p.locator(".weekly-shortcut")).to_have_count(0)
            print("PASS optional weekly registration, pin and removal")
            p.keyboard.press("Escape")
            btn(p,"새 대화 시작").click()
            model_picker.select_option("luna")
            luna.replies=["일정 검토 완료"]
            box.fill("회의 일정을 확인해 줘")
            btn(composer,"전송").click()
            expect(p.locator("article .markdown").last).to_contain_text("일정 검토 완료",timeout=15000)
            expect(btn(composer,"중지")).to_have_count(0)
            box.fill("미전송 초안")
            scope.locator(".scope-trigger").click()
            choose_space("추진 실적",True)
            expect(scope.locator(".scope-trigger")).to_contain_text("선택")
            expect(scope.locator(".scope-trigger")).to_have_attribute("title",re.compile(re.escape("2개 공간")))
            expect(box).to_have_value("미전송 초안")
            p.screenshot(path=Path(dest)/"scope-chat.png")
            assert not issues, issues
            print("PASS registered plugin, connector switches, linked file protection and direct scope change")
            p.keyboard.press("Escape")
            btn(p,"업무도구").click()
            btn(market,"등록·관리").click()
            btn(market,"플러그인 등록").click()
            plugin=p.locator("dialog.plugin-library")
            plugin.get_by_label("플러그인 파일",exact=True).set_input_files({
                "name":"정렬 도우미.html","mimeType":"text/html","buffer":b"<!doctype html><html><body>Fixture</body></html>"})
            plugin.get_by_label("플러그인 이름",exact=True).fill("정렬 도우미")
            plugin.get_by_label("짧은 설명",exact=True).fill("명단을 가나다순으로 정렬")
            plugin.get_by_label("설명",exact=True).fill("이 문장은 상세 화면에서만 표시합니다.")
            p.screenshot(path=Path(dest)/"plugin-form.png")
            btn(plugin,"미리보기").click()
            btn(plugin,"등록하기").click(timeout=10000)
            expect(btn(plugin,"대화에서 실행")).to_be_enabled()
            p.keyboard.press("Escape")
            if market.is_visible():p.keyboard.press("Escape")
            attach.click()
            item=btn(menu,"정렬 도우미")
            expect(item.locator("small")).to_have_text("명단을 가나다순으로 정렬")
            expect(menu).not_to_contain_text("상세 화면에서만")
            p.screenshot(path=Path(dest)/"plugin-short.png")
            item.click()
            expect(p.locator("iframe.plugin-frame")).to_have_attribute("sandbox","allow-scripts")
            expect(box).to_have_value("미전송 초안")
            expect(p.locator("iframe.plugin-frame").content_frame.locator("body")).to_contain_text("Fixture")
            btn(p,"플러그인 닫기").click()
            expect(p.locator("iframe.plugin-frame")).to_have_count(0)
            print("PASS plugin registration and direct launch with a dedicated short description")
            close_profile(p)
            return
        greeting = p.locator(".welcome h1")
        expect(greeting).not_to_have_text("무엇을 도와드릴까요?")
        expect(p.locator(".start-examples")).to_have_count(0)
        composer=p.get_by_label("메시지",exact=True)
        if dest:=os.getenv("CHECK_MEMORY_RECONNECT"):
            from galpi import daily as daily_job
            assert client.portal is not None
            from tests.galpi.test_daily import FIRST, SECONDARY, proposal
            btn(p.locator(".privacy-first"),"확인").click()
            for question in (FIRST, SECONDARY):
                if question==SECONDARY:
                    btn(p,"새 대화 시작").click()
                p.get_by_role("combobox",name="대화 모델").select_option("inkling")
                inkling.replies=["다음 브리핑을 준비하겠습니다."]
                composer.fill(question)
                btn(p,"전송").click()
                expect(btn(p,"복사")).to_be_enabled(timeout=15000)
            assert len(sends)==2
            with site.work.state.store.db() as db:
                assert db.execute("SELECT count(*) FROM galpi_daily_input WHERE done=0").fetchone()[0]==2
                assert db.execute("SELECT model FROM galpi_daily").fetchone()[0]=="inkling"
                db.execute("UPDATE galpi_daily SET destination=?",("0"*64,))
            boundary=daily_job.slot(daily_job.now())+86400
            assert client.portal.call(site.daily.run_due,boundary)==1
            assert len(inkling.inputs)==2
            p.reload()
            p.locator("#chat-sidebar .identity").click()
            btn(p,"개인화").click()
            pause=p.locator(".memory-status")
            expect(pause).to_contain_text("기존 연결이 복구되면")
            confirm_connection=p.get_by_role("button", name="새 연결 사용 확인")
            p.screenshot(path=Path(dest)/"paused.png")
            p.once("dialog",lambda d:d.dismiss())
            confirm_connection.click()
            expect(confirm_connection).to_be_visible()
            assert not any(path.endswith("/auto-memory/reconnect") for _,path in visits)
            p.once("dialog",lambda d:d.accept())
            confirm_connection.click()
            expect(pause).to_contain_text("연결 확인 완료")
            expect(confirm_connection).to_have_count(0)
            p.screenshot(path=Path(dest)/"confirmed.png")
            assert sum(path.endswith("/auto-memory/reconnect") for _,path in visits)==1
            assert len(inkling.inputs)==2
            inkling.replies=[dump(dict(items=[proposal()]))]
            assert client.portal.call(site.daily.run_due,boundary)==1
            assert client.portal.call(site.daily.run_due,boundary)==0
            assert len(inkling.inputs)==3
            p.reload()
            p.locator("#chat-sidebar .identity").click()
            btn(p,"개인화").click()
            expect(pause).to_contain_text("정리 완료")
            expect(confirm_connection).to_have_count(0)
            p.screenshot(path=Path(dest)/"completed.png")
            assert not issues and len(sends)==2
            print("PASS Inkling reconnect, cancellation, single consent, one job and completion after reload")
            return
        if os.getenv("CHECK_EMPTY_SEARCH"):
            p.get_by_text("한글문서 편집",exact=True).click()
            btn(p,"새 빈 문서로 시작하기").click()
            expect(p.locator(".doc-selection strong")).to_contain_text("편집 중",timeout=30000)
            btn(p,"대화 검색").click()
            search=p.locator("dialog.chat-search")
            expect(search).to_be_visible()
            expect(search.locator(".search-row b")).to_have_count(0)
            expect(search).to_contain_text("최근 대화가 없습니다.")
            p.keyboard.press("Escape")
            composer.fill("임시 업무계획을 검토합니다")
            btn(p,"대화 검색").click()
            expect(search.locator(".search-row b")).to_contain_text("임시 업무계획을 검토합니다 · 작성 중")
            p.keyboard.press("Escape")
            expect(composer).to_have_value("임시 업무계획을 검토합니다")
            assert not sends and not issues
            print("PASS recent search omits empty document chats, keeps unsent work without model calls")
            return
        if os.getenv("CHECK_DOWNLOAD_EDIT"):
            btn(p,"온편집 열기").click()
            expect(btn(p,"저장")).to_be_enabled(timeout=45000)
            check_download_edit(p, faults, held_download)
            close_profile(p)
            assert not issues, issues
            return
        if os.getenv("CHECK_MEMO_EDIT"):
            from scripts.galpi_memo_edit_browser import check_memo_edit
            check_memo_edit(p, luna)
            close_profile(p)
            assert not issues, issues
            return
        if os.getenv("CHECK_TURN_NAVIGATION"):
            from scripts.galpi_chat_browser import check_turn_navigation
            check_turn_navigation(p, luna, faults, sends)
            close_profile(p)
            assert not issues, issues
            return
        if timings := os.getenv("CHECK_MARKET_TIMINGS"):
            from scripts.galpi_chat_browser import benchmark
            benchmark(p, luna, sends, visits, timings, market=True)
            close_profile(p)
            assert not issues, issues
            return
        if timings := os.getenv("CHECK_EDITOR_TIMINGS") or os.getenv("CHECK_CHAT_TIMINGS"):
            from scripts.galpi_chat_browser import benchmark
            benchmark(p, luna, sends, visits, timings, save=save_doc if os.getenv("CHECK_EDITOR_TIMINGS") else None)
            close_profile(p)
            assert not issues, issues
            return
        if dest := os.getenv("CHECK_MEMORY_IMPORT"):
            check_memory_import(p, Path(dest), luna, sends)
            assert len(sends) == 1 and not issues, issues
            return
        if dest := os.getenv("CHECK_SKILL_WIZARD"):
            try:
                check_skill_wizard(p, solar, (luna, solar, inkling), Path(dest))
                assert not issues, issues
            except Exception:
                p.screenshot(path=Path(dest)/"failure.png")
                raise
            return
        if os.getenv("CHECK_TOOL_FLOW"):
            offset = len(visits)
            check_tool_flow(p)
            assert not sends and not issues, issues
            assert not any(method == "POST" and ("collection" in path or path.endswith("/weekly-compile"))
                           for method, path in visits[offset:])
            print("PASS quick skill search, market handoff, keyboard return, combine and collection without submission")
            return
        if os.getenv("CHECK_WEEKLY_MERGE"):
            from scripts.galpi_weekly_browser import check_weekly_merge

            evidence = Path(os.getenv("WEEKLY_MERGE_CAPTURES") or root / "weekly")
            check_weekly_merge(p, site.work.state.onedit, sends, luna, [solar, inkling, mock_editor], evidence)
            close_profile(p)
            assert not issues, issues
            print("PASS local HWPX plugin merge, download, reopen and explicit summary on the saved submission set")
            return
        if os.getenv("CHECK_VERSION_ACCESS"):
            btn(p, "내 업무공간 전체").click()
            library = p.locator("#library")
            title = "판본 범위 시험"
            btn(library, "새 업무공간").click()
            library.get_by_label("업무공간 이름", exact=True).fill(title)
            btn(library, "만들기").click()
            expect(library.get_by_role("heading", name=title, exact=True)).to_be_visible()
            check_versions(p, library, visits, title)
            if os.getenv("CHECK_VERSION_ADD"):
                return
            btn(p,"문서함").click()
            btn(library,"휴지통").click()
            trashed=library.locator(".hub-bin .hub-line").filter(has_text="도서관 운영계획_v1.txt")
            expect(trashed).to_have_count(1)
            btn(trashed,"복구").click()
            expect(library).to_contain_text("복구 완료")
            print("PASS deleted version present in trash and restored")
            assert not issues and not sends
            close_profile(p)
            return
        if os.getenv("CHECK_ACCESS_HINTS"):
            def picker():
                btn(p,"첨부").click()
                btn(p,"문서함에서 선택").click()
                row=p.locator(".file-entry").filter(has_text="보관예시.txt")
                expect(row).to_be_visible()
                return row
            p.get_by_role("combobox",name="대화 모델").select_option("luna")
            p.locator("#chat-sidebar .identity").click()
            btn(p,"개인화").click()
            query=p.get_by_role("searchbox",name="기억 검색")
            category=p.get_by_label("기억 분류",exact=True)
            expect(p.get_by_text("가상 선호 가나다",exact=True)).to_be_visible()
            expect(p.get_by_role("switch",name="이전 대화·기억·파일 자동 활용")).to_be_checked()
            expect(p.get_by_text("이 설정만 끄면",exact=False)).to_be_visible()
            query.fill("없는검색어")
            expect(p.get_by_text("검색 조건에 맞는 기억이 없습니다.")).to_be_visible()
            category.select_option("role")
            expect(p.get_by_text("검색 조건에 맞는 기억이 없습니다.")).to_be_visible()
            expect(btn(p,"전체 기억 보기")).to_be_visible(timeout=1500)
            btn(p,"검색어 지우기").click()
            expect(query).to_have_value("")
            expect(category).to_have_value("role")
            btn(p,"전체 기억 보기").click()
            expect(category).to_have_value("")
            expect(p.get_by_text("가상 선호 가나다",exact=True)).to_be_visible()
            p.keyboard.press("Escape")
            row=picker()
            expect(row).to_contain_text("AI 사용 허용 · 자동 검색 범위 밖 · 직접 첨부 불가")
            expect(row.locator(".file-title-open")).to_be_disabled()
            p.keyboard.press("Escape")
            p.locator(".scope-trigger").first.click()
            switch=p.locator(".scope-menu").get_by_role("switch",name="가상기획")
            switch.click()
            expect(switch).to_be_checked()
            p.keyboard.press("Escape")
            row=picker()
            expect(row).to_contain_text("AI 사용 허용 · 자동 검색 가능 · 직접 첨부 가능")
            expect(row.locator(".file-title-open")).to_be_enabled()
            expect(p.locator(".file-entry").filter(has_text="차단예시.txt")).to_contain_text("AI 사용 차단 · 자동 검색 불가 · 직접 첨부 불가")
            limited=p.locator(".file-entry").filter(has_text="이전모델.txt")
            expect(limited).to_contain_text("자동 검색 불가 · 직접 첨부 불가")
            expect(limited.locator(".file-title-open")).to_be_disabled()
            assert not issues and not sends
            print("PASS archive scope, blocked file and memory search recovery")
            return
        if os.getenv("CHECK_REQUEST_DRAFT"):
            offset=len(visits)
            btn(p,"문서 취합").click()
            btn(p,"새 한글 서식으로 요청하기").click(timeout=6000)
            p.locator(".collection-create input[type=file]").set_input_files({"name":"가상원본.hwpx","mimeType":"application/octet-stream","buffer":b"fixture only - never sent"})
            for field,value in (("취합명","가상 자료 검토"),("제출 기한","2032-01-05"),("대상 기관","동부\n서부")):
                p.get_by_label(field,exact=True).fill(value,timeout=4000)
            p.get_by_label("자동 집계",exact=True).check()
            btn(p,"취합 목록").click()
            discard=p.get_by_role("dialog",name="작성 중인 취합 요청을 지울까요?",exact=True)
            btn(p,"새 취합 요청 만들기").click()
            btn(discard,"취소").click()
            btn(p,"작성 중인 취합 요청 이어서 작성").click()
            for field,value in (("취합명","가상 자료 검토"),("제출 기한","2032-01-05"),("대상 기관","동부\n서부")):
                expect(p.get_by_label(field,exact=True)).to_have_value(value)
            expect(p.get_by_label("자동 집계",exact=True)).to_be_checked()
            btn(p,"작성 내용 지우기").click()
            expect(discard).to_be_visible()
            p.keyboard.press("Escape")
            expect(discard).to_have_count(0)
            expect(p.get_by_label("취합명",exact=True)).to_have_value("가상 자료 검토")
            btn(p,"취합 목록").click()
            btn(p,"새 취합 요청 만들기").click()
            btn(discard,"작성 내용 지우기").click()
            expect(p.get_by_label("취합명",exact=True)).to_have_count(0)
            roles={"template":"원본 서식","submission":"기관 제출본","combined":"전체 취합본","report":"종합보고서"}
            docs=[dict(id=k,name=k+".hwpx",version=3,collectionRoles=[k],approved=k!="submission") for k in roles]
            p.route("**/account/library/page",lambda route:route.fulfill(json={"docs":docs}))
            p.route("**/account/library/lookup",lambda route:route.fulfill(json=docs))
            btn(p,"문서함에서 선택").click()
            for role,label in roles.items():
                expect(p.locator(".collection-picker .collection-job").filter(has_text=role+".hwpx")).to_contain_text(label)
            picker=p.locator(".collection-picker .collection-job")
            notice="AI 자동 검색 제외 · 직접 서식 선택 가능"
            expect(picker.filter(has_text=notice)).to_have_count(1)
            blocked=picker.filter(has_text="submission.hwpx")
            expect(blocked).to_contain_text(notice)
            blocked.click()
            expect(p.locator(".collection-create")).to_contain_text("기관 제출본 v3을 서식으로 선택했습니다")
            assert not any(m=="POST" and "collection" in path for m,path in visits[offset:])
            print("PASS request draft, cancel discard, no creation")
            return
        if os.getenv("CHECK_ATTACHMENT_RETURN") or os.getenv("CHECK_EDITOR_RETURN"):
            p.set_viewport_size({"width":1363,"height":936})
            p.get_by_role("combobox",name="대화 모델").select_option("luna")
            luna.replies=["교육 장소는 **누리관**입니다."]
            composer.fill("장소 확인")
            btn(p,"전송").click()
            expect(p.locator("article .markdown")).to_contain_text("누리관",timeout=15000)
            composer.fill("이전 초안")
            for confirm in (False,True):
                p.once("dialog",lambda dialog:dialog.accept() if confirm else dialog.dismiss())
                btn(p.locator("article"),"질문 다시 쓰기").click()
                expect(composer).to_have_value("장소 확인" if confirm else "이전 초안")
            composer.fill("수정 중")
            p.once("dialog",lambda dialog:dialog.accept())
            btn(p,"다시 쓰기 취소").click()
            expect(composer).to_have_value("이전 초안")
            composer.fill("")
            print("PASS rewrite cancel and draft restore")
            btn(p,"새 대화 시작").click()
            composer.fill("미전송 자료 검토")
            expect(p.locator(".bottom-note")).to_have_text(WORK_NOTE)
            expect(p.locator(".quick-collection")).to_have_count(0)
            p.locator('input[type=file][multiple]').first.set_input_files([
                {"name": f"가상자료장문파일명{i}.txt", "mimeType":"text/plain", "buffer":f"local {i}".encode()}
                for i in range(5)
            ])
            labels=p.locator(".uploads .attachment-caption span[title]")
            expect(labels).to_have_count(5,timeout=15000)
            expect(btn(p,"가상자료장문파일명0.txt v1 제외")).to_be_visible()
            p.wait_for_timeout(500)
            p.reload()
            expect(composer).to_have_value("미전송 자료 검토",timeout=12000)
            expect(labels).to_have_count(5,timeout=12000)
            widths=labels.evaluate_all("els=>els.map(el=>el.getBoundingClientRect().width)")
            print("restored five file labels", widths)
            assert min(widths)>30
            for keyboard in (True,False):
                btn(p,"대화 검색").click()
                p.locator("#chat-search").fill("교육 장소는 누리관")
                expect(p.locator(".search-row mark")).to_have_text("교육 장소는 누리관")
                if keyboard:
                    p.locator("#chat-search").press("Enter")
                else:
                    p.locator(".search-row").click()
                expect(p.locator("article .markdown")).to_contain_text("누리관")
                expect(p.locator(".chat-search")).to_have_count(0,timeout=2500)
                expect(labels).to_have_count(0)
                expect(composer).to_have_value("")
                btn(p,"새 대화 시작").click()
                expect(composer).to_have_value("미전송 자료 검토")
                expect(labels).to_have_count(5)
                for i in range(5):
                    expect(btn(p,f"가상자료장문파일명{i}.txt v1 제외")).to_be_enabled()
                print("PASS visible search and new draft return", "Enter" if keyboard else "click")
            if os.getenv("CHECK_EDITOR_RETURN"):
                open_writing_skills(p)
                p.get_by_role("searchbox",name="스킬 검색").fill("기획보고서")
                p.locator(".skill-row").first.click()
                btn(p,"이번 요청에 사용").click()
                btn(p,"온편집 열기").click()
                expect(btn(p,"저장")).to_be_enabled(timeout=30000)
                expect(btn(p,"작성 스킬 해제")).to_be_visible()
                btn(p,"편집창 접기").click()
                btn(p,"대화 검색").click()
                p.locator("#chat-search").fill("교육 장소는 누리관")
                expect(p.locator(".search-row mark")).to_have_text("교육 장소는 누리관")
                p.locator(".search-row").click()
                expect(p.locator("article .markdown")).to_contain_text("누리관")
                btn(p,"새 대화 시작").click()
                expect(composer).to_have_value("")
                expect(labels).to_have_count(0)
                expect(btn(p,"작성 스킬 해제")).to_have_count(0)
                row=btn(p,"미전송 자료 검토 · 작성 중인 질문 열기")
                expect(row).to_be_visible()
                resume=p.get_by_role("button",name="작성 중인 질문 이어쓰기",exact=False)
                expect(resume).to_be_visible()
                p.reload()
                expect(resume).to_be_visible(timeout=12000)
                resume.click()
                expect(composer).to_have_value("미전송 자료 검토")
                expect(labels).to_have_count(5)
                expect(btn(p,"작성 스킬 해제")).to_be_visible()
                for i in range(5):
                    expect(btn(p,f"가상자료장문파일명{i}.txt v1 제외")).to_be_enabled()
                btn(p,"새 대화 시작").click()
                expect(composer).to_have_value("")
                composer.fill("다른 초안")
                expect(resume).to_have_count(0)
                row.click()
                expect(composer).to_have_value("미전송 자료 검토")
                btn(p,"새 대화 시작").click()
                expect(composer).to_have_value("다른 초안")
                expect(labels).to_have_count(0)
                p.wait_for_load_state("networkidle")
                print("PASS editor-bound draft recovery and separate blank draft")
                return
            for i in range(5):
                p.locator(".uploads .remove-attachment").first.click()
            btn(p,"첨부").click()
            btn(p,"문서함에서 선택").click()
            lib=p.locator("#library")
            lib.locator(".hub-filter").click(timeout=4000)
            lib.get_by_label("파일 정렬").select_option("oldest",timeout=5000)
            for i in [0,3]:
                lib.get_by_label("파일명 또는 본문 검색").fill("파일명"+str(i))
                lib.get_by_label(f"가상자료장문파일명{i}.txt v1 선택",exact=True).check(timeout=4000)
            btn(lib,"선택한 2개 첨부").click()
            expect(labels).to_have_count(2)
            btn(p,"첨부").click()
            btn(p,"문서함에서 선택").click()
            lib.locator(".hub-filter").click(timeout=4000)
            expect(lib.get_by_label("파일 정렬")).to_have_value("oldest")
            p.keyboard.press("Escape")
            expect(btn(p,"첨부")).to_be_focused()
            print("PASS multiple searches, batch attach, picker preferences and focus")
            p.locator("#chat-sidebar .identity").click()
            btn(p,"개인화").click()
            btn(p,"선호 추가").click()
            p.locator("#memory-body").fill("가상 선호 저장하지 않기")
            btn(p.locator(".preference-form"),"취소").click()
            expect(btn(p,"선호 추가")).to_be_focused()
            p.keyboard.press("Escape")
            expect(p.locator("#chat-sidebar .identity")).to_be_focused(timeout=2000)
            p.keyboard.press("Tab")
            assert p.evaluate("document.activeElement!==document.body")
            print("PASS preference cancellation and account focus")
            assert not issues, issues
            return
        if os.getenv("CHECK_DRAFT_LIBRARY"):
            check_draft_library(p)
            close_profile(p)
            assert not issues, issues
            return
        if os.getenv("CHECK_PRESS_FIELDS"):
            check_press_fields(p, luna, mock_editor)
            close_profile(p)
            assert not issues, issues
            return
        if os.getenv("CHECK_REPORT_COPY") or os.getenv("CHECK_SPLIT_ATTACHMENTS") or os.getenv("CHECK_MODEL_PICKER"):
            check_report_copy(p, luna)
            close_profile(p)
            assert not issues, issues
            return
        if os.getenv("CHECK_COMPOSER_RETURN"):
            check_composer_return(p, luna, solar, mock_editor)
            close_profile(p)
            assert not issues, issues
            return
        for query, notice in [
            ("첨부한 보도자료 보고 과장님께 보고할 내용만 세 줄로 정리해 줘.", "첨부된 파일이 없습니다"),
            ("첨부한 엑셀에서 부서별 출장비 합계 좀 알려줘.", "첨부된 파일이 없습니다"),
            ("파일 첨부를 못 찾겠어요. 지금 이 화면에서 어디 눌러야 돼요?", "파일 첨부"),
        ]:
            composer.fill(query)
            composer.press("Enter")
            help_box=p.locator(".compose-help")
            expect(help_box).to_contain_text(notice)
            expect(btn(help_box,"문서함에서 선택")).to_be_visible()
            expect(composer).to_have_value(query)
        composer.fill("")
        if os.getenv("CHECK_PERSONAL_SKILLS"):
            check_personal_skills(p, visit, invite_code, luna, solar)
            assert not issues, issues
            return
        if os.getenv("CHECK_WRITING_FLOW"):
            check_formatted_manuscript(p, solar, mock_editor, site, manual=True)
            check_formatted_manuscript(p, solar, mock_editor, site)
            check_recoverable_manuscript(p, solar, mock_editor, sends)
            check_speaking_notes(p, luna, mock_editor)
            check_press_release(p, luna, mock_editor)
            assert not issues, issues
            p.context.close()
            return
        if dest:=os.getenv("CHECK_DELIVERY_FLOW"):
            p.get_by_role("combobox",name="대화 모델").select_option("solar")
            return check_delivery(p,solar,Path(dest))
        if os.getenv("CHECK_SAVED_SELECTION") or os.getenv("CHECK_SELECTION_STAGES"):
            check_saved_selection(p, luna)
            close_profile(p)
            assert not issues, issues
            return
        if dest:=os.getenv("CHECK_ORIGINAL_FLOW"):
            p.get_by_role("combobox",name="대화 모델").select_option("solar")
            return check_original(p, solar, Path(dest))
        first_greeting = greeting.inner_text()
        btn(p,"새 대화 시작").click()
        expect(greeting).not_to_have_text(first_greeting)
        current_greeting = greeting.inner_text()
        p.get_by_label("메시지", exact=True).fill("보고서 작성")
        expect(greeting).to_have_text(current_greeting)
        p.get_by_label("메시지", exact=True).fill("")
        btn(p,"문서함").click()
        expect(p.locator("#library .files-empty")).to_be_visible()
        expect(p.locator(".workspace-field")).to_be_hidden()
        p.keyboard.press("Escape")
        expect(p.frame_locator("iframe").locator("#pages")).to_be_attached(timeout=60000)
        expect(p.locator(".onedit-pane.tucked")).to_have_attribute("data-editor-ready","true",timeout=60000)
        expect(p.locator("iframe")).to_be_hidden()
        assert not any(m=="POST" and url.endswith("/chats") for m,url in visits)
        btn(p,"한글문서 편집").click()
        picker = p.get_by_role("dialog",name="불러오기",exact=True)
        expect(picker.get_by_text("문서함에서",exact=True)).to_be_visible()
        btn(picker,"닫기").click()
        btn(p,"온편집 열기").click()
        expect(p.locator("iframe")).to_be_visible()
        expect(p.frame_locator("iframe").locator("#view-status")).to_have_attribute("data-view-mode","width")
        expect(p.get_by_role("dialog",name="한글 문서")).to_have_count(0)
        expect(p.locator(".editor-placeholder")).to_have_count(0)
        expect(btn(p,"저장")).to_be_enabled()
        expect(p.locator("#chat-sidebar")).to_be_visible()
        expect(p.locator(".editor-status")).not_to_contain_text("실패")
        assert visits.count(("GET","/ai/editor/"))==1
        divider = p.get_by_role("separator", name="채팅과 온편집 너비 조절")
        chat, editor, side = p.locator("#chat-workspace"), p.locator(".onedit-pane"), p.locator("#chat-sidebar")
        rail = side.bounding_box()["width"]
        before, right = chat.bounding_box()["width"], editor.bounding_box()["width"]
        handle = divider.bounding_box()
        x, y = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
        p.mouse.move(x, y)
        p.mouse.down()
        p.mouse.move(x + 95, y, steps=5)
        p.mouse.up()
        assert chat.bounding_box()["width"] > before + 70
        assert editor.bounding_box()["width"] < right - 70
        assert side.bounding_box()["width"] == rail
        divider.press("Home")
        assert chat.bounding_box()["width"] >= 320
        assert chat.bounding_box()["width"] < before
        divider.press("End")
        assert editor.bounding_box()["width"] >= 340
        divider.press("ArrowLeft")
        adjusted = chat.bounding_box()["width"]
        btn(p,"편집창 접기").click()
        expect(divider).to_have_count(0)
        expect(p.locator("#chat-sidebar")).to_be_visible()
        btn(p,"온편집 열기").click()
        expect(divider).to_be_visible()
        assert abs(chat.bounding_box()["width"] - adjusted) < 1
        divider.dblclick()
        assert abs(chat.bounding_box()["width"] - before) < 1
        print("PASS resize chat and editor while keeping sidebar width, keyboard limits and saved split", flush=True)
        btn(p,"저장").click()
        dialog=p.get_by_role("dialog",name="문서 저장")
        dialog.get_by_label("파일명").fill("취소한 파일")
        btn(dialog,"취소").click()
        expect(dialog).to_have_count(0)
        expect(btn(p,"저장")).to_be_enabled()
        save_doc(p,"한글 파일명 시험")
        expect(p.locator(".editor-status")).to_contain_text("저장했습니다")
        blank = check_download_edit(p, faults, held_download)
        combo = p.get_by_role("combobox", name="대화 모델")
        combo.select_option("luna")
        expect(p.locator(".bottom-note")).to_have_text(WORK_NOTE)
        luna.replies = [DOC]
        msg = p.get_by_label("메시지", exact=True)
        btn(p,"첨부").click()
        expect(btn(p,"문서함에서 선택")).to_be_visible()
        expect(btn(p,"이번 질문·첨부만 사용")).to_have_count(0)
        p.keyboard.press("Escape")
        msg.fill("이번 메시지에 적은 사실만 사용해. 독서 모임 한글 문서 만들어줘")
        btn(p, "전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("토요일")
        expect(p.locator("article .author").last).to_have_text("온AI")
        expect(p.locator("article").last).not_to_contain_text("이번 질문·첨부만")
        expect(p.locator("article details.turn-timing")).to_have_count(0)
        expect(p.locator(".active-tools")).to_have_count(0)
        btn(p, "한글 문서로 열기").click()
        expect(p.locator(".editor-status")).to_contain_text("먼저 작업 중인 문서를 저장하세요")
        expect(blank.locator("text").filter(has_text="G").first).to_be_visible()
        expect(p.locator(".doc-review")).to_have_count(0)
        save_doc(p,"한글 파일명 시험 수정")
        expect(p.locator(".editor-status")).to_contain_text("한글 파일명 시험 수정.hwpx")
        if os.getenv("VERSION_CAPTURES"):
            p.screenshot(path=str(Path(os.environ["VERSION_CAPTURES"])/"saved-title.png"))
        blank.click(position={"x":140,"y":130},force=True)
        p.keyboard.type("Edited ")
        expect(p.locator(".editor-status")).to_contain_text("임시 저장됨")
        save_doc(p,"한글 파일명 시험")
        expect(p.locator(".editor-status")).to_contain_text("한글 파일명 시험.hwpx")
        blank.click(position={"x":140,"y":130},force=True)
        p.keyboard.type("Copy ")
        expect(p.locator(".editor-status")).to_contain_text("임시 저장됨")
        btn(p,"저장 옵션").click()
        btn(p,"사본으로 저장").click()
        dialog=p.get_by_role("dialog",name="사본으로 저장")
        dialog.get_by_label("파일명").fill("독립 사본")
        btn(dialog,"사본으로 저장").click()
        expect(dialog).to_have_count(0)
        expect(p.locator(".editor-status")).to_contain_text("독립 사본.hwpx")
        expect(p.frame_locator("iframe").locator("body")).to_contain_text("독립 사본.hwpx")
        btn(p,"문서 닫기").click()
        expect(p.locator(".onedit-pane.tucked")).to_have_attribute("data-editor-ready","true",timeout=60000)
        print("PASS private preload, no idle chat, reuse, blank editor and persistent sidebar",flush=True)
        btn(p, "한글 문서로 열기").click()
        expect(p.locator(".editor-status")).to_contain_text("새 문서를 만들었습니다", timeout=60000)
        expect(p.locator(".doc-review")).to_have_count(0)
        expect(p.locator("article .applied-writing")).to_have_count(0)
        expect(p.locator(".editor-status")).to_contain_text("임시 저장됨")
        bridge = site.work.state.onedit
        def active_session():
            if bridge.distributed:
                from galpi.onedit import transient
                import json
                with bridge.store.db() as db:
                    for raw, in db.execute("SELECT data FROM editor_transient ORDER BY expires DESC"):
                        if (json.loads(raw)["session"]["active"] or {}).get("turn"):
                            return transient.decode(bridge,db,raw)
                raise AssertionError("No distributed working copy")
            return next(s for s in bridge.sessions.values() if s.active and s.active.get("turn"))

        active = active_session()
        active_id = active.sid
        bridge.suspend()
        bridge.sessions.clear()
        bridge.resume(site.models)
        restored = active_session()
        assert active_id == restored.sid and restored is not active
        selection = p.locator(".doc-selection")
        expect(selection.locator("strong")).to_have_text("대화 연결됨 · 독서 모임.hwpx")
        btn(p,"문서 연결 해제").click()
        expect(selection.locator("strong")).to_have_text("편집 중 · 독서 모임.hwpx")
        expect(btn(selection, "이 문서와 대화 연결")).to_be_enabled()
        p.set_viewport_size({"width":1363,"height":936})
        def check_view(stage):
            p.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")
            view=p.evaluate("""()=>({scroll:scrollY, height:document.documentElement.scrollHeight,
                bar:document.querySelector('.topbar').getBoundingClientRect().top,
                input:document.querySelector('.composer').getBoundingClientRect().bottom,
                focus:document.activeElement.tagName,frame:document.querySelector('iframe').offsetHeight})""")
            print(stage,view,flush=True)
            assert view["scroll"]==0 and view["bar"]>=0 and view["input"]<=936
        check_view("open")
        frame = p.frame_locator("iframe")
        glyphs = frame.locator("#pages svg text")
        sentence = glyphs.filter(has_text="토").first
        expect(sentence).to_be_visible()
        sentence.evaluate("el => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))")
        sentence.click(force=True)
        p.keyboard.press("Home")
        p.keyboard.press("Shift+End")
        btn(p, "AI로 수정").click()
        expect(p.locator(".doc-selection p")).to_contain_text("토요일")
        combo.select_option("solar")
        expect(p.locator(".bottom-note")).to_have_text(WORK_NOTE)
        assert not solar.inputs
        solar.replies = ["토요일 두 시 책방 모임"]
        btn(p.locator(".doc-selection"),"수정").click()
        msg.fill("이 문장만 줄여줘")
        btn(p, "전송").click()
        expect(p.locator(".edit-compare.after p")).to_have_text(
            "토요일 두 시 책방 모임"
        )
        assert len(increments)==1 and len(increments[0]["turns"])==1
        assert increments[0]["turns"][0]["parent"]==increments[0]["after"]
        expect(p.locator("article")).to_have_count(2)
        calls=len(solar.inputs)
        btn(p.get_by_role("dialog",name="선택한 부분 수정"),"취소").click()
        btn(p,"수정안 다시 보기").click()
        expect(p.locator(".edit-compare.after p")).to_have_text("토요일 두 시 책방 모임")
        assert len(solar.inputs)==calls
        btn(p, "문서에 반영").click()
        expect(p.get_by_text("문서에 반영했습니다",exact=True)).to_be_visible()
        for command,label in (("실행 취소","실행 취소됨"),("다시 실행","다시 적용됨")):
            btn(p,command).click()
            expect(p.get_by_text(label,exact=True)).to_be_visible()
            expect(p.get_by_text("수정할 부분을 다시 선택하세요.",exact=False)).to_have_count(0)
        print("PASS cancel and reopen with no model call, applied, undo, redo",flush=True)
        expect(p.locator(".editor-status")).to_contain_text("다시 실행했습니다")
        check_view("applied")
        expect(p.locator(".doc-selection .selection-mode")).to_have_count(0,timeout=2000)
        save_doc(p)
        expect(p.locator(".editor-status")).to_contain_text("저장했습니다")
        check_view("saved")
        with p.expect_download():
            btn(p,"한글 파일 받기").click()
        expect(p.locator(".editor-status")).to_contain_text("저장된")
        check_view("download")
        measures=p.evaluate("""performance.getEntriesByType("measure").filter(x=>/^(대화|문서) · /.test(x.name))
                                 .map(x=>[x.name,Math.round(x.duration)])""")
        print("browser timing ms (recorded provider)",measures,flush=True)
        p.set_viewport_size({"width":1440,"height":900})
        print("PASS working-copy chat and save after editor session handoff",flush=True)
        btn(p, "문서 닫기").click()
        expect(p.locator("iframe:visible")).to_have_count(0)
        watch_document_previews(p)
        p.locator(".doc-card").first.click()
        expect(p.locator(".editor-status")).to_contain_text("열었습니다")
        expect_no_document_previews(p)
        expect(glyphs.filter(has_text="금").first).to_be_attached()
        text = "".join(glyphs.all_text_contents())
        assert "토요일 두 시 책방 모임" in text and "금요일까지" in text
        print("PASS direct document opening, dirty protection, selection edit, save and reopen", flush=True)
        btn(p, "문서 닫기").click()
        expect(p.locator("iframe:visible")).to_have_count(0)
        before_library = len(visits)
        btn(p,"문서함").click()
        saved=p.locator("#library .document-tile").filter(has_text="한글 파일명 시험.hwpx")
        saved.locator(".tile-face").click()
        saved_history=p.locator(".file-drawer")
        btn(saved_history,"버전 관리").click()
        expect(saved_history.locator(".edition-list button")).to_have_count(3)
        expect(saved_history.locator(".edition-list")).to_contain_text("한글 파일명 시험 수정.hwpx")
        btn(saved_history,"변경 내용 비교").click()
        expect(saved_history.locator(".diff-before")).to_contain_text("Galpi memo")
        expect(saved_history.locator(".diff-after")).to_contain_text("Edited")
        saved_history.locator(".diff-pair select").first.select_option(index=2)
        expect(saved_history.locator(".diff-before")).to_contain_text("—")
        p.keyboard.press("Escape")
        copy=p.locator("#library .document-tile").filter(has_text="독립 사본.hwpx")
        expect(copy).to_have_count(1)
        copy.locator(".tile-face").click()
        btn(saved_history,"버전 관리").click()
        expect(saved_history.locator(".edition-list")).to_have_count(0)
        p.keyboard.press("Escape")
        print("PASS renamed working HWPX retained as version of same document",flush=True)
        library = p.locator("#library")
        assert library.evaluate("el => el.scrollWidth <= el.clientWidth")
        assert not any(path.endswith(("/account/library", "/api/memories")) for _, path in visits[before_library:])
        expect(library.locator(".file-drawer")).to_have_count(0)
        library.locator(".tile-face").first.click()
        expect(library.locator(".drawer-info")).to_be_visible()
        expect(library.locator(".account-index").first).to_contain_text("개 구간")
        expect(library.locator(".account-index").first).to_contain_text("AI 사용 허용 · 자동 검색 가능 · 직접 첨부 가능")
        expect(btn(library,"자동 참조 허용")).to_have_count(0)
        p.keyboard.press("Escape")
        search=p.get_by_label("파일명 또는 본문 검색",exact=True)
        search.fill("hwpx")
        latest = library.get_by_role("checkbox", name="최신본 기준 검색")
        latest.check()
        expect(library.locator(".file-filters").get_by_role("status")).to_contain_text("최신 버전 검색 결과")
        expect(library.locator(".document-tile").first).to_be_visible()
        latest.uncheck()
        search.fill("missing-test-528")
        btn(p, "현재 공간에서 검색어 지우기").click()
        expect(library.locator(".document-tile").first).to_be_visible()
        p.get_by_role("button",name="대화에 첨부 · ").first.click()
        expect(p.locator(".uploads")).to_contain_text(".hwpx")
        p.locator(".uploads .remove-attachment").first.click()
        expect(btn(p,"답변 참조")).to_have_count(0)
        btn(p,"새 업무공간").click()
        p.get_by_placeholder("업무공간 이름").fill("독서회")
        btn(p,"만들기").click()
        expect(btn(p,"독서회")).to_be_visible()
        row=p.locator(".thread-item[data-anchor]").filter(has_text="독서 모임").first
        faults.add("hold_sidebar")
        click_row_action(row, ".row-pin")
        expect(p.get_by_role("navigation",name="대화 목록")).to_have_attribute("aria-busy","true")
        expect(row.locator(".row-pin")).to_be_disabled()
        expect(msg).to_be_enabled()
        assert len(held_sidebar)==1
        msg.fill("목록 변경 중에도 입력 유지")
        dispatch(held_sidebar.pop())
        expect(row).to_have_attribute("data-group","pinned")
        expect(msg).to_have_value("목록 변경 중에도 입력 유지")
        msg.fill("")
        expect(row.locator(".row-pin")).to_have_attribute("aria-pressed","true")
        click_row_action(row, ".row-pin")
        expect(row).to_have_attribute("data-group","recent")
        click_row_action(row, ".row-pin")
        expect(row).to_have_attribute("data-group","pinned")
        row.hover()
        more = row.locator(".row-more")
        more.press("Enter")
        btn(p,"이름 변경").click()
        p.get_by_label("대화 이름",exact=True).press("Escape")
        expect(more).to_be_focused()
        expect(row.locator(".chat-row small")).to_have_count(0)
        click_row_action(row, ".row-more")
        chat_menu = p.locator(".context-menu")
        expect(chat_menu.locator(":scope > .last-message:last-child time")).to_be_visible()
        # Individual messages have their own copy buttons outside this menu.
        for absent_label in ("공유", "복사", "위로 이동", "아래로 이동"):
            expect(btn(chat_menu, absent_label)).to_have_count(0)
        btn(chat_menu,"업무공간으로 이동").click()
        p.locator("dialog .move-to").filter(has_text="독서회").click()
        # Saved documents and their copies also appear under the workspace.
        moved_chat = p.locator(".section-threads .thread-item[data-anchor] .chat-row")
        expect(moved_chat).to_contain_text("독서 모임")
        faults.add("hold_sidebar")
        btn(p,"독서회 접기").click()
        expect(p.get_by_role("navigation",name="대화 목록")).to_have_attribute("aria-busy","true")
        expect(msg).to_be_enabled()
        assert len(held_sidebar)==1
        dispatch(held_sidebar.pop())
        expect(p.locator(".section-threads")).to_have_count(0)
        btn(p,"독서회 펼치기").click()
        expect(moved_chat).to_be_visible()
        print("PASS library reuse, pin, section move and fold without disabling composer; disabled future actions",flush=True)
        faults.add("drop")
        before = len(sends)
        solar.replies = ["연결 복구 시험 완료"]
        msg.fill("앞의 모임 일정을 확인해 줘")
        btn(p, "전송").click()
        expect(p.locator(".error-banner")).to_contain_text("서버에 저장된 답변")
        expect(p.locator("article .markdown").last).to_contain_text("연결 복구 시험 완료")
        assert len(sends) == before + 1
        expect(msg).to_have_value("")
        faults.add("search")
        if not btn(p, "대화 검색").is_visible():
            btn(p, "대화 목록").click()
        btn(p, "대화 검색").click()
        p.locator("#chat-search").fill("독서")
        expect(p.locator("dialog")).to_contain_text("검색하지 못했습니다")
        btn(p, "다시 검색").click()
        expect(p.locator("dialog")).to_contain_text("검색 결과 1건")
        assert not faults
        print("PASS interrupted stream recovered without replay, search retry", flush=True)
        p.keyboard.press("Escape")
        btn(p,"새 대화 시작").click()
        faults.add("upload")
        offset = len(visits)
        p.locator('input[type=file][multiple]').first.set_input_files([
            {"name": f"note{i}.txt", "mimeType":"text/plain", "buffer":f"local {i}".encode()}
            for i in range(9)
        ])
        expect(p.locator(".uploads .remove-attachment")).to_have_count(8)
        btn(p,"다시 시도").click()
        expect(p.locator(".uploads .remove-attachment")).to_have_count(9)
        assert sum(m=="POST" and u.endswith("/files") for m,u in visits[offset:])==10
        for _ in range(9):
            p.locator(".uploads .remove-attachment").first.click()
        expect(p.locator(".uploads")).to_have_count(0)
        print("PASS incremental turn and nine uploads with single failure retry",flush=True)
        picture = BytesIO(package("<p><run><t>그림 설명</t><pic/></run></p>"))
        bitmap = BytesIO()
        Image.new("RGB", (40, 20)).save(bitmap, format="BMP")
        with ZipFile(picture, "a") as z:
            z.writestr("BinData/image1.BMP", bitmap.getvalue())
        incomplete = package("<p><run><t>본문</t><pic/><fieldBegin type='MEMO'/></run></p>")
        p.locator('input[type=file][multiple]').first.set_input_files([
            {"name": "그림 포함.hwpx", "mimeType":"application/octet-stream", "buffer":picture.getvalue()},
            {"name": "메모 불완전.hwpx", "mimeType":"application/octet-stream", "buffer":incomplete},
        ])
        expect(p.locator(".upload .state.visual")).to_have_text("본문 완료 · 그림 포함")
        expect(p.locator(".upload .state.partial")).to_have_text("일부만 추출됨")
        for _ in range(2):
            p.locator(".uploads .remove-attachment").first.click()
        print("PASS visual-only HWPX distinguished from incomplete review extraction",flush=True)
        combo.select_option("solar")
        original = "파도마을 강좌는 10월 개강으로 결정했어."
        solar.replies = [
            action("request_tools", "open-memory", group="memory"),
            change(original, kind="adopt"), "결정을 기록했어요.",
        ]
        msg.fill(original)
        btn(p, "전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("결정을 기록했어요.")
        # A scripted model reply alone does not prove a memory was accepted.
        memory_result = call_result(solar, "m")
        assert memory_result.get("status") == "on_completion", memory_result.get("error")
        phone = visit(True)
        expect(phone.locator(".intro-nav .wordmark")).to_be_visible()
        phone.emulate_media(reduced_motion="reduce")
        expect(phone.locator(".story-toggle")).to_be_hidden()
        expect(phone.locator(".story-track i")).to_have_css("animation-name","none")
        assert phone.locator(".intro-page").evaluate("el => el.scrollWidth <= el.clientWidth")
        phone.emulate_media(reduced_motion="no-preference")
        phone.get_by_role("link", name="로그인하고 시작", exact=True).click()
        expect(phone.locator(".account-entry .wordmark")).to_have_text("온AI BETA")
        btn(phone, "회원가입").click()
        expect(phone.get_by_label("이름", exact=True)).to_be_visible()
        assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
        btn(phone, "로그인").click()
        expect(phone.locator("#account-name")).to_have_count(0)
        phone.locator("#account-email").fill(EMAIL)
        phone.locator("#account-password").fill(password)
        btn(phone, "로그인").click()
        expect(phone.get_by_label("메시지", exact=True)).to_be_enabled()
        expect(phone.locator(".topbar .page-title")).to_have_text("온AI BETA")
        expect(phone.locator(".bottom-note")).to_have_text(WORK_NOTE)
        phone.locator('input[type=file][multiple]').first.set_input_files(
            {"name": "그림 포함.hwpx", "mimeType":"application/octet-stream", "buffer":picture.getvalue()})
        expect(phone.locator(".upload .state.visual")).to_be_visible()
        expect(phone.locator(".upload .state.visual")).to_have_text("본문 완료 · 그림 포함")
        assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
        phone.locator(".uploads .remove-attachment").click()
        btn(phone, "대화 목록").click()
        phone.locator("#chat-sidebar .thread-item[data-anchor] .chat-row").first.click()
        expect(phone.locator("article").first).to_be_visible()
        btn(phone,"대화 목록").click()
        btn(phone,"온AI BETA").click()
        expect(phone.locator(".topbar .page-title")).to_have_text("온AI BETA")
        expect(phone.locator(".welcome")).to_be_visible()
        btn(phone,"대화 목록").click()
        expect(phone.locator("#chat-sidebar .wordmark")).to_have_text("온AI BETA")
        expect(phone.locator("#chat-sidebar .identity > span:nth-child(2)")).to_have_text(name)
        phone.locator("#chat-sidebar .identity").click()
        expect(phone.locator(".context-menu .account-email")).to_have_text(EMAIL)
        expect(btn(phone,"사용 안내")).to_have_count(0)
        assert name not in str(luna.inputs) and name not in str(solar.inputs)
        print("PASS required signup name, signed-in desktop and mobile identity, no automatic model disclosure")
        expect(btn(phone,"이름 변경")).to_have_count(0)
        expect(phone.locator(".identity .avatar")).to_have_text("빛")
        expect(phone.locator("#chat-sidebar a[href='/model-assessment/']")).to_have_count(0)
        expect(phone.locator(".context-menu a[href='/about/']")).to_be_visible()
        expect(phone.locator(".context-menu a[href='/about/#product']")).to_have_count(0)
        btn(phone, "개인화").click()
        expect(phone.locator("#memories")).to_be_visible()
        expect(phone.locator("#memories").get_by_text("계정 복구",exact=True)).to_have_count(0)
        history = phone.locator(".work-history")
        history.locator("summary").click()
        expect(history).to_contain_text(original)
        btn(phone, "결정 정정").click()
        correction = "파도마을 강좌는 11월에 개강"
        phone.get_by_label("정정할 결정").fill(correction)
        phone.get_by_label("이유 (선택)").fill("강사 일정 변경")
        btn(phone, "정정 저장").click()
        expect(history).to_contain_text("직접 정정")
        expect(history).to_contain_text(correction)
        expect(history).to_contain_text("이전 결정")
        btn(p,"새 대화 시작").click()
        combo.select_option("luna")
        luna.replies = ["11월에 개강합니다."]
        msg.fill("지난번 파도마을 강좌 일정을 알려줘")
        btn(p, "전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("11월에 개강합니다.")
        assert correction in str(luna.inputs[-1]) and "강사 일정 변경" in str(luna.inputs[-1])
        print("PASS desktop decision, mobile correction, cross-model recall in new chat")
        switch = phone.get_by_role("switch", name="자동 기억 생성", exact=True)
        expect(switch).to_be_checked()
        switch.click()
        expect(switch).not_to_be_checked()
        assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
        phone.keyboard.press("Escape")
        btn(phone, "대화 목록").click()
        btn(phone, "문서함").click()
        library = phone.locator("#library")
        saved_file = library.locator(".document-tile").filter(has_text=".hwpx").first
        expect(saved_file).to_be_visible()
        assert library.evaluate("el => el.scrollWidth <= el.clientWidth")
        saved_file.locator(".tile-face").click()
        expect(saved_file.locator(".drawer-info")).to_be_visible()
        expect(phone.get_by_role("button", name="원본 다운로드 · ").first).to_be_visible()
        phone.keyboard.press("Escape")
        phone.keyboard.press("Escape")
        btn(phone, "대화 목록").click()
        btn(phone, "한글문서 편집").click()
        picker = phone.get_by_role("dialog",name="불러오기",exact=True)
        expect(picker.get_by_text("문서함에서",exact=True)).to_be_visible()
        btn(picker,"닫기").click()
        btn(phone,"온편집 열기").click()
        expect(phone.locator("iframe")).to_be_visible()
        expect(phone.frame_locator("iframe").locator("#view-status")).to_have_attribute("data-view-mode","width")
        expect(phone.get_by_role("dialog",name="한글 문서")).to_have_count(0)
        expect(phone.get_by_role("separator", name="채팅과 온편집 너비 조절")).to_be_hidden()
        expect(btn(phone, "저장")).to_be_enabled()
        btn(phone, "대화로 돌아가기").click()
        expect(phone.get_by_label("메시지",exact=True)).to_be_enabled()
        assert not issues, issues
        print("PASS mobile login and personalization")
        # Keep the signed-in profile and the same tab, but release its preloaded
        # editor while the desktop and the other member exercise their sessions.
        phone.goto("about:blank")
        check_formatted_manuscript(p, solar, mock_editor, site)
        watch_document_previews(p)
        p.locator(".doc-card").last.click()
        expect(p.locator(".editor-status")).to_contain_text("새 문서를 만들었습니다", timeout=60000)
        expect_no_document_previews(p)
        expect(p.locator(".editor-status")).to_contain_text("임시 저장됨")
        # An unclean stop or an expired connection still has a verified draft.
        # Exercise the same old iframe, then reopen the stored copy explicitly.
        p.set_viewport_size({"width":390,"height":900})
        lost = active_session()
        if bridge.distributed:
            with bridge.store.db() as db:
                db.execute("DELETE FROM editor_transient WHERE sid=?", (lost.sid,))
        else:
            bridge.sessions.pop(lost.sid)
        btn(p,"한글 파일 받기").click()
        expect(p.locator(".editor-status")).to_contain_text("편집 연결이 종료됐습니다")
        btn(p,"대화로 돌아가기").click()
        pending = p.locator(".doc-card").filter(has_text="임시본 이어서 편집").last
        expect(pending).to_be_visible()
        p.once("dialog",lambda dialog:dialog.accept())
        pending.click()
        btn(p,"임시본 복원").click()
        expect(p.locator(".editor-status .save-summary")).to_contain_text("복원한 임시본 · 저장 전")
        expect(p.locator(".editor-status")).to_contain_text("편집기의 ‘변경 없음’은 복원 이후 기준입니다.")
        save_doc(p)
        expect(p.locator(".editor-status")).to_contain_text("저장했습니다")
        btn(p,"대화로 돌아가기").click()
        p.set_viewport_size({"width":1440,"height":900})
        if btn(p,"문서 연결 해제").count():
            btn(p,"문서 연결 해제").click()
        print("PASS disconnected mobile working copy recovered from verified checkpoint and saved",flush=True)
        assert not issues, issues
        print("PASS actual writing skill receipt, noun-ending guidance and direct public report opening", flush=True)
        expect(combo.locator('option[value="inkling"]')).to_have_text("상세하게 - 잉클링2 스몰")
        expect(combo.locator('option[value="solar"]')).to_have_text("간결하게 - 솔라 4.5 미니")
        expect(combo.locator('option[value="luna"]')).to_have_text("GPT-6 루나")
        combo.focus()
        p.keyboard.press("Tab")
        assessment=p.get_by_role("link",name="모델 종합평가",exact=True)
        expect(assessment).to_have_count(0)
        combo.select_option("inkling")
        expect(combo).to_have_value("inkling")
        expect(p.locator(".bottom-note")).to_have_text(WORK_NOTE)
        inkling.replies = ["잉클링 연결 확인"]
        msg.fill("이 대화의 내용을 한 줄로 요약해줘")
        btn(p,"전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("잉클링 연결 확인")
        assert len(inkling.inputs)==1
        denied=visit(True)
        denied.get_by_role("link",name="회원가입").click()
        denied.get_by_label("이름",exact=True).fill("다른 시험자")
        denied.locator("#account-email").fill("other@example.org")
        denied.locator("#signup-code").fill(invite_code)
        btn(denied,"가입하고 비밀번호 받기").click()
        btn(denied,"보관했어요. 시작하기").click()
        expect(denied.get_by_role("combobox",name="대화 모델").locator("option[value=inkling]")).to_have_count(0)
        print("PASS account-specific Inkling selection and same-thread reply",flush=True)
        for model_id,provider in (("solar",solar),("luna",luna),("inkling",inkling)):
            p.locator("#chat-sidebar .new-chat").click()
            combo.select_option(model_id)
            names = {"solar": "간결하게 - 솔라 4.5 미니", "luna": "GPT-6 루나", "inkling": "상세하게 - 잉클링2 스몰"}
            expect(p.locator(".work-model > span")).to_have_text(names[model_id])
            p.locator('input[type=file][multiple]').first.set_input_files({
                "name":"출처 시험.txt","mimeType":"text/plain","buffer":"공개 시험 자료의 일정은 금요일입니다.".encode()})
            expect(p.locator(".uploads")).to_contain_text("출처 시험.txt")
            provider.replies=["```markdown\n일정은 금요일입니다. [S1]\n```"]
            msg.fill("첨부자료의 일정을 알려줘")
            btn(p,"전송").click()
            answer=p.locator("article").last
            citation=answer.locator('details.context-sources:has(> summary:text("참고한 자료"))')
            expect(citation).to_be_visible()
            expect(citation.locator("button").first).to_be_hidden()
            citation.locator("summary").click()
            expect(citation.locator("button").first).to_be_visible()
            citation.locator("summary").click()
            expect(citation.locator("button").first).to_be_hidden()
            expect(btn(answer,"마크다운 보기")).to_be_visible()
            expect(answer.get_by_text("작성 스킬 세부 정보")).to_have_count(0)
        print("PASS collapsed citations and Markdown label across all three models",flush=True)
        # Leave the original account offline during mobile recovery. Its editor
        # must neither consume the completion notice nor share the second editor's peak.
        p.goto("about:blank")
        btn(denied,"온편집 열기").click()
        expect(denied.locator("iframe")).to_be_visible()
        save_doc(denied,"모바일 저장 파일")
        expect(denied.locator(".editor-status")).to_contain_text("저장했습니다")
        expect(denied.locator(".editor-status .receive")).to_be_visible()
        with denied.expect_download():
            btn(denied, "한글 파일 받기").click()
        expect(denied.locator(".editor-status")).to_contain_text("v1 저장됨")
        close_profile(denied)
        print("PASS mobile pristine HWPX save and current download",flush=True)
        # Seed a turn as if its original device disconnected during generation.
        # The ASGI disconnect test exercises the job itself; this browser checks
        # the fresh-device list, live status, and automatic terminal refresh.
        cid, tid = uid("C"), uid("T")
        title="백그라운드 답변 시험"
        with site.work.state.store.db() as db:
            workspace=db.execute("select workspace from galpi_accounts where email=?",(EMAIL,)).fetchone()[0]
            owner="@account-"+workspace
            epoch=db.execute("select epoch from users where id=?",(owner,)).fetchone()[0]
            db.execute("insert into chats values(?,?,?,?,?)",(cid,owner,title,tid,now()))
            db.execute("""insert into turns(id,owner,parent,question,status,attachments,epoch,provider,created,workspace)
                       values(?,?,null,?,'running',?,?,?,?, '')""",(tid,owner,title,dump([]),epoch,solar.key+"/history=1/web=0",now()))
            runs.start(db, tid, "browser-test-worker")
            runs.watch(db, owner, cid, tid, None)
            other, completed = uid("C"), uid("T")
            db.execute("insert into chats values(?,?,?,?,?)",(other,owner,"돌아온 문서",completed,now()))
            db.execute("""insert into turns(id,owner,parent,question,answer,status,attachments,epoch,provider,created,workspace)
                       values(?,?,null,?,?,'completed',?,?,?,?, '')""",
                       (completed,owner,"문서 작성","돌아온 초안 본문",dump([]),epoch,solar.key+"/history=1/web=0",now()))
            runs.watch(db, owner, other, completed, {"mode":"compose"})
        phone.goto(SITE)
        expect(phone.get_by_label("메시지",exact=True)).to_be_enabled()
        phone.locator(".desk-alert:visible").click()
        expect(phone.locator(".notice-row").filter(has_text=title)).to_contain_text("답변 작성 중")
        phone.keyboard.press("Escape")
        btn(phone,"대화 목록").click()
        row=phone.locator(".thread-item").filter(has_text=title)
        expect(row).to_contain_text("작성 중")
        row.locator(".chat-row").click()
        expect(phone.locator("article .notice").last).to_have_text("서버에서 답변 작성 중")
        expect(btn(phone,"중지")).to_be_enabled()
        phone.get_by_label("메시지",exact=True).fill("다음 질문 초안")
        offset=len(sends)
        phone.reload()
        expect(phone.locator("article .notice").last).to_have_text("서버에서 답변 작성 중")
        expect(phone.get_by_label("메시지",exact=True)).to_have_value("다음 질문 초안")
        expect(phone.get_by_text("보내지 않은 글을 복구했습니다.")).to_be_visible()
        with site.work.state.store.db() as db:
            db.execute("update turns set answer=?,status='completed' where id=?",("서버에 저장한 최종 답변",tid))
        expect(phone.locator("article .markdown").last).to_have_text("서버에 저장한 최종 답변",timeout=15000)
        expect(phone.get_by_label("메시지",exact=True)).to_have_value("다음 질문 초안")
        expect(btn(phone,"전송")).to_be_enabled()
        task=phone.get_by_role("button",name="문서 초안 완료 · 돌아온 문서 대화로 이동")
        expect(task).to_be_enabled()
        with phone.expect_response(lambda r: r.url.endswith("/runs/"+completed+"/seen") and r.ok):
            task.click()
        expect(phone.locator("article .markdown").last).to_have_text("돌아온 초안 본문")
        with site.work.state.store.db() as db:
            assert other not in runs.pending(db, owner)
        assert len(sends)==offset
        print("PASS fresh mobile device resumes a running turn and displays stored answer without resending",flush=True)
        p.goto(SITE)
        expect(msg).to_be_enabled()
        check_recoverable_manuscript(p, solar, mock_editor, sends)
        check_press_release(p, luna, mock_editor)
        p.locator("#chat-sidebar .new-chat").click()
        combo.select_option("luna")
        first_question="기존 대화 유지 확인"
        luna.replies=["첫 답변","둘째 답변","다시 답변","수정 후 답변"]
        msg.fill(first_question)
        btn(p,"전송").click()
        expect(p.locator("article .markdown").last).to_have_text("첫 답변")
        msg.fill("이어서 확인")
        btn(p,"전송").click()
        expect(p.locator("article .markdown").last).to_have_text("둘째 답변")
        expect(p.locator("article")).to_have_count(2)
        title=p.locator(".topbar .page-title").inner_text()
        rows=p.locator("#chat-sidebar .thread-item[data-anchor]")
        expect(rows.filter(has_text=title)).to_have_count(1)
        count=rows.count()
        offset=len(visits)
        expect(btn(p,"재생성")).to_have_count(0)
        btn(p.locator("article").first,"질문 다시 쓰기").click()
        expect(msg).to_have_value(first_question)
        btn(p,"전송").click()
        expect(p.locator("article .markdown").last).to_have_text("다시 답변")
        expect(p.locator("article")).to_have_count(3)
        expect(msg).to_have_value("")
        expect(btn(p,"전송")).to_be_disabled()
        expect(p.locator("article .markdown").first).to_have_text("첫 답변")
        expect(p.locator(".topbar .page-title")).to_have_text(title)
        expect(rows).to_have_count(count)
        btn(p.locator("article").first,"질문 다시 쓰기").click()
        expect(msg).to_have_value(first_question)
        expect(rows).to_have_count(count)
        msg.fill("수정한 이전 질문")
        btn(p,"전송").click()
        expect(p.locator("article .markdown").last).to_have_text("수정 후 답변")
        expect(p.locator("article")).to_have_count(4)
        expect(rows).to_have_count(count)
        assert not any(method=="POST" and path.endswith("/branch") for method,path in visits[offset:])
        print("PASS repeat and edit earlier questions in the same chat without creating a branch",flush=True)
        offset=len(visits)
        btn(p,"온AI BETA").click()
        expect(p.locator(".topbar .page-title")).to_have_text("새 대화")
        expect(p.locator(".welcome")).to_be_visible()
        expect(rows).to_have_count(count)
        assert not any(method=="POST" and path.endswith(("/chats","/branch")) for method,path in visits[offset:])
        print("PASS wordmark returns to the start screen without creating or deleting a chat",flush=True)
        btn(p,"문서함").click()
        library=p.locator("#library")
        expect(library.get_by_role("navigation",name="파일 보기")).to_be_visible()
        sidebar=p.locator("#chat-sidebar")
        for name in ("업무공간 시험","검토 공간"):
            btn(sidebar,"새 업무공간").click()
            p.get_by_placeholder("업무공간 이름").fill(name)
            btn(p,"만들기").click()
            expect(sidebar.get_by_title(name,exact=True)).to_be_visible()
        first=sidebar.get_by_title("업무공간 시험",exact=True)
        second=sidebar.get_by_title("검토 공간",exact=True)
        transfer=p.evaluate_handle("""() => {
          const d=new DataTransfer();
          d.items.add(new File(['synthetic workspace evidence'], '업무공간시험.txt', {type:'text/plain'}));
          return d;
        }""")
        first.dispatch_event("dragover",{"dataTransfer":transfer})
        first.dispatch_event("drop",{"dataTransfer":transfer})
        file=library.locator(".document-tile").filter(has_text="업무공간시험.txt")
        expect(file).to_be_visible()
        first.click()
        expect(library.get_by_role("heading",name="업무공간 시험",exact=True)).to_be_visible()
        expect(p.locator(".uploads")).to_have_count(0)
        file.drag_to(second)
        expect(file).to_have_count(0)
        second.click()
        expect(file).to_be_visible()
        btn(library,"업무공간 옵션").click()
        btn(library,"이름 변경").click()
        library.get_by_label("업무공간 이름",exact=True).fill("새 검토 공간")
        btn(library,"저장").click()
        expect(library.get_by_role("heading",name="새 검토 공간",exact=True)).to_be_visible()
        expect(file).to_be_visible()
        check_versions(p,library,visits,"새 검토 공간")
        p.set_viewport_size({"width":390,"height":844})
        assert library.evaluate("el => el.scrollWidth <= el.clientWidth")
        file.locator(".tile-face").click()
        btn(file,"관리 · 공유").click()
        btn(file,"이동").click()
        file.get_by_label("업무공간시험.txt 업무공간 이동",exact=True).select_option("")
        expect(file).to_have_count(0)
        p.set_viewport_size({"width":1440,"height":900})
        btn(sidebar,"문서함").click()
        btn(library,"미분류").click()
        expect(file).to_be_visible()
        start=len(visits)
        library.get_by_label("업무공간 파일 첨부",exact=True).set_input_files([
            {"name":f"문서{i} 자료.txt","mimeType":"text/plain","buffer":f"metadata {i}".encode()} for i in range(44)])
        expect(library.locator(".workspace-feedback")).to_contain_text("44개 등록",timeout=30000)
        assert not any(m=="GET" and u.endswith(("/files","/memories","/me","/versions")) for m,u in visits[start:])
        btn(library,"모든 파일").click()
        library.get_by_label("소속 공간 필터").select_option(label="새 검토 공간")
        expect(library.locator(".document-tile")).to_have_count(2)
        start=len(visits)
        btn(library,"미분류").click()
        expect(library.locator(".document-tile")).to_have_count(40)
        assert sum(u.endswith("/library/page") for _,u in visits[start:])==1
        btn(library,"다음 문서 보기").scroll_into_view_if_needed()
        expect(file).to_be_visible()
        assert sum(u.endswith("/library/page") for _,u in visits[start:])>=2
        print("PASS 44 uploads without account reload, 40 document cursor, history and compare on demand",flush=True)
        first.click()
        p.once("dialog",lambda dialog:dialog.accept())
        btn(library,"업무공간 옵션").click()
        btn(library,"삭제").click()
        expect(library.get_by_role("heading",name="업무공간 시험",exact=True)).to_have_count(0)
        expect(first).to_have_count(0)
        p.keyboard.press("Escape")
        expect(library).to_have_count(0)
        print("PASS workspace management, desktop file drop and move, mobile file move and empty deletion",flush=True)
        # Seed a long but synthetic transcript without model calls. On reopening,
        # only the most recent page should cross the network and be rendered.
        long_id=uid("C")
        long_title="긴 대화 페이지 검증"
        long_turns=[uid("T") for _ in range(29)]
        with site.work.state.store.db() as db:
            workspace=db.execute("select workspace from galpi_accounts where email=?",(EMAIL,)).fetchone()[0]
            owner="@account-"+workspace
            epoch=db.execute("select epoch from users where id=?",(owner,)).fetchone()[0]
            for i,tid in enumerate(long_turns):
                db.execute("""insert into turns(id,owner,parent,question,answer,status,attachments,epoch,provider,created)
                  values(?,?,?,?,?,'completed',?,?,?,?)""",(tid,owner,long_turns[i-1] if i else None,
                  "페이지 질문 "+str(i),("문단 확인용 내용입니다.\n\n"*18)+str(i),dump([]),epoch,luna.key+"/history=1/web=0",now()+i))
            db.execute("insert into chats values(?,?,?,?,?)",(long_id,owner,long_title,long_turns[-1],now()+30))
        p.set_viewport_size({"width":1440,"height":900})
        p.reload()
        expect(p.get_by_label("메시지",exact=True)).to_be_enabled()
        row=p.locator(".thread-item[data-anchor]").filter(has_text=long_title)
        row.locator(".chat-row").click()
        expect(p.locator("article")).to_have_count(12)
        expect(p.locator("article .question").first).to_have_text("페이지 질문 17")
        pane=p.locator(".transcript")
        pane.hover()
        p.mouse.wheel(0,-100000)
        expect(p.locator("article")).to_have_count(24)
        expect(p.locator("article .question").first).to_have_text("페이지 질문 5")
        assert pane.evaluate("el=>el.scrollTop>0")
        p.mouse.wheel(0,-100000)
        expect(p.locator("article")).to_have_count(29)
        expect(p.locator("article .question").first).to_have_text("페이지 질문 0")
        click_row_action(row, ".row-more")
        p.once("dialog",lambda dialog:dialog.accept())
        btn(p,"대화 삭제").click()
        expect(row).to_have_count(0)
        p.locator("#chat-sidebar .identity").click()
        btn(p,"휴지통").click()
        trash=p.get_by_role("dialog",name="휴지통")
        recover=trash.locator(".trash-row").filter(has_text=long_title)
        expect(recover).to_be_visible()
        btn(recover,"복구").click()
        expect(recover).to_have_count(0)
        p.keyboard.press("Escape")
        expect(row).to_be_visible()
        phone.reload()
        expect(phone.get_by_label("메시지",exact=True)).to_be_enabled()
        btn(phone,"대화 목록").click()
        phone.locator(".thread-item[data-anchor]").filter(has_text=long_title).locator(".chat-row").click()
        expect(phone.locator("article")).to_have_count(12)
        expect(phone.locator("article .question").last).to_have_text("페이지 질문 28")
        # Let the asynchronous linked-document metadata requests finish before
        # disposing the mocked browser route handlers.
        phone.wait_for_timeout(500)
        close_profile(phone)
        print("PASS recent transcript page, scroll-back anchoring, trash restoration and mobile reopening",flush=True)
        with site.work.state.store.db() as db:
            db.executemany("insert into chats values(?,?,?,?,?)",
                           [(uid("C"),owner,f"목록 시험 {i}",None,now()-10000-i) for i in range(65)])
        p.reload()
        nav=p.get_by_role("navigation",name="대화 목록")
        recent=nav.locator('.thread-item[data-anchor][data-group="recent"]')
        expect(recent).to_have_count(30)
        nav.hover()
        p.mouse.wheel(0,10000)
        expect(recent).to_have_count(60)
        p.mouse.wheel(0,10000)
        expect(recent.filter(has_text="목록 시험 64")).to_have_count(1)
        assert len(set(recent.evaluate_all("rows=>rows.map(r=>r.dataset.anchor)")))==recent.count()
        print("PASS sidebar scroll batches and unique chat ids",flush=True)
        if os.getenv("CHECK_LIBRARY_TABS"):
            btn(p,"문서함").click()
            expect(p.locator("#library .document-tile").first).to_be_visible()
            another = p.context.new_page()
            another.goto(SITE)
            btn(another,"문서함").click()
            another.locator("#library").get_by_label("업무공간 파일 첨부",exact=True).set_input_files(
                {"name":"다른창에서등록.txt","mimeType":"text/plain","buffer":b"shared test"})
            expect(another.locator(".document-tile").filter(has_text="다른창에서등록.txt")).to_be_visible()
            p.bring_to_front()
            expect(p.locator(".document-tile").filter(has_text="다른창에서등록.txt")).to_be_visible(timeout=5000)
            print("PASS open personal library refreshed on tab focus",flush=True)
            another.close()
            p.keyboard.press("Escape")
        mobile_preload()
        check_editor_http(p.context)
        close_profile(p)


if __name__ == "__main__":
    expect.set_options(timeout=20000)
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        run(Path(tmp) / "home", pw.chromium.launch(executable_path=os.getenv("CHROME_BIN") or None))
