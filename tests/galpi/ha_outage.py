"""Two real web processes and a private synchronous pair under ha_browser."""
import asyncio
import json
import re
import socket
from time import monotonic

from fastapi.testclient import TestClient
from playwright.sync_api import expect
import psycopg

from scripts.galpi_pg_failover_check import control, pair
from scripts.galpi_pg_watchdog import monitor
from tests.core.test_app import Recorder
from tests.galpi.ha_members import Member, OPEN, answer, bump, proof, wait_flag
from tests.galpi.test_accounts import register
from tests.galpi.test_website import LUNA

SECOND, WRITING, FLUSH, CUT, APPROVED, UNSEEN = range(6)
FIRST = "첫 구간 actor1"
SAVED = FIRST + " 복제 확인 [S2]"
LAST = " 이어쓰기 완료"
UNSAVED = "미저장 조각"
DRAFT = "전송하지 않은 다음 질문"


def setup(ctx):
    return ctx.Array("i", 6), ctx.Array("i", 4), ctx.Array("d", 2)


class OutageModel(Recorder):
    def __init__(self, state):
        super().__init__()
        self.flags, self.calls, self.times = state

    async def stream(self, inputs, *args):
        actor, = set(re.findall(r"actor(\d+)", json.dumps(inputs, ensure_ascii=False)))
        member = int(actor)
        bump(self.calls, member)
        text = answer(member, 0)
        if member == 1 and self.calls[1] == 1:
            yield "delta", FIRST
            await wait_flag(self.flags, SECOND)
            self.flags[WRITING] = 1
            yield "delta", SAVED[len(FIRST):]
            await wait_flag(self.flags, FLUSH)
            self.times[0] = monotonic()
            yield "delta", UNSAVED
            raise AssertionError("a write was reported during the outage")
        if member == 1:
            text = SAVED + LAST
        yield "delta", text
        yield "response", dict(status="completed", output=[dict(type="message", role="assistant",
                               content=[dict(type="output_text", text=text, annotations=[])])])


def disrupt(app, state, index):
    flags, _, times = state

    async def web(scope, receive, send):
        path = scope["path"]
        opening = index == 0 and path in OPEN and flags[CUT]
        if opening and flags[APPROVED]:
            flags[UNSEEN] = 1
            await asyncio.sleep(60)

        async def wire(message):
            data = message.get("body", b"")
            if index == 0 and path.endswith("/download") and data and not flags[CUT]:
                await send(dict(type="http.response.body", body=data[:4], more_body=True))
                flags[CUT] = 1
                await asyncio.sleep(60)
            if opening and message["type"] == "http.response.start" and message["status"] == 200:
                flags[APPROVED] = 1
                await asyncio.sleep(60)
            if index == 1 and path in OPEN and data.startswith(b"data: "):
                event = json.loads(data[6:])
                if event["type"] == "done" and event["value"]["status"] == "interrupted":
                    times[1] = monotonic()
            await send(message)
        await app(scope, receive, wire)
    return web


def connect(node):
    return psycopg.connect(host=str(node), autocommit=True, connect_timeout=2)


def refuse():
    raise AssertionError("unsafe promotion")


def switch(old, new):
    assert not (old / "data/postmaster.pid").exists()
    monitor(lambda i: connect(new if i else old),
            lambda: not (old / "data/postmaster.pid").exists(),
            lambda: control(new, "promote"), interval=.05, timeout=10)


def run(stack, browser, host, account, state, seconds, writer, replica, launch, terminate):
    flags, calls, times = state
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    live = launch(1, port)

    def member(n):
        target = f"https://127.0.0.1:{port}" if n == 1 else host
        c = TestClient(account.app, base_url=host, headers={"Origin":host})
        stack.callback(c.close)
        c.invite = account.invite
        register(c, f"outage{n}@example.org")
        return Member(browser, target, c, n)

    revoked, running, admitted, pending = members = [member(i) for i in range(4)]

    def wait(check, timeout=15):
        limit = monotonic()+timeout
        while not check():
            assert monotonic() < limit, (flags[:], calls[:])
            running.tab.wait_for_timeout(50)

    def rows(m):
        with account.app.db() as db:
            return list(db.execute("SELECT id,answer,status FROM turns WHERE owner=? ORDER BY rowid",
                                   ("@account-"+m.workspace,)))

    def usage():
        with account.app.db() as db:
            totals = dict(db.execute("SELECT account_id,sum(calls) FROM galpi_model_usage GROUP BY account_id"))
        return [int(totals.get(m.workspace, 0)) for m in members]

    def article(m):
        return m.tab.locator(".transcript article .markdown").last

    for m in members[:3]:
        m.prepare(0)
    if seconds == 60:
        # The current menu no longer creates conversation-only drafts. Seed
        # just that legacy choice on the draft saved by the real composer.
        # Both initial submission and the retry go through the UI.
        admitted.tab.evaluate("""workspace => {
          const key = "galpi:unsent:" + workspace + ":context/";
          const draft = JSON.parse(sessionStorage.getItem(key));
          if (!draft.text || draft.files.length !== 1) throw Error("incomplete test draft");
          sessionStorage.setItem(key, JSON.stringify({...draft, searchMode:"conversation"}));
        }""", admitted.workspace)
        admitted.tab.reload()
        scope = admitted.tab.get_by_role("button", name="자료 범위 제한 해제", exact=True)
        expect(scope).to_have_text("이 대화만")
        # In a common workspace the selected provider and storage route can
        # differ. Reloading picks the selected provider as the new default.
        admitted.tab.get_by_label("대화 모델", exact=True).select_option("solar")
    pending.message.fill("actor3 신규 질문")
    revoked.send()
    expect(article(revoked)).to_have_text(answer(0, 0), timeout=15000)
    # A visible checkpoint may precede the final transaction and the
    # authenticated reload that makes the citation clickable.
    expect(article(revoked).locator(".inline-citation")).to_be_visible(timeout=15000)
    revoked.snapshot(0)
    revoked.source(0)
    running.tab.evaluate("""marker=>{
      window.unsavedShown=false;
      new MutationObserver(()=>{
        if(document.querySelector(".transcript")?.innerText.includes(marker)) window.unsavedShown=true;
      }).observe(document.body,{subtree:true,childList:true,characterData:true});
    }""", UNSAVED)
    running.send()
    expect(article(running)).to_have_text(FIRST, timeout=15000)
    assert rows(running)[0][1] == FIRST

    def isolated(i):
        return connect(replica if i else writer.parent / "unreachable")

    with connect(replica) as standby, connect(writer) as primary:
        assert primary.execute("SHOW synchronous_commit").fetchone()[0] == "remote_apply"
        running.tab.wait_for_timeout(350)
        standby.execute("SELECT pg_wal_replay_pause()")
        try:
            flags[SECOND] = 1
            def lag():
                return standby.execute("""SELECT pg_wal_lsn_diff(
                    pg_last_wal_receive_lsn(),pg_last_wal_replay_lsn())""").fetchone()[0]
            wait(lambda: flags[WRITING] and lag() and primary.execute(
                "SELECT 1 FROM pg_stat_activity WHERE wait_event='SyncRep'").fetchone())
            try:
                monitor(isolated, refuse, refuse, timeout=.6, interval=.05)
            except TimeoutError:
                pass
            else:
                raise AssertionError("paused replica accepted")
            assert article(running).inner_text() == FIRST
            print("PASS paused WAL bytes", int(lag()), "visible", len(FIRST), flush=True)
        finally:
            standby.execute("SELECT pg_wal_replay_resume()")
        expect(article(running)).to_have_text(SAVED, timeout=10000)
        assert rows(running)[0][1] == SAVED
        try:
            monitor(isolated, lambda: False, refuse, timeout=5, interval=.05)
        except RuntimeError as exc:
            assert str(exc) == "fence_unconfirmed"
        else:
            raise AssertionError("missing fence accepted")
        assert not primary.execute("SELECT pg_is_in_recovery()").fetchone()[0]
        print("PASS unconfirmed fence refused; visible and stored", len(SAVED), flush=True)

    running.message.fill(DRAFT)
    gets = []
    revoked.tab.on("request", lambda r: gets.append(monotonic()) if r.url.endswith("/download") else None)
    download = revoked.tab.get_by_role("button", name="case0.txt · 원본 다운로드")
    download.click()
    wait(lambda: flags[CUT])
    admitted.send()
    wait(lambda: flags[APPROVED] and rows(admitted)[0][2] == "completed")
    if seconds == 60:
        assert admitted.sends[0][0] in OPEN and admitted.sends[0][2]["model"] == "solar"
        assert admitted.sends[0][2]["conversation_only"] is True
    pending.send()
    wait(lambda: flags[UNSEEN])
    assert calls[:] == [1, 1, 1, 0] and not rows(pending)
    assert usage() == [1, 0, 1, 0]
    original = rows(admitted)
    _, _, sid = revoked.records[0]
    revoked.account.put(LUNA + f"/files/{sid}/permission", json={"enabled":False}).raise_for_status()
    control(writer, "-m", "immediate", "stop")
    start = monotonic()
    flags[FLUSH] = 1
    terminate()
    print("outage start", seconds, flush=True)
    running.expect_health(False)
    wait(lambda: times[1], timeout=25)
    for m in (admitted, pending):
        expect(m.tab.get_by_text("접수 여부를 확인하지 못했습니다", exact=False)).to_be_visible(timeout=6000)
        expect(m.message).to_have_value(m.sends[0][2]["text"])
        assert len(m.sends) > 1 and all(r == m.sends[0] for r in m.sends)
    attempts = [len(m.sends) for m in (admitted,pending)]
    assert 15 <= times[1]-times[0] < 25
    print("outage live web completion s", round(times[1]-times[0], 3), "opening attempts", attempts, flush=True)
    while monotonic()-start < seconds:
        assert live.is_alive() and calls[:] == [1, 1, 1, 0]
        assert UNSAVED not in running.tab.locator("body").inner_text()
        running.tab.wait_for_timeout(min(30000, max(1, int(1000*(start+seconds-monotonic())))))
    assert [len(m.sends) for m in (admitted,pending)] == attempts
    assert not revoked.downloads and len(gets) > 1 and gets[-1]-start < 18
    expect(revoked.tab.locator(".error-banner")).to_contain_text("원본 다운로드를 다시 누르세요")
    print("outage download attempts",len(gets),"last s",round(gets[-1]-start,3),"saved",0,flush=True)
    ngets = len(gets)
    assert article(running).inner_text() == SAVED
    expect(running.message).to_have_value(DRAFT)
    switch(writer, replica)
    promoted = monotonic()
    running.expect_health(True)
    print("PASS DB outage and promotion, live 200, ready 503/200", flush=True)
    expect(running.resume).to_be_enabled(timeout=15000)
    assert article(running).inner_text() == SAVED
    assert not running.tab.evaluate("window.unsavedShown")
    expect(running.message).to_have_value(DRAFT)
    first, = rows(running)
    assert first[1:] == (SAVED, "interrupted")
    print("PASS interrupted tab visible/saved", len(SAVED), len(first[1]),
          "resume ready after promotion s", round(monotonic()-promoted,3), flush=True)
    launch(2)
    print("promoted s", round(promoted-start,3), "web ready s", round(monotonic()-start,3), flush=True)
    revoked.source(0,False)
    assert rows(admitted) == original and not rows(pending)
    assert calls[:] == [1, 1, 1, 0]
    wait(lambda: usage() == calls[:])
    print("after promotion actual calls", calls[:], "usage", usage(), flush=True)
    with revoked.tab.expect_download() as event:
        download.click()
    assert event.value.path().read_bytes() == proof(0, 0).encode()
    assert len(revoked.downloads) == 1 and len(gets) == ngets + 1
    if seconds == 60:
        for m in (admitted, pending):
            m.tab.reload()
            expect(m.message).to_have_value(m.sends[0][2]["text"], timeout=10000)
        expect(admitted.tab.get_by_label("대화 모델", exact=True)).to_have_value("solar")
        expect(scope).to_have_text("이 대화만")
        assert [len(m.sends) for m in (admitted, pending)] == attempts
    for m in (admitted, pending):
        m.send()
        expect(article(m)).to_have_text(answer(m.number,0), timeout=15000)
        print("manual retry", m.number, "same key", m.sends[-1][1] == m.sends[0][1],
              "same route", m.sends[-1][0] == m.sends[0][0], "same body", m.sends[-1][2] == m.sends[0][2],
              "saved",len(rows(m)), "calls",calls[m.number], flush=True)
    assert all(all(r == m.sends[0] for r in m.sends) for m in (admitted, pending))
    assert rows(admitted) == original and len(rows(pending)) == 1
    if seconds == 60:
        expect(scope).to_have_count(0)
    assert calls[:] == [1, 1, 1, 1]
    assert all(len(m.sends) == 1 for m in (running, revoked))
    admitted.snapshot(0)
    admitted.source(0)
    readers = (admitted, revoked)
    denied = sum(m.deny_others(readers, 0) for m in readers)

    # Keep the fenced copy offline. Rebuild the original socket from the
    # promoted primary, then require a synchronous write before switching back.
    assert not (writer / "data/postmaster.pid").exists()
    writer.rename(writer.with_name("fenced"))
    rejoin = monotonic()
    pair(stack, replica, writer)
    print("rejoined s", round(monotonic()-rejoin,3), flush=True)
    revoked.source(0,False)
    started = monotonic()
    running.resume.click()
    expect(article(running)).to_have_text(LAST.strip(), timeout=15000)
    first_text = monotonic()-started
    running.tab.get_by_role("button", name="이어 쓴 답변 전체 보기", exact=True).click()
    combined = running.tab.get_by_role("dialog", name="이어 쓴 답변 전체 보기")
    assert combined.locator(".markdown").inner_text() == SAVED + LAST
    expect(running.message).to_have_value(DRAFT)
    assert [r[1] for r in rows(running)] == [SAVED, LAST]
    assert calls[:] == [1, 2, 1, 1]
    print("PASS explicit continuation first s", round(first_text,3),
          "completed s", round(monotonic()-started,3), "joined", len(SAVED + LAST), flush=True)

    def snapshot():
        with account.app.db() as db:
            assert not db.execute("SELECT 1 FROM run_leases").fetchone()
            return [list(db.execute(query)) for query in (
                "SELECT id,owner,head FROM chats ORDER BY id",
                "SELECT id,owner,parent,question,answer,status,attachments,refs,receipts FROM turns ORDER BY id",
                "SELECT id,owner,hash,version,approved FROM sources ORDER BY id",
                "SELECT name,value FROM settings WHERE name LIKE 'first.send.%' ORDER BY name",
                "SELECT * FROM galpi_model_usage ORDER BY account_id,model,basis")]

    before = snapshot()
    assert list(map(len,before)) == [4,5,3,4,4]
    switched = monotonic()
    control(replica, "-m", "fast", "stop")
    switch(replica, writer)
    assert before == snapshot()
    print("switchback s", round(monotonic()-switched,3), "identical chats, turns, sources, receipts, usage",
          list(map(len,before)), flush=True)
    revoked.source(0,False)
    admitted.source(0)
    denied += sum(m.deny_others(readers, 0) for m in readers)
    assert denied == 16
    print("PASS cross-member requests denied", denied, flush=True)
    combined.locator(".inline-citation").click()
    expect(running.tab.get_by_role("dialog",name="출처 원문")).to_contain_text(proof(1,0))
    assert article(revoked).inner_text() == answer(0,0)
    assert all(len(m.sends) == n+1 for m, n in zip((admitted,pending), attempts))
    # A deliberate, identical new conversation after success must get a new key.
    pending.tab.get_by_role("button",name="새 대화 시작",exact=True).click()
    pending.message.fill(pending.sends[0][2]["text"])
    reads = []
    if seconds == 180:
        # Only this tab's transcript GET is unavailable after the last send.
        # Once slow checking starts, leave it before restoring connectivity.
        def unavailable(route):
            reads.append(monotonic())
            route.fulfill(status=503, body="")
        pending.tab.route("**/api/chats/*?limit=12", unavailable)
    pending.send()
    expect(article(pending)).to_have_text(answer(3,0),timeout=15000)
    wait(lambda: len(rows(pending)) == 2 and rows(pending)[-1][2] == "completed")
    assert pending.sends[-1][1] != pending.sends[0][1] and pending.sends[-1][2] == pending.sends[0][2]
    if seconds == 180:
        expect(pending.tab.get_by_text("다른 대화로 이동해도 됩니다.", exact=False)).to_be_visible(timeout=23000)
        assert len(reads) > 1
        pending.tab.get_by_role("button",name="새 대화 시작",exact=True).click()
        pending.message.fill(DRAFT)
        before_reads = len(reads)
        pending.tab.wait_for_timeout(5500)
        assert len(reads) == before_reads
        pending.tab.unroute("**/api/chats/*?limit=12", unavailable)
        pending.tab.wait_for_timeout(5500)
        expect(pending.message).to_have_value(DRAFT)
        assert not article(pending).count()
        print("PASS left accepted chat, no late transcript or extra send", flush=True)
    assert list(map(len,snapshot())) == [5,6,3,5,4] and calls[:] == [1,2,1,2]
    print("after switchback actual calls", calls[:], "usage", usage(), flush=True)
    assert usage() == calls[:]
    print("PASS outage", seconds, "calls by member", calls[:], "one complete download, revocation retained", flush=True)
