"""Synthetic editions for the collection report state machine. Native layout has separate tests."""

import asyncio
import json

import pytest

from galpi import collection_analysis as facts, collection_report as report, collection_compile as compilation
from tests.galpi.test_accounts import SECOND, register
from tests.galpi.test_collection_review import form, project, manager, site, browsers


def sample(text):
    return dict(hwpx=form(text), pages=1, overflow=False)


@pytest.fixture
def job(manager, project, monkeypatch):
    path, key, target, deliver = project
    bridge = manager.web.work.state.onedit
    monkeypatch.setattr(report, "render", lambda _, text: sample(text))

    def status():
        return manager.get(path).json()["report"]

    def change(action, **kw):
        version = kw.pop("version", status()["version"])
        return manager.post(path + "/report", json=dict(version=version, action=action, **kw))

    def refresh():
        asyncio.run(report.build(bridge, key))
        return status()

    return status, change, refresh


def line(state, key):
    return next(x for x in state["lines"] if x["id"] == key)


def test_preprinted_totals_and_comments_are_not_responses():
    base = form(rows=[("참고 인원", "100명"), ("실적", ""), ("안내", "기준일에 맞춰 작성")])
    reply = form(rows=[("참고 인원", "100명"), ("실적", "0명"), ("안내", "기준일에 맞춰 작성")])
    data = facts.analyze(reply, dict(facts.fields(base)))
    assert data["amounts"] == [("실적", "0", "명")] and not data["entries"]


def test_different_units_cases_and_instructions():
    data = form(
        rows=[
            ("사례명", "교육 인원(명)", "절감 시간(시간)"),
            ("문서 분류", "1,000", "2.5"),
            ("일정 관리", "15", "1"),
            ("합계", "1015", "3.5"),
        ]
    )
    rows = [dict(name="가람", **facts.analyze(data))]
    totals, examples = facts.aggregate(rows, "절감 시간을 중심으로")
    assert totals == ["절감 시간 합계 3.5시간", "교육 인원 합계 1,015명", "사례 2건"]
    assert any("가람" in s for s in examples)
    more = dict(name="누리", **facts.analyze(form("50분", "절감 시간")))
    totals, _ = facts.aggregate([*rows, more], "교육 인원 중심")
    assert totals[0].startswith("교육 인원") and any("50분" in t for t in totals)
    assert not any("53.5" in t for t in totals)


@pytest.mark.parametrize(
    "value", ["해당 없음", "자율", "5~10명", "20명 중 5명", "2026-11-15", "45%", "월 3회 이상"]
)
def test_never_guess_ambiguous_quantities(value):
    assert not facts.analyze(form(value))["amounts"]


def test_reviewed_editions_and_recontact_do_not_trigger_unnecessary_work(manager, project, job, monkeypatch):
    status, change, refresh = job
    path, key, target, deliver = project
    assert not status()
    deliver(form(), 1)
    assert not status()
    calls = []
    original = facts.analyze
    monkeypatch.setattr(facts, "analyze", lambda raw, template: calls.append(1) or original(raw, template))
    twenty = form("교육 20명")
    deliver(twenty, 2)
    assert status()["waiting"] == 1
    first = refresh()
    assert first["status"] == "ready" and first["current"]["pages"] == 1
    deliver(twenty, 3)
    deliver(form(" ", optional="정정"), 4)
    assert status() == first
    other = manager.get(path).json()["targets"][1]["id"]
    deliver(form("교육 0명"), 5, agency=other)
    assert status()["waiting"] == 1
    second = refresh()
    assert "20명" in line(second, "metrics")["text"] and "10명" in line(second, "metrics")["text"]
    assert "보완 필요 1곳" in line(second, "actions")["text"]
    assert len(calls) == 2
    assert change("save", instruction="인원 우선").is_success
    assert refresh()["instruction"] == "인원 우선"
    assert len(calls) == 2


def test_preserve_confirmation_conflict_keep_and_reset(manager, browsers, project, job):
    status, change, refresh = job
    path, key, target, deliver = project
    deliver(form("교육 20명"), 1)
    first = refresh()
    assert change("save", edits={"unknown": "x"}).status_code == 422
    assert change("save", edits={"metrics": "\n"}).status_code == 422
    assert change("save", edits=dict(overview="안내 문장", metrics="정기 교육 20명")).is_success
    signed = refresh()
    assert change("confirm").is_success
    source = signed["current"]["source"]
    url = path + "/files/" + source + "/download"
    original = manager.get(url).content
    other = browsers()
    register(other, SECOND)
    assert other.get(url).status_code == 404
    assert (
        other.post(path + "/report", json=dict(version=signed["version"], action="confirm")).status_code
        == 404
    )
    assert change("confirm", version=first["version"]).status_code == 409
    deliver(form("교육 25명"), 2)
    assert status()["waiting"] == 1 and status()["current"]["source"] == source
    assert change("confirm").status_code == 409
    state = refresh()
    assert state["status"] == "review" and len(state["confirmed"]) == 1
    assert not state["current"]["confirmed"] and change("confirm").status_code == 409
    assert line(state, "overview")["text"] == "안내 문장" and not line(state, "overview")["proposal"]
    assert "25명" in line(state, "metrics")["proposal"]
    assert change("keep", line="metrics").is_success
    kept = refresh()
    assert kept["status"] == "ready" and line(kept, "metrics")["text"] == "정기 교육 20명"
    assert change("reset", line="metrics").is_success
    current = refresh()
    assert "25명" in line(current, "metrics")["text"]
    assert manager.get(url).content == original
    assert original != manager.get(path + "/files/" + current["current"]["source"] + "/download").content


def test_coalescing_stale_publication_and_expired_leases(manager, project, job, monkeypatch):
    path, key, target, deliver = project
    status, change, refresh = job
    store = manager.web.work.state.store
    deliver(form("교육 10명"), 1)
    deliver(form("교육 20명"), 2)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM collection_report_runs WHERE job=?", (key,))
    report.backfill(store)
    report.backfill(store)
    stale, items = report.claim(store, key)
    assert not report.claim(store, key)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE collection_report_runs SET expires=0 WHERE job=?", (key,))

    def interleave(_, text):
        assert "20명" in text
        deliver(form("교육 25명"), 3)
        return sample(text)

    monkeypatch.setattr(report, "render", interleave)
    mid = refresh()
    assert mid["status"] == "pending" and mid["current"] is None
    monkeypatch.setattr(report, "render", lambda _, text: sample(text))
    assert "25명" in line(refresh(), "metrics")["text"]
    with pytest.raises(compilation.Superseded):
        report.publish(store, stale, items, [], sample("교육 10명"), False)
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM collection_reports").fetchone()[0] == 1


def test_overflow_reduces_examples_but_not_user_content(manager, project, job, monkeypatch):
    path, key, target, deliver = project
    status, change, refresh = job
    deliver(form("교육 20명"), 1)
    attempts = []

    def fit(_, text):
        attempts.append(text)
        if "주요 제출 사례" in text:
            return dict(error="overflow")
        return sample(text)

    monkeypatch.setattr(report, "render", fit)
    first = refresh()
    assert len(attempts) >= 2 and "20명" in attempts[-1]
    assert first["status"] == "ready"
    assert change("save", edits={"overview": "보존할 긴 문장"}).is_success
    monkeypatch.setattr(report, "render", lambda _, text: dict(error="overflow"))
    failed = refresh()
    assert failed["status"] == "failed" and "한 쪽" in failed["error"]
    assert failed["current"] == first["current"] and line(failed, "overview")["text"] == "보존할 긴 문장"
    assert change("retry").is_success
    monkeypatch.setattr(report, "render", lambda _, text: dict(sample(text), pages=2))
    assert refresh()["status"] == "failed"
    assert change("save", edits={"overview": "짧은 문장"}).is_success
    monkeypatch.setattr(report, "render", lambda _, text: sample(text))
    fixed = refresh()
    assert fixed["status"] == "ready" and line(fixed, "overview")["text"] == "짧은 문장"


def test_opt_in_model_grant_and_unsupported_claim(manager, project, job):
    path, key, target, deliver = project
    status, change, refresh = job
    provider = manager.web.models.allowed["luna"]
    deliver(form("비공개부서 20명", optional="담당자만 볼 비공개 자료"), 1)
    first = refresh()
    assert first["aiModel"] and not provider.inputs
    assert change("save", ai=True, aiModel=first["aiModel"], aiBinding="wrong").status_code == 409
    assert change("save", ai=True, aiModel=first["aiModel"], aiBinding=first["aiBinding"]).is_success
    provider.replies.append(json.dumps(dict(summary="반영 기관의 교육 실적을 중심으로 검토", basis=["M1"])))
    assisted = refresh()
    assert assisted["aiUsed"] and line(assisted, "analysis")["text"].startswith("반영 기관")
    wire = json.dumps(provider.inputs, ensure_ascii=False)
    assert "비공개" not in wire and "20명" in wire and target not in wire
    deliver(form("교육 25명"), 2)
    provider.replies.append(json.dumps(dict(summary="추정 결과는 1000명", basis=["M1"])))
    second = refresh()
    assert not second["aiUsed"] and "25명" in line(second, "metrics")["text"]
    assert len(provider.inputs) == 2
    assert change("save", ai=False).is_success
    assert not refresh()["aiUsed"] and len(provider.inputs) == 2


def test_cover_requires_same_current_manifest_and_owner(manager, project, job, monkeypatch, browsers):
    path, key, target, deliver = project
    status, change, refresh = job
    deliver(form("교육 20명"), 1)
    active = refresh()
    url = path + "/report/" + active["current"]["source"] + "/download"
    assert manager.get(url).status_code == 409
    monkeypatch.setattr(compilation, "compile_ordered", lambda *_: sample("취합본"))
    compilation.build(manager.web.work.state.onedit, key)
    other = browsers()
    register(other, SECOND)
    assert other.get(url).status_code == 404

    def slow(_, items, cover=False):
        assert cover and len(items) == 2
        deliver(form("교육 25명"), 2)
        return sample("이전 취합본")

    monkeypatch.setattr(compilation, "compile_ordered", slow)
    assert manager.get(url).status_code == 409
    assert manager.get(url).status_code == 409
