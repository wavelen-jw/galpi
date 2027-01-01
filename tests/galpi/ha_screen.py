"""Shared foreground UI checks for the single and paired Chromium labs."""
from time import monotonic

from playwright.sync_api import expect

from tests.galpi.test_website import LUNA

PROOF = ["tangerine", "blueberry", "pineapple"]
PARTS = [" ".join(f"항목{i:03d}" for i in range(n, n+24)) for n in (1, 25, 49)]
PARTS = [PARTS[0]+" [S", "2] "+PARTS[1]+" [S4] ", PARTS[2]+" [S6]"]


def member_page(browser, host, account):
    context = browser.new_context(ignore_https_errors=True, viewport={"width": 1360, "height": 920})
    context.add_cookies([dict(name=k, value=v, url=host, secure=True) for k, v in account.cookies.items()])
    page = context.new_page()
    page.set_default_timeout(12000)
    page.on("dialog", lambda d: d.accept())
    page.on("pageerror", lambda e: print("JS error", e.name, flush=True))
    return context, page


class RecoveryScreen:
    def __init__(self, page, host, account, other, calls, output, label=""):
        self.page, self.host, self.account, self.other = page, host, account, other
        self.calls, self.output, self.label = calls, output, label
        self.output.mkdir(exist_ok=True)
        self.markdown = page.locator(".transcript article .markdown")
        self.whole = page.get_by_role("button", name="이어 쓴 답변 전체 보기", exact=True).last
        self.combined = page.locator("dialog .markdown").last

    def log(self, text, *values):
        print((self.label + " " if self.label else "") + text, *values, flush=True)

    def send(self):
        page = self.page
        # The synthetic background load owns Solar. Pin this visible question
        # to Luna so a change of the default model cannot mix the two scripts.
        page.goto(self.host+"/work/luna/")
        expect(page.get_by_label("대화 모델", exact=True)).to_have_value("luna")
        message = page.get_by_label("메시지", exact=True)
        expect(message).to_be_enabled()
        page.locator('input[type=file][multiple]').first.set_input_files([
            dict(name=f"lab{i}.txt", mimeType="text/plain", buffer=value.encode())
            for i, value in enumerate(PROOF)])
        for i in range(3):
            expect(page.locator(".uploads .upload").filter(has_text=f"lab{i}.txt")).to_be_visible()
        message.fill("첨부 파일의 시험 항목 확인")
        page.get_by_role("button", name="전송", exact=True).click()

    def turns(self):
        return self.account.get(self.path).json()["turns"]

    def checkpoint(self, i):
        live = self.markdown.last
        expect(live).to_have_text(PARTS[i], timeout=12000)
        self.page.evaluate("() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r())))")
        visible = live.inner_text()
        chats = self.account.get(LUNA+"/chats").json()
        assert len(chats) == 1
        self.path = LUNA+"/chats/"+chats[0]["id"]
        self.saved = self.turns()[-1]["answer"]
        self.log("stage", i, "rendered", len(visible), "saved", len(self.saved), "calls", self.calls[:])
        assert self.saved == PARTS[i] and visible == self.saved.rstrip()
        live.screenshot(path=self.output/f"segment-{i}.png")

    def resume(self, i, start):
        button = self.page.get_by_role("button", name="이어서 작성", exact=True)
        expect(self.markdown).to_have_count(i+1, timeout=18000)
        expect(button).to_be_enabled(timeout=18000)
        rows = self.turns()
        assert len(rows) == i+1 and rows[-1]["answer"] == self.saved
        self.log("refs", len(rows[-1]["refs"]), "status", rows[-1]["status"])
        assert rows[-1]["status"] == "interrupted"
        self.log("resume visible", round(monotonic()-start, 3))
        button.click()

    def join(self):
        self.whole.click()
        self.log("combined", len(self.combined.inner_text()), "targets", self.combined.locator(".inline-citation").count())
        self.rows = self.turns()
        assert [r["answer"] for r in self.rows] == PARTS and self.calls[:] == [1, 1, 1]
        self.sources = self.rows[0]["attachments"]
        assert len(self.sources) == 3
        self.lookup = {r["id"]: r["name"] for r in self.account.get(LUNA+"/files").json()}
        assert self.combined.inner_text() == "".join(PARTS)
        self.combined.screenshot(path=self.output/"combined.png")
        for i in range(3):
            self.reference(i, True)

    def reference(self, i, allowed):
        endpoint = LUNA + "/turns/" + self.rows[i]["id"] + f"/references/{(i+1)*2}"
        assert self.other.get(endpoint).status_code == 404
        with self.page.expect_response(lambda r: r.url.endswith(endpoint)) as event:
            self.combined.locator(".inline-citation").nth(i).click()
        assert event.value.status in ((200,) if allowed else (403, 404))
        dialog = self.page.get_by_role("dialog", name="출처 원문")
        proof = PROOF[int(self.lookup[self.sources[i]][3])]
        expect(dialog).to_contain_text(proof if allowed else "원문을 열지 못했습니다")
        if not allowed:
            assert proof not in dialog.inner_text()
        dialog.get_by_role("button", name="원문 닫기").click()
        self.log("reference", i, event.value.status)

    def recheck(self):
        assert self.combined.inner_text() == "".join(PARTS)
        self.reference(1, True)

    def revoke(self):
        for i in reversed(range(3)):
            self.account.put(LUNA+"/files/"+self.sources[i]+"/permission", json={"enabled": False}).raise_for_status()
            self.reference(i, False)
        assert self.combined.inner_text() == "".join(PARTS)
        assert [t["answer"] for t in self.turns()] == PARTS
        self.log("PASS recovered, joined, rechecked and revoked")
