"""Local HTTPS origins intercepted by Playwright. No listener or live provider."""

import os
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import ZipFile

for key in tuple(os.environ):
    if key.startswith(("CHATNEXT_", "GALPI_", "ASTRA_", "OPENAI_", "UPSTAGE_")):
        del os.environ[key]
from fastapi.testclient import TestClient
from PIL import Image
from playwright.sync_api import sync_playwright, expect
from galpi.standalone import initialize
from galpi.website import create_site
from galpi.models import LUNA, SOLAR, Model
from galpi.backend.store import uid, now, dump
from tests.core.test_app import Recorder
from tests.galpi.test_application import action
from tests.galpi.test_personal import change
from tests.galpi.test_projection import package

SITE = "https://galpi.test"
EDITOR = "https://edit.galpi.test"
EMAIL = "member@example.org"
DOC = "# 독서 모임\n\n토요일 오후 두 시에 책방에서 만납니다.\n\n참여 신청은 금요일까지 받습니다."
WORK_NOTE = "행정망에 맞춰 안전하게 설계했습니다. 업무자료를 첨부하세요."


def btn(p, name):
    return p.get_by_role("button", name=name, exact=True)


def run(root, browser):
    os.environ.update(
        GALPI_HOME=str(root),
        GALPI_PREVIEW_DIR=str(Path.cwd()),
        CHATNEXT_PREVIEW_EXAMPLES=str(root / "empty.json"),
        CHATNEXT_PREVIEW_ARCHIVE=str(root / "empty.json"),
        CHATNEXT_ARCHIVE_ACCESS_FILE=str(root / "access.json"),
        CHATNEXT_DATA=str(root / "preview"),
        GALPI_WORK_DATA=str(root / "work"),
        CHATNEXT_EMBEDDING="lexical",
        GALPI_ONEDIT_HOST_ORIGIN=SITE,
        GALPI_ONEDIT_EDITOR_ORIGIN=EDITOR,
    )
    invite_code = initialize()["invite"]
    luna, solar = Recorder(), Recorder()
    luna.key, solar.key = LUNA.destination, SOLAR.destination + "fixture"
    inkling = Recorder()
    inkling.key = "fixture/inkling-account"
    private_inkling = Model("inkling","Inkling 2 Small","OpenRouter",inkling.key,accounts=frozenset({EMAIL}))
    site = create_site(bindings=[(LUNA, luna), (SOLAR, solar), (private_inkling, inkling)])
    issues = []
    faults = set()
    sends = []
    increments = []
    visits = []
    with TestClient(site, base_url=SITE) as client:

        def dispatch(route):
            req = route.request
            u = urlsplit(req.url)
            visits.append((req.method,u.path))
            if u.scheme + "://" + u.netloc not in (SITE, EDITOR):
                issues.append("unexpected origin")
                return route.abort()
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
            res = client.request(
                req.method,
                req.url,
                headers=headers,
                content=req.post_data_buffer,
                follow_redirects=False,
            )
            response = {
                k: v
                for k, v in res.headers.items()
                if k not in ("transfer-encoding", "content-length", "content-encoding")
            }
            if "set-cookie" in response:
                response["set-cookie"] = "\n".join(res.headers.get_list("set-cookie"))
            body = res.content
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
                has_touch=mobile,
                service_workers="block",
            )
            ctx.route("**/*", dispatch)
            page = ctx.new_page()
            page.on("pageerror", lambda error: issues.append(error.name))
            page.goto(SITE)
            return page

        p = visit()
        name = "별빛 시험자"
        expect(p).to_have_title("모두의 행정AI")
        expect(p.locator(".account-entry .wordmark")).to_have_text("모두의 행정AI")
        expect(p.locator("#account-name")).to_have_count(0)
        btn(p, "회원가입").click()
        p.locator("#account-email").fill(EMAIL)
        p.locator("#signup-code").fill(invite_code)
        btn(p, "가입하고 비밀번호 받기").click()
        expect(p.locator("#account-name:invalid")).to_have_count(1)
        p.get_by_label("이름", exact=True).fill(name)
        btn(p, "가입하고 비밀번호 받기").click()
        password = p.locator("#issued-password").input_value()
        btn(p, "보관했어요. 시작하기").click()
        expect(p.locator("#chat-sidebar .identity")).to_have_text(name)
        expect(p.locator("#chat-sidebar .wordmark")).to_have_text("모두의 행정AI")
        expect(p.locator(".topbar .page-title")).to_have_text("새 대화")
        expect(p.locator(".bottom-note")).to_have_text(WORK_NOTE)
        greeting = p.locator(".welcome h1")
        expect(greeting).not_to_have_text("무엇을 도와드릴까요?")
        first_greeting = greeting.inner_text()
        btn(p, "새 대화").click()
        expect(greeting).not_to_have_text(first_greeting)
        current_greeting = greeting.inner_text()
        p.get_by_label("메시지", exact=True).fill("보고서 작성")
        expect(greeting).to_have_text(current_greeting)
        p.get_by_label("메시지", exact=True).fill("")
        btn(p,"내 파일").click()
        expect(p.locator(".files-empty")).to_be_visible()
        expect(p.locator(".workspace-field")).to_be_hidden()
        p.keyboard.press("Escape")
        expect(p.frame_locator("iframe").locator("#pages")).to_be_attached(timeout=60000)
        expect(p.locator("iframe")).to_be_hidden()
        assert not any(m=="POST" and url.endswith("/chats") for m,url in visits)
        btn(p,"첨부").click()
        btn(p,"한글 문서 열기").click()
        expect(p.locator("iframe")).to_be_visible()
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
        btn(p,"온편집 숨기기").click()
        expect(divider).to_have_count(0)
        expect(p.locator("#chat-sidebar")).to_be_visible()
        btn(p,"온편집 열기").click()
        expect(divider).to_be_visible()
        assert abs(chat.bounding_box()["width"] - adjusted) < 1
        divider.dblclick()
        assert abs(chat.bounding_box()["width"] - before) < 1
        print("PASS resize chat and editor while keeping sidebar width, keyboard limits and saved split", flush=True)
        btn(p,"저장").click()
        expect(p.locator(".editor-status")).to_contain_text("저장했습니다")
        blank=p.frame_locator("iframe").locator("#pages svg").first
        blank.click(position={"x":140,"y":130},force=True)
        p.keyboard.type("Galpi memo")
        expect(blank.locator("text").filter(has_text="G").first).to_be_visible()
        assert "Galpi" in "".join(blank.locator("text").all_text_contents())
        expect(p.locator(".editor-status")).to_contain_text("임시 저장됨")
        combo = p.get_by_role("combobox", name="대화 모델")
        combo.select_option("luna")
        expect(p.locator(".bottom-note")).to_have_text(WORK_NOTE)
        luna.replies = [DOC]
        msg = p.get_by_label("메시지", exact=True)
        msg.fill("독서 모임 한글 문서 만들어줘")
        btn(p, "전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("토요일")
        expect(p.locator("article .author").last).to_have_text("모행AI")
        btn(p, "한글 문서로 열기").click()
        expect(p.locator(".editor-status")).to_contain_text("먼저 작업 중인 문서를 저장하세요")
        expect(blank.locator("text").filter(has_text="G").first).to_be_visible()
        expect(p.locator(".doc-review")).to_have_count(0)
        btn(p,"저장").click()
        expect(p.locator(".editor-status")).to_contain_text("저장했습니다")
        btn(p,"문서 작업").click()
        btn(p,"문서 닫기").click()
        print("PASS private preload, no idle chat, reuse, blank editor and persistent sidebar",flush=True)
        btn(p, "한글 문서로 열기").click()
        expect(p.locator(".editor-status")).to_contain_text("새 문서를 만들었습니다", timeout=60000)
        expect(p.locator(".doc-review")).to_have_count(0)
        expect(p.locator("article .applied-writing")).to_have_count(0)
        expect(p.locator(".editor-status")).to_contain_text("임시 저장됨")
        bridge = site.work.state.onedit
        active = next(s for s in bridge.sessions.values() if s.active and s.active.get("turn"))
        active_id = active.sid
        bridge.suspend()
        bridge.sessions.clear()
        bridge.resume(site.models)
        assert active_id in bridge.sessions and bridge.sessions[active_id] is not active
        btn(p,"작업본과 대화").click()
        expect(p.locator(".doc-selection strong")).to_contain_text("작업본 연결")
        btn(p,"문서 연결 해제").click()
        frame = p.frame_locator("iframe")
        glyphs = frame.locator("#pages svg text")
        sentence = glyphs.filter(has_text="토").first
        expect(sentence).to_be_visible()
        sentence.evaluate("el => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))")
        sentence.click(force=True)
        p.keyboard.press("Home")
        p.keyboard.press("Shift+End")
        btn(p, "선택한 글로 대화").click()
        expect(p.locator(".doc-selection p")).to_contain_text("토요일")
        combo.select_option("solar")
        expect(p.locator(".bottom-note")).to_have_text(WORK_NOTE)
        assert not solar.inputs
        solar.replies = ["토요일 두 시 책방 모임"]
        msg.fill("이 문장만 줄여줘")
        btn(p, "전송").click()
        expect(p.locator(".edit-compare.after p")).to_have_text(
            "토요일 두 시 책방 모임"
        )
        assert len(increments)==1 and len(increments[0]["turns"])==1
        assert increments[0]["turns"][0]["parent"]==increments[0]["after"]
        expect(p.locator("article")).to_have_count(2)
        btn(p, "선택 부분에 적용").click()
        expect(p.locator(".editor-status")).to_contain_text("수정했습니다")
        btn(p, "저장").click()
        expect(p.locator(".editor-status")).to_contain_text("저장했습니다")
        print("PASS working-copy chat and save after editor session handoff",flush=True)
        btn(p, "문서 작업").click()
        btn(p, "문서 닫기").click()
        expect(p.locator("iframe:visible")).to_have_count(0)
        p.locator(".doc-card").first.click()
        btn(p, "승인하고 열기").click()
        expect(p.locator(".editor-status")).to_contain_text("열었습니다")
        expect(glyphs.filter(has_text="금").first).to_be_attached()
        text = "".join(glyphs.all_text_contents())
        assert "토요일 두 시 책방 모임" in text and "금요일까지" in text
        print("PASS direct document opening, dirty protection, selection edit, save and reopen", flush=True)
        btn(p, "문서 작업").click()
        btn(p, "문서 닫기").click()
        expect(p.locator("iframe:visible")).to_have_count(0)
        before_library = len(visits)
        btn(p,"내 파일").click()
        expect(p.locator("#library .data-row").first).to_contain_text(".hwpx")
        library = p.locator("#library")
        assert library.evaluate("el => el.scrollWidth <= el.clientWidth")
        assert not any(path.endswith(("/account/library", "/api/memories")) for _, path in visits[before_library:])
        expect(library.locator(".file-inspector")).to_have_count(0)
        details = library.locator(".file-entry summary.icon-btn").first
        details.click()
        expect(library.locator(".file-inspector").first).to_be_visible()
        expect(library.locator(".account-index").first).to_contain_text("개 구간")
        details.click()
        latest = library.get_by_role("checkbox", name="최신 판본만")
        latest.check()
        expect(library.get_by_role("status")).to_contain_text("최신 파일")
        expect(library.locator(".file-line").first).to_be_visible()
        latest.uncheck()
        library.get_by_role("searchbox").fill("missing-test-528")
        btn(p, "전체 파일 보기").click()
        expect(library.locator(".file-line").first).to_be_visible()
        btn(p,"대화에 첨부").first.click()
        expect(p.locator(".uploads")).to_contain_text(".hwpx")
        btn(p,"제외").first.click()
        expect(btn(p,"답변 참조")).to_have_count(0)
        btn(p,"새 섹션").click()
        p.get_by_placeholder("섹션 이름").fill("독서회")
        btn(p,"만들기").click()
        expect(btn(p,"독서회")).to_be_visible()
        row=p.locator(".thread-item[data-anchor]").filter(has_text="독서 모임").first
        row.locator(".row-pin").click()
        expect(row).to_have_attribute("data-group","pinned")
        expect(row.locator(".row-pin")).to_have_attribute("aria-pressed","true")
        row.locator(".row-pin").click()
        expect(row).to_have_attribute("data-group","recent")
        row.locator(".row-pin").click()
        expect(row).to_have_attribute("data-group","pinned")
        row.hover()
        row.locator(".row-more").click()
        btn(p,"섹션으로 이동").click()
        p.locator("dialog .move-to").filter(has_text="독서회").click()
        expect(p.locator(".section-threads .chat-row")).to_contain_text("독서 모임")
        btn(p,"독서회").click()
        expect(p.locator(".section-threads")).to_have_count(0)
        btn(p,"독서회").click()
        expect(p.locator(".section-threads .chat-row")).to_be_visible()
        print("PASS library reuse, pin, section move and fold",flush=True)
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
        btn(p, "새 대화").click()
        faults.add("upload")
        offset = len(visits)
        p.locator('input[type=file][multiple]').first.set_input_files([
            {"name": f"note{i}.txt", "mimeType":"text/plain", "buffer":f"local {i}".encode()}
            for i in range(9)
        ])
        expect(btn(p,"제외")).to_have_count(8)
        btn(p,"다시 시도").click()
        expect(btn(p,"제외")).to_have_count(9)
        assert sum(m=="POST" and u.endswith("/files") for m,u in visits[offset:])==10
        for _ in range(9):
            btn(p,"제외").first.click()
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
            btn(p,"제외").first.click()
        print("PASS visual-only HWPX distinguished from incomplete review extraction",flush=True)
        combo.select_option("solar")
        original = "파도마을 강좌는 10월 개강으로 결정했어."
        solar.replies = [change(original, kind="adopt"), "결정을 기록했어요."]
        msg.fill(original)
        btn(p, "전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("결정을 기록했어요.")
        phone = visit(True)
        expect(phone.locator(".account-entry .wordmark")).to_have_text("모두의 행정AI")
        btn(phone, "회원가입").click()
        expect(phone.get_by_label("이름", exact=True)).to_be_visible()
        assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
        btn(phone, "로그인").click()
        expect(phone.locator("#account-name")).to_have_count(0)
        phone.locator("#account-email").fill(EMAIL)
        phone.locator("#account-password").fill(password)
        btn(phone, "로그인").click()
        expect(phone.get_by_label("메시지", exact=True)).to_be_enabled()
        expect(phone.locator(".topbar .page-title")).to_have_text("모바일 행정AI")
        expect(phone.locator(".bottom-note")).to_have_text(WORK_NOTE)
        phone.locator('input[type=file][multiple]').first.set_input_files(
            {"name": "그림 포함.hwpx", "mimeType":"application/octet-stream", "buffer":picture.getvalue()})
        expect(phone.locator(".upload .state.visual")).to_be_visible()
        expect(phone.locator(".upload .state.visual")).to_have_text("본문 완료 · 그림 포함")
        assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
        btn(phone,"제외").click()
        btn(phone, "대화 목록").click()
        expect(phone.locator("#chat-sidebar .wordmark")).to_have_text("모두의 행정AI")
        expect(phone.locator("#chat-sidebar .identity")).to_have_text(name)
        phone.locator("#chat-sidebar .identity").click()
        expect(phone.locator(".context-menu .account-email")).to_have_text(EMAIL)
        expect(btn(phone,"사용 안내")).to_have_count(0)
        assert name not in str(luna.inputs) and name not in str(solar.inputs)
        print("PASS required signup name, signed-in desktop and mobile identity, no automatic model disclosure")
        btn(phone, "개인화").click()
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
        btn(p, "새 대화").click()
        combo.select_option("luna")
        luna.replies = ["11월에 개강합니다."]
        msg.fill("지난번 파도마을 강좌 일정을 알려줘")
        btn(p, "전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("11월에 개강합니다.")
        assert correction in str(luna.inputs[-1]) and "강사 일정 변경" in str(luna.inputs[-1])
        print("PASS desktop decision, mobile correction, cross-model recall in new chat")
        switch = phone.get_by_role("switch", name="자동 기억", exact=True)
        expect(switch).to_be_checked()
        switch.click()
        expect(switch).not_to_be_checked()
        assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
        phone.keyboard.press("Escape")
        btn(phone, "대화 목록").click()
        btn(phone, "내 파일").click()
        library = phone.locator("#library")
        saved_file = library.locator(".file-entry").filter(has_text=".hwpx").first
        expect(saved_file).to_be_visible()
        assert library.evaluate("el => el.scrollWidth <= el.clientWidth")
        details = saved_file.locator("summary.icon-btn")
        details.click()
        expect(saved_file.locator(".file-inspector")).to_be_visible()
        expect(btn(phone, "원본 다운로드").first).to_be_visible()
        details.click()
        phone.keyboard.press("Escape")
        btn(phone, "첨부").click()
        btn(phone, "한글 문서 열기").click()
        expect(phone.locator("iframe")).to_be_visible()
        expect(phone.get_by_role("dialog",name="한글 문서")).to_have_count(0)
        expect(phone.get_by_role("separator", name="채팅과 온편집 너비 조절")).to_be_hidden()
        expect(btn(phone, "저장")).to_be_enabled()
        btn(phone, "대화로 돌아가기").click()
        expect(phone.get_by_label("메시지",exact=True)).to_be_enabled()
        assert not issues, issues
        print("PASS mobile login and personalization")
        btn(p, "새 대화").click()
        combo.select_option("solar")
        report = "## 독서 모임 운영 계획\n\n### 추진 방향\n\n○ **(운영)** 12월 시범 적용\n\n### 추진일정\n\n| 시기 | 주요 내용 |\n| --- | --- |\n| 12월 | 모임 접수 |"
        solar.replies = [
            action("writing_method", "fixture-method", method="policy-report", scope="document"),
            "독서 모임을 12월부터 시범 운영하고 신청을 받습니다.",
            report,
        ]
        msg.fill("독서 모임 기획보고서를 작성해 줘.")
        btn(p, "전송").click()
        expect(p.locator("article .applied-writing").last).to_have_text("사용한 스킬 · 기획보고서")
        expect(p.locator("article .author").last).to_have_text("모행AI")
        assert "‘함’·‘됨’을 반복해서 붙이지 않는다" in str(solar.inputs[-1])
        p.locator(".doc-card").last.click()
        expect(p.locator(".editor-status")).to_contain_text("새 문서를 만들었습니다", timeout=60000)
        expect(p.locator(".doc-review")).to_have_count(0)
        expect(p.locator(".editor-status")).to_contain_text("임시 저장됨")
        # An unclean stop or an expired connection still has a verified draft.
        # Exercise the same old iframe, then reopen the stored copy explicitly.
        p.set_viewport_size({"width":390,"height":900})
        lost = next(s for s in bridge.sessions.values() if s.active and s.active.get("turn"))
        bridge.sessions.pop(lost.sid)
        btn(p,"작업본과 대화").click()
        expect(p.locator(".editor-status")).to_contain_text("편집 연결이 종료됐습니다")
        btn(p,"대화로 돌아가기").click()
        pending = p.locator(".doc-card").filter(has_text="임시본 이어서 편집").last
        expect(pending).to_be_visible()
        p.once("dialog",lambda dialog:dialog.accept())
        pending.click()
        btn(p,"승인하고 복원").click()
        expect(p.locator(".editor-status")).to_contain_text("저장하면 내 파일에 새 판본이 생깁니다")
        btn(p,"저장").click()
        expect(p.locator(".editor-status")).to_contain_text("저장했습니다")
        btn(p,"대화로 돌아가기").click()
        p.set_viewport_size({"width":1440,"height":900})
        if btn(p,"문서 연결 해제").count():
            btn(p,"문서 연결 해제").click()
        print("PASS disconnected mobile working copy recovered from verified checkpoint and saved",flush=True)
        assert not issues, issues
        print("PASS actual writing skill receipt, noun-ending guidance and direct public report opening", flush=True)
        combo.select_option("inkling")
        expect(combo).to_have_value("inkling")
        expect(p.locator(".bottom-note")).to_have_text(WORK_NOTE)
        inkling.replies = ["잉클링 연결 확인"]
        msg.fill("이 대화의 내용을 한 줄로 요약해줘")
        btn(p,"전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("잉클링 연결 확인")
        assert len(inkling.inputs)==1
        denied=visit(True)
        btn(denied,"회원가입").click()
        denied.get_by_label("이름",exact=True).fill("다른 시험자")
        denied.locator("#account-email").fill("other@example.org")
        denied.locator("#signup-code").fill(invite_code)
        btn(denied,"가입하고 비밀번호 받기").click()
        btn(denied,"보관했어요. 시작하기").click()
        expect(denied.get_by_role("combobox",name="대화 모델").locator("option[value=inkling]")).to_have_count(0)
        print("PASS account-specific Inkling selection and same-thread reply",flush=True)
        btn(denied,"온편집 열기").click()
        expect(denied.locator("iframe")).to_be_visible()
        btn(denied,"저장").click()
        expect(denied.locator(".editor-status")).to_contain_text("저장했습니다")
        print("PASS mobile pristine HWPX save",flush=True)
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
        phone.reload()
        expect(phone.get_by_label("메시지",exact=True)).to_be_enabled()
        btn(phone,"대화 목록").click()
        row=phone.locator(".thread-item").filter(has_text=title)
        expect(row).to_contain_text("작성 중")
        row.locator(".chat-row").click()
        expect(phone.locator("article .notice").last).to_have_text("서버에서 답변 작성 중")
        expect(btn(phone,"중지")).to_be_enabled()
        phone.get_by_label("메시지",exact=True).fill("다음 질문 초안")
        offset=len(sends)
        with site.work.state.store.db() as db:
            db.execute("update turns set answer=?,status='completed' where id=?",("서버에 저장한 최종 답변",tid))
        expect(phone.locator("article .markdown").last).to_have_text("서버에 저장한 최종 답변",timeout=15000)
        expect(phone.get_by_label("메시지",exact=True)).to_have_value("다음 질문 초안")
        expect(btn(phone,"전송")).to_be_enabled()
        assert len(sends)==offset
        print("PASS fresh mobile device resumes a running turn and displays stored answer without resending",flush=True)


if __name__ == "__main__":
    expect.set_options(timeout=20000)
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        run(Path(tmp) / "home", pw.chromium.launch())
