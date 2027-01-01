"""Opt-in Chromium check using the local Vite build and only intercepted requests."""
from html import escape
import os
from pathlib import Path
import shutil
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest

from tests.galpi.test_clovanote_connector import browsers, notes_lab, settings, site
from tests.galpi.test_website import HOST

ROOT = Path(__file__).resolve().parents[2]


def button(node, text):
    return node.get_by_role("button", name=text, exact=True)


@pytest.mark.skipif(not os.getenv("CLOVA_BROWSER"), reason="requires a local Chromium and built dist")
def test_clovanote_user_journey(notes_lab, tmp_path):
    from playwright.sync_api import sync_playwright, expect

    from tests.galpi.test_tool_market import market, publish

    member, portal, model = notes_lab
    client = member()
    # The synthetic institution must list its source before it appears in the market.
    source, = [card for card in market(client, ops=True)["items"]
               if card["kind"] == "connector" and card["name"] == "클로바노트"]
    publish(client, source, ops=True, scope="all", example="내 회의 녹취록을 조회합니다.")
    assert not portal.calls
    # Only the synthetic test host receives these requests, including the OAuth callback.
    shutil.copyfile(ROOT / "dist/index.html", tmp_path / "dist/index.html")
    shutil.copytree(ROOT / "dist/assets", tmp_path / "dist/assets")
    evidence = Path(os.environ["CLOVA_EVIDENCE"]) if os.getenv("CLOVA_EVIDENCE") else tmp_path
    sent, rejected, issues, events = [], [], [], []

    def serve(route):
        r = route.request
        u = urlsplit(r.url)
        if r.url.startswith(portal.issuer + "/oauth2/v2.0/authorize?"):
            args = dict(parse_qsl(u.query))
            assert args["scope"] == "openid ainote.read" and args["response_type"] == "code"
            assert args["redirect_uri"] == HOST + "/work/account/oidc"
            location = args["redirect_uri"] + "?" + urlencode(portal.issue(args))
            # Render a mock consent screen. No network redirects leave the route handler.
            route.fulfill(content_type="text/html; charset=utf-8",
                          body=f'<a href="{escape(location)}">내 노트 읽기 승인</a>')
            return
        if not r.url.startswith(HOST + "/"):
            rejected.append(u.netloc)
            route.abort()
            return
        client.cookies.clear()
        headers = {k: v for k, v in r.all_headers().items() if k not in ("host", "content-length", "accept-encoding")}
        if u.path.endswith("/send"):
            sent.append(len(r.post_data_json.get("connectors", [])) or int(bool(r.post_data_json.get("connector"))))
        res = client.request(r.method, r.url, headers=headers, content=r.post_data_buffer, follow_redirects=False)
        if u.path.startswith(("/work/account/oidc", "/work/connectors")):
            events.append((u.path, r.method, res.status_code))
        rh = {k: v for k, v in res.headers.items() if k not in ("transfer-encoding", "content-length", "content-encoding")}
        if "set-cookie" in rh:
            rh["set-cookie"] = "\n".join(res.headers.get_list("set-cookie"))
        route.fulfill(status=res.status_code, headers=rh, body=res.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ["CLOVA_BROWSER"], headless=True,
                                     args=["--disable-dev-shm-usage", "--disable-background-networking"])
        context = browser.new_context(viewport={"width": 1320, "height": 900}, service_workers="block")
        context.add_cookies([dict(url=HOST, name=k, value=v, secure=True) for k, v in client.cookies.items()])
        context.route("**/*", serve)
        page = context.new_page()
        page.set_default_timeout(7500)
        page.on("pageerror", lambda exc: issues.append(exc.name))
        try:
            page.goto(HOST)
            page.get_by_role("combobox", name="대화 모델").select_option("luna")
            button(page, "업무도구").click()
            page.get_by_role("searchbox", name="업무도구 검색").fill("클로바노트")
            button(page.locator(".tm-grid"), "클로바노트").click()
            button(page, "자료 조회").click()
            dialog = page.locator(".connector-sources")
            expect(dialog.locator("select[aria-label=자료원] option:checked")).to_have_text("클로바노트")
            with context.expect_page() as login:
                button(dialog, "기관 계정으로 연결").click()
            login.value.get_by_role("link", name="내 노트 읽기 승인").click(timeout=7500)
            expect(button(dialog, "내 노트 조회")).to_be_visible(timeout=12000)
            assert not portal.calls
            portal.status = 503
            button(dialog, "내 노트 조회").click()
            expect(dialog.get_by_role("alert")).to_contain_text("TXT")
            page.screenshot(path=evidence / "file-fallback.png")
            portal.status = 200
            button(dialog, "내 노트 조회").click()
            expect(button(dialog, "녹취록 미리보기")).to_have_count(2)
            assert not button(dialog, "검색 결과 선택").count()
            page.screenshot(path=evidence / "note-list.png")
            button(dialog.locator("article").filter(has_text="시범 운영 회의"), "녹취록 미리보기").click()
            body = dialog.locator(".connector-detail .connector-text")
            expect(body).to_contain_text("김진행")
            assert "두 부서만  검토해 주세요.\n금요일까지 보고합니다." in body.text_content()
            expect(body).to_contain_text("00:00:00.123")
            expect(body).to_contain_text("화자 미상")
            assert not sent and not model.inputs and not page.locator(".source-chip").count()
            page.screenshot(path=evidence / "note-preview.png")
            page.set_viewport_size({"width": 390, "height": 844})
            assert dialog.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
            page.screenshot(path=evidence / "note-mobile.png")
            button(dialog, "이 녹취록 선택").click()
            button(dialog, "선택 해제").click()
            button(dialog, "이 녹취록 선택").click()
            expect(button(dialog, "선택 해제")).to_be_visible()
            button(dialog, "선택 완료").click()
            page.set_viewport_size({"width": 1320, "height": 900})
            expect(page.locator(".source-chip")).to_have_count(1)
            expect(page.locator(".source-chip")).to_contain_text("시범 운영 회의")
            assert not sent and not model.inputs
            model.replies = ["합성 입력 수신 확인"]
            page.get_by_label("메시지", exact=True).fill("선택한 발언 확인")
            page.screenshot(path=evidence / "selected.png")
            button(page, "전송").click()
            expect(page.get_by_text("합성 입력 수신 확인", exact=True)).to_be_visible(timeout=12000)
            assert sent == [1] and len(model.inputs) == 1
            assert "전체 확대는 보류" in str(model.inputs) and "미선택 녹취록" not in str(model.inputs)
            page.locator("#chat-sidebar .new-chat").click()
            portal.status = 503
            previous = list(portal.calls)
            page.locator("input[type=file][multiple]").first.set_input_files({
                "name": "수동녹취.txt", "mimeType": "text/plain",
                "buffer": "[00:00:04.001] 담당자  합성 수동 자료입니다.".encode()})
            expect(page.locator(".uploads")).to_contain_text("수동녹취.txt")
            expect(page.locator(".source-chip")).to_have_count(0)
            model.replies = ["수동 첨부 수신 확인"]
            page.get_by_label("메시지", exact=True).fill("파일에서 발언 확인")
            button(page, "전송").click()
            expect(page.get_by_text("수동 첨부 수신 확인", exact=True)).to_be_visible(timeout=12000)
            assert sent == [1, 0] and portal.calls == previous and len(model.inputs) == 2
            assert "합성 수동 자료" in str(model.inputs[1]) and "전체 확대" not in str(model.inputs[1])
            page.screenshot(path=evidence / "manual-file.png")
            assert not issues and not rejected
        except Exception:
            print("events", events, portal.oauth_calls)
            print("Synthetic screen", page.locator("body").inner_text()[-570:], issues, rejected, sent)
            raise
        finally:
            context.close()
            browser.close()
