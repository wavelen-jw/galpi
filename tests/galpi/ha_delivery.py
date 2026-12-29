"""Inject disconnects around real HTTPS admission and attachment streaming."""
import asyncio
from time import monotonic, sleep

from playwright.sync_api import expect


FILE = b"synthetic attachment for restart check"
# Shared counters are controlled by one browser. Only one GET is in flight.
CALLS, POSTS, GETS, CUT, HOLD, ARRIVED, KEYED = range(7)
BEFORE, COMMITTED, START = 1, 2, 3


def disrupt(app, state):
    async def wrapped(scope, receive, send):
        path = scope["path"]
        opening = path.endswith("/chats/new/once/send")
        download = path.endswith("/download")
        if opening:
            state[POSTS] += 1
            assert b"x-galpi-request" in dict(scope["headers"])
            state[KEYED] += 1
            if state[HOLD] == BEFORE:
                state[ARRIVED] = BEFORE
                await asyncio.sleep(60)
        if download:
            state[GETS] += 1

        async def wire(message):
            kind = message["type"]
            if download and state[CUT] and message.get("body"):
                state[CUT] = 0
                await send(dict(type="http.response.body", body=message["body"][:4], more_body=True))
                if state[GETS] == 1:
                    await asyncio.sleep(60)  # supervisor kills this web process
                raise ConnectionResetError("simulated download disconnect")
            if opening and ((state[HOLD] == COMMITTED and kind == "http.response.start") or
                            (state[HOLD] == START and kind == "http.response.body")):
                state[ARRIVED] = state[HOLD]
                await asyncio.sleep(60)
            await send(message)
        await app(scope, receive, wire)
    return wrapped


def run(context, page, host, account, state, replace):
    def submit(tab, text):
        message = tab.get_by_label("메시지", exact=True)
        message.fill(text)
        tab.get_by_role("button", name="전송", exact=True).click()

    def ready(tab):
        tab.goto(host + "/work/")
        expect(tab.get_by_label("메시지", exact=True)).to_be_enabled()

    def finish(tab):
        expect(tab.locator(".transcript article .markdown").last).to_have_text("기본 응답", timeout=25000)

    def stored():
        with account.app.db() as db:
            return dict(db.execute("SELECT question,status FROM turns"))

    def wait_for(check):
        end = monotonic()+12
        while not check():
            assert monotonic() < end, list(state)
            sleep(.05)

    ready(page)
    page.locator('input[type=file][multiple]').first.set_input_files(
        dict(name="proof.txt", mimeType="text/plain", buffer=FILE))
    expect(page.locator(".uploads .upload")).to_be_visible()
    submit(page, "첨부 확인")
    finish(page)
    assert state[KEYED] == 1
    button = page.get_by_role("button", name="proof.txt · 원본 다운로드")
    downloads = []
    page.on("download", lambda item: downloads.append(item))
    pre = context.new_page()
    ready(pre)
    state[HOLD] = BEFORE
    submit(pre, "접수 전")
    wait_for(lambda: state[ARRIVED] == BEFORE)
    assert state[CALLS] == 1 and "접수 전" not in stored()
    for i in range(22):
        state[CUT] = 1
        with page.expect_download(timeout=25000) as event:
            button.click()
            if not i:
                wait_for(lambda: not state[CUT])
                state[HOLD] = 0
                replace(1)
        download = event.value
        assert download.suggested_filename == "proof.txt"
        assert download.path().read_bytes() == FILE
        if not i:
            finish(pre)
            assert state[CALLS] == 2
            print("PASS before admission, first download, web replacement", flush=True)
    assert len(downloads) == 22 and state[GETS] == 44
    print("PASS downloads", len(downloads), "GETs", state[GETS], flush=True)
    # Allow the model task to finish while preventing the browser from
    # receiving either the headers or the first event, respectively.
    for phase, text in ((COMMITTED, "저장 후"), (START, "시작 이벤트 전")):
        tab = context.new_page()
        ready(tab)
        state[HOLD] = phase
        submit(tab, text)
        wait_for(lambda: state[ARRIVED] == phase and stored().get(text) == "completed")
        before = state[CALLS]
        state[HOLD] = 0
        replace(phase)
        finish(tab)
        assert before == state[CALLS] == phase+1
        print("PASS phase", phase, "calls", before, "POSTs", state[POSTS], flush=True)
    with account.app.db() as db:
        assert db.execute("SELECT count(*) FROM turns").fetchone()[0] == 4
        assert db.execute("SELECT count(*) FROM chats").fetchone()[0] == 4
    assert len(stored()) == 4 and set(stored().values()) == {"completed"}
    assert state[KEYED] == state[POSTS] == 6
    assert len(downloads) == 22
    print("PASS 4 chats, 4 turns, 4 provider calls, 22 complete downloads", flush=True)
