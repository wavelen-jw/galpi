"""Automatic manager drafts over three test weeks, three browser accounts and no mail.

Only in the isolated PostgreSQL browser kit. Individual receipts are injected at
the service boundary. Managers configure, review, edit and submit in Chrome.
"""
from datetime import datetime, timedelta
import json
import re
import time
from unittest.mock import patch

from playwright.sync_api import expect

from galpi import collection, collection_submit, collection_weekly, weekly_auto, weekly_plan, weekly_revision
from galpi.backend.materials import ingest
from galpi.backend.store import dump, uid
from galpi.onedit.weekly_plan import render
from galpi_collection_browser import _rendered
from galpi_panel_browser import btn
from galpi_weekly_chain_browser import (
    NAMES, PERIOD, STEPS, UNITS, ChainTrialModel, _download, _lines, _open, _point_at, _prepare,
    _sent, _submit, _weekly,
)
from galpi_weekly_repeat_browser import EVENTS, _manage, _schedule, _wait_scheduled
from galpi_weekly_revision_browser import MARK, _tasks
from galpi_works_browser import _member


STAFF = ("노선 담당", "시설 담당", "운영 담당")
EXTRA = "1월 23일 다온동 야간 셔틀버스 운행 개시"
TRAINING = "1월 26일 운전원 안전교육 실시"


def _fixtures(bridge, out, n):
    def make(label, rows):
        raw = render(bridge, None, "주간업무계획", f"2027년 1월 {11 + n * 7}일부터",
                     [dict(title=t, details=[v]) for t, v in rows])[0]
        (out / (label + ".hwpx")).write_bytes(raw)
        return raw

    a, b, c = [(title, text) for title, _, text in _schedule(n)]
    first = [a, b]
    other = [c]
    if n == 1:
        other.append(("야간 대중교통 확대", EXTRA))
    if n == 2:
        first.append(("운전원 교육", TRAINING))
    files = [make("staff-1", first), make("staff-2", [c]), make("staff-3", other + [a])]
    corrected = make("staff-1-v2", [a, (b[0], b[1].replace("80명", "90명")),
                                     ("운전원 교육", TRAINING.replace("실시", "취소"))]) if n == 2 else None
    return files, corrected


class ManagerTrialModel(ChainTrialModel):
    """Fail closed unless the whole request equals the next synthetic case."""

    attempts = 0

    def packet(self, inputs):
        self.attempts += 1
        return super().packet(inputs)

    def authorize(self, n, step, files):
        assert self.expected is None
        self.expect_step(step, files, weekly_plan.period(), f"week{n+1}-{STEPS[step]}")

    def revision(self, n, files, old_first=None):
        assert self.expected is None and n in (1, 2)
        answer = weekly_plan.manuscript((self.out / f"synthetic-answer-{len(self.calls)}.txt").read_text())
        lines = [value for task in answer["tasks"]
                 for value in (task["title"], *(row["text"] for row in task["details"]))]
        dates = weekly_plan.period()
        data = dict(start=dates["start"], end=dates["end"], level="department",
                    documents={f"D{i}": dict(enumerate(_lines(raw), 1)) for i, raw in enumerate(files, 1)},
                    previous={"D1": dict(enumerate(_lines(old_first), 1))} if old_first else {},
                    plan={f"P{i}": " ".join(line.split()) for i, line in enumerate(lines, 1)})
        if not old_first:
            data["added"] = ["D3"]
        assert MARK not in dump(data)
        self.expected = (f"week{n+1}-revision", weekly_revision.PROMPT, data)

    @staticmethod
    def mock_answer(data):
        def refs(term, source="documents"):
            return [f"{k}:{i}" for k, doc in data[source].items() for i, text in doc.items()
                    if term in text]

        def task(title, text, term):
            return dict(title=title, details=[dict(text=text, refs=refs(term))])

        if "plan" in data:
            def line(term):
                return next(k for k, value in data["plan"].items() if term in value)

            def change(before, after):
                return dict(line=line(before), before=before, after=after,
                            oldRefs=refs(before, "previous"), refs=refs(after))

            if "added" in data:
                return dump(dict(changes=[], notices=[], questions=[],
                                 merges=[dict(line=line(term), refs=refs(term)) for term in ("22일", "결재")],
                                 additions=[task("야간 대중교통 확대", EXTRA, EXTRA)]))
            return dump(dict(changes=[change("80명", "90명"), change("실시", "취소")], notices=[]))
        n = (int(data["start"][-2:]) - 11) // 7
        tasks = []
        for title, term, text in _schedule(n):
            if term == "80명" and refs("90명"):
                term, text = "90명", text.replace("80명", "90명")
            tasks.append(task(title, text, text))
        if refs(EXTRA):
            tasks.append(task("야간 대중교통 확대", EXTRA, EXTRA))
        if refs(TRAINING):
            tasks.append(task("운전원 교육", TRAINING, TRAINING))
        return dump(dict(tasks=tasks, questions=[]))


def _staff_board(page, form):
    panel = _weekly(page)
    btn(panel, "담당자·부서에 제출 요청").click()
    with page.expect_file_chooser() as chooser:
        btn(panel, "기기에서 선택").click()
    chooser.value.set_files(dict(name=UNITS[1] + " 주간업무계획.hwpx", mimeType="application/hwp+zip", buffer=form))
    panel.get_by_label("제출할 담당자·부서", exact=True).fill("\n".join(STAFF))
    panel.get_by_label("제출 기한", exact=True).fill(PERIOD["today"])
    btn(panel, "주간보고 시작").click()
    expect(panel.locator(".collection-board .collection-total")).to_have_text("0/3", timeout=90000)
    page.goto("about:blank")


def _configure(page, host, step, out):
    card = _tasks(page, host).locator('.weekly-task[data-kind="manage"]')
    btn(card, "자동 작성 예약").click()
    box = page.locator('.plan-schedule[data-kind="manager"]')
    if step != 1:
        box.get_by_label("작성 단위", exact=True).select_option(STEPS[step])
    expect(box).to_have_attribute("data-level", STEPS[step])
    box.get_by_label("예약 요일", exact=True).select_option("3")
    box.get_by_label("예약 시각", exact=True).fill("11:00")
    expect(btn(box, "예약 저장")).to_be_disabled()
    consent = box.get_by_role("checkbox", name="매주 제출 자료의 전문 전송에 동의합니다.", exact=True)
    consent.check()
    box.get_by_label("예약 시각", exact=True).fill("11:30")
    expect(consent).not_to_be_checked()
    box.get_by_label("예약 시각", exact=True).fill("11:00")
    expect(btn(box, "예약 저장")).to_be_disabled()
    consent.check()
    page.screenshot(path=out / (STEPS[step] + "-schedule.png"))
    btn(box, "예약 저장").click()
    expect(box).to_contain_text("예약을 저장했습니다.")
    # No receipt exists yet to infer the unit. Reopening from the board must
    # restore the saved level without consenting to any changes.
    btn(_tasks(page, host), "제출 현황").click()
    btn(page.locator(".collection-board"), "주간계획 자동 작성 예약").click()
    expect(box).to_have_attribute("data-level", STEPS[step])
    expect(box.get_by_label("예약 시각", exact=True)).to_have_value("11:00")
    expect(consent).not_to_be_checked()
    page.goto("about:blank")


def _seed(site, week, index, raw):
    """Use an isolated synthetic submission, never a link or a mailbox."""
    with site.db() as db:
        row, = db.execute(
            """SELECT t.id,t.applied,c.manager FROM hwpx_targets t JOIN hwpx_collections c ON t.collection=c.id
               JOIN weekly_rounds r ON r.job=c.id WHERE r.week=? AND t.name=?""", (week, STAFF[index])
        ).fetchall()

    def register(db, sid, status):
        assert status in ("extracted", "partial")
        db.execute("INSERT INTO galpi_editions VALUES(?,?,?)", (sid, sid, ""))
        collection_submit.register(db, row["id"], "weekly", "department:" + uid("S"),
                                   dict(id=sid, number=2 if row["applied"] else 1), row["applied"])

    name = f"개인계획 {week} {index+1} {uid('D')}.hwpx"
    ingest(site.work.state.store, "@account-" + row["manager"], name, raw,
           reserve_version=register, defer_vectors=True, initial_approval=0)


def _wait(site, week, step, target="ready"):
    until = time.monotonic() + 300
    while time.monotonic() < until:
        with site.db() as db:
            row = db.execute(
                """SELECT r.state,r.problem FROM weekly_manager_runs r
                   JOIN weekly_rounds w ON w.job=r.job WHERE w.week=? AND r.level=?""",
                (week, STEPS[step]),
            ).fetchone()
        if row:
            if row["state"] == target:
                return
            if row["state"] in ("blocked", "failed", "questions"):
                raise AssertionError((week, STEPS[step], dict(row)))
        time.sleep(0.25)
    raise AssertionError((week, STEPS[step], target, row and dict(row)))


def _draft(page, host, step, n, out):
    card = _tasks(page, host).locator('.weekly-task[data-kind="manage"]')
    expect(card).to_contain_text("1/1곳" if step != 1 else "2/3명" if n == 1 else "3/3명")
    if step < 3 and n:
        expect(page.locator(".weekly-assignment").get_by_role("button", name="저장본 열기", exact=True)).to_have_count(0)
    page.screenshot(path=out / (STEPS[step] + "-tasks.png"))
    btn(card, "초안 열기").click()
    result = page.locator(".weekly-plan-result")
    expect(result.locator(".plan-document")).to_be_visible()
    page.screenshot(path=out / (STEPS[step] + "-draft.png"))
    return result


def _edit(page, host, out):
    frame = page.frame_locator('iframe[title="온편집"]')
    frame.locator("#status-fit-width").click()
    expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "width")
    _point_at(page, frame.locator("#pages .page svg text").filter(has_text="승").last, "승")
    page.keyboard.press("End")
    page.keyboard.insert_text(MARK)
    _rendered(frame, MARK)
    btn(page, "저장").click()
    expect(page.locator(".onedit-pane .editor-status")).to_contain_text("v2", timeout=30000)
    page.screenshot(path=out / "department-edited.png")
    return _draft(page, host, 1, 2, out)


def _review(page, host, n, out):
    card = _tasks(page, host).locator('.weekly-task[data-kind="manage"]')
    expect(card).to_contain_text("3/3")
    page.screenshot(path=out / "department-update-task.png")
    btn(card, "변경 내용 확인").click()
    form = page.locator(".weekly-update")
    expect(form.locator(".weekly-update-item").first).to_be_visible()
    expect(form).to_contain_text("다온동" if n == 1 else "취소")
    if n == 2:
        expect(form).to_contain_text(re.compile("90\\s*명"))
    expect(form.get_by_role("radio")).to_have_count(0)
    page.screenshot(path=out / "department-proposal.png")
    btn(form, "변경안 저장").click()
    result = page.locator(".weekly-plan-result")
    expect(result.locator(".plan-document")).to_be_visible(timeout=90000)
    page.screenshot(path=out / "department-saved.png")
    return result


def _check(n, step, text, *, before=False):
    _, station, count = EVENTS[n]
    if n == 2 and not before:
        count = "90명"
        assert "80명" not in text
        if step == 1:
            assert "취소" in text and MARK.replace(" ", "") in text
        else:
            assert "안전교육" not in text
    if n == 1:
        assert ("다온동" in text) == (not before)
    assert text.count(count) == 1 and "설명회" in text and station in text, text
    if step == 1:
        assert text.count(f"1월{15 + n * 7}일") == 1, text
    assert not any(s in text for i, (_, s, _) in enumerate(EVENTS) if i != n)


def verify_manager(browser, host, code, site, out, *, correction_only=False):
    assert site.works_lab is None
    expect.set_options(timeout=30000)
    model, bridge = site.recorders[0], site.work.state.onedit
    form = render(bridge, None, "주간업무계획", "다음 주",
                  [dict(title="사업명", details=["추진 일정과 내용"])])[0]
    members, links, weeks = {}, {}, {}
    first = 2 if correction_only else 0
    instant = datetime(2027, 1, 7 + 7 * first, 10, 59, tzinfo=collection_weekly.KST)

    def today():
        return instant.date()

    def save():
        report = dict(chrome=browser.version, mail=False, live=model.live, accounts=len(members),
                      syntheticStaff=len(STAFF), modelCalls=len(model.calls), weeks=weeks)
        (out / "manager.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    with patch.object(weekly_auto, "now", lambda: instant), patch.object(collection_weekly, "today", today), \
            patch.object(collection, "today", today), patch.dict(PERIOD, today=today().isoformat()):
        try:
            for step in range(1, 4):
                page = _member(browser, host, code, NAMES[step], f"manager{step}@example.org", enter=False,
                               login_form=out / "00-login.png" if step == 1 else None)
                members[step] = page.context
                page.set_viewport_size({"width": 1440, "height": 1024})
                if step == 1:
                    _staff_board(page, form)
                else:
                    links[step-1] = _prepare(page, host, step, form)
                _configure(page, host, step, out)
                page.close()
            assert len(set(links.values())) == 2 and not model.calls
            print("PASS three managers scheduled once, zero calls, zero mail", flush=True)
            for n in range(first, 3):
                directory = out / f"week{n+1}"
                directory.mkdir(exist_ok=True)
                if n > first:
                    # Advance to Monday first, exactly as the weekly calendar does.
                    # Jumping directly to a deadline can miss the round after 16:00 KST.
                    instant = (instant + timedelta(days=4)).replace(hour=10, minute=59)
                    links.clear()
                week = collection_weekly.monday(today()).isoformat()
                _wait_scheduled(site, week)
                if n > first:
                    instant += timedelta(days=3)
                print("PASS", week, "three weekly rounds ready", flush=True)
                docs = {}
                weeks[week] = dict(period=weekly_plan.period(), documents=docs)
                files, corrected = _fixtures(bridge, directory, n)
                initial = files[:2] if n == 1 else files
                calls = len(model.calls)
                model.authorize(n, 1, initial)
                for i, raw in enumerate(initial):
                    _seed(site, week, i, raw)
                if n == 1:
                    time.sleep(2 * collection_weekly.POLL_SECONDS + 0.25)
                    assert model.expected and calls == len(model.calls)
                    instant = instant.replace(hour=11, minute=0)
                for step, context in members.items():
                    label = STEPS[step]
                    _wait(site, week, step)
                    calls += 1
                    assert not model.expected and len(model.calls) == calls
                    page = context.new_page()
                    page.set_viewport_size({"width": 1440, "height": 1024})
                    result = _draft(page, host, step, n, directory)
                    if step == 1 and n:
                        before, docs["before"] = _download(
                            page, result, directory, bridge, "before", expected=lambda t: _check(n, step, t, before=True))
                        if n == 2:
                            _open(page, result, directory, "before", count="80명")
                            result = _edit(page, host, directory)
                            edited, docs["edited"] = _download(
                                page, result, directory, bridge, "edited", expected=lambda t: _check(n, step, t, before=True))
                            assert _lines(before) == [line.replace(MARK, "") for line in _lines(edited)]
                            assert sum(MARK in line for line in _lines(edited)) == 1
                        page.goto("about:blank")
                        if n == 1:
                            model.revision(n, files)
                            _seed(site, week, 2, files[2])
                        else:
                            model.revision(n, [corrected, *files[1:]], files[0])
                            _seed(site, week, 0, corrected)
                        _wait(site, week, step, "proposal")
                        calls += 1
                        assert len(model.calls) == calls and not model.expected
                        assert not _sent(site, 1, week)
                        result = _review(page, host, n, directory)
                        assert len(model.calls) == calls
                        print("PASS", week, "automatic proposal, manual save, no second call", flush=True)
                    raw, docs[label] = _download(
                        page, result, directory, bridge, label, expected=lambda t: _check(n, step, t))
                    if step < 3:
                        assert not _sent(site, step, week)
                        model.authorize(n, step + 1, [raw])
                        _submit(page, result, site, step, links.get(step), [], directory, week=week,
                                period=weekly_plan.period(), repeat=True)
                        assert _sent(site, step, week) == [docs[label]["sha256"]]
                        if n == first:
                            receiver = members[step+1].new_page()
                            row = _manage(_tasks(receiver, host), "연결 허용")
                            expect(row).to_contain_text("연결됨")
                            receiver.close()
                    if step == 3 or (step == 1 and n):
                        _open(page, result, directory, label, count="90명" if n == 2 else EVENTS[n][2],
                              station=EVENTS[n][1])
                    page.close()
                    print("PASS", week, label, "scheduled HWPX and handoff or final reopen", flush=True)
                    save()
                assert calls == len(model.calls)
            time.sleep(2 * collection_weekly.POLL_SECONDS + 0.25)
            # The ordinary local collection report is independent of the weekly
            # drafts. Let that worker finish before tearing down the test kit.
            deadline = time.monotonic() + 90
            while True:
                with site.db() as db:
                    states = [r[0] for r in db.execute("SELECT state FROM collection_report_runs")]
                if "pending" not in states or time.monotonic() >= deadline:
                    break
                time.sleep(0.5)
            assert all(s in ("ready", "review") for s in states), states
            print("Local collection report worker finished", len(states), flush=True)
            expected_calls = 4 if correction_only else 11
            assert model.attempts == len(model.calls) == expected_calls and not model.expected
            with site.db() as db:
                for table, count in (("weekly_manager_schedules", 3), ("weekly_rounds", 3 * len(weeks)),
                                     ("weekly_department_plans", expected_calls),
                                     ("hwpx_submissions", 5 * len(weeks) + 1)):
                    assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == count, table
            if correction_only:
                print("PASS final correction week, three drafts, one proposal, two explicit handoffs", flush=True)
            else:
                print("PASS three weeks, nine drafts, two proposals, six explicit manager handoffs", flush=True)
        finally:
            for context in members.values():
                context.close()
