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
    assert change("save", ai=True, aiFullText=True, aiModel=first["aiModel"], aiBinding=first["aiBinding"]).is_success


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
    assert "기획보고서" in wire and "근거 기반 전체 초안" in wire
    assert provider.inputs[1][1] == {"role": "assistant", "content": "근거 기반 전체 초안"}
    deliver(form("교육 25명"), 2)
    provider.replies.extend(["두 번째 초안", OUTLINE.replace("{M1}", "1000명")])
    second = refresh()
    assert second["status"] == "failed" and "AI" in second["error"]
    assert second["current"] == assisted["current"] and second["waiting"] == 1
    assert len(provider.inputs) == 4
    assert change("save", ai=False).is_success
    third = refresh()
    assert not third["aiUsed"] and "25명" in line(third, "metrics")["text"] and len(provider.inputs) == 4


def test_full_report_edit_correction_and_confirmation(manager, project, job):
    from galpi.writing import builtin, catalog

    provider = manager.web.models.allowed["luna"]
    status, change, refresh = job
    _, _, _, deliver = project
    enable(job)
    assert status()["status"] == "waiting" and status()["aiRequested"] and not provider.inputs
    deliver(form("교육 20명", optional="신청 서류 간소화"), 1)
    provider.replies.extend(["신청 부담을 줄인 주요 기관 분석", OUTLINE])
    first = refresh()
    assert first["status"] == "ready" and first["aiUsed"]
    guide, _ = builtin(next(m for m in catalog() if m["key"] == "policy-report"), "manual")
    assert guide in provider.inputs[0][0]["content"]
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
def test_only_empty_length_failure_gets_existing_provider_budget(manager, project, job, partial):
    provider = manager.web.models.allowed["luna"]
    original = provider.stream
    budgets = []

    async def limited(inputs, tools, final, cap):
        budgets.append(cap)
        if len(budgets) == 1:
            output = [dict(type="reasoning")]
            if partial:
                output.append(dict(type="message", content=[dict(type="output_text", text="partial")]))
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
        assert latest["status"] == "failed" and len(budgets) == 1
    else:
        assert latest["status"] == "ready" and len(budgets) == 3
        assert budgets[0] == budgets[2] < budgets[1] == provider.empty_recovery_output_cap


def test_full_body_approval_preexisting_and_corrected_only(manager, project, job):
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
    assert "면제" in dump_inputs(provider.inputs[1]) and "보류" in dump_inputs(provider.inputs[1])
    deliver(form("교육 25명", optional="최종 승인"), 3)
    provider.replies.extend(["## A1\n승인", "정정 분석", OUTLINE])
    assert refresh()["status"] == "ready" and len(provider.inputs) == 6
    assert "최종 승인" in dump_inputs(provider.inputs[3])
    assert "나중 신청자" not in dump_inputs(provider.inputs[3])
    assert "면제" in dump_inputs(provider.inputs[4]) and "보류" not in dump_inputs(provider.inputs[4])
    deliver(form("교육 30명", optional="분석 누락 시험"), 4, agency=second)
    provider.replies.append("## A1\n기록 누락 시험")
    failed = refresh()
    assert failed["status"] == "failed" and failed["current"]["source"] != first["current"]["source"]
    assert "분석 누락 시험" in dump_inputs(provider.inputs[-1])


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
    for reply in ("## A1\n검토", "## A1\n검토\n## A2\n", "## A1\n검토\n## A1\n중복\n## A2\n참고"):
        with pytest.raises(Unavailable):
            notes(reply, docs)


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
