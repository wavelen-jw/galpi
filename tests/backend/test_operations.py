import asyncio
import json
import sqlite3
from types import SimpleNamespace
import pytest
from galpi import operations as ops


def test_busy_checks():
    db=sqlite3.connect(":memory:")
    db.executescript("create table turns(status);create table team_rooms(id);")
    ops.idle(db)
    db.execute("insert into turns values('running')")
    with pytest.raises(RuntimeError,match="active_turns"):
        ops.idle(db)
    db.executescript("delete from turns;insert into team_rooms values(1);")
    with pytest.raises(RuntimeError,match="active_rooms"):
        ops.idle(db)


def test_operator_report_no_sensitive_fields():
    report=ops.metrics([("comparison/thinkingmachines%2Finkling-2-small/private","completed",
        json.dumps([dict(usage=dict(total_tokens=32,cost_usd=.01)),dict(usage=dict(input_tokens=3))])),
        ("unknown/private","failed",'[{"operation":"provider_error","error":"private"}]')])
    assert "private" not in str(report)
    assert report["inkling"]==dict(turns=1,completed=1,failed=0,errors=0,tokens=35,reported_usd=.01,unpriced_calls=1)
    assert report["other"]["errors"]==1


def test_verify_actual_route():
    class Fake:
        profile=SimpleNamespace(provider="a",route="only")
        async def verify_public_route(self):
            self.verified=True
        async def stream(self,inputs,tools,final,cap):
            assert self.verified and not tools and len(inputs)==1
            yield "delta","GALPI_OK"
            yield "response",dict(status="completed",provider="a",route="only")
    fake=Fake()
    asyncio.run(ops.probe(fake))
    fake.profile.provider="b"
    with pytest.raises(RuntimeError,match="route_probe_failed"):
        asyncio.run(ops.probe(fake))
