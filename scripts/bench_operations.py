"""Measure synthetic diagnostic writes on a disposable local PostgreSQL cluster."""
import asyncio
import json
import os
import resource
import statistics
import time
from types import SimpleNamespace
from uuid import uuid4

from galpi.ops_log import Operations


async def run():
    if os.getenv('GALPI_TEST_PG')!='1' or os.getenv('PGDATABASE')!='postgres' or not os.getenv('PGHOST','').startswith('/tmp/'):
        raise SystemExit("requires a disposable local PG cluster")
    schema='bench_'+uuid4().hex
    store=SimpleNamespace(connections=SimpleNamespace(marker={'schema':schema}))
    ops=Operations(store,'benchmark')
    with ops.connect() as pg:
        initial=pg.execute("select pg_current_wal_insert_lsn()").fetchone()[0]
    count=10000
    times=[]
    samples=[('chat.timing',dict(totalMs=2300,modelMs=1700,firstTextMs=880,inputTokens=5320,outputTokens=450,attachments=2)),
             ('browser.live.sdk',{'ack.count':30,'ack.p95':72,'render.p95':25,'participantsMax':4,'durationMs':30000}),
             ('index.batch',dict(count=4,reused=2)), ('onedit.renew.POST',{}), ('files.upload',dict(bytes=202400))]
    start=time.monotonic()
    cpu=time.process_time()
    async with ops.running():
        for i in range(count):
            event,metrics=samples[i%len(samples)]
            before=time.perf_counter_ns()
            ops.record(event,ms=i%530,status=503 if i%101==0 else 200,data=metrics)
            times.append((time.perf_counter_ns()-before)/1000)
            if i%100==99:
                while ops.q.qsize()>600:
                    await asyncio.sleep(.002)
    elapsed=time.monotonic()-start
    service_cpu=time.process_time()-cpu
    with ops.connect() as pg:
        size,wal=pg.execute("""select pg_total_relation_size('events')+pg_total_relation_size('daily'),
               pg_wal_lsn_diff(pg_current_wal_insert_lsn(),%s)""",(initial,)).fetchone()
        assert pg.execute('select count(*) from events').fetchone()[0]==count
        assert pg.execute('select sum(n),sum(errors) from daily').fetchone()==(count,100)
    before=time.monotonic()
    assert sum(row[2] for row in ops.report()['summary'])==count
    print(json.dumps(dict(rows=count,seconds=round(elapsed,3),records_per_second=round(count/elapsed),
         service_cpu_seconds=round(service_cpu,3),queue_p95_us=round(statistics.quantiles(times,n=100)[94],2),
         table_bytes=size,wal_bytes=int(wal),query_ms=round((time.monotonic()-before)*1000,1),
         dropped=ops.dropped,failures=ops.failures,maxrss_kb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)))


if __name__=='__main__':
    asyncio.run(run())
