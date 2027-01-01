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
    monkeypatch.setattr(report.weekly, "cover_overflows", lambda *_: False)

    def status():
        return manager.get(path).json()["report"]

    def change(action, **kw):
        version = kw.pop("version", status()["version"])
        return manager.post(path + "/report", json=dict(version=version, action=action, **kw))

    def refresh():
        asyncio.run(report.build(bridge, key))
        return status()

    return status, change, refresh


@pytest.fixture
def advance_report(monkeypatch):
    from galpi import collection_review

    clock = [report.now()]
    for mod in (report, report.recovery, collection_review):
        monkeypatch.setattr(mod, "now", lambda: clock[0])

    def advance(state):
        scheduled = state["recovery"]["nextAt"]
        assert scheduled > clock[0]
        clock[0] = scheduled

    return advance


def line(state, key):
    return next(x for x in state["lines"] if x["id"] == key)


@pytest.mark.parametrize("title,interim,expected", [
    ("추진 현황", True, "추진 현황 중간결과"),
    ("분기별 실적 취합", False, "분기별 실적 종합결과"),
    ("실적 취합 결과", True, "실적 취합 중간결과"),
    ("성과 중간 결과", True, "성과 중간결과"),
    ("성과 중간결과", False, "성과 종합결과"),
    ("결과 분석", False, "결과 분석 종합결과"),
])
def test_result_title_has_one_stage_label(title, interim, expected):
    assert report.result_title(title, interim) == expected
    assert report.result_title(expected, interim) == expected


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
    assert status()["status"] == "waiting" and not status()["current"]
    deliver(form(), 1)
    assert status()["status"] == "waiting" and not status()["current"]
    calls = []
    original = facts.analyze
    monkeypatch.setattr(facts, "analyze", lambda raw, template: calls.append(1) or original(raw, template))
    twenty = form("교육 20명")
    deliver(twenty, 2)
    assert status()["waiting"] == 1
    first = refresh()
    assert first["status"] == "ready" and first["current"]["pages"] == 1
    deliver(twenty, 3)
    assert status() == first
    deliver(form(" ", optional="정정"), 4)
    flagged = refresh()
    assert flagged["status"] == "ready" and flagged["current"]["inputs"] == first["current"]["inputs"]
    assert line(flagged, "metrics") == line(first, "metrics")
    assert "이전본 반영" in line(flagged, "tracking")["text"]
    assert len(calls) == 1
    with manager.web.work.state.store.db() as db:
        assert db.execute("SELECT count(DISTINCT generation) FROM collection_reports WHERE job=?", (key,)).fetchone()[0] == 1
    other = manager.get(path).json()["targets"][1]["id"]
    deliver(form("교육 0명"), 5, agency=other)
    assert status()["waiting"] == 1
    second = refresh()
    assert "20명" in line(second, "metrics")["text"] and "10명" in line(second, "metrics")["text"]
    assert "보완 필요 1곳" in line(second, "tracking")["text"]
    assert "보완 요청" in line(second, "correction")["text"]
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


OUTLINE = """## 교육 실적 점검
### 조사 개요
○ 제출 기한 {기한}까지 교육 참여 현황 파악
### 제출 현황
○ {기준} {현황}
### 주요 결과
○ 반영 기관의 교육 실적은 {M1}
○ 신청 절차의 공통 애로 점검
### 향후 조치
○ 추가 교육 수요 확인 검토"""


def enable(job):
    status, change, _ = job
    first = status()
    assert change("save", ai=True, aiFullText=True, aiModel=first["aiModel"], aiEditor=first["aiEditor"],
                  aiBinding=first["aiBinding"]).is_success


def test_collection_editor_needs_new_consent_and_only_receives_the_draft(manager, project, job, monkeypatch):
    from galpi.backend.edit_guidance import COMMON_INSTRUCTIONS
    from galpi.writing.profiles import REPORT_DRAFT, POLICY_SHAPE, FINISH
    from tests.galpi import test_gemma

    status, change, refresh = job
    store = manager.web.work.state.store
    author = manager.web.models.allowed["luna"]
    first = status()
    enable(job)
    posts = []
    monkeypatch.setattr(test_gemma, "FINAL", OUTLINE)
    monkeypatch.setattr(store, "document_editor", test_gemma.editor(posts))
    current = status()
    assert current["aiRequested"] and not current["ai"] and current["aiEditor"] == "Gemma 4 31B IT"
    assert current["aiModel"] == first["aiModel"] and current["aiBinding"] != first["aiBinding"]
    for request in ({"aiBinding": first["aiBinding"], "aiEditor": current["aiEditor"]},
                    {"aiBinding": current["aiBinding"]}):
        assert change("save", ai=True, aiFullText=True, aiModel=current["aiModel"], **request).status_code == 409
    enable(job)
    project[-1](form("교육 20명", optional="원문전용수치표지"), 1)
    author.replies.extend(["교육 실적 {M1}"])
    published = refresh()
    assert published["status"] == "ready" and "20명" in line(published, "analysis")["text"]
    assert len(posts) == len(author.inputs) == 1
    content = author.inputs[0][0]["content"]
    assert REPORT_DRAFT in content and POLICY_SHAPE not in content and "원문전용수치표지" in content
    assert "원문전용수치표지" not in dump_inputs(posts) and "20명" not in dump_inputs(posts)
    messages = posts[0]["messages"]
    assert [m["role"] for m in messages] == ["system","user","assistant","user"]
    assert messages[0]["content"] == COMMON_INSTRUCTIONS and messages[2]["content"] == "교육 실적 {M1}"
    # The isolated editor also gets the fixed output constraints. Keep an
    # exact match so no source excerpts can ride along with the instructions.
    assert messages[-1]["content"] == "\n".join([
        FINISH, POLICY_SHAPE,
        "사용자가 직접 지정한 출력 형식과 제외 조건은 서식 예시보다 우선한다. "
        "표를 제외하라고 한 경우 항목과 수치를 본문이나 목록에 보존한다.",
    ])
    assert "tools" not in posts[0] and posts[0]["provider"]["only"] == ["primeintellect/fp8"]
    assert change("save", edits=dict(overview="담당자 검토")).is_success
    assert line(refresh(), "overview")["text"] == "담당자 검토"
    assert len(posts) == len(author.inputs) == 1


@pytest.mark.parametrize("interruption", ["missing", "paused", "rebound"])
def test_collection_revoked_editor_never_falls_back(manager, project, job, monkeypatch, interruption):
    from tests.galpi import test_gemma

    status, _, refresh = job
    store = manager.web.work.state.store
    author = manager.web.models.allowed["luna"]
    posts = []
    editor = test_gemma.editor(posts)
    monkeypatch.setattr(store, "document_editor", editor)
    enable(job)
    project[-1](form("교육 20명"), 1)
    stream = author.stream

    async def interrupt(*args):
        async for event in stream(*args):
            yield event
        if interruption == "missing":
            store.document_editor = False
        elif interruption == "paused":
            monkeypatch.setattr(store.model_health, "pause_reason", lambda key: "paused" if key == editor.key else None)
        else:
            editor.key += "-changed"

    monkeypatch.setattr(author, "stream", interrupt)
    author.replies.extend(["초안", OUTLINE])
    assert refresh()["status"] == "failed"
    assert len(author.inputs) == 1 and not posts and author.replies == [OUTLINE]
    if interruption == "missing":
        assert not status()["aiModel"]


def revoke(manager, path):
    from tests.galpi.test_accounts import LUNA

    source = manager.get(path).json()["targets"][0]["history"][0]["source"]
    assert manager.put(LUNA + "/files/" + source + "/permission", json=dict(enabled=False)).is_success


def test_opt_in_model_grant_and_unsupported_claim(manager, project, job):
    path, key, target, deliver = project
    status, change, refresh = job
    provider = manager.web.models.allowed["luna"]
    deliver(form("비공개부서 20명", optional="담당자만 볼 비공개 자료"), 1)
    first = refresh()
    assert first["aiModel"] and not provider.inputs
    assert change("save", ai=True, aiFullText=True, aiModel=first["aiModel"], aiBinding="wrong").status_code == 409
    assert change("save", ai=True, aiModel=first["aiModel"], aiBinding=first["aiBinding"]).status_code == 409
    revoke(manager, path)
    enable(job)
    provider.replies.extend(["근거 기반 전체 초안", OUTLINE])
    assisted = refresh()
    assert assisted["aiUsed"] and line(assisted, "analysis")["text"].startswith("반영 기관")
    wire = json.dumps(provider.inputs, ensure_ascii=False)
    assert "비공개" not in wire and "20명" in wire and target not in wire
    data = json.loads(provider.inputs[0][0]["content"].split("제출 자료(JSON)\n")[-1])
    assert data["ranges"] == data["leaders"] == {}
    assert "기획보고서" in wire and "근거 기반 전체 초안" in wire
    assert provider.inputs[1][1] == {"role": "assistant", "content": "근거 기반 전체 초안"}
    deliver(form("교육 25명"), 2)
    provider.replies.extend(["두 번째 초안", OUTLINE.replace("{M1}", "1000명")])
    second = refresh()
    assert second["status"] == "pending" and second["recovery"]["state"] == "scheduled"
    assert second["recovery"]["events"][0]["category"] == "number"
    assert second["current"] == assisted["current"] and second["waiting"] == 1
    assert len(provider.inputs) == 4
    assert change("save", ai=False).is_success
    third = refresh()
    assert not third["aiUsed"] and not third["recovery"] and "25명" in line(third, "metrics")["text"] and len(provider.inputs) == 4


def test_full_report_edit_correction_and_confirmation(manager, project, job):
    from galpi.writing.profiles import REPORT_DRAFT

    provider = manager.web.models.allowed["luna"]
    status, change, refresh = job
    _, _, _, deliver = project
    enable(job)
    assert status()["status"] == "waiting" and status()["aiRequested"] and not provider.inputs
    deliver(form("교육 20명", optional="신청 서류 간소화"), 1)
    provider.replies.extend(["신청 부담을 줄인 주요 기관 분석", OUTLINE])
    first = refresh()
    assert first["status"] == "ready" and first["aiUsed"]
    assert REPORT_DRAFT in provider.inputs[0][0]["content"]
    assert "신청 서류 간소화" in provider.inputs[0][0]["content"]
    assert "신청 서류 간소화" not in dump_inputs(provider.inputs[1])
    assert change("save", edits=dict(overview="총괄자 원문", analysis="기존 교육 20명")).is_success
    edited = refresh()
    assert edited["status"] == "ready" and len(provider.inputs) == 2
    assert change("confirm").is_success
    deliver(form("교육 25명", optional="보완 안내 통합"), 2)
    provider.replies.extend(["정정 내용 분석", OUTLINE.replace("참여 현황 파악", "현황 조사")])
    revised = refresh()
    assert "총괄자 원문" not in dump_inputs(provider.inputs) and "보완 안내 통합" in dump_inputs(
        provider.inputs[2]
    )
    assert "신청 서류 간소화" not in dump_inputs(provider.inputs[2])
    assert revised["status"] == "review" and revised["confirmed"][0]["source"] == edited["current"]["source"]
    assert line(revised, "overview")["text"] == "총괄자 원문" and not line(revised, "overview")["proposal"]
    assert "25명" in line(revised, "analysis")["proposal"]
    assert line(revised, "analysis")["text"] == "기존 교육 20명"
    assert change("accept", line="analysis").is_success
    accepted = refresh()
    assert accepted["status"] == "ready" and "25명" in line(accepted, "analysis")["text"]
    assert len(provider.inputs) == 4


def test_accept_removed_example_does_not_leave_empty_paragraph(manager, project, job):
    provider = manager.web.models.allowed["luna"]
    _, change, refresh = job
    _, _, _, deliver = project
    enable(job)
    deliver(form("교육 20명"), 1)
    provider.replies.extend(["초안", OUTLINE])
    refresh()
    assert change("save", edits={"examples": "총괄자 사례"}).is_success
    refresh()
    deliver(form("교육 25명"), 2)
    provider.replies.extend(["정정", OUTLINE.replace("○ 신청 절차의 공통 애로 점검\n", "")])
    revised = refresh()
    assert line(revised, "examples")["proposal"] == "이 문장 삭제"
    assert change("accept", line="examples").is_success
    accepted = refresh()
    assert accepted["status"] == "ready" and len(provider.inputs) == 4
    assert all(row["id"] != "examples" and row["text"] for row in accepted["lines"])


def dump_inputs(value):
    return json.dumps(value, ensure_ascii=False)


def test_revocation_during_layout_preserves_previous(manager, project, job, monkeypatch):
    from tests.galpi.test_accounts import LUNA

    status, change, refresh = job
    path, _, _, deliver = project
    provider = manager.web.models.allowed["luna"]
    enable(job)
    deliver(form("교육 20명", optional="시험 문장"), 1)
    provider.replies.extend(["초안", OUTLINE])
    source = manager.get(path).json()["targets"][0]["history"][0]["source"]

    def render(_, manuscript):
        assert manager.put(LUNA + "/files/" + source + "/permission", json=dict(enabled=False)).is_success
        return sample(manuscript)

    monkeypatch.setattr(report, "render", render)
    failed = refresh()
    assert failed["status"] == "failed" and not failed["current"]
    assert change("retry").is_success
    provider.replies.extend(["재작성", OUTLINE])
    assert refresh()["aiUsed"] and "시험 문장" not in dump_inputs(provider.inputs[2])


def test_rejected_draft_keeps_previous_and_retries_without_reauthorization(manager, project, job, advance_report):
    _, key, _, deliver = project
    status, change, refresh = job
    store = manager.web.work.state.store
    provider = manager.web.models.allowed["luna"]
    enable(job)
    deliver(form("교육 20명"), 1)
    provider.replies.extend(["초안", OUTLINE])
    first = refresh()
    assert first["status"] == "ready" and first["aiUsed"]
    deliver(form("교육 25명"), 2)
    provider.replies.extend(["정정", OUTLINE.replace("{M1}", "{M999}")])
    rejected = refresh()
    assert rejected["status"] == "pending" and rejected["recovery"]["state"] == "scheduled"
    assert rejected["recovery"]["events"][0]["reason"] and rejected["current"] == first["current"]
    assert "M999" not in dump_inputs(rejected)
    assert change("retry").status_code == 409
    report.backfill(store)
    assert key not in report.due(store) and refresh() == rejected and len(provider.inputs) == 4
    advance_report(rejected)
    assert key in report.due(store)
    provider.replies.extend(["재작성", OUTLINE])
    revised = refresh()
    assert revised["status"] == "ready" and revised["current"]["source"] != first["current"]["source"]
    assert revised["recovery"]["state"] == "recovered" and not revised["error"]
    assert revised["recovery"]["events"] == rejected["recovery"]["events"]
    assert revised["recovery"]["completedAt"] == revised["current"]["created"]
    assert key not in report.due(store) and status() == revised and len(provider.inputs) == 6


def test_provider_unavailable_never_silently_downgrades(manager, project, job, monkeypatch):
    _, _, _, deliver = project
    status, change, refresh = job
    enable(job)
    deliver(form("교육 20명"), 1)
    monkeypatch.setattr(report, "model", lambda *a: ("", "", None))
    failed = refresh()
    assert failed["status"] == "failed" and failed["aiRequested"] and not failed["ai"]
    assert change("save", ai=False).is_success
    assert refresh()["status"] == "ready"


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


def test_model_job_does_not_override_revocations_or_suspension(manager, project, job):
    status, change, refresh = job
    path, key, _, deliver = project
    enable(job)
    deliver(form("교육 20명", optional="발송 실패 확인"), 1)
    store = manager.web.work.state.store
    user = manager.headers["X-Galpi-Workspace"]
    provider = manager.web.models.allowed["luna"]
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO settings(name,value) VALUES(?,?)", ("work.suspended." + user, "1"))
    assert refresh()["status"] == "failed" and not provider.inputs
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM settings WHERE name=?", ("work.suspended." + user,))
        assert (
            db.execute(
                "SELECT count(*) FROM sources WHERE approved=1 AND owner=?", ("@account-" + user,)
            ).fetchone()[0]
            == 0
        )
    assert change("retry").is_success
    provider.replies.extend(["비교 초안", OUTLINE])
    assert refresh()["aiSources"] == 1
    assert change("save", ai=False).is_success
    refresh()
    deliver(form("교육 25명", optional="비공개 문구"), 2)
    refresh()
    revoke(manager, path)
    enable(job)
    provider.replies.extend(["비교 초안", OUTLINE])
    assert refresh()["aiSources"] == 0
    assert "비공개 문구" not in dump_inputs(provider.inputs)


def test_local_substitution_and_unsupported_values():
    from galpi.collection_insight import manuscript, resolve, Unavailable

    slots = {
        "기준": "오늘 기준",
        "현황": "모두 반영",
        "기한": "내일",
        "M1": "12시간",
        "A1": "새봄시",
        "A2": "여울군",
    }
    assert resolve("{A1}은 {A2}는 {M1}로 집계", slots) == "새봄시는 여울군은 12시간으로 집계"
    for invalid in ("{A9}", "9999명", "https://example.org", "{내부}", ""):
        with pytest.raises(Unavailable):
            manuscript(OUTLINE.replace("{M1}", invalid), slots)


def test_aggregate_label_cannot_smuggle_hidden_field(manager, project, job):
    path, _, _, deliver = project
    _, _, refresh = job
    provider = manager.web.models.allowed["luna"]
    deliver(form("합계 비공개 20명", optional="별도 보안 자료"), 1)
    refresh()
    revoke(manager, path)
    enable(job)
    provider.replies.extend(["초안", OUTLINE])
    assert refresh()["aiSources"] == 0
    text = dump_inputs(provider.inputs)
    assert "비공개" not in text and "보안 자료" not in text and "20명" in text


@pytest.mark.parametrize("partial", [False, True])
def test_only_empty_length_failure_gets_existing_provider_budget(manager, project, job, partial, advance_report):
    provider = manager.web.models.allowed["luna"]
    original = provider.stream
    budgets = []

    async def limited(inputs, tools, final, cap):
        budgets.append(cap)
        if len(budgets) == 1:
            output = [dict(type="reasoning")]
            if partial:
                output.append(dict(type="message", role="assistant", content=[dict(type="output_text", text="중단된 문장")]))
            yield (
                "response",
                dict(
                    status="incomplete",
                    output=output,
                    usage={"output_tokens": cap},
                    incomplete_details={"reason": "max_output_tokens"},
                ),
            )
        else:
            async for item in original(inputs, tools, final, cap):
                yield item

    provider.stream = limited
    provider.empty_recovery_output_cap = 65536
    provider.replies.extend(["초안", OUTLINE])
    _, _, refresh = job
    enable(job)
    project[-1](form("교육 20명"), 1)
    latest = refresh()
    if partial:
        assert latest["status"] == "pending" and not latest["current"] and len(budgets) == 1
        assert latest["recovery"]["events"][0]["category"] == "output"
        advance_report(latest)
        resumed = refresh()
        assert resumed["status"] == "ready" and resumed["recovery"]["state"] == "recovered"
        assert len(budgets) == 3 and len(set(budgets)) == 1
        assert "중단된 문장" not in dump_inputs(provider.inputs)
    else:
        assert latest["status"] == "ready" and len(budgets) == 3
        assert budgets[0] == budgets[2] < budgets[1] == provider.empty_recovery_output_cap


def test_full_body_approval_preexisting_and_corrected_only(manager, project, job, advance_report):
    path, _, _, deliver = project
    provider = manager.web.models.allowed["luna"]
    status, change, refresh = job
    second = manager.get(path).json()["targets"][1]["id"]
    tail = "신청 내용 " * 150 + "최종 승인은 보류"
    deliver(form("교육 20명", optional=tail), 1)
    deliver(form("교육 30명", optional="나중 신청자는 면제"), 2, agency=second)
    refresh()
    enable(job)
    provider.replies.extend(["## A1\n보류\n## A2\n면제", "공통점 검토", OUTLINE])
    first = refresh()
    assert first["aiFullText"] and first["aiSources"] == 2 and first["status"] == "ready"
    assert tail in dump_inputs(provider.inputs[0])

    def summaries(index):
        packet = json.loads(provider.inputs[index][0]["content"].split("제출 자료(JSON)\n")[-1])
        return {key: entry["text"] for key, entry in packet["agencies"].items()}

    assert summaries(1) == {"A1": "보류", "A2": "면제"}
    deliver(form("교육 25명", optional="최종 승인"), 3)
    provider.replies.extend(["## A1\n승인", "정정 분석", OUTLINE])
    assert refresh()["status"] == "ready" and len(provider.inputs) == 6
    assert "최종 승인" in dump_inputs(provider.inputs[3])
    assert "나중 신청자" not in dump_inputs(provider.inputs[3])
    assert summaries(4) == {"A1": "승인", "A2": "면제"}
    deliver(form("교육 30명", optional="분석 누락 시험"), 4, agency=second)
    provider.replies.append("## A1\n기록 누락 시험")
    failed = refresh()
    assert failed["status"] == "pending" and failed["current"]["source"] != first["current"]["source"]
    assert failed["recovery"]["events"][0]["code"] == "reading"
    assert "분석 누락 시험" in dump_inputs(provider.inputs[-1])
    advance_report(failed)
    provider.replies.extend(["## A2\n누락 보완", "정정 분석", OUTLINE])
    assert refresh()["status"] == "ready"
    assert "최종 승인" not in dump_inputs(provider.inputs[-3])
    assert summaries(-2) == {"A1": "승인", "A2": "누락 보완"}


def test_large_document_partition_preserves_every_character_and_keys():
    from galpi.collection_reading import groups, notes, request, room
    from galpi.collection_insight import Unavailable
    from galpi.backend.compaction import Capabilities
    from galpi.backend.store import dump

    class Small:
        capabilities = Capabilities(5200, 1024)
        instructions = "안전"

    docs = {"A1": "첫 문단\n" + '가"나' * 4900 + "마지막 제한", "A2": "마지막 기관"}
    parts = list(groups(Small, "읽기", docs))
    assert len(parts) > 3
    assert all(room(Small, request("읽기" + dump(g))) >= 0 for g in parts)
    assert {k: "".join(g.get(k, "") for g in parts) for k in docs} == docs
    assert notes(" ### **A1**\r\n검토\r\n## A2\n참고", docs) == {"A1": "검토", "A2": "참고"}
    for reply in (
        "## A1\n검토", "## A1\n검토\n### 잘못된 기관\n오류\n## A2\n참고",
        "## A1\n검토\n## A2\n", "## A1\n검토\n## A1\n중복\n## A2\n참고",
    ):
        with pytest.raises(Unavailable):
            notes(reply, docs)


def test_large_comparison_ranges_reach_reduction_without_changing_packet(monkeypatch):
    from galpi import collection_insight, collection_reading
    from galpi.backend.compaction import Capabilities

    class Small:
        capabilities = Capabilities(5200, 1024)
        instructions = "안전"

    seen = []

    async def reduce(_, items, recheck):
        seen.append(items[0]["content"])
        return "기관별 비교"

    monkeypatch.setattr(collection_insight, "complete", reduce)
    metrics = {f"M{n}": f"항목{n}" for n in range(1, 121)}
    data = dict(agencies={}, instruction="기관별 비교", metrics=metrics, changed=[],
                slots={ref: "5건" for ref in metrics}, leaders={ref: ["A1"] for ref in metrics},
                ranges={ref: dict(minimum="2건", maximum="3건", lowest=["A2"]) for ref in metrics},
                previous=dict(oldRanges={"M120": dict(minimum="1건")}))
    saved = json.dumps(data)
    prepared = asyncio.run(collection_reading.fit(Small, "", data, lambda: None))
    assert json.dumps(data) == saved and prepared["ranges"] == {"M1": data["ranges"]["M1"]}
    assert len(seen) > 1 and all(key in "".join(seen) for key in ("M120", "oldRanges", "1건", "A2"))


def test_length_result_discards_partial_and_reads_smaller_groups(manager, project, job):
    path, _, _, deliver = project
    provider = manager.web.models.allowed["luna"]
    _, _, refresh = job
    second = manager.get(path).json()["targets"][1]["id"]
    enable(job)
    deliver(form("교육 15명", optional="승인 대기"), 1)
    deliver(form("교육 25명", optional="세부 절차 협의"), 2, agency=second)
    stream = provider.stream
    seen = []

    async def cutoff(inputs, tools, final, cap):
        seen.append(dump_inputs(inputs))
        if len(seen) == 1:
            yield "response", dict(
                status="incomplete", output=[dict(type="message", content=[dict(type="output_text", text="부분응답")])],
                usage=dict(output_tokens=cap), incomplete_details=dict(reason="max_output_tokens"),
            )
        else:
            async for item in stream(inputs, tools, final, cap):
                yield item

    provider.stream = cutoff
    provider.replies.extend(["## A1\n승인 대기", "## A2\n세부 절차 협의", "종합 초안", OUTLINE])
    assert refresh()["status"] == "ready" and len(seen) == 5
    assert "세부 절차 협의" in seen[0] and "승인 대기" in seen[0]
    assert "세부 절차 협의" not in seen[1] and "승인 대기" not in seen[2]
    assert "세부 절차 협의" in seen[3] and "승인 대기" in seen[3] and "부분응답" not in seen[3]


def test_oversized_single_cell_end_to_end(manager, project, job):
    from galpi.backend.compaction import Capabilities
    from galpi.collection_reading import MARKER

    provider = manager.web.models.allowed["luna"]
    _, _, refresh = job
    enable(job)
    phrase = "심의결과 대조 " * 1200 + "최종 보류"
    project[-1](form("교육 20명", optional=phrase), 1)
    stream = provider.stream
    provider.capabilities = Capabilities(20000, 4096)
    parts = []

    async def read(inputs, tools, final, cap):
        content = inputs[0]["content"]
        if MARKER in content:
            part = json.loads(content.split(MARKER)[1])["A1"]
            parts.append(part)
            reply = "## A1\n" + ("최종 보류" if "최종 보류" in part else "대조")
        elif len(inputs) == 1:
            assert "최종 보류" in content
            reply = "검토 초안"
        else:
            reply = OUTLINE
        provider.replies.append(reply)
        async for item in stream(inputs, tools, final, cap):
            yield item

    provider.stream = read
    assert refresh()["status"] == "ready"
    assert len(parts) > 1 and phrase in "".join(parts)


def test_revision_keeps_line_identity_and_checks_joint_ownership():
    from galpi.collection_insight import manuscript, resolve, Unavailable
    from galpi.collection_report import overlay

    slots = {"기한": "내일.", "기준": "현재 기준", "현황": "모두 반영", "M1": "25명",
             "A1": "여울군", "C1_1": "정책 교육", "A1_1": "25명", "A2": "산들시", "A2_1": "32명"}
    assert resolve("{기한}. {기준} 기준 {M1}명", slots) == "내일. 현재 기준 25명"
    assert resolve("기준 {기준}, 현황 {현황} {M1}명을 확인", slots) == "현재 기준, 모두 반영 25명을 확인"
    old = {"lines": {key: {"section": "주요 결과"} for key in ("analysis", "examples")}}
    body = OUTLINE.replace("반영 기관의 교육 실적은 {M1}", "[examples] {A1} {C1_1} {A1_1}").replace(
        "신청 절차의 공통 애로 점검", "[analysis] 교육 실적 {M1}"
    )
    _, rows = manuscript(body, slots, old)
    assert [r["id"] for r in rows[2:4]] == ["examples", "analysis"]
    edit = dict(text="교육 방식은 현장과 협의", base="교육 실적 20명")
    out = overlay(rows, dict(analysis=edit))
    assert out[3]["text"] == edit["text"] and not out[3]["proposal"]
    assert out[2]["text"] == "여울군 정책 교육 25명"
    assert overlay(rows, dict(analysis=dict(edit, text="현재 20명 교육")))[3]["proposal"] == "교육 실적 25명"
    _, changed = manuscript(body.replace("[analysis]", "**(신규)** [!analysis]"), slots, old)
    assert changed[3]["auto"] == "(신규) 교육 실적 25명"
    assert overlay(changed, dict(analysis=edit))[3]["proposal"]
    for invalid in (body.replace("{A1_1}", "{A2_1}"), body.replace("{A1}", "{A2}")):
        with pytest.raises(Unavailable):
            manuscript(invalid, slots, old)


def test_value_first_comparison_checks_each_following_agency():
    from galpi.collection_insight import manuscript, Unavailable

    slots = dict(기한="내일", 기준="현재 기준", 현황="모두 반영", M1="57명",
                 A1="여울군", A1_1="25명", A2="산들시", A2_1="32명")
    body = OUTLINE.replace("신청 절차의 공통 애로 점검", "최소 {A1_1}({A1}), 최대 {A2_1}({A2})")
    assert manuscript(body, slots)[1][3]["auto"] == "최소 25명(여울군), 최대 32명(산들시)"
    for wrong in (body.replace("{A1_1}", "{A2_1}"), body.replace("{A2_1}", "{A1_1}"),
                  body.replace("{A1}", "{A2}"), body.replace("{A2}", "{A1}")):
        with pytest.raises(Unavailable):
            manuscript(wrong, slots)


def test_result_leads_and_local_purpose_survives_a_changed_decision(manager, project, job):
    provider = manager.web.models.allowed["luna"]
    _, _, _, deliver = project
    _, change, refresh = job
    enable(job)
    deliver(form("교육 20명"), 1)
    text = """## 실적
### 교육 참여 현황
○ 교육 실적 {M1}
### 제출 현황
○ {기준} {현황} 기한 {기한}"""
    provider.replies.extend(["초안", text])
    first = refresh()
    assert first["lines"][0]["section"] == "교육 참여 현황"
    assert first["lines"][-1]["id"] == "overview" and not first["lines"][-1]["text"]
    purpose = "내부 검토용 사업 배경"
    assert change("save", edits={"overview": purpose}).is_success
    assert refresh()["status"] == "ready" and len(provider.inputs) == 2
    assert change("confirm").is_success
    deliver(form("교육 25명"), 2)
    update = text.replace("○ 교육", "○ [!analysis] 교육").replace("참여 현황", "운영 현황")
    provider.replies.extend([update, update])
    result = refresh()
    assert result["status"] == "ready" and len(provider.inputs) == 4
    assert "25명" in result["lines"][0]["text"]
    assert next(r for r in result["lines"] if r["id"] == "overview")["text"] == purpose
    assert not any(r["section"] == "향후 조치" for r in result["lines"])
    assert line(result, "followup")["section"] == "제출 현황"
    assert purpose not in dump_inputs(provider.inputs)
    assert "합계가 그대로여도" in provider.inputs[-1][-1]["content"]
    assert "초안에 있는 사실과 판단" in provider.inputs[-1][0]["content"]
    assert "제출 자료(JSON)" not in provider.inputs[-1][0]["content"]


def test_prior_draft_is_bound_to_approved_sources_and_only_automatic_text(manager, project, job):
    provider = manager.web.models.allowed["luna"]
    path, _, _, deliver = project
    _, change, refresh = job
    enable(job)
    deliver(form("교육 20명"), 1)
    provider.replies.extend(["초안", OUTLINE])
    refresh()
    assert change("save", edits=dict(analysis="직접 작성한 비공개 문장")).is_success
    refresh()
    deliver(form("교육 25명"), 2)
    linked = OUTLINE.replace("○ 반영", "○ [analysis] 반영")
    provider.replies.extend(["정정", linked])
    assert refresh()["status"] == "ready"
    data = json.loads(provider.inputs[-2][0]["content"].split("제출 자료(JSON)\n")[-1])
    old = data["previous"]
    assert old["oldValues"]["M1"] == "20명" and data["slots"]["M1"] == "25명"
    assert old["lines"]["analysis"]["sentence"].endswith("{M1}")
    assert "직접 작성한 비공개 문장" not in dump_inputs(provider.inputs)
    revoke(manager, path)
    deliver(form("교육 30명"), 3)
    provider.replies.extend(["새 자료", OUTLINE])
    refresh()
    data = json.loads(provider.inputs[-2][0]["content"].split("제출 자료(JSON)\n")[-1])
    assert "previous" not in data and "25명" not in dump_inputs(data)


def test_ai_reformat_only_after_onedit_overflow(manager, project, job, monkeypatch):
    provider = manager.web.models.allowed["luna"]
    _, _, _, deliver = project
    _, change, refresh = job
    enable(job)
    deliver(form("교육 20명"), 1)
    formats = []

    def render(_, text):
        formats.append(text)
        if "긴 원고" in text:
            return {"error": "overflow"}
        return sample(text)

    monkeypatch.setattr(report, "render", render)
    long = OUTLINE.replace("추가 교육", "긴 원고의 추가 교육")
    provider.replies.extend(["자동 초안", long, OUTLINE])
    first = refresh()
    assert first["status"] == "ready" and len(formats) == 2
    assert len(provider.inputs) == 3 and provider.inputs[2][1]["content"] == long
    assert "한 쪽을 넘겼다" not in provider.inputs[1][-1]["content"]
    assert "한 쪽을 넘겼다" in provider.inputs[2][-1]["content"]
    assert change("save", edits={"overview": "총괄자 긴 원고"}).is_success
    failed = refresh()
    assert len(provider.inputs) == 3 and failed["status"] == "failed"
    assert failed["current"] == first["current"]


def test_cover_overflow_rechecks_shorter_manuscript_without_losing_the_standalone(manager, project, job, monkeypatch):
    provider = manager.web.models.allowed["luna"]
    _, _, _, deliver = project
    _, change, refresh = job
    enable(job)
    deliver(form("교육 20명"), 1)
    checks = []

    def cover(_, raw, first):
        checks.append((raw, first))
        return len(checks) == 1

    monkeypatch.setattr(report.weekly, "cover_overflows", cover)
    provider.replies.extend(["초안", OUTLINE.replace("추가 교육", "긴 원고의 추가 교육"), OUTLINE])
    result = refresh()
    assert result["status"] == "ready" and len(checks) == 2
    assert checks[0][1] == checks[1][1] and checks[0][0] != checks[1][0]
    assert not any("긴 원고" in line["text"] for line in result["lines"])
    monkeypatch.setattr(report.weekly, "cover_overflows", lambda *_: True)
    assert change("save", edits={"overview": "직접 쓴 문장"}).is_success
    edited = refresh()
    assert edited["status"] == "ready" and line(edited, "overview")["text"] == "직접 쓴 문장"
    assert len(provider.inputs) == 3


def test_revision_uses_leader_and_ties_from_program(manager, project, job):

    provider = manager.web.models.allowed["luna"]
    path, _, _, deliver = project
    second = manager.get(path).json()["targets"][1]["id"]
    enable(job)
    deliver(form("교육 20명"), 1)
    deliver(form("교육 20명"), 2, agency=second)
    provider.replies.extend(["## A1\n참여\n## A2\n참여", "개요", OUTLINE])
    assert job[2]()["status"] == "ready"

    def packet():
        return json.loads(provider.inputs[-2][0]["content"].split("제출 자료(JSON)\n")[-1])

    assert packet()["leaders"]["M1"] == ["A1", "A2"]
    tied = dict(covered=2, minimum="20명", maximum="20명", lowest=["A1", "A2"])
    assert packet()["ranges"]["M1"] == tied
    deliver(form("교육 15명"), 3)
    provider.replies.extend(["## A1\n정정", "개요 {M1}", OUTLINE])
    assert job[2]()["status"] == "ready"
    assert packet()["leaders"]["M1"] == ["A2"]
    assert packet()["previous"]["oldLeaders"]["M1"] == ["A1", "A2"]
    assert packet()["previous"]["oldRanges"]["M1"] == tied
    updated = dict(covered=2, minimum="15명", maximum="20명", lowest=["A1"])
    assert packet()["ranges"]["M1"] == updated
    context = provider.inputs[-1][-1]["content"].split("초안에서 인용한 항목의 비교 근거\n")[-1]
    assert json.loads(context) == dict(ranges={"M1": updated}, leaders={"M1": ["A2"]})


def test_range_uses_agency_subtotals_and_only_comparable_units(manager, project, job):
    provider = manager.web.models.allowed["luna"]
    path, _, target, deliver = project
    enable(job)
    # The manager accepts a reply with two projects and another unit.
    deliver(form(rows=[
        ("사례명", "교육 실적"),
        ("기초", "10명"),
        ("심화", "15명"),
        ("실습", "8시간"),
    ]), 1)
    first, second = manager.get(path).json()["targets"]
    assert manager.post(path + "/" + target + "/accept", json=dict(id=first["review"], previous=None)).is_success
    deliver(form("20명"), 2, agency=second["id"])
    report_text = OUTLINE.replace("신청 절차의 공통 애로 점검", "{A1} 합계 {A1_4}")
    provider.replies.extend(["## A1\n참여\n## A2\n참여", "개요 {M1}", report_text])
    current = job[2]()
    assert current["status"] == "ready" and line(current, "examples")["text"] == "가람시 합계 25명"
    data = json.loads(provider.inputs[-2][0]["content"].split("제출 자료(JSON)\n")[-1])
    assert data["ranges"]["M1"] == dict(covered=2, minimum="20명", maximum="25명", lowest=["A2"])
    assert data["leaders"]["M1"] == ["A1"]
    assert data["ranges"]["M2"] == dict(covered=1, minimum="8시간", maximum="8시간", lowest=["A1"])
    assert data["slots"]["M1"] == "45명" and data["slots"]["A1_2"] == "15명"


def test_verbatim_condition_belongs_to_the_cited_agency():
    from galpi.collection_insight import manuscript, Unavailable
    from galpi.collection_reading import anchors

    original = {"agencies": {"A1": {"text": "신청 조건\n본인 신청부터 시행"}}}
    notes = {"agencies": {"A1": {"text": "『본인 신청부터 시행』과 『최초 신청』", "cases": []}}}
    _, quotes = anchors(original, notes)
    assert quotes == {"Q1_1": "본인 신청부터 시행"}
    slots = dict(기준="오늘", 기한="내일", 현황="반영", M1="20명", A1="가람시", A2="새봄군",
                 C1_1="학습 지원", C2_1="현장 교육", **quotes)
    body = OUTLINE.replace("신청 절차의 공통 애로 점검", "{A1} {C1_1} {Q1_1}, {A2} {C2_1}")
    assert manuscript(body, slots)[1][3]["auto"] == "가람시 학습 지원 본인 신청부터 시행, 새봄군 현장 교육"
    for swapped in ("{A1} {C2_1}, {A2} {C1_1}", "{A1} {C1_1}, {A2} {Q1_1}"):
        with pytest.raises(Unavailable):
            manuscript(OUTLINE.replace("신청 절차의 공통 애로 점검", swapped), slots)


def test_edited_quantities_respect_units_and_changed_claims():
    from galpi.collection_revision import conflict

    row = dict(auto="교육 25명, 신청 20건", raw="실적", link="status", claim="x", evidence="b")
    edit = dict(text="교육 20명", base="교육 20명, 신청 20건", claim="x", evidence="a")
    assert conflict(edit, row)
    assert not conflict(dict(edit, text="교육 시간 20시간"), row)
    assert conflict(dict(edit, text="신청이 가장 많음"), dict(row, evidence="a", invalidated=True))


def test_planning_formatter_groups_and_inline_addition():
    from galpi.collection_insight import manuscript

    slots = dict(기준="오늘", 기한="내일", 현황="반영", M1="20명")
    old = {"lines": {"analysis": {"section": "주요 결과"}, "examples": {"section": "주요 결과"}}}
    body = OUTLINE.replace("○ 반영", "□ **집계와 조건**\n○ **(결과)** [analysis] 반영").replace(
        "○ 신청", "○ [examples] 접수 조건 유지. [+] 신청"
    )
    _, rows = manuscript(body, slots, old)
    assert rows[2]["id"] == "analysis" and rows[2]["auto"] == "(결과) 반영 기관의 교육 실적은 20명"
    assert rows[3]["id"] == "examples" and rows[4]["id"] != "examples"
    assert all("[" not in r["auto"] for r in rows)
    _, rows = manuscript(body.replace("[examples]", "[+] [!examples]"), slots, old)
    assert rows[3]["id"] == "examples" and rows[3]["invalidated"]

    from galpi.collection_revision import paragraphs

    combined = ["○ [analysis] [!examples] 공통 판단과 달라진 사례"]
    assert list(paragraphs(combined, old)) == ["○ [!examples] 공통 판단과 달라진 사례"]
    protected = dict(old, protected=["analysis"])
    assert list(paragraphs(combined, protected)) == ["○ [analysis] 공통 판단과 달라진 사례"]


def test_majority_flips_without_counting_duplicate_or_missing_answers():
    from galpi.collection_revision import majorities
    from galpi.collection_insight import resolve

    records = [dict(entries=[("진행", value)], body=["진행", value]) for value in ("보류", "진행", "보류")]
    slots = {}
    assert majorities(records, slots)["G1"]["value"] == "보류"
    assert resolve("{G1}곳", slots) == "2곳"
    records[0].update(entries=[("진행", "진행")], body=["진행", "진행"])
    assert majorities(records, slots)["G1"]["value"] == "진행"
    records[1]["entries"] *= 2
    assert not majorities(records, slots)
    records[1]["entries"] = []
    assert not majorities(records, slots)
    assert resolve("「{C1_1}」은", {"C1_1": "산불 안내"}) == "「산불 안내」는"
    assert resolve("{M1}개 사례", {"M1": "42건"}) == "42건 사례"
    assert resolve("{A1}{Q1_1} 제출 후", {"A1": "노을군", "Q1_1": "대장 제출"}) == "노을군 대장 제출 후"
    for mark in ".,;":
        assert resolve("{Q1_1}" + mark, {"Q1_1": "접수 보류."}) == "접수 보류."


def test_majorities_cannot_restore_private_answers():
    from galpi.collection_analysis import analyze
    from galpi.collection_revision import majorities
    from galpi.collection_text import MASK

    facts = [analyze(form(rows=[("제출자", name), ("진행 단계", state)])) for name, state in (
        ("김가상", "시범"), ("김가상", "시범"), ("박합성", "보류")
    )]
    for fact in facts:
        assert MASK in "".join(fact["body"])
        assert "제출자" not in dict(fact["entries"])
        fact["entries"].append(["기타", "김가상"])
    assert majorities(facts, {}) == {"G1": {"field": "진행 단계", "value": "시범", "count": 2}}


def test_revision_of_tied_values_keeps_the_unchanged_institution():
    from galpi.collection_revision import conflict

    names = {"A1": "가람시", "A2": "누리군"}
    row = dict(auto="누리군 20명, 가람시 25명", raw="실적", subjects=names, link="analysis", claim="x")
    edit = dict(base="가람시 20명, 누리군 20명", subjects=names, claim="x")
    assert conflict(dict(edit, text="가람시 20명 유지"), row)
    assert not conflict(dict(edit, text="누리군 20명 유지"), row)


def _training(first, second, total=None):
    total = first + second if total is None else total
    return form(rows=[
        ("회차", "인원", "예산(만원)"),
        ("1차", f"{first}명", str(3 * first)),
        ("2차", f"{second}명", str(3 * second)),
        ("합계", f"{total}명", str(3 * total)),
    ])


@pytest.mark.parametrize("a,b,people", [
    ((40, 45), (41, 45), 171),
    ((20, 30), (41, 45), 136),
    ((20, 30), (12, 18), 80),
])
def test_prefilled_submissions_count_once_per_detail(a, b, people):
    template = dict(facts.fields(_training(40, 45)))
    records = [facts.analyze(_training(*row), template) for row in (a, b)]
    assert facts.measures(records, "")[0] == [("인원", f"{people}명"), ("예산", f"{3 * people}만원")]
    assert all(not r["audit"]["problems"] and len(r["audit"]["cells"]) == 6 for r in records)
    assert "3행 2열" in records[0]["audit"]["cells"][1]


def test_conflicting_total_does_not_silently_enter_metrics():
    invalid = facts.analyze(_training(41, 45, 85))
    assert invalid["audit"]["problems"] and not invalid["amounts"]
    assert "일부 집계" in facts.measures([invalid, facts.analyze(_training(40, 45))], "")[0][0][1]


def test_report_audit_is_bound_to_active_receipt(job, project):
    status, _, refresh = job
    deliver = project[-1]
    deliver(form("55명"), 1)
    assert status()["audit"][0]["pending"]
    current = refresh()["audit"][0]
    assert current["name"] == "가람시" and "55명" in current["cells"][0]
    deliver(form("33명"), 2)
    assert status()["audit"][0]["pending"]
    assert "33명" in refresh()["audit"][0]["cells"][0]


def test_prefilled_revisions_and_submission_warnings_use_same_arithmetic():
    from galpi.collection_validation import compare

    original = _training(40, 45)
    template = dict(facts.fields(original))
    for first, total in [(40, 60), (30, 50), (30, 73), (40, 60)]:
        reply = _training(first, 20, total)
        issues = list(compare(original, reply))
        result = facts.analyze(reply, template)
        if total != first + 20:
            assert not result["amounts"]
            assert [issue["location"] for issue in issues] == ["표 1 · 4행 2열 · 인원", "표 1 · 4행 3열 · 예산"]
            for issue, entered, calculated in zip(issues, ["73명", "219만원"], ["50명", "150만원"], strict=True):
                assert entered in issue["reason"] and calculated in issue["reason"]
                assert any(issue["reason"] in p for p in result["audit"]["problems"])
        else:
            assert not issues and not result["audit"]["problems"]
            assert facts.measures([result], "")[0] == [("인원", f"{total}명"), ("예산", f"{3*total}만원")]


def test_explicit_examples_subtotals_and_zero_are_not_double_counted():
    from galpi.collection_validation import compare

    raw = form(rows=[
        ("구분", "인원(명)", "금액(만원)"),
        ("작성 예시", "87", "261"),
        ("가", "40", "120"),
        ("소계", "40", "120"),
        ("나", "0", "0"),
        ("합 계", "40", "120"),
    ])
    assert not list(compare(raw, raw))
    result = facts.analyze(raw, dict(facts.fields(raw)))
    assert len(result["amounts"]) == 4
    assert facts.measures([result], "")[0] == [("인원", "40명"), ("금액", "120만원")]


def test_optional_blank_in_key_value_form_does_not_invalidate_a_different_metric():
    from galpi.collection_validation import compare

    base = form(rows=[("선택 인원", "10명"), ("예산", "90만원")])
    reply = form(rows=[("선택 인원", ""), ("예산", "90만원")])
    assert not list(compare(base, reply))
    assert facts.analyze(reply, dict(facts.fields(base)))["amounts"] == [("예산", "90", "만원")]


@pytest.mark.parametrize("second,cost,expected", [
    ("0명", "0만원", 0), ("해당 없음", "해당 없음", 0),
    ("", "", 2), ("", "0만원", 1), ("5명", "15만원", 0),
])
def test_numeric_rows_distinguish_zero_blank_and_not_applicable(second, cost, expected):
    from galpi.collection_validation import compare

    def survey(a="", b="", c="", d="", e="", f=""):
        return form(rows=[
            ("회차", "인원", "예산", "선택 인원", "비고"),
            ("1차", a, b, "", ""),
            ("2차", c, d, "", ""),
            ("합계", e, f, "", ""),
        ])

    base = survey()
    reply = survey("8명", "24만원", second, cost, "13명" if second=="5명" else "8명",
                   "39만원" if cost=="15만원" else "24만원")
    warnings = list(compare(base, reply))
    assert len(warnings) == expected and all("3행" in w["location"] for w in warnings)
    result = facts.analyze(reply, dict(facts.fields(base)))
    assert len(result["audit"]["problems"]) == expected
    if not second:
        assert not any(label == "인원" for label, _, _ in result["amounts"])
    elif second == "해당 없음":
        assert len(result["amounts"]) == 2 and any("해당 없음" in r for r in result["audit"]["cells"])
    else:
        assert len(result["amounts"]) == 4
        east = facts.analyze(survey("12명", "36만원", "0명", "0만원", "12명", "36만원"))
        metrics, _ = facts.aggregate([dict(east, name="동부"), dict(result, name="서부")], "")
        assert metrics == (["인원 합계 25명, 기관당 평균 12.5명", "예산 합계 75만원"]
                           if second=="5명" else ["인원 합계 20명, 기관당 평균 10명", "예산 합계 60만원"])


def test_identified_download_is_bound_to_current_manager_and_receipts(manager, project, monkeypatch, browsers):
    path, key, _, deliver = project
    deliver(form("교육 20명"), 1)
    monkeypatch.setattr(compilation, "compile_ordered", lambda *_: sample("취합본"))
    compilation.build(manager.web.work.state.onedit, key)
    source = manager.get(path).json()["compilation"]["source"]
    url = f"{path}/compilation/{source}/index/download"
    other = browsers()
    register(other, SECOND)
    assert other.get(url).status_code == 404
    assert manager.get(url.replace("/index/", "/unknown/")).status_code == 422

    def interleaved(_, items, mode):
        assert mode == "index" and items[0]["name"] == "가람시"
        deliver(form("교육 25명"), 2)
        return sample("이전 취합본")

    monkeypatch.setattr(compilation, "compile_ordered", interleaved)
    assert manager.get(url).status_code == 409
    assert manager.get(url).status_code == 409


def test_validated_institution_grid_uses_row_labels_and_reconciles_totals():
    def survey(a="", b="", c="", d="", e="", f=""):
        return form(rows=[("회차", "인원", "예산"), ("1차", a, b), ("2차", c, d), ("합계", e, f)])

    template = dict(facts.fields(survey()))
    rows = [dict(name=name, **facts.analyze(raw, template)) for name, raw in [
        ("동부", survey("12명", "36만원", "0명", "0만원", "12명", "36만원")),
        ("서부", survey("8명", "24만원", "5명", "15만원", "13명", "39만원")),
    ]]
    paired = facts.institution_grid(rows, "", paired=True)
    assert paired["grid"][1][1:] == ["12/36", "0/0", "12", "36"]
    assert paired["grid"][-1][1:] == ["20/60", "5/15", "25", "75"]
    from galpi.collection_manuscript import InvalidManuscript, manuscript
    slots = dict(기준="기준", 현황="현황", 기한="기한", M1="25명", 계산=paired["detail"])
    unverified = OUTLINE.replace("신청 절차의 공통 애로 점검", "1차 비중 93%")
    with pytest.raises(InvalidManuscript):
        manuscript(unverified, slots)
    _, repaired = manuscript(unverified, slots, recover_calculation=True)
    assert repaired[3]["repair"] and "20명(80%)" in repaired[3]["auto"]
    assert repaired[-1]["auto"] == "추가 교육 수요 확인 검토"
    assert "93%" not in str(repaired)
    table = facts.institution_grid(rows, "")
    assert table["grid"] == [["기관", "1차", "2차", "인원(명)", "예산(만원)"],
                             ["동부", "12", "0", "12", "36"], ["서부", "8", "5", "13", "39"],
                             ["계", "20", "5", "25", "75"]]
    assert "1차 20명(80%)" in table["detail"]
    assert "2차 5명(20%)" in table["detail"]
    assert "동부 | 12 | 0" in next(report.manuscripts("집계", report.overlay([table], {})))[0]
    rows[1].update(facts.analyze(survey("8명", "24만원", "", "", "8명", "24만원"), template))
    assert facts.institution_grid(rows, "") is None


@pytest.mark.parametrize("superseded", [False, True])
def test_once_consent_only_for_current_receipts(manager, project, job, superseded):
    _, _, _, deliver = project
    _, change, refresh = job
    provider = manager.web.models.allowed["luna"]
    deliver(form("교육 20명"), 1)
    first = refresh()
    assert change("save", once=True, ai=True, aiFullText=True, aiModel=first["aiModel"],
                  aiBinding=first["aiBinding"], instruction="이번에만 분석").is_success
    provider.replies.extend(["초안", OUTLINE])
    if not superseded:
        once = refresh()
        assert once["aiUsed"] and not once["aiRequested"] and once["instruction"] == first["instruction"]
        assert "이번에만 분석" in json.dumps(provider.inputs, ensure_ascii=False)
    deliver(form("교육 25명"), 2)
    updated = refresh()
    assert not updated["aiUsed"] and len(provider.inputs) == (0 if superseded else 2)


def _rounds(a=None, b=None):
    def row(label, value):
        return (label, "", "") if value is None else (label, f"{value}명", f"{value * 3}만원")
    return form(rows=[("회차", "인원", "예산"), row("1차", a), row("2차", b),
                      row("합계", None if a is None else a + b)])


@pytest.mark.parametrize("project", [_rounds()], indirect=True)
def test_report_calculation_and_repair(manager, project, job):
    path, _, _, deliver = project
    _, change, refresh = job
    provider = manager.web.models.allowed["luna"]
    first, second = manager.get(path).json()["targets"]
    deliver(_rounds(12, 0), 1, agency=first["id"])
    deliver(_rounds(8, 5), 2, agency=second["id"])
    current = refresh()
    assert change("save", ai=True, once=True, aiFullText=True, aiModel=current["aiModel"],
                  aiBinding=current["aiBinding"], instruction="회차별 인원과 예산, 신청 인원 비중을 알려줘.").is_success
    text = OUTLINE.replace("교육 실적은 {M1}", "교육 실적은 {M1}, 예산 {M2}").replace(
        "신청 절차의 공통 애로 점검", "{평균}\n○ 1차 비중 93%")
    provider.replies.extend(["## A1\n참여\n## A2\n참여", "개요 {M1}", text])
    result = refresh()
    assert result["status"] == "ready", result["recovery"]
    assert result["repairNotes"] and not result["aiRequested"] and len(provider.inputs) == 3
    assert "기관당 평균 인원 12.5명" in line(result, "examples")["text"]
    assert "1차 20명(80%)" in line(result, "analysis2")["text"]
    assert line(result, "breakdown")["grid"][-1] == ["계", "20/60", "5/15", "25", "75"]


def test_hide_overview_and_restore_automatic_sentence(project, job):
    _, _, _, deliver = project
    _, change, refresh = job
    deliver(form("교육 20명"), 1)
    old = refresh()
    assert change("save", edits={"metrics": ""}).status_code == 422
    assert change("save", edits={"overview": " "}).is_success
    hidden = refresh()
    assert hidden["status"] == "ready"
    assert line(hidden, "overview")["text"] == ""
    assert line(hidden, "overview")["auto"] == line(old, "overview")["text"]
    assert "조사 개요" not in next(report.manuscripts("교육", hidden["lines"]))[0]
    deliver(form("교육 25명"), 2)
    newer = refresh()
    assert newer["status"] == "ready" and not line(newer, "overview")["text"]
    assert change("reset", line="overview").is_success
    assert line(refresh(), "overview")["text"]


@pytest.mark.parametrize("project", [_rounds()], indirect=True)
def test_evidence_is_bound_to_published_inputs(manager, project, job):
    path, _, _, deliver = project
    status, _, refresh = job
    first, second = manager.get(path).json()["targets"]
    deliver(_rounds(12, 0), 1, agency=first["id"])
    deliver(_rounds(8, 5), 2, agency=second["id"])
    saved = refresh()
    keys = [i["applied"] for i in saved["current"]["inputs"]]
    assert saved["evidence"] == dict(head=["인원(명)", "예산(만원)"], sums=["25", "75"],
                                     values={keys[0]: ["12", "36"], keys[1]: ["13", "39"]})
    deliver(_rounds(8, 6), 3, agency=second["id"])
    assert not status()["evidence"]
    assert refresh()["evidence"]["sums"] == ["26", "78"]


def test_distinct_response_counts_keep_the_question_denominator_and_source():
    from galpi.collection_revision import responses

    def row(*answers):
        return dict(entries=[("지원 수요", a) for a in answers], body=["지원 수요", *answers])

    records = [row(a) for a in ("인력", "강사", "인력", "자체", "강사")] + [row(), row(" ")]
    slots = {}
    majority, groups = responses(records, slots)
    assert not majority
    [(total, answer)] = groups.items()
    assert answer["field"] == "지원 수요" and slots[total] == "5곳"
    assert {value: slots[k] for k, value in answer["answers"].items()} == {"인력": "2곳", "강사": "2곳"}
    # A second project from one agency would turn a project count into
    # a misleading count of agencies. Keep just the readings in this case.
    assert responses([*records, row("강사", "인력")], {}) == ({}, {})
    # Neither a hidden value nor an unauthorised field can be reintroduced.
    for r in records:
        r["entries"].extend([("개인사항", "보호"), ("지원 수요", "가려진 답변")])
    safe = {}
    assert responses(records, safe) == (majority, groups)
    assert safe == slots


def test_majority_and_minorities_share_one_count_per_answer():
    from galpi.collection_revision import responses

    records = [dict(entries=[("상태", value)], body=["상태", value])
               for value in ("시범", "시범", "정식", "정식", "정식")]
    slots = {}
    majority, groups = responses(records, slots)
    [(total, answer)] = groups.items()
    [(ref, top)] = majority.items()
    assert slots[total] == "5곳"
    assert answer["answers"][ref] == top["value"] == "정식"
    assert slots[ref] == "3곳" and sorted(slots.values()) == ["2곳", "3곳", "5곳"]


def test_explicit_negative_is_an_answer_but_a_blank_is_not():
    from galpi.collection_revision import responses

    records = [facts.analyze(form(rows=[("지원 수요 (선택)", v)]))
               for v in ("강사", "강사", "인력", "인력", "해당 없음", "")]
    slots = {}
    _, groups = responses(records, slots)
    [(total, answer)] = groups.items()
    assert slots[total] == "5곳" and set(answer["answers"].values()) == {"강사", "인력"}


def test_rank_change_with_unchanged_group_size_keeps_old_meaning_only_when_authorised():
    from galpi import collection_revision as revision

    task = dict(destination="synthetic", instruction="")
    data = dict(
        agencies={"A1": {"values": {}}}, metrics={}, leaders={}, ranges={}, changed=["A1"],
        slots={"G1": "5곳", "G2": "3곳", "G3": "2곳"},
        responses={"G1": dict(field="단계", answers={"G2": "시범", "G3": "완료"})},
    )
    snapshot = revision.snapshot(task, [dict(agency="A1", source="old")], data, None)
    row = dict(id="analysis", title="추진 현황", section="주요 결과", raw="시범 {G2}", refs=["G2"],
               snapshot=snapshot)
    record = dict(ai_used=True, lines=json.dumps([row]))
    data["responses"]["G1"]["answers"] = {"G2": "완료", "G3": "시범"}
    assert revision.group_labels(data)["G2"] == ("단계", "완료")
    assert revision.previous(record, task, data, {"old"})["oldGroups"] == {"G2": ["단계", "시범", "3곳"]}
    assert revision.previous(record, task, data, {"new"}) is None


def test_current_changes_use_authorised_signed_edition_and_no_private_old_text():
    from galpi.collection_revision import changed_answers

    groups = {"G1": dict(field="단계", answers={"G2": "시범", "G3": "완료"}),
              "G4": dict(field="조건", answers={"G5": "추가 확인", "G6": "현장 확인"})}
    baseline = [dict(target="first", applied=1, source="old", answers={"단계": "시범", "조건": "과거 비고"})]
    one = dict(target="first", source="new", applied=2, agency="A1", body=["단계 완료 조건 검토 종료"],
               entries=[("단계", "완료"), ("조건", "검토 종료")])
    records = [one, dict(one, target="extra", agency="A2")]
    assert changed_answers(groups, baseline, records, {"new", "old"}) == {
        "A1": {"단계": {"current": "완료", "before": "시범"}, "조건": {"current": "검토 종료"}}
    }
    assert not changed_answers(groups, baseline, records, {"new"})
    assert not changed_answers(groups, baseline, records, {"old"})
    assert not changed_answers(groups, baseline, [dict(one, applied=1)], {"old", "new"})


def test_close_checks_both_editions_and_reopen_keeps_confirmation(manager, project, job, browsers, monkeypatch):
    path, key, target, deliver = project
    bridge = manager.web.work.state.onedit
    deliver(form("교육 20명"), 1)
    monkeypatch.setattr(compilation, "compile_ordered", lambda *_: sample("모음"))
    compilation.build(bridge, key)
    report_file = job[-1]()["current"]["source"]
    board = manager.get(path).json()
    book = board["compilation"]["source"]
    data = dict(action="close", report=report_file, book=book, missing=[board["targets"][1]["id"]])
    close = path + "/closing"
    other = browsers()
    register(other, SECOND)
    assert other.post(close,json=data).status_code == 404
    assert manager.post(close,json=data).status_code == 409  # no successful mail scan
    with bridge.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE collection_mail SET success=123 WHERE job=?", (key,))
    for stale in (dict(report="stale"),dict(book="stale"),dict(missing=[])):
        assert manager.post(close,json=data|stale).status_code == 409
    sealed = manager.post(close,json=data).json()
    assert sealed["closed"]["report"] == report_file and sealed["closed"]["book"] == book
    assert sealed["report"]["current"]["confirmed"]
    assert job[1]("save", instruction="변경").status_code == 423
    assert manager.post(close,json=dict(action="reopen",receipt="stale")).status_code == 409
    resume = dict(action="reopen",receipt=sealed["closed"]["id"])
    assert not manager.post(close,json=resume).json()["closed"]
    deliver(form("교육 25명"), 2)
    assert manager.post(close,json=data).status_code == 409
    assert job[-1]()["confirmed"][0]["source"] == report_file


def test_chat_brief_is_private_and_uses_only_applied_versions(manager, project, job, browsers):
    path, key, target, deliver = project
    route = path + "/brief"
    other = browsers()
    register(other, SECOND)
    assert other.get(route).status_code == 404
    assert manager.get(route+"?basis=invalid").status_code == 400
    assert manager.get(route).json()["groups"]["waiting"] == ["가람시", "누리군"]
    deliver(form("교육 20명"), 1)
    original = job[-1]()["current"]
    assert job[1]("confirm").is_success
    deliver(form(), 2)
    job[-1]()
    held = manager.get(route).json()
    assert held["held"] == held["groups"]["review"] == ["가람시"]
    assert held["applied"] == 1 and held["change"]["changed"] == []
    assert "20명" in held["headline"]
    assert not any(secret in str(held) for secret in [target, original["source"], "test@example.org"])
    assert manager.get(route+"?basis=yesterday").json()["change"] is None
    deliver(form("교육 25명"), 3)
    pending = manager.get(route).json()
    assert not pending["headline"] and not pending["comparison"]
    job[-1]()
    changed = manager.get(route).json()
    assert changed["change"]["changed"] == ["가람시"]
    assert not changed["held"] and "25명" in changed["headline"]


def test_yesterday_uses_korean_calendar_and_prior_report_not_confirmation(manager, project, job, monkeypatch):
    from galpi import collection

    path, key, target, deliver = project
    deliver(form("교육 20명"), 1)
    first = job[-1]()["current"]
    # Freeze the calendar at the next Korean midnight. No report has been signed.
    midnight = (first["time"] + 9 * 3600) // 86400 * 86400 + 15 * 3600
    from galpi import collection_review
    monkeypatch.setattr(collection_review, "now", lambda: midnight)
    monkeypatch.setattr(collection, "now", lambda: midnight + 1)
    monkeypatch.setattr(report, "now", lambda: midnight + 1)
    deliver(form("교육 25명"), 2)
    job[-1]()
    assert manager.get(path + "/brief").json()["change"] is None
    yesterday = manager.get(path + "/brief?basis=yesterday").json()
    assert yesterday["change"]["time"] == first["time"]
    assert yesterday["change"]["changed"] == ["가람시"]
    assert "20명" in yesterday["change"]["headline"]
    assert "25명" in yesterday["headline"] and not yesterday["comparison"]


def test_collection_output_roles(manager, project, job, monkeypatch):
    from tests.galpi.test_accounts import LUNA
    path, key, _, deliver = project
    deliver(form("교육 20명"), 1)
    monkeypatch.setattr(compilation, "compile_ordered", lambda *_: sample("취합본"))
    compilation.build(manager.web.work.state.onedit, key)
    combined = manager.get(path).json()["compilation"]["source"]
    report_id = job[2]()["current"]["source"]
    target = manager.get(path).json()["targets"][0]
    submission = target["history"][0]["source"]
    docs = manager.post(LUNA+"/account/library/lookup", json={"ids":[submission,report_id,combined]}).json()
    assert {d["id"]:d["collectionRoles"] for d in docs} == {combined:["combined"],report_id:["report"],submission:["submission"]}
    info = manager.get(LUNA+"/teams/"+target["team"]).json()["collectionInfo"]
    assert info["applied"]["number"] == target["history"][0]["number"]
    assert info["review"] is None


def test_recalculate_automatic_report_preserves_manual_text(job, project):
    status, change, refresh = job
    project[-1](form("교육 20명"), 1)
    refresh()
    assert change("save", edits=dict(metrics="정기 교육 20명")).is_success
    before = refresh()
    assert not before["aiRequested"]
    assert change("save", version=before["version"]).is_success
    after = refresh()
    assert not after["aiUsed"] and not after["aiRequested"]
    assert after["audit"] == before["audit"]
    assert any(line["edited"] and line["text"] == "정기 교육 20명" for line in after["lines"])
    assert change("save", version=before["version"]).status_code == 409


def test_competing_report_workers_publish_one_edition(manager, project, job, monkeypatch):
    from threading import Barrier

    _, key, _, deliver = project
    status, _, _ = job
    bridge = manager.web.work.state.onedit
    deliver(form("교육 20명"), 1)
    gate = Barrier(2, timeout=10)
    claims, renders = [], []
    original = report.claim

    def race(store, job_id):
        gate.wait()
        claimed = original(store, job_id)
        claims.append(bool(claimed))
        return claimed

    def render(_, text):
        renders.append(1)
        return sample(text)

    monkeypatch.setattr(report, "claim", race)
    monkeypatch.setattr(report, "render", render)

    async def compete():
        await asyncio.gather(report.build(bridge, key), report.build(bridge, key))

    asyncio.run(compete())
    assert sorted(claims) == [False, True] and renders == [1]
    assert status()["status"] == "ready"
    with bridge.store.db() as db:
        assert db.execute("SELECT count(*) FROM collection_reports WHERE job=?", (key,)).fetchone()[0] == 1
