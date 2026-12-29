"""Local account round trips. Only Chrome version and elapsed times leave the browser."""

import json
from pathlib import Path

from playwright.sync_api import expect


def benchmark(page, invite, dest):
    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    def identity():
        expect(page.get_by_label("메시지", exact=True)).to_be_enabled()
        return page.evaluate("async () => (await (await fetch('/work/session')).json()).workspace")

    def logout():
        page.locator("#chat-sidebar .identity").click()
        click("로그아웃")
        expect(page.get_by_role("link", name="로그인", exact=True)).to_be_visible()

    page.get_by_label("이름", exact=True).fill("계정 확인")
    page.get_by_label("아이디 또는 이메일", exact=True).fill("Local_264")
    page.locator("#signup-code").fill(invite)
    click("가입하고 비밀번호 받기")
    issued = page.locator("#issued-password").input_value()
    click("보관했어요. 시작하기")
    member = identity()
    assert member
    logout()
    samples = []
    for _ in range(6):
        page.get_by_role("link", name="로그인", exact=True).click()
        page.locator("#account-email").fill("local_264")
        page.locator("#account-password").fill(issued)
        page.evaluate("""() => {
          delete window.loginMs;
          addEventListener('click', () => {
            const start = performance.now();
            function frame() {
              if (document.querySelector('textarea[aria-label="메시지"]:enabled'))
                window.loginMs = performance.now() - start;
              else requestAnimationFrame(frame);
            }
            requestAnimationFrame(frame);
          }, {once:true, capture:true});
        }""")
        click("로그인")
        samples.append(page.wait_for_function("() => window.loginMs", timeout=15000).json_value())
        assert identity() == member
        logout()
    result = {"chrome": page.context.browser.version, "first": samples[0], "samples": samples[1:]}
    Path(dest).write_text(json.dumps(result))
    print("PASS local registration, 6 logins to same workspace and logout", result, flush=True)
