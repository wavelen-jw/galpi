"""Use isolated member sessions and fresh PostgreSQL stores. No model or outbound mail."""

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from threading import Barrier

from galpi import collection_compile as compiler, collection_report as report
from galpi.backend.extraction import _OFFICE_SLOTS
from tests.galpi.test_collection_review import form, manager, project, site, browsers
from tests.galpi.test_collection_report import job
from tests.galpi.test_form_intake import base, guest, JOBS, invitation, send, start


def together(f):
    ready = Barrier(2)

    def enter(i):
        ready.wait(timeout=10)
        return f(i)

    with ThreadPoolExecutor(2) as workers:
        return list(workers.map(enter, (0, 1)))


def test_template_compare_and_swap_and_old_guest(manager, browsers):
    opened = start(manager, names=["사용 중", "미제출"]).json()
    endpoint = base + opened["id"]
    visitor = browsers()
    first, second = map(invitation, opened["targets"])
    receive = lambda link: visitor.post(guest + "receive", json=link).json()
    original = receive(first)
    inactive = receive(second)
    assert send(visitor, dict(first, version=original["version"])).is_success
    editions = [form(title="가상 동부"), form(title="가상 서부")]
    responses = together(
        lambda i: manager.post(
            endpoint + "/replace", headers={"X-Edition": "1"}, content=editions[i]
        )
    )
    assert sorted(r.status_code for r in responses) == [200, 409]
    ok = next(i for i, r in enumerate(responses) if r.is_success)
    assert responses[ok].json()["updated"] == 1 and responses[ok].json()["edition"] == 2
    assert receive(first)["file"] == original["file"]
    assert base64.b64decode(receive(second)["file"]) == editions[ok]
    assert send(visitor, dict(second, version=inactive["version"])).status_code == 409
    with manager.web.db() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM galpi_form_packets WHERE parent=? AND kind='edition'",
                (opened["id"],),
            ).fetchone()[0]
            == 1
        )


def test_busy_does_not_mislabel_or_duplicate_submission(manager, browsers):
    b = start(manager, names=["가람시"]).json()
    client = browsers()
    auth = invitation(b["targets"][0])
    auth["version"] = client.post(guest + "receive", json=auth).json()["version"]
    with _OFFICE_SLOTS, _OFFICE_SLOTS:
        assert send(client, auth).status_code == 429
        assert manager.get(JOBS + "/" + b["id"]).json()["targets"][0]["history"] == []
    assert send(client, auth).json()["number"] == 1
    assert send(client, auth).status_code == 409


def test_simultaneous_override_and_report_edits(manager, project, job):
    path, key, target, deliver = project
    deliver(form(), 1)
    candidate = manager.get(path).json()["targets"][0]["review"]
    choice = dict(id=candidate, previous=None)
    results = together(
        lambda _: manager.post(path + "/" + target + "/accept", json=choice)
    )
    assert all(r.is_success for r in results)
    with manager.web.db() as db:
        assert (
            db.execute(
                "SELECT generation FROM collection_runs WHERE job=?", (key,)
            ).fetchone()[0]
            == 1
        )
    _, _, refresh = job
    version = refresh()["version"]
    edits = ["가상 검토안 가", "가상 검토안 나"]
    results = together(
        lambda i: manager.post(
            path + "/report",
            json=dict(action="save", version=version, edits={"overview": edits[i]}),
        )
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    winner = next(edits[i] for i, response in enumerate(results) if response.is_success)
    saved = refresh()
    assert (
        next(line["text"] for line in saved["lines"] if line["id"] == "overview")
        == winner
    )


def test_local_shutdown_preserves_retries_and_real_failures(
    manager, project, job, monkeypatch
):
    path, key, target, deliver = project
    bridge = manager.web.work.state.onedit
    deliver(form("교육 11명"), 1)
    status, _, refresh = job

    def stopped(*_):
        raise RuntimeError("cannot schedule new futures after shutdown")

    with monkeypatch.context() as patch:
        patch.setattr(report, "render", stopped)
        patch.setattr(compiler, "compile_ordered", stopped)
        for _ in range(3):
            assert refresh()["status"] == "pending"
            assert status()["recovery"] is None
            compiler.build(bridge, key)
            assert key in compiler.due(bridge.store)
    with monkeypatch.context() as patch:
        patch.setattr(report, "render", lambda *_: {"error": "integrity"})
        assert refresh()["status"] == "failed"
        assert status()["recovery"]["events"][0]["category"] == "integrity"


def test_new_workers_resume_after_process_exit(manager, project, job, monkeypatch):
    path, key, target, deliver = project
    deliver(form("교육 10명"), 1)
    _, change, refresh = job
    first = refresh()
    assert change("save", edits={"overview": "담당자 문장"}).is_success
    bridge = manager.web.work.state.onedit
    store = bridge.store
    # Kill only a disposable child in the rendering step, after a committed
    # claim. No inherited connections, cleanup handler or manual lease release.
    script = """
from types import SimpleNamespace
import asyncio, os, sys
from galpi.backend.store import Store
from galpi import collection_compile as c, collection_report as r
from scripts.galpi_eval_store import isolated_host
isolated_host()
bridge = SimpleNamespace(store=Store(sys.argv[1]))
def crash(*_):
    os._exit(73)
if sys.argv[3]=='report':
    r.render=crash
    asyncio.run(r.build(bridge,sys.argv[2]))
else:
    c.compile_ordered=crash
    c.build(bridge,sys.argv[2])
"""
    for kind in ["report", "compilation"]:
        result = subprocess.run(
            [sys.executable, "-c", script, str(store.root), key, kind],
            cwd=Path(__file__).resolve().parents[2],
            timeout=45,
        )
        assert result.returncode == 73
    assert not compiler.claim(store, key) and not report.claim(store, key)
    assert (
        manager.get(path).json()["report"]["current"]["source"]
        == first["current"]["source"]
    )
    # Advance only the workers' clock beyond both leases.
    later = report.now() + 310
    monkeypatch.setattr(report, "now", lambda: later)
    monkeypatch.setattr(compiler, "now", lambda: later)
    assert key in compiler.due(store) and key in report.due(store)
    monkeypatch.setattr(
        compiler, "compile_ordered", lambda *_: dict(hwpx=form("교육 10명"), pages=1)
    )
    together(lambda _: compiler.build(bridge, key))
    together(lambda _: asyncio.run(report.build(bridge, key)))
    board = manager.get(path).json()
    assert board["report"]["status"] == board["compilation"]["status"] == "ready"
    assert (
        next(row["text"] for row in board["report"]["lines"] if row["id"] == "overview")
        == "담당자 문장"
    )
    with store.db() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM collection_results WHERE job=?", (key,)
            ).fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT count(*) FROM collection_reports WHERE job=?", (key,)
            ).fetchone()[0]
            == 2
        )
