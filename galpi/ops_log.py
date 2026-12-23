"""Content-free operational diagnostics. Never enqueue requests, bodies or exceptions."""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
import hashlib
from pathlib import Path
import json
import math
import os
import queue
import re
import secrets
import threading
import time
from . import __version__

current: ContextVar[tuple["Operations", str] | None] = ContextVar("galpi_operations", default=None)
BROWSER = {"live.sdk","editor.sdk","editor.open", "editor.closed", "editor.resume", "live.enter", "live.sync", "live.drop", "live.slow", "chat.paint"}
FIELDS = set("""totalMs admissionMs firstTextMs setupMs contextMs memoryReadMs profileMs vectorMs
documentsMs vectorQueueMs vectorEncodeMs vectorReused vectorCold vectorMajorFaults historyMs
searchMs prepMs calls interruptedCalls modelMs modelFirstTextMs terminalWaitMs streamCloseMs
toolsMs postMs commitMs detached inputTokens outputTokens reasoningTokens attachments skills
reused bytes count pages failed peers pending queued awaitingAck receiving parked reviewRequired
recoveryPending hidden dirty durationMs version""".split())
FIELDS.update("participantsMax cursorMissingMs reconnects holds conflicts failures loadSlow renderSlow queueSlow ackSlow receiveSlow disconnects".split())
FIELDS.update(f"{key}.{stat}" for key in ("load","render","queue","ack","receiveToFrame")
              for stat in ("count","p50","p95","max"))
ACTIONS = set("""login register session recover sidebar send chats stop restore files download permission
memories personalize teams members invite-link redeem-link bind binding ai docs versions comments
live join open save leave end approve apply review preview checkpoint checkpoint-start checkpoint-open
renew close bind-chat plan commit discard operation lookup workspace workspaces upload move
delete share edit rollback publish confirm export import drafts""".split())
TRACE = re.compile("[0-9a-f]{24}")
DAY = 86400


def numbers(data):
    return {k:v for k,v in data.items() if k in FIELDS and
            (type(v) is bool or (type(v) in (float,int) and 0 <= v <= 10**12 and math.isfinite(v)))}


def emit(event, **kw):
    ctx = current.get()
    if ctx:
        sink, trace = ctx
        sink.record(event, trace=trace, **kw)


class Operations:
    def __init__(self, store, release):
        self.marker = getattr(store.connections, "marker", None)
        self.enabled = bool(self.marker) and os.getenv("GALPI_OPS", "1") != "0"
        self.build = __version__ + "/" + str(release)[:16]
        try:
            stamp = Path("dist/onedit.json").read_bytes()
            if hashlib.sha256(stamp).hexdigest() == release:
                version = json.loads(stamp)["version"]
                if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
                    self.build += "/onedit-" + version
        except (KeyError, ValueError, TypeError, OSError):
            pass
        rev = os.getenv("GALPI_BUILD_SHA","")
        if re.fullmatch("[0-9a-f]{7,40}",rev):
            self.build += "/" + rev[:10]
        self.q = queue.Queue(maxsize=5000)
        self.stop = threading.Event()
        self.dropped = self.failures = 0
        self.ready = False

    def connect(self):
        from .pg_transfer import postgres, ident
        if self.marker is None:
            raise RuntimeError("PostgreSQL required")
        pg = postgres()
        try:
            name = self.marker["schema"] + "_ops"
            schema = ident(name)
            pg.execute("SET statement_timeout='3s'")
            pg.execute("SET lock_timeout='1s'")
            # Even CREATE SCHEMA IF NOT EXISTS requires database-wide CREATE.
            if not self.ready and not pg.execute(
                "SELECT 1 FROM pg_namespace WHERE nspname=%s", (name,)
            ).fetchone():
                # Validated schema identifier or constant projection with bound filters.
                # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                pg.execute("CREATE SCHEMA IF NOT EXISTS " + schema)
            # Validated schema identifier or constant projection with bound filters.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            pg.execute("SET search_path=" + schema + ",pg_temp")
            if not self.ready:
                pg.execute("""CREATE TABLE IF NOT EXISTS events(
                  stamp bigint NOT NULL, trace text NOT NULL, event text NOT NULL,
                  status int NOT NULL, ms real NOT NULL, model text NOT NULL,
                  build text NOT NULL, metrics jsonb NOT NULL);
                  CREATE INDEX IF NOT EXISTS ops_time ON events(stamp DESC);
                  CREATE INDEX IF NOT EXISTS ops_trace ON events(trace);
                  CREATE TABLE IF NOT EXISTS daily(
                    day bigint, event text, model text, build text, n bigint, errors bigint,
                    total double precision, PRIMARY KEY(day,event,model,build))""")
            pg.commit()
            self.ready = True
            return pg
        except Exception:
            pg.close()
            raise

    def record(self,event,*,trace="",status=200,ms:float=0,model="",data=None):
        if not self.enabled:
            return
        try:
            row = (int(time.time()*1000),trace or secrets.token_hex(12),event,status,
                   round(ms,1),model if model in ("solar","luna","inkling") else "",
                   self.build,json.dumps(numbers(data or {}),allow_nan=False))
            self.q.put_nowait(row)
        except (queue.Full,ValueError,TypeError,OverflowError):
            self.dropped += 1

    def flush(self,pg,batch):
        daily = {}
        for t, _, event, status, ms, model, build, _ in batch:
            counts = daily.setdefault((t//86400000, event, model, build), [0, 0, 0.0])
            counts[0] += 1
            counts[1] += int(status >= 400)
            counts[2] += ms
        with pg.transaction(), pg.cursor() as c:
            c.executemany("INSERT INTO events VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb)",batch)
            c.executemany("""INSERT INTO daily VALUES(%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(day,event,model,build) DO UPDATE SET n=daily.n+excluded.n,
                errors=daily.errors+excluded.errors,total=daily.total+excluded.total""",
                [(*key, *daily[key]) for key in sorted(daily)])

    def prune(self,pg):
        now = int(time.time()*1000)
        with pg.transaction():
            pg.execute("""DELETE FROM events WHERE stamp < %s AND
                       (status<400 OR stamp < %s)""",(now-30*DAY*1000,now-90*DAY*1000))
            pg.execute("DELETE FROM daily WHERE day < %s",(now//86400000-365,))

    def worker(self):
        pg = None
        maintenance = 0.0
        while not self.stop.is_set() or not self.q.empty():
            batch = []
            try:
                if pg is None:
                    pg = self.connect()
                if time.monotonic() >= maintenance:
                    self.prune(pg)
                    maintenance = time.monotonic()+3600
                deadline = time.monotonic()+5
                while len(batch)<100:
                    try:
                        wait = 0 if self.stop.is_set() else min(.25,max(0,deadline-time.monotonic()))
                        batch.append(self.q.get(timeout=wait))
                    except queue.Empty:
                        if self.stop.is_set() or time.monotonic()>=deadline:
                            break
                if batch:
                    self.flush(pg,batch)
            except Exception:
                self.failures += 1
                self.dropped += len(batch)
                if pg is not None:
                    pg.close()
                    pg = None
                if self.stop.wait(5):
                    break
        if pg is not None:
            pg.close()

    @asynccontextmanager
    async def running(self):
        if not self.enabled:
            yield
            return
        self.stop.clear()
        thread = threading.Thread(target=self.worker,daemon=True,name="galpi-ops")
        thread.start()
        try:
            yield
        finally:
            self.stop.set()
            await asyncio.to_thread(thread.join,5)

    async def observe(self,app,scope,receive,send):
        path = scope["path"]
        parts = path.split("/")
        action = next((v for v in reversed(parts) if v in ACTIONS),"other")
        area = next((v for v in parts if v in ("account","onedit","teams","files","memories","chats","workspaces")),"web")
        trace = secrets.token_hex(12)
        if area in ("onedit","teams","chats"):
            supplied = dict(scope["headers"]).get(b"x-galpi-trace",b"").decode("latin1")
            if TRACE.fullmatch(supplied):
                trace = supplied
        start = time.monotonic()
        status = 500
        async def outgoing(msg):
            nonlocal status
            if msg["type"]=="http.response.start":
                status = msg["status"]
                msg = dict(msg,headers=[*msg.get("headers",[]),(b"x-galpi-trace",trace.encode())])
            await send(msg)
        token = current.set((self,trace))
        try:
            return await app(scope,receive,outgoing)
        finally:
            current.reset(token)
            method = scope.get("method")
            if method in ("GET","POST","PUT","DELETE","PATCH") and (
                method!="GET" or status>=400 or action in ("open","download","files","memories")
            ):
                self.record(area+"."+action+"."+method,trace=trace,status=status,
                            ms=(time.monotonic()-start)*1000,model=parts[2] if len(parts)>2 else "")

    def admin(self,uid):
        return bool(self.enabled and uid and uid in os.getenv("GALPI_OPS_ADMINS","").split(","))

    def report(self,trace="",hours=24):
        if trace and not TRACE.fullmatch(trace):
            raise ValueError()
        if hours not in (1,24,168):
            raise ValueError()
        since = int(time.time()*1000)-hours*3600000
        with self.connect() as pg:
            summary = pg.execute("""SELECT event,model,count(*),count(*) FILTER (WHERE status>=400),
                round(avg(ms)::numeric,1),round(percentile_cont(0.95) WITHIN GROUP (ORDER BY ms)::numeric,1)
                FROM events WHERE stamp>=%s GROUP BY event,model ORDER BY 3 DESC""",(since,)).fetchall()
            cols = "SELECT stamp,trace,event,status,ms,model,build,metrics FROM events "
            # Validated schema identifier or constant projection with bound filters.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            rows = pg.execute(cols+"WHERE trace=%s ORDER BY stamp LIMIT 300",(trace,)) if trace else pg.execute(
                cols+"WHERE stamp>=%s AND status>=400 ORDER BY stamp DESC LIMIT 100",(since,))
            # Validated schema identifier or constant projection with bound filters.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            latest = pg.execute(cols+"WHERE stamp>=%s ORDER BY stamp DESC LIMIT 100",(since,)).fetchall()
            return dict(summary=[[*r[:4],float(r[4]),float(r[5])] for r in summary],
                        rows=rows.fetchall(),latest=latest,queued=self.q.qsize(),
                        dropped=self.dropped,failures=self.failures,build=self.build)


def dashboard(result,trace,hours):
    from html import escape
    from datetime import datetime, timezone, timedelta
    def safe(value):
        return escape(str(value))
    def table(labels,rows):
        head="".join("<th>"+label+"</th>" for label in labels)
        return "<section><table><thead><tr>"+head+"</tr></thead><tbody>"+(
            "".join(rows) or f'<tr><td colspan="{len(labels)}">기록이 없습니다</td></tr>'
        )+"</tbody></table></section>"
    def details(rows):
        for stamp,key,event,status,ms,model,build,data in rows:
            when=datetime.fromtimestamp(stamp/1000,timezone(timedelta(hours=9))).strftime("%m.%d %H:%M:%S")
            metrics=" · ".join(f"{safe(k)} {safe(v)}" for k,v in data.items())
            code=f'<a href="?trace={safe(key)}&amp;hours={hours}">{safe(key)}</a>'
            yield (f'<tr><td>{when}</td><td>{safe(event)} {safe(model)}<br>{code}</td>'
                   f'<td class="{"bad" if status>=400 else ""}">{status}</td><td>{ms}</td>'
                   f'<td>{metrics}<small>{safe(build)}</small></td></tr>')
    labels=["시각 (한국)","기능 · 작업번호","상태","시간(ms)","처리 수치 · 빌드"]
    summary=table(["기능","모델","건수","오류","평균(ms)","95백분위(ms)"],(
        "<tr>"+"".join("<td>"+safe(x)+"</td>" for x in row)+"</tr>" for row in result["summary"]))
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>운영 현황 · 모두의 행정AI</title>
    <style>body{{max-width:1160px;margin:auto;padding:4vw;color:#212436;background:#f7f8fc;font:14px/1.6 system-ui}}
    a{{color:#5344be}}small{{display:block;color:#676880}}section{{overflow:auto;border:1px solid #e4e3ef;border-radius:12px;background:white}}
    table{{width:100%;border-collapse:collapse}}td,th{{text-align:left;padding:10px;border-bottom:1px solid #efeff6}}
    th{{color:#504992;background:#efedff;white-space:nowrap}}.bad{{color:#ba263a}}input,select,button{{padding:9px;border:1px solid #cbcadd;border-radius:8px}}
    button{{background:#5344be;color:white}}form{{margin:18px 0}}td:nth-child(2){{white-space:nowrap}}</style>
    <header>모두의 행정AI　/　관리자</header><h1>서비스 운영 현황</h1>
    {safe(result['build'])}　·　기록 대기 {result['queued']}건　·　누락 {result['dropped']}건　·　수집 실패 {result['failures']}회
    <form><select aria-label="조회 기간" name="hours">{''.join(f'<option value="{h}" {"selected" if h==hours else ""}>최근 {h}시간</option>' for h in (1,24,168))}</select>
    <input name="trace" value="{safe(trace)}" placeholder="작업번호 24자리" size="27" maxlength="24">
    <button>조회</button>　<a href="/work/ops">초기화</a></form>
    <h2>{'작업 흐름 · 보관 기간 전체에서 최초 300건' if trace else '최근 오류 · 최대 100건'}</h2>
    {table(labels,details(result['rows']))}
    <h2>기능별 처리 현황 · 최근 {hours}시간</h2>
    <p>한 작업에 여러 기록이 남습니다. 오류에는 취소와 권한 거절도 포함됩니다.</p>
    <p>채팅은 chat.timing에서 첫 글자(firstTextMs)와 전체 시간(totalMs)을 확인하세요.
    browser 항목은 기기 측정값입니다. sdk 행의 시간은 수집 구간 길이입니다.
    공동편집은 전송 대기(queue), 응답 대기(ack), 수신 후 화면 표시(receiveToFrame)를 각각 확인하세요.</p>
    {summary}<h2>최근 작업 100건</h2>{table(labels,details(result['latest']))}</html>"""
