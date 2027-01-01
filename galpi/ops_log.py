"""Content-free operational diagnostics. Never enqueue requests, bodies or exceptions."""
import asyncio
import base64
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
import sys
import threading
import time
from .branding import BADGE_STYLE, WORDMARK
from . import __version__
from . import entry_timing, ops_diagnostics as diag, ops_layout as layout
from .ops_alerts import Alerts, classify

current: ContextVar[tuple["Operations", str] | None] = ContextVar("galpi_operations", default=None)
FLUSH_SECONDS = 5
BROWSER = {"live.startup","live.sdk","editor.sdk","editor.timeout","editor.previewUnsupported","editor.open", "editor.closed", "editor.resume", "editor.asset",
           "live.enter", "live.sync", "live.drop", "live.slow", "chat.paint"}
FIELDS = set("""totalMs admissionMs firstTextMs setupMs contextMs memoryReadMs profileMs vectorMs
documentsMs vectorQueueMs vectorEncodeMs vectorReused vectorCold vectorMajorFaults historyMs
searchMs draftMs formatMs prepMs calls interruptedCalls modelMs modelFirstTextMs terminalWaitMs streamCloseMs
toolsMs postMs commitMs detached inputTokens outputTokens reasoningTokens attachments skills
reused bytes count pages failed peers pending queued awaitingAck receiving parked reviewRequired
recoveryPending hidden dirty durationMs version assetStatus retry""".split())
FIELDS.update(("formatCalls","formatHttp","usageReports","missingUsage","totalTokens"))
EDITOR_ACTIONS = frozenset("""
template-scan template-check template-share-review template-share-current template-share-picture templates template-add template-remove template-preview template-open
personal-save personal-list personal-get personal-copy personal-delete studio-load studio-checkpoint
studio-excerpt studio-history native-plugins writing-skills session workspace-drafts-discard
workspace-drafts resume-list list bind-chat checkpoint-start checkpoint-place reading-open
checkpoint-open close renew plan plugin-pin memo-pin literal-pin working-pin targets form-window
form-plan form-cancel review approve save-state discard save checkpoint weekly-compile
""".split())


def diagnostics(event, data):
    if event == "ocr.read":
        reason = data.get("termination")
        return {"termination":reason} if reason in ("ocr_text","ocr_unavailable","ocr_interpreter","ocr_weights","ocr_backoff","ocr_worker_exit","ocr_busy","ocr_limit","ocr_empty","ocr_failed") else {}
    if event == "chat.timing":
        from .backend.chat_timing import REASONS
        value = data.get("termination")
        return {"termination":value} if isinstance(value,str) and value in REASONS else {}
    if event.startswith("error.") or event.endswith((".GET",".POST",".PUT",".PATCH",".DELETE")) or event.startswith("auth."):
        if event != "editor.asset.GET":
            return diag.clean(data)
    if event != "editor.asset.GET":
        return {}
    result = {}
    for key, allowed in (
        ("caller", ("host","editor","same_origin","other","unknown")),
        ("denial", ("no_session","expired","unknown_session","permission_denied","release_changed")),
    ):
        if data.get(key) in allowed:
            result[key] = data[key]
    if re.fullmatch("[a-f0-9]{12}", str(data.get("assetId",""))):
        result["assetId"] = data["assetId"]
    path = data.get("assetPath","")
    if isinstance(path,str) and path.startswith("/ai/editor/"):
        suffix = path.rsplit(".",1)[-1].lower()
        result["assetPath"] = "/ai/editor/" if path == "/ai/editor/" else "/ai/editor/*" + (
            "."+suffix if suffix in ("js","css","wasm","woff2","woff","otf","ttf","png","svg") else "")
    return result


FIELDS.update("participantsMax cursorMissingMs reconnects holds conflicts failures loadSlow renderSlow queueSlow ackSlow receiveSlow disconnects".split())
FIELDS.update(f"{key}.{stat}" for key in ("load","render","queue","ack","receiveToFrame")
              for stat in ("count","p50","p95","max"))
ROOM_TIMINGS = {"reservationMs", "sourceMs", "roomMs", "engineMs", "statusMs"}
ACTIONS = set("""login register session recover sidebar send chats stop restore files download permission
memories personalize teams members invite-link redeem-link bind binding ai docs versions comments
live join open save leave end approve apply review preview checkpoint checkpoint-start checkpoint-open
renew close bind-chat plan commit discard operation lookup workspace workspaces upload move
delete share edit rollback publish confirm export import drafts manage""".split())
TRACE = re.compile("[0-9a-f]{24}")
TRACE_QUERY = re.compile("[0-9a-f]{5,24}")
DAY = 86400


STAGES = {"send-code":"인증번호 요청","verify-code":"번호 확인","complete":"최종 확인",
          "login":"기존 로그인","register":"기존 가입","institution":"기관 로그인"}
OUTCOMES = {"member":"기존 회원 · 발송","new":"미가입 주소 · 발송","blocked":"가입 제한 · 미발송",
            "signup":"가입 완료","login":"로그인 성공","ok":"확인 성공",
            "otp":"번호 불일치 또는 만료","legacy":"기존 계정 확인 실패","unavailable":"계정 이용 제한",
            "code":"가입코드 확인 실패","delivery":"메일 발송 실패","enrollment":"가입 조건 불충족",
            "email":"주소 형식 오류","limited":"요청 횟수 제한","error":"요청 실패","server":"서비스 오류"}


def auth_event(scope, status):
    stage = scope["path"].rsplit("/",1)[-1]
    if stage not in STAGES or scope["path"] != "/work/account/"+stage:
        return None
    if status >= 400:
        outcome = scope.get("galpi.account_error")
        if status == 429:
            outcome = "limited"
        elif outcome not in ("otp","legacy","unavailable","code","delivery","enrollment","email"):
            outcome = "server" if status >= 500 else "error"
    else:
        outcome = scope.get("galpi.auth",{}).get("result")
        if outcome not in ("member","new","blocked","signup","login"):
            outcome = {"register":"signup","login":"login","institution":"login"}.get(stage,"ok")
    return f"auth.{stage}.{outcome}"


def numbers(data, fields=FIELDS):
    return {k:v for k,v in data.items() if k in fields and
            (type(v) is bool or (type(v) in (float,int) and 0 <= v <= 10**12 and math.isfinite(v)))}


def emit(event, **kw):
    ctx = current.get()
    if ctx:
        sink, trace = ctx
        sink.record(event, trace=trace, **kw)


class Operations:
    def __init__(self, store, release):
        self.alerts: Alerts | None = None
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
        self.guest_reports = entry_timing.GuestReports()
        self.stop = threading.Event()
        self.dropped = self.failures = 0
        self.ready = False

    def connect(self):
        from .pg_transfer import postgres, ident
        if self.marker is None:
            raise RuntimeError("PostgreSQL required")
        pg = postgres(writable=True)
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
            allowed = ROOM_TIMINGS if event.startswith("live.room.") else FIELDS
            metrics = numbers(data or {}, entry_timing.FIELDS if event == entry_timing.EVENT else allowed)
            metrics.update(diagnostics(event, data or {}))
            if self.alerts:
                self.alerts.note(classify(event,status,metrics))
            row = (int(time.time()*1000),trace or secrets.token_hex(12),event,status,
                   round(ms,1),model if model in ("solar","luna","inkling") else "",
                   self.build,json.dumps(metrics,allow_nan=False))
            self.q.put_nowait(row)
            if status >= 400 and (event == "editor.asset.GET" or
                    (event.startswith("onedit.") and event.endswith(".POST") and
                     event[7:-5] in EDITOR_ACTIONS | {"other"})):
                try:
                    print(json.dumps(dict(event=event,status=status,trace=row[1],**metrics)),file=sys.stderr)
                except (OSError, ValueError):
                    pass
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
            if len(batch) >= 16:
                with c.copy("COPY events (stamp,trace,event,status,ms,model,build,metrics) FROM STDIN") as stream:
                    for row in batch:
                        stream.write_row(row)
            else:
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
                deadline = time.monotonic()+FLUSH_SECONDS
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
                if self.alerts:
                    self.alerts.note("logs")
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
        if path == "/work/collections/works/callback":
            action = "works_callback"
        elif path.endswith("/teams/collections/mail/works/connect"):
            action = "works_connect"
        area = next((v for v in parts if v in ("account","onedit","teams","files","memories","chats","workspaces")),"web")
        if area == "onedit":
            action = parts[-1] if (parts[-3:-1] == ["api","onedit"] and parts[-1] in EDITOR_ACTIONS) else "other"
        trace = secrets.token_hex(12)
        if area in ("onedit","teams","chats"):
            supplied = dict(scope["headers"]).get(b"x-galpi-trace",b"").decode("latin1")
            if TRACE.fullmatch(supplied):
                trace = supplied
        start = time.monotonic()
        status = 500
        phase = "before_headers"
        info: dict[str, object] = {"stage":"dispatch","requestRef":secrets.token_hex(6)}
        scope["galpi.ops"] = info
        async def outgoing(msg):
            nonlocal status, phase
            if msg["type"]=="http.response.start":
                status = msg["status"]
                info["headersMs"] = round((time.monotonic()-start)*1000,1)
                msg = dict(msg,headers=[*msg.get("headers",[]),(b"x-galpi-trace",trace.encode())])
            try:
                await send(msg)
            except OSError:
                info.update(stage="delivery",cause="send_failed")
                raise
            if msg["type"]=="http.response.start":
                phase = "stream"
            elif msg["type"]=="http.response.body" and not msg.get("more_body"):
                phase = "complete"
        token = current.set((self,trace))
        try:
            return await app(scope,receive,outgoing)
        except (Exception,asyncio.CancelledError) as exc:
            info["responsePhase"] = phase
            info.setdefault("cause","cancelled" if isinstance(exc,asyncio.CancelledError) else
                            "timeout" if isinstance(exc,TimeoutError) else
                            "connection_error" if isinstance(exc,ConnectionError) else "unhandled")
            if phase=="before_headers" and info["cause"] in ("cancelled","send_failed"):
                status = 499
            raise
        finally:
            current.reset(token)
            method = scope.get("method")
            if method in ("GET","POST","PUT","DELETE","PATCH") and (
                method!="GET" or status>=400 or "responsePhase" in info or action in ("open","download","files","memories","works_callback")
            ):
                auth = auth_event(scope,status) if method == "POST" else None
                if status<400 and "responsePhase" in info:
                    # Preserve the HTTP status already sent, with a separate diagnostic.
                    self.record("error.response_interrupted",trace=trace,status=499 if info["cause"] in (
                        "cancelled","send_failed") else 500,data=info)
                if status == 403 and action == "send":
                    info.setdefault("cause","send_denied")
                self.record(auth or area+"."+action+"."+method,trace=trace,status=status,
                            data=info if status>=400 or "responsePhase" in info else None,
                            ms=(time.monotonic()-start)*1000,model=parts[2] if len(parts)>2 else "")

    def admin(self,uid):
        return bool(self.enabled and uid and uid in os.getenv("GALPI_OPS_ADMINS","").split(","))

    def report(self,trace="",hours=24,*,status_filter="all"):
        if status_filter not in layout.FILTERS:
            raise ValueError()
        _,low,high = layout.FILTERS[status_filter]
        if trace and not TRACE_QUERY.fullmatch(trace):
            raise ValueError()
        if hours not in (1,24,168):
            raise ValueError()
        since = int(time.time()*1000)-hours*3600000
        with self.connect() as pg:
            summary = pg.execute("""SELECT event,model,count(*),count(*) FILTER (WHERE status>=400),
                round(avg(ms)::numeric,1),round(percentile_cont(0.95) WITHIN GROUP (ORDER BY ms)::numeric,1),
                sum((metrics->>'bytes')::float) FILTER (WHERE event='files.upload'),
                sum((metrics->>'count')::float) FILTER (WHERE event='index.batch'),
                sum((metrics->>'reused')::float) FILTER (WHERE event='index.batch'),
                max((metrics->>'participantsMax')::float) FILTER (WHERE event='browser.live.sdk'
                    AND jsonb_typeof(metrics->'participantsMax')='number'),
                max((metrics->>'cursorMissingMs')::float) FILTER (WHERE event='browser.live.sdk'
                    AND jsonb_typeof(metrics->'cursorMissingMs')='number'),
                max((metrics->>'receiveToFrame.max')::float) FILTER (WHERE event='browser.live.sdk'
                    AND jsonb_typeof(metrics->'receiveToFrame.max')='number'),
                max((metrics->>'ack.max')::float) FILTER (WHERE event='browser.live.sdk'
                    AND jsonb_typeof(metrics->'ack.max')='number')
                FROM events WHERE stamp>=%s GROUP BY event,model ORDER BY 3 DESC""",(since,)).fetchall()
            cols = "SELECT stamp,trace,event,status,ms,model,build,metrics FROM events "
            # Validated schema identifier or constant projection with bound filters.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query, python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            if not trace:
                rows = pg.execute(cols+"WHERE stamp>=%s AND status BETWEEN %s AND %s ORDER BY stamp DESC LIMIT 100",(since,low,high))
            elif TRACE.fullmatch(trace):
                rows = pg.execute(cols+"WHERE trace=%s ORDER BY stamp LIMIT 300",(trace,))
            else:
                rows = pg.execute(cols+"WHERE starts_with(trace,%s) ORDER BY stamp DESC LIMIT 300",(trace,))
            # Validated schema identifier or constant projection with bound filters.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            latest = pg.execute(cols+"WHERE stamp>=%s ORDER BY stamp DESC LIMIT 100",(since,)).fetchall()
            auth = pg.execute("""SELECT stamp,trace,event,status FROM events
                WHERE stamp>=%s AND event LIKE 'auth.%%' ORDER BY stamp DESC LIMIT 100""",(since,)).fetchall()
            # A session may reuse a trace for many renewals. Count the HTTP
            # results, classify diagnostic events separately, and show the
            # number of affected traces without calling it a request count.
            issues = pg.execute("""SELECT event,status,count(*),count(DISTINCT trace) FROM events
                WHERE stamp>=%s AND status BETWEEN %s AND %s AND event NOT LIKE 'auth.%%'
                GROUP BY event,status ORDER BY count(*) DESC,event,status""",(since,low,high)).fetchall()
            timings = pg.execute("""SELECT model,count(*) FILTER (WHERE status=200),
                count(*) FILTER (WHERE status>=500),count(*) FILTER (WHERE status=499),
                percentile_cont(0.5) WITHIN GROUP (ORDER BY (metrics->>'firstTextMs')::float)
                    FILTER (WHERE status=200 AND jsonb_typeof(metrics->'firstTextMs')='number'),
                percentile_cont(0.5) WITHIN GROUP (ORDER BY ms) FILTER (WHERE status=200),
                percentile_cont(0.95) WITHIN GROUP (ORDER BY ms) FILTER (WHERE status=200),
                avg((metrics->>'prepMs')::float) FILTER (WHERE status=200),
                avg((metrics->>'vectorMs')::float) FILTER (WHERE status=200),
                avg((metrics->>'modelMs')::float) FILTER (WHERE status=200),
                sum((metrics->>'calls')::float), sum((metrics->>'inputTokens')::float),
                sum((metrics->>'outputTokens')::float),sum((metrics->>'reasoningTokens')::float),
                count(*) FILTER (WHERE metrics ? 'inputTokens' AND metrics ? 'outputTokens'
                    AND COALESCE((metrics->>'missingUsage')::int,0)=0),count(*)
                FROM events WHERE stamp>=%s AND event='chat.timing' GROUP BY model ORDER BY model""",
                (since,)).fetchall()
            slow = pg.execute("""SELECT stamp,trace,model,ms,metrics FROM events
                WHERE stamp>=%s AND event='chat.timing' AND status=200
                ORDER BY ms DESC,stamp DESC LIMIT 10""",(since,)).fetchall()
            entries = pg.execute("""SELECT (metrics->>'entryRole')::int,
                count(*) FILTER (WHERE status=200),
                percentile_cont(0.5) WITHIN GROUP (ORDER BY ms) FILTER (WHERE status=200),
                percentile_cont(0.95) WITHIN GROUP (ORDER BY ms) FILTER (WHERE status=200),
                count(*) FILTER (WHERE status=200 AND ms >= %s),
                count(*) FILTER (WHERE status=408), count(*) FILTER (WHERE status=422)
                FROM events WHERE stamp>=%s AND event=%s GROUP BY 1 ORDER BY 1""",
                (entry_timing.SLOW_MS, since, entry_timing.EVENT)).fetchall()
            long_entries = pg.execute("""SELECT stamp,trace,status,ms,metrics FROM events
                WHERE stamp>=%s AND event=%s AND (status<>200 OR ms >= %s)
                ORDER BY stamp DESC LIMIT 20""",
                (since, entry_timing.EVENT, entry_timing.SLOW_MS)).fetchall()
            telemetry = {}
            for event,_,*values in summary:
                for field,value in zip(("bytes","blocks","reused","peers","missing","render","ack"),values[4:]):
                    if value is not None:
                        telemetry[field] = (telemetry.get(field,0)+value if event != "browser.live.sdk"
                                            else max(telemetry.get(field,0),value))
            return dict(chat=[r[:7] for r in timings],usage=[[r[0],*r[7:]] for r in timings],
                        entries=entries, longEntries=long_entries, issues=issues,
                        telemetry=telemetry,slow=slow,alerts=self.alerts.last if self.alerts else "꺼짐",auth=auth,summary=[[*r[:4],float(r[4]),float(r[5])] for r in summary],
                        rows=rows.fetchall(),latest=latest,queued=self.q.qsize(),
                        dropped=self.dropped,failures=self.failures,build=self.build)


STYLE = """
:root{color-scheme:light dark;--bg:#f5f6fb;--card:#fff;--text:#142c4c;--sub:#606780;--line:#e5e7f0;--accent:#2563eb;--ok:#156854;--bad:#ac3345}
@media(prefers-color-scheme:dark){:root{--bg:#101a2c;--card:#1b293e;--text:#f1f5f9;--sub:#b8bfd4;--line:#394e69;--accent:#93c5fd;--ok:#77ddbd;--bad:#ffa7ad}}
*{box-sizing:border-box}body{max-width:1100px;margin:auto;padding:28px 16px 60px;background:var(--bg);color:var(--text);font:14px/1.6 system-ui;word-break:keep-all}
header,nav,form,.stats{display:flex;align-items:center;gap:8px;flex-wrap:wrap}header,nav{justify-content:space-between}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}small,p,header,th{color:var(--sub)}small{display:block}
h1{font-size:26px;letter-spacing:-1px}h2{font-size:18px;margin:0}.stats+h2{margin:18px 0 10px}p{margin:6px 0 16px}
article,details,.stats div{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:18px;margin-top:14px;min-width:0}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.stats div{margin:0;color:var(--sub)}strong{display:block;font-size:28px;color:var(--text)}
summary{font-weight:650;cursor:pointer}section{overflow:auto;max-height:440px;margin-top:12px}table{border-collapse:collapse;width:100%;text-align:left;font-variant-numeric:tabular-nums}
th,td{padding:10px;border-bottom:1px solid var(--line);white-space:nowrap}th{position:sticky;top:0;background:var(--bg);font-size:13px}
td:last-child{white-space:normal;overflow-wrap:anywhere}em{font-style:normal;font-weight:600;color:var(--ok);background:color-mix(in srgb,currentColor 9%,transparent);padding:4px 9px;border-radius:10px}
.bad{color:var(--bad)}input,button,nav a{border-radius:9px;padding:8px 12px;border:1px solid var(--line);background:var(--card);color:inherit;font:inherit;max-width:100%}
button,nav a[aria-current]{background:#2563eb;color:white;cursor:pointer}form{margin:14px 0}
@media(max-width:650px){.stats{grid-template-columns:repeat(2,1fr)}article,details,.stats div{padding:12px}body{padding:16px 10px;font-size:13px}td,th{padding:9px 4px}em{padding:3px}h1{margin:10px 0}nav{margin-bottom:15px}}
.usage .stats{align-items:stretch}.usage form{display:grid;grid-template-columns:9em 1fr 1.4fr 1fr auto auto;align-items:end;gap:12px;margin:0 0 22px}
.usage .exchange{grid-column:1/-1;min-width:0}.usage .exchange div{display:flex;gap:12px;align-items:end;flex-wrap:wrap;margin:8px 0}.usage .exchange input{display:block;max-width:100%;box-sizing:border-box;border-radius:8px;padding:8px;border:1px solid var(--sub);color:inherit;background:var(--card);font:inherit}
.usage label{min-width:0;color:var(--sub)}.usage select{display:block;width:100%;margin-top:4px;background:var(--card);color:var(--text);border:1px solid var(--line);border-radius:9px;padding:9px;font:inherit}
.usage button{padding:9px 18px}.usage form a{padding:9px 0}.usage .stats strong{font-size:clamp(18px,2.2vw,26px);overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.usage td,.usage th{text-align:right;white-space:nowrap}.usage td:first-child,.usage th:first-child{text-align:left;left:0;z-index:1}
.usage td:first-child{background:var(--card);position:sticky;white-space:normal;overflow-wrap:anywhere;min-width:8em;max-width:24vw}
.usage tr:hover td{background:var(--bg)}.usage .empty{text-align:center;padding:16px 0}.usage .empty p{margin-bottom:0}
@media(max-width:800px){.usage form{grid-template-columns:1fr 1fr}.usage form a{text-align:center}.usage .stats{grid-template-columns:1fr 1fr;gap:8px}}
@media(max-width:650px){
.usage section{max-height:560px}.usage .breakdown,.usage .breakdown tbody{display:block}.usage .breakdown thead{position:absolute;clip-path:inset(50%);height:1px;overflow:hidden}
.usage .breakdown tr{display:grid;grid-template-columns:1fr 1fr 1.1fr;border-top:1px solid var(--line);padding:7px 0}
.usage .breakdown td{min-width:0;max-width:100%;position:static;white-space:normal;overflow-wrap:anywhere;border:0;padding:5px 3px}
.usage .breakdown td::before{content:attr(data-label);display:block;font-size:11px;color:var(--sub)}.usage .breakdown td:nth-child(4){text-align:left}
.usage .breakdown td:first-child{font-weight:600;align-self:center}.usage .breakdown td:first-child small{font-weight:400}
}
"""
STYLE += layout.STYLE + BADGE_STYLE
STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
DASHBOARD_CSP = f"default-src 'none'; style-src 'sha256-{STYLE_HASH}'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"


def dashboard(result,trace,hours,*,invalid_trace=False,view="home",status_filter="all"):
    if status_filter not in layout.FILTERS:
        status_filter = "all"
    if trace or invalid_trace:
        view = "trace"
    if view not in layout.VIEWS or view == "usage":
        view = "home"
    from html import escape
    from datetime import datetime, timezone, timedelta
    def safe(value):
        return escape(str(value))
    def table(labels,rows):
        head="".join("<th>"+label+"</th>" for label in labels)
        return "<section><table><thead><tr>"+head+"</tr></thead><tbody>"+(
            "".join(rows) or f'<tr><td colspan="{len(labels)}">기록이 없습니다</td></tr>'
        )+"</tbody></table></section>"
    labels_by_key = {**diag.LABELS,"denial":"거절 사유","caller":"요청 출처","assetPath":"경로","assetId":"자원 구분",
                     "formatCalls":"편집 호출 수","formatHttp":"편집 응답 코드","termination":"종료 사유","usageReports":"사용량 수신","missingUsage":"사용량 미보고"}
    actions = {"browser.editor.timeout":"편집기 응답 시간 초과 (브라우저)",
               "browser.editor.previewUnsupported":"선택 수정 미리보기 제한 (브라우저)",
               "browser.editor.sdk":"개인 편집기 통계 수집 구간",
               "browser.live.sdk":"공동편집 통계 수집 구간",
               "onedit.renew.POST":"온편집 세션 갱신","editor.asset.GET":"편집기 리소스 요청",
               "chat.timing":"채팅 응답","files.upload":"파일 업로드","editor.saved":"개인 문서 저장",
               "browser.live.enter":"공동편집 입장","browser.live.drop":"공동편집 연결 끊김",
               "onedit.save.POST":"온편집 저장","onedit.open.POST":"온편집 열기"}
    def details(rows):
        for stamp,key,event,status,ms,model,build,data in rows:
            when=datetime.fromtimestamp(stamp/1000,timezone(timedelta(hours=9))).strftime("%m.%d %H:%M:%S.%f")[:-3]
            metrics="<br>".join(f"{safe(labels_by_key.get(k,k))} {safe(diag.display(k,v))}" for k,v in data.items())
            code=f'<a href="?trace={safe(key)}&amp;hours={hours}#trace">{safe(key)}</a>'
            title = reasons.get(event, actions.get(event,category(event,status) if status>=400 else "완료"))
            yield (f'<tr><td>{when}</td><td>{safe(title)} {safe(model)}<small>{safe(event)}</small>{code}</td>'
                   f'<td class="{"bad" if status>=400 else ""}">{status}</td><td>{ms}</td>'
                   f'<td>{metrics}<small>{safe(build)}</small></td></tr>')
    labels=["시각 (한국)","기능 · 작업번호","상태","시간(ms)","처리 수치 · 빌드"]
    summary=table(["기능","모델","건수","오류","평균(ms)","95백분위(ms)"],(
        "<tr>"+"".join("<td>"+safe(x)+"</td>" for x in row)+"</tr>" for row in result["summary"]))
    totals = [0,0,0,0]
    for event,_,count,errors,*_ in result["summary"]:
        if event.startswith("auth."):
            totals[0] += count if event.startswith("auth.send-code.") else 0
            totals[1] += count if event.endswith(".login") else 0
            totals[2] += count if event.endswith(".signup") else 0
            totals[3] += count if event.endswith(".blocked") else errors
    issues=result.get("issues",[])
    def category(event,status):
        if event.startswith("error."): return "상세 사유"
        if status==499: return "취소"
        if status==401: return "로그인 재확인"
        if status==403: return "접근 거절"
        if status==409: return "상태 충돌"
        if status>=500: return "처리 실패"
        return "요청 확인"
    reasons={"error.response_interrupted":"응답 처리 중단","error.editor_release_changed":"온편집 버전 변경","error.editor_session":"편집 세션 확인 실패",
             "error.editor_access_changed":"권한 변경","error.editor_changed":"문서 변경",
             "error.editor_save_verify":"저장본 확인 실패"}
    issue_rows=table(["구분","기능 또는 사유","상태","발생 건수","작업번호 수"],(
        "<tr>"+"".join("<td>"+safe(x)+"</td>" for x in (category(event,code),reasons.get(event,actions.get(event,event)),code,n,traces))+"</tr>"
        for event,code,n,traces in issues))
    total_issues=sum(n for event,_,n,_ in issues if not event.startswith("error."))
    diagnostics=sum(n for event,_,n,_ in issues if event.startswith("error."))
    failures=sum(n for event,code,n,_ in issues if code>=500 and not event.startswith("error."))
    cards = "".join(f'<div>{label}<strong class="{cls}">{n:,}</strong></div>'
                    for label,n,cls in zip(["인증번호 요청","로그인 성공","신규 가입","인증 실패·제한"],
                                           totals,["","","","bad" if totals[3] else ""]))
    counts = {}
    for event,_,count,errors,*_ in result["summary"]:
        counts[event] = counts.get(event,0) + count - errors
    def seconds(value):
        return "—" if value is None else f"{value/1000:,.2f}초"
    names = {"solar":"Solar Mini 4.5", "luna":"GPT-6 Luna", "inkling":"Inkling 2 Small"}
    chat = table(["모델","완료","실패","취소","첫 글자","전체 시간","전체 상위 5% 경계"],(
        "<tr>"+"".join("<td>"+safe(item)+"</td>" for item in
        [names.get(model,"기타"),done,failed,cancelled,*map(seconds,times)])+"</tr>"
        for model,done,failed,cancelled,*times in result.get("chat",[])))
    def number(value):
        return "—" if value is None else f"{value:,.0f}"
    def when_link(stamp,key):
        when = datetime.fromtimestamp(stamp/1000,timezone(timedelta(hours=9))).strftime("%m.%d %H:%M:%S")
        return f'<a href="?trace={safe(key)}&amp;hours={hours}#trace">{when}</a>'
    def cells(*items):
        return "<tr>"+"".join(f"<td>{item}</td>" for item in items)+"</tr>"
    def long_entries():
        for stamp,key,status,elapsed,data in result.get("longEntries",[]):
            stage = data.get("longest",0)
            phase = entry_timing.STAGES[stage-1] if stage else "미확인"
            length = data.get(entry_timing.PHASES[stage-1]) if stage else None
            yield cells(when_link(stamp,key), entry_timing.ROLES.get(data.get("entryRole"),"기타"),
                        entry_timing.outcome_label(status, data), seconds(elapsed),
                        phase, seconds(length), entry_timing.ENGINES[data.get("engine",0)],
                        seconds(data.get("verifiedMs")), seconds(data.get("compileMs")))
    starts = table(["구분","완료","중앙값","95백분위","6초 이상 완료","시간 초과","실패"],(
        cells(entry_timing.ROLES.get(role,"기타"), done, seconds(median), seconds(tail), slow, expired, failed)
        for role, done, median, tail, slow, expired, failed in result.get("entries",[])))
    def usage_rows():
        for model,prep,vector,model_ms,calls,inputs,outputs,reasoning,reported,total in result.get("usage",[]):
            yield cells(names.get(model,"기타"),seconds(prep),seconds(vector),seconds(model_ms),
                        number(calls),number(inputs),number(outputs),number(reasoning),f"{reported}/{total}")
    breakdown = table(["모델","호출 전","검색 벡터","모델 처리","호출 수","입력 토큰","출력 토큰","추론 토큰","토큰 보고"],usage_rows())
    slow = table(["시각","모델","첨부","첫 글자","완료","모델 호출"],(
        cells(when_link(stamp,key),names.get(model,"기타"),number(data.get("attachments")),
              seconds(data.get("firstTextMs")),seconds(ms),number(data.get("calls")))
        for stamp,key,model,ms,data in result.get("slow",[])))
    def activity(events):
        rows = []
        for event,title in events:
            matched = [r for r in result["summary"] if r[0]==event]
            if matched:
                n = sum(r[2] for r in matched)
                failed = sum(r[3] for r in matched)
                duration = sum(r[2]*r[4] for r in matched)/n
                rows.append(cells(title,number(n),number(failed),seconds(duration)))
        return table(["작업","건수","오류","평균 시간"],rows)
    files = activity([("ocr.read","문자 인식 요청"),("ocr.page","백그라운드 인식 쪽"),
                      ("index.batch","검색 색인 묶음"),("memory.daily.done","기억 정리 완료"),
                      ("memory.daily.changed","정리 대상 변경"),("memory.daily.incomplete","기억 정리 미완료"),
                      ("memory.daily.failed","기억 정리 실패")])
    editing = activity([("browser.chat.paint","채팅 첫 화면 출력"),("browser.editor.open","개인 편집기 열기"),
                        ("browser.live.enter","공동편집 입장"),("live.room.new","새 공동편집방 준비"),
                        ("live.room.existing","열린 공동편집방 확인"),("live.room.failure","공동편집방 준비 실패"),
                        ("browser.live.slow","동기화 2초 이상")])
    t = result.get("telemetry",{})
    size = f"{t['bytes']/1048576:,.2f} MiB" if "bytes" in t else "—"
    def attempts():
        for stamp,key,event,status in result.get("auth",[]):
            _,stage,outcome = event.split(".",2)
            when = datetime.fromtimestamp(stamp/1000,timezone(timedelta(hours=9))).strftime("%m.%d %H:%M:%S")
            cls = "bad" if status >= 400 or outcome == "blocked" else ""
            yield (f'<tr><td><a href="?trace={safe(key)}&amp;hours={hours}#trace">{when}</a></td>'
                   f'<td>{STAGES.get(stage,"인증")}</td><td><em class="{cls}">{OUTCOMES.get(outcome,"기타")}</em></td></tr>')
    def link(key):
        return layout.link(key, hours)

    def active(flag):
        return ' aria-current="page"' if flag else ""

    def tile(key,label,value,caption):
        cls = "bad" if key=="errors" and value else ""
        target = link(key) + ("&amp;status=5xx" if key=="errors" else "")
        return (f'<a class="tile" href="{target}"><span>{layout.icon(key)}{label}</span>'
                f'<strong class="{cls}">{value:,}</strong><small>{caption}</small></a>')

    periods = "".join(f'<a href="{layout.link(view,h)}&amp;status={status_filter}"{active(h==hours)}>{name}</a>'
                      for h,name in [(1,"1시간"),(24,"24시간"),(168,"7일")])
    period_nav = "" if trace or invalid_trace else f'<nav aria-label="조회 기간">{periods}</nav>'
    warn = "bad" if result["dropped"] or result["failures"] else ""
    lookup = layout.search(hours, trace, invalid_trace)
    if view == "home":
        tiles = (tile("errors","서버 오류",failures,"인증 외 5xx 응답") +
                 tile("chat","채팅 완료",counts.get("chat.timing",0),"답변 생성 완료") +
                 tile("live","공동편집 입장",counts.get("browser.live.enter",0),
                      f'개인 문서 저장 {counts.get("editor.saved",0):,}건') +
                 tile("auth","로그인 성공",totals[1],f"신규 가입 {totals[2]:,}건"))
        recent = []
        for stamp,key,event,status,*_ in result["rows"]:
            if event.startswith("error."):
                continue
            when = datetime.fromtimestamp(stamp/1000,timezone(timedelta(hours=9))).strftime("%m.%d %H:%M:%S")
            recent.append(f'<a class="line" href="?trace={safe(key)}&amp;hours={hours}#trace">'
                          f'<b>{safe(category(event,status))} · {safe(actions.get(event,event))}</b><small>{when} · {safe(key[:6])}…{safe(key[-4:])}</small>'
                          f'<em class="bad">{status}</em></a>')
            if len(recent)==4:
                break
        models = []
        ceiling = max([1]+[r[5] or 0 for r in result.get("chat",[])])
        for model,done,failed,cancelled,first,elapsed,_ in result.get("chat",[]):
            label = names.get(model,"기타")
            bar = (f'<progress aria-label="{label} 전체 시간" max="{ceiling}" value="{elapsed}"></progress>'
                   if elapsed is not None else "")
            models.append(f'<div class="line"><b>{label}</b><b>{seconds(elapsed)}</b>{bar}'
                          f'<small>첫 글자 {seconds(first)} · 완료 {done:,}건</small></div>')
        body = f"""{lookup}<div class="stats">{tiles}</div>
        <div class="split"><article><div class="pair"><h2>최근 오류와 거절</h2><a href="{link("errors")}">전체 보기 →</a></div>
        <p>인증 포함 · 시각은 한국시간입니다.</p>
        {''.join(recent) or '최근 기록에 표시할 오류가 없습니다.'}</article>
        <article><div class="pair"><h2>모델별 응답 시간</h2><a href="{link("chat")}">상세 분석 →</a></div>
        <p>완료된 답변의 전체 소요 시간 중앙값</p>{''.join(models) or '채팅 기록이 없습니다.'}</article></div>
        <article><div class="pair"><h2>기록 수집 상태</h2><a href="{link("trace")}">최근 작업 보기 →</a></div>
        <p class="{warn}">수집 대기 {result['queued']}건 · 누락 {result['dropped']}건 · 수집 실패 {result['failures']}회 (현재 서버 기준)</p>
        <small>긴급 메일 · {safe(result.get("alerts","꺼짐"))}</small></article>"""
    elif view == "errors":
        scope = (f"인증 외 처리 실패 {failures:,}건 · 취소·거절 등 포함 {total_issues:,}건"
                 if status_filter=="all" else f"{layout.FILTERS[status_filter][0]} {status_filter} · 인증 외 {total_issues:,}건")
        filters = "".join(f'<a href="{link("errors")}&amp;status={key}"{active(key==status_filter)}>'
                          f'{label} {key if key!="all" else ""}</a>'
                          for key,(label,_,_) in layout.FILTERS.items())
        body = f"""{lookup}<article><h2>최근 오류 기록</h2>
        <p>인증과 상세 사유 포함 · 선택 조건에 맞는 최근 100건입니다. 작업번호를 누르면 전체 흐름이 열립니다.</p>
        <nav class="filters" aria-label="응답 코드">{filters}</nav>{table(labels,details(result["rows"]))}</article>
    <article><h2>{scope}</h2>
    <p>선택 기간 전체 집계 · 같은 작업번호의 반복 요청은 각각 세고, 상세 사유 {diagnostics:,}건은 중복 합산하지 않습니다.</p>{issue_rows}</article>
    """
    elif view == "trace":
        if trace:
            heading = "작업 흐름 · 보관 기간 전체에서 최초 300건"
            hint = "시각순으로 표시합니다. 같은 요청의 상세 사유는 별도 행으로 표시됩니다."
            highlight = ""
            # A trace can span hours of telemetry. Never combine different
            # traces or infer expiry from a generic legacy editor_session.
            latest_errors = {}
            for row in result["rows"]:
                if row[3] >= 400:
                    rank = (row[0], bool(diag.CAUSES.get(row[7].get("cause",""))), row[2].startswith("error."))
                    if row[1] not in latest_errors or rank > latest_errors[row[1]][0]:
                        latest_errors[row[1]] = (rank, row)

            def error_info(row):
                stamp,_,event,status,*_ = row
                when = datetime.fromtimestamp(stamp/1000,timezone(timedelta(hours=9))).strftime("%Y.%m.%d %H:%M:%S.%f")[:-3]
                cause = diag.CAUSES.get(row[7].get("cause",""))
                label = reasons.get(event, actions.get(event,category(event,status)))
                if not cause and event == "error.editor_session":
                    label += " · 세부 사유 미기록"
                return when, cause or label

            if len(trace)<24:
                heading = "앞자리 일치 · 보관 기간 전체에서 최근 300건"
                hint = "여러 작업이 섞일 수 있습니다. 전체 작업번호를 선택해 한 작업만 확인하세요."
                if latest_errors:
                    def summaries():
                        for _,row in sorted(latest_errors.values(),key=lambda item:item[0],reverse=True):
                            when,label = error_info(row)
                            ref = safe(row[1])
                            yield (f'<tr><td><a href="?trace={ref}&amp;hours={hours}#trace">{ref}</a></td>'
                                   f'<td>{when}</td><td class="bad">{row[3]}</td><td>{safe(label)}</td></tr>')
                    highlight = ('<article><h2>작업번호별 최근 오류</h2><p>조회된 기록 중 작업별로 한 건씩 표시합니다.</p>'
                                 + table(["작업번호","시각 (한국)","상태","사유"],summaries()) + '</article>')
            elif trace in latest_errors:
                _,last = latest_errors[trace]
                when,title = error_info(last)
                highlight = (f'<article><h2>표시 범위 내 마지막 오류 · <span class="bad">{last[3]}</span></h2>'
                             f'<p>{when} (한국시간) · {safe(title)} · {safe(last[2])}</p></article>')
            body = f"""<div id="trace">{lookup}{highlight}<article><h2>{heading}</h2><p>{hint}</p>
            {table(labels,details(result['rows']))}</article></div>"""
        else:
            body = f"""{lookup}<article><h2>최근 작업 100건 · 기술 정보</h2>
            <p>채팅 첫 글자 firstTextMs · 전체 totalMs / 공동편집 전송 대기 queue · 응답 대기 ack · 수신 후 화면 표시 receiveToFrame</p>
            {table(labels,details(result['latest']))}</article>
            <details><summary>기능별 처리 현황 · 전체 기록</summary>{summary}</details>"""
    elif view == "chat":
        body = f"""
    <article><h2>채팅 응답 속도</h2>
    <p>완료된 답변의 서버 측 중앙값입니다. 가장 느린 5%의 경계도 함께 표시합니다.</p>{chat}</article>
    <details><summary>모델별 처리 시간과 토큰 사용량</summary>
    <p>시간은 완료된 채팅의 평균이며 일부 구간은 겹칩니다. 호출 수와 토큰은 실패·취소를 포함한 보고값 합계입니다.
    마지막 열은 입출력 토큰이 보고된 대화 수입니다. 호출별 집계를 시작한 이후에는 한 번이라도 사용량이 누락된 대화는 제외합니다.</p>{breakdown}</details>
    <details><summary>완료까지 가장 오래 걸린 채팅 10건</summary>
    <p>시각을 누르면 해당 작업의 처리 순서를 확인할 수 있습니다.</p>{slow}</details>
    """
    elif view == "files":
        body = f"""
    <article><h2>파일·문자 인식·기억 정리 · 업로드 {counts.get("files.upload",0):,}건</h2>
    <p>업로드 {size} · 색인 처리 {number(t.get("blocks"))}구간 · 벡터 재사용 {number(t.get("reused"))}개</p>
    {files}<small>인식 요청과 백그라운드 처리 쪽은 겹칠 수 있습니다. 구간당 최대 두 벡터를 사용합니다.</small></article>
    """
    elif view == "live":
        drops = sum(r[2] for r in result["summary"] if r[0]=="browser.live.drop")
        body = f"""<p>개인 문서 저장 {counts.get("editor.saved",0):,}건 · 공동편집 연결 끊김 {drops:,}건</p>
    <article><h2>공동편집 입장 · 6초 이상 완료 {sum(r[4] for r in result.get("entries",[])):,}건 ·
    시간 초과 {sum(r[5] for r in result.get("entries",[])):,}건</h2>
    <p>문서 열기 또는 참여 요청부터 첫 동기화까지 측정합니다. 시간 통계에는 입장을 완료한 건만 포함합니다.</p>
    {starts}
    <h3>최근 지연과 실패</h3>
    {table(["시각 (한국)","구분","결과","전체","가장 긴 단계","단계 시간","엔진","읽기·검증","컴파일"],long_entries())}
    <small>방 확인과 빈 편집기 준비는 동시에 진행됩니다. 엔진은 참여 전에 준비될 수 있습니다.
    브라우저 요청에는 HTTP 캐시도 포함됩니다. 게스트는 입장 허용 후 받은 표본만 집계합니다.</small></article>
    <article><h2>화면 응답과 공동편집 · 동기화 2초 이상 {counts.get("browser.live.slow",0):,}건</h2>
    <p>편집기 보고 구간별 최댓값 · 참여자 {number(t.get("peers"))}명 · 서버 응답 {seconds(t.get("ack"))} ·
    수신 후 표시 {seconds(t.get("render"))} · 구간 내 커서 누락 {seconds(t.get("missing"))}</p>
    {editing}<small>브라우저에서 수신한 표본 기준입니다. — 표시는 측정값이 없는 경우입니다.</small></article>
    """
    else:
        body = f"""<div class="stats">{cards}</div>
    <article><h2>로그인·가입 기록</h2>
    <p>최근 100건 · 한국 시간 기준으로 각 단계를 따로 집계합니다. 미가입 주소로 번호를 보내도 가입을 마쳐야 신규 가입에 포함됩니다.</p>
    {table(["시각","단계","결과"],attempts())}
    <small>시각을 누르면 처리 내역을 볼 수 있습니다. 단계별 기록을 시작하기 전의 요청은 집계에서 제외됩니다.</small></article>
    """
    title = layout.VIEWS[view][0]
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · 서비스 운영 현황 · 온AI 베타</title>
    <style>{STYLE}</style><body class="console">{layout.sidebar(view,hours)}
    <main><header><h1>{title}</h1>{period_nav}</header>{body}
    <footer>{WORDMARK} · 한국시간 기준 · 빌드 {safe(result['build'])}</footer></main></body></html>"""
