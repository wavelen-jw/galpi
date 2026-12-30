"""Collect staff, department or bureau plans via loopback WORKS, consolidate, edit and update in real Chromium."""

from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
import time
from unittest.mock import patch
from xml.etree.ElementTree import fromstring
from zipfile import ZipFile

from playwright.sync_api import expect

from galpi import collection, collection_text, collection_weekly, works_auth
from galpi.onedit.weekly_plan import render
from galpi_collection_browser import _rendered
from galpi_collection_mail_browser import MANAGER, _ready_results, _worker
from galpi_collection_review_browser import _native, _REOPEN
from galpi_weekly_ui import calendar, more_plans
from galpi_panel_browser import btn, find, title
from galpi_test_works import WorksLab
from galpi_weekly_department_model import CORRECTED, ORIGINAL
from galpi_works_browser import _member

STAFF = (("김기획", "planning@example.org"), ("이운영", "service@example.org"), ("박점검", "field@example.org"))
UNITS = tuple((name, email) for name, (_, email) in zip(
    ("디지털기획과", "민원서비스과", "정보보호과"), STAFF, strict=True))
BUREAUS = tuple((name, email) for name, (_, email) in zip(
    ("복지국", "안전환경국", "기획행정국"), STAFF, strict=True))
LEVELS = {"department": ("과", "디지털기획과", STAFF), "bureau": ("국", "혁신행정국", UNITS),
          "agency": ("기관", "해솔시", BUREAUS)}
WEEK = "2027-01-04"


def agency_examples(compose):
    # A bureau plan generated at the previous level identifies its own departments on each line.
    def guide(unit, day):
        return ("한파 행동요령 안내서", f"({unit}) 1월 {day}일 전 세대에 한파 행동요령 안내서 최종본 일괄 배포(1회)")

    def administration(day):
        return compose(
            ("한파 긴급지원금", "(기획예산과) 1월 11일 한파 긴급지원금 지급 기준안 시장 결재"),
            guide("시민소통과", day),
            ("국 서무", "(총무과) 1월 12일 국 내부 사무용품 구매계획 국장 전결"),
            ("지난주 실적", "(총무과) 1월 5일 구형 출입증 회수 완료"),
        )

    return dict(
        form=compose(("업무명", "세부 일정 및 내용")),
        planning=compose(
            ("한파 대응 시민 설명회", "(복지정책과) 1월 12일 시청 대회의실, 시민 120명 대상 난방비 신청 안내"),
            ("한파쉼터 개방 준비", "(노인복지과) 1월 13일 가람센터 한파쉼터 개방 전 안전점검"),
            guide("복지정책과", 15),
            ("기초연금 방문 상담", "(생활지원과) 1월 16일 산들마을 경로당에서 기초연금 방문 상담 시작"),
        ),
        service=compose(
            ("한파 대응 설명회", "(수도관리과) 1월 12일 시청 대회의실 한파 대응 시민 설명회(총 120명)에서 동파 예방 시연"),
            ("한파쉼터 개방 준비", "(재난안전과) 1월 14일 누리센터 한파쉼터 개방 전 안전점검"),
            ("상수도 노후관 교체", "(수도관리과) 1월 17일 오전 2시부터 6시까지 노후관 교체로 솔빛동 350세대 단수"),
        ),
        field=administration(13), revised=administration(15),
    )


def examples(bridge, *, level):
    # Use the same HWPX authoring path that creates individual plans in Galpi.
    def compose(*items):
        return render(bridge, None, "주간업무계획", "2027. 1. 11. ~ 1. 17.", [
            dict(title=heading, details=[body]) for heading, body in items
        ])[0]

    if level == "agency":
        return agency_examples(compose)

    bureau = level == "bureau"

    def guide(day):
        return ("민원안내서 개정", f"1월 {day}일 전 부서에 민원안내서 최종본 일괄 배포(1회)")

    def field(day):
        return compose(
            ("민원 누리집 접근성 개선", "1월 11일 민원 누리집 접근성 개선안 국장 결재") if bureau else
            ("민원 누리집 점검", "1월 11일 누리집 접근성 검사"),
            guide(day),
            *([("과 서무", "1월 12일 과 내부 사무용품 재고 정리")] if bureau else []),
            ("지난주 실적", "1월 5일 구형 출입증 회수 완료"),
        )

    return dict(
        form=compose(("업무명", "세부 일정 및 내용")),
        planning=compose(
            ("행정AI 사용자 교육", "1월 12일 시청 대회의실, 직원 20명 대상 문서 검색 실습"),
            ("민원센터 현장점검", "1월 13일 가람센터 무인발급기 현장점검"),
            guide(15),
        ),
        service=compose(
            ("행정AI 활용 교육 운영", "1월 12일 시청 대회의실 행정AI 사용자 교육(총 20명)에 개인정보 비식별 실습 포함"),
            ("민원센터 현장점검", "1월 14일 누리센터 무인발급기 현장점검"),
        ),
        field=field(13), revised=field(15),
    )


def check_document(path, assets, corrected, *, level):
    with ZipFile(path) as hwpx:
        assert hwpx.testzip() is None
    raw = path.read_bytes()
    lines = collection_text.paragraphs(collection_text.roots(raw))
    path.with_suffix(".txt").write_text("\n".join(lines) + "\n")
    text = re.sub(r"\s", "", "".join(lines))
    agency = level == "agency"
    participants = "120명" if agency else "20명"
    assert re.findall(r"\d+명", text) == [participants], text
    for term in (("난방비", "신청", "동파", "예방", "한파쉼터") if agency else ("문서검색", "비식별", "접근성")):
        assert term in text, term
    assert "11" in text and "12" in text
    # A heading may group multiple visits. Their dates and destinations still differ.
    visits = re.findall("13|14|가람센터|누리센터", text)
    assert visits in (["13", "가람센터", "14", "누리센터"], ["가람센터", "13", "누리센터", "14"],
                      ["14", "누리센터", "13", "가람센터"], ["누리센터", "14", "가람센터", "13"]), visits
    assert "출입증" not in text
    assert ("안내서" in text) == corrected
    if corrected:
        assert "15" in text and "배포" in text
    if level != "department":
        _, organization, units = LEVELS[level]
        rows = [re.sub(r"\s", "", line) for line in lines]
        actions = [(11, "결재", [2]), (12, participants, [0, 1]), (13, "가람센터", [0]), (14, "누리센터", [1])]
        if corrected:
            actions.append((15, "배포", [0, 2]))
        if agency:
            actions.extend([(16, "기초연금", [0]), (17, "350세대", [1])])
        # The subject and activity can share a description. Attribution
        # must stay attached to its specific line even under a common heading.
        headings = {}
        heading = ""
        for row in rows:
            if row.startswith("□"):
                heading = row
            elif row.startswith("○"):
                headings[row] = heading
        for day, term, expected in actions:
            matches = [row for row, topic in headings.items() if f"{day}일" in row and term in topic + row]
            assert len(matches) == 1, (term, rows)
            action = matches[0]
            group = headings[action] + action
            if term == "결재":
                terms = ("시장", "긴급지원금", "기준") if agency else ("국장", "개선")
                assert all(t in group for t in terms), group
                if agency:
                    assert "확정" not in group and action == next(iter(headings)), group
            if agency and day == 16:
                assert all(t in group for t in ("산들마을", "경로당", "상담")), group
            if agency and day == 17:
                assert all(t in group for t in ("솔빛동", "노후관", "교체")), group
                assert "단수" in group or "급수중단" in group, group
                assert re.search(r"(?<!\d)0?2(?:시|:00)?(?:~|∼|부터|-|~오전)0?6(?:시|:00)", group), group
            if agency and day == 12:
                assert all(t in group for t in ("난방비", "신청", "동파", "예방", "시연", "대회의실")), group
            assert action.startswith("○(" + "·".join(units[i][0] for i in expected) + ")"), action
            assert [i for i, (unit, _) in enumerate(units) if unit in group] == expected, group
            assert all(group.count(units[i][0]) == 1 for i in expected)
        if agency:
            assert "국장" not in text and "전결" not in text
            assert len(headings) == len(actions), rows
            assert not re.search(r"[(·][가-힣]+과[·)]", text), text
        assert "사무용품" not in text
        assert organization in text and "대회의실" in text
    pages = _native(assets, _REOPEN, raw)
    glyphs = "".join(node.text or "" for page in pages for node in fromstring(page).findall(".//{*}text"))
    assert pages and "".join(glyphs.split()) == text
    return dict(sha256=sha256(raw).hexdigest(), pages=len(pages), lines=lines)


def verify_weekly_department(browser, host, code, site, out, *, level):
    label, organization, recipients = LEVELS[level]
    agency = level == "agency"
    start = label + " 주간계획 작성"
    mark = f" [{label}장 검토용]"
    plan_title = organization + " 주간업무계획"
    participants = "120명" if agency else "20명"
    lab = site.works_lab
    config = works_auth.settings()
    assert isinstance(lab, WorksLab) and lab.base.startswith("https://127.0.0.1:")
    assert config.environment == "lab" and config.mail_url == lab.base + "/v1.0/users/me/mail"
    assert config.authorize_url.startswith(lab.base + "/") and config.token_url.startswith(lab.base + "/")
    expect.set_options(timeout=30000)
    bridge = site.work.state.onedit
    files = examples(bridge, level=level)
    model = site.recorders[0]
    if not model.live and level == "department":
        for key, day in (("first_date", 11), ("second_date", 12)):
            files[key] = render(bridge, None, "주간업무계획", "2027. 1. 11. ~ 1. 17.", [
                dict(title="신규 사업", details=[f"1월 {day}일 신규 사업 설명회 개최"])
            ])[0]
    model.allow_department(files, level=level)
    hashes = {k: sha256(v).hexdigest() for k, v in files.items()}
    inputs = out / "inputs"
    inputs.mkdir(exist_ok=True)
    for key, raw in files.items():
        (inputs / (key + ".hwpx")).write_bytes(raw)
    worker = site.work.state.collection_mail
    _worker(worker, worker.task.get_loop())
    page = _member(browser, host, code, *MANAGER, login_form=out / "00-login.png")
    page.set_viewport_size({"width": 1440, "height": 1000})
    panel = page.get_by_role("dialog", name="자료 취합", exact=True)
    board = panel.locator(".collection-board")
    tally = board.locator(".collection-total")
    department = panel.locator(".department-plan")
    history = department.locator(".weekly-plan-history .collection-job")
    result = department.locator(".department-result")
    pane = page.locator(".onedit-pane")
    frame = page.frame_locator('iframe[title="온편집"]')
    checks, elapsed, documents = [], {}, {}

    def passed(message):
        print("PASS", message, flush=True)
        checks.append(message)

    def shot(label):
        page.screenshot(path=out / (label + ".png"))

    def receive(tab, corrected):
        screen = tab.locator(".collection-board")
        keys = CORRECTED if corrected else ORIGINAL
        for n, key in enumerate(keys):
            if corrected and key != "revised":
                continue
            prefix = "Re: 정정본 " if corrected else "Re: "
            lab.add(9301 + n + int(corrected), datetime.now(timezone.utc), prefix + lab.sent[n]["subject"],
                    files[key], author=recipients[n])
        with tab.expect_response(lambda r: r.request.method == "POST" and
                                  r.url.endswith("/collections/" + job + "/check"), timeout=90000) as sync:
            btn(screen, "메일 확인").click()
        assert sync.value.ok
        expect(screen.locator(".collection-total")).to_have_text("3/3")
        expect(btn(screen, "후보 확인")).to_have_count(0)
        with site.db() as db:
            rows = db.execute("""SELECT s.hash FROM hwpx_targets t
                JOIN hwpx_submissions h ON h.id=t.applied JOIN sources s ON s.id=h.source
                WHERE t.collection=? ORDER BY t.ordinal""", (job,)).fetchall()
            assert [row[0] for row in rows] == [hashes[key] for key in keys]
        passed("applied originals in order, 3/3 after " + ("correction" if corrected else "three replies"))

    def generate(corrected):
        label = "06-corrected" if corrected else "03-draft"
        count = int(corrected)
        create = btn(department, "다시 작성" if corrected else "초안 작성")
        expect(create).to_be_disabled()
        shot(label + "-scope")
        department.get_by_role("checkbox", name="제출 자료 전문 전송에 동의합니다.", exact=True).check()
        assert len(model.calls) == count
        started = time.monotonic()
        create.click()
        error = department.locator("[role=alert]")
        expect(result.or_(error).first).to_be_visible(timeout=300000)
        shot(label)
        assert result.is_visible(), error.first.inner_text()
        elapsed[label] = round(time.monotonic() - started, 2)
        assert len(model.calls) == count + 1
        expect(result.locator(".plan-merged").first).to_be_visible()
        expect(result.locator(".plan-review")).to_have_count(0 if corrected else 1)
        for summary in result.locator("details > summary").all():
            summary.click()
        if not corrected:
            review = result.locator(".plan-review")
            for term in ("안내서", "13일", "15일"):
                expect(review).to_contain_text(term)
            if agency:
                for name, _ in (recipients[0], recipients[2]):
                    expect(review).to_contain_text(name)
            review.scroll_into_view_if_needed()
            shot("03-conflict")
        merged = result.locator("article").filter(has=page.locator(".plan-merged")).filter(has_text=participants)
        for term in (("난방비", "동파") if agency else ("문서 검색", "비식별")):
            expect(merged.first).to_contain_text(term)
        merged.first.scroll_into_view_if_needed()
        shot(label + "-evidence")
        passed("consent before each single model call, joint activity evidence, " +
               ("conflict cleared" if corrected else "conflicting dates in review"))
        return result.locator(".plan-document b").inner_text()

    def download(label, corrected=False):
        with page.expect_response(lambda r: "/files/" in r.url and r.url.endswith("/download")) as reply, \
                page.expect_download() as saved:
            btn(result, "HWPX 다운로드").click()
        path = out / (label + ".hwpx")
        saved.value.save_as(path)
        doc = check_document(path, bridge.assets, corrected, level=level)
        assert reply.value.ok and doc["sha256"] == sha256(reply.value.body()).hexdigest()
        documents[label] = doc
        return doc

    def editor(label):
        btn(result, "온편집에서 열기").click()
        expect(pane.locator(".editor-status")).to_contain_text("v1", timeout=30000)
        btn(page, "문서만 보기").click()
        _rendered(frame, participants)
        find(page, frame, "가람센터")
        find(page, frame, "누리센터")
        if level != "department":
            find(page, frame, recipients[2][0])
        frame.locator("#status-fit-page").click()
        expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "page")
        expect(frame.locator("#pages .page").first).to_be_in_viewport(ratio=0.999999)
        shot(label)

    def reopen_board():
        page.reload()
        btn(page, "자료 취합").click()
        btn(panel, "주간업무보고").click()
        calendar(panel)
        btn(panel, WEEK + " 회차 열기").click()
        expect(tally).to_have_text("3/3")

    def today():
        return date(2027, 1, 7)

    with patch.object(collection_weekly, "today", today), patch.object(collection, "today", today):
        btn(panel, "주간업무보고").click()
        btn(panel, "담당자·부서에 제출 요청").click()
        with page.expect_file_chooser() as uploader:
            btn(panel, "기기에서 선택").click()
        uploader.value.set_files(dict(name=plan_title + ".hwpx", mimeType="application/hwp+zip", buffer=files["form"]))
        roster = "기관명\t담당자\t이메일\n" + "\n".join(f"{d}\t담당\t{e}" for d, e in recipients)
        page.evaluate("value => navigator.clipboard.writeText(value)", roster)
        panel.get_by_label("제출할 담당자·부서", exact=True).focus()
        page.keyboard.press("Control+v")
        btn(page.get_by_role("region", name="대상 기관 확인", exact=True), "명단 가져오기").click()
        panel.get_by_label("제출 기한", exact=True).fill(today().isoformat())
        btn(panel, "주간보고 시작").click()
        expect(tally).to_have_text("0/3", timeout=90000)
        with site.db() as db:
            job = db.execute("SELECT job FROM weekly_rounds WHERE week=?", (WEEK,)).fetchone()[0]
        btn(board, "요청 메일 발송").click()
        preview = page.get_by_role("dialog", name="네이버웍스 요청 메일 발송", exact=True)
        expect(preview).to_contain_text("3곳 · 3통")
        with page.expect_popup() as popup:
            btn(preview, "네이버웍스 발송 권한 연결").click()
        if not popup.value.is_closed():
            popup.value.wait_for_event("close")
        expect(btn(preview, "3통 발송")).to_be_enabled()
        assert not lab.sent
        shot("01-loopback")
        btn(preview, "3통 발송").click()
        expect(preview).to_contain_text("네이버웍스 접수 3건", timeout=90000)
        btn(preview, "확인").click()
        assert [item["to"] for item in lab.sent] == [email for _, email in recipients]
        passed("manager login and weekly collection, three approved loopback WORKS requests")
        receive(page, False)
        shot("02-replies")
        btn(board, start).click()
        name = generate(False)
        first = download(level + "-first")
        passed("draft retained both centers and complementary activities, held conflicting guide and past task")
        if level != "department":
            passed("decision, action-specific unit names and exclusions verified in HWPX")
        editor("04-onedit")
        frame.locator("#status-fit-width").click()
        expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "width")
        title(page, frame)
        page.keyboard.press("End")
        page.keyboard.insert_text(mark)
        find(page, frame, mark.strip())
        btn(page, "저장").click()
        expect(pane.locator(".editor-status")).to_contain_text("v2", timeout=30000)
        shot("04-saved")
        passed("manual edit in personal Onedit saved as v2")

        reopen_board()
        btn(board, start).click()
        expect(history).to_have_count(1)
        expect(history).not_to_contain_text("자료 변경")
        history.click()
        expect(result).to_contain_text(f"수정한 {label} 주간계획")
        # Leave this draft open while a second tab receives the corrected plan.
        peer = page.context.new_page()
        peer.goto(host + "/")
        btn(peer, "자료 취합").click()
        other = peer.get_by_role("dialog", name="자료 취합", exact=True)
        btn(other, "주간업무보고").click()
        calendar(other)
        btn(other, WEEK + " 회차 열기").click()
        receive(peer, True)
        _ready_results(other.locator(".collection-board"), "3/3")
        peer.close()
        page.bring_to_front()
        expect(result).to_contain_text("자료 변경")
        expect(result.locator(".collection-notice")).to_contain_text(recipients[-1][0])
        shot("05-stale")
        edited = download(level + "-edited")
        assert mark.strip() in " ".join(edited["lines"]) and first["sha256"] != edited["sha256"]
        assert len(model.calls) == 1
        passed("corrected submission flagged stale draft and preserved v2 without automatic transmission")
        btn(department, "작성 자료와 이력").click()
        generate(True)
        current = download(level + "-plan", corrected=True)
        assert current["sha256"] not in {first["sha256"], edited["sha256"]}
        editor("07-onedit-full")
        find(page, frame, "안내서")
        passed("download matched response, native and browser reopen of the corrected " + level + " plan")

        reopen_board()
        btn(board, start).click()
        expect(history).to_have_count(2)
        expect(history.first).not_to_contain_text("자료 변경")
        expect(history.last).to_contain_text(name)
        expect(history.last).to_contain_text("자료 변경")
        page.set_viewport_size({"width": 390, "height": 844})
        expect(department).to_be_visible()
        assert department.evaluate("el => el.scrollWidth <= el.clientWidth")
        shot("08-mobile")
        page.set_viewport_size({"width": 1440, "height": 1000})
        history.last.click()
        with page.expect_download() as restored:
            btn(result, "HWPX 다운로드").click()
        assert sha256(restored.value.path().read_bytes()).hexdigest() == edited["sha256"]
        assert len(model.calls) == 2 and len(lab.sent) == 3
        passed("reloaded history, retained byte-identical v2 alongside new file without extra requests")
        if not model.live and level != "department":
            _handoff(page, panel, board, department, result, model, files, reopen_board, out, level)
            assert len(model.calls) == 4 and len(lab.sent) == 3
            passed("lower-level draft used unchanged in " + level + " workspace, overrides local only")
        elif not model.live:
            from galpi_weekly_plan_browser import folder

            page.reload()
            btn(page, "업무공간").click()
            folder(page, "별도 취합", {"담당자 A.hwpx": files["first_date"], "담당자 B.hwpx": files["second_date"],
                                   "다른 사업.hwpx": files["field"]})
            page.keyboard.press("Escape")
            btn(page, "자료 취합").click()
            btn(panel, "주간업무보고").click()
            more_plans(panel)
            btn(panel, start).click()
            department.get_by_label("자료 선택", exact=True).select_option(label="별도 취합")
            consent = department.get_by_role("checkbox", name="제출 자료 전문 전송에 동의합니다.")
            department.get_by_label("담당자 A.hwpx").check()
            consent.check()
            department.get_by_label("담당자 B.hwpx").check()
            expect(consent).not_to_be_checked()
            consent.check()
            btn(department, "초안 작성").click()
            review = department.locator(".plan-review")
            expect(review).to_be_visible()
            review.locator("summary").click()
            for term in ("담당자 A.hwpx", "담당자 B.hwpx", "1월 11일", "1월 12일"):
                expect(review).to_contain_text(term)
            expect(department.locator(".plan-document")).to_have_count(0)
            expect(history).to_have_count(0)
            assert len(model.calls) == 3 and len(model.calls[-1]["documents"]) == 2
            shot("09-questions-only")
            passed("workspace selection reset consent, excluded the third file, review-only result without empty HWPX")

        (out / (level + ".json")).write_text(json.dumps(dict(
            chrome=browser.version, checks=checks, model=model.calls[0]["model"], modelCalls=len(model.calls),
            secondsToDraft=elapsed, originals=hashes, documents=documents,
            mail="loopback WORKS", approvedMessages=len(lab.sent),
        ), ensure_ascii=False, indent=2) + "\n")
    page.context.close()


def _handoff(page, panel, board, composer, result, model, files, reopen, out, level):
    """Local only. Draft at the preceding level and explicitly select that HWPX in a new workspace."""
    from galpi_weekly_plan_browser import folder

    agency = level == "agency"
    lower = "bureau" if agency else "department"
    source_unit = LEVELS[lower][1]
    override = "안전관리국" if agency else "서비스혁신팀"
    workspace = "기관장 보고" if agency else "국장 보고"

    def save(label):
        with page.expect_response(lambda r: r.url.endswith("/download")) as reply, page.expect_download() as saved:
            btn(result, "HWPX 다운로드").click()
        path = out / (label + ".hwpx")
        saved.value.save_as(path)
        original = path.read_bytes()
        assert reply.value.ok and original == reply.value.body()
        return original

    model.allow_handoff(files, level=lower)
    reopen()
    btn(board, LEVELS[lower][0] + " 주간계획 작성").click()
    consent = composer.get_by_role("checkbox", name="제출 자료 전문 전송에 동의합니다.", exact=True)
    composer.get_by_label("문서 제목", exact=True).fill(source_unit + " 주간업무계획")
    expect(composer.locator(".weekly-plan-history")).to_have_count(0)
    if agency:
        composer.locator(".plan-units summary").click()
        for (name, _), unit in zip(BUREAUS, ("복지정책과", "수도관리과", "기획예산과"), strict=True):
            composer.get_by_label(name + " 과 이름", exact=True).fill(unit)
    consent.check()
    btn(composer, "초안 작성").click()
    combined = save("handoff-" + lower)
    if agency:
        assert "(복지정책과·수도관리과)" in "".join(collection_text.paragraphs(collection_text.roots(combined)))
    assert len(model.calls) == 3
    model.allow_handoff(dict(combined=combined, service=files["service"]), level=level)
    page.reload()
    btn(page, "업무공간").click()
    folder(page, workspace, {source_unit + ".hwpx": combined, "회신.hwpx": files["service"],
                             "제외.hwpx": files["field"]})
    page.keyboard.press("Escape")
    btn(page, "자료 취합").click()
    btn(panel, "주간업무보고").click()
    more_plans(panel)
    btn(panel, LEVELS[level][0] + " 주간계획 작성").click()
    composer.get_by_label("자료 선택", exact=True).select_option(label=workspace)
    composer.get_by_role("checkbox", name=re.compile(source_unit + ".hwpx")).check()
    consent.check()
    composer.get_by_role("checkbox", name=re.compile("회신.hwpx")).check()
    expect(consent).not_to_be_checked()
    composer.locator(".plan-units summary").click()
    consent.check()
    contributor = "국·실" if agency else "과"
    composer.get_by_label("회신.hwpx " + contributor + " 이름", exact=True).fill(override)
    expect(consent).not_to_be_checked()
    consent.check()
    btn(composer, "초안 작성").click()
    draft = save("handoff-" + level)
    text = "".join(collection_text.paragraphs(collection_text.roots(draft)))
    assert source_unit in text and override in text and text.count("120명" if agency else "20명") == 1
    if agency:
        assert "복지정책과" not in text and "수도관리과" not in text
    assert len(model.calls[-1]["documents"]) == 2
    page.screenshot(path=out / "09-handoff.png")
