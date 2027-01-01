"""Simultaneous member recovery in the disposable ha_browser HTTPS lab."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import re
import socket
from time import monotonic
from urllib.parse import urlsplit

import httpx
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from tests.core.test_app import Recorder
from tests.galpi.test_accounts import register
from tests.galpi.test_website import LUNA, SOLAR

OPEN = {route + "/chats/new/once/send" for route in (LUNA, SOLAR)}
KEY = "x-galpi-request"
ARRIVED, ADMIT, HEADERS, FINISH, CUT, RESUME, DELAY, WAITING, RELEASE = range(9)


def setup(ctx, count):
    assert count >= 3
    return ctx.Array("i", 9), ctx.Array("i", 3*count)


def bump(values, i):
    with values.get_lock():
        values[i] += 1


async def wait_flag(flags, key):
    async with asyncio.timeout(60):
        while not flags[key]:
            await asyncio.sleep(.02)


def proof(member, stage):
    return f"paper{member} round{stage}"


def answer(member, stage):
    return (f"확인 actor{member} [S2]", f"중간 actor{member} [S2]", f"완료 actor{member}")[stage]


class MemberModel(Recorder):
    def __init__(self, state, stage):
        super().__init__()
        self.flags, self.calls = state
        self.stage = stage

    async def stream(self, inputs, *args):
        packet = json.dumps(inputs, ensure_ascii=False)
        # Each question and document carries its own independent marker.
        actor, = set(re.findall(r"actor(\d+)", packet))
        member = int(actor)
        bump(self.calls, self.stage*(len(self.calls)//3)+member)
        assert set(re.findall(r"paper(\d+)", packet)) == {actor}
        if self.stage != 1:
            await wait_flag(self.flags, FINISH if self.stage == 0 else RESUME)
        text = answer(member, self.stage)
        yield "delta", text
        if self.stage == 1:
            await asyncio.sleep(90)  # interrupt after durable text
        usage = dict(input_tokens=member+1, output_tokens=self.stage+1)
        yield "response", dict(status="completed", usage=usage, output=[dict(type="message", role="assistant",
                               content=[dict(type="output_text", text=text, annotations=[])])])


def disrupt(app, state, stage):
    flags, _ = state

    async def web(scope, receive, send):
        path = scope["path"]
        incoming = stage == 0 and path in OPEN
        duplicate = dict(scope["headers"]).get(b"x-duplicate")
        original = incoming and duplicate is None
        if incoming and duplicate in (None, b"peer"):
            bump(flags, ARRIVED)
            await wait_flag(flags, ADMIT)

        cut = False

        async def wire(message):
            nonlocal cut
            if message["type"] == "http.response.start":
                cut = stage == 1 and path.endswith("/download") and message["status"] == 200
                if flags[DELAY] and path.endswith("/references/2") and message["status"] == 200:
                    # The server has authorized this read. A newer read will be
                    # denied before the first response reaches the browser.
                    flags[DELAY] = 0
                    await send(message)  # deliver no-store headers, withhold JSON
                    flags[WAITING] = 1
                    await wait_flag(flags, RELEASE)
                    return
            if original and message["type"] == "http.response.start" and message["status"] == 200:
                bump(flags, HEADERS)
                await asyncio.sleep(90)  # lose both response headers and events
            if cut and message.get("body"):
                await send(dict(type="http.response.body", body=message["body"][:4], more_body=True))
                bump(flags, CUT)
                await asyncio.sleep(90)
                return
            await send(message)
        await app(scope, receive, wire)
    return web


class Member:
    def __init__(self, browser, host, account, number):
        self.account, self.number = account, number
        self.workspace = account.headers["X-Galpi-Workspace"]
        ctx = browser.new_context(ignore_https_errors=True, viewport={"width":1360, "height":920})
        ctx.add_cookies([dict(name=k, value=v, url=host, secure=True) for k,v in account.cookies.items()])
        self.tab = ctx.new_page()
        self.tab.set_default_timeout(20000)
        self.sends, self.downloads, self.records = [], [], []
        self.tab.on("request", self.capture)
        self.tab.on("download", lambda item: self.downloads.append(item))
        self.tab.on("dialog", lambda d: d.accept())
        # Exercise both providers independently of the UI default.
        self.api, model = (SOLAR, "solar") if number % 2 else (LUNA, "luna")
        self.tab.goto(host+"/work/"+model+"/")
        expect(self.tab.get_by_label("대화 모델", exact=True)).to_have_value(model, timeout=15000)
        self.message = self.tab.get_by_label("메시지", exact=True)
        self.resume = self.tab.get_by_role("button", name="이어서 작성", exact=True)
        expect(self.message).to_be_enabled(timeout=15000)

    def expect_health(self, ready):
        # Readiness is coalesced for one second. A transient failure must not
        # turn into a restart loop or make the process claim it is the scheduler.
        self.tab.wait_for_function("""async expected => {
          const status = async path => (await fetch("/health/"+path,
            {cache:"no-store",credentials:"omit"})).status;
          return (await status("ready")) === expected && (await status("live")) === 200
            && (await status("scheduler")) === 503;
        }""", arg=200 if ready else 503, timeout=8000, polling=200)

    def capture(self, req):
        if req.method == "POST" and req.url.endswith("/send") and "x-duplicate" not in req.headers:
            self.sends.append((urlsplit(req.url).path, req.headers.get(KEY), req.post_data_json))

    def prepare(self, stage):
        if stage:
            self.tab.get_by_role("button", name="새 대화 시작", exact=True).click()
        name = f"case{stage}.txt"
        self.tab.locator('input[type=file][multiple]').first.set_input_files(
            dict(name=name, mimeType="text/plain", buffer=proof(self.number, stage).encode()))
        expect(self.tab.locator(".uploads .upload").filter(has_text=name)).to_be_visible()
        self.message.fill(f"actor{self.number} 단계 {stage} 첨부 확인")

    def send(self):
        self.tab.get_by_role("button", name="전송", exact=True).click()

    def snapshot(self, stage):
        chats = self.account.get(self.api+"/chats").json()
        assert len(chats) == stage+1
        cid, = {c["id"] for c in chats} - {c[0] for c in self.records}
        t, = self.account.get(self.api+"/chats/"+cid).json()["turns"]
        assert t["answer"] == answer(self.number, stage) and t["question"] == self.sends[-1][2]["text"]
        sid, = t["attachments"]
        assert t["refs"][1]["source"] == sid
        assert t["status"] == ("completed" if stage == 0 else "interrupted")
        self.records.append((cid, t["id"], sid))

    def source(self, stage, allowed=True):
        _, tid, _ = self.records[stage]
        endpoint = f"/turns/{tid}/references/2"
        with self.tab.expect_response(lambda r: r.url.endswith(endpoint)) as event:
            self.tab.locator(".transcript article .inline-citation").first.click()
        assert event.value.status == (200 if allowed else 404)
        dialog = self.tab.get_by_role("dialog", name="출처 원문")
        expected = proof(self.number, stage)
        expect(dialog).to_contain_text(expected if allowed else "원문을 열지 못했습니다")
        assert (expected in dialog.inner_text()) == allowed
        dialog.get_by_role("button", name="원문 닫기").click()

    def replay(self, request, status):
        path, key, body = request
        headers = {"X-Galpi-Workspace": self.workspace, "Content-Type":"application/json", "X-Duplicate":"1"}
        if key:
            headers[KEY] = key
        result = self.tab.evaluate("""async ({path,headers,body})=>{
          const r=await fetch(path,{method:"POST",headers,body:JSON.stringify(body),signal:AbortSignal.timeout(10000)});
          return [r.status, r.headers.get("X-Galpi-Chat"), r.headers.get("X-Galpi-Turn"), await r.text()];
        }""", dict(path=path, headers=headers, body=body))
        code, chat, turn, content = result
        assert code == status, (self.number, code, status)
        if status != 200:
            assert not chat and not turn and "actor" not in content and "paper" not in content
        else:
            events = [json.loads(line[6:]) for line in content.splitlines() if line.startswith("data: ")]
            assert chat and turn
            assert events == [dict(type="start", value=turn),
                              dict(type="done", value=dict(turn=turn, status="running"))]
        return chat, turn

    def deny_others(self, members, stage):
        paths = []
        for other in members:
            if self is other:
                continue
            chat, turn, doc = other.records[stage]
            paths.extend(other.api + path for path in (
                f"/chats/{chat}", f"/files/{doc}/download", f"/files/{doc}/passages",
                f"/turns/{turn}/references/2"))
        checks = self.tab.evaluate("""async ({paths,workspace})=>Promise.all(paths.map(async path=>{
          const r=await fetch(path,{headers:{"X-Galpi-Workspace":workspace},cache:"no-store",
                                     signal:AbortSignal.timeout(10000)});
          return [r.status, /actor|paper/.test(await r.text())];
        }))""", dict(paths=paths, workspace=self.workspace))
        assert checks == [[404, False]]*len(paths), checks
        return len(paths)


def run(stack, browser, host, account, state, replace, launch, kill, tls):
    flags, calls = state
    count = len(calls)//3
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    peer = launch(0, port)
    members = []
    for n in range(count):
        c = TestClient(account.app, base_url=host, headers={"Origin":host})
        stack.callback(c.close)
        c.invite = account.invite
        if n:
            register(c, f"private{n}@example.org")
        else:
            c.cookies.update(account.cookies)
            c.headers["X-Galpi-Workspace"] = account.headers["X-Galpi-Workspace"]
        members.append(Member(browser, host, c, n))
    assert len({m.workspace for m in members}) == count

    def wait(check, timeout=20):
        limit = monotonic()+timeout
        while not check():
            assert monotonic() < limit, (flags[:],calls[:])
            members[0].tab.wait_for_timeout(50)

    def duplicate(m):
        path, key, body = m.sends[0]
        assert path == m.api + "/chats/new/once/send" and key
        # Send the same opening to an independent web over its private port.
        # Keep the original public origin like a load balancer would.
        headers = {"Origin": host, "Host": urlsplit(host).netloc, KEY: key,
                   "X-Galpi-Workspace": m.workspace, "X-Duplicate": "peer"}
        with httpx.Client(verify=tls, cookies=dict(m.account.cookies), trust_env=False, timeout=30) as client:
            return client.post(f"https://127.0.0.1:{port}" + path, headers=headers, json=body)

    for m in members:
        m.prepare(0)
    for m in members:
        m.send()
    wait(lambda: flags[ARRIVED] == count)
    with ThreadPoolExecutor(count) as pool:
        peers = [pool.submit(duplicate, m) for m in members]
        try:
            # Only release the barrier when both servers have every receipt.
            wait(lambda: flags[ARRIVED] == 2*count)
            flags[ADMIT] = 1
            wait(lambda: flags[HEADERS] == count and sum(calls[:]) >= count)
            assert calls[:count] == [1]*count
            running = [m.replay(m.sends[0], 200) for m in members]
        finally:
            flags[ADMIT] = flags[FINISH] = 1
        for result, expected in zip(peers, running):
            r = result.result(timeout=15)
            assert r.status_code == 200
            assert (r.headers["X-Galpi-Chat"], r.headers["X-Galpi-Turn"]) == expected
    # The peer can win admission or receive the running snapshot. Wait for the
    # durable result in both cases before removing the first database.
    def completed():
        with account.app.db() as db:
            return db.execute("SELECT count(*) FROM turns WHERE status='completed'").fetchone()[0] == count
    wait(completed)
    for m, expected in zip(members, running):
        m.snapshot(0)
        assert m.records[0][:2] == expected
    print("PASS concurrent openings", count, "two HTTPS web processes and browser duplicates", calls[:], flush=True)
    denied = sum(m.deny_others(members, 0) for m in members)
    started = monotonic()
    kill(peer)
    replace(1, promote=True)
    for m in members:
        expect(m.tab.locator(".transcript article .markdown")).to_have_text(answer(m.number,0),timeout=25000)
        assert len(m.sends)>=2 and all(s==m.sends[0] for s in m.sends)
        other = members[(m.number+1)%count]
        m.replay(other.sends[0], 409)
        path, key, body = m.sends[0]
        m.replay((path, key, dict(body, files=[other.records[0][2]])), 409)
        # A stale tab cannot switch the owner's identity with a workspace header.
        assert m.account.get(LUNA+"/chats/"+other.records[0][0],
                             headers={"X-Galpi-Workspace":other.workspace}).status_code == 401
        m.source(0)
    print("PASS web + DB",round(monotonic()-started,2),"seconds incl. source checks",
          "browser POST attempts",[len(m.sends) for m in members], flush=True)
    denied += sum(m.deny_others(members,0) for m in members)
    for m in members:
        m.tab.get_by_role("button", name="case0.txt · 원본 다운로드").click()
    wait(lambda: flags[CUT] == count)
    for m in members:
        m.prepare(1)
    for m in members:
        m.send()
    for m in members:
        expect(m.tab.locator(".transcript .markdown").last).to_have_text(answer(m.number,1),timeout=15000)
    assert calls[count:2*count] == [1]*count
    started = monotonic()
    replace(2, promote=False)
    for m in members:
        expect(m.resume).to_be_enabled(timeout=30000)
        m.snapshot(1)
        item, = m.downloads
        assert item.suggested_filename == "case0.txt" and item.path().read_bytes() == proof(m.number,0).encode()
        m.source(1)
    print("PASS concurrent interrupted answers and downloads",count,"recovered in",
          round(monotonic()-started,2),"seconds incl. source checks",flush=True)
    denied += sum(m.deny_others(members,1) for m in members)
    blocked = members[-1]
    cid, tid, sid = blocked.records[1]
    flags[DELAY] = 1
    citation = blocked.tab.locator(".transcript article .inline-citation").first
    endpoint = f"/turns/{tid}/references/2"
    with blocked.tab.expect_response(lambda r: r.url.endswith(endpoint)) as delayed:
        citation.click()
    assert delayed.value.status == 200
    wait(lambda: flags[WAITING])
    blocked.account.put(LUNA+f"/files/{sid}/permission",json={"enabled":False}).raise_for_status()
    with blocked.tab.expect_response(lambda r: r.url.endswith(endpoint)) as denied_read:
        citation.click()
    assert denied_read.value.status == 404
    dialog = blocked.tab.get_by_role("dialog", name="출처 원문")
    expect(dialog.or_(blocked.tab.get_by_text("요청한 대화 또는 자료를 찾을 수 없습니다."))).to_be_visible()
    with blocked.tab.expect_event("requestfinished", predicate=lambda r: r == delayed.value.request):
        flags[RELEASE] = 1
    blocked.tab.wait_for_timeout(500)
    assert proof(blocked.number, 1) not in blocked.tab.locator("body").inner_text(), "late excerpt replaced denial"
    expect(dialog).to_contain_text("원문을 열지 못했습니다")
    dialog.get_by_role("button", name="원문 닫기").click()
    blocked.source(1,False)
    print("PASS newest reference denial retained after late success",flush=True)
    # The tab still has the old attachment badge. Even an explicit continuation
    # from that tab must be rejected by the server before starting a new turn.
    with blocked.tab.expect_response(lambda r: r.url.endswith("/chats/"+cid+"/send")) as rejected:
        blocked.resume.click()
    assert rejected.value.status == 403
    expect(blocked.tab.get_by_text("자료와 메시지 전송 권한을 확인해 주세요.", exact=False)).to_be_visible()
    expect(blocked.tab.locator(".transcript article .markdown")).to_have_text(answer(blocked.number,1))
    for m in members[:-1]:
        m.source(1)
        m.resume.click()
    wait(lambda: sum(calls[2*count:])>=count-1)
    for m in members[:-1]:
        assert m.sends[-1][2]["resume_of"] == m.records[1][1]
        m.replay(m.sends[-1],409)
    flags[RESUME] = 1
    for m in members[:-1]:
        # The last visible delta can precede commit. The combined view is
        # available only after the saved continuation has been reloaded.
        m.tab.get_by_role("button",name="이어 쓴 답변 전체 보기",exact=True).click()
        joined = m.tab.get_by_role("dialog", name="이어 쓴 답변 전체 보기")
        expect(joined.locator(".markdown")).to_have_text(answer(m.number,1)+answer(m.number,2))
        joined.locator(".inline-citation").click()
        proof_dialog = m.tab.get_by_role("dialog",name="출처 원문")
        expect(proof_dialog).to_contain_text(proof(m.number,1))
        proof_dialog.get_by_role("button",name="원문 닫기").click()
        m.replay(m.sends[-1],409)
    for m in members:
        doc_ids = {r[2] for r in m.records}
        assert {r["id"] for r in m.account.get(LUNA+"/files").json()} == doc_ids
        for i,(cid,tid,sid) in enumerate(m.records):
            rows = m.account.get(LUNA+"/chats/"+cid).json()["turns"]
            assert len(rows) == 1 + (i==1 and m!=blocked)
            assert rows[0]["id"] == tid and rows[0]["answer"] == answer(m.number,i)
            assert m.account.get(LUNA+f"/files/{sid}/download").content == proof(m.number,i).encode()
            if len(rows)==2:
                assert rows[1]["status"]=="completed" and rows[1]["parent"]==tid
                assert rows[1]["answer"]==answer(m.number,2)
        with account.app.db() as db:
            for table, expected in (("chats",2), ("turns",2+(m!=blocked)), ("sources",2)):
                total = db.execute(f"SELECT count(*) FROM {table} WHERE owner=?",("@account-"+m.workspace,)).fetchone()[0]
                assert total == expected, (table,total,expected)
        assert len(m.downloads)==1
        assert all(f"actor{other.number} " not in m.tab.locator(".transcript").inner_text()
                   for other in members if other != m)
    def settled():
        with account.app.db() as db:
            return not db.execute("SELECT 1 FROM settings WHERE name LIKE 'usage.attempt.%'").fetchone()

    wait(settled)
    with account.app.db() as db:
        assert not db.execute("SELECT 1 FROM run_leases").fetchone()
        assert db.execute("SELECT count(*) FROM settings WHERE name LIKE 'first.send.%'").fetchone()[0] == 2*count
        usage = {account_id: tuple(map(int, totals)) for account_id, *totals in db.execute("""
            SELECT account_id, sum(calls), sum(total_tokens), sum(missing_usage)
            FROM galpi_model_usage GROUP BY account_id""")}
    # All second answers were interrupted before a usage report. Only members
    # with permission made a third call, with a distinct measured token total.
    assert usage == {m.workspace: (2+(m!=blocked), m.number+2+(m.number+4 if m!=blocked else 0), 1)
                     for m in members}
    print("PASS member totals (calls, tokens, unreported)", [usage[m.workspace] for m in members], flush=True)
    assert calls[:] == [1]*(3*count-1)+[0]
    print("PASS members",count,"cross-account 404s",denied,"chats",2*count,"turns",3*count-1,
          "provider calls",calls[:],"revoked source and resume denied",flush=True)
