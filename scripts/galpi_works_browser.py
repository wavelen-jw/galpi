"""--open --collection-works: HTTPS, real Chromium and Onedit, synthetic mail only.

Set GALPI_COLLECTION_FIXTURES to the directory of unchanged --collection outputs.
The browser records no traces or URLs. Only aggregate counters, file checksums and
screenshots of the synthetic collection are saved.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from threading import Event
import time

from playwright.sync_api import expect

from galpi_collection_browser import _cell, _document, _expand_links, _rendered
from galpi_collection_mail_browser import (
    MANAGER, OLD, ROSTER, SECOND, TITLE, _page, _ready_results, _start_from_mail, _worker,
)
from galpi_panel_browser import btn
from galpi_test_works import WorksLab

AGENCIES = (*ROSTER, *((f"시험기관{i:02d}", f"office{i}@example.org") for i in range(4, 48)))
A, B, C = (name for name, _ in ROSTER)
REQUEST = 9007199254740993  # A valid int64, deliberately unsafe as a JS number.


def _member(browser, host, code, name, email, *, enter=True, login_form=None):
    page = _page(browser)
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=host)
    page.goto(host + "/")
    page.get_by_role("link", name="회원가입", exact=True).click()
    page.locator("#account-email").fill(email)
    page.locator("#account-name").fill(name)
    page.locator("#signup-code").fill(code)
    btn(page, "가입하고 비밀번호 받기").click()
    if login_form:
        password = page.locator("#issued-password").input_value()
    btn(page, "보관했어요. 시작하기").click()
    expect(page.locator("#chat-sidebar .identity")).to_contain_text(name)
    if login_form:
        # Exercise login from a clean profile. Never save the password or session in the evidence.
        page.context.close()
        page = _page(browser)
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=host)
        page.set_viewport_size({"width": 1366, "height": 768})
        page.goto(host + "/")
        page.get_by_role("link", name="로그인", exact=True).click()
        page.screenshot(path=login_form)
        page.locator("#account-email").fill(email)
        page.locator("#account-password").fill(password)
        btn(page, "로그인").click()
        expect(page.locator("#chat-sidebar .identity")).to_contain_text(name)
    if enter:
        btn(page, "자료 취합").click()
    return page


def verify_collection_works(browser, host, code, site, out, fixture, inputs):
    lab = site.works_lab
    worker = site.work.state.collection_mail
    loop = worker.task.get_loop()
    _worker(worker, loop)  # enable the poller explicitly for overlap/restart checks below
    sha = json.loads((inputs / "collection.json").read_bytes())["sha256"]
    template = fixture.read_bytes()
    old, new = ((inputs / f"submitted-v{n}.hwpx").read_bytes() for n in [2, 3])
    original, _, table = _document(fixture)
    before, after = sha["submitted_v2"], sha["submitted_v3"]
    assert original == sha["template"] and hashlib.sha256(old).hexdigest() == before
    assert hashlib.sha256(new).hexdigest() == after

    start = datetime(2026, 12, 21, tzinfo=timezone.utc)
    lab.add(101, start - timedelta(days=30), OLD, template, recipients=AGENCIES)
    lab.add(REQUEST, start, TITLE, template, recipients=AGENCIES)

    def reply(key, index, data=old, *, topic="Re: " + TITLE, thread=REQUEST, limited=False):
        return lab.add(key, start + timedelta(minutes=key), topic, data, author=AGENCIES[index],
                       thread=thread, limited=limited)

    for i in range(45):
        if i == 1:
            reply(201, 1, topic="누리군 2027년 1월 교육 실적 제출", thread=None)
        else:
            reply(200 + i, i, limited=i == 44)
    reply(299, 46, new, topic="Re: " + OLD, thread=101)

    checks, downloads = [], {}
    page = _member(browser, host, code, *MANAGER)
    with site.db() as db:
        user = db.execute("SELECT workspace FROM galpi_accounts WHERE email=?", (MANAGER[1],)).fetchone()[0]
    dialog = page.get_by_role("dialog", name="자료 취합", exact=True)
    board = page.locator(".collection-board")
    mail = board.locator(".collection-mail")
    tally = board.locator(".collection-total")
    detail = page.locator(".collection-detail")
    picker = page.locator(".collection-mail-picker")
    sent = picker.locator(".collection-sent")
    settings = dialog.locator(".collection-account > details")

    def passed(label):
        print("PASS", label, flush=True)
        checks.append(label)

    def shot(label, active=page):
        # Check the DOM and browser storage locally. Never send server-side
        # credentials to the browser or print captured values on failure.
        visible = active.evaluate("""() => JSON.stringify([document.body.innerHTML,
            localStorage,sessionStorage,document.cookie])""")
        assert not any(secret in visible for secret in (lab.secret, *lab.access, *lab.refresh, *lab.files))
        active.screenshot(path=out / (label + ".png"))

    def manage():
        # A grant requiring reauthorization exposes its controls directly.
        expect(dialog.locator(".collection-account")).to_be_visible()
        if settings.is_visible() and settings.get_attribute("open") is None:
            settings.locator("summary").click()

    def connect(*, reauth=False, server=lab):
        if reauth:
            manage()
        count = server.calls["authorization_code"]
        with page.expect_popup() as opening:
            btn(dialog, "네이버웍스 재인증" if reauth else "보낸 메일에서 회신 모으기").click()
        if not opening.value.is_closed():
            opening.value.wait_for_event("close", timeout=15000)
        # Starting from mail resumes the original action. Account maintenance
        # stays on the jobs screen instead of opening an unsolicited picker.
        expect(settings if reauth else picker).to_be_visible(timeout=10000)
        if reauth:
            manage()
            expect(btn(settings, "네이버웍스 재인증")).to_be_enabled()
            expect(picker).to_have_count(0)
        assert server.calls["authorize"] == server.calls["authorization_code"] == count + 1

    def row(name):
        return board.locator(".collection-row").filter(has_text=name)

    def reopen():
        page.goto(host + "/", wait_until="domcontentloaded")
        btn(page, "자료 취합").click()
        dialog.locator(".collection-job").filter(has_text=TITLE).click()
        expect(board).to_be_visible()

    def scan():
        with page.expect_response(lambda r: r.request.method == "POST" and
                                  r.url.endswith("/check"), timeout=90000) as result:
            btn(mail, "메일 확인").click()
        assert result.value.ok, result.value.status

    def records(job=TITLE):
        with site.db() as db:
            rows = db.execute(
                """SELECT t.name,s.hash,(SELECT count(*) FROM hwpx_submissions h WHERE h.target=t.id) AS n
                   FROM hwpx_targets t JOIN hwpx_collections c ON c.id=t.collection
                   LEFT JOIN hwpx_submissions a ON a.id=t.applied LEFT JOIN sources s ON s.id=a.source
                   WHERE c.manager=? AND c.title=?""", (user, job),
            ).fetchall()
        return {r["name"]: (r["hash"], r["n"]) for r in rows}

    def links():
        _expand_links(board)
        btn(board, "전체 링크 복사").click()
        expect(board.locator(".collection-notice")).to_contain_text("링크")
        result = dict(line.split("\t", 1) for line in page.evaluate("navigator.clipboard.readText()").splitlines())
        assert all(url.startswith(host + "/#join=") for url in result.values())
        return result

    def read(trigger, label, count, digest):
        trigger.click()
        reader = page.locator(".collection-reader")
        expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
        _rendered(reader.frame_locator("iframe"), f"교육 {count}명")
        shot(label)
        with page.expect_download() as result:
            btn(reader, "HWPX 다운로드").click()
        path = out / (label + ".hwpx")
        result.value.save_as(path)
        file_sha, text, shape = _document(path)
        assert file_sha == digest and shape == table and text.count(f"교육 {count}명") == 1
        downloads[path.name] = file_sha
        btn(reader, "제출본 닫기").click()

    expect(btn(dialog, "보낸 메일에서 회신 모으기")).to_be_enabled()
    expect(btn(dialog, "새 한글 서식으로 요청하기")).to_be_visible()
    expect(dialog.locator(".collection-empty")).to_be_visible()
    shot("00-start")
    connect()
    expect(sent.filter(has_text=OLD)).to_be_visible()
    shot("01-connected")
    picker.get_by_label("보낸 메일 검색").fill("2027년 1월")
    expect(sent).to_have_count(1)
    assert lab.calls["search"] > 0
    shot("02-sent-search")
    sent.filter(has_text=TITLE).click()
    expect(dialog.get_by_label("취합명", exact=True)).to_have_value(TITLE)
    expect(dialog.get_by_label("제출 기한", exact=True)).to_have_value("2027-01-08")
    expect(dialog.locator(".collection-source")).to_contain_text("교육실적.hwpx")
    roster = dialog.locator(".collection-roster summary")
    expect(roster).to_contain_text("47곳")
    roster.click()
    for name, email in AGENCIES:
        expect(dialog.get_by_label(email + " 기관명", exact=True)).to_have_value(name)
    roster.click()
    shot("03-create")
    lab.expired.update(lab.access)
    _start_from_mail(page, dialog, "45/47")
    urls = links()
    assert len(set(urls.values())) == 47
    passed("Member OAuth mail.read and sent search populated template, 47 recipients and deadline. Automatic check applied 45.")

    assert lab.calls["refresh_token"] == 1 and lab.calls["attachment_list"] > 0
    assert any(folder == 0 and more and 201 in ids for folder, more, ids in lab.pages)
    assert max(lab.threads) > 5 and (244, -1) in lab.downloads
    first_pages = [len(ids) for folder, _, ids in lab.pages if folder == 0]
    assert sum(first_pages) == 46 and len(first_pages) > 1
    initial = records()
    assert initial == {name: (before, 1) if i < 45 else (None, 0) for i, (name, _) in enumerate(AGENCIES)}
    shot("04-backfill")
    lab.expired.update(lab.access)
    scan()
    assert lab.calls["refresh_token"] == 2 and records() == initial
    assert all(lab.downloads.count((200 + i, 1)) == 1 for i in range(44))
    read(btn(row(A), "제출본 열기"), "05-mail-20", 20, before)
    passed("Read replies including a retitled later-page message, long thread and timed attachment imported once; old round excluded; refresh rotated twice")

    def draft(name, digit, same=False):
        btn(row(name), "상세").click()
        btn(detail, "작성본으로 보완").click()
        btn(page.locator(".collection-mail-draft"), "작성본에 적용").click()
        expect(page.locator(".collection-mail-draft")).not_to_be_visible()
        if detail.is_visible():
            btn(detail, "상세 닫기").click()
        guest = _page(browser)
        guest.goto(urls[name], wait_until="domcontentloaded")
        guest.get_by_label("이름", exact=True).fill("나래")
        btn(guest, "참여하기").click()
        expect(guest.locator(".guest-editor .editor-status")).to_contain_text("동기화됨", timeout=60000)
        frame = guest.frame_locator('iframe[title="온편집 공동편집"]')
        _rendered(frame, "교육 20명")
        if same:
            submit(guest)
            assert records() == initial
        _cell(guest, frame)
        for _ in range(4):
            guest.keyboard.press("ArrowRight")
        guest.keyboard.press("Shift+ArrowRight")
        guest.keyboard.insert_text(str(digit))
        _rendered(frame, f"교육 2{digit}명")
        expect(btn(guest, "수정 제출")).to_be_enabled()
        return guest, frame

    def submit(guest):
        with guest.expect_response(lambda r: r.url.endswith("/guest/submission")
                                   and "requestId" in r.request.post_data_json) as result:
            btn(guest, "수정 제출").click()
        assert result.value.ok, result.value.status
        expect(guest.locator(".submission-status")).to_contain_text("제출 완료", timeout=20000)
        expect(btn(guest, "수정 제출")).to_be_enabled()

    first, _ = draft(A, 5, same=True)
    submit(first)
    shot("06-onedit-25", first)
    first.context.close()
    page.bring_to_front()
    revised, n = records()[A]
    assert revised and revised != before and n == 2
    reply(301, 0)
    scan()
    assert (301, 1) in lab.downloads and records()[A] == (revised, 2)
    expect(tally).to_have_text("45/47")
    read(btn(row(A), "제출본 열기"), "07-delayed-kept-25", 25, revised)
    passed("Onedit resubmitted 20 once without duplicates, then changed it to 25; late 20 retained 25 and both versions")

    second, frame = draft(B, 3)
    page.bring_to_front()
    expect(row(B)).to_contain_text("수정 중", timeout=15000)
    correction = "Re: " + TITLE + " 정정"
    reply(302, 1, new, topic=correction)
    scan()
    assert records()[B] == (before, 1)
    btn(mail, "후보 확인").click()
    review = page.locator(".collection-mail-review")
    candidate = review.locator(".collection-candidate").filter(has_text=correction)
    for count in (20, 25):
        expect(candidate.locator(".version-diff")).to_contain_text(f"{count}명")
    shot("08-review")
    read(btn(candidate, "반영본 열기"), "09-current-20", 20, before)
    read(btn(candidate, "후보 열기"), "10-candidate-25", 25, after)
    btn(candidate, "이 판본 반영").click()
    expect(candidate).to_have_count(0)
    btn(review, "후보 닫기").click()
    assert records()[B] == (after, 2)
    second.bring_to_front()
    _rendered(frame, "교육 23명")
    shot("11-preserved-draft", second)
    second.context.close()
    page.bring_to_front()
    passed("Manager compared both originals and selected 25 while the live Onedit draft remained 23")

    # Interrupt a normal file download. Restart both sides and trigger 429
    # on the next fetch, with no dashboard or manual scan left running.
    reply(303, 45)
    lab.broken.add(303)
    scan()
    expect(mail.get_by_role("alert")).to_contain_text("미확인 1건")
    expect(mail).to_contain_text("마지막 확인")
    expect(tally).to_have_text("45/47")
    shot("12-pending")
    page.goto("about:blank")
    lab.broken.clear()
    lab.limited.add(303)
    lab.restart()
    _worker(worker, loop, 1)
    for _ in range(100):
        if records()[AGENCIES[45][0]] == (before, 1):
            break
        time.sleep(0.2)
    _worker(worker, loop)
    assert lab.calls["broken"] == lab.calls["429"] == 1
    assert records()[AGENCIES[45][0]] == (before, 1)
    reopen()
    expect(tally).to_have_text("46/47")
    expect(mail.get_by_role("alert")).to_have_count(0)
    assert urls == links()
    shot("13-recovered")
    passed("Failed file stayed pending; poller and HTTPS server restart plus HTTP 429 recovered once with dashboard closed")

    # Hold the first page while the poller owns the job; join the same scan
    # manually and insert a new first-page message too late for this snapshot.
    started, release = Event(), Event()

    def hold():
        started.set()
        release.wait(10)

    reply(304, 2, new, topic=correction)
    lab.before_page = hold
    _worker(worker, loop, 1)
    assert started.wait(8)
    try:
        with page.expect_response(lambda r: r.url.endswith("/check")) as result:
            with page.expect_request(lambda r: r.url.endswith("/check")):
                btn(mail, "메일 확인").click(timeout=3000)
            reply(305, 46)
            release.set()
        assert result.value.ok
    finally:
        release.set()
        _worker(worker, loop)
    assert records()[C] == (after, 2)
    scan()
    expect(tally).to_have_text("47/47")
    scan()
    assert records()[AGENCIES[46][0]] == (before, 1)
    assert all(lab.downloads.count((key, 1)) == 1 for key in (304, 305))
    completed = records()
    shot("14-corrected")
    passed("Overlapping manual and automatic checks applied one clear correction and found the in-flight arrival once")

    lab.expired.update(lab.access)
    lab.refresh.clear()
    scan()
    expect(mail.get_by_role("alert")).to_be_visible()
    assert lab.calls["invalid_grant"] and records() == completed
    shot("15-reauth")
    btn(board, "취합 목록").click()
    # Same sent ID, time, recipients and template but a different mailbox.
    account = lab.account
    lab.account = "other@example.org"
    lab.add(REQUEST, start, TITLE, template, recipients=AGENCIES)
    reply(306, 3, new, topic=correction)
    connect(reauth=True)
    reopen()
    scan()
    expect(mail.get_by_role("alert")).to_be_visible()
    assert (306, 1) not in lab.downloads and records() == completed
    shot("16-wrong-account")
    lab.account = account
    btn(board, "취합 목록").click()
    connect(reauth=True)
    reopen()
    scan()
    expect(mail.get_by_role("alert")).to_have_count(0)
    assert records() == completed and urls == links()

    other = _member(browser, host, code, "시험관리자", "other@example.org")
    expect(btn(other, "보낸 메일에서 회신 모으기")).to_contain_text("네이버웍스에 연결")
    expect(other.locator(".collection-empty")).to_be_visible()
    expect(other.locator(".collection-account > details")).to_have_count(0)
    expect(other.locator(".collection-job")).to_have_count(0)
    with site.db() as db:
        job = db.execute("SELECT id FROM hwpx_collections WHERE manager=? AND title=?", (user, TITLE)).fetchone()[0]
    assert other.evaluate("""async id => {
        const {workspace}=await (await fetch('/work/session')).json();
        const result=await fetch('/work/luna/api/teams/collections/'+id,{headers:{'X-Galpi-Workspace':workspace}});
        return result.status;
    }""", job) in (403, 404)
    other.context.close()
    page.bring_to_front()
    passed("Expired grant, different account with matching mail IDs and second Galpi member did not mix access or history")

    # Change only provider endpoints and CA. Reuse the app registration,
    # encryption key, user and IDs to expose accidental cross-environment reuse.
    with WorksLab() as alternate:
        alternate.client, alternate.secret = lab.client, lab.secret
        alternate.configure(host)
        alternate.settings["key"] = lab.settings["key"]
        alternate.path.write_text(json.dumps(alternate.settings))
        alternate.add(REQUEST, start, "별도 환경 실적 취합", template, recipients=AGENCIES)
        assert alternate.base != lab.base
        page.goto(host + "/", wait_until="domcontentloaded")
        btn(page, "자료 취합").click()
        connect(server=alternate)
        expect(sent).to_have_count(1)
        expect(sent).to_contain_text("별도 환경")
        btn(picker, "닫기").click()
        expect(settings).to_be_visible()
        btn(dialog, "새 한글 서식으로 요청하기").click()
        btn(dialog, "요청 메일 선택").click()
        expect(sent).to_have_count(1)
        expect(sent).to_contain_text("별도 환경")
        reopen()
        scan()
        expect(mail.get_by_role("alert")).to_be_visible()
        assert not alternate.downloads and not alternate.calls["unauthorized"]
        assert records() == completed
    reopen()
    scan()
    expect(mail.get_by_role("alert")).to_have_count(0)
    assert records() == completed
    passed("Changing only HTTPS endpoints and CA isolated authorization and mailbox; restored original environment and history")

    # Disconnect then reconnect inside an existing independent collection.
    btn(board, "취합 목록").click()
    manage()
    page.once("dialog", lambda dialog: dialog.accept())
    btn(dialog, "네이버웍스 연결 해제").click()
    expect(btn(dialog, "보낸 메일에서 회신 모으기")).to_contain_text("네이버웍스에 연결")
    expect(settings).to_have_count(0)
    assert records() == completed and lab.calls["revoke"] >= 1
    lab.add(102, start, SECOND, template, recipients=ROSTER[:1])
    reply(307, 0, topic="Re: " + SECOND, thread=102)
    btn(dialog, "새 한글 서식으로 요청하기").click()
    with page.expect_file_chooser() as upload:
        btn(dialog, "기기에서 선택").click()
    upload.value.set_files(fixture)
    dialog.get_by_label("취합명", exact=True).fill(SECOND)
    dialog.get_by_label("대상 기관", exact=True).fill(A)
    today = datetime.now(timezone(timedelta(hours=9))).date()
    friday = today + timedelta(days=(4 - today.weekday()) % 7)
    dialog.get_by_role("button", name=re.compile("^금요일 ")).click()
    deadline = dialog.get_by_label("제출 기한", exact=True)
    expect(deadline).to_have_value(friday.isoformat())
    shot("17a-direct-hwpx")
    deadline.fill("2027-01-08")
    btn(dialog, "취합 시작").click()
    expect(tally).to_have_text("0/1")
    previous = links()
    with page.expect_popup():
        btn(mail, "네이버웍스 연결").click()
    btn(mail, "요청 메일 연결").click()
    sent.filter(has_text=SECOND).click()
    mapping = page.locator(".collection-mail-connect")
    expect(mapping.get_by_label(ROSTER[0][1] + " 기관명")).to_have_value(A)
    shot("17-existing")
    btn(mapping, "메일 연결").click()
    scan()
    expect(tally).to_have_text("1/1")
    _ready_results(board, "1/1")
    assert records(SECOND) == {A: (before, 1)} and previous == links() and previous[A] != urls[A]
    reopen()
    scan()
    assert records() == completed and urls == links()
    passed("Disconnect retained submissions; existing collection reconnected independently on its original link")

    reply(308, 3, new, topic=correction, limited="expired")
    scan()
    expect(mail.get_by_role("alert")).to_contain_text("미확인 1건")
    assert records() == completed and (308, -1) not in lab.downloads
    assert not lab.calls["leaked_authorization"]
    _ready_results(board, "47/47")
    shot("18-expired")
    passed("Expired timed correction stayed pending, preserving the applied file; valid timed transfer received no bearer token")

    assert not any(model.inputs for model in site.recorders)
    result = {
        "browser": browser.version,
        "onedit": json.loads((out / "dist/onedit.json").read_bytes())["version"],
        "checks": checks,
        "model_requests": 0,
        "database": "isolated PostgreSQL" if (site.work.state.store.root / ".galpi-primary").is_file() else "isolated SQLite",
        "targets": len(completed),
        "applied": sum(1 for sha, _ in completed.values() if sha),
        "initial_inbox_pages": first_pages,
        "alternate_https_server": dict(alternate.calls),
        "works": {"transport": "local HTTPS fixture", "calls": dict(lab.calls),
                  "max_thread_replies": max(lab.threads), "page_size": lab.page_size,
                  "inbox_followup_pages": sum(folder == 0 and more for folder, more, _ in lab.pages)},
        "template_sha256": original,
        "downloads_sha256": downloads,
    }
    (out / "collection-works.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
