"""Isolated --collection acceptance check for galpi_teams_browser.py with the pinned Onedit kit."""

import hashlib
import json
import re
import time
import zipfile

from defusedxml import ElementTree as ET
from playwright.sync_api import expect

from galpi_panel_browser import btn


def _document(path):
    with zipfile.ZipFile(path) as doc:
        assert doc.testzip() is None
        root = ET.fromstring(doc.read("Contents/section0.xml"))
        tables = root.findall(".//{*}tbl")
        assert tables
        structure = [
            [(cell.attrib, cell.find("{*}cellAddr").attrib, cell.find("{*}cellSpan").attrib,
              cell.find("{*}cellSz").attrib) for cell in t.findall(".//{*}tc")]
            for t in tables
        ]
        return hashlib.sha256(path.read_bytes()).hexdigest(), "".join(root.itertext()), structure


def _editor(p):
    expect(p.locator(".editor-status:visible")).to_contain_text("동기화됨", timeout=30000)
    return p.frame_locator('iframe[title="온편집 공동편집"]')


def _expand_links(board, *, weekly=False):
    controls = board.locator(".collection-links")
    if controls.get_attribute("open") is None:
        controls.locator("summary").click()
    expect(btn(controls, "명단 복사" if weekly else "기관명 복사")).to_be_visible()


def _rendered(frame, token):
    # The editor renders runs and individual glyphs in separate SVG text nodes.
    pattern = re.compile(r"\s*".join(map(re.escape, token.replace(" ", ""))))
    expect(frame.locator("#pages .page").first.locator("svg").first).to_contain_text(
        pattern, timeout=15000
    )


def _cell(p, frame):
    """Real pointer input in team-v1's blank cell, beside the 행정팀 label."""
    p.bring_to_front()
    sheet = frame.locator("#pages .page").first
    row = sheet.locator("svg text").filter(has_text=re.compile("^행$")).first
    expect(row).to_be_visible()
    row.scroll_into_view_if_needed()
    box, anchor = sheet.bounding_box(), row.bounding_box()
    assert box and anchor
    p.mouse.click(box["x"] + box["width"] * 0.47, anchor["y"] + anchor["height"] / 2)
    p.keyboard.press("Home")


def verify_collection(browser, host, code, site, out, fixture):
    def page():
        ctx = browser.new_context(
            ignore_https_errors=True,
            viewport={"width": 1240, "height": 960},
            accept_downloads=True,
        )
        p = ctx.new_page()
        p.set_default_timeout(15000)
        return p

    def account(email, name):
        p = page()
        p.goto(host + "/")
        p.get_by_role("link", name="회원가입", exact=True).click()
        p.locator("#account-email").fill(email)
        p.locator("#account-name").fill(name)
        p.locator("#signup-code").fill(code)
        btn(p, "가입하고 비밀번호 받기").click()
        btn(p, "보관했어요. 시작하기").click()
        expect(p.locator("#chat-sidebar .identity")).to_contain_text(name)
        return p

    def join(p, url, guest=""):
        p.bring_to_front()
        # Exercise same-tab fragment navigation, including already mounted editors.
        p.goto(url, wait_until="domcontentloaded")
        expect(btn(p, "참여하기")).to_be_visible()
        if guest:
            p.get_by_label("이름", exact=True).fill(guest)
        btn(p, "참여하기").click()
        frame = _editor(p)
        if guest:
            expect(p.locator(".guest-editor")).to_be_visible()
            expect(btn(p, "버전 저장")).to_have_count(0)
            expect(btn(p, "자료 취합")).to_have_count(0)
        expect(btn(p, "공동편집 링크")).to_have_count(0)
        return frame

    manager = account("manager@example.org", "김하늘")
    manager.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=host)
    original, _, table = _document(fixture)
    small = ["가람시", "누리군", "다온구"]
    many = [f"시범 기관 {i:02}" for i in range(1, 48)]
    dialog = manager.get_by_role("dialog", name="자료 취합", exact=True)
    board = manager.locator(".collection-board")
    rows = board.locator(".collection-row")
    statuses = board.get_by_label("상태별 보기", exact=True)
    detail = manager.locator(".collection-detail")
    history = detail.locator(".collection-submission")
    tally = board.locator(".collection-total")
    checks = []
    elapsed = {}

    def passed(label):
        checks.append(label)
        print("PASS", label, flush=True)

    def row(name):
        return rows.filter(has_text=name)

    def links(names):
        # Verify actual browser clipboard output without recording capabilities.
        btn(board, "전체 링크 복사").click()
        expect(board.locator(".collection-notice")).to_contain_text(f"{len(names)}개")
        copied = manager.evaluate("navigator.clipboard.readText()").splitlines()
        pairs = [line.partition("\t") for line in copied]
        assert [org for org, _, _ in pairs] == names
        urls = [url for _, _, url in pairs]
        assert all(url.startswith(host + "/#join=") for url in urls)
        assert len({url.split("#join=")[1].split(".")[0] for url in urls}) == len(names)
        assert len({url.rsplit(".", 1)[-1] for url in urls}) == len(names)
        return urls

    def create(name, names, workspace=False):
        manager.bring_to_front()
        btn(dialog, "새 한글 서식으로 요청하기").click()
        if workspace:
            btn(dialog, "문서함에서 선택").click()
            picker = manager.locator(".collection-picker")
            picker.locator(".collection-job").filter(has_text=fixture.name).click()
        else:
            with manager.expect_file_chooser() as choose:
                btn(dialog, "기기에서 선택").click()
            choose.value.set_files(fixture)
        field = dialog.get_by_label("취합명", exact=True)
        expect(field).to_have_value(fixture.stem)
        field.fill(name)
        dialog.get_by_label("대상 기관", exact=True).fill(
            "  " + "\n".join(names) + "  \n\n" + names[0] + "  "
        )
        deadline = dialog.get_by_label("제출 기한", exact=True)
        from datetime import date, datetime, timedelta, timezone
        today = datetime.now(timezone(timedelta(hours=9))).date()
        deadline.fill((today-timedelta(days=1)).isoformat())
        expect(btn(dialog, "취합 시작")).to_be_disabled()
        expect(dialog.locator("#due-hint")).to_contain_text("지난 날짜")
        dialog.get_by_role("button", name=re.compile("^다음 영업일 ")).click()
        assert date.fromisoformat(deadline.input_value()) > today
        assert date.fromisoformat(deadline.input_value()).weekday() < 5
        chosen = deadline.input_value()
        btn(dialog, "취합 목록").click()
        btn(dialog, "작성 중인 취합 요청 이어서 작성").click()
        expect(field).to_have_value(name)
        expect(deadline).to_have_value(chosen)
        expect(btn(dialog, "취합 시작")).to_be_enabled()
        expect(dialog).to_contain_text(f"{len(names)}곳 · 중복 1개 제외")
        expect(dialog.locator(".collection-duplicates")).to_contain_text(names[0])
        if not workspace:
            with manager.expect_file_chooser() as choose:
                btn(dialog, "기기에서 선택").click()
            choose.value.set_files({"name": "bad.hwpx", "mimeType": "application/octet-stream", "buffer": b"bad"})
            btn(dialog, "취합 시작").click()
            expect(dialog.get_by_role("alert")).to_contain_text("한글에서 HWPX로 다시 저장")
            manager.screenshot(path=out / "01-invalid.png")
            with manager.expect_file_chooser() as choose:
                btn(dialog, "기기에서 선택").click()
            choose.value.set_files(fixture)
            expect(field).to_have_value(name)
            expect(deadline).to_have_value(chosen)
            expect(dialog.get_by_role("alert")).to_have_count(0)
            manager.screenshot(path=out / "01-create.png")
        started = time.monotonic()
        btn(dialog, "취합 시작").click()
        expect(tally).to_have_text(f"0/{len(names)}", timeout=120000)
        expect(rows).to_have_count(len(names))
        expect(board).to_contain_text(chosen)
        elapsed[len(names)] = round(time.monotonic() - started, 2)
        print(f"Created {len(names)} targets in {elapsed[len(names)]}s")
        return links(names)

    def reopen(name):
        manager.reload(wait_until="domcontentloaded")
        btn(manager, "자료 취합").click()
        dialog.locator(".collection-job").filter(has_text=name).click()
        expect(board).to_be_visible()

    def originals(urls):
        docs = {url.split("#join=")[1].split(".")[0] for url in urls}
        with site.db() as db:
            versions = db.execute(
                """SELECT d.id,d.team,v.source,s.hash FROM team_docs d
                   JOIN team_versions v ON v.doc=d.id AND v.number=1
                   JOIN sources s ON s.id=v.source"""
            ).fetchall()
        assert len(versions) == len(docs) == len(urls)
        assert {v["id"] for v in versions} == docs
        assert {v["hash"] for v in versions} == {original}
        assert len({v["team"] for v in versions}) == len(docs)
        assert len({v["source"] for v in versions}) == len(docs)
        assert _document(fixture)[0] == original

    def saved_hash(number):
        doc = urls[0].split("#join=")[1].split(".")[0]
        with site.db() as db:
            result = db.execute(
                """SELECT s.hash FROM team_versions v JOIN sources s ON s.id=v.source
                   WHERE v.doc=? AND v.number=?""", (doc, number),
            ).fetchone()
        assert result
        return result[0]

    def read_submission(trigger, number, count, shot):
        trigger.click()
        reader = manager.locator(".collection-reader")
        expect(reader).to_contain_text(f"제출본 v{number}")
        expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=30000)
        frame = reader.frame_locator("iframe")
        text = f"교육 {count}명 · 확인"
        _rendered(frame, text)
        manager.screenshot(path=out / shot)
        _cell(manager, frame)
        manager.keyboard.type("ReadOnly")
        frame.locator("body").evaluate(
            "()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r())))"
        )
        sheet = frame.locator("#pages .page").first.locator("svg").first
        expect(sheet).not_to_contain_text(re.compile(r"R\s*e\s*a\s*d\s*O\s*n\s*l\s*y"))
        with manager.expect_download() as download:
            btn(reader, "HWPX 다운로드").click()
        digest, actual, structure = _document(download.value.path())
        assert structure == table and actual.count(text) == 1 and "실습" not in actual
        assert digest == saved_hash(number)
        output = out / f"submitted-v{number}.hwpx"
        download.value.save_as(output)
        assert hashlib.sha256(output.read_bytes()).hexdigest() == digest
        btn(reader, "제출본 닫기").click()
        return digest

    btn(manager, "자료 취합").click()
    expect(dialog.locator(".collection-empty")).to_be_visible()
    manager.screenshot(path=out / "00-no-mail.png")
    first = "교육 실적 취합"
    urls = create(first, small)
    originals(urls)
    btn(row(small[0]), "링크 복사").click()
    expect(board.locator(".collection-notice")).to_contain_text(small[0])
    assert manager.evaluate("navigator.clipboard.readText()") == urls[0]
    passed("Three independent original HWPX copies, cleaned roster, bulk and individual link copy")

    # One real WebSocket message remains unsent while the editor has local input.
    held = []
    stalled = True

    def hold_edit(client):
        server = client.connect_to_server()

        def send(message):
            if stalled and isinstance(message, str) and json.loads(message).get("type") == "submit":
                held.append((server, message))
            else:
                server.send(message)

        client.on_message(send)

    guest = page()
    guest.route_web_socket("**/*", hold_edit)
    g = join(guest, urls[0], "나래")
    member = account("member@example.org", "이주현")
    m = join(member, urls[0])
    expect(btn(guest, "제출하기")).to_be_enabled()
    expect(btn(member, "제출하기")).to_be_enabled()
    # Even after joining, a member's own management screen cannot list this job.
    btn(member, "자료 취합").click()
    expect(member.locator(".collection-empty")).to_be_visible()
    btn(member.get_by_role("dialog", name="자료 취합"), "닫기").click()
    manager.bring_to_front()
    expect(statuses).to_be_visible()
    expect(statuses.locator('option[value="waiting"]')).to_have_text("미제출 3")
    _cell(guest, g)
    guest.keyboard.insert_text("교육 20명")
    _rendered(g, "교육 20명")
    expect(btn(guest, "제출하기")).to_be_disabled()
    guest.screenshot(path=out / "02-unsynced.png")
    assert held
    stalled = False
    for server, message in held:
        server.send(message)
    _rendered(m, "교육 20명")
    expect(btn(guest, "제출하기")).to_be_enabled()
    passed("Guest submit blocked during an unacknowledged edit, peer synced after release")

    # Let the document advance before the first submission reaches the server.
    submitted = []

    def is_submission(request):
        return request.url.endswith("/guest/submission") and "requestId" in request.post_data_json

    def delay_first(route):
        if is_submission(route.request):
            submitted.append(route)
            if len(submitted) == 1:
                return
        route.continue_()

    guest.route("**/work/guest/submission", delay_first)
    with guest.expect_request(is_submission):
        btn(guest, "제출하기").click()
    _cell(member, m)
    member.keyboard.press("End")
    member.keyboard.insert_text(" · 확인")
    _rendered(g, "교육 20명 · 확인")
    with guest.expect_response(lambda r: is_submission(r.request)) as stale:
        submitted[0].continue_()
    assert stale.value.status == 409
    guest.bring_to_front()
    expect(guest.locator(".submission-status[role=alert]")).to_contain_text("다시 제출")
    guest.screenshot(path=out / "03-outdated.png")
    manager.bring_to_front()
    expect(row(small[0])).to_contain_text("작성 중", timeout=15000)
    expect(tally).to_have_text("0/3")
    passed("Late input by a second author rejected the outdated request without false completion")

    guest.bring_to_front()
    btn(guest, "제출하기").dblclick()
    expect(guest.locator(".submission-status")).to_contain_text("제출 완료 v2", timeout=20000)
    assert len(submitted) == 2
    guest.screenshot(path=out / "04-submitted.png")
    manager.bring_to_front()
    expect(tally).to_have_text("1/3", timeout=15000)
    passed("Guest double click made one successful submission without member save")

    other = page()
    f = join(other, urls[1], "보람")
    _cell(other, f)
    other.keyboard.insert_text("실습 8명")
    _rendered(f, "실습 8명")
    expect(btn(other, "제출하기")).to_be_enabled()
    untouched = page()
    wrong = urls[2].rsplit(".", 1)[0] + "." + urls[0].rsplit(".", 1)[1]
    untouched.goto(wrong)
    expect(untouched.get_by_role("alert")).to_contain_text("해제")
    expect(untouched.locator("iframe")).to_have_count(0)
    third = join(untouched, urls[2], "다래")
    _rendered(third, "행정팀")
    for frame, excluded in ((g, "실습"), (f, "교육"), (third, "교육"), (third, "실습")):
        text = frame.locator("#pages .page").first.locator("svg").first.text_content()
        assert excluded not in "".join(text.split())
    manager.bring_to_front()
    expect(statuses.locator('option[value="editing"]')).to_have_text("작성 중 1", timeout=15000)
    for state, org in zip(("반영 완료", "작성 중", "미제출"), small, strict=True):
        statuses.select_option(label=state + " 1")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text(org)
    btn(board, "전체 3").click()
    expect(rows).to_have_count(3)
    expect(tally).to_have_text("1/3")
    manager.screenshot(path=out / "05-board.png")
    manager.set_viewport_size({"width": 390, "height": 844})
    expect(btn(row(small[0]), "제출본 열기")).to_be_in_viewport()
    assert board.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    manager.screenshot(path=out / "05-board-mobile.png")
    manager.set_viewport_size({"width": 1240, "height": 960})
    passed("Document-scoped links, automatic 1/3 and all status filters including view-only third target")

    _cell(member, m)
    for _ in range(4):
        member.keyboard.press("ArrowRight")
    member.keyboard.press("Shift+ArrowRight")
    member.keyboard.insert_text("5")
    _rendered(g, "교육 25명 · 확인")
    with member.expect_response(lambda r: "action=save" in r.url) as saved:
        btn(member, "버전 저장").click()
    assert saved.value.ok
    expect(member.locator(".shared-pane .editor-status")).to_contain_text("v3", timeout=15000)
    expect(member.locator(".submission-status")).to_contain_text("제출 완료 v2", timeout=15000)
    member.screenshot(path=out / "06-saved.png")
    manager.bring_to_front()
    expect(row(small[0])).to_contain_text("수정 중", timeout=15000)
    v2 = read_submission(btn(row(small[0]), "제출본 열기"), 2, 20, "07-frozen.png")
    btn(row(small[0]), "상세").click()
    expect(history).to_have_count(1)
    btn(detail, "작성본 보기").click()
    _rendered(_editor(manager), "교육 25명 · 확인")
    manager.screenshot(path=out / "08-draft.png")
    btn(manager, "문서 닫기").click()
    reopen(first)
    expect(tally).to_have_text("1/3")
    assert links(small) == urls
    passed("Ordinary v3 save and manager draft show 25, applied v2 reader and download still show 20")

    requests = []

    # Intercept Chrome at the response stage. Both HTTP requests reach the
    # real same-origin service. Only delivery of the first reply is dropped.
    member.bring_to_front()
    network = member.context.new_cdp_session(member)

    def lose_response(event):
        request = event["request"]
        data = json.loads(request["postData"])
        handle = {"requestId": event["requestId"]}
        if "requestId" in data:
            requests.append((data["requestId"], event["responseStatusCode"]))
            if len(requests) == 1:
                network.send("Fetch.failRequest", dict(handle, errorReason="Failed"))
                return
        network.send("Fetch.continueRequest", handle)

    network.on("Fetch.requestPaused", lose_response)
    network.send("Fetch.enable", {
        "patterns": [{"urlPattern": "*/docs/*/submission", "requestStage": "Response"}]
    })
    btn(member, "수정 제출").click()
    expect(member.locator(".submission-status")).to_contain_text("제출 완료 v3", timeout=30000)
    network.detach()
    assert len(requests) == 2 and requests[0] == requests[1] and requests[0][1] == 200
    member.screenshot(path=out / "09-revised.png")
    manager.bring_to_front()
    expect(row(small[0])).not_to_contain_text("수정 중", timeout=15000)
    expect(tally).to_have_text("1/3")
    btn(row(small[0]), "상세").click()
    expect(history).to_have_count(2)
    expect(history.first).to_contain_text("현재 반영본 · v3")
    expect(history.last).to_contain_text("이전 제출본 · v2")
    manager.screenshot(path=out / "10-history.png")
    v3 = read_submission(btn(history.first, "열기"), 3, 25, "11-current.png")
    assert v2 != v3
    assert read_submission(btn(history.last, "열기"), 2, 20, "12-previous.png") == v2
    btn(detail, "상세 닫기").click()
    passed("Lost revision reply retried once with same request id, 1/3 retained, current/earlier HWPX hashes match")

    guest.context.close()
    back = page()
    _rendered(join(back, urls[0], "나래"), "교육 25명 · 확인")
    expect(back.locator(".submission-status")).to_contain_text("제출 완료 v3")
    _rendered(join(back, urls[1], "나래"), "실습 8명")
    expect(back.locator(".submission-status")).not_to_contain_text("제출 완료 v3")
    _rendered(join(back, urls[0], "나래"), "교육 25명 · 확인")
    expect(back.locator(".submission-status")).to_contain_text("제출 완료 v3")
    _rendered(join(member, urls[1]), "실습 8명")
    expect(member.locator(".submission-status")).not_to_contain_text("제출 완료 v3")
    _rendered(join(member, urls[0]), "교육 25명 · 확인")
    expect(member.locator(".submission-status")).to_contain_text("제출 완료 v3")
    passed("Guest and member same-tab A → B → A reset document and submission receipt")
    for participant in (back, member, other, untouched):
        participant.context.close()
    manager.bring_to_front()
    reopen(first)
    expect(tally).to_have_text("1/3")
    assert links(small) == urls
    audit = board.locator(".collection-audit")
    audit.locator("summary").first.click()
    expect(audit.locator("details").first).to_contain_text(small[0])
    audit.locator("summary").first.click()
    passed("Guest rejoined the same link in a fresh context, board and issued links persisted")

    btn(dialog, "닫기").click()
    btn(manager, "업무공간").click()
    space = manager.get_by_role("dialog", name="업무공간", exact=True)
    with manager.expect_file_chooser() as chooser:
        btn(space, "파일 올리기").click()
    chooser.value.set_files(fixture)
    expect(space.locator(".file-entry").filter(has_text=fixture.name)).to_be_visible()
    manager.keyboard.press("Escape")
    btn(manager, "자료 취합").click()
    second = "기관별 교육 수요"
    batch = create(second, many, workspace=True)
    reopen(second)
    expect(tally).to_have_text("0/47")
    expect(rows).to_have_count(47)
    assert links(many) == batch
    originals(urls + batch)
    btn(row(many[-1]), "링크 복사").click()
    expect(board.locator(".collection-notice")).to_contain_text(many[-1])
    assert manager.evaluate("navigator.clipboard.readText()") == batch[-1]
    rows.first.scroll_into_view_if_needed()
    manager.screenshot(path=out / "13-batch.png")
    passed("Workspace HWPX, 47 new targets, reopen and clipboard, exactly 50 independent documents across two jobs")
    # Reissue only the first submitted agency's link. The existing history and
    # document must still open, and no earlier capability may grant access.
    reopen(first)
    assert links(small) == urls
    btn(row(small[0]), "상세").click()
    btn(detail, "링크 재발급").click()
    btn(manager.locator(".collection-link-dialog"), "링크 재발급").click()
    expect(detail.locator(".collection-notice")).to_contain_text("새 링크")
    expect(history).to_have_count(2)
    manager.screenshot(path=out / "14-reissue.png")
    btn(detail, "상세 닫기").click()
    replaced = links(small)
    assert replaced[1:] == urls[1:] and replaced[0] != urls[0]
    assert replaced[0].rsplit(".", 1)[0] == urls[0].rsplit(".", 1)[0]
    reopen(first)
    assert links(small) == replaced
    expect(tally).to_have_text("1/3")
    check = page()
    check.goto(urls[0])
    expect(check.get_by_role("alert")).to_contain_text("해제")
    expect(check.locator("iframe")).to_have_count(0)
    _rendered(join(check, replaced[0], "나래"), "교육 25명 · 확인")
    expect(check.locator(".submission-status")).to_contain_text("제출 완료 v3")
    originals(replaced + batch)
    passed("Single-link reissue persisted and revoked old access while preserving document, history and other links")
    assert not any(recorder.inputs for recorder in site.recorders)
    result = {
        "checks": checks,
        "creation_seconds": elapsed,
        "browser": browser.version,
        "onedit": json.loads((out / "dist/onedit.json").read_bytes())["version"],
        "model_requests": 0,
        "sha256": {"template": original, "submitted_v2": v2, "submitted_v3": v3},
    }
    (out / "collection.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
