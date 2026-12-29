"""Two weeks of native synthetic HWPX, a loopback WORKS server, and the real comparison UI."""

from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
import time
from unittest.mock import patch

from playwright.sync_api import expect

from galpi import collection, collection_weekly, works_auth
from galpi_collection_browser import _document, _rendered
from galpi_collection_mail_browser import MANAGER, _ready_results, _worker
from galpi_collection_review_browser import _native
from galpi_weekly_ui import calendar
from galpi_panel_browser import btn
from galpi_test_works import WorksLab
from galpi_collection_weekly_browser import DEPARTMENTS, TITLE
from galpi_works_browser import _member

FIRST, SECOND = "2027-03-01", "2027-03-08"

# Generate from manuscripts with both cell values and a paragraph outside the table.
_SEED = """
import {readFileSync,writeFileSync} from "node:fs";
import {initSync,HwpDocument} from "./engine.mjs";
initSync({module: readFileSync("engine.wasm")});
const {title,items}=JSON.parse(readFileSync(0,"utf8"));
for(const [key,department,actual,plan,note] of items){
    const doc=HwpDocument.createEmpty();
    doc.createBlankDocument();
    doc.insertText(0,0,0,title);
    doc.splitParagraph(0,0,doc.getParagraphLength(0,0));
    doc.splitParagraph(0,1,0);
    if(note) doc.insertText(0,2,0,note);
    doc.createTable(0,1,0,3,2);
    for(const [i,v] of ["기관명",department,"금주 실적",actual,"차주 계획",plan].entries())
        if(v) doc.insertTextInCell(0,1,0,i,0,0,v);
    if(doc.pageCount()!==1) throw Error("fixture_pages");
    writeFileSync(key+".hwpx",doc.exportHwpx());
    doc.free();
}
"""


def _examples(assets):
    tech, service = [d[0] for d in DEPARTMENTS]
    rows = [
        ("form", "", "", "", ""),
        ("plan_it", tech, "민원창구 회선 공사", "3월 12일까지 민원창구 12곳 개통 전 점검", ""),
        ("plan_service", service, "운영 인력 협의", "민원창구 개통 일정 공지", ""),
        ("it", tech, "민원창구 10곳 점검 완료", "잔여 2곳 3월 17일 점검 예정",
         "가람·누리 2곳은 회선 개통 후 점검 가능. 점검 완료 전에는 개통 불가."),
        ("service", service, "개통 계획 공지", "3월 15일 민원창구 12곳 일괄 개통 예정", ""),
        ("corrected", service, "개통 계획 변경 공지", "3월 15일 점검 완료 10곳만 우선 개통 예정",
         "가람·누리 2곳은 점검 완료 후 별도로 개통일 결정."),
    ]
    return _native(assets, _SEED, json.dumps(dict(title=TITLE, items=rows)).encode(), [r[0] for r in rows])


def verify_weekly_compare(browser, host, code, site, out):
    lab = site.works_lab
    config = works_auth.settings()
    assert isinstance(lab, WorksLab) and lab.base.startswith("https://127.0.0.1:")
    assert config.environment == "lab" and config.mail_url == lab.base + "/v1.0/users/me/mail"
    assert config.authorize_url.startswith(lab.base + "/") and config.token_url.startswith(lab.base + "/")
    expect.set_options(timeout=30000)
    day = date.fromisoformat(FIRST)

    def today():
        return day

    with patch.object(collection_weekly, "today", today), patch.object(collection, "today", today):
        examples = _examples(site.work.state.onedit.assets)
        sha = {key: sha256(raw).hexdigest() for key, raw in examples.items()}
        model = site.recorders[0]
        model.allow(examples)
        worker = site.work.state.collection_mail
        _worker(worker, worker.task.get_loop())
        page = _member(browser, host, code, *MANAGER, login_form=out / "00-login.png")
        page.set_viewport_size({"width": 1366, "height": 1080})
        panel = page.get_by_role("dialog", name="자료 취합", exact=True)
        board = page.locator(".collection-board")
        tally = board.locator(".collection-total")
        compare = page.locator("dialog.weekly-comparison")
        body = compare.locator(".panel-body").first
        tech, service = [compare.locator(".weekly-dept").filter(
            has=page.get_by_text(d[0], exact=True)) for d in DEPARTMENTS]
        conflicts = compare.locator(".weekly-conflict")
        preview = page.get_by_role("dialog", name="네이버웍스 요청 메일 발송", exact=True)
        subjects, jobs, checks, results = {}, {}, [], {}
        timings, previews = {}, {}

        def passed(message):
            print("PASS", message, flush=True)
            checks.append(message)

        def shot(name):
            page.screenshot(path=out / (name + ".png"))

        def dispatch(week, started):
            expect(tally).to_have_text("0/2", timeout=90000)
            with site.db() as db:
                jobs[week] = db.execute("SELECT job FROM weekly_rounds WHERE week=?", (week,)).fetchone()[0]
            before = len(lab.sent)
            btn(board, "요청 메일 발송").click()
            expect(preview).to_contain_text("2곳 · 2통")
            previews[week] = round(time.monotonic() - started, 2)
            if not before:
                with page.expect_popup() as popup:
                    btn(preview, "네이버웍스 발송 권한 연결").click()
                if not popup.value.is_closed():
                    popup.value.wait_for_event("close")
            expect(btn(preview, "2통 발송")).to_be_enabled()
            assert len(lab.sent) == before
            btn(preview, "2통 발송").click()
            expect(preview).to_contain_text("네이버웍스 접수 2건", timeout=90000)
            btn(preview, "확인").click()
            sent = lab.sent[before:]
            assert [item["to"] for item in sent] == [d[1] for d in DEPARTMENTS]
            assert sent[0]["subject"] == sent[1]["subject"] and sent[0]["subject"] not in subjects.values()
            subjects[week] = sent[0]["subject"]

        def receive(week, additions, expected):
            for key, index, doc in additions:
                prefix = "Re: 정정본 " if doc == "corrected" else "Re: "
                lab.add(key, datetime.now(timezone.utc), prefix + subjects[week],
                        examples[doc], author=DEPARTMENTS[index])
            with page.expect_response(lambda r: r.request.method == "POST" and
                                      r.url.endswith("/collections/" + jobs[week] + "/check"), timeout=90000) as sync:
                btn(board, "메일 확인").click()
            assert sync.value.ok
            expect(tally).to_have_text(str(len(expected)) + "/2")
            expect(btn(board, "후보 확인")).to_have_count(0)
            with site.db() as db:
                rows = db.execute("""SELECT s.hash FROM hwpx_targets t
                    JOIN hwpx_submissions h ON h.id=t.applied JOIN sources s ON s.id=h.source
                    WHERE t.collection=? ORDER BY t.ordinal""", (jobs[week],)).fetchall()
                assert [row[0] for row in rows] == [sha[key] for key in expected]
            passed(week + " applied originals match " + ", ".join(expected))

        def open_compare():
            btn(board, "지난주 계획과 대조").click()
            expect(compare).to_be_visible()
            expect(body).to_contain_text(FIRST)
            expect(body).to_contain_text(SECOND)

        def ready(label):
            expect(body).to_have_attribute("data-status", re.compile("ready|failed"), timeout=180000)
            shot(label)
            assert body.get_attribute("data-status") == "ready", "comparison failed"
            expect(tech.locator(".weekly-progress").first).to_be_visible()
            results[label] = dict(progress=compare.locator(".weekly-progress").all_inner_texts(),
                                  schedules=conflicts.all_inner_texts())
            (out / "findings.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")

        def original(dept, side, key, marker):
            started = time.monotonic()
            btn(dept, side + " 원문 열기").click()
            reader = page.locator("dialog.collection-reader")
            expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
            frame = reader.frame_locator('iframe[title="온편집 제출본"]')
            _rendered(frame, marker)
            timings[key] = round(time.monotonic() - started, 2)
            shot("source-" + key)
            with page.expect_download() as download:
                btn(reader, "HWPX 다운로드").click()
            target = out / (key + ".hwpx")
            download.value.save_as(target)
            fingerprint, text, _ = _document(target)
            assert fingerprint == sha[key] and marker in text
            btn(reader, "제출본 닫기").click()
            expect(reader).to_have_count(0)
            expect(compare).to_be_visible()
            passed("Onedit opened " + key + " and downloaded its exact synthetic HWPX")

        started = time.monotonic()
        btn(panel, "주간업무보고").click()
        btn(panel, "담당자·부서에 제출 요청").click()
        with page.expect_file_chooser() as uploader:
            btn(panel, "기기에서 선택").click()
        uploader.value.set_files(dict(name=TITLE + ".hwpx", mimeType="application/hwp+zip", buffer=examples["form"]))
        roster = "기관명\t담당자\t이메일\n" + "\n".join(f"{d}\t담당\t{e}" for d, e in DEPARTMENTS)
        page.evaluate("value => navigator.clipboard.writeText(value)", roster)
        panel.get_by_label("제출할 담당자·부서", exact=True).focus()
        page.keyboard.press("Control+v")
        btn(page.get_by_role("dialog", name="대상 기관 확인", exact=True), "명단 가져오기").click()
        panel.get_by_label("제출 기한", exact=True).fill("2027-03-05")
        btn(panel, "주간보고 시작").click()
        dispatch(FIRST, started)
        receive(FIRST, [(9101, 0, "plan_it"), (9102, 1, "plan_service")], ["plan_it", "plan_service"])
        _ready_results(board, "2/2")
        report = board.locator(".collection-report")
        btn(report, "보고서 검토").click()
        review = page.get_by_role("dialog", name="보고서 검토", exact=True)
        btn(review, "현재 판본 확정").click()
        expect(review).not_to_be_visible()
        expect(report.locator("strong")).to_contain_text("확정")
        pinned = report.get_attribute("data-source")
        assert pinned
        shot("01-confirmed")
        btn(panel, "닫기").click()
        page.goto("about:blank")
        day = date.fromisoformat(SECOND)
        stop = time.monotonic() + 45
        while time.monotonic() < stop:
            with site.db() as db:
                if db.execute("SELECT 1 FROM weekly_rounds WHERE week=? AND ready=1", (SECOND,)).fetchone():
                    break
            time.sleep(0.2)
        else:
            raise AssertionError("next week was not prepared")
        day = date(2027, 3, 12)
        page.goto(host + "/")
        btn(page, "자료 취합").click()
        started = time.monotonic()
        btn(panel, "주간업무보고").click()
        calendar(panel)
        btn(panel, SECOND + " 회차 열기").click()
        dispatch(SECOND, started)
        receive(SECOND, [(9201, 0, "it")], ["it"])
        open_compare()
        expect(service).to_contain_text("자료 대기")
        expect(tech).to_contain_text("12곳")
        expect(tech).to_contain_text("10곳")
        shot("02-waiting")
        btn(compare, "대조 닫기").click()
        passed("confirmed plan alongside one reply and a missing department")
        receive(SECOND, [(9202, 1, "service")], ["it", "service"])
        open_compare()
        expect(body).to_have_attribute("data-status", "off")
        expect(btn(compare, "AI로 대조하기")).to_be_disabled()
        shot("03-consent")
        compare.get_by_role("checkbox", name="전문 전송 동의", exact=True).check()
        assert not model.calls
        passed("opening comparison and checking consent made no model request")
        btn(compare, "AI로 대조하기").click()
        ready("04-conflict")
        assert model.calls
        initial_calls = len(model.calls)
        expect(tech).to_contain_text("12곳")
        expect(tech).to_contain_text("10곳")
        expect(tech).to_contain_text("2곳")
        expect(conflicts.first).to_contain_text("15일")
        expect(conflicts.first).to_contain_text("17일")
        btn(conflicts.first, "확인 문구 복사").click()
        question = page.evaluate("navigator.clipboard.readText()")
        assert question.strip() and question in conflicts.first.inner_text()
        passed("plan and performance mismatch, cross-team schedule conflict and copied question")
        original(tech, "지난주", "plan_it", "12곳")
        original(tech, "이번 주", "it", "10곳")
        btn(compare, "대조 닫기").click()
        receive(SECOND, [(9203, 1, "corrected")], ["it", "corrected"])
        open_compare()
        ready("05-corrected")
        assert len(model.calls) > initial_calls
        expect(conflicts).to_have_count(0)
        expect(service).to_contain_text("10곳만 우선 개통")
        original(service, "이번 주", "corrected", "10곳만 우선 개통")
        passed("same two departments, revised scope, automatic refresh cleared the prior conflict")
        page.set_viewport_size({"width": 390, "height": 844})
        assert body.evaluate("el => el.scrollWidth <= el.clientWidth")
        shot("06-mobile")
        page.set_viewport_size({"width": 1366, "height": 1080})
        btn(compare, "대조 닫기").click()
        _ready_results(board, "2/2")
        with site.db() as db:
            assert db.execute("SELECT baseline FROM weekly_comparisons WHERE job=?",
                              (jobs[SECOND],)).fetchone()[0] == pinned
            assert db.execute("SELECT confirmed FROM collection_reports WHERE source=?", (pinned,)).fetchone()[0]
        assert len(lab.sent) == 4
        passed("mobile width, unchanged signed baseline and no message sent by comparison")
        (out / "compare.json").write_text(json.dumps(dict(
            chrome=browser.version, mail="loopback WORKS", approvedMessages=len(lab.sent),
            modelCalls=len(model.calls), checks=checks, originalSHA256=sha, secondsToOpen=timings,
            weeklyButtonToDispatchPreviewSeconds=previews,
        ), ensure_ascii=False, indent=2) + "\n")
        page.context.close()
