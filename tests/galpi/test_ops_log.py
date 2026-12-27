import asyncio
import json
import os
import uuid
import pytest
from tests.core.test_indexing import dense, store
from galpi.ops_log import dashboard, DAY
from tests.galpi.test_website import FRAME, site
from tests.galpi.test_accounts import browsers, register, SECOND
from tests.galpi.test_teams import panel_host


def test_live_room_stage_times_are_anonymous(panel_host):
    host = panel_host
    ops = host.a.web.ops
    ops.enabled = True
    host.failures["rejection"] = "OPEN_INVALID_XML"
    assert host.join(host.a, "PRIVATE-FAIL").status_code == 422
    assert not host.link._starting
    del host.failures["rejection"]
    assert host.join(host.a, "PRIVATE-A").is_success
    assert host.join(host.b, "PRIVATE-B").is_success
    assert not host.link._starting
    rows = [r for r in ops.q.queue if r[2].startswith("live.room.")]
    assert [r[2:4] for r in rows] == [
        ("live.room.failure", 422), ("live.room.new", 200), ("live.room.existing", 200)]
    times = json.loads(rows[1][-1])
    assert set(times) == {"reservationMs", "sourceMs", "roomMs", "engineMs", "statusMs"}
    assert all(0 <= v <= rows[1][4] for v in times.values())
    assert not json.loads(rows[-1][-1])
    assert not any(v in str(rows) for v in ("PRIVATE", host.room, "owner-key", "OPEN_INVALID_XML"))


def test_editor_asset_errors_are_content_free(panel_host, monkeypatch):
    c, link = panel_host.a, panel_host.link
    ops = c.web.ops
    ops.enabled = True
    supplied = "a" * 24
    c.headers["X-Galpi-Trace"] = supplied
    editor = c.web.work.state.onedit
    personal = "/ai/editor/assets/PRIVATE.js"
    editor.assets[personal] = b"PRIVATE_CONTENT"
    denied = c.get(FRAME + personal)
    assert denied.status_code == 403 and "x-galpi-trace" not in denied.headers
    assert denied.headers["cache-control"] == "no-store"
    assert c.get(FRAME + personal + "?token=PRIVATE").status_code == 404
    assert c.post(FRAME + "/galpi-connect").status_code == 403
    monkeypatch.setattr(editor, "has_asset_grant", lambda cookie: True)
    allowed = c.get(FRAME + personal)
    assert allowed.status_code == 200 and allowed.content == b"PRIVATE_CONTENT"
    assert "x-galpi-trace" not in allowed.headers

    # The test transport returns the same HTML for any key ending in index.html.
    key = "assets/PRIVATE/index.html"
    url = FRAME + "/ai/live/" + key + "?token=PRIVATE"
    link.inventory[key] = link.inventory["index.html"]
    assert c.get(url).status_code == 200
    link.inventory[key] = "0" * 64
    assert c.get(url).status_code == 502
    link.inventory.clear()
    assert c.get(url).status_code == 503
    assert c.post(FRAME + "/link/open").status_code in (403, 422)
    ops.enabled = False
    assert c.get(url).status_code == 503
    rows = list(ops.q.queue)
    assert [r[2:4] for r in rows] == [
        ("editor.asset.GET", 403), ("live.asset.GET", 502), ("live.asset.GET", 503)]
    assert all(r[1] != supplied and json.loads(r[-1]) == {} for r in rows)
    assert "PRIVATE" not in str(rows) and "/ai/" not in str(rows)


def test_browser_editor_asset_status_and_retry(browsers):
    c = browsers()
    register(c)
    ops = c.web.ops
    ops.enabled = True
    url = "/work/ops/event"
    item = dict(event="editor.asset", trace="b"*24, path="PRIVATE", queued=9)
    assert c.post(url, json=item).status_code == 400
    for status in (403, 500, 505, "502", 502.0, True):
        assert c.post(url, json=dict(item, assetStatus=status)).status_code == 400
    for retry in (True, -1, 2, "1", 1.0):
        assert c.post(url, json=dict(item, assetStatus=502, retry=retry)).status_code == 400
    for status, retry in [(502, 0), (503, 1), (504, 0)]:
        assert c.post(url, json=dict(item, assetStatus=status, retry=retry)).status_code == 204
        row = list(ops.q.queue)[-1]
        assert row[2:4] == ("browser.editor.asset", status)
        assert json.loads(row[-1]) == {"assetStatus": status, "retry": retry}
    assert c.post(url, json=dict(item, event="live.drop", assetStatus=504, retry=1)).status_code == 204
    rows = list(ops.q.queue)
    assert len(rows) == 4 and "PRIVATE" not in str(rows)
    assert rows[-1][2:4] == ("browser.live.drop", 503)
    assert json.loads(rows[-1][-1]) == {"queued": 9}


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
            ops.record("files.upload",data={"bytes":1024})
            ops.record("index.batch",data={"count":4,"reused":6})
            ops.record("browser.live.sdk",data={"participantsMax":4,"ack.max":250,"cursorMissingMs":0})
            ops.record("browser.live.sdk",data={"participantsMax":2,"receiveToFrame.max":300,"ack.max":False})
            ops.record("editor.save",trace=key,data={"count":1,"text":"PRIVATE"},ms=187)
            ops.record("editor.resume",trace=key,status=503,ms=200)
            ops.record("chat.timing",model="solar",ms=2000,data={"firstTextMs":200,"inputTokens":300,
                "outputTokens":70,"calls":2,"prepMs":150,"vectorMs":50,"modelMs":1800})
            ops.record("chat.timing",model="solar",ms=4000,data={"firstTextMs":400})
            ops.record("chat.timing",model="solar",status=499,ms=99000)
            ops.record("chat.timing",model="luna",status=500,ms=1000)
    asyncio.run(write())
    assert ops.failures==0
    r=c.get("/work/ops/data?trace="+key)
    assert r.status_code==200 and len(r.json()["rows"])==2
    assert "PRIVATE" not in r.text
    assert r.json()["chat"]==[["luna",0,1,0,None,None,None],["solar",2,0,1,300,3000,3900]]
    assert r.json()["usage"][1]==["solar",150,50,1800,2,300,70,None,1,3]
    assert r.json()["telemetry"]==dict(bytes=1024,blocks=4,reused=6,peers=4,ack=250,missing=0,render=300)
    assert [row[3] for row in r.json()["slow"]]==[4000,2000]
    assert any(row[2]=="auth.register.signup" for row in r.json()["auth"])
    assert c.get("/work/ops/data?trace=bad").status_code==400
    assert "서비스 운영 현황" in c.get("/work/ops").text
    assert key in dashboard(r.json(),key,24)
    with ops.connect() as pg:
        pg.execute("UPDATE events SET stamp=stamp-%s",(31*DAY*1000,))
        ops.prune(pg)
        assert pg.execute("SELECT status FROM events ORDER BY status").fetchall()==[(499,),(500,),(503,)]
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


def test_auth_stages(browsers,monkeypatch):
    from tests.galpi.test_email_login import BASE, EMAIL, enable, verify
    import time
    c=browsers()
    mail=enable(c)
    ops=c.web.ops
    ops.enabled=True
    args=verify(c,EMAIL,mail)
    assert c.post(BASE+"complete",json=dict(args,name="시험",code=c.invite)).is_success
    assert c.post(BASE+"send-code",json=dict(email=EMAIL)).status_code==429
    now=time.time()
    monkeypatch.setattr(time,"time",lambda:now+80)
    assert c.post(BASE+"complete",json=verify(c,EMAIL,mail)).is_success
    rows=list(ops.q.queue)
    assert EMAIL not in str(rows) and args["challenge"] not in str(rows)
    assert [r[2] for r in rows if r[2].startswith("auth.")]==[
        "auth.send-code.new","auth.verify-code.ok","auth.verify-code.otp","auth.complete.signup",
        "auth.send-code.limited","auth.send-code.member","auth.verify-code.ok","auth.verify-code.otp",
        "auth.complete.login"]


def test_alert_mail(browsers, monkeypatch):
    from tests.galpi.test_email_login import BASE, EMAIL, enable, verify
    from galpi.ops_alerts import Alerts
    c=browsers()
    mail=enable(c)
    args=verify(c,EMAIL,mail)
    assert c.post(BASE+"complete",json=dict(args,name="시험",code=c.invite)).is_success
    uid=c.get("/work/session").json()["workspace"]
    monkeypatch.setenv("GALPI_OPS_ADMINS",uid)
    sent=[]
    mail.sender="service@example.org"
    mail.send=lambda msg,to: sent.append((msg,to))
    ops=c.web.ops
    ops.enabled=True
    alerts=ops.alerts=Alerts(c.web.accounts)
    for _ in range(25):
        ops.record("browser.live.drop",status=503)
        ops.record("chat.timing",status=499)
    for _ in range(2):
        ops.record("chat.timing",status=500)
    assert not alerts.samples["server"] and len(alerts.samples["chat"])==2
    assert not sent
    for _ in range(10):
        ops.record("chat.timing",status=500,data={"input":"PRIVATE"})
        ops.record("error.editor_save_verify",status=409)
        ops.record("chat.timing",data={"firstTextMs":30000})
    alerts.pool.shutdown()
    assert len(sent)==3
    for msg,to in sent:
        assert to == EMAIL and msg["To"]==EMAIL
        assert "PRIVATE" not in msg.get_content() and uid not in msg.get_content()
    monkeypatch.setenv("GALPI_OPS_ADMINS","unknown")
    alerts.deliver("server")
    assert len(sent)==3 and "발송 실패" in alerts.last
