"""One report version at a time. All providers and HWPX inputs here are synthetic."""

import asyncio
import os
from types import SimpleNamespace

import pytest

from galpi import collection_recovery as recovery, collection_report as report
from tests.galpi.test_collection import browsers, manager, site, ROOT
from tests.galpi.test_collection_engine import native
from tests.galpi.test_collection_report import (
    OUTLINE, advance_report, dump_inputs, enable, job, line, revoke, sample,
)
from tests.galpi.test_collection_review import form, project


def test_worker_recovers_first_invalid_manuscript_without_another_action(manager, project, job, advance_report):
    provider = manager.web.models.allowed["luna"]
    status, _, refresh = job
    enable(job)
    project[-1](form("교육 20명"), 1)
    provider.replies.extend(["초안", OUTLINE.replace("{M1}", "9999명"), "재작성", OUTLINE])
    first = refresh()
    assert not first["current"] and first["recovery"]["events"][0]["category"] == "number"
    advance_report(first)

    async def observe():
        async with report.attached(manager.web.work.state.onedit), asyncio.timeout(20):
            while (state := await asyncio.to_thread(status))["status"] == "pending":
                await asyncio.sleep(0.05)
            return state

    ready = asyncio.run(observe())
    assert ready["status"] == "ready" and ready["recovery"]["state"] == "recovered"
    assert ready["version"] == first["version"] and "20명" in line(ready, "analysis")["text"]
    assert len(provider.inputs) == 4 and "9999명" not in dump_inputs(provider.inputs[2:])
    assert first["recovery"]["events"][0]["reason"] in dump_inputs(provider.inputs[2])


def test_automatic_retries_stop_with_previous_confirmed_file_and_manual_fallback(
    manager, project, job, advance_report, monkeypatch
):
    path, key, _, deliver = project
    status, change, refresh = job
    store = manager.web.work.state.store
    deliver(form("교육 20명"), 1)
    refresh()
    assert change("confirm").is_success
    previous = status()["current"]
    url = path + "/files/" + previous["source"] + "/download"
    saved = manager.get(url).content
    deliver(form("교육 25명"), 2)
    monkeypatch.setattr(report, "render", lambda *_: dict(error="layout"))
    for n, delay in enumerate(recovery.DELAYS, 1):
        scheduled = refresh()
        progress = scheduled["recovery"]
        assert scheduled["status"] == "pending" and progress["state"] == "scheduled"
        assert len(progress["events"]) == n and progress["nextAt"] == progress["events"][-1]["time"] + delay
        assert scheduled["current"] == previous and scheduled["waiting"] == 1
        assert change("confirm").status_code == change("retry").status_code == 409
        assert report.claim(store, key) is None and key not in report.due(store)
        advance_report(scheduled)
        assert key in report.due(store)
    stopped = refresh()
    assert stopped["status"] == "failed" and stopped["recovery"]["state"] == "stopped"
    assert len(stopped["recovery"]["events"]) == len(recovery.DELAYS) + 1
    assert "온편집" in stopped["error"] and "다시 작성" in stopped["error"]
    assert stopped["current"] == previous and manager.get(url).content == saved
    assert key not in report.due(store) and refresh() == stopped
    assert change("retry").is_success and not status()["recovery"]
    monkeypatch.setattr(report, "render", lambda _, text: sample(text))
    fixed = refresh()
    assert fixed["status"] == "ready" and "25명" in line(fixed, "metrics")["text"]
    assert fixed["confirmed"] == [previous] and manager.get(url).content == saved


def test_new_edition_cancels_old_delay_and_late_failure(manager, project, job, monkeypatch):
    _, key, _, deliver = project
    status, _, refresh = job
    store = manager.web.work.state.store
    deliver(form("교육 20명"), 1)
    monkeypatch.setattr(report, "render", lambda *_: dict(error="layout"))
    old = refresh()
    assert old["recovery"]["state"] == "scheduled"
    deliver(form("교육 25명"), 2)
    assert not status()["recovery"]

    def delayed_failure(_, text):
        assert "25명" in text
        deliver(form("교육 30명"), 3)
        return dict(error="layout")

    monkeypatch.setattr(report, "render", delayed_failure)
    changed = refresh()
    assert changed["version"] == old["version"] + 2 and not changed["recovery"]
    monkeypatch.setattr(report, "render", lambda _, text: sample(text))
    ready = refresh()
    assert ready["status"] == "ready" and "30명" in line(ready, "metrics")["text"]
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM collection_reports WHERE job=?", (key,)).fetchone()[0] == 1


def test_retry_claim_is_exclusive_and_old_lease_cannot_publish_failure(manager, project, job, advance_report, monkeypatch):
    _, key, _, deliver = project
    status, _, refresh = job
    store = manager.web.work.state.store
    deliver(form("교육 20명"), 1)
    monkeypatch.setattr(report, "render", lambda *_: dict(error="timeout"))
    scheduled = refresh()
    assert scheduled["recovery"]["events"][0]["code"] == "timeout"
    advance_report(scheduled)
    old, _ = report.claim(store, key)
    assert old["recovery"] == scheduled["recovery"]["events"][0]
    assert status()["recovery"]["state"] == "running"
    assert report.claim(store, key) is None and key not in report.due(store)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE collection_report_runs SET expires=0 WHERE job=?", (key,))
    monkeypatch.setattr(report, "render", lambda _, text: sample(text))
    ready = refresh()
    assert ready["status"] == "ready" and ready["recovery"]["state"] == "recovered"
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        recovery.record(db, old, *recovery.failure("layout"))
    assert status() == ready


def test_retry_rechecks_access_and_never_persists_transport_details(
    manager, project, job, advance_report, monkeypatch, caplog
):
    path, key, _, deliver = project
    _, _, refresh = job
    store = manager.web.work.state.store
    provider = manager.web.models.allowed["luna"]
    original = provider.stream
    enable(job)
    deliver(form("교육 20명", optional="철회한 자료"), 1)

    async def broken(*args):
        yield "delta", "작성 중"
        raise TimeoutError("노출 금지 오류 상세")

    monkeypatch.setattr(provider, "stream", broken)
    scheduled = refresh()
    assert scheduled["recovery"]["events"][0]["code"] == "connection"
    with store.db() as db:
        problem = db.execute("SELECT problem FROM collection_report_runs WHERE job=?", (key,)).fetchone()[0]
    assert "노출 금지" not in problem + dump_inputs(scheduled) + caplog.text
    revoke(manager, path)
    advance_report(scheduled)
    monkeypatch.setattr(provider, "stream", original)
    provider.replies.extend(["재작성", OUTLINE])
    ready = refresh()
    assert ready["status"] == "ready" and ready["aiSources"] == 0
    assert "철회한 자료" not in dump_inputs(provider.inputs)


def test_layout_retry_keeps_verified_manuscript_without_new_ai_call(manager, project, job, monkeypatch):
    provider = manager.web.models.allowed["luna"]
    enable(job)
    project[-1](form("교육 20명"), 1)
    provider.replies.extend(["초안", OUTLINE])
    rendered = []

    def temporary(_, text):
        rendered.append(text)
        return dict(error="layout") if len(rendered) == 1 else sample(text)

    monkeypatch.setattr(report, "render", temporary)
    ready = job[2]()
    assert ready["status"] == "ready" and ready["recovery"]["state"] == "recovered"
    assert len(provider.inputs) == len(rendered) == 2 and rendered[0] == rendered[1]


@pytest.mark.parametrize("reply,category,retry", [
    (None, "empty", True),
    ([], "empty", True),
    ([{"type": "refusal", "refusal": "거절"}], "refused", False),
])
def test_no_terminal_response_or_empty_text_can_retry_but_refusal_cannot(
    manager, project, job, monkeypatch, reply, category, retry
):
    provider = manager.web.models.allowed["luna"]
    enable(job)
    project[-1](form("교육 20명"), 1)

    async def stream(*args):
        if reply is not None:
            yield "response", dict(status="completed", output=[dict(role="assistant", type="message", content=reply)])

    monkeypatch.setattr(provider, "stream", stream)
    result = job[2]()
    assert result["recovery"]["events"][0]["category"] == category
    assert result["status"] == ("pending" if retry else "failed") and not result["current"]


def test_explicit_refusal_in_partial_output_is_terminal(manager, project, job, monkeypatch):
    provider = manager.web.models.allowed["luna"]
    enable(job)
    project[-1](form("교육 20명"), 1)

    async def stream(inputs, tools, final, cap):
        yield "response", dict(
            status="incomplete", usage={"output_tokens": cap}, incomplete_details={"reason": "max_output_tokens"},
            output=[dict(role="assistant", type="message", content=[
                dict(type="output_text", text="일부 문장"), dict(type="refusal", refusal="거절"),
            ])],
        )

    monkeypatch.setattr(provider, "stream", stream)
    result = job[2]()
    assert result["status"] == "failed" and result["recovery"]["events"][0]["category"] == "refused"


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL only")
def test_retry_schedule_survives_postgres_restore_and_restart(
    manager, project, job, advance_report, monkeypatch, tmp_path
):
    from galpi.backend.store import Store
    from tests.galpi.test_pg_backup import restored_store

    _, key, _, deliver = project
    root = manager.web.work.state.store.root
    owner = manager.headers["X-Galpi-Workspace"]
    deliver(form("교육 20명"), 1)
    monkeypatch.setattr(report, "render", lambda *_: dict(error="layout"))
    scheduled = job[2]()

    def restart(restored_root):
        store = Store(restored_root)
        report.backfill(store)
        with store.db() as db:
            status = report.describe(store, db, key, owner)
        assert status["recovery"] == scheduled["recovery"] and key not in report.due(store)
        advance_report(status)
        assert key in report.due(store)
        asyncio.run(report.build(SimpleNamespace(store=store), key))
        with store.db() as db:
            return report.describe(store, db, key, owner)

    # Reopen the restored database twice, leaving the original queue untouched.
    with restored_store(root, tmp_path, monkeypatch) as restored:
        scheduled = restart(restored.root)
        assert scheduled["status"] == "pending" and len(scheduled["recovery"]["events"]) == 2
        monkeypatch.setattr(report, "render", lambda _, text: sample(text))
        ready = restart(restored.root)
        assert ready["status"] == "ready" and ready["recovery"]["state"] == "recovered"
        assert "20명" in line(ready, "metrics")["text"]
    assert job[0]()["recovery"]["events"] == scheduled["recovery"]["events"][:1]


def test_partial_is_local_only_after_number_failure(manager, project, job, advance_report):
    provider = manager.web.models.allowed["luna"]
    _, _, _, deliver = project
    _, _, refresh = job
    deliver(form("교육 20명"), 1)
    old = refresh()["current"]
    enable(job)
    for i in range(len(recovery.DELAYS) + 1):
        provider.replies.extend(["초안", OUTLINE.replace("{M1}", "9999명")])
        result = refresh()
        if i < len(recovery.DELAYS):
            advance_report(result)
    assert result["status"] == "failed" and result["current"] == old
    assert "20명" in result["partial"]["text"] and "9999" not in str(result["partial"])


def test_once_can_withdraw_before_retry(manager, project, job):
    _, _, _, deliver = project
    _, change, refresh = job
    provider = manager.web.models.allowed["luna"]
    deliver(form("교육 20명"), 1)
    first = refresh()
    assert change("save", once=True, ai=True, aiFullText=True, aiModel=first["aiModel"],
                  aiBinding=first["aiBinding"]).is_success
    provider.replies.extend(["초안", OUTLINE.replace("{M1}", "9999명")])
    pending = refresh()
    assert pending["oncePending"] and pending["recovery"]["state"] == "scheduled"
    assert change("save", ai=False).is_success
    result = refresh()
    assert result["status"] == "ready" and not result["aiUsed"] and not result["oncePending"]
    assert len(provider.inputs) == 2


def test_sandbox_denial_stops_only_report(manager, project, job, monkeypatch):
    status, _, refresh = job
    project[-1](form("교육 20명"), 1)
    ready = refresh()
    assert ready["status"] == "ready"
    project[-1](form("교육 25명"), 2)
    monkeypatch.setattr(report, "render", lambda *_: {"error": "sandbox"})
    failed = refresh()
    assert failed["status"] == "failed" and failed["current"] == ready["current"]
    assert failed["recovery"]["events"][-1]["code"] == "sandbox"
    assert not failed["recovery"]["nextAt"] and status()["status"] == "failed"


def test_report_role_handoff_with_native_download(native, manager, project, monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile
    from pathlib import Path
    from galpi.backend.extraction import _xml

    # The site fixture serves a dummy index in a temporary directory.
    Path("dist/onedit.json").write_bytes((ROOT / "dist/onedit.json").read_bytes())
    store = manager.web.work.state.store
    bridge = SimpleNamespace(**vars(native), store=store)
    path, _, _, deliver = project
    deliver(form("교육 20명"), 1)

    async def run():
        monkeypatch.setenv("GALPI_REPORT_WORKER", "0")
        async with report.attached(None):
            assert manager.get(path).json()["report"]["status"] == "pending"
        monkeypatch.setenv("GALPI_REPORT_WORKER", "1")
        async with report.attached(bridge), asyncio.timeout(150):
            while (state := manager.get(path).json()["report"])["status"] == "pending":
                await asyncio.sleep(0.1)
            return state

    state = asyncio.run(run())
    assert state["status"] == "ready" and state["current"]["pages"] == 1
    response = manager.get(path + "/files/" + state["current"]["source"] + "/download")
    assert response.status_code == 200
    with ZipFile(BytesIO(response.content)) as package:
        assert "20명" in "".join(_xml(package, "Contents/section0.xml").itertext())
    assert not manager.web.models.allowed["luna"].inputs


def test_invalid_report_role_never_claims(monkeypatch):
    async def run():
        async with report.attached(None):
            pytest.fail("invalid role accepted")

    monkeypatch.setenv("GALPI_REPORT_WORKER", "typo")
    with pytest.raises(ValueError, match="GALPI_REPORT_WORKER"):
        asyncio.run(run())


def test_report_queue_notice_is_reversible(manager, project, job):
    from galpi import report_worker as monitor

    path, key, _, deliver = project
    store = manager.web.work.state.store
    status, _, refresh = job
    deliver(form("교육 20명"), 1)
    first = refresh()
    assert first["status"] == "ready" and not first["notice"]
    deliver(form("교육 25명"), 2)
    with store.db() as db:
        stamp, _ = monitor.signal(db)
        db.execute("UPDATE collection_report_runs SET requested=? WHERE job=?", (stamp-30, key))
    state = status()
    assert state["status"] == "pending" and state["notice"] == "unavailable"
    assert state["current"] == first["current"]
    assert manager.get(path.rsplit("/", 1)[0]).json()[0]["reportNotice"] == "unavailable"
    monitor.pulse(store)
    assert status()["notice"] is None
    assert "reportNotice" not in manager.get(path.rsplit("/", 1)[0]).json()[0]
    with store.db() as db:
        db.execute("UPDATE collection_report_runs SET requested=? WHERE job=?", (stamp-310, key))
        metrics = monitor.metrics(db)
        assert metrics["online"] and metrics["oldestSeconds"] >= 310
        assert metrics["pending"] == 1 and metrics["leased"] == 0
    assert status()["notice"] == "delayed"
    assert manager.get(path.rsplit("/", 1)[0]).json()[0]["reportNotice"] == "delayed"
    with store.db() as db:
        db.execute("UPDATE settings SET value=? WHERE name=?", (str(stamp-20), monitor.KEY))
    assert status()["notice"] == "unavailable"
    monitor.pulse(store)
    final = refresh()
    assert final["status"] == "ready" and not final["notice"]
    assert final["version"] == state["version"] and final["current"] != first["current"]
    with store.db() as db:
        assert monitor.metrics(db)["pending"] == 0


def test_report_only_launcher(monkeypatch):
    from galpi import report_worker as monitor

    monkeypatch.setattr(monitor.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    launched = []
    monkeypatch.setattr(monitor.os, "execv", lambda exe, args: launched.append(args))
    assert monitor.serve(8012) == 1 and not launched
    for name in ("GALPI_ROLE", "GALPI_WORKER_QUEUES", "GALPI_WORKER_SLOTS", "GALPI_REPORT_WORKER", "WEB_CONCURRENCY"):
        monkeypatch.setenv(name, "untrusted")
    monkeypatch.setattr(monitor.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0))
    monitor.serve(8012)
    assert launched[0][5:9] == ["--host", "127.0.0.1", "--port", "8012"]
    assert os.environ["GALPI_ROLE"] == "worker" and os.environ["GALPI_WORKER_QUEUES"] == "report"
    assert os.environ["GALPI_REPORT_WORKER"] == os.environ["GALPI_WORKER_SLOTS"] == "1"


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="disposable PostgreSQL only")
def test_dedicated_process_resumes_one_report(native, manager, project, tmp_path):
    """Real loopback worker with an offline provider and a separate manager process."""
    import json
    import socket
    import subprocess
    import sys
    import time
    from galpi.backend.store import Store

    path, key, _, deliver = project
    store = manager.web.work.state.store
    assert store.root.resolve() == tmp_path / "work"
    Store(tmp_path / "preview")
    (tmp_path / "empty.json").write_text("[]")
    env = {k: os.environ[k] for k in ("PGHOST", "PGDATABASE", "PATH", "HOME", "CHROME_BIN",
                                      "GALPI_ONEDIT_DEV_KIT") if k in os.environ}
    env.update(GALPI_HOME=str(tmp_path), GALPI_CLOSED_MODE="1", GALPI_CONNECTORS_MODE="closed",
               GALPI_ACCOUNT_DELIVERY="screen", GALPI_TOOL_BUNDLES="0", CHATNEXT_EMBEDDING="lexical",
               GALPI_ONEDIT_HOST_ORIGIN="https://galpi.test", GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.galpi.test")
    cmd = [sys.executable, "-m", "galpi.report_worker"]
    deliver(form("교육 20명"), 1)
    with store.db() as db:
        db.execute("UPDATE collection_report_runs SET requested=requested-30 WHERE job=?", (key,))
    assert manager.get(path).json()["report"]["notice"] == "unavailable"

    def inspect(code):
        result = subprocess.run([*cmd, "status"], env=env, cwd=ROOT, stdout=subprocess.PIPE, timeout=20)
        assert result.returncode == code
        return json.loads(result.stdout)

    assert inspect(1)["pending"] == 1
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen([*cmd, "serve", "--port", str(port)], env=env, cwd=ROOT)
    try:
        deadline = time.monotonic() + 145
        while (state := manager.get(path).json()["report"])["status"] == "pending":
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(.5)
        assert state["status"] == "ready" and state["current"]["pages"] == 1 and not state["notice"]
        assert inspect(0)["pending"] == 0
        with store.db() as db:
            assert db.execute("SELECT count(*) FROM collection_reports WHERE job=?", (key,)).fetchone()[0] == 1
        assert not manager.web.models.allowed["luna"].inputs
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=35)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
