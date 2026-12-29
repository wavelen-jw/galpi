"""Three weeks of opted-in personal plans and an afternoon correction. No mail."""

from collections import Counter
from datetime import date, datetime
import json
import time
from unittest.mock import patch

from playwright.sync_api import expect

from galpi import collection, collection_weekly, weekly_auto, weekly_discovery, weekly_plan
from galpi.backend.store import digest, dump
from galpi.onedit.weekly_plan import render
from galpi_collection_review_browser import _native
from galpi_panel_browser import btn
from galpi_weekly_auto_browser import EXCLUDED, SPACE, _draft, _review, _wait_ready
from galpi_weekly_chain_browser import BASE, NAMES, PERIOD, _download, _lines, _open, _weekly, folder
from galpi_weekly_model import WeeklyTrialModel
from galpi_weekly_plan_browser import _MEMOS
from galpi_weekly_repeat_browser import EVENTS, _check, _schedule
from galpi_works_browser import _member

LONG_TERM = "교통시설 연간 정비계획.hwpx"
CHANGE = "새봄역 공사일 변경 공문.hwpx"
STEPS = ("week1-personal", "week1-update", "week2-personal", "week3-personal")


def _fixtures(bridge, out):
    prior = render(bridge, None, "주간업무계획", "2027. 1. 4. ~ 1. 10.", [
        dict(title="순환버스 노선 개편", details=[_schedule(0)[0][2]]),
        dict(title="청사 출입증 회수", details=["1월 6일 출입증 회수 완료"]),
    ])[0]
    memos = {
        "long-term": ["2027년 교통시설 정비계획 (2026년 10월 확정)",
                      "청사 보일러 검사와 차고지 보수는 2026년 12월에 완료하였다.",
                      "2027년 1월 12일 운수종사자 보수교육 개최 예정",
                      "정류장 승강기 교체 확정 일정", *[_schedule(n)[2][2] for n in range(3)]],
        "correction": ["교통시설과 회의 결과 (2027년 1월 7일 오후 확정)",
                       "새봄역 정류장 승강기 교체일을 1월 15일에서 1월 14일로 변경 확정함."],
        "excluded": ["1월 12일 감사자료 설명회 개최 확정"],
        "other": ["1월 14일 지역축제 발대식 개최 확정"],
    }
    for n, (bus, _, _) in enumerate(EVENTS):
        decision, meeting, _ = _schedule(n)
        lines = [f"{bus} 노선 개편 추진 공문 (2027년 1월 {7+n*7}일)", decision[2]]
        if not n:
            lines.extend(["기존 정비계획에 적힌 1월 12일 운수종사자 보수교육은 취소 확정함.",
                          "1월 11~17일 중 환승센터 간담회 개최 여부와 날짜는 미확정으로 협의 필요."])
        lines.append(["구분", "확정 일정", "대민 안내", meeting[2]])
        memos[f"notice{n+1}"] = lines
    files = _native(bridge.assets, _MEMOS, dump(memos).encode(), list(memos))
    files["prior"] = prior
    directory = out / "inputs"
    directory.mkdir(exist_ok=True)
    for label, raw in files.items():
        (directory / (label + ".hwpx")).write_bytes(raw)
    return files


class DiscoveryTrialModel(WeeklyTrialModel):
    """Gate every actual request against fresh HWPX bytes and the exact generated manuscript."""

    expected = None
    attempts = 0

    def authorize(self, n, prior, active, *, update=False):
        step = f"week{n+1}-" + ("update" if update else "personal")
        if self.expected or step != STEPS[len(self.calls)]:
            raise ValueError("Unscheduled request")
        period = {key: (date.fromisoformat(PERIOD[key]) + n * collection_weekly.WEEK).isoformat()
                  for key in ("today", "start", "end")}
        if update:
            tasks = weekly_plan.manuscript((self.out / "synthetic-answer-1.txt").read_text())["tasks"]
            lines = [line for task in tasks for line in [task["title"], *task["details"]]]
            period["plan"] = {f"P{i}": " ".join(line.split()) for i, line in enumerate(lines, 1)}
            assert "90명" not in dump(period["plan"])
        self.expected = (step, (weekly_discovery.UPDATE if update else weekly_discovery.PROMPT)
                         + weekly_plan.MARKER, dict(**period, previous="D1"), _lines(prior),
                         Counter(dump(_lines(raw)) for raw in active))

    def packet(self, inputs):
        self.attempts += 1
        if not self.expected:
            raise ValueError("No authorized discovery request")
        step, prefix, period, prior, allowed = self.expected
        self.expected = None
        data = json.loads(inputs[0]["content"].removeprefix(prefix))
        docs = data["documents"]
        if (inputs != [dict(role="user", content=prefix + dump(data))] or data != dict(**period, documents=docs)
                or list(docs) != [f"D{i+1}" for i in range(len(docs))]
                or any(list(doc) != [str(i+1) for i in range(len(doc))] for doc in docs.values())
                or list(docs["D1"].values()) != prior
                or Counter(dump(list(doc.values())) for k, doc in docs.items() if k != "D1") != allowed):
            raise ValueError("Discovery prompt or source outside authorized synthetic inputs")
        hashes = {k: digest(dump(list(doc.values())).encode()) for k, doc in docs.items()}
        (self.out / (step + "-input.json")).write_text(json.dumps(data, ensure_ascii=False, indent=2))
        return data, dict(step=step, documents=hashes)

    @staticmethod
    def mock_answer(data):
        def refs(text):
            result = [f"{code}:{i}" for code, doc in data["documents"].items()
                      for i, line in doc.items() if text in line]
            assert result
            return result

        if "plan" in data:
            line = next(key for key, value in data["plan"].items() if "1월 15일" in value)
            return dump(dict(changes=[dict(line=line, before="1월 15일", after="1월 14일",
                                           refs=refs("변경 확정함"))], notices=[], additions=[]))
        n = (date.fromisoformat(data["start"]).day-11)//7
        tasks = [dict(title=title, details=[text], refs=refs(text), kind="new" if i or n else "ongoing")
                 for i, (title, _, text) in enumerate(_schedule(n))]
        questions = [] if n else [dict(text="환승센터 간담회 개최 여부 확인", refs=refs("간담회"))]
        return dump(dict(tasks=tasks, questions=questions))


def _reserve(page, host, out):
    page.goto(host + "/")
    panel = _weekly(page)
    btn(panel, "내 다음 주 계획 작성").click()
    panel.get_by_label("내 업무공간", exact=True).select_option(label=SPACE)
    panel.get_by_label("지난주 계획", exact=True).select_option(label=BASE)
    files = panel.locator(".plan-files")
    if files.get_attribute("open") is None:
        files.locator("summary").click()
    expect(files.get_by_role("checkbox", name=LONG_TERM)).to_be_checked()
    files.get_by_role("checkbox", name=EXCLUDED).uncheck()
    btn(panel, "매주 초안 예약").click()
    form = panel.locator(".plan-schedule")
    form.get_by_label("예약 요일", exact=True).select_option(label="목요일")
    form.get_by_label("예약 시각", exact=True).fill("07:00")
    discovery = form.get_by_role("checkbox", name="새로 추가한 업무자료 자동 포함", exact=True)
    expect(discovery).not_to_be_checked()
    form.get_by_role("checkbox", name="매주 선택한 자료의 전문 전송에 동의합니다.", exact=True).check()
    discovery.check()
    consent = form.get_by_role("checkbox", name="새 자료를 포함한 전문 전송과 변경안 작성에 동의합니다.", exact=True)
    expect(consent).not_to_be_checked()
    expect(btn(form, "예약 저장")).to_be_disabled()
    expect(form).to_contain_text(LONG_TERM)
    expect(form).to_contain_text(BASE)
    consent.check()
    page.screenshot(path=out / "01-scope.png")
    btn(form, "예약 저장").click()
    expect(form.get_by_role("status")).to_contain_text("예약을 저장했습니다.")
    page.screenshot(path=out / "02-saved.png")


def _add(page, host, name, raw):
    page.goto(host + "/")
    btn(page, "업무공간").click()
    library = page.get_by_role("dialog", name="업무공간", exact=True)
    switch = library.locator(".folder-switch")
    expect(switch).to_be_attached()
    if switch.is_visible() and switch.get_attribute("aria-expanded") == "false":
        switch.click()
    library.locator(".workspace-folder").filter(has_text=SPACE).click()
    expect(library.get_by_role("heading", name=SPACE, exact=True)).to_be_visible()
    with page.expect_file_chooser() as picker:
        btn(library, "파일 올리기").click()
    picker.value.set_files(dict(name=name, mimeType="application/hwp+zip", buffer=raw))
    expect(library.locator(".file-entry").filter(has_text=name)).to_be_visible()


def _wait_for_update(site):
    until = time.monotonic() + 300
    while time.monotonic() < until:
        with site.db() as db:
            row = db.execute("""SELECT p.plan FROM weekly_plan_runs r JOIN weekly_plans p
                                 ON p.source=r.source WHERE r.week=?""", (PERIOD["start"],)).fetchone()
        update = json.loads(row[0]).get("_discovery", {}).get("update") or {}
        if update.get("state") == "ready":
            return
        assert update.get("state") != "failed", update.get("message")
        time.sleep(0.25)
    raise AssertionError("No automatic proposed change")


def _counts(site, model, calls, weeks):
    time.sleep(2 * collection_weekly.POLL_SECONDS + 0.25)
    assert model.attempts == len(model.calls) == calls and not model.expected
    with site.db() as db:
        assert db.execute("SELECT count(*) FROM weekly_plan_runs WHERE state='ready'").fetchone()[0] == weeks
        assert not db.execute("SELECT 1 FROM hwpx_submissions").fetchone()
        assert not db.execute("SELECT 1 FROM hwpx_collections").fetchone()


def _verify(text, n, reviewed=False, changed=False):
    _check(text, n, corrected=reviewed)
    assert not any(term in text for term in ("감사자료", "지역축제", "보수교육", "간담회", "보일러"))
    if n == 0:
        assert ("1월14일" if changed else "1월15일") in text
        assert ("1월15일" if changed else "1월14일") not in text


def verify_discovery(browser, host, code, site, out):
    assert site.works_lab is None
    expect.set_options(timeout=30000)
    model = site.recorders[0]
    bridge = site.work.state.onedit
    files = _fixtures(bridge, out)
    prior, active = files["prior"], [files["long-term"]]
    first = datetime(2027, 1, 7, 7, tzinfo=collection_weekly.KST)
    clock = first.replace(hour=6, minute=59)
    documents, scans, changes = {}, {}, []

    def today():
        return clock.date()

    def reopen():
        context = browser.new_context(storage_state=session, ignore_https_errors=True,
                                      viewport={"width": 1440, "height": 1000}, accept_downloads=True)
        return context.new_page()

    with patch.object(weekly_auto, "now", lambda: clock), patch.object(collection_weekly, "today", today), \
            patch.object(collection, "today", today):
        page = _member(browser, host, code, NAMES[0], "discover@example.org", enter=False,
                       login_form=out / "00-login.png")
        try:
            page.set_viewport_size({"width": 1440, "height": 1000})
            btn(page, "업무공간").click()
            folder(page, "문화행사", {"다른 부서 계획.hwpx": files["other"]})
            folder(page, SPACE, {BASE: prior, LONG_TERM: active[0], EXCLUDED: files["excluded"]})
            _reserve(page, host, out)
            _counts(site, model, 0, 0)
            print("PASS explicit discovery consent, no pre-dispatch", flush=True)
            for n, (bus, station, count) in enumerate(EVENTS):
                clock = first.replace(hour=6, minute=59) + n * collection_weekly.WEEK
                notice = files[f"notice{n+1}"]
                assert any("[표 " in line and count in line for line in _lines(notice))
                _add(page, host, f"{bus} 개최 공문.hwpx", notice)
                active.append(notice)
                session = page.context.storage_state()
                page.context.close()
                _counts(site, model, 0 if not n else n+1, n)
                model.authorize(n, prior, active)
                clock = first + n * collection_weekly.WEEK
                week = (collection_weekly.monday(today()) + collection_weekly.WEEK).isoformat()
                _wait_ready(site, week)
                _counts(site, model, 1 if not n else n+2, n+1)
                page = reopen()
                label = f"week{n+1}-personal"
                result = _draft(page, host, out, label)
                summary = result.locator(".plan-scan")
                expect(summary).to_contain_text(f"업무자료 {len(active)+1}개 검토")
                scans[label] = summary.inner_text()
                if n == 0:
                    expect(result.locator(".plan-review")).to_contain_text("간담회")
                raw, documents[label] = _download(page, result, out, bridge, label,
                                                  expected=lambda text: _verify(text, n))
                _open(page, result, out, label, count=count, station=station)
                print("PASS", week, "new table and dated long-term plan, excluded sources, Onedit", flush=True)
                if n:
                    prior = raw
                    continue

                _review(page, out)
                result = _draft(page, host, out, "week1-reviewed")
                _, reviewed = _download(page, result, out, bridge, "week1-reviewed",
                                        expected=lambda text: _verify(text, 0, reviewed=True))
                assert reviewed["lines"] == [s.replace("60명", "90명") for s in documents[label]["lines"]]
                documents["week1-reviewed"] = reviewed
                _counts(site, model, 1, 1)
                clock = first.replace(hour=14)
                active.append(files["correction"])
                model.authorize(0, prior, active, update=True)
                _add(page, host, CHANGE, files["correction"])
                session = page.context.storage_state()
                page.context.close()
                _wait_for_update(site)
                _counts(site, model, 2, 1)
                page = reopen()
                result = _draft(page, host, out, "week1-proposal")
                proposal = result.locator(".weekly-update")
                expect(proposal.locator(".weekly-update-item").first).to_be_visible()
                expect(proposal.get_by_role("radio")).to_have_count(0)
                changes = proposal.locator(".weekly-update-item").all_inner_texts()
                _, pending = _download(page, result, out, bridge, "week1-pending",
                                       expected=lambda text: _verify(text, 0, reviewed=True))
                assert pending == reviewed
                save = btn(proposal, "변경안 저장")
                save.scroll_into_view_if_needed()
                page.screenshot(path=out / "week1-update.png")
                save.click()
                expect(proposal).to_have_count(0)
                result = _draft(page, host, out, "week1-revised")
                expect(result.locator(".weekly-update")).to_have_count(0)
                prior, updated = _download(page, result, out, bridge, "week1-revised",
                                           expected=lambda text: _verify(text, 0, reviewed=True, changed=True))
                assert sum(a != b for a, b in zip(reviewed["lines"], updated["lines"], strict=True)) == 1
                documents["week1-revised"] = updated
                _open(page, result, out, "week1-revised", count="90명", station=station)
                _counts(site, model, 2, 1)
                print("PASS Onedit 60→90 retained, afternoon date correction, prior save intact until approval", flush=True)
            _counts(site, model, 4, 3)
            (out / "discovery.json").write_text(json.dumps(dict(
                chrome=browser.version, mail=False, live=model.live, model=model.calls[0]["model"],
                modelCalls=len(model.calls), weeks=3, submissions=0, documents=documents, scans=scans,
                changes=changes, priorIntactUntilApproval=True, editedPriorReused=True,
            ), ensure_ascii=False, indent=2) + "\n")
            print("PASS three recurring drafts and one proposal, no duplicate calls or submissions", flush=True)
        finally:
            if not page.is_closed():
                page.context.close()
