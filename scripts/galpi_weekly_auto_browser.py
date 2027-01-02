"""Personal weekly drafts with the real background worker, a test clock and no mail."""

from datetime import date, datetime
import json
import time
from unittest.mock import patch

from playwright.sync_api import expect

from galpi import collection, collection_weekly, weekly_auto
from galpi_collection_browser import _rendered
from galpi_panel_browser import btn
from galpi_weekly_chain_browser import BASE, NAMES, PERIOD, _download, _open, _point_at, _weekly, folder
from galpi_weekly_repeat_browser import EVENTS, RepeatTrialModel, _check, _examples
from galpi_works_browser import _member


SPACE = "대중교통"
MEMO = "교통시설 운영회의.hwpx"
EXCLUDED = "이번 예약에서 제외.hwpx"


class AutoTrialModel(RepeatTrialModel):
    """Only two exact synthetic packets. Week two requires the reviewed browser download."""

    attempts = 0

    def authorize(self, n, prior, memo):
        if self.expected or n != len(self.calls) or n not in (0, 1):
            raise ValueError("Unexpected scheduled draft")
        period = {key: (date.fromisoformat(PERIOD[key]) + n * collection_weekly.WEEK).isoformat()
                  for key in ("today", "start", "end")}
        self.expect_step(0, [prior, memo], dict(**period, previous="D1"), f"week{n+1}-personal")

    def packet(self, inputs):
        self.attempts += 1
        return super().packet(inputs)


def _schedule(page, host, out):
    page.goto(host + "/")
    panel = _weekly(page)
    btn(panel, "내 다음 주 계획 작성").click()
    panel.get_by_label("내 업무공간", exact=True).select_option(label=SPACE)
    panel.get_by_label("지난주 계획", exact=True).select_option(label=BASE)
    files = panel.locator(".plan-files")
    if files.get_attribute("open") is None:
        files.locator("summary").click()
    expect(files.get_by_role("checkbox", name=MEMO)).to_be_checked()
    files.get_by_role("checkbox", name=EXCLUDED).uncheck()
    expect(btn(panel, "초안 작성")).to_be_disabled()
    btn(panel, "매주 초안 예약").click()
    form = panel.locator(".plan-schedule")
    form.get_by_label("예약 요일", exact=True).select_option(label="목요일")
    form.get_by_label("예약 시각", exact=True).fill("07:00")
    expect(form).to_contain_text(BASE)
    expect(form).to_contain_text(MEMO)
    expect(form).not_to_contain_text(EXCLUDED)
    consent = form.get_by_role("checkbox", name="매주 선택한 자료의 전문 전송에 동의합니다.", exact=True)
    expect(consent).not_to_be_checked()
    expect(btn(form, "예약 저장")).to_be_disabled()
    consent.check()
    # Changing an approved schedule invalidates its recurring consent.
    form.get_by_label("예약 시각", exact=True).fill("07:01")
    expect(consent).not_to_be_checked()
    expect(btn(form, "예약 저장")).to_be_disabled()
    form.get_by_label("예약 시각", exact=True).fill("07:00")
    consent.check()
    page.screenshot(path=out / "01-scope.png")
    btn(form, "예약 저장").click()
    expect(form.get_by_role("status")).to_contain_text("예약을 저장했습니다.")
    page.screenshot(path=out / "02-saved.png")
    page.goto("about:blank")


def _wait_ready(site, week):
    # Read only. Never invoke a scheduler or a generation endpoint from the test.
    stop = time.monotonic() + 300
    while time.monotonic() < stop:
        with site.db() as db:
            row = db.execute("SELECT state,problem FROM weekly_plan_runs WHERE week=?", (week,)).fetchone()
        if row:
            if row[0] == "ready":
                return
            assert row[0] == "running", (week, row[0], row[1])
        time.sleep(0.25)
    raise AssertionError("Scheduled draft not ready: " + week)


def _check_counts(site, model, count):
    # Leave more than two polling intervals for an early or duplicate request to surface.
    time.sleep(2 * collection_weekly.POLL_SECONDS + 0.25)
    with site.db() as db:
        rows = db.execute("""SELECT r.week,r.state,p.source FROM weekly_plan_runs r
                             LEFT JOIN weekly_plans p ON p.source=r.source AND p.week=r.week
                             ORDER BY r.week""").fetchall()
        assert len(rows) == count and all(r[1] == "ready" and r[2] for r in rows)
        assert db.execute("SELECT count(*) FROM weekly_plans").fetchone()[0] == count
        assert not db.execute("SELECT 1 FROM hwpx_submissions").fetchone()
        assert not db.execute("SELECT 1 FROM hwpx_collections").fetchone()
    assert model.attempts == len(model.calls) == count and not model.expected


def _task(page, host):
    page.goto(host + "/")
    _weekly(page)
    card = page.locator('.weekly-task[data-kind="schedule"]')
    expect(card).to_have_count(1)
    return card


def _draft(page, host, out, label):
    card = _task(page, host)
    expect(card).to_have_attribute("data-state", "ready")
    page.screenshot(path=out / (label + "-task.png"))
    btn(card, "초안 열기").click()
    result = page.locator(".weekly-plan-result")
    expect(result.locator(".plan-document")).to_be_visible()
    page.screenshot(path=out / (label + "-result.png"))
    return result


def _review(page, out):
    pane = page.locator(".onedit-pane")
    frame = page.frame_locator('iframe[title="온편집"]')
    frame.locator("#status-fit-width").click()
    expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "width")
    _point_at(page, frame.locator("#pages .page svg text").filter(has_text="6").first, "6")
    page.keyboard.press("Delete")
    page.keyboard.insert_text("9")
    _rendered(frame, "90명")
    btn(page, "저장").click()
    expect(pane.locator(".editor-status")).to_contain_text("v2", timeout=30000)
    page.screenshot(path=out / "week1-reviewed-onedit.png")


def verify_auto(browser, host, code, site, out):
    assert site.works_lab is None
    expect.set_options(timeout=30000)
    model = site.recorders[0]
    prior, memo, excluded = _examples(site.work.state.onedit, out)
    first = datetime(2027, 1, 7, 7, 0, tzinfo=collection_weekly.KST)
    clock = first.replace(hour=6, minute=59)
    documents, uploads = {}, []

    def today():
        return clock.date()

    def next_thursday():
        nonlocal clock
        clock += collection_weekly.WEEK

    with patch.object(weekly_auto, "now", lambda: clock), patch.object(collection_weekly, "today", today), \
            patch.object(collection, "today", today):
        page = _member(browser, host, code, NAMES[0], "auto@example.org", enter=False,
                       login_form=out / "00-login.png")
        try:
            page.set_viewport_size({"width": 1440, "height": 1000})
            panel = _weekly(page)
            btn(panel, "내 다음 주 계획 작성").click()
            btn(panel, "업무공간 열기").click()
            folder(page, SPACE, {BASE: prior, MEMO: memo, EXCLUDED: excluded})
            page.on("filechooser", lambda _: uploads.append(True))
            _schedule(page, host, out)
            # Close the window, including idle HTTP connections. Retain only
            # the synthetic login in memory to open a fresh context later.
            session = page.context.storage_state()
            page.context.close()
            _check_counts(site, model, 0)
            print("PASS recurring consent, excluded file, zero drafts or calls at 06:59", flush=True)
            for n in range(2):
                assert page.is_closed()
                model.authorize(n, prior, memo)
                if n:
                    # The scheduled instant passes with both the browser and server offline.
                    site = site.restart_web(next_thursday)
                else:
                    clock = first
                week = collection_weekly.following(collection_weekly.monday(today())).isoformat()
                _wait_ready(site, week)
                _check_counts(site, model, n + 1)
                print("PASS", week, "one scheduled draft while app closed", flush=True)
                bridge = site.work.state.onedit
                label = f"week{n+1}-personal"
                context = browser.new_context(storage_state=session, ignore_https_errors=True,
                                              viewport={"width": 1440, "height": 1000}, accept_downloads=True)
                page = context.new_page()
                page.on("filechooser", lambda _: uploads.append(True))
                result = _draft(page, host, out, label)
                _, documents[label] = _download(page, result, out, bridge, label,
                                                expected=lambda text: _check(text, n))
                _open(page, result, out, label, count=EVENTS[n][2], station=EVENTS[n][1])
                if n == 0:
                    _review(page, out)
                    result = _draft(page, host, out, "week1-reviewed")
                    prior, reviewed = _download(page, result, out, bridge, "week1-reviewed",
                                                expected=lambda text: _check(text, 0, True))
                    assert reviewed["lines"] == [line.replace("60명", "90명") for line in documents[label]["lines"]]
                    documents["week1-reviewed"] = reviewed
                    print("PASS reviewed 60→90 in Onedit, reopened latest saved version", flush=True)
                    session = page.context.storage_state()
                    page.context.close()
            card = _task(page, host)
            btn(card, "예약 관리").click()
            form = page.locator(".plan-schedule")
            btn(form, "예약 일시정지").click()
            expect(form.get_by_role("status")).to_contain_text("예약을 일시정지했습니다.")
            page.screenshot(path=out / "week3-paused.png")
            page.context.close()
            next_thursday()
            _check_counts(site, model, 2)
            assert not uploads
            print("PASS restart, edited source continuity, no re-upload, no submission, third week paused", flush=True)
            (out / "auto.json").write_text(json.dumps(dict(
                chrome=browser.version, mail=False, live=model.live, model=model.calls[0]["model"],
                modelCalls=len(model.calls), firstRun=first.isoformat(), secondRunAfterRestart=True,
                pausedThrough=clock.isoformat(), submissions=0, reuploads=len(uploads), documents=documents,
            ), ensure_ascii=False, indent=2) + "\n")
        except Exception:
            if not page.is_closed():
                page.screenshot(path=out / "failed.png")
            raise
        finally:
            if not page.is_closed():
                page.context.close()
