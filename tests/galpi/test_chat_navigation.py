"""Set GALPI_TEST_WEB_DIST to the built web directory to exercise Chrome navigation."""

import json
import os
import shutil
import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from galpi.institution import VerifiedIdentity
from galpi.website import Site
from tests.galpi.test_accounts import browsers, site, register, HOST, EMAIL


pytestmark = pytest.mark.skipif(
    not os.getenv("GALPI_TEST_WEB_DIST"), reason="requires built frontend and Chrome"
)


def route_site(t, c, stops):
    def serve(route):
        q = route.request
        if not q.url.startswith(HOST + "/"):
            return route.abort()
        if q.method == "POST" and q.url.endswith("/stop"):
            stops.append(q.url)
        h = {
            k: v
            for k, v in q.headers.items()
            if k in ("x-galpi-workspace", "x-galpi-request", "content-type", "x-filename",
                     "x-reuse-identical", "x-library-delta")
        }
        r = c.request(
            q.method,
            q.url,
            headers=h,
            content=q.post_data_buffer,
            follow_redirects=False,
        )
        route.fulfill(
            status=r.status_code,
            headers={
                **{k: r.headers[k] for k in ("x-galpi-chat", "x-galpi-turn") if k in r.headers},
                "content-security-policy": r.headers.get(
                    "content-security-policy", ""
                ),
                "content-type": r.headers.get(
                    "content-type", "application/octet-stream"
                ),
            },
            body=r.content,
        )

    t.route("**/*", serve)


def test_attachment_notice_matches_session(browsers, site, tmp_path, monkeypatch):
    """Only explicitly approved institutional sessions may display the closed-network notice."""
    from playwright.sync_api import sync_playwright, expect

    shutil.copytree(Path(os.environ["GALPI_TEST_WEB_DIST"]), "dist", dirs_exist_ok=True)
    member = browsers()
    register(member)
    links = tmp_path / "links.json"
    links.write_text(json.dumps({"issuer": "office", "links": [
        {"subject": "member", "workspace": member.headers["X-Galpi-Workspace"]}
    ]}))
    monkeypatch.setenv("GALPI_AUTH_MODE", "institution")
    monkeypatch.setenv("GALPI_INSTITUTION_LINKS", str(links))
    app = Site.members(site.web.legacy, site.web.work, site.web.archive)
    identity = VerifiedIdentity("office", "member", "local-test", int(time.time()) + 300)

    async def trusted(scope, receive, send):
        await app({**scope, "galpi.verified_identity": identity}, receive, send)

    trial = "온AI 베타 인터넷 시범 환경에서는 가상 자료만 사용하세요."
    approved = "온AI 베타는 행정망 서비스입니다. 민감(S)·공개(O) 등급의 업무자료를 첨부할 수 있습니다."
    with closing(TestClient(trusted, base_url=HOST, headers={"Origin": HOST})) as s, sync_playwright() as p:
        assert s.post("/work/account/institution", json={}).status_code == 200
        browser = p.chromium.launch(executable_path=os.getenv("CHROME_BIN"))
        try:
            for client, flag, expected in ((s, "0", trial), (s, "1", approved), (member, "1", trial)):
                monkeypatch.setenv("GALPI_CLOSED_ATTACHMENTS_APPROVED", flag)
                t = browser.new_page()
                route_site(t, client, [])
                t.goto(HOST + "/")
                expect(t.locator(".bottom-note")).to_have_text(expected + " 이용 안내")
                t.get_by_label("메시지", exact=True).fill("검토 자료")
                t.get_by_role("button", name="첨부", exact=True).click()
                expect(t.locator(".bottom-note")).to_have_text(expected + " 이용 안내")
                expect(t.locator(".bottom-note [title]")).to_have_count(0)
                t.get_by_role("button",name="문서함에서 선택",exact=True).click()
                expect(t.locator(".settings.library .attach-notice")).to_have_text(
                    expected + " 공유받은 문서는 개인 대화에 직접 첨부할 수 없습니다."
                )
                expect(t.locator(".bottom-note")).to_have_text(expected + " 이용 안내")
                t.close()
        finally:
            browser.close()


def test_chat_navigation_and_copy(browsers, site):
    from playwright.sync_api import sync_playwright, expect

    c = browsers()
    shutil.copytree(Path(os.environ["GALPI_TEST_WEB_DIST"]), "dist", dirs_exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.getenv("CHROME_BIN"))
        t = b.new_page(permissions=["clipboard-read", "clipboard-write"])
        t.set_default_timeout(6000)
        t.on("pageerror", lambda x: print(str(x)[:200]))

        stops = []

        route_site(t, c, stops)
        try:
            t.goto(HOST + "/")
            t.get_by_role("link", name="회원가입").click()
            t.locator("#account-email").fill(EMAIL)
            t.locator("#signup-code").fill(c.invite)
            t.get_by_label("이름", exact=True).fill("시험회원")
            t.get_by_role("button", name="가입하고 비밀번호 받기").click()
            t.get_by_role("button", name="보관했어요. 시작하기").click()
            msg = t.locator("textarea").first
            msg.wait_for()
            for model in site.models:
                model.replies = ["첫 답변", "둘째 답변", "셋째 답변"]
            # Hold the response after the start frame to control the order of completion.
            hold_stream = """() => {
              const f=window.fetch;
              window.sends=0;
              window.fetch=async (...args)=>{
                const res=await f(...args);
                const url=String(args[0]);
                if(window.activeChat && url.includes('/chats/'+window.activeChat+'?')){
                  const chat=await res.json();
                  const last=chat.turns.at(-1);
                  last.status="running"; last.answer="";
                  return Response.json(chat);
                }
                if(!url.endsWith('/send'))return res;
                window.sends++;
                window.activeChat=res.headers.get("X-Galpi-Chat");
                const txt=await res.text(),i=txt.indexOf('\\n\\n')+2;
                const e=new TextEncoder();
                return new Response(new ReadableStream({start(c){
                  c.enqueue(e.encode(txt.slice(0,i)));
                  window.chunk=value=>c.enqueue(e.encode("data:"+JSON.stringify({type:"delta",value})+"\\n\\n"));
                  window.finish=()=>{window.activeChat=null;c.enqueue(e.encode(txt.slice(i)));c.close()}
                }}),{headers:res.headers});
              }
            }"""
            t.evaluate(hold_stream)

            def ask(q):
                msg.fill(q)
                t.get_by_role("button", name="전송", exact=True).click()
                expect(t.get_by_role("button", name="중지", exact=True)).to_be_enabled()
                expect(t.locator(".new-chat")).to_be_enabled()

            def drag():
                el = t.locator(".question").last
                box = el.bounding_box()
                x, y = box["x"], box["y"] + box["height"] / 2
                t.mouse.move(x + 18, y)
                t.mouse.down()
                t.mouse.move(x + box["width"] - 18, y, steps=15)
                t.mouse.up()
                assert (
                    t.evaluate("getSelection().toString()").strip() == el.inner_text()
                )
                t.keyboard.press("Control+c")
                assert (
                    t.evaluate("navigator.clipboard.readText()").strip()
                    == el.inner_text()
                )
                t.locator(".copy-question").last.click()
                assert t.evaluate("navigator.clipboard.readText()") == el.inner_text()

            ask("첫번째 질문입니다")
            drag()
            t.evaluate("chunk('첫')")
            expect(t.locator("article .markdown")).to_have_text("첫")
            msg.fill("다음 초안")
            t.locator(".new-chat").click()
            expect(msg).to_have_value("")
            msg.fill("새로운 입력")
            t.evaluate("chunk(' 답')")
            t.locator(".chat-row").filter(has_text="첫번째").first.click()
            expect(msg).to_have_value("다음 초안")
            expect(t.locator("article .markdown")).to_have_text("첫 답")
            expect(t.locator(".question")).to_have_count(1)
            expect(t.get_by_text("서버에서 답변 작성 중")).to_have_count(0)
            expect(t.get_by_role("button", name="중지", exact=True)).to_be_enabled()
            t.evaluate("chunk('변')")
            expect(t.locator("article .markdown")).to_have_text("첫 답변")
            assert t.evaluate("window.sends") == 1
            t.locator(".new-chat").click()
            expect(msg).to_have_value("새로운 입력")
            t.evaluate("finish()")
            t.wait_for_timeout(250)
            expect(msg).to_have_value("새로운 입력")
            ask("두번째 질문입니다")
            t.locator(".chat-row").filter(has_text="첫번째").first.click()
            expect(msg).to_have_value("다음 초안")
            t.evaluate("chunk('둘째')")
            expect(t.locator("article .markdown").last).to_have_text("첫 답변")
            drag()
            t.locator(".chat-row").filter(has_text="두번째").first.click()
            expect(t.locator("article .markdown")).to_have_text("둘째")
            msg.fill("두 번째 초안")
            t.evaluate("finish()")
            expect(t.get_by_role("button", name="중지", exact=True)).to_have_count(0)
            expect(t.locator("article .markdown")).to_have_text("둘째 답변")
            expect(t.locator(".question")).to_have_count(1)
            expect(msg).to_have_value("두 번째 초안")
            assert t.evaluate("window.sends") == 2
            t.reload()
            expect(t.locator("article .markdown")).to_have_text("둘째 답변")
            expect(msg).to_have_value("두 번째 초안")
            restored = t.get_by_text("보내지 않은 글을 복구했습니다.")
            expect(restored).to_be_visible()
            msg.fill("수정한 초안")
            expect(restored).to_have_count(0)
            t.locator(".new-chat").click()
            expect(msg).to_have_value("")
            t.reload()
            expect(msg).to_be_enabled()
            expect(t.locator("article")).to_have_count(0)
            t.locator(".chat-row").filter(has_text="두번째").first.click()
            expect(msg).to_have_value("수정한 초안")
            t.goto(HOST + "/")
            expect(msg).to_be_enabled()
            expect(t.locator("article")).to_have_count(0)
            new_chat = t.get_by_role("button", name="새 대화 시작", exact=True)
            for text in ["짧게", "가" * 29, "나" * 30, "첫째\n둘째"]:
                msg.fill(text)
                t.once("dialog", lambda dialog: dialog.dismiss())
                new_chat.click()
                expect(msg).to_have_value(text)
                t.once("dialog", lambda dialog: dialog.accept())
                new_chat.click()
                expect(msg).to_have_value("")

            attach = t.get_by_role("button", name="첨부", exact=True)
            attach.click()
            t.get_by_role("button", name="문서함에서 선택", exact=True).click()
            expect(t.locator("#library")).to_be_visible()
            t.keyboard.press("Escape")
            expect(attach).to_be_focused()
            t.locator("input[type=file][multiple]").first.set_input_files([
                {"name": name, "mimeType": "text/plain", "buffer": name.encode()}
                for name in ["첫째.txt", "둘째.txt"]
            ])
            buttons = t.locator(".uploads .remove-attachment")
            expect(buttons).to_have_count(2)
            expect(buttons.first).to_have_accessible_name("첫째.txt v1 제외")
            msg.fill("두 자료 비교")
            t.reload()
            expect(msg).to_have_value("두 자료 비교")
            expect(buttons).to_have_count(2)
            expect(buttons.first).to_have_accessible_name("첫째.txt v1 제외")
            buttons.first.press("Enter")
            expect(buttons.first).to_have_accessible_name("둘째.txt v1 제외")
            expect(buttons.first).to_be_focused()
            buttons.first.press("Enter")
            expect(msg).to_be_focused()

            # Switching chats kept the network stream alive. Only an explicit
            # stop may send a cancellation, including after returning to a chat.
            assert not stops
            t.locator(".new-chat").click()
            t.evaluate(hold_stream)
            ask("중지할 질문")
            msg.fill("중지 후에도 보존할 다음 질문")
            with t.expect_response(lambda r: r.url.endswith("/stop")) as stopped:
                t.get_by_role("button", name="중지", exact=True).click()
            assert stopped.value.ok and len(stops) == 1
            # The fixture already committed, so the last frame can race stop.
            t.evaluate("finish()")
            expect(t.get_by_role("button", name="중지", exact=True)).to_have_count(0)
            expect(msg).to_have_value("중지 후에도 보존할 다음 질문")
        finally:
            b.close()
