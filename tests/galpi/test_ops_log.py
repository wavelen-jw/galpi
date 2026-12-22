import asyncio
import json
import os
import uuid
import pytest
from tests.core.test_indexing import dense, store
from galpi.ops_log import dashboard, DAY
from tests.galpi.test_website import site
from tests.galpi.test_accounts import browsers, register, SECOND


def test_access_and_minimization(browsers,monkeypatch):
    c=browsers()
    ops=c.web.ops
    ops.enabled=True
    assert c.get("/work/ops").status_code==403
    register(c)
    uid=c.headers["X-Galpi-Workspace"]
    assert c.get("/work/ops/data").status_code==403
    monkeypatch.setenv("GALPI_OPS_ADMINS",uid)
    assert c.get("/work/session").json()["operations"]
    other=browsers()
    register(other,SECOND)
    assert other.get("/work/ops").status_code==403
    url="/work/ops/event"
    data=dict(trace="a"*24,event="live.drop",pending=4,body="PRIVATE",queued="PRIVATE")
    assert c.post(url,json=data).status_code==204
    assert c.post(url,json=dict(data,event="PRIVATE")).status_code==400
    assert other.post(url,json=data,headers={"X-Galpi-Workspace":uid}).status_code==403
    assert c.post(url,json=dict(data,body="x"*2000)).status_code==413
    rows=list(ops.q.queue)
    assert "PRIVATE" not in str(rows) and SECOND not in str(rows)
    assert json.loads(rows[-1][-1])=={"pending":4}
    ops.q.maxsize=1
    ops.record("chat.timing")
    assert ops.dropped==1


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG")!="1",reason="isolated PostgreSQL")
def test_ops_db(browsers,monkeypatch):
    c=browsers()
    ops=c.web.ops
    ops.marker={"schema":"galpi_"+uuid.uuid4().hex}
    ops.enabled=True
    register(c)
    monkeypatch.setenv("GALPI_OPS_ADMINS",c.headers["X-Galpi-Workspace"])
    key="e"*24
    async def write():
        async with ops.running():
            ops.record("editor.save",trace=key,data={"count":1,"text":"PRIVATE"},ms=187)
            ops.record("editor.resume",trace=key,status=503,ms=200)
    asyncio.run(write())
    assert ops.failures==0
    r=c.get("/work/ops/data?trace="+key)
    assert r.status_code==200 and len(r.json()["rows"])==2
    assert "PRIVATE" not in r.text
    assert c.get("/work/ops/data?trace=bad").status_code==400
    assert "서비스 운영 현황" in c.get("/work/ops").text
    assert key in dashboard(r.json(),key,24)
    with ops.connect() as pg:
        pg.execute("UPDATE events SET stamp=stamp-%s",(31*DAY*1000,))
        ops.prune(pg)
        assert pg.execute("SELECT status FROM events").fetchall()==[(503,)]
        pg.execute("UPDATE events SET stamp=0")
        ops.prune(pg)
        assert pg.execute("SELECT count(*) FROM events").fetchone()[0]==0
        assert pg.execute("SELECT sum(n) FROM daily").fetchone()[0]>=2
        pg.execute("UPDATE daily SET day=0")
        ops.prune(pg)
        assert pg.execute("SELECT count(*) FROM daily").fetchone()[0]==0


def test_turn_trace(browsers,site):
    from tests.galpi.test_account_continuity import say, upload
    from tests.galpi.test_website import LUNA, _thread
    c=browsers()
    register(c)
    ops=c.web.ops
    ops.enabled=True
    doc=upload(c,LUNA,"PRIVATE_FILE_CONTENT")
    site.models[0].replies=["PRIVATE_ANSWER"]
    c.headers["X-Galpi-Trace"]="b"*24
    say(c,_thread(c),"luna","PRIVATE_QUESTION",files=[doc])
    rows=list(ops.q.queue)
    timing=next(r for r in rows if r[2]=="chat.timing")
    assert timing[1]=="b"*24 and json.loads(timing[-1])["attachments"]==1
    assert any(r[2]=="files.upload" for r in rows)
    assert "PRIVATE_" not in str(rows)


def test_ocr_and_diagnostics_without_originals(browsers, monkeypatch):
    from galpi.backend.ocr import ScanBudget
    from galpi.ops_log import current
    c = browsers()
    register(c)
    ops = c.web.ops
    ops.enabled = True
    trace = "f"*24
    token = current.set((ops,trace))
    try:
        scan = ScanBudget()
        monkeypatch.setattr(scan, "_read", lambda *_: "PRIVATE_RESULT")
        assert scan.read(b"PRIVATE", set()) == "PRIVATE_RESULT"
    finally:
        current.reset(token)
    item = {"event":"live.sdk", "trace":trace, "ack.p95":74, "cursorMissingMs":0,
            "render.count":-1, "detail":"PRIVATE", "queue.count":-5}
    assert c.post("/work/ops/event",json=item).status_code == 204
    rows = list(ops.q.queue)
    assert rows[-2][2] == "ocr.read" and rows[-1][2] == "browser.live.sdk"
    assert "PRIVATE" not in str(rows)
    assert json.loads(rows[-1][-1]) == {"ack.p95":74,"cursorMissingMs":0}


def test_vector_metrics(store, dense):
    from contextlib import closing
    from galpi.ops_log import Operations
    from galpi.core.indexing import HistoryIndex
    from tests.galpi.test_vector_queue import upload, drain
    store.ops = Operations(store, "test")
    store.ops.enabled = True
    with closing(HistoryIndex(store, recover=True)) as worker:
        drain(worker)
        sid = upload(store, "PRIVATE_FIRST\nPRIVATE_SECOND")
        worker.submit_file("self", sid)
        drain(worker)
        assert not worker.errors
    rows = list(store.ops.q.queue)
    assert "PRIVATE" not in str(rows)
    assert sum(json.loads(r[-1])["count"] for r in rows if r[2]=="index.batch") == 2


def test_daily_metrics(browsers, site):
    from tests.galpi.test_daily import enable, run, say, _thread, FIRST, SECONDARY, proposal, dump
    c = browsers()
    register(c)
    ops = c.web.ops
    ops.enabled = True
    enable(c, enabled=False)
    enable(c)
    say(c, _thread(c), "luna", FIRST)
    say(c, _thread(c), "luna", SECONDARY)
    site.models[1].replies = [dump(dict(items=[proposal()]))]
    assert run(c) == 1
    rows = list(ops.q.queue)
    assert any(r[2]=="memory.daily.done" for r in rows)
    assert FIRST not in str(rows) and SECONDARY not in str(rows)


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG")!="1",reason="isolated PostgreSQL")
def test_existing_schema_no_database_create(monkeypatch):
    from types import SimpleNamespace
    from galpi import pg_transfer
    from galpi.ops_log import Operations
    base = "galpi_" + uuid.uuid4().hex
    role = "ops_" + uuid.uuid4().hex
    connect = pg_transfer.postgres
    with connect() as pg:
        if not pg.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()[0]:
            pytest.skip("requires disposable cluster admin")
        pg.execute("CREATE ROLE " + role)
        pg.execute("CREATE SCHEMA " + base + "_ops AUTHORIZATION " + role)
    def restricted():
        db = connect()
        db.execute("SET ROLE " + role)
        return db
    monkeypatch.setattr(pg_transfer, "postgres", restricted)
    ops = Operations(SimpleNamespace(connections=SimpleNamespace(marker={"schema":base})), "test")
    with ops.connect() as pg:
        ops.record("chat.timing", ms=5)
        ops.flush(pg, [ops.q.get_nowait()])
    assert ops.report()["summary"][0][2] == 1
