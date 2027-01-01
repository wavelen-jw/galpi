"""Crash a web with in-flight attachments, then lose both webs during a writer outage."""
import asyncio
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import socket
from threading import Event, local
from time import monotonic

from fastapi.testclient import TestClient
from playwright.sync_api import expect

from galpi.backend import materials
from galpi.backend.objects import VOLUME_FILE
from scripts.galpi_pg_failover_check import control
from tests.core.test_app import Recorder
from tests.galpi.ha_members import Member, answer, bump, proof, wait_flag
from tests.galpi.ha_outage import switch
from tests.galpi.test_accounts import register
from tests.galpi.test_application import action
from tests.galpi.test_website import LUNA

UPLOAD, COMMITTED, CUT, REPORTED, ACCOUNTING, PUBLISHED, CHANGED, READS, CHECKOUT = range(9)
TAIL = " 이어진 답변"
TOKENS = dict(input_tokens=11, output_tokens=3, total_tokens=14)


def original_bytes(member):
    text = proof(member, 0).encode()
    # Exercise the streaming path and an incomplete last chunk, while keeping
    # the short searchable passage identical across all five members.
    return (text+b"\n").ljust(256*1024+23, b" ") if member == 0 else text


def setup(ctx, stage):
    flags = ctx.Array("i", 9)
    flags[CHECKOUT] = int(stage == "checkout")
    return flags, ctx.Array("i", 4), ctx.Array("c", 32)


class StorageModel(Recorder):
    def __init__(self, state):
        super().__init__()
        self.flags, self.calls, self.document = state

    async def stream(self, inputs, *args):
        packet = json.dumps(inputs, ensure_ascii=False)
        actor, = set(re.findall(r"actor(\d+)", packet))
        n = int(actor)
        bump(self.calls, n)
        assert set(re.findall(r"paper(\d+)", packet)) == {actor}
        if n == 2:
            if self.calls[n] == 1:
                command = action("read", "one", source=self.document.value.decode(), start=1, count=1)
                yield "response", dict(status="completed", usage=TOKENS, output=[command])
                return
            assert any(row.get("type") == "function_call_output" for row in inputs)
            await asyncio.sleep(120)
            raise AssertionError("expected death before the first text")
        text = answer(n, 0)
        if n == 1 and self.calls[n] == 2:
            text += TAIL
        yield "delta", text
        if n == 1 and self.calls[n] == 1:
            await asyncio.sleep(120)
            raise AssertionError("expected death during first text")
        if n == 3:
            await wait_flag(self.flags, REPORTED)
        yield "response", dict(status="completed", usage=TOKENS, output=[dict(type="message",
            role="assistant", content=[dict(type="output_text", text=text, annotations=[])])])


def disrupt(app, state, index):
    flags, _, _ = state
    record = app.ops.record
    if index == 0:
        # This patch lives only in the disposable child. Hold a single
        # synthetic upload after rename+fsync, before the DB commit.
        original = materials.staged

        @contextmanager
        def pause_publish(path, data):
            with original(path, data) as publish:
                def installed():
                    publish()
                    if data == original_bytes(4):
                        flags[PUBLISHED] = 1
                        Event().wait(90)
                        raise AssertionError("expected exit before metadata commit")
                yield installed

        materials.staged = pause_publish

    if index == 2 and flags[CHECKOUT]:
        # Stop the receiving worker inside checkout, before it can observe an
        # error. Unrelated requests, heartbeats and peer recovery run normally.
        scope = local()
        attempts = app.usage.attempts
        finish, connect = attempts.complete, app.usage.store.db

        def accounting(token, usage):
            scope.reporting = True
            try:
                finish(token, usage)
            finally:
                scope.reporting = False

        @contextmanager
        def checkout():
            if flags[REPORTED] and getattr(scope, "reporting", False):
                flags[ACCOUNTING] = 1
                Event().wait(90)
                raise AssertionError("expected exit during usage checkout")
            with connect() as db:
                yield db

        attempts.complete = accounting
        app.usage.store.db = checkout

    def observe(event, *args, **kwargs):
        record(event, *args, **kwargs)
        if event == "model.usage.deferred" and not flags[CHECKOUT]:
            flags[ACCOUNTING] = 1

    app.ops.record = observe

    async def web(scope, receive, send):
        path = scope["path"]
        started = False

        async def wire(message):
            nonlocal started
            if index == 0 and path.endswith("/files") and scope["method"] == "POST" and flags[UPLOAD]:
                if message["type"] == "http.response.start" and message["status"] == 200:
                    flags[COMMITTED] = 1
                    await asyncio.sleep(90)
            if path.endswith("/download") and message.get("body") and not started:
                started = True
                bump(flags, READS)
                if index == 2 and not flags[CHANGED]:
                    flags[CHANGED] = 1
                    message = dict(message, body=b"x"+message["body"][1:])
            if index == 0 and path.endswith("/download") and message.get("body") and not flags[CUT]:
                await send(dict(type="http.response.body", body=message["body"][:4], more_body=True))
                flags[CUT] = 1
                await asyncio.sleep(90)
                return
            await send(message)
        await app(scope, receive, wire)
    return web


def run(stack, browser, host, account, state, writer, replica, launch, first, kill):
    flags, calls, document = state
    store = account.app.work.state.store
    folder = store.file_dir
    assert folder == Path.cwd() / "work/files" and folder.parent.parent == writer.parent
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    standby = launch(1, port)
    second = f"https://127.0.0.1:{port}"

    @contextmanager
    def detach():
        hidden = folder.with_name("offline")
        folder.rename(hidden)
        try:
            yield
            assert not folder.exists(), "web created a replacement directory"
        finally:
            hidden.rename(folder)

    def member(i):
        client = TestClient(account.app, base_url=host, headers={"Origin":host})
        stack.callback(client.close)
        client.invite = account.invite
        register(client, f"storage{i}@example.org")
        return Member(browser, host, client, i)

    done, partial, tool, upload = members = [member(i) for i in range(4)]
    peer = Member(browser, second, upload.account, 3)
    publishing = member(4)
    peer.expect_health(True)

    def wait(check, seconds=15):
        limit = monotonic()+seconds
        while not check():
            assert monotonic() < limit, (flags[:], calls[:])
            done.tab.wait_for_timeout(50)

    def article(m):
        return m.tab.locator(".transcript article .markdown").last

    def pick(m):
        m.tab.locator('input[type=file][multiple]').first.set_input_files(
            dict(name="case0.txt", mimeType="text/plain", buffer=original_bytes(m.number)))

    def sources():
        with account.app.db() as db:
            return list(db.execute("SELECT id,owner,hash,version,approved FROM sources ORDER BY rowid"))

    def turns(m):
        with account.app.db() as db:
            return list(db.execute("""SELECT id,status,answer,attachments,question FROM turns
                                      WHERE owner=? ORDER BY rowid""", ("@account-"+m.workspace,)))

    def usage():
        with account.app.db() as db:
            rows = db.execute("""SELECT account_id,sum(calls),sum(total_tokens),sum(missing_usage)
                                  FROM galpi_model_usage GROUP BY account_id""")
            totals = {r[0]:tuple(map(int,r[1:])) for r in rows}
        return [totals.get(m.workspace,(0,0,0)) for m in members]

    def verify_files(snapshot, owners):
        assert sources() == snapshot
        assert len(snapshot) == len({r[1] for r in snapshot}) == len(owners)
        for m in owners:
            row, = [r for r in snapshot if r[1] == "@account-"+m.workspace]
            original = original_bytes(m.number)
            assert row[2:] == (sha256(original).hexdigest(),1,1)
            assert (folder / row[2]).read_bytes() == original
            for t in turns(m):
                assert json.loads(t[3]) == [row[0]]
        assert {p.name for p in folder.iterdir() if p.is_file()} == {VOLUME_FILE, *(r[2] for r in snapshot)}
        assert not list((folder/".pending").glob("write-*"))

    for m in members[:3]:
        pick(m)
        expect(m.tab.locator(".uploads .upload").filter(has_text="case0.txt")).to_be_visible()
        m.message.fill(f"actor{m.number} 단계 0 첨부 확인")
    document.value = tool.account.get(LUNA+"/files").json()[0]["id"].encode()
    done.send()
    expect(article(done).locator(".inline-citation")).to_be_visible(timeout=15000)
    done.snapshot(0)
    done.source(0)
    completed = turns(done)
    partial.send()
    expect(article(partial)).to_have_text(answer(1,0), timeout=15000)
    assert turns(partial)[0][2] == article(partial).inner_text()
    tool.send()
    wait(lambda: calls[2] == 2)
    flags[UPLOAD] = 1
    pick(upload)
    wait(lambda: flags[COMMITTED])
    snapshot = sources()
    verify_files(snapshot, members)
    get = done.tab.get_by_role("button", name="case0.txt · 원본 다운로드")
    get.click()
    wait(lambda: flags[CUT])
    pick(publishing)
    wait(lambda: flags[PUBLISHED])
    pending_data = original_bytes(4)
    assert (folder / sha256(pending_data).hexdigest()).read_bytes() == pending_data
    assert sources() == snapshot
    assert calls[:] == [1,1,2,0]
    start = monotonic()
    with detach():
        first.kill()
        kill(first)
        assert not done.downloads
        expect(upload.tab.locator(".uploads .failed")).to_be_visible()
        expect(publishing.tab.locator(".uploads .failed")).to_be_visible()
        assert standby.is_alive()
        peer.expect_health(False)
        with peer.tab.expect_response(lambda r: r.url.endswith("/files") and r.request.method=="POST") as result:
            pick(peer)
        status = result.value.status
        failure = peer.tab.locator(".uploads .failed")
        expect(failure).to_contain_text("첨부 저장소")
        folder.mkdir(mode=0o700)
        try:
            with peer.tab.expect_response(lambda r: r.url.endswith("/files") and r.request.method=="POST") as event:
                peer.tab.get_by_role("button", name="다시 시도", exact=True).click()
            assert event.value.status == 503 and not list(folder.iterdir())
            expect(failure).to_contain_text("첨부 저장소")
        finally:
            folder.rename(folder.with_name("unmounted"))
        assert sources() == snapshot and turns(done) == completed
        assert done.account.get(LUNA+"/files/"+done.records[0][2]+"/download").status_code == 503
        print("detach + web death: upload status",status,"sources",len(snapshot),
              "turns",sum(len(turns(m)) for m in members),"calls",calls[:],flush=True)
    replacement = launch(2)
    peer.expect_health(True)
    print("PASS storage detach and recovery, live 200, ready 200/503/200", flush=True)
    wait(lambda: len(done.downloads) == 1, 20)
    assert flags[CHANGED] and flags[READS] == 3
    assert done.downloads[0].path().read_bytes() == original_bytes(0)
    print("PASS truncated, same-size wrong body, verified download bytes",len(original_bytes(0)),
          "received bodies",flags[READS], flush=True)
    # The upload was committed but its object is missing after the storage
    # switch. Both tabs still own the same bytes and explicit retry action.
    key = sha256(original_bytes(3)).hexdigest()
    lost = folder / key
    lost.rename(folder.parent/"saved-copy")
    for m in (peer,upload,publishing):
        m.tab.get_by_role("button",name="다시 시도",exact=True).click()
    for m in (peer,upload,publishing):
        expect(m.tab.locator(".uploads .failed")).to_have_count(0)
        expect(m.tab.locator(".uploads .upload").filter(has_text="case0.txt")).to_be_visible()
    assert not turns(upload)
    assert not publishing.sends and not turns(publishing)
    assert sources()[:-1] == snapshot
    snapshot = sources()
    owners = [*members,publishing]
    verify_files(snapshot, owners)
    print("PASS publication interrupted before DB commit, one stored edition after retry",flush=True)
    expect(partial.resume).to_be_enabled(timeout=24000)
    assert article(partial).inner_text() == turns(partial)[0][2] == answer(1,0)
    print("PASS preserved one file per owner, one download, upload acknowledgement loss,",
          "partial checked after death s", round(monotonic()-start,3), flush=True)
    assert turns(partial)[0][1] == "interrupted" and calls[:] == [1,1,2,0]
    partial.resume.click()
    expect(article(partial)).to_have_text(TAIL.strip(), timeout=15000)
    partial.tab.get_by_role("button",name="이어 쓴 답변 전체 보기",exact=True).click()
    combined = partial.tab.get_by_role("dialog", name="이어 쓴 답변 전체 보기").locator(".markdown")
    assert combined.inner_text() == answer(1,0)+TAIL
    assert [t[2] for t in turns(partial)] == [answer(1,0),TAIL]
    print("PASS partial and combined visible characters", len(answer(1,0)), len(combined.inner_text()),
          "stored", [len(t[2]) for t in turns(partial)], flush=True)
    wait(lambda: turns(tool)[0][1]=="interrupted", 28)
    assert not turns(tool)[0][2] and not tool.resume.count()
    assert calls[:] == [1,2,2,0]
    expected = [(1,14,0),(2,14,1),(2,14,1),(0,0,0)]
    done.tab.wait_for_timeout(2500)
    after_crash = usage()
    print("after first web death calls",calls[:],"usage (calls,tokens,missing)",after_crash,flush=True)
    assert after_crash == expected
    assert turns(done) == completed
    for m in members[:3]:
        assert len(m.sends) == (2 if m is partial else 1)
    done.source(0)
    # Same length, different bytes. Neither a full download nor model input
    # may accept these bytes. A fresh user selection can repair the same ID.
    lost.write_bytes(b"x" * lost.stat().st_size)
    upload.message.fill("actor3 첨부 확인")
    with upload.tab.expect_response(lambda r: r.url.endswith("/send")) as admission:
        upload.send()
    assert admission.value.status == 503 and not turns(upload) and calls[3] == 0
    with peer.tab.expect_response(lambda r: r.url.endswith("/files") and r.request.method=="POST") as repaired:
        pick(peer)
    assert repaired.value.status == 200
    verify_files(snapshot, owners)
    expect(article(upload)).to_have_text(answer(3,0), timeout=15000)
    assert len(upload.sends) >= 2 and all(r == upload.sends[0] for r in upload.sends)
    print("PASS repaired missing and changed bytes without new versions; first question attempts",
          len(upload.sends), "calls",calls[3], flush=True)
    assert calls[:] == [1,2,2,1]
    persisted = [turns(m) for m in members]
    assert persisted[3][0][1] == "running"
    with detach():
        control(writer, "-m", "immediate", "stop")
        flags[REPORTED] = 1
        wait(lambda: flags[ACCOUNTING], 28)
        assert len([p for p in (store.root / ".usage-pending").iterdir() if p.is_file()]) == 1
        start = monotonic()
        assert standby.is_alive() and replacement.is_alive()
        peer.expect_health(False)
        standby.kill()
        replacement.kill()
        kill(standby)
        kill(replacement)
        stage = "checkout" if flags[CHECKOUT] else "deferred"
        print("both webs stopped during usage", stage, "s", round(monotonic()-start,3), flush=True)
        switch(writer, replica)
        assert [turns(m) for m in members] == persisted
        assert sources() == snapshot
    launch(3)
    verify_files(snapshot, owners)
    # Both fresh workers attempt recovery from the same database.
    launch(4, port)
    expect(upload.resume).to_be_enabled(timeout=32000)
    assert article(upload).inner_text() == answer(3,0)
    assert turns(upload)[0][1] == "interrupted"
    assert turns(upload)[0][2:] == persisted[3][0][2:]
    assert [turns(m) for m in members[:3]] == persisted[:3]
    expected[3] = (1,14,0)
    done.tab.wait_for_timeout(3000)
    print("after DB promotion and two restarts actual calls",calls[:],"monthly",usage(),flush=True)
    assert calls[:] == [1,2,2,1] and len(done.downloads)==1
    with account.app.db() as db:
        counts = [db.execute("SELECT count(*) FROM "+table).fetchone()[0]
                  for table in ("sources","chats","turns","run_leases")]
        assert counts == [5,4,5,0]
        assert db.execute("SELECT sum(calls) FROM galpi_model_usage").fetchone()[0] == sum(calls)
        assert db.execute("SELECT count(*) FROM settings WHERE name LIKE 'first.send.%'").fetchone()[0]==4
        assert not db.execute("SELECT 1 FROM settings WHERE name LIKE 'usage.attempt.%'").fetchone()
    assert not any(p.is_file() for p in (store.root / ".usage-pending").glob("*"))
    assert usage() == expected
    assert status == 503
    for m in members[1:]:
        chat, = m.account.get(LUNA+"/chats").json()
        first_turn = turns(m)[0]
        m.records.append((chat["id"], first_turn[0], json.loads(first_turn[3])[0]))
    denied = sum(m.deny_others(members, 0) for m in members)
    assert denied == 48
    done.source(0)
    sid = done.records[0][2]
    done.account.put(LUNA+f"/files/{sid}/permission",json={"enabled":False}).raise_for_status()
    done.source(0, False)
    assert article(done).inner_text() == completed[0][2]
    with done.tab.expect_download() as event:
        get.click()
    assert event.value.path().read_bytes() == original_bytes(0)
    assert len(done.downloads)==2 and calls[:]==[1,2,2,1] and usage()==expected
    print("PASS cross-member denials",denied,"citation 200 then 404, owner download unchanged",flush=True)
    print("PASS storage",counts,"no duplicate calls, lost receipts or incomplete downloads",flush=True)
