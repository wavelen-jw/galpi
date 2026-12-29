"""Three consecutive weekly cycles, real user interactions, no mail or production account."""

from datetime import date
import json
import time
from unittest.mock import patch

from playwright.sync_api import expect

from galpi import collection, collection_weekly, weekly_plan
from galpi.backend.store import dump
from galpi.onedit.weekly_plan import render
from galpi_panel_browser import btn
from galpi_weekly_chain_browser import (
    BASE, LABELS, NAMES, PERIOD, STEPS, UNITS, ChainTrialModel,
    _download, _generate, _open, _prepare, _reopen, _sent, _submit, _weekly, folder,
)
from galpi_works_browser import _member


# All three weeks are in a single planning memo. No files are added after setup.
EVENTS = (
    ("순환버스", "새봄역", "60명"),
    ("공항버스", "가람역", "70명"),
    ("마을버스", "솔빛역", "80명"),
)


def _schedule(n):
    bus, station, count = EVENTS[n]
    day = 11 + n * 7
    return [
        (f"{bus} 노선 개편안", "결재", f"1월 {day}일 {bus} 노선 개편안 시장 결재 예정"),
        (f"{bus} 주민 설명회", count, f"1월 {day+2}일 시청 대회의실에서 {bus} 노선 개편 주민 {count} 대상 설명회 개최"),
        (f"{station} 정류장 승강기 교체", station, f"1월 {day+4}일 {station} 정류장 승강기 교체"),
    ]


def _examples(bridge, out):
    def make(title, period, rows):
        return render(bridge, None, title, period, [dict(title=k, details=[v]) for k, v in rows])[0]

    prior = make("주간업무계획", "2027. 1. 4. ~ 1. 10.", [
        ("순환버스 노선 개편", "1월 11일 순환버스 노선 개편안 시장 결재 예정"),
        ("청사 출입증 회수", "1월 6일 출입증 회수 완료"),
    ])
    memo = make("1월 교통시설 운영회의", "2027. 1. 7.", [
        (name, text) for n in range(3) for name, _, text in _schedule(n)
    ])
    form = make("주간업무계획", "다음 주", [("사업명", "추진 일정과 내용")])
    for name, raw in (("prior", prior), ("memo", memo), ("form", form)):
        (out / (name + ".hwpx")).write_bytes(raw)
    return prior, memo, form


class RepeatTrialModel(ChainTrialModel):
    """Allow only the current fixture texts and the previous browser download."""

    def authorize(self, step, raw_files):
        n, expected_step = divmod(len(self.calls), len(STEPS))
        if self.expected or n >= 3 or step != expected_step or len(raw_files) != (1 if step else 2):
            raise ValueError("Unexpected repeated weekly draft")
        period = weekly_plan.period()
        start = date.fromisoformat(PERIOD["start"]) + n * collection_weekly.WEEK
        if period["start"] != start.isoformat():
            raise ValueError("Unexpected date in the synthetic calendar")
        if not step:
            period["previous"] = "D1"
        self.expect_step(step, raw_files, period, f"week{n+1}-{STEPS[step]}")

    @staticmethod
    def mock_answer(data):
        n = (date.fromisoformat(data["start"]).day - 11) // 7
        tasks = []
        for name, term, text in _schedule(n):
            refs = [f"{k}:{i}" for k, doc in data["documents"].items() for i, line in doc.items()
                    if line.endswith(text)]
            assert refs, term
            if "today" in data:
                tasks.append(dict(title=name, details=[text], refs=refs))
            else:
                tasks.append(dict(title=name, details=[dict(text=text, refs=refs)]))
        return dump(dict(tasks=tasks, questions=[]))


def _check(text, n, corrected=False):
    bus, station, count = EVENTS[n]
    for term in (bus, station, "90명" if corrected else count, "결재", "설명회", "승강기"):
        assert term in text, term
    assert "출입증" not in text and (not corrected or count not in text)
    assert not any(value in text for i, event in enumerate(EVENTS) if i != n for value in event)


def _wait_scheduled(site, week):
    stop = time.monotonic() + 60
    while time.monotonic() < stop:
        with site.db() as db:
            prepared = db.execute(
                "SELECT count(*) FROM weekly_rounds WHERE week=? AND ready=1", (week,)
            ).fetchone()[0]
        if prepared == 3:
            return
        time.sleep(0.25)
    raise AssertionError(("Missing scheduled weekly rounds", week, prepared))


def _manage(panel, action):
    group = panel.locator(".weekly-connections")
    if group.get_attribute("open") is None:
        group.locator("summary").click()
    row = group.locator('.weekly-connection[data-kind="manage"]')
    btn(row, action).click()
    return row


def _begin(page, host, n, step, week, out):
    page.goto(host + "/")
    if n:
        page.bring_to_front()
        btn(page.locator("#chat-sidebar"), "주간업무보고").click()
        panel = page.get_by_role("dialog", name="자료 취합", exact=True)
    else:
        panel = _weekly(page)
    tasks = panel.locator(".weekly-tasks")
    if step:
        if n == 0:
            row = _manage(panel, "연결 허용")
            expect(row).to_contain_text("연결됨")
        manage = tasks.locator('.weekly-task[data-kind="manage"]')
        expect(manage).to_contain_text(UNITS[step])
        expect(manage).to_contain_text("1/1")
        page.screenshot(path=out / (STEPS[step] + "-tasks.png"))
        if n == 2:
            btn(manage, LABELS[step] + " 계획 작성").click()
        else:
            btn(manage, "제출 현황").click()
            board = panel.locator(".collection-board")
            expect(board.locator(".collection-total")).to_have_text("1/1")
            expect(board.locator(".collection-row")).to_contain_text("주간계획 제출")
            btn(board, LABELS[step] + " 주간계획 작성").click()
        expect(panel.locator(".plan-files")).to_contain_text(UNITS[step-1])
    else:
        if n:
            pending = tasks.locator('.weekly-task[data-kind="send"]')
            expect(pending).to_contain_text(UNITS[1])
            expect(pending).to_contain_text("작성 전")
            page.screenshot(path=out / "personal-tasks.png")
            btn(pending, "계획 작성").click()
        else:
            btn(panel, "내 다음 주 계획 작성").click()
        prior = panel.get_by_label("지난주 계획", exact=True)
        expect(prior.locator("option:checked")).to_contain_text(week if n else BASE)
        expect(panel.locator(".plan-consent")).to_contain_text("자료 2개 전송")
    return panel


def _correct(pages, host, site, model, week, raw_hash, directory, bridge):
    person, manager = pages[:2]
    person.goto(host + "/")
    person.bring_to_front()
    btn(person.locator("#chat-sidebar"), "주간업무보고").click()
    task = person.locator('.weekly-task[data-kind="send"]')
    expect(task).to_contain_text("제출 완료")
    person.screenshot(path=directory / "personal-submitted.png")
    btn(task, "저장본 열기").click()
    result = person.locator(".weekly-plan-result")
    _open(person, result, directory, "personal-review", edit=True)
    assert _sent(site, 0, week) == [raw_hash]
    _submit(person, person.locator(".onedit-pane"), site, 0, None, [raw_hash], directory,
            week=week, period=weekly_plan.period(), repeat=True)
    result = _reopen(person, 0)
    _, evidence = _download(person, result, directory, bridge, "personal-v2",
                            expected=lambda text: _check(text, 2, True))
    assert _sent(site, 0, week) == [raw_hash, evidence["sha256"]]
    person.goto("about:blank")
    manager.goto(host + "/")
    panel = _weekly(manager)
    change = panel.locator('.weekly-task[data-kind="manage"]')
    expect(change).to_contain_text("자료 변경")
    expect(change).to_contain_text(UNITS[0])
    manager.screenshot(path=directory / "department-changed.png")
    manager.once("dialog", lambda dialog: dialog.accept())
    row = _manage(panel, "연결 해제")
    expect(row).to_have_count(0)
    manager.goto("about:blank")
    person.goto(host + "/")
    result = _reopen(person, 0)
    btn(result, "과에 제출").click()
    expect(result.get_by_label("전용 작성 링크", exact=True)).to_be_visible()
    person.screenshot(path=directory / "disconnected.png")
    assert len(model.calls) == 12
    return evidence


def verify_repeat(browser, host, code, site, out):
    assert site.works_lab is None
    expect.set_options(timeout=30000)
    model = site.recorders[0]
    bridge = site.work.state.onedit
    prior, memo, form = _examples(bridge, out)
    pages, uploads, links, weeks = [], [], {}, {}
    day = date.fromisoformat(PERIOD["today"])

    def today():
        return day

    def save():
        (out / "repeat.json").write_text(json.dumps(dict(
            chrome=browser.version, mail=False, accounts=len(pages), model=model.calls[0]["model"],
            modelCalls=len(model.calls), weeks=weeks, reuploads=len(uploads),
        ), ensure_ascii=False, indent=2) + "\n")

    with patch.object(collection_weekly, "today", today), patch.object(collection, "today", today):
        try:
            for step, name in enumerate(NAMES):
                page = _member(browser, host, code, name, f"repeat{step}@example.org", enter=False,
                               login_form=out / "00-login.png" if not step else None)
                pages.append(page)
                page.set_viewport_size({"width": 1440, "height": 1000})
                if step:
                    links[step-1] = _prepare(page, host, step, form)
                else:
                    btn(page, "업무공간").click()
                    folder(page, "대중교통", {BASE: prior, "교통시설 운영회의.hwpx": memo})
                    page.goto("about:blank")
                page.on("filechooser", lambda _: uploads.append(True))
            assert len(set(links.values())) == 3 and not model.calls
            print("PASS three distinct weekly requests, four members, no mail", flush=True)
            for n in range(3):
                directory = out / f"week{n+1}"
                directory.mkdir(exist_ok=True)
                if n:
                    # Monday in the later weeks. Leave all four browser tabs closed
                    # to the app while its real background scheduler prepares the jobs.
                    day = collection_weekly.following(collection_weekly.monday(day))
                    links.clear()
                week = collection_weekly.monday(day).isoformat()
                _wait_scheduled(site, week)
                print("PASS", week, "three scheduled rounds ready", flush=True)
                docs = {}
                scope = weekly_plan.period()
                weeks[week] = dict(period=scope, linkPastes=len(links), documents=docs)
                inputs = [prior, memo]
                for step, level in enumerate(STEPS):
                    page = pages[step]
                    panel = _begin(page, host, n, step, week, directory)
                    call = n * len(STEPS) + step
                    result, seconds = _generate(page, panel, step, model, inputs, directory, call)
                    if step < 3:
                        _submit(page, result, site, step, links.get(step), [], directory,
                                week=week, period=scope, repeat=True)
                    raw, doc = _download(page, result, directory, bridge, level,
                                         expected=lambda text: _check(text, n))
                    if step < 3:
                        assert _sent(site, step, week) == [doc["sha256"]]
                    else:
                        _open(page, result, directory, level, count=EVENTS[n][2], station=EVENTS[n][1])
                    if step == 0:
                        prior = raw
                    inputs = [raw]
                    docs[level] = dict(**doc, seconds=seconds)
                    page.goto("about:blank")
                    assert len(model.calls) == call + 1 and not uploads
                    print("PASS", week, level, "download, verified text and receipt or final reopen", flush=True)
                    save()
            docs["personal-v2"] = _correct(pages, host, site, model, week, docs["personal"]["sha256"],
                                            directory, bridge)
            print("PASS corrected 80 to 90, manager notified, disconnected link unavailable", flush=True)
            assert not uploads and len(model.calls) == 12
            with site.db() as db:
                assert db.execute("SELECT count(*) FROM weekly_rounds").fetchone()[0] == 9
                assert db.execute("SELECT count(*) FROM hwpx_submissions").fetchone()[0] == 10
                assert db.execute("SELECT count(*) FROM weekly_routes WHERE active=1").fetchone()[0] == 2
                # The correction changes the applied personal input, never a manager's saved plan.
                preserved = [row[0] for row in db.execute(
                    "SELECT s.hash FROM weekly_department_plans p JOIN sources s ON p.source=s.id"
                )]
                assert sorted(preserved) == sorted(
                    item["documents"][level]["sha256"] for item in weeks.values() for level in STEPS[1:]
                )
            weeks[week].update(changed=True, managerPlansPreserved=True, disconnected=True)
            save()
        finally:
            for page in pages:
                page.context.close()
