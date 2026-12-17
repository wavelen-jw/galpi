"""Local HTTPS origins intercepted by Playwright. No listener or live provider."""

import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

for key in tuple(os.environ):
    if key.startswith(("CHATNEXT_", "GALPI_", "ASTRA_", "OPENAI_", "UPSTAGE_")):
        del os.environ[key]
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright, expect
from galpi.standalone import initialize
from galpi.website import create_site
from galpi.models import LUNA, SOLAR
from astra_agent.tests.test_app import Recorder
from galpi.tests.test_personal import change

SITE = "https://galpi.test"
EDITOR = "https://edit.galpi.test"
EMAIL = "member@example.org"
DOC = "# 독서 모임\n\n토요일 오후 두 시에 책방에서 만납니다.\n\n참여 신청은 금요일까지 받습니다."


def btn(p, name):
    return p.get_by_role("button", name=name, exact=True)


def run(root, browser):
    code = secrets.token_urlsafe(16)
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
    initialize(code)
    luna, solar = Recorder(), Recorder()
    luna.key, solar.key = LUNA.destination, SOLAR.destination + "fixture"
    site = create_site(bindings=[(LUNA, luna), (SOLAR, solar)])
    issues = []
    faults = set()
    sends = []
    with TestClient(site, base_url=SITE) as client:

        def dispatch(route):
            req = route.request
            u = urlsplit(req.url)
            if u.scheme + "://" + u.netloc not in (SITE, EDITOR):
                issues.append("unexpected origin")
                return route.abort()
            if u.path.endswith("/chats") and u.query and "search" in faults:
                faults.remove("search")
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
        expect(p.locator("#account-name")).to_have_count(0)
        btn(p, "회원가입").click()
        p.locator("#account-email").fill(EMAIL)
        p.locator("#signup-code").fill(code)
        btn(p, "가입하고 비밀번호 받기").click()
        expect(p.locator("#account-name:invalid")).to_have_count(1)
        p.get_by_label("이름", exact=True).fill(name)
        btn(p, "가입하고 비밀번호 받기").click()
        password = p.locator("#issued-password").input_value()
        btn(p, "보관했어요. 시작하기").click()
        expect(p.locator("#chat-sidebar .identity")).to_have_text(name)
        combo = p.get_by_role("combobox", name="대화 모델")
        combo.select_option("luna")
        luna.replies = [DOC]
        msg = p.get_by_label("메시지", exact=True)
        msg.fill("독서 모임 한글 문서 만들어줘")
        btn(p, "전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("토요일")
        btn(p, "한글 문서로 열기").click()
        expect(p.locator(".draft-paper")).to_contain_text("금요일", timeout=60000)
        btn(p, "승인하고 새 문서 열기").click()
        expect(p.locator(".editor-status")).to_contain_text("새 문서를 만들었습니다")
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
        assert not solar.inputs
        solar.replies = ["토요일 두 시 책방 모임"]
        msg.fill("이 문장만 줄여줘")
        btn(p, "전송").click()
        expect(p.locator(".edit-compare.after p")).to_have_text(
            "토요일 두 시 책방 모임"
        )
        btn(p, "선택 부분에 적용").click()
        expect(p.locator(".editor-status")).to_contain_text("수정했습니다")
        btn(p, "저장").click()
        expect(p.locator(".editor-status")).to_contain_text("저장했습니다")
        btn(p, "문서 작업").click()
        btn(p, "문서 닫기").click()
        expect(p.locator("iframe")).to_have_count(0)
        p.locator(".doc-card").first.click()
        btn(p, "승인하고 열기").click()
        expect(p.locator(".editor-status")).to_contain_text("열었습니다")
        expect(glyphs.filter(has_text="금").first).to_be_attached()
        text = "".join(glyphs.all_text_contents())
        assert "토요일 두 시 책방 모임" in text and "금요일까지" in text
        print("PASS signup, switch, editor preview, apply, save and reopen", flush=True)
        btn(p, "문서 작업").click()
        btn(p, "문서 닫기").click()
        expect(p.locator("iframe")).to_have_count(0)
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
        combo.select_option("solar")
        original = "파도마을 강좌는 10월 개강으로 결정했어."
        solar.replies = [change(original, kind="adopt"), "결정을 기록했어요."]
        msg.fill(original)
        btn(p, "전송").click()
        expect(p.locator("article .markdown").last).to_contain_text("결정을 기록했어요.")
        phone = visit(True)
        btn(phone, "회원가입").click()
        expect(phone.get_by_label("이름", exact=True)).to_be_visible()
        assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
        btn(phone, "로그인").click()
        expect(phone.locator("#account-name")).to_have_count(0)
        phone.locator("#account-email").fill(EMAIL)
        phone.locator("#account-password").fill(password)
        btn(phone, "로그인").click()
        expect(phone.get_by_label("메시지", exact=True)).to_be_enabled()
        btn(phone, "대화 목록").click()
        expect(phone.locator("#chat-sidebar .identity")).to_have_text(name)
        phone.locator("#chat-sidebar .identity").click()
        expect(phone.locator(".context-menu .account-email")).to_have_text(EMAIL)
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
        assert not issues, issues
        print("PASS mobile login and personalization")


if __name__ == "__main__":
    expect.set_options(timeout=20000)
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        run(Path(tmp) / "home", pw.chromium.launch())
