"""Run explicitly under isolated_postgres.sh. No TCP, browser or live provider."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
import json
import multiprocessing
import os
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep
from unittest.mock import patch

from fastapi.testclient import TestClient

from galpi.backend.preview import ConversationArchive, new_access_codes
from galpi.backend.runtime import Luna
from galpi.backend import runs
from galpi.onedit.assets import Config
from galpi.website import Site, private
from scripts.galpi_eval_store import isolated_host, provision
from scripts.galpi_pg_failover_check import clone, pair, control
from tests.core.test_app import Recorder
from tests.galpi.test_accounts import register
from tests.galpi.test_application import action
from tests.galpi.test_sharing import upload
from tests.galpi.test_website import HOST, FRAME, STAMP, LUNA, _thread


def server(model, second=None, *, built=False):
    model.key = Luna.key
    if second is None:
        second = Recorder()
    second.key = "comparison/solar-mini-4-5-261203/fixture"
    # A browser loading dist must use its matching editor release. The headless
    # database lab still works without a kit or a web build.
    with nullcontext() if built else patch.object(Config, "assets", lambda self: (STAMP, {"/ai/editor/": b"editor"})):
        work = private(Path.cwd() / "work", model, second)
        return Site.members(None, work, ConversationArchive("archive.json", "access.json"))


def client(app, session=None):
    c = TestClient(app, base_url=HOST, headers={"Origin": HOST})
    if session:
        cookies, workspace = session
        c.cookies.update(cookies)
        c.headers["X-Galpi-Workspace"] = workspace
    return c


def worker(pipe, session, path, sid, stage):
    # Fresh ASGI process and connection pool. Block until the supervisor
    # kills us, so no cleanup or finalization can repair the checkpoint.
    calls = visible = 0

    def hold():
        pipe.send((calls, visible))
        pipe.recv()

    class Model(Recorder):
        async def stream(self, *args):
            nonlocal calls
            calls += 1
            if stage == "before" or (stage == "tool" and calls == 2):
                hold()
            async for item in super().stream(*args):
                yield item
                if item[0] == "delta" and stage != "done":
                    await asyncio.sleep(30)

    model = Model()
    if stage in ("tool", "citation"):
        model.replies.append(action("read", "r", source=sid, start=1, count=1))
    model.replies.append("확인 [S" if stage == "citation" else "저장된 답변")
    app = server(model)

    async def capture(scope, receive, send):
        async def observe(message):
            nonlocal visible
            body = message.get("body", b"")
            if body.startswith(b"data: "):
                event = json.loads(body[6:])
                if stage == "done" and event["type"] == "done":
                    hold()
                if event["type"] == "delta":
                    if stage == "first":
                        hold()
                    await send(message)
                    visible += len(event["value"])
                    if stage != "done":
                        hold()
                    return
            await send(message)
        await app(scope, receive, observe)

    c = client(capture, session)
    with TestClient(app.work):
        response = c.post(path + "/send", json=dict(text="확인", model="luna", approve=True,
                          files=[sid], use_attached=True, auto_tools=True))
    raise AssertionError((stage, response.status_code, calls))


def race(peers, session, path, request):
    gate = Barrier(2)
    times = []

    def submit(peer):
        app, _ = peer

        async def capture(scope, receive, send):
            async def observe(message):
                body = message.get("body", b"")
                if body.startswith(b"data: "):
                    times.append((json.loads(body[6:])["type"], monotonic()))
                await send(message)
            await app(scope, receive, observe)
        c = client(capture, session)
        try:
            gate.wait(timeout=5)
            return c.post(path + "/send", json=request).status_code
        finally:
            c.close()

    before = sum(len(m.inputs) for _, m in peers)
    start = monotonic()
    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(pool.map(submit, peers))
    assert statuses == [200, 409], statuses
    assert sum(len(m.inputs) for _, m in peers) == before + 1
    elapsed = {k: round(t-start, 3) for k, t in times if k in ("delta", "done")}
    assert "delta" in elapsed and "done" in elapsed
    print("resume" if "resume_of" in request else "send", statuses, "calls=1", elapsed)


def main():
    root = isolated_host()
    os.chdir(root)
    os.environ.update(CHATNEXT_EMBEDDING="lexical", GALPI_TOOL_BUNDLES="0",
                      GALPI_ONEDIT_HOST_ORIGIN=HOST, GALPI_ONEDIT_EDITOR_ORIGIN=FRAME)
    Path("dist").mkdir()
    Path("dist/index.html").write_text("test")
    config, codes = new_access_codes()
    Path("access.json").write_text(json.dumps(config))
    Path("archive.json").write_text("[]")
    provision(root / "work")
    writer, replica = root / "primary", root / "standby"
    with ExitStack() as stack:
        clone(stack, root, writer, standby=False)
        pair(stack, writer, replica)
        os.environ["PGHOST"] = f"{writer},{replica}"
        app = server(Recorder())
        c = client(app)
        stack.callback(c.close)
        c.invite = codes["invite"]
        register(c)
        session = dict(c.cookies), c.headers["X-Galpi-Workspace"]
        payload = "synthetic"
        sid = upload(c, "lab.txt", payload)
        url = LUNA + "/files/" + sid
        ctx = multiprocessing.get_context("spawn")
        for stage in ("first", "stop", "done", "revoke", "citation", "before", "tool"):
            path = _thread(c)
            parent, child = ctx.Pipe()
            proc = ctx.Process(target=worker, args=(child, session, path, sid, stage))
            proc.start()
            child.close()
            try:
                assert parent.poll(20), stage
                calls, sent = parent.recv()
                turn = c.get(path).json()["turns"][-1]
                tid = turn["id"]
                assert calls == (2 if stage in ("tool", "citation") else 1)
                if stage == "revoke":
                    c.put(url + "/permission", json={"enabled": False}).raise_for_status()
                if stage == "stop":
                    c.post(LUNA + "/runs/" + tid + "/stop").raise_for_status()
                if stage == "citation":
                    files = app.work.state.store.file_dir
                    offline = files.with_name("offline")
                    files.rename(offline)
                    assert c.get(url + "/download").status_code == 503
                    control(writer, "-m", "immediate", "stop")
            finally:
                start = monotonic()
                proc.kill()
                proc.join(5)
                parent.close()
            if stage == "citation":
                control(replica, "promote")
                print("promotion after kill", round(monotonic()-start, 3))
                offline.rename(files)
                assert c.get(url + "/download").content == payload.encode()
                app = server(Recorder())
                c = client(app, session)
                stack.callback(c.close)
                assert c.get(url + "/download").content == payload.encode()
            watch = runs.PeerWatch()
            reads = 0
            while True:
                runs.heartbeat(app.work.state.store, "stream-survivor", (), watch)
                row = c.get(path).json()["turns"][-1]
                if row["status"] != "running":
                    break
                assert monotonic()-start < 32
                until = monotonic()+1.95
                while monotonic() < until:
                    assert c.get(url + "/download").content == payload.encode()
                    reads += 1
                    sleep(.05)
            print(stage, row["status"], "seconds", round(monotonic()-start, 3),
                  "calls", calls, "sent", sent,
                  "saved", len(row["answer"]), "reads", reads, flush=True)
            assert row["answer"] == turn["answer"]
            assert len(row["answer"]) == (6 if stage == "first" else sent)
            if stage in ("first", "stop", "citation"):
                assert monotonic() - start < 18
            expected = {"done": "completed", "stop": "cancelled", "revoke": "cancelled"}.get(stage, "interrupted")
            assert row["status"] == expected
            request = dict(text="이어서 작성", parent=tid, resume_of=tid, files=[sid],
                           approve=True, model="luna", auto_tools=True, use_attached=True)
            if stage == "first":
                peers = []
                for _ in range(2):
                    model = Recorder()
                    web = server(model)
                    peers.append((web, model))
                race(peers, session, path, request)
                assert len(c.get(path).json()["turns"]) == 2
                empty = _thread(c)
                race(peers, session, empty, dict(text="확인", model="luna", approve=True))
                assert len(c.get(empty).json()["turns"]) == 1
            else:
                if stage == "citation":
                    ref = LUNA + "/turns/" + tid + "/references/1"
                    assert c.get(ref).is_success
                    c.put(url + "/permission", json={"enabled": False}).raise_for_status()
                    assert c.get(ref).status_code in (403, 404)
                    assert c.get(path).json()["turns"][-1]["answer"] == row["answer"]
                assert c.post(path + "/send", json=request).status_code in (403, 409)
                if stage == "revoke":
                    c.put(url + "/permission", json={"enabled": True}).raise_for_status()
                if stage == "citation":
                    payload = "new synthetic"
                    sid = upload(c, "after.txt", payload)
                    url = LUNA + "/files/" + sid


if __name__ == "__main__":
    main()
