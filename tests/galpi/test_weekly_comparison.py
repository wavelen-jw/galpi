"""Compare immutable HWPX editions from two real collection rounds, without a provider call."""

import asyncio
import json
import os
from uuid import uuid4

import pytest

from galpi import collection_receipts as receipts, collection_report as reports, collection_weekly
from tests.galpi.test_accounts import LUNA, SECOND, register
from tests.galpi.test_collection import JOBS, ROOT, browsers, invitation, manager, site
from tests.galpi.test_collection_report import sample
from tests.galpi.test_collection_review import form
from tests.galpi.test_collection_weekly import change, clock, current, rounds


def document(*, project="", done="", plan="", note=""):
    return form(
        title="주간업무보고",
        rows=[("과제명 (필수)", project), ("금주 실적", done), ("차주 계획", plan),
              ("연락처", "synthetic@example.org" if project else "")],
        extra=f"<p><run><t>{note}</t></run></p>",
    )


def create(manager, *, weekly=True, names=("정보통신과", "민원서비스과")):
    fields = dict(requestId="routine" if weekly else "other", title="시민서비스국 주간업무보고",
                  deadline="2027-03-11", names=json.dumps(names))
    if weekly:
        fields["weekly"] = json.dumps(dict(time="16:00"))
    response = manager.post(JOBS, data=fields, files={"file": ("서식.hwpx", document())})
    assert response.is_success
    return response.json()


def path(board):
    return JOBS + "/" + board["id"]


def read(manager, board):
    response = manager.get(path(board) + "/comparison")
    assert response.is_success
    return response.json()


def week(manager, clock, start="2027-03-15"):
    clock(start)
    collection_weekly.tick(manager.web.work.state.store)
    return manager.get(JOBS + "/" + rounds(manager)[start]["job"]).json()


def submit(manager, board, body, *, number=1, index=0):
    store = manager.web.work.state.store
    target = board["targets"][index]
    addresses = {f"team{i}@example.org": t["name"] for i, t in enumerate(board["targets"])}
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        receipts.connect(db, board["id"], dict(title=board["title"], addresses=addresses))
    message = dict(sender=f"team{index}@example.org", stamp=1000 + number, target=target["id"],
                   subject=board["title"], threaded=True, reason="", correction=number > 1)
    receipts.receive(store, manager.headers["X-Galpi-Workspace"], board["id"], message, "주간.hwpx",
                     body, f"{target['id']}-{number}")
    return manager.get(path(board)).json()["targets"][index]


@pytest.fixture
def confirm(manager, monkeypatch):
    # Exercise report generation, publication and confirmation. Stub native layout only.
    monkeypatch.setattr(reports, "render", lambda _, text: sample(text))
    monkeypatch.setattr(reports.weekly, "cover_overflows", lambda *_: False)

    def publish(board, *, sign=True):
        asyncio.run(reports.build(manager.web.work.state.onedit, board["id"]))
        report = manager.get(path(board)).json()["report"]
        assert report["status"] == "ready"
        if sign:
            action = dict(action="confirm", version=report["version"])
            assert manager.post(path(board) + "/report", json=action).is_success
        return report["current"]["source"]

    return publish


def test_manager_only_even_with_a_valid_weekly_guest_link(manager, clock, confirm, browsers):
    ordinary = create(manager, weekly=False)
    assert manager.get(path(ordinary) + "/comparison").status_code == 404
    first = create(manager)
    submit(manager, first, document(project="민원창구", plan="12곳 점검"))
    confirm(first)
    second = week(manager, clock)
    url = path(second) + "/comparison"
    result = read(manager, second)
    prior = result["rows"][0]["prior"]
    download = path(first) + "/files/" + prior["source"] + "/download"
    assert manager.get(download).is_success
    assert manager.get(path(second) + "/files/" + prior["source"] + "/download").status_code == 404
    guest, other = browsers(), browsers()
    register(other, SECOND)
    entry = guest.post("/work/guest", json=invitation(second["targets"][0])).json()
    assert entry["collection"] and "12곳" not in json.dumps(entry, ensure_ascii=False)
    for client, status in ((guest, 401), (other, 404)):
        assert client.get(url).status_code == status
        assert client.get(download).status_code == status
        assert client.post(url, json=dict(action="stop", version=result["version"])).status_code == status


def test_an_unconfirmed_report_is_not_a_baseline(manager, clock, confirm):
    first = create(manager)
    submit(manager, first, document(project="민원창구", plan="12곳 점검"))
    confirm(first, sign=False)
    second = week(manager, clock)
    submit(manager, second, document(project="민원창구", done="10곳 완료"))
    result = read(manager, second)
    assert not result["baseline"] and not result["latest"]
    assert all(not row["prior"] for row in result["rows"])
    assert result["rows"][0]["current"] and not result["enabled"]
    assert not manager.web.models.allowed["luna"].inputs


def test_pair_plan_with_applied_results_only_and_keep_blank_distinct_from_missing(manager, clock, confirm):
    first = create(manager)
    t = submit(manager, first, document(project="민원창구", plan="12곳 점검"))
    report = confirm(first)
    second = week(manager, clock)
    initial = read(manager, second)
    assert initial["baseline"]["source"] == report and initial["baseline"]["week"] == "2027-03-08"
    assert initial["week"] == "2027-03-15"
    assert all(row["current"] is None for row in initial["rows"])
    assert initial["rows"][0]["prior"]["applied"] == t["applied"]
    submit(manager, second, document(project="민원창구", done="10곳 완료", note="나머지 2곳은 17일 점검 예정"))
    submit(manager, second, document(project="민원창구", plan="12곳 개통 예정"), index=1)
    result = read(manager, second)
    it, service = result["rows"]
    assert it["previousTarget"] == t["id"] and it["target"] != t["id"]
    assert "12곳 점검" in "\n".join(it["prior"]["lines"])
    lines = "\n".join(it["current"]["lines"])
    assert "10곳 완료" in lines and "나머지 2곳은 17일 점검 예정" in lines
    assert "synthetic@example.org" not in lines
    assert service["current"] and not service["prior"]
    assert any(line.rstrip().endswith("[표 1 행 2 열 2]") for line in service["current"]["lines"])
    invalid = submit(manager, second, document(done="99곳 완료"), number=2)
    assert invalid["review"] and invalid["applied"] == it["current"]["applied"]
    assert read(manager, second)["rows"][0]["current"] == it["current"]
    corrected = submit(manager, second, document(project="민원창구", done="11곳 완료"), number=3)
    amended = read(manager, second)
    assert amended["version"] != result["version"]
    assert amended["rows"][0]["current"]["applied"] == corrected["applied"] != invalid["applied"]
    assert "11곳 완료" in "\n".join(amended["rows"][0]["current"]["lines"])
    assert not manager.web.models.allowed["luna"].inputs


def test_reconfirmation_does_not_replace_the_selected_week_without_approval(manager, clock, confirm):
    first = create(manager)
    original = submit(manager, first, document(project="민원창구", plan="12곳 점검"))
    signed = confirm(first)
    second = week(manager, clock)
    selected = read(manager, second)
    assert selected["baseline"]["source"] == signed
    revised = submit(manager, first, document(project="민원창구", plan="14곳 점검"), number=2)
    assert revised["applied"] != original["applied"]
    assert read(manager, second)["rows"][0]["prior"]["applied"] == original["applied"]
    new_report = confirm(first)
    latest = read(manager, second)
    assert latest["previousChanged"] and latest["latest"]["source"] == new_report
    assert latest["baseline"]["source"] == signed
    assert latest["rows"][0]["prior"]["applied"] == original["applied"]
    url = path(second) + "/comparison"
    assert manager.post(url, json=dict(action="baseline", version=latest["version"])).is_success
    updated = read(manager, second)
    assert updated["baseline"]["source"] == new_report
    assert updated["rows"][0]["prior"]["applied"] == revised["applied"]
    assert manager.get(path(first) + "/files/" + signed + "/download").is_success


def test_reorganized_department_is_linked_explicitly_and_only_to_a_prior_target(manager, clock, confirm):
    first = create(manager)
    original = submit(manager, first, document(project="민원창구", plan="12곳 점검"))
    confirm(first)
    new = create(manager, weekly=False, names=["디지털정책과"])
    assert change(manager, current(manager), "schedule", deadline="2027-03-18",
                  time="16:00", base=new["id"]).is_success
    second = week(manager, clock)
    result = read(manager, second)
    row, = result["rows"]
    assert row["name"] == "디지털정책과" and row["needsLink"] and not row["prior"]
    url = path(second) + "/comparison"
    action = dict(action="link", version=result["version"], target=row["target"])
    assert not manager.post(url, json=dict(action, previousTarget=new["targets"][0]["id"])).is_success
    assert manager.post(url, json=dict(action, previousTarget=original["id"])).is_success
    linked, = read(manager, second)["rows"]
    assert linked["previousTarget"] == original["id"] and not linked["needsLink"]
    assert linked["prior"]["applied"] == original["applied"]


def test_consent_requires_current_scope_and_respects_revoked_files(manager, clock, confirm):
    first = create(manager)
    submit(manager, first, document(project="민원창구", plan="12곳 점검"))
    confirm(first)
    second = week(manager, clock)
    submit(manager, second, document(project="민원창구", done="10곳 완료"))
    result = read(manager, second)
    assert result["model"] and not result["enabled"] and not result["findings"]
    url = path(second) + "/comparison"
    action = dict(action="analyze", version=result["version"], model=result["model"])
    assert not manager.post(url, json=action).is_success
    assert not manager.post(url, json=dict(action, fullText=True, model="other")).is_success
    prior = result["rows"][0]["prior"]
    assert prior["allowed"]
    assert manager.put(LUNA + "/files/" + prior["source"] + "/permission", json=dict(enabled=False)).is_success
    revoked = read(manager, second)
    assert not revoked["rows"][0]["prior"]["allowed"]
    assert revoked["rows"][0]["current"]["allowed"]
    assert not manager.post(url, json=dict(action, fullText=True)).is_success
    assert not read(manager, second)["enabled"]
    assert not manager.web.models.allowed["luna"].inputs


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL required")
def test_upgrading_active_schedule_twice_preserves_rounds_and_does_not_grant_ai():
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    sql = (ROOT / "scripts/galpi_weekly_compare_upgrade.sql").read_text()
    ddl = sql.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0]
    assert ddl and ddl.replace("IF NOT EXISTS ", "") in SCHEMA_FILE.read_text().replace("IF NOT EXISTS ", "")
    namespace = "comparison_" + uuid4().hex
    with postgres() as db:
        db.autocommit = True
        db.execute(statement("CREATE SCHEMA {}", namespace))
        try:
            db.execute(statement("SET search_path TO {},pg_temp", namespace))
            db.execute((ROOT / "scripts/galpi_collection_weekly_upgrade.sql").read_text())
            db.execute("""INSERT INTO weekly_series(id,manager,base_job,title,weekday,clock,next_week)
                       VALUES ('series', 'owner', 'job', '주간보고', 3, '16:00', '2027-03-15')""")
            db.execute("""INSERT INTO weekly_rounds(series,week,job,state,deadline,clock,ready)
                       VALUES ('series','2027-03-08','job','created','2027-03-11','16:00',1)""")
            db.execute(sql)
            db.execute("INSERT INTO weekly_comparisons(job,baseline) VALUES('job','signed')")
            db.execute(sql)
            assert db.execute("SELECT job,ready FROM weekly_rounds").fetchall() == [("job", 1)]
            assert db.execute("SELECT baseline,state,destination FROM weekly_comparisons").fetchall() == [
                ("signed", "off", "")
            ]
        finally:
            db.rollback()
            db.execute(statement("DROP SCHEMA {} CASCADE", namespace))


def consent(manager, board):
    view = read(manager, board)
    response = manager.post(path(board) + "/comparison",
                            json=dict(action="analyze", version=view["version"], model=view["model"], fullText=True))
    assert response.is_success and response.json()["status"] == "queued"


def run_due(manager):
    from galpi import weekly_comparison

    store = manager.web.work.state.store
    task, = weekly_comparison.due(store)
    asyncio.run(weekly_comparison.build(store, *task))


def test_stale_response_and_withdrawn_grant_cannot_publish(manager, clock, monkeypatch):
    from galpi import weekly_comparison as work

    board = create(manager)
    submit(manager, board, document(project="민원창구", done="10곳 완료"))
    store = manager.web.work.state.store
    consent(manager, board)
    seen = []

    async def delayed(provider, items, check):
        assert "synthetic@example.org" not in items[0]["content"]
        seen.append(items)
        if len(seen) == 1:
            submit(manager, board, document(project="민원창구", done="11곳 완료"), number=2)
        else:
            version = read(manager, board)["version"]
            assert manager.post(path(board) + "/comparison", json=dict(action="stop", version=version)).is_success
        return json.dumps(dict(progress=[dict(state="실적", summary="점검 완료", refs=["C1:6"])], schedule=[]))

    monkeypatch.setattr(work.insight, "complete", delayed)
    run_due(manager)
    stale = read(manager, board)
    assert stale["status"] == "queued" and not stale["findings"]
    run_due(manager)
    stopped = read(manager, board)
    assert not stopped["enabled"] and not stopped["findings"] and not work.due(store)
    assert len(seen) == 2


def test_corrected_submission_updates_only_affected_progress_and_all_schedules(manager, clock, confirm):
    from galpi import weekly_comparison as work, weekly_evidence

    first = create(manager)
    for index in range(2):
        submit(manager, first, document(project="자료 공개", plan="공개 사전 점검"), index=index)
    confirm(first)
    board = week(manager, clock)
    submit(manager, board, document(project="자료 공개", done="점검 미완료", plan="20일 점검"))
    submit(manager, board, document(project="자료 공개", plan="19일 공개"), index=1)
    model = manager.web.models.allowed["luna"]
    model.replies = [
        json.dumps(dict(
            progress=[dict(state="진행 중",summary="점검 중",refs=["P1:8","C1:6"]),
                      dict(state="확인 필요",summary="공개 예정",refs=["P2:8","C2:8"])],
            schedule=[dict(summary="19일 공개 전 점검일 확인",question="20일 전에 점검이 가능한가요?",
                           refs=["C1:8","C2:8"])])),
        json.dumps(dict(progress=[dict(state="일정 변경",summary="21일 공개",refs=["P2:8","C2:8"])],
                        schedule=[])),
    ]
    store = manager.web.work.state.store
    consent(manager, board)
    run_due(manager)
    current = read(manager, board)
    assert current["status"] == "ready" and len(current["findings"]) == 3
    assert current["findings"][2]["evidence"][0]["location"] == "표 1 행 3 열 2"
    assert current["findings"][2]["evidence"][0]["text"] == "20일 점검"
    assert not work.due(store)
    submit(manager, board, document(plan="99일 공개"), index=1, number=2)
    assert not work.due(store) and read(manager, board)["findings"] == current["findings"]
    submit(manager, board, document(project="자료 공개", plan="21일 공개"), index=1, number=3)
    assert not read(manager, board)["findings"]
    run_due(manager)
    final = read(manager, board)
    assert [f["summary"] for f in final["findings"]] == ["점검 중","21일 공개"]
    assert len(model.inputs) == 2
    data = json.loads(model.inputs[-1][0]["content"].split(weekly_evidence.MARKER)[-1])
    assert data["progress"] == ["C2"] and set(data["documents"]) == {"C1","P2","C2"}
    prior = current["rows"][0]["prior"]["source"]
    assert manager.put(LUNA + "/files/" + prior + "/permission", json=dict(enabled=False)).is_success
    hidden = read(manager, board)
    assert hidden["status"] == "failed" and not hidden["findings"]


def test_missing_evidence_cannot_produce_a_schedule():
    from galpi import weekly_evidence as evidence

    sources = {"C1": dict(target="only", lines=["12명 교육 예정", "9명 완료"])}
    for refs, summary in ((["C1:1","C1:2"],"일정 확인"), (["C1:3"],"일정 확인"), (["C1:1"],"99명 완료")):
        with pytest.raises(ValueError):
            evidence.parse(json.dumps(dict(progress=[], schedule=[
                dict(summary=summary, question="일정을 확인해 주세요.", refs=refs)
            ])), sources, set())


def test_department_alias_is_not_a_measurement_and_each_pair_still_needs_a_comparison():
    from galpi import weekly_evidence as evidence

    sources = {
        "P2": dict(target="past", name="이전과", lines=["교육 실시"]),
        "C2": dict(target="current", name="교육과", lines=["교육 완료", "결과 배포 예정"]),
    }
    progress = [
        dict(state="완료", summary="P2의 교육을 C2에서 완료", refs=["P2:1", "C2:1"]),
        dict(state="실적", summary="결과 배포 예정", refs=["C2:2"]),
    ]

    def parse():
        return evidence.parse(json.dumps(dict(progress=progress, schedule=[])), sources, {"C2"})

    assert parse()[0]["summary"] == "이전과 이전 보고의 교육을 교육과 이번 보고에서 완료"
    for message in ("C3에서 완료", "C2는 2명 완료"):
        progress[0]["summary"] = message
        with pytest.raises(ValueError):
            parse()
    progress.pop(0)
    with pytest.raises(ValueError):
        parse()
