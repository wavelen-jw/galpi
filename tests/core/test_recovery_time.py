"""The extra wall time is reserved for a clean, explicit empty length exit only."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from galpi.core import engine, solar
from tests.core.test_context import prior, store
from tests.core.test_execution import read, run
from tests.core.test_solar_cutoff import Long, cut


class Timed(Long):
    timed_empty_recovery = solar._Provider.timed_empty_recovery


def slow_clock(monkeypatch):
    clock = SimpleNamespace(value=0)
    monkeypatch.setattr(engine, 'time', SimpleNamespace(monotonic=lambda: clock.value))
    return clock


def test_authoring_deadline_preserves_tool_window(monkeypatch, store):
    clock = slow_clock(monkeypatch)
    observed = []
    original = engine.Run.execute

    async def inspect(self):
        observed.append((self.deadline - self.started, self.access.until - self.started))
        await original(self)

    class LongDraft(Long):
        async def stream(self, *args):
            clock.value += 250
            async for event in super().stream(*args):
                yield event

    monkeypatch.setattr(engine.Run, "execute", inspect)
    row, _ = run(store, None, LongDraft(["완성"]))
    assert observed == [(420, 130)]
    assert row["status"] == "completed" and row["answer"] == "완성"


def test_deadline_replay_after_empty_length(monkeypatch, store):
    clock = slow_clock(monkeypatch)

    class Slow(Timed):
        async def stream(self, *args):
            clock.value += 266.503 if not self.calls else 91
            async for event in super().stream(*args):
                yield event

    wire = Slow([cut(usage=dict(input_tokens=22630, output_tokens=16384, total_tokens=39014),
                     output=[]), '최종'])
    row, events = run(store, None, wire)
    receipts = json.loads(row['receipts'])
    assert receipts[0]['recovery_extension_seconds'] == 266.503
    assert wire.calls[0][0] == wire.calls[1][0]
    assert [c[1:] for c in wire.calls] == [(False, 16384), (True, 32768)]
    assert (row['status'], row['answer']) == ('completed', '최종')
    assert sum(k == 'delta' for k, _ in events) == 1


@pytest.mark.parametrize('reason', ['partial', 'blank', 'tool', 'malformed', 'late', 'other',
                                    'interrupted', 'network', 'cancel', 'over_budget', 'no_receipt'])
def test_no_time_grant(monkeypatch, store, reason):
    clock = slow_clock(monkeypatch)

    class Slow(Timed):
        timed_empty_recovery = reason != 'other'

        async def stream(self, *args):
            clock.value += engine.TURN_SECONDS if reason == 'late' else 266
            if reason in ('interrupted', 'network', 'cancel', 'no_receipt'):
                self.calls.append(args)
                if reason == 'no_receipt':
                    return
                raise {'interrupted': TimeoutError, 'network': ConnectionError,
                       'cancel': asyncio.CancelledError}[reason]
            async for event in super().stream(*args):
                yield event

    action = {'partial': cut('미완'), 'blank': cut(' '), 'tool': cut(output=[read('T1')]),
              'malformed': cut(discarded_tool_markup=True),
              'over_budget': cut(usage=dict(input_tokens=260000, output_tokens=16384,
                                          total_tokens=276384))}.get(reason, cut())
    wire = Slow([action])
    row, events = run(store, None, wire)
    assert len(wire.calls) == 1 and row['status'] != 'completed'
    assert not any(k in ('tool', 'retry') for k, _ in events)
    assert 'recovery_extension_seconds' not in row['receipts']


@pytest.mark.parametrize('last', ['success', 'length', 'cancel', 'revoke'])
def test_after_lookup_without_reexecuting_tool(monkeypatch, store, last):
    clock = slow_clock(monkeypatch)

    class Slow(Timed):
        async def stream(self, *args):
            if len(self.calls) == 1:
                clock.value += 272
            if len(self.calls) == 2 and last == 'cancel':
                raise asyncio.CancelledError()
            async for event in super().stream(*args):
                if len(self.calls) == 2 and last == 'revoke' and event[0] == 'response':
                    with store.db() as db:
                        db.execute("update users set epoch=epoch+1 where id='self'")
                yield event

    wire = Slow([[read('T1')], cut(), cut() if last == 'length' else '답변'])
    row, events = run(store, prior(store, 'T1'), wire)
    assert row['status'] == dict(success='completed', length='incomplete',
                                 cancel='cancelled', revoke='cancelled')[last]
    assert len(wire.calls) == (2 if last in ('cancel', 'revoke') else 3)
    assert sum(k == 'tool' for k, _ in events) == 1
    assert row['answer'] == ('답변' if last == 'success' else '')
    assert row['receipts'].count('recovery_extension_seconds') <= 1
    with store.db() as db:
        assert db.execute("select count(*) from items where turn='Tactive' and kind='tool'").fetchone()[0] <= 1


def test_real_async_deadline_rescheduled(monkeypatch, store):
    monkeypatch.setattr(engine, 'TURN_SECONDS', .6)

    class Slow(Timed):
        async def stream(self, *args):
            await asyncio.sleep(.38)
            async for event in super().stream(*args):
                yield event

    wire = Slow([cut(), '답변'])
    row, _ = run(store, None, wire)
    assert row['status'] == 'completed' and len(wire.calls) == 2
    assert 0 < json.loads(row['receipts'])[0]['recovery_extension_seconds'] < .6
