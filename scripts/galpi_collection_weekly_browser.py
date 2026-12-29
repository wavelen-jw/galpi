"""--open --collection-weekly. Synthetic HWPX, loopback HTTPS WORKS and real member UI."""

from datetime import date, datetime, timezone
from hashlib import sha256
import json
import time
from unittest.mock import patch

from playwright.sync_api import expect

from galpi import collection, collection_weekly, works_auth
from galpi_collection_browser import _editor, _expand_links, _rendered
from galpi_collection_mail_browser import MANAGER, _page, _ready_results, _worker
from galpi_collection_review_browser import _native, _SEED
from galpi_weekly_ui import calendar
from galpi_panel_browser import btn
from galpi_test_works import WorksLab
from galpi_works_browser import _member


DEPARTMENTS = (("정보통신과", "it@example.org"), ("민원서비스과", "service@example.org"))
TITLE = "시민서비스국 주간업무보고"
FIRST = "2027-03-08"
SECOND = "2027-03-15"
THIRD = "2027-03-22"


def _examples(assets):
    data = [
        ("form", "", "", False, ["차주 계획", ""]),
        ("first", DEPARTMENTS[0][0], "민원창구 10곳 점검", False, ["차주 계획", "잔여 2곳 점검"]),
        ("late", DEPARTMENTS[1][0], "민원창구 일정 협의", False, ["차주 계획", "우선 개통"]),
        ("second", DEPARTMENTS[0][0], "잔여 2곳 점검 완료", False, ["차주 계획", "전산망 정비"]),
        ("third", DEPARTMENTS[0][0], "전산망 정비", False, ["차주 계획", "현장 지원"]),
    ]
    source = json.dumps(dict(title=TITLE, label="금주 실적", items=data)).encode()
    return _native(assets, _SEED, source, [row[0] for row in data])


def verify_weekly(browser, host, code, site, out):
    lab = site.works_lab
    assert isinstance(lab, WorksLab)
    config = works_auth.settings()
    assert config.environment == "lab" and lab.base.startswith("https://127.0.0.1:")
    assert config.mail_url == lab.base + "/v1.0/users/me/mail"
    assert config.authorize_url.startswith(lab.base + "/") and config.token_url.startswith(lab.base + "/")
    expect.set_options(timeout=30000)
    # Pin calendar dates only. Real OAuth, lease and mail clocks must keep running.
    day = date.fromisoformat(FIRST)

    def today():
        return day

    with patch.object(collection_weekly, "today", today), patch.object(collection, "today", today):
        store = site.work.state.onedit.store
        examples = _examples(site.work.state.onedit.assets)
        form = out / (TITLE + ".hwpx")
        form.write_bytes(examples["form"])
        checksum = sha256(examples["form"]).hexdigest()
        # Check the new round before the old round picks up its delayed reply.
        worker = site.work.state.collection_mail
        _worker(worker, worker.task.get_loop())
        page = _member(browser, host, code, *MANAGER, login_form=out / "00-login.png")
        page.set_viewport_size({"width": 1366, "height": 960})
        panel = page.get_by_role("dialog", name="자료 취합", exact=True)
        board = panel.locator(".collection-board")
        total = board.locator(".collection-total")
        series = panel.locator(".weekly-series")
        preview = page.get_by_role("dialog", name="네이버웍스 요청 메일 발송", exact=True)
        checks = []
        links = set()
        documents = set()
        weeks = {}
        receipts = {}
        service_links = {}

        def passed(name):
            print("PASS", name, flush=True)
            checks.append(name)

        def shot(name):
            page.screenshot(path=out / (name + ".png"))

        def jobs():
            with site.db() as db:
                return [row["id"] for row in db.execute("SELECT id FROM hwpx_collections ORDER BY rowid")]

        def visit(week):
            btn(panel, week + " 회차 열기").click()
            expect(board).to_be_visible()

        def advance(value):
            nonlocal day, site, store
            # No dashboard tab is open while the scheduled work runs.
            btn(panel, "닫기").click()
            expect(panel).to_have_count(0)
            page.goto("about:blank")
            count = len(lab.sent)

            def move_calendar():
                nonlocal day
                day = date.fromisoformat(value)

            if value == THIRD:
                site = site.restart_web(move_calendar)
                store = site.work.state.onedit.store
                restarted = site.work.state.collection_mail
                _worker(restarted, restarted.task.get_loop())
                passed("restarted Galpi web server on the same PostgreSQL database between weeks")
            else:
                move_calendar()
            if value in (SECOND, THIRD):
                # Wait for the real ASGI worker, without opening the app or calling tick.
                stop = time.monotonic() + 45
                while time.monotonic() < stop:
                    with site.db() as db:
                        if db.execute("SELECT 1 FROM weekly_rounds WHERE week=? AND ready=1", (value,)).fetchone():
                            break
                    time.sleep(0.2)
                else:
                    raise AssertionError("scheduled round not prepared: " + value)
                passed(value + " prepared in background while dashboard closed")
            else:
                collection_weekly.tick(store)
            first = jobs()
            collection_weekly.tick(store)
            assert first == jobs() and len(lab.sent) == count
            page.goto(host + "/")
            btn(page, "자료 취합").click()
            btn(panel, "주간업무보고").click()
            calendar(panel)
            passed(value + " scheduler replay, no automatic mail and return to weekly work")

        def send(week, due, clock="16:00"):
            before = len(lab.sent)
            assert before == len(weeks) * len(DEPARTMENTS)
            expect(total).to_have_text("0/2", timeout=90000)
            expect(board.locator(".collection-overview")).to_contain_text(due)
            with site.db() as db:
                row = db.execute("""SELECT c.id,c.deadline,c.template,s.hash
                    FROM weekly_rounds r JOIN hwpx_collections c ON c.id=r.job
                    JOIN sources s ON s.id=c.template WHERE r.week=?""", (week,)).fetchone()
                assert row and row["deadline"] == due and row["hash"] == checksum
                job = row["id"]
                rows = db.execute("""SELECT name,doc,applied FROM hwpx_targets
                    WHERE collection=? ORDER BY ordinal""", (job,)).fetchall()
                assert [r["name"] for r in rows] == [d[0] for d in DEPARTMENTS]
                assert all(r["doc"] and not r["applied"] for r in rows)
                assert not db.execute("SELECT 1 FROM collection_mail WHERE job=?", (job,)).fetchone()
            assert job not in weeks.values()
            weeks[week] = job
            assert jobs() == list(weeks.values())
            _expand_links(board, weekly=True)
            btn(board, "기관명·메일·링크 복사").click()
            expect(board).to_contain_text("링크 2개를 복사했습니다.")
            lines = page.evaluate("navigator.clipboard.readText()").splitlines()
            assert len(lines) == len(DEPARTMENTS)
            destinations = []
            for line, department, target in zip(lines, DEPARTMENTS, rows, strict=True):
                name, email, link = line.split("\t")
                assert (name, email) == department
                assert link.startswith(host + "/#join=" + target["doc"] + ".")
                assert link not in links and target["doc"] not in documents
                links.add(link)
                documents.add(target["doc"])
                destinations.append(link)
            btn(board, "요청 메일 발송").click()
            expect(preview).to_contain_text("2곳 · 2통")
            if not before:
                expect(btn(preview, "2통 발송")).to_be_disabled()
                with page.expect_popup() as popup:
                    btn(preview, "네이버웍스 발송 권한 연결").click()
                if not popup.value.is_closed():
                    popup.value.wait_for_event("close")
            expect(btn(preview, "2통 발송")).to_be_enabled()
            assert len(lab.sent) == before
            expect(preview).to_contain_text(due)
            shot(week + "-preview")
            btn(preview, "2통 발송").click()
            expect(preview).to_contain_text("네이버웍스 접수 2건", timeout=90000)
            btn(preview, "확인").click()
            sent = lab.sent[before:]
            assert len(sent) == 2 and len({m["subject"] for m in sent}) == 1
            for i, msg in enumerate(sent):
                assert msg["to"] == DEPARTMENTS[i][1] and not {"cc", "bcc"}.intersection(msg)
                assert msg["body"].count("#join=") == 1 and destinations[i] in msg["body"]
                assert due + " " + clock in msg["body"]
            service_links[week] = destinations[1]
            receipts[week] = sent[0]["subject"]
            assert len(set(receipts.values())) == len(weeks)
            passed(week + " distinct job, original form, ordered addresses and private links, confirmed mock mail")

        def reply(key, week, department, document):
            lab.add(key, datetime.now(timezone.utc), "Re: " + receipts[week],
                    examples[document], author=DEPARTMENTS[department])

        def check(week, documents_expected):
            with page.expect_response(
                lambda response: response.request.method == "POST" and
                response.url.endswith("/collections/" + weeks[week] + "/check"), timeout=90000
            ) as sync:
                btn(board, "메일 확인").click()
            assert sync.value.ok
            scope = str(len(documents_expected)) + "/2"
            expect(total).to_have_text(scope)
            expect(btn(board, "후보 확인")).to_have_count(0)
            with site.db() as db:
                records = db.execute("""SELECT s.hash FROM hwpx_targets t
                    JOIN hwpx_submissions h ON h.id=t.applied JOIN sources s ON s.id=h.source
                    WHERE t.collection=? ORDER BY t.ordinal""", (weeks[week],)).fetchall()
                assert [r["hash"] for r in records] == [sha256(examples[key]).hexdigest() for key in documents_expected]
            _ready_results(board, scope)
            shot(week + "-results-" + str(len(documents_expected)))
            passed(week + " " + scope + " correct reply hashes, ready one-page report and collection")
            btn(board, "취합 목록").click()
            calendar(panel)

        btn(panel, "주간업무보고").click()
        btn(panel, "담당자·부서에 제출 요청").click()
        with page.expect_file_chooser() as uploader:
            btn(panel, "기기에서 선택").click()
        uploader.value.set_files(form)
        roster = "기관명\t담당자\t이메일\n" + "\n".join(f"{d}\t담당\t{e}" for d, e in DEPARTMENTS)
        page.evaluate("value => navigator.clipboard.writeText(value)", roster)
        panel.get_by_label("제출할 담당자·부서", exact=True).focus()
        page.keyboard.press("Control+v")
        confirm = page.get_by_role("dialog", name="대상 기관 확인", exact=True)
        btn(confirm, "명단 가져오기").click()
        expect(panel.get_by_label("취합명", exact=True)).to_have_value(TITLE)
        expect(panel.get_by_label("제출 기한", exact=True)).to_have_value("2027-03-11")
        expect(panel.get_by_label("제출 시각", exact=True)).to_have_value("16:00")
        shot("01-start")
        btn(panel, "주간보고 시작").click()
        send(FIRST, "2027-03-11")
        reply(9001, FIRST, 0, "first")
        check(FIRST, ["first"])

        btn(series, "다음 회차 조정").click()
        panel.get_by_label("이번만 제출일", exact=True).fill("2027-03-17")
        panel.get_by_label("이번만 제출 시각", exact=True).fill("15:30")
        btn(panel, "이번만 적용").click()
        expect(series).to_contain_text("2027-03-17 15:30")
        shot("02-override")
        advance(SECOND)
        visit(SECOND)
        send(SECOND, "2027-03-17", "15:30")
        reply(9002, FIRST, 1, "late")
        reply(9003, SECOND, 0, "second")
        check(SECOND, ["second"])
        visit(FIRST)
        check(FIRST, ["first", "late"])
        passed("late first-week reply went only to first week")

        advance(THIRD)
        visit(THIRD)
        send(THIRD, "2027-03-25")
        reply(9004, THIRD, 0, "third")
        check(THIRD, ["third"])
        shot("03-history")

        # The same department's older link must still show its own edition
        # and deadline after the new round has been issued.
        for week, due, action in ((FIRST, "2027-03-11", "수정 제출"), (THIRD, "2027-03-25", "제출하기")):
            guest = _page(browser)
            try:
                guest.goto(service_links[week], wait_until="domcontentloaded")
                guest.get_by_label("이름", exact=True).fill("시범 담당자")
                btn(guest, "참여하기").click()
                _rendered(_editor(guest), TITLE)
                expect(guest.locator(".submission-target")).to_contain_text(due + " 16:00")
                expect(btn(guest, action)).to_be_enabled()
                expect(btn(guest, "자료 취합")).to_have_count(0)
                guest.screenshot(path=out / (week + "-editor.png"))
            finally:
                guest.context.close()
        page.bring_to_front()
        passed("old and new department links still open separate Onedit submissions")

        btn(series, "다음 회차 조정").click()
        page.once("dialog", lambda d: d.accept())
        btn(panel, "한 주 건너뛰기").click()
        expect(series).to_contain_text("2027-04-08")
        advance("2027-03-29")
        assert jobs() == list(weeks.values())
        passed("skipped week was not backfilled")
        page.once("dialog", lambda d: d.accept())
        btn(series, "반복 중지").click()
        expect(btn(series, "반복 재개")).to_be_visible()
        advance("2027-04-05")
        assert jobs() == list(weeks.values())
        shot("04-paused")
        advance("2027-05-03")
        assert jobs() == list(weeks.values())
        btn(series, "반복 재개").click()
        expect(series).to_contain_text("2027-05-13")
        expect(series).to_contain_text("부처님오신날")
        shot("05-holiday")
        btn(series, "2027-05-12(수)로 조정 검토").click()
        expect(panel.get_by_label("이번만 제출일", exact=True)).to_have_value("2027-05-12")
        expect(series).to_contain_text("다음 제출 2027-05-13")
        btn(panel, "이번만 적용").click()
        expect(series).to_contain_text("2027-05-12")
        page.set_viewport_size({"width": 390, "height": 844})
        calendar(panel)
        assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
        shot("06-mobile")
        expect(btn(panel, FIRST + " 회차 열기")).to_be_visible()
        passed("pause, resume, holiday override and mobile history")

        page.set_viewport_size({"width": 1366, "height": 960})
        btn(panel, "닫기").click()
        btn(page, "업무도구").click()
        market = page.locator("dialog.tool-market")
        btn(market, "에이전트").click()
        btn(market, "내 도구").click()
        btn(market.locator(".tm-grid"), "주간업무보고").click()
        expect(btn(market, "주간업무보고 열기")).to_be_enabled()
        shot("07-market")
        btn(market, "내 도구에서 제거").click()
        expect(btn(market, "주간업무보고 열기")).to_have_count(0)
        btn(market, "내 도구에 등록").click()
        btn(market, "주간업무보고 열기").click()
        expect(market).to_have_count(0)
        calendar(panel)
        expect(series).to_contain_text("2027-05-12")
        assert jobs() == list(weeks.values()) and len(lab.sent) == 6
        assert len(links) == len(documents) == 6
        passed("market removal, re-registration and direct open kept schedule and history")
        # A request already under way can become the first round in place.
        btn(panel, "자료 취합 목록").click()
        btn(panel, "새 한글 서식으로 요청하기").click()
        with page.expect_file_chooser() as uploader:
            btn(panel, "기기에서 선택").click()
        uploader.value.set_files(form)
        panel.get_by_label("취합명", exact=True).fill("기획과 주간보고")
        panel.get_by_label("제출 기한", exact=True).fill("2027-05-06")
        panel.get_by_label("대상 기관", exact=True).fill("기획과")
        btn(panel, "취합 시작").click()
        expect(total).to_have_text("0/1")
        existing = jobs()[-1]
        assert len(jobs()) == 4

        def original_document():
            with site.db() as db:
                return db.execute("SELECT doc FROM hwpx_targets WHERE collection=?", (existing,)).fetchone()[0]

        old_doc = original_document()
        assert old_doc
        btn(board, "취합 목록").click()
        btn(panel, "주간업무보고").click()
        btn(panel, "이미 시작한 취합을 첫 회차로 연결").click()
        panel.get_by_label("기존 취합", exact=True).select_option(existing)
        panel.get_by_label("제출 시각", exact=True).fill("14:30")
        btn(panel, "정기 보고로 연결").click()
        connected = series.filter(has_text="기획과 주간보고")
        calendar(panel, "기획과 주간보고")
        expect(connected).to_contain_text("2027-05-13 14:30")
        shot("08-connected")
        btn(connected, "2027-05-03 회차 열기").click()
        expect(board.locator(".collection-overview")).to_contain_text("2027-05-06 14:30")
        assert jobs() == [*weeks.values(), existing] and len(lab.sent) == 6 and original_document() == old_doc
        passed("linked an active collection without replacing its document, creating a copy or resending")
        (out / "weekly.json").write_text(json.dumps({
            "chrome": browser.version, "departments": len(DEPARTMENTS), "rounds": list(weeks),
            "uniqueLinks": len(links), "uniqueDocuments": len(documents), "formSHA256": checksum,
            "approvedMessages": len(lab.sent), "mail": "loopback HTTPS WORKS", "checks": checks,
        }, ensure_ascii=False, indent=2) + "\n")
        page.context.close()
