"""Local TLS IMAP + Chrome check for galpi_teams_browser.py --open --collection-mail.

GALPI_COLLECTION_FIXTURES points at --collection output containing the original
collection.json and its submitted-v2/v3.hwpx downloads. Never use a live mailbox.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from email.utils import format_datetime, formataddr
import hashlib
import json
import re
import time
from threading import Event

from playwright.sync_api import expect

from galpi_collection_browser import _cell, _document, _expand_links, _rendered
from galpi_panel_browser import btn
from galpi_test_imap import IMAPLab


TITLE = "2027년 1월 교육 실적 취합"
OLD = "2026년 12월 교육 실적 취합"
SECOND = "2027년 1분기 우수사례 취합"
MANAGER = ("김하늘", "manager@example.org")
ROSTER = (("가람시", "garam@example.org"), ("누리군", "nuri@example.org"), ("다온구", "daon@example.org"))
A, B, C = (name for name, _ in ROSTER)


def _message(key, when, topic, attachment, *, author=None, parent=None, recipients=ROSTER):
    # Only the local fixture inbox is populated. No outgoing transport.
    mail = EmailMessage(policy=policy.SMTP)
    mail["Subject"] = topic
    mail["Date"] = format_datetime(when)
    mail["Message-ID"] = f"<{key}@example.org>"
    mail["From"] = formataddr(author or MANAGER)
    mail["To"] = formataddr(MANAGER) if author else ", ".join(map(formataddr, recipients))
    if parent:
        mail["In-Reply-To"] = mail["References"] = f"<{parent}@example.org>"
    mail.set_content("자료를 제출합니다." if author else "첨부 서식을 작성해 주세요.\n제출 기한 2027-01-08")
    mail.add_attachment(
        attachment, maintype="application", subtype="hwpx",
        filename=(author[0] + "_교육실적.hwpx") if author else "교육실적.hwpx",
    )
    return mail


def _page(browser):
    ctx = browser.new_context(
        ignore_https_errors=True,
        viewport={"width": 1360, "height": 980},
        accept_downloads=True,
    )
    page = ctx.new_page()
    page.set_default_timeout(30000)
    return page


def _start_from_mail(page, dialog, expected):
    """The create button must trigger the initial check without another user action."""
    expect(dialog.get_by_role("radio", name="자동 집계", exact=True)).to_be_checked()
    with page.expect_response(
        lambda r: r.request.method == "POST" and "/collections/" in r.url and r.url.endswith("/check"), timeout=120000
    ) as result:
        btn(dialog, "취합 시작").click()
    assert result.value.ok, result.value.status
    board = dialog.locator(".collection-board")
    expect(board.locator(".collection-total")).to_have_text(expected)
    expect(board.locator(".collection-mail [role=alert]")).to_have_count(0)
    expect(btn(board, "메일 확인")).to_be_enabled()


def _expand_book(aggregate):
    book = aggregate.locator(".collection-book")
    summary = aggregate.locator(".collection-book > summary")
    expect(summary).to_be_visible()
    if book.get_attribute("open") is None:
        summary.click()
    expect(btn(aggregate, "전체취합본 열기")).to_be_enabled()
    expect(btn(aggregate, "전체취합본 다운로드")).to_be_enabled()


def _ready_results(board, scope):
    # Wait for the background publishers before tearing down the test server.
    for selector in (".collection-report", ".collection-aggregate"):
        panel = board.locator(selector)
        expect(panel).to_have_attribute("data-status", re.compile("ready|failed"), timeout=120000)
        assert panel.get_attribute("data-status") == "ready", panel.inner_text()[:240]
        expect(panel).to_contain_text(scope + "곳 반영")
    expect(btn(board, "한 쪽 보고서 열기")).to_be_enabled()
    _expand_book(board.locator(".collection-aggregate"))


def _worker(worker, loop, interval=None):
    """Adjust test timing and cycle the real worker on its own ASGI loop."""
    async def switch():
        await worker.stop()
        if interval is not None:
            worker.interval = interval
            worker.start()

    asyncio.run_coroutine_threadsafe(switch(), loop).result(timeout=20)


def verify_collection_mail(browser, host, code, site, out, fixture, inputs):
    worker = site.work.state.collection_mail
    assert worker.task and not worker.task.done()
    loop = worker.task.get_loop()
    expected = json.loads((inputs / "collection.json").read_bytes())["sha256"]
    data = {count: (inputs / f"submitted-v{number}.hwpx").read_bytes()
            for number, count in ((2, 20), (3, 25))}
    for number, count in ((2, 20), (3, 25)):
        assert hashlib.sha256(data[count]).hexdigest() == expected[f"submitted_v{number}"]
    original, _, table = _document(fixture)
    assert original == expected["template"]
    page = _page(browser)
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=host)
    page.goto(host + "/")
    page.get_by_role("link", name="회원가입", exact=True).click()
    page.locator("#account-email").fill(MANAGER[1])
    page.locator("#account-name").fill(MANAGER[0])
    page.locator("#signup-code").fill(code)
    btn(page, "가입하고 비밀번호 받기").click()
    btn(page, "보관했어요. 시작하기").click()
    expect(page.locator("#chat-sidebar .identity")).to_contain_text(MANAGER[0])
    with site.db() as db:
        user = db.execute("SELECT workspace FROM galpi_accounts WHERE email=?", (MANAGER[1],)).fetchone()[0]

    checks, downloads = [], {}
    dialog = page.get_by_role("dialog", name="자료 취합", exact=True)
    board = page.locator(".collection-board")
    mail = board.locator(".collection-mail")
    tally = board.locator(".collection-total")
    detail = page.locator(".collection-detail")
    history = detail.locator(".collection-submission")

    def passed(label):
        print("PASS", label, flush=True)
        checks.append(label)

    def row(name):
        return board.locator(".collection-row").filter(has_text=name)

    def shot(name, active=page):
        active.screenshot(path=out / (name + ".png"))

    def reopen(name=TITLE):
        page.bring_to_front()
        page.goto(host + "/", wait_until="domcontentloaded")
        btn(page, "자료 취합").click()
        dialog.locator(".collection-job").filter(has_text=name).click()
        expect(board).to_be_visible()

    def select_sent(topic):
        picker = page.locator(".collection-mail-picker")
        sent = picker.locator(".collection-sent")
        target = sent.filter(has_text=topic)
        expect(target).to_be_visible()
        if topic == TITLE:
            expect(sent.filter(has_text=OLD)).to_be_visible()
            shot("01-sent")
        target.click()

    def scan(*, failure=False):
        page.bring_to_front()
        with page.expect_response(lambda r: r.request.method == "POST" and
                                  "/collections/" in r.url and r.url.endswith("/check")) as response:
            btn(mail, "메일 확인").click()
        if not failure:
            assert response.value.ok, response.value.status
        expect(btn(mail, "메일 확인")).to_be_enabled()

    def links():
        _expand_links(board)
        btn(board, "전체 링크 복사").click()
        expect(board.locator(".collection-notice")).to_contain_text("링크")
        result = dict(line.split("\t", 1) for line in page.evaluate("navigator.clipboard.readText()").splitlines())
        assert all(url.startswith(host + "/#join=") for url in result.values())
        return result

    def records(job=TITLE):
        with site.db() as db:
            rows = db.execute(
                """SELECT t.name, s.hash,
                     (SELECT count(*) FROM hwpx_submissions h WHERE h.target=t.id) AS n
                   FROM hwpx_targets t JOIN hwpx_collections c ON c.id=t.collection
                   LEFT JOIN hwpx_submissions a ON a.id=t.applied
                   LEFT JOIN sources s ON s.id=a.source
                   WHERE c.manager=? AND c.title=?""", (user, job),
            ).fetchall()
        return {r["name"]: (r["hash"], r["n"]) for r in rows}

    def read(trigger, label, count, digest):
        trigger.click()
        reader = page.locator(".collection-reader")
        expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
        _rendered(reader.frame_locator("iframe"), f"교육 {count}명")
        shot(label)
        with page.expect_download() as result:
            btn(reader, "HWPX 다운로드").click()
        received, text, shape = _document(result.value.path())
        assert received == digest and shape == table and text.count(f"교육 {count}명") == 1
        path = out / (label + ".hwpx")
        result.value.save_as(path)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == received
        downloads[path.name] = received
        btn(reader, "제출본 닫기").click()

    def continue_draft(name, url, count, *, active=False):
        page.bring_to_front()
        btn(row(name), "상세").click()
        applied = detail.locator(".collection-submission[data-current=true]")
        btn(applied, "작성본으로 보완").click()
        modal = page.locator(".collection-mail-draft")
        expect(modal).to_be_visible()
        if active:
            expect(modal).to_contain_text("공동편집이 열려 있습니다")
            shot("15b-handoff")
        elif name == A:
            shot("05-resume")
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/draft")) as response:
            btn(modal, "작성본에 적용").click()
        assert response.value.ok, response.value.status
        expect(modal).not_to_be_visible()
        if detail.is_visible():
            btn(detail, "상세 닫기").click()
        guest = _page(browser)
        guest.goto(url, wait_until="domcontentloaded")
        guest.get_by_label("이름", exact=True).fill("나래")
        btn(guest, "참여하기").click()
        status = guest.locator(".guest-editor .editor-status")
        try:
            expect(status).to_contain_text("동기화됨", timeout=60000)
        except AssertionError:
            shot("join-failed", guest)
            raise
        frame = guest.frame_locator('iframe[title="온편집 공동편집"]')
        _rendered(frame, f"교육 {count}명")
        expect(btn(guest, "수정 제출")).to_be_enabled()
        return guest, frame

    def edit(guest, frame, digit):
        _cell(guest, frame)
        for _ in range(4):
            guest.keyboard.press("ArrowRight")
        guest.keyboard.press("Shift+ArrowRight")
        guest.keyboard.insert_text(str(digit))
        _rendered(frame, f"교육 2{digit}명")
        expect(btn(guest, "수정 제출")).to_be_enabled()

    def submit(guest):
        with guest.expect_response(lambda r: r.url.endswith("/guest/submission")
                                   and "requestId" in r.request.post_data_json) as response:
            btn(guest, "수정 제출").click()
        assert response.value.ok, response.value.status
        expect(guest.locator(".submission-status")).to_contain_text("제출 완료", timeout=20000)
        expect(btn(guest, "수정 제출")).to_be_enabled()

    requested = datetime(2026, 12, 21, 0, tzinfo=timezone.utc)
    oldhash, newhash = expected["submitted_v2"], expected["submitted_v3"]
    with IMAPLab() as lab:
        lab.configure(user)
        lab.append("sent", _message("dec", requested - timedelta(days=30), OLD, fixture.read_bytes()))
        lab.append("sent", _message("jan", requested, TITLE, fixture.read_bytes()))
        lab.append("inbox", _message("jan-a", requested + timedelta(hours=6), "Re: " + TITLE,
                                     data[20], author=ROSTER[0], parent="jan"))
        lab.append("inbox", _message("jan-b", requested + timedelta(hours=7), "누리군 2027년 1월 교육 실적 제출",
                                     data[20], author=ROSTER[1]))
        past = lab.append("inbox", _message("dec-c", requested + timedelta(hours=8), "Re: " + OLD,
                                            data[25], author=ROSTER[2], parent="dec"))
        btn(page, "자료 취합").click()
        btn(dialog, "보낸 메일에서 회신 모으기").click()
        select_sent(TITLE)
        expect(dialog.get_by_label("취합명", exact=True)).to_have_value(TITLE)
        expect(dialog.get_by_label("제출 기한", exact=True)).to_have_value("2027-01-08")
        dialog.locator(".collection-roster summary").click()
        for name, address in ROSTER:
            expect(dialog.get_by_label(address + " 기관명", exact=True)).to_have_value(name)
        expect(dialog.locator(".collection-source")).to_contain_text("교육실적.hwpx")
        shot("02-from-mail")
        _start_from_mail(page, dialog, "2/3")
        urls = links()
        assert set(urls) == {A, B, C}
        expect(row(C)).to_contain_text("미제출")
        assert ("inbox", past, True) in lab.fetches and ("inbox", past, False) not in lab.fetches
        initial = records()
        assert initial == {A: (oldhash, 1), B: (oldhash, 1), C: (None, 0)}
        shot("03-backfill")
        scan()
        assert records() == initial
        read(btn(row(A), "제출본 열기"), "04-email-original", 20, oldhash)
        passed("Sent request populated creation fields; direct and retitled replies automatically backfilled once, previous round excluded")

        # Preserve and inspect the exact original mail attachment. Submit that
        # same checkpoint through the link before changing the real table cell.
        first, frame = continue_draft(A, urls[A], 20)
        submit(first)
        page.bring_to_front()
        expect(row(A)).to_contain_text("공동편집", timeout=15000)
        expect(row(A)).to_contain_text("메일")
        expect(tally).to_have_text("2/3")
        assert records() == initial
        btn(row(A), "상세").click()
        expect(history).to_have_count(1)
        shot("06-two-channels")
        btn(detail, "상세 닫기").click()
        passed("Mail attachment continued on the same guest link; identical coauthor submission added provenance only")

        edit(first, frame, 5)
        submit(first)
        shot("07-coauthor-25", first)
        first.context.close()
        page.bring_to_front()
        btn(row(A), "상세").click()
        expect(history).to_have_count(2, timeout=15000)
        btn(detail, "상세 닫기").click()
        revised, n = records()[A]
        assert revised and revised != oldhash and n == 2
        delayed = lab.append("inbox", _message("late-a", requested + timedelta(hours=9), "Re: " + TITLE,
                                               data[20], author=ROSTER[0], parent="jan"))
        scan()
        assert ("inbox", delayed, False) in lab.fetches
        assert records()[A] == (revised, 2)
        expect(tally).to_have_text("2/3")
        read(btn(row(A), "제출본 열기"), "08-late-mail-kept-25", 25, revised)
        passed("After editing 20 to 25 in Onedit, an older 20-person message delivered late kept the new version")

        second, working = continue_draft(B, urls[B], 20)
        edit(second, working, 3)
        page.bring_to_front()
        expect(row(B)).to_contain_text("수정 중", timeout=15000)
        conflict = "Re: " + TITLE + " 정정"
        lab.append("inbox", _message("correction-b", requested + timedelta(days=1), conflict,
                                     data[25], author=ROSTER[1], parent="jan"))
        scan()
        assert records()[B] == (oldhash, 1)
        btn(mail, "후보 확인").click()
        review = page.locator(".collection-mail-review")
        candidate = review.locator(".collection-candidate").filter(has_text=conflict)
        expect(candidate).to_be_visible()
        expect(candidate.locator("option:checked")).to_have_text(B)
        for number in (20, 25):
            expect(candidate.locator(".version-diff")).to_contain_text(f"{number}명")
        shot("09-conflict")
        read(btn(candidate, "반영본 열기"), "10-prior-20", 20, oldhash)
        read(btn(candidate, "후보 열기"), "11-candidate-25", 25, newhash)
        btn(candidate, "이 판본 반영").click()
        expect(candidate).to_have_count(0)
        btn(review, "후보 닫기").click()
        assert records()[B] == (newhash, 2)
        expect(tally).to_have_text("2/3")
        btn(row(B), "상세").click()
        expect(history).to_have_count(2)
        shot("12-selected")
        read(btn(history.filter(has_text="이전 제출본"), "열기"), "13-preserved-20", 20, oldhash)
        btn(detail, "상세 닫기").click()
        read(btn(row(B), "제출본 열기"), "14-selected-25", 25, newhash)
        second.bring_to_front()
        _rendered(working, "교육 23명")
        shot("15-draft-23", second)
        passed("Correction during a live draft required a manager decision; both HWPX files matched and the 23-person draft survived")

        # The conflict decision itself must not discard the live 23-person
        # version. Only an explicit handoff may close that room and adopt 25.
        updated, _ = continue_draft(B, urls[B], 25, active=True)
        shot("15c-rejoined-25", updated)
        with site.db() as db:
            versions = db.execute(
                """SELECT s.hash FROM team_versions v JOIN sources s ON s.id=v.source
                   JOIN hwpx_targets t ON t.doc=v.doc JOIN hwpx_collections c ON c.id=t.collection
                   WHERE c.manager=? AND c.title=? AND t.name=? ORDER BY v.number DESC""",
                (user, TITLE, B),
            ).fetchall()
        assert versions[0][0] == newhash and versions[2][0] == oldhash
        backup, text, shape = _document(site.work.state.store.file_dir / versions[1][0])
        assert backup == versions[1][0] and "교육 23명" in text and shape == table
        assert records()[B] == (newhash, 2)
        second.context.close()
        updated.context.close()
        page.bring_to_front()
        assert links() == urls
        expect(row(B)).not_to_contain_text("수정 중")
        passed("Explicit handoff saved the live 23-person draft as a separate HWPX version before reopening 25 on the original link")

        # The snapshot is complete before a new UID arrives. Fail the next
        # full-message FETCH for that UID, then cycle both ends of the connection.
        _worker(worker, loop)
        late = []
        reply = _message("jan-c", requested + timedelta(days=2), "Re: " + TITLE,
                         data[20], author=ROSTER[2], parent="jan")
        lab.after_search("inbox", lambda: late.append(lab.append("inbox", reply)))
        before = records()
        scan()
        assert len(late) == 1 and records() == before
        lab.drop_next("inbox", late[0])
        scan(failure=True)
        expect(mail.get_by_role("alert")).to_contain_text("미확인 1건")
        expect(mail).to_contain_text("마지막 확인")
        mail.get_by_text("미확인 회신 보기").click()
        expect(mail.locator("details li")).to_have_text("Re: " + TITLE)
        assert records() == before
        shot("16-pending")
        page.goto("about:blank")
        lab.restart()
        _worker(worker, loop, 1)

        def recovered(digest, count):
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if records()[C] == (digest, count):
                    return
                time.sleep(0.2)
            raise AssertionError("Automatic collection did not recover the new message")

        recovered(oldhash, 1)
        _worker(worker, loop)
        assert lab.fetches.count(("inbox", late[0], False)) == 2
        reopen()
        expect(tally).to_have_text("3/3")
        expect(mail.get_by_role("alert")).to_have_count(0)
        assert links() == urls
        shot("17-recovered")
        passed("Arrival during search survived a dropped attachment FETCH and worker/IMAP restart while the dashboard was closed")

        # The next automatic UID SEARCH holds its reply while the user clicks
        # check. Both callers share the real scan of a newer, explicit correction.
        started, release = Event(), Event()

        def hold_search():
            started.set()
            release.wait(8)

        uid = lab.append("inbox", _message("correction-c", requested + timedelta(days=3),
                                           "Re: " + TITLE + " 정정", data[25], author=ROSTER[2], parent="jan"))
        lab.after_search("inbox", hold_search)
        _worker(worker, loop, 1)
        assert started.wait(8)
        try:
            with page.expect_response(lambda r: r.url.endswith("/check")) as response:
                with page.expect_request(lambda r: r.url.endswith("/check")):
                    btn(mail, "메일 확인").click(timeout=3000)
                expect(btn(mail, "메일 확인")).to_be_disabled()
                release.set()
            assert response.value.ok
        finally:
            release.set()
        _worker(worker, loop)
        recovered(newhash, 2)
        completed = records()
        scan()
        assert lab.fetches.count(("inbox", uid, False)) == 1
        assert completed == records() and all(n == 2 for _, n in completed.values())
        passed("Overlapping automatic/manual checks applied a single clear correction with one message download")

        # Connect an already-created, independent job without rotating any link.
        lab.append("sent", _message("another", requested, SECOND, fixture.read_bytes(), recipients=ROSTER[:1]))
        lab.append("inbox", _message("another-a", requested + timedelta(hours=8), "Re: " + SECOND,
                                     data[20], author=ROSTER[0], parent="another"))
        btn(board, "취합 목록").click()
        btn(dialog, "새 한글 서식으로 요청하기").click()
        with page.expect_file_chooser() as upload:
            btn(dialog, "기기에서 선택").click()
        upload.value.set_files(fixture)
        dialog.get_by_label("취합명", exact=True).fill(SECOND)
        dialog.get_by_label("대상 기관", exact=True).fill(A)
        dialog.get_by_label("제출 기한", exact=True).fill("2027-01-08")
        btn(dialog, "취합 시작").click()
        expect(tally).to_have_text("0/1")
        existing = links()
        assert existing[A] != urls[A]
        btn(mail, "요청 메일 연결").click()
        select_sent(SECOND)
        mapping = page.locator(".collection-mail-connect")
        expect(mapping.get_by_label(ROSTER[0][1] + " 기관명")).to_have_value(A)
        shot("18-existing")
        btn(mapping, "메일 연결").click()
        scan()
        expect(tally).to_have_text("1/1")
        assert records(SECOND) == {A: (oldhash, 1)}
        assert existing == links()
        _ready_results(board, "1/1")
        reopen()
        scan()
        _ready_results(board, "3/3")
        assert records() == completed and urls == links()
        assert records(SECOND) == {A: (oldhash, 1)}
        passed("Existing collection linked independently to another request to the same recipient; both original links retained")
        passed("Both automatically tallied reports and compilations were ready in their own collections")
        assert not any(model.inputs for model in site.recorders)
        assert set(lab.commands) == {"CAPABILITY", "LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT"}
        result = {
            "browser": browser.version,
            "onedit": json.loads((out / "dist/onedit.json").read_bytes())["version"],
            "checks": checks,
            "model_requests": 0,
            "imap": {"transport": "local TLS", "commands": sorted(set(lab.commands)),
                     "full_fetches": sum(not headers for _, _, headers in lab.fetches)},
            "template_sha256": original,
            "saved_draft_sha256": backup,
            "downloads_sha256": downloads,
        }
        (out / "collection-mail.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
