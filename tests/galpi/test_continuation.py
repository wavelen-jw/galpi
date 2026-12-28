"""Continuation boundaries and fast recovery, with synthetic text only."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from galpi import partial
from galpi.backend import runs
from galpi.backend.store import Store, dump


@pytest.mark.parametrize("cut", [1, 5, 16, 200])
def test_join_across_chunks_preserves_new_text_and_provider_packet(cut):
    previous = "1. 항목\n- 확인 절차는 방문 당일 담당자가 직접"
    anchor = previous.splitlines()[-1]
    raw = anchor + " 확인한다.\n\n2. 다음 항목"
    packet = {"output": [{"body": raw}]}

    async def events():
        for i in range(0, len(raw), cut):
            yield "delta", raw[i:i + cut]
        yield "response", packet

    async def read():
        return [item async for item in partial.joined(events(), previous)]

    result = asyncio.run(read())
    assert "".join(v for k, v in result if k == "delta") == raw[len(anchor):]
    assert result[-1] == ("response", packet) and packet["output"][0]["body"] == raw


def test_conservative_exact_alignment():
    assert partial.novel("기준 2026", "2026년 집행") == "2026년 집행"
    assert partial.novel("지급 대상은 교직원 12명", "지급 대상은 교직원 13명") == "지급 대상은 교직원 13명"
    assert partial.novel("중간 문단에 같은 문장이 존재합니다. 맨 끝", "중간 문단에 같은 문장이 존재합니다. 다음") == "중간 문단에 같은 문장이 존재합니다. 다음"
    assert partial.novel("회의 준비", "회의 준비 사항") == " 사항"


def test_second_crash_recovers_only_the_linked_authorized_chain(tmp_path):
    store = Store(tmp_path)
    with store.db() as db:
        for turn, parent, text, link in [
            ("old", None, "unrelated", None), ("first", "old", "앞부", None),
            ("second", "first", "분과 중간", "first"),
        ]:
            receipt = dict(operation="partial_answer", resumeOf=link)
            db.execute("""INSERT INTO turns(id,parent,owner,epoch,provider,status,question,answer,receipts,attachments)
                VALUES(?,?,'me',1,'local','interrupted',?,?,?,'[]')""",
                (turn, parent, "원래 질문" if turn == "first" else "다른 요청", text, dump([receipt])))
        head = db.execute("SELECT * FROM turns WHERE id='second'").fetchone()
        req = SimpleNamespace(resume_of="second", files=[])
        def recover(blocked):
            return partial.resume(db, "me", head, req, "local", 1, blocked)
        assert recover(set()) == {"original_question": "원래 질문", "unfinished_answer": "앞부분과 중간"}
        with pytest.raises(HTTPException):
            recover({"first"})
        db.execute("INSERT INTO withheld(owner,turn) VALUES('me','first')")
        with pytest.raises(HTTPException):
            recover(set())


def test_fast_detection_requires_continuous_observation(tmp_path, monkeypatch):
    store = Store(tmp_path)
    clock = [100]
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(runs, "now", lambda: clock[0])
    watch = runs.PeerWatch()
    with store.db() as db:
        for turn, worker in [("lost", "stream-a"), ("live", "stream-b"), ("legacy", "web-old")]:
            db.execute("INSERT INTO turns(id,status,answer) VALUES(?,'running','saved')", (turn,))
            runs.start(db, turn, worker)
    for clock[0] in (100,102,110,112,114,116):
        runs.heartbeat(store, "stream-b", ("live",))
        runs.heartbeat(store, "stream-c", (), watch)
        with store.db() as db:
            statuses = dict(db.execute("SELECT id,status FROM turns"))
            assert statuses["live"] == statuses["legacy"] == "running"
            assert statuses["lost"] == ("interrupted" if clock[0] == 116 else "running")


@pytest.mark.parametrize("fast", [False, True])
def test_stop_survives_worker_loss(tmp_path, monkeypatch, fast):
    store = Store(tmp_path)
    clock = [100]
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(runs, "now", lambda: clock[0])
    watch = runs.PeerWatch()
    with store.db() as db:
        for turn in ("stopped", "lost"):
            db.execute("""INSERT INTO turns(id,status,answer,owner,provider,epoch,attachments,receipts)
                VALUES(?,'running','saved','me','local',1,'[]',?)""",
                (turn, dump([dict(operation="partial_answer")])))
            runs.start(db, turn, "stream-a")
        db.execute("UPDATE run_leases SET cancelled=1 WHERE turn='stopped'")
    for clock[0] in ((100, 102, 104, 106) if fast else (124,)):
        runs.heartbeat(store, "stream-b", (), watch)
    with store.db() as db:
        assert dict(db.execute("SELECT id,status FROM turns")) == {
            "lost": "interrupted", "stopped": "cancelled"}
        head = db.execute("SELECT * FROM turns WHERE id='stopped'").fetchone()
        with pytest.raises(HTTPException):
            partial.resume(db, "me", head, SimpleNamespace(resume_of="stopped", files=[]),
                           "local", 1, set())
