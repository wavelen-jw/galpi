"""Hourly counters only. Never persist query parameters, member IDs or error strings."""
from contextlib import contextmanager
from time import monotonic
from .backend.store import now


def reason(status):
    return {401:"인증",403:"권한",409:"설정 변경",422:"입력·응답 형식",429:"호출 제한",
            503:"연결 실패"}.get(status,"기타 오류")


@contextmanager
def measure(store, org, source):
    started=monotonic()
    outcome=["성공"]
    try:
        yield outcome
    except BaseException as exc:
        if outcome[0]=="성공":
            outcome[0]=reason(getattr(exc,"status_code",getattr(exc,"status",None)))
        raise
    finally:
        elapsed=int((monotonic()-started)*1000)
        try:
            hour=now()//3600
            with store.db() as db:
                db.execute("""INSERT INTO galpi_connector_metrics AS m
                    (org,source,hour,outcome,calls,duration) VALUES(?,?,?,?,1,?)
                    ON CONFLICT(org,source,hour,outcome) DO UPDATE SET
                    calls=m.calls+1,duration=m.duration+excluded.duration""",
                    (org or "",source,hour,outcome[0],elapsed))
                db.execute("DELETE FROM galpi_connector_metrics WHERE hour<?",(hour-167,))
        except Exception:
            # A monitoring failure must never make a completed send retryable.
            pass


def report(db,org,labels):
    # During a rolling upgrade the administrator must still be able to reach
    # the existing connectors before the metrics migration and grants land.
    if not db.execute("""SELECT coalesce(has_table_privilege(
            to_regclass('galpi_connector_metrics'),'SELECT'),false)""").fetchone()[0]:
        return None
    rows={}
    hour=now()//3600
    for source,state,count,total in db.execute("""SELECT source,outcome,sum(calls),sum(duration)
            FROM galpi_connector_metrics WHERE org=? AND hour BETWEEN ? AND ?
            GROUP BY source,outcome ORDER BY source,outcome""",(org or "",hour-23,hour)):
        if source not in labels:
            continue
        row=rows.setdefault(source,dict(name=labels[source],calls=0,success=0,ms=0,errors={}))
        row["calls"]+=int(count)
        row["ms"]+=int(total)
        if state=="성공":
            row["success"]+=int(count)
        else:
            row["errors"][state]=int(count)
    for row in rows.values():
        row["ms"]=round(row["ms"]/row["calls"])
    return list(rows.values())
