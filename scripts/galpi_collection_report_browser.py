"""--open --collection-report: 47 synthetic agencies and one-page reports in real Onedit."""

from contextlib import contextmanager
from threading import Event
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any
from zipfile import ZipFile

from defusedxml import ElementTree as ET
from playwright.sync_api import expect

from galpi_collection_browser import _document, _editor, _expand_links, _rendered
from galpi_collection_mail_browser import MANAGER, TITLE as MAIL_TITLE, _page, _worker
from galpi_collection_report_probe import TRIAL_HASHES, SyntheticReportModel
from galpi_collection_review_browser import HEADER as MAIL_HEADER, LABEL, _REOPEN, _SEED, _cell, _native, _readback
from galpi_panel_browser import btn
from galpi_works_browser import A, B, AGENCIES, REQUEST, _member

# --field-notes adds decision evidence to synthetic replies. The guest who
# submits through a real browser leaves both optional fields empty.
FIELD_NOTES = "--field-notes" in sys.argv
HEADER = "2026년 11월 민원 창구 교육 실적" if FIELD_NOTES else MAIL_HEADER
TITLE = HEADER + " 및 보충교육 지원 수요 취합" if FIELD_NOTES else MAIL_TITLE


def _notes(i, corrected=False):
    options = (
        ("강사 파견", "내부 강사 부재. 강사 배정 시 야간반 개설 가능."),
        ("대체 인력", "교대 근무로 창구를 비울 수 없어 분반 보류."),
        ("자체 운영", "근무조별로 분반해 보충교육 완료."),
        ("대체 인력", "창구 대체 인력이 확보돼야 주간반 참여 가능."),
        ("자체 운영", "교대 시간에 자체 강사가 보충교육 진행."),
        ("대체 인력", "수강 희망자는 있으나 창구 근무자 충원 필요."),
    )
    category, reason = options[i % len(options)] if i not in (-1, 29) else ("", "")
    if i == 0 and corrected:
        category, reason = "자체 운영", "야간반 누락분 추가. 자체 강사 확보로 파견 요청 철회."
    return ["지원 수요 (선택)", category, "사유 및 조건 (선택)", reason]


# Read the bytes obtained via the browser in a new instance of the same verified
# engine. Compare the legible page to the document XML, not only a UI page count.
_INSPECT = """
import {readFileSync} from "node:fs";
import {initSync,HwpDocument} from "./engine.mjs";
initSync({module: readFileSync("engine.wasm")});
const doc=HwpDocument.openExternalDocument(readFileSync(0),"hwpx");
const pages=doc.pageCount();
const svg=doc.renderPageSvg(0);
const runs=JSON.parse(doc.getPageTextLayout(0)).runs;
// x and w in the text layout are rounded independently. Get the end of
// visible text directly from the same editor, without summing rounded terms.
const printedRight=r=>{
    const length=Array.from(r.text.trimEnd()).length;
    if (!length) return r.x;
    // The paragraph cursor API addresses main text. A cell's paragraph
    // index is relative to that cell; use its own glyph advances instead.
    if (r.cellPath?.length) return r.x+(r.charX[length] ?? r.w);
    const cursor=i=>JSON.parse(doc.getCursorRect(r.secIdx,r.paraIdx,r.charStart+i));
    const last=cursor(length-1),end=cursor(length);
    if (last.pageIndex===0 && end.pageIndex===0 && last.y===end.y && end.x>=last.x)
        return end.x;
    return r.x+(length<r.charX.length ? r.charX[length] : r.w);
};
console.log(JSON.stringify({pages,svg,bottom:Math.max(...runs.map(r=>r.y+r.h)),
    printedRight:Math.max(...runs.map(printedRight)),
    left:Math.min(...runs.map(r=>r.x)),right:Math.max(...runs.map(r=>r.x+r.w)),top:Math.min(...runs.map(r=>r.y))}));
doc.free();
"""


def _samples(assets):
    rows = [("request", "", "", False), ("blank", A, "", False), ("guest-26", B, "교육 26명", False)]
    rows.extend((str(i), name, f"교육 {20 + i}명", False) for i, (name, _) in enumerate(AGENCIES))
    rows.extend((f"fix-{count}", A, f"교육 {count}명", False) for count in (25, 28))
    if FIELD_NOTES:
        if os.getenv("GALPI_SYNTHETIC_WORKS_FIXTURES"):
            raise ValueError("Use generated field notes separately from pinned trial files")
        lookup = {name: i for i, (name, _) in enumerate(AGENCIES)}
        rows = [(*r, _notes(lookup.get(r[1], -1), r[0] == "fix-25")) for r in rows if r[0] != "fix-28"]
    docs = _native(
        assets,
        _SEED,
        json.dumps(dict(title=HEADER, label=LABEL, items=rows)).encode(),
        [key for key, *_ in rows],
    )
    # Optional replay of the exact synthetic trial attachments. Never connect
    # to an account, enumerate a mailbox, or use a live OAuth config here.
    if trial := os.getenv("GALPI_SYNTHETIC_WORKS_FIXTURES"):
        for key, name in (
            ("request", "01-요청-교육실적.hwpx"),
            ("0", "02-가람시-회신-20명.hwpx"),
            ("fix-25", "03-가람시-정정-25명.hwpx"),
            ("fix-28", "04-가람시-재정정-28명.hwpx"),
        ):
            attachment = Path(trial) / name
            if key == "fix-28" and not attachment.exists():
                # A three-file trial ends with the received 25-person edition.
                # Do not silently substitute a generated second correction.
                del docs[key]
                continue
            docs[key] = attachment.read_bytes()
            if sha256(docs[key]).hexdigest() != TRIAL_HASHES[key]:
                raise ValueError("Unexpected synthetic WORKS fixture")
    return docs


def _compact(value):
    return "".join(value.split()).replace(",", "")


def _tables(paragraphs):
    return [
        [["".join(cell.itertext()) for cell in row.findall("{*}tc")] for row in table.findall("{*}tr")]
        for paragraph in paragraphs for table in paragraph.findall(".//{*}tbl")
    ]


def _inspect(assets, path, markers) -> dict[str, Any]:
    payload = path.read_bytes()
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        sections = [s for s in archive.namelist() if re.fullmatch(r"Contents/section\d+\.xml", s)]
        assert sections == ["Contents/section0.xml"]
        xml = ET.fromstring(archive.read(sections[0]))
        paragraphs = ["".join(p.itertext()) for p in xml.findall("{*}p")]
    report: dict[str, Any] = _native(assets, _INSPECT, payload)
    assert report["pages"] == 1
    root = ET.fromstring(report["svg"])
    body = next(
        node for node in root.iterfind(".//{*}clipPath") if node.get("id", "").startswith("body-clip-")
    )
    rect = body.find("{*}rect")
    assert rect is not None
    bottom = float(rect.attrib["y"]) + float(rect.attrib["height"])
    right = float(rect.attrib["x"]) + float(rect.attrib["width"])
    assert float(rect.attrib["x"]) <= report["left"] <= report["printedRight"] <= right
    assert float(rect.attrib["y"]) <= report["top"] <= report["bottom"] <= bottom
    rendered = _compact("".join(node.text or "" for node in root.findall(".//{*}text")))
    stored = _compact("".join(paragraphs))
    assert stored == rendered
    for value in markers:
        assert _compact(value) in stored and _compact(value) in rendered, (path.name, value, paragraphs)
    return dict(
        sha256=sha256(payload).hexdigest(),
        pages=1,
        bottom=report["bottom"],
        printed_right=report["printedRight"],
        body_bottom=bottom,
        right=report["right"],
        body_right=right,
        overflow=False,
        text=paragraphs,
        tables=_tables(xml.findall("{*}p")),
    )


def _covered(assets, path, report, submissions):
    """One page of report followed by the very same tables and originals, in order."""
    raw = path.read_bytes()
    with ZipFile(path) as z:
        assert z.testzip() is None
        section = ET.fromstring(z.read("Contents/section0.xml"))
    groups = []
    for paragraph in section.findall("{*}p"):
        if not groups or paragraph.get("pageBreak") == "1":
            groups.append([])
        groups[-1].append(paragraph)
    rendered = _native(assets, _REOPEN, raw)
    assert len(rendered) == len(groups) == submissions["pages"] + 1
    for i, page in enumerate(rendered):
        xml = "".join("".join(p.itertext()) for p in groups[i])
        actual = "".join(node.text or "" for node in ET.fromstring(page).findall(".//{*}text"))
        if i == 0:
            assert _tables(groups[0]) == report["tables"]
            expected = "".join(report["text"])
            assert f"{report['people']}명" in _compact(expected)
        else:
            agency, value = submissions["contents"][i - 1]
            notes = submissions["notes"][i-1] if "notes" in submissions else ["비고 (선택)", ""]
            cells = ["기관명", agency, LABEL, value, *notes]
            expected = HEADER + "".join(cells)
            assert ["".join(c.itertext()) for p in groups[i] for c in p.findall(".//{*}tc")] == cells
        assert "".join(xml.split()) == "".join(actual.split()) == "".join(expected.split()), i + 1
    return dict(
        sha256=sha256(raw).hexdigest(),
        pages=len(rendered),
        page_breaks=len(groups) - 1,
        people=report["people"],
        submissions=submissions["pages"],
        tables=len(groups) - 1,
        report_tables=len(report["tables"]),
    )


@contextmanager
def _interrupt_layout(inject):
    """Simulate a renderer outage in the isolated automatic-report test only."""
    if not inject:
        yield
        return
    started, release = Event(), Event()

    def pause(*_):
        started.set()
        release.wait(90)
        return {"error": "layout"}

    with patch("galpi.collection_report.render", pause):
        try:
            yield started
        finally:
            release.set()


def verify_collection_report(browser, host, code, site, out):
    expect.set_options(timeout=30000)
    assets = site.work.state.onedit.assets
    docs = _samples(assets)
    provider = site.recorders[0]
    live = isinstance(provider, SyntheticReportModel)
    if live:
        provider.allow(docs)
    publication_timeout = 900000 if live else 180000
    (out / "교육실적-서식.hwpx").write_bytes(docs["request"])
    _, _, [structure] = _document(out / "교육실적-서식.hwpx")
    lab = site.works_lab
    worker = site.work.state.collection_mail
    loop = worker.task.get_loop()
    _worker(worker, loop)  # Control mail batches. Leave reporting running throughout.
    requested = datetime(2026, 12, 21, tzinfo=timezone.utc)
    lab.add(REQUEST, requested, TITLE, docs["request"], recipients=AGENCIES)
    expired_title = "기한이 지난 별도 업무 서식"
    missing_title = "한글 서식 없는 요청"
    if not live:
        lab.add(REQUEST - 2, requested - timedelta(days=1), expired_title, docs["request"],
                recipients=AGENCIES[:1], limited="expired")
        key = lab.add(REQUEST - 3, requested - timedelta(days=2), missing_title, b"notice", recipients=AGENCIES[:1])
        lab.mail[lab.account][key]["file"].update(filename="notice.txt", contentType="text/plain")
    page = _member(browser, host, code, *MANAGER, enter=False, login_form=out / "login-form.png")
    download_names = {}
    timings = []
    dialog = page.get_by_role("dialog", name="자료 취합", exact=True)
    board = page.locator(".collection-board")
    tally = board.locator(".collection-total")
    card = board.locator(".collection-report")
    aggregate = board.locator(".collection-aggregate")
    reader = page.locator(".collection-reader")
    review = page.get_by_role("dialog", name="보고서 검토", exact=True)
    checks, files, books, retries = [], {}, {}, []
    applied = {}
    instruction = "" if live else "전체 교육 인원과 기관별 차이를 보고해 줘."

    def checkpoint():
        status = dict(
            checks=checks, reports=files, compilations=books, retries=retries,
            model_requests=len(provider.calls) if live else 0,
        )
        (out / "progress.json").write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n")

    def passed(label):
        print("PASS", label, flush=True)
        checks.append(label)
        checkpoint()

    def shot(label, active=None):
        active = active or page
        visible = active.evaluate("""() => JSON.stringify([document.body.innerText,
          localStorage,sessionStorage,document.cookie])""")
        assert not any(value in visible for value in (lab.secret, *lab.access, *lab.refresh, *lab.files))
        active.screenshot(path=out / (label + ".png"))

    def reply(key, i, doc, correction=False):
        lab.add(
            key,
            requested + timedelta(minutes=key),
            "Re: " + TITLE + (" 정정" if correction else ""),
            docs[doc],
            author=AGENCIES[i],
            thread=REQUEST,
        )

    def deliver(begin, end):
        for i in range(begin, end):
            reply(100 + i, i, str(i))
            applied[i] = 20 + i

    def scan():
        with page.expect_response(
            lambda r: r.url.endswith("/check") and r.request.method == "POST", timeout=120000
        ) as response:
            btn(board, "메일 확인").click()
        assert response.value.ok, response.value.status
        expect(board.locator(".collection-mail [role=alert]")).to_have_count(0)
        expect(tally).to_have_text(f"{len(applied)}/47")

    def download(trigger, label):
        dest = out / (label + ".hwpx")
        with page.expect_download(timeout=60000) as captured:
            trigger.click()
        download_names[label] = captured.value.suggested_filename
        captured.value.save_as(dest)
        return dest

    def join(url, author="나래"):
        guest = _page(browser)
        guest.goto(url, wait_until="domcontentloaded")
        guest.get_by_label("이름", exact=True).fill(author)
        btn(guest, "참여하기").click()
        return guest, _editor(guest)

    def submit(guest, label):
        with guest.expect_response(
            lambda r: r.url.endswith("/guest/submission") and "requestId" in r.request.post_data_json,
            timeout=90000,
        ) as response:
            btn(guest, label).click()
        assert response.value.ok and response.value.json()["current"]
        expect(guest.locator(".submission-status")).to_contain_text("제출 완료")

    def enter_name(guest, frame, name):
        guest.bring_to_front()
        sheet = frame.locator("#pages .page").first
        label = sheet.locator("svg text").filter(has_text=re.compile("기관명|^관$")).first
        expect(label).to_be_visible()
        label.scroll_into_view_if_needed()
        box, anchor = sheet.bounding_box(), label.bounding_box()
        assert box and anchor
        guest.mouse.click(box["x"] + box["width"] * 0.59, anchor["y"] + anchor["height"] / 2)
        guest.keyboard.insert_text(name)
        _rendered(frame, name)
        expect(guest.locator(".submission-status")).to_contain_text("저장하면 작성본만")
        expect(guest.locator(".guest-editor .editor-status")).to_contain_text("동기화됨")

    def first_guest(i):
        name = AGENCIES[i][0]
        row = board.locator(".collection-row").filter(has_text=name)
        guest, frame = join(links[name])
        peer, other = join(links[name], "다솜")
        assert peer.context is not guest.context
        expect(row.locator(".collection-state")).to_have_text("미제출")
        # Each author fills one cell and sees the other author's change before submission.
        enter_name(guest, frame, name)
        peer.bring_to_front()
        _rendered(other, name)
        _cell(peer, other)
        peer.keyboard.insert_text(f"교육 {20 + i}명")
        _rendered(other, f"교육 {20 + i}명")
        expect(peer.locator(".guest-editor .editor-status")).to_contain_text("동기화됨")
        shot("03-guest-peer", peer)
        guest.bring_to_front()
        _rendered(frame, f"교육 {20 + i}명")
        expect(guest.locator(".guest-editor .editor-status")).to_contain_text("동기화됨")
        page.bring_to_front()
        expect(row.locator(".collection-state")).to_have_text("작성 중")
        expect(tally).to_have_text(f"{len(applied)}/47")
        row.scroll_into_view_if_needed()
        shot("03-board-editing")
        guest.bring_to_front()
        submit(guest, "제출하기")
        expect(guest.locator(".submission-status")).to_contain_text("저장해도 이전 제출본은 유지")
        shot("03-guest-first", guest)
        peer.context.close()
        guest.context.close()
        page.bring_to_front()
        applied[i] = 20 + i
        expect(row).to_contain_text("공동편집")
        expect(row.locator(".collection-state")).to_have_text("반영 완료")
        expect(tally).to_have_text(f"{len(applied)}/47")
        assert editions(name) == 1
        passed("Two guests edited separate cells on the same link, saw both changes and submitted one edition.")

    def update_nuri(url, prior, generation):
        row = board.locator(".collection-row").filter(has_text=B)
        detail = page.locator(".collection-detail")
        btn(row, "상세").click()
        btn(detail, "작성본으로 보완").click()
        btn(page.locator(".collection-mail-draft"), "작성본에 적용").click()
        expect(page.locator(".collection-mail-draft")).not_to_be_visible()
        if detail.is_visible():
            btn(detail, "상세 닫기").click()
        guest, frame = join(url)
        _rendered(frame, "교육 21명")
        submit(guest, "수정 제출")
        page.bring_to_front()
        expect(row).to_contain_text("공동편집")
        expect(row).to_contain_text("메일")
        assert ready() == prior and editions(B) == 1
        # The successful revision and background publication cannot depend on dashboard polling.
        page.goto("about:blank")
        _cell(guest, frame)
        guest.keyboard.insert_text("교육 26명")
        _rendered(frame, "교육 26명")
        expect(guest.locator(".guest-editor .editor-status")).to_contain_text("동기화됨")
        submit(guest, "수정 제출")
        shot("10-guest-revision", guest)
        guest.context.close()
        page.bring_to_front()
        applied[1] = 26
        deadline = time.monotonic() + publication_timeout / 1000
        while time.monotonic() < deadline:
            with site.db() as db:
                current = db.execute(
                    """SELECT state FROM collection_report_runs WHERE generation=? AND job=(
                       SELECT id FROM hwpx_collections WHERE title=?)""",
                    (generation + 1, TITLE,),
                ).fetchone()
            if current and current[0] != "pending":
                break
            time.sleep(0.5)
        assert current and current[0] in ("ready", "failed"), current[0] if current else "no report"
        reopen()
        expect(row).to_contain_text("공동편집")
        assert editions(B) == 2

    def editions(name):
        with site.db() as db:
            return db.execute(
                """SELECT count(*) FROM hwpx_submissions h JOIN hwpx_targets t ON t.id=h.target
                JOIN hwpx_collections j ON t.collection=j.id WHERE j.title=? AND t.name=?""", (TITLE, name)
            ).fetchone()[0]

    def record_request(req):
        if req.method == "POST" and req.url.endswith("/report") and req.post_data_json.get("action") == "retry":
            retries.append(len(applied))

    page.context.on("request", record_request)

    def settled(panel, *, prior=None):
        # Observe production recovery without pressing a retry control.
        expect(panel).to_be_visible(timeout=60000)
        if prior:
            expect(panel.and_(page.locator(
                f'[data-status="failed"], [data-source]:not([data-source="{prior}"])'
            ))).to_be_visible(timeout=publication_timeout)
        expect(panel).to_have_attribute("data-status", re.compile(r"ready|failed|review"), timeout=publication_timeout)
        if panel.get_attribute("data-status") == "failed":
            error = panel.get_by_role("alert").first.inner_text()
            checkpoint()
            shot("stopped")
            raise AssertionError(error)
        if prior:
            expect(panel).not_to_have_attribute("data-source", prior)

    def ready(prior=None):
        settled(card, prior=prior)
        assert card.get_attribute("data-status") == "ready", card.inner_text()
        expect(card).to_contain_text(f"{len(applied)}/47곳 반영 · 1쪽")
        expect(card).to_contain_text("기준")
        if live:
            expect(card).to_contain_text(f"AI 작성 · {len(applied)}/{len(applied)}곳 본문·표 전체 분석")
        return card.get_attribute("data-source")

    def full_sheet(frame, label):
        # Change the editor's viewing scale only. Never adjust the document or crop screenshots.
        frame.locator("#status-fit-page").click()
        expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "page")
        expect(frame.locator("#pages .page")).to_be_in_viewport(ratio=0.999999)
        shot(label)

    def report_action(name):
        action = btn(card, name)
        if not action.is_visible():
            card.locator(".report-extras:not([open]) > summary").click()
        return action

    def preview(trigger, label, markers):
        page.set_viewport_size({"width": 1160, "height": 1480})
        trigger.click()
        expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
        frame = reader.frame_locator('iframe[title="온편집 한 쪽 보고서"]')
        expect(frame.locator("html[data-galpi-reader]")).to_have_count(1)
        expect(frame.locator("#main-menu")).to_be_hidden()
        expect(frame.locator("#format-bar")).to_be_hidden()
        expect(frame.locator("#pages .page")).to_have_count(1)
        for value in markers:
            _rendered(frame, value)
        expect(frame.locator("#pages .page")).to_be_in_viewport(ratio=0.999999)
        shot(label)
        path = download(btn(reader, "HWPX 다운로드"), label)
        if label == "09-kept-47":
            expect(reader.locator(".collection-reader-warning")).to_contain_text("이전본 반영 중")
            btn(reader, "현황 확인").click()
        else:
            if label == "13-confirmed-as-saved":
                expect(btn(reader, "수정·확정")).to_have_count(0)
            btn(reader, "보고서 닫기").click()
        page.set_viewport_size({"width": 1360, "height": 980})
        return path

    def snapshot(label, prior=None, *markers, peek=False):
        source = ready(prior)
        amount = sum(applied.values())
        scope = f"전체 47곳 중 {len(applied)}곳 반영"
        if peek:
            path = preview(btn(card, "한 쪽 보고서 열기"), label, (scope, *markers))
        else:
            path = download(report_action("한 쪽 보고서 다운로드"), label)
        checked = _inspect(
            assets, path, (f"{amount}명", scope, *markers)
        )
        if len(applied) < len(AGENCIES):
            assert "중간" in checked["text"][0], checked["text"][0]
        assert checked["printed_right"] <= checked["body_right"]
        checked["people"] = amount
        with site.db() as db:
            report = db.execute(
                """SELECT r.*,s.hash FROM collection_reports r JOIN sources s ON s.id=r.source
                                 WHERE r.source=?""",
                (source,),
            ).fetchone()
            assert report and report["hash"] == checked["sha256"] and report["pages"] == 1
            assert bool(report["ai_used"]) == live
            if live:
                metadata = json.loads(report["lines"])[0]
                assert metadata["aiSources"] == len(applied) and metadata["aiFullText"]
                checked.update(policy_method=metadata["method"], ai_sources=metadata["aiSources"])
            manifest = json.loads(report["manifest"])
            expected = [
                dict(r)
                for r in db.execute(
                    """SELECT t.id AS target,t.name,t.applied,h.source,s.hash
                        FROM hwpx_targets t JOIN hwpx_submissions h ON h.id=t.applied JOIN sources s ON s.id=h.source
                        WHERE t.collection=? ORDER BY t.ordinal""",
                    (report["job"],),
                )
            ]
            assert manifest == expected and [row["name"] for row in manifest] == [
                AGENCIES[i][0] for i in sorted(applied)
            ]
        checked.update(
            recovery=card.locator(".report-recovery").all_text_contents(),
            agencies=len(manifest),
            version=report["version"],
            generation=report["generation"],
            as_of=report["requested"],
            source_hashes=[entry["hash"] for entry in manifest],
        )
        files[path.name] = checked
        checkpoint()
        print("REPORT", label, len(applied), amount, checked["sha256"], flush=True)
        return source, path

    def compilation(source, report_path, label, *, peek=False):
        # Check the board, one-page report and book against the *current*
        # ordered editions, including their common cut-off, not only counts.
        count = len(applied)
        expect(tally).to_have_text(f"{count}/47")
        settled(aggregate)
        expect(aggregate).to_contain_text(f"{count}/47곳 반영 · {count}쪽")
        expect(aggregate.locator("ol li")).to_have_text([AGENCIES[i][0] for i in sorted(applied)])
        if not aggregate.locator(".collection-book[open]").count():
            aggregate.locator(".collection-book > summary").click()
        if peek:
            btn(aggregate, "전체취합본 열기").click()
            expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
            _rendered(reader.frame_locator("iframe"), f"교육 {applied[0]}명")
            shot(label)
            path = download(btn(reader, "HWPX 다운로드"), label)
            btn(reader, "전체취합본 닫기").click()
        else:
            aggregate.get_by_label("다운로드 형식").select_option("original")
            path = download(btn(aggregate, "전체취합본 다운로드"), label)
        notes = {i: _notes(i, applied[0] == 25) for i in applied} if FIELD_NOTES else None
        checked = _readback(assets, path, {i: f"교육 {n}명" for i, n in applied.items()}, structure,
                            heading=HEADER, notes=notes)
        if notes:
            checked["notes"] = [notes[i] for i in sorted(applied)]
        with site.db() as db:
            current = db.execute(
                """SELECT s.hash,a.manifest,r.manifest,a.requested,a.generation
                FROM collection_results a JOIN collection_reports r
                ON r.job=a.job AND r.generation=a.generation AND r.requested=a.requested
                JOIN collection_runs c ON c.job=a.job AND c.generation=a.generation
                JOIN collection_report_runs d ON d.job=c.job AND d.generation=c.generation
                JOIN sources s ON s.id=a.source WHERE r.source=? AND d.version=r.version""",
                (source,),
            ).fetchone()
        assert current and current[0] == checked["sha256"] and json.loads(current[1]) == json.loads(current[2])
        report = files[report_path.name]
        assert (current[3], current[4]) == (report["as_of"], report["generation"])
        checked.update(as_of=current[3], generation=current[4], report=report_path.name)
        books[path.name] = checked
        checkpoint()
        print("BOOK", label, checked["pages"], checked["sha256"], flush=True)
        return path

    def changed_only(previous, updated, index):
        before, after = (files[path.name] for path in (previous, updated))
        assert after["generation"] == before["generation"] + 1
        pairs = zip(before["source_hashes"], after["source_hashes"], strict=True)
        assert [i for i, (x, y) in enumerate(pairs) if x != y] == [index]

    def line(key):
        return review.locator(f'.report-line[data-line="{key}"]')

    def reopen():
        page.goto(host + "/", wait_until="domcontentloaded")
        btn(page, "자료 취합").click()
        dialog.locator(".collection-job").filter(has_text=TITLE).click()
        expect(tally).to_have_text(f"{len(applied)}/47")
        ready()

    # Chromium may return 0.99999988 for a fully visible transformed page.
    # Tolerance stays below a single physical pixel at this viewport.
    def close_and_reopen():
        nonlocal page, dialog, board, tally, card, aggregate, reader, review
        context = page.context
        page.close()
        page = context.new_page()
        page.set_viewport_size({"width": 1366, "height": 768})
        page.goto(host + "/", wait_until="domcontentloaded")
        expect(page.locator("#chat-sidebar .identity")).to_contain_text(MANAGER[0])
        start = btn(page, "자료 취합")
        expect(start).to_be_visible()
        before = time.perf_counter()
        start.click()
        job = page.locator(".collection-task").filter(has_text=TITLE)
        expect(job.locator(".collection-headline")).to_contain_text("1,035명")
        btn(job, "한 쪽 보고서 열기").click()
        reader = page.locator(".collection-reader")
        expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
        frame = reader.frame_locator("iframe")
        _rendered(frame, "1,035명")
        _rendered(frame, "30곳 반영")
        timings.append(round(time.perf_counter() - before, 3))
        print("TIMED", timings, flush=True)
        (out / "timed.json").write_text(json.dumps(timings))
        expect(frame.locator("#pages .page")).to_have_count(1)
        expect(frame.locator("#pages .page")).to_be_in_viewport(ratio=0.999999)
        shot(f"timed-{len(timings)}")
        expect(btn(reader, "수정·확정")).to_be_in_viewport(ratio=1)
        if len(timings) == 1:
            btn(reader, "크게 읽기").click()
            expect(frame.locator("#main-menu")).to_be_hidden()
            expect(frame.locator("#format-bar")).to_be_hidden()
            expect(reader.locator(".collection-sheet")).to_have_attribute("data-fit", "false")
            _rendered(frame, "1,035명")
            shot("read-large")
            btn(reader, "한 쪽 전체").click()
            expect(frame.locator("#pages .page")).to_be_in_viewport(ratio=0.999999)
            page.set_viewport_size({"width": 390, "height": 844})
            expect(frame.locator("#pages .page")).to_be_in_viewport(ratio=0.999999)
            expect(btn(reader, "크게 읽기")).to_be_in_viewport(ratio=1)
            expect(btn(reader, "수정·확정")).to_be_in_viewport(ratio=1)
            shot("read-phone")
            page.set_viewport_size({"width": 1366, "height": 768})
        if len(timings) == 3:
            btn(reader, "수정·확정").click()
            expect(reader).not_to_be_visible()
            expect(page.get_by_role("dialog", name="보고서 검토", exact=True)).to_be_visible()
        else:
            btn(reader, "보고서 닫기").click()
        dialog = page.get_by_role("dialog", name="자료 취합", exact=True)
        board = page.locator(".collection-board")
        tally = board.locator(".collection-total")
        card = board.locator(".collection-report")
        aggregate = board.locator(".collection-aggregate")
        review = page.get_by_role("dialog", name="보고서 검토", exact=True)
        expect(tally).to_have_text("30/47")

    def compare(changed, label):
        comparison = card.locator(".report-comparison")
        summary = comparison.locator("summary")
        expect(summary).to_contain_text(f"추가 17곳 · 반영본 변경 {len(changed)}곳 · 제외 0곳")
        summary.click()
        names = [", ".join(name for name, _ in AGENCIES[30:])]
        if changed:
            names.append(", ".join(changed))
        expect(comparison.locator("dd")).to_have_text(names)
        comparison.scroll_into_view_if_needed()
        shot(label)
        summary.click()

    deliver(0, 15)
    start = btn(page, "자료 취합 시작")
    expect(start).to_be_in_viewport(ratio=1)
    shot("start-login")
    page.set_viewport_size({"width": 390, "height": 844})
    expect(start).to_be_in_viewport(ratio=1)
    shot("start-login-mobile")
    page.set_viewport_size({"width": 1366, "height": 768})
    box = page.get_by_label("메시지", exact=True)
    task = "이 한글 서식으로 금요일까지 47개 부처 자료를 취합해 줘. 지금까지 온 메일도 확인하고, 한 장으로 보고할 수 있게 준비해 줘."
    box.fill(task)
    expect(start).to_have_count(0)
    shot("start-typed")
    page.set_viewport_size({"width": 390, "height": 844})
    expect(start).to_have_count(0)
    shot("start-typed-mobile")
    page.set_viewport_size({"width": 1366, "height": 768})
    box.fill("")
    btn(page, "첨부").click()
    with page.expect_file_chooser() as picker:
        btn(page, "파일 첨부").click()
    picker.value.set_files(out / "교육실적-서식.hwpx")
    expect(page.get_by_text("본문 추출 완료").first).to_be_visible(timeout=30000)
    box.fill(task)
    start = btn(page, "기관 자료 취합")
    expect(start).to_be_in_viewport(ratio=1)
    shot("start-chat-file")
    start.click()
    btn(dialog, "첨부한 서식으로 시작").click()
    expect(dialog.locator(".collection-source b")).to_contain_text("교육실적-서식.hwpx · v1")
    expect(dialog.get_by_label("취합명", exact=True)).to_have_value("교육실적-서식")
    shot("start-form")
    if not live:
        # A distinct empty job can grant and withdraw consent without involving a real provider.
        dialog.get_by_label("대상 기관", exact=True).fill("시험 기관")
        dialog.get_by_label("제출 기한", exact=True).fill("2027-01-08")
        dialog.get_by_role("radio", name="AI 한 쪽 작성").check()
        btn(dialog, "취합 시작").click()
        grant = page.get_by_role("dialog", name="AI로 보낼 자료 확인", exact=True)
        expect(grant).to_be_visible(timeout=60000)
        expect(grant.get_by_label("보고 지침", exact=True)).to_have_value("")
        assert not provider.inputs
        with page.expect_response(lambda r: r.url.endswith("/report") and r.request.method == "POST") as result:
            btn(grant, "동의하고 AI 작성").click()
        submitted = result.value.request.post_data_json
        assert result.value.ok and submitted["ai"] and submitted["aiFullText"]
        assert submitted["aiBinding"] and submitted["aiModel"] and not submitted["instruction"]
        expect(card).to_contain_text("AI가 보고서를 작성합니다.")
        report_action("보고 지침").click()
        settings = page.get_by_role("dialog", name="보고 지침", exact=True)
        enabled = settings.get_by_role("checkbox", name="AI 분석으로 보고서 전체 작성")
        expect(enabled).to_be_checked()
        enabled.uncheck()
        btn(settings, "자동 집계로 전환").click()
        expect(card).to_contain_text("자동 집계로 보고서를 만듭니다.")
        assert not provider.inputs
        passed("Created from the chat attachment, granted full-text consent for one empty job and withdrew it.")
    btn(dialog, "취합 목록").click()
    btn(dialog, "닫기").click()
    expect(box).to_have_value(task)
    start.click()
    expect(btn(dialog, "보낸 메일에서 회신 모으기")).to_be_visible()
    shot("start-list")
    passed("First-use action survives typing and upload. Attached HWPX version and suggested title survived handoff.")
    with page.expect_popup() as popup:
        btn(dialog, "보낸 메일에서 회신 모으기").click()
    if not popup.value.is_closed():
        popup.value.wait_for_event("close", timeout=30000)
    expect(page.locator(".collection-sent").first).to_be_visible()
    shot("sent-picker")
    if not live:
        page.locator(".collection-sent").filter(has_text=expired_title).click()
        expired = dialog.get_by_label("메일 첨부 서식")
        expect(expired).to_be_visible()
        expect(expired).to_have_value("", timeout=3000)
        expect(btn(dialog, "취합 시작")).to_be_disabled()
        expect(expired.locator("option:disabled")).to_contain_text("만료")
        expired.select_option(label="교육실적-서식.hwpx · v1 · 대화 첨부")
        expect(btn(dialog, "취합 시작")).to_be_enabled()
        btn(dialog, "요청 메일 변경").click()
        page.locator(".collection-sent").filter(has_text=missing_title).click()
        expect(dialog.locator(".collection-source")).to_contain_text("메일에 HWPX가 없어")
        expect(btn(dialog, "취합 시작")).to_be_disabled()
        btn(dialog, "요청 메일 변경").click()
        passed("Expired or missing mail forms never silently substitute a chat HWPX across requests.")
    page.locator(".collection-sent").filter(has_text=TITLE).click()
    expect(dialog.get_by_label("취합명", exact=True)).to_have_value(TITLE)
    expect(dialog.get_by_label("제출 기한", exact=True)).to_have_value("2027-01-08")
    expect(dialog.locator(".collection-roster summary")).to_contain_text("47곳")
    source = dialog.get_by_label("메일 첨부 서식")
    expect(source.locator("option:checked")).to_contain_text("교육실적.hwpx")
    expect(source.locator("option:checked")).to_contain_text("메일 첨부")
    expect(dialog.get_by_role("radio", name="자동 집계")).to_be_checked()
    launch = btn(dialog, "취합 시작")
    expect(launch).to_be_in_viewport(ratio=1)
    shot("start-mail")
    page.set_viewport_size({"width": 390, "height": 844})
    expect(launch).to_be_in_viewport(ratio=1)
    for mode in ("자동 집계", "AI 한 쪽 작성"):
        expect(dialog.get_by_role("radio", name=mode)).to_be_in_viewport(ratio=1)
    assert dialog.evaluate("e => e.scrollWidth<=e.clientWidth")
    shot("start-mail-mobile")
    page.set_viewport_size({"width": 1366, "height": 768})
    roster = dialog.locator(".collection-roster")
    roster.locator("summary").click()
    last = roster.get_by_label(AGENCIES[-1][1] + " 기관명", exact=True)
    last.fill("  " + A + " ")
    expect(roster.locator("summary")).to_contain_text("46곳")
    expect(roster.locator(".collection-duplicates")).to_contain_text(A)
    btn(roster, "중복 수신자만 보기").click()
    expect(roster.locator("input")).to_have_count(2)
    expect(roster.locator("em")).to_have_count(2)
    shot("duplicated")
    last.fill(AGENCIES[-1][0])
    expect(last).to_be_focused()
    btn(roster, "수신자 전체 보기").click()
    expect(roster.locator("input")).to_have_count(47)
    expect(roster.locator("summary")).to_contain_text("47곳")
    roster.locator("summary").click()
    with page.expect_file_chooser() as chooser:
        btn(dialog, "기기에서 선택").click()
    chooser.value.set_files({"name": "empty.hwpx", "mimeType": "application/octet-stream", "buffer": b""})
    expect(launch).to_be_disabled()
    expect(dialog.get_by_role("alert")).to_contain_text("내용이 있는 HWPX")
    dialog.get_by_label("메일 첨부 서식").select_option(index=1)
    expect(launch).to_be_enabled()
    passed("Fresh login, quick start, visible desktop/mobile action, duplicate recipient correction and attachment recovery.")
    dialog.get_by_role("radio", name="AI 한 쪽 작성").check()
    expect(launch).to_be_in_viewport(ratio=1)
    btn(dialog, "취합 시작").click()
    consent = page.get_by_role("dialog", name="AI로 보낼 자료 확인", exact=True)
    expect(consent).to_be_visible(timeout=60000)
    expect(tally).to_have_count(0)
    expect(consent.get_by_role("checkbox")).to_have_count(0)
    expect(consent).to_contain_text("본문·표 텍스트 전체")
    expect(consent.get_by_label("보고 지침", exact=True)).to_have_value("")
    expect(btn(consent, "동의하고 AI 작성")).to_be_enabled()
    shot("start-settings")
    page.set_viewport_size({"width": 390, "height": 844})
    expect(btn(consent, "동의하고 AI 작성")).to_be_in_viewport(ratio=1)
    assert consent.evaluate("el => el.scrollWidth <= el.clientWidth")
    shot("start-settings-mobile")
    page.set_viewport_size({"width": 1366, "height": 768})
    assert not (provider.calls if live else provider.inputs)
    # Hold only the first response so a fast local mailbox cannot skip the loading state.
    held_check = []
    page.route("**/check", lambda route: held_check.append(route), times=1)
    btn(consent, "동의하고 AI 작성" if live else "자동 집계만 사용").click()
    expect(consent).not_to_be_visible()
    expect(board.locator(".collection-loading")).to_contain_text("기존 회신 확인 중")
    expect(board.locator(".collection-row")).to_have_count(0)
    expect(board).not_to_contain_text("미제출 47")
    shot("start-checking")
    assert len(held_check) == 1
    held_check[0].continue_()
    preferences = page.get_by_role("dialog", name="보고 지침", exact=True)
    expect(tally).to_have_text("15/47", timeout=120000)
    expect(board.locator(".collection-mail")).to_contain_text("마지막 확인")
    passed("Sent request supplied title, HWPX, deadline and all recipients. Existing replies loaded without a manual check.")
    if not live:
        assert not provider.inputs
        passed("Opening AI settings and closing without consent sent no documents to the model.")
    _expand_links(board)
    btn(board, "전체 링크 복사").click()
    expect(board.locator(".collection-notice")).to_contain_text("링크")
    pairs = page.evaluate("navigator.clipboard.readText()").splitlines()
    links = dict(line.split("\t", 1) for line in pairs)
    assert list(links) == [x[0] for x in AGENCIES] and len(set(links.values())) == 47
    board.locator(".collection-links summary").click()
    first, initial = snapshot("02-first-15", peek=True)
    compilation(first, initial, "02-submissions-15")
    page.set_viewport_size({"width": 1366, "height": 768})
    shot("01-board-15")
    passed("15 of 47 synthetic agencies submitted 405 people. The board and the first one-page report agree.")

    changed = first
    if not live:
        report_action("보고 지침").click()
        preferences.get_by_label("보고 지침", exact=True).fill(instruction)
        btn(preferences, "지침 저장").click()
        expect(preferences).not_to_be_visible()
        changed = ready(first)
    deliver(15, 29)
    scan()
    first_guest(29)
    for i in (30, 31):
        guest, frame = join(links[AGENCIES[i][0]])
        enter_name(guest, frame, AGENCIES[i][0])
        page.bring_to_front()
        expect(board.locator(".collection-row").filter(has_text=AGENCIES[i][0])).to_contain_text("작성 중")
        guest.context.close()
    states = board.get_by_label("상태별 보기")
    expect(states).to_contain_text("작성 중 2")
    expect(states).to_contain_text("미제출 15")
    second, _ = snapshot("04-report-30", changed, "미제출 15곳", "작성 중 2곳", peek=True)
    btn(board, "미반영·보완 17곳").click()
    expect(board.locator(".collection-row>strong")).to_have_text([n for n, _ in AGENCIES[30:]])
    assert board.locator(".collection-heading").evaluate(
        "head => head.getBoundingClientRect().bottom <= head.parentNode.nextElementSibling.getBoundingClientRect().top + 1"
    )
    shot("03-attention-17")
    scope = [name for name, _ in AGENCIES[30:]]
    _expand_links(board)
    btn(board, "기관명 복사").click()
    notice = board.locator(".collection-notice")
    expect(notice).to_contain_text("17곳")
    expect(notice).to_be_in_viewport(ratio=1)
    assert page.evaluate("navigator.clipboard.readText()").splitlines() == scope
    btn(board, "17곳 링크 복사").click()
    expect(notice).to_contain_text("17개")
    selected = page.evaluate("navigator.clipboard.readText()").splitlines()
    assert selected == [name + "\t" + links[name] for name in scope]
    shot("03-copy-17")
    states.select_option(label="미제출 15")
    btn(board, "15곳 링크 복사").click()
    expect(notice).to_contain_text("15개")
    assert page.evaluate("navigator.clipboard.readText()").splitlines() == [n + "\t" + links[n] for n in scope[2:]]
    search = board.get_by_label("기관명 검색")
    search.fill(" " + scope[-1] + " ")
    expect(board.locator(".collection-row")).to_have_count(1)
    btn(board, "1곳 링크 복사").click()
    expect(notice).to_contain_text("1개")
    assert page.evaluate("navigator.clipboard.readText()") == scope[-1] + "\t" + links[scope[-1]]
    shot("03-find")
    search.fill(A)
    expect(btn(board, "기관명 복사")).to_be_disabled()
    btn(board, "전체 기관 보기").click()
    expect(search).to_have_value("")
    expect(board.locator(".collection-row")).to_have_count(47)
    passed("Clipboard matched only 17 attention names/links, 15 missing links and one search hit. Reset restored all 47.")
    btn(board, "전체 47").click()
    # Compare the default dashboard with no disclosures left open by earlier checks.
    page.set_viewport_size({"width": 1366, "height": 768})
    btn(board, "취합 목록").click()
    dialog.locator(".collection-job").filter(has_text=TITLE).click()
    expect(btn(card, "한 쪽 보고서 열기")).to_be_in_viewport(ratio=1)
    expect(btn(board, "미반영·보완 17곳")).to_be_in_viewport(ratio=1)
    expect(board.locator(".collection-controls details[open], .collection-results details[open]")).to_have_count(0)
    shot("03-board-30")
    # Count visible, unoccluded controls on a fresh dashboard, including disclosures.
    actions = board.locator("button,summary,select").evaluate_all("""xs => xs.filter(b=>{
        const r=b.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
        return r.width && r.height && b.contains(document.elementFromPoint(x,y));
    }).map(b=>b.tagName==="SELECT"?b.getAttribute("aria-label"):b.innerText.trim())""")
    (out / "actions.json").write_text(json.dumps(actions, ensure_ascii=False, indent=2))
    page.set_viewport_size({"width": 390, "height": 844})
    card.scroll_into_view_if_needed()
    assert card.evaluate("e => e.scrollWidth<=e.clientWidth")
    shot("03-board-30-mobile")
    btn(board, "미반영·보완 17곳").click()
    _expand_links(board)
    expect(btn(board, "17곳 링크 복사")).to_be_in_viewport(ratio=1)
    assert board.evaluate("e => e.scrollWidth<=e.clientWidth")
    first_row = board.locator(".collection-row").first
    expect(first_row).to_contain_text(AGENCIES[30][0])
    assert first_row.evaluate(
        "e => e.getBoundingClientRect().top >= e.previousElementSibling.getBoundingClientRect().bottom - 1"
    )
    shot("03-attention-mobile")
    page.set_viewport_size({"width": 1366, "height": 768})
    btn(board, "취합 목록").click()
    expect(btn(dialog, "한 쪽 보고서 열기")).to_be_visible()
    shot("03-list-30")
    btn(dialog, "미반영·보완 17곳").click()
    expect(board.locator(".collection-row")).to_have_count(17)
    for _ in range(3):
        close_and_reopen()
    passed("Two drafts and 15 missing in one filter. Closed the manager page three times and opened the one-page 1,035 report in two clicks.")
    passed("The current one-page reader opened review in one click, without returning to the board.")
    overview = ("민원 창구를 계속 운영하면서 보충교육에 참여할 수 있도록 지원할 기관을 선정하기 위한 조사"
                if FIELD_NOTES else "현장 교육 운영 현황을 파악하기 위한 기관별 실적 조사")
    # The result can lead the page. Edit the actual overview regardless of
    # the section order or display caption selected for this assignment.
    overview_key = review.locator('.report-line[data-line^="overview"]').first.get_attribute("data-line")
    assert overview_key
    line(overview_key).locator("textarea").fill(overview)
    if line(overview_key).locator(".report-warning").is_visible():
        btn(line(overview_key), "수정값 유지").click()
    edited_markers = (overview,)
    if not live:
        metrics = line("metrics").locator("textarea")
        managed = "기관별 제출 기준 " + metrics.input_value()
        assert "1035명" in _compact(managed)
        metrics.fill(managed)
        edited_markers += (managed,)
    shot("05-edit-30")
    btn(review, "수정 저장").click()
    expect(review).not_to_be_visible()
    edited, signed = snapshot("06-edited-30", second, *edited_markers, peek=True)
    btn(card, "보고서 검토").click()
    btn(review, "현재 버전 확정").click()
    expect(review).not_to_be_visible()
    expect(card.locator("strong")).to_contain_text("확정")
    assert ready() == edited
    preferences = page.get_by_role("dialog", name="보고 지침", exact=True)
    report_action("보고 지침").click()
    expect(preferences.get_by_label("보고 지침", exact=True)).to_have_value(instruction)
    btn(preferences, "지침 닫기").click()
    passed("30 of 47 now cover 1,035 people. Report instructions persisted after reload.")
    compilation(edited, signed, "07-submissions-30", peek=True)
    shot("07-confirmed-30")
    passed("Edited and confirmed the revised one-page version at 30 agencies.")

    deliver(30, 47)
    scan()
    pending_source = edited
    if not live:
        settled(card, prior=edited)
        expect(card).to_have_attribute("data-status", "review")
        expect(card.locator("strong")).to_contain_text("검토 필요")
        expect(card.locator(".report-warning")).to_be_visible()
        expect(btn(card, "한 쪽 보고서 열기")).to_have_count(0)
        shot("08-review-needed")
        btn(card, "보고서 검토").click()
        expect(line(overview_key).locator("textarea")).to_have_value(overview)
        expect(line("metrics").locator("textarea")).to_have_value(managed)
        expect(review.locator(".report-proposal")).to_have_count(1)
        proposal = line("metrics").locator(".report-proposal")
        expect(proposal).to_contain_text(re.compile("2,?021명"))
        expect(btn(review, "현재 버전 확정")).to_have_count(0)
        proposal.scroll_into_view_if_needed()
        shot("08-proposal-47")
        pending_source = card.get_attribute("data-source")
        btn(proposal, "변경안 채택").click()
        expect(review).not_to_be_visible()
        passed("Only the user-edited total conflicted on arrival 47. Accepted the proposed update.")
    latest, closed = snapshot("09-accepted-47", pending_source, overview, peek=True)
    expect(card.locator(".report-warning")).to_have_count(0)
    compare([], "09-added")
    shot("09-board-47")
    initial_book = compilation(latest, closed, "09-submissions-47")
    assert files[closed.name]["people"] == 2021
    assert files[closed.name]["source_hashes"][0] == sha256(docs["0"]).hexdigest()
    assert files[closed.name]["generation"] == 47
    passed("At 47 agencies, 2,021 people appeared while the user-edited overview survived.")

    # The first late correction omits the required value. Retain its own
    # submission for review without replacing either published result.
    row = board.locator(".collection-row").filter(has_text=A)
    call_count = len(provider.calls) if live else 0
    reply(201, 0, "blank", correction=True)
    scan()
    expect(row).to_contain_text("보완 필요 · 이전본 반영 중")
    assert editions(A) == 2
    prior = closed
    latest, closed = snapshot("09-kept-47", latest, overview, "이전본 반영 중", A, "20명", peek=True)
    held = "".join(files[closed.name]["text"])
    assert re.search("보완|확인", held) and re.search("누락|미기재|필수|공란|빈칸", held), held
    assert files[closed.name]["source_hashes"] == files[prior.name]["source_hashes"]
    assert not live or len(provider.calls) == call_count
    row.scroll_into_view_if_needed()
    expect(board.locator(".collection-held")).to_contain_text(A)
    btn(board, "미반영·보완 1곳").click()
    expect(board.locator(".collection-row")).to_have_count(1)
    shot("09-incomplete-47")
    compare([], "09-blank-comparison")
    btn(board, "전체 47").click()
    kept = compilation(latest, closed, "09-kept-submissions-47")
    assert kept.read_bytes() == initial_book.read_bytes()
    passed("A blank correction was recorded. Report status updated locally. The 20-person original and book stayed byte-identical.")

    corrections = [25, 28] if "fix-28" in docs else [25]
    for number, count in enumerate(corrections, start=1):
        previous_time = row.locator(".collection-when").inner_text()
        if count == 25:
            btn(row, "보완 확인").click()
            btn(page.locator(".collection-detail"), "이전 반영본 열기").click()
            expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
            expect(reader).to_contain_text("현재 반영본")
            _rendered(reader.frame_locator("iframe"), "교육 20명")
        reply(201 + number, 0, f"fix-{count}", correction=True)
        applied[0] = count
        # Let the real background poller discover the correction, without
        # pressing the manual check button or reloading the dashboard.
        interrupt = not live and count == 25
        with _interrupt_layout(interrupt) as rendering:
            _worker(worker, loop, interval=2)
            try:
                expect(row.locator(".collection-when")).not_to_have_text(previous_time, timeout=120000)
                expect(row.locator(".collection-state")).to_have_text("반영 완료", timeout=120000)
            finally:
                _worker(worker, loop)
            if count == 25:
                expect(reader).to_contain_text("이전 제출본")
                _rendered(reader.frame_locator("iframe"), "교육 20명")
                shot("10-kept-open")
                btn(reader, "제출본 닫기").click()
                btn(page.locator(".collection-detail"), "상세 닫기").click()
                passed("An open 20-person source kept its text and changed from current to previous when 25 arrived.")
            if interrupt:
                expect(card.locator(".report-update")).to_contain_text("1곳 반영 대기")
                expect(btn(card, "한 쪽 보고서 열기")).to_have_count(0)
                shot("10-pending")
                btn(board, "취합 목록").click()
                expect(btn(dialog, "보고서 갱신 중")).to_be_visible()
                expect(btn(dialog, "한 쪽 보고서 열기")).to_have_count(0)
                expect(dialog.locator(".collection-headline")).to_have_count(0)
                shot("10-stale-same-count")
                btn(dialog, "보고서 갱신 중").click()
                expect(card).to_have_attribute("data-status", "pending")
                # The worker debounces incoming submissions. Hold the stub until
                # this generation actually reaches layout, even on a fast UI.
                assert rendering.wait(90), "report worker did not start layout"
        if interrupt:
            recovery = card.locator(".report-recovery")
            expect(recovery).to_be_visible(timeout=30000)
            expect(btn(card, "이전 보고서 열기")).to_be_visible()
            shot("10-recovering")
            expect(recovery).to_have_attribute("data-state", "recovered", timeout=publication_timeout)
            expect(recovery).to_contain_text("자동 복구 완료")
            shot("10-recovered")
            passed("A one-off layout failure recovered automatically with no new receipt or retry click.")
        assert editions(A) == 2 + number
        expect(tally).to_have_text("47/47")
        shot(f"10-auto-{count}")
        passed(f"Automatic mail check applied {count} without a manual check. Still 47 agencies.")
        latest, corrected = snapshot(f"10-mail-{count}", latest, overview, peek=True)
        expect(card.locator(".report-update, [role=alert]")).to_have_count(0)
        expect(board.locator(".collection-held")).to_have_count(0)
        compare([A], f"10-compared-{count}")
        changed_only(closed, corrected, 0)
        assert files[corrected.name]["source_hashes"][0] == sha256(docs[f"fix-{count}"]).hexdigest()
        compilation(latest, corrected, f"10-submissions-{count}")
        closed = corrected
    reply(204, 0, "0")
    scan()
    assert ready() == latest and editions(A) == 2 + len(corrections)
    passed("Only one applied edition changed per correction. Late 20 stayed historical.")

    update_nuri(links[B], latest, files[closed.name]["generation"])
    revised, final = snapshot("11-current-47", latest, overview, peek=True)
    total = 2021 + (corrections[-1] - 20) + (26 - 21)
    assert files[final.name]["people"] == total
    final_report = files[final.name]
    text = _compact("".join(final_report["text"]))
    revised_people = total - 2021
    if final_report["tables"]:
        table, = final_report["tables"]
        assert [[_compact(cell) for cell in row] for row in table] == [
            ["구분", "직전확정본", "현재", "증감"],
            ["기존30곳", "1035명", f"{1035 + revised_people}명", f"+{revised_people}명"],
            ["추가17곳", "—", "986명", "+986명"],
            ["합계", "1035명", f"{total}명", f"+{total - 1035}명"],
        ], table
    else:
        # A compact single-page fallback must still attribute the entire change.
        for value in (f"{total-1035}명 증가", "추가 제출 17곳 986명 증가", f"정정 2곳 {revised_people}명 증가"):
            assert _compact(value) in text, value
    for value in (f"{A} 20명 → {corrections[-1]}명", f"{B} 21명 → 26명"):
        assert _compact(value) in text, value
    changed_only(closed, final, 1)
    passed(
        f"Mail and coauthor receipts of 21 shared one edition. A guest revision to 26 brought 47 agencies to {total:,}."
    )

    reopen()
    assert ready() == revised
    compare([A, B], "11-comparison")
    card.locator(".report-comparison summary").click()
    btn(card, "직전 확정본 열기").click()
    expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
    _rendered(reader.frame_locator("iframe"), "1,035명")
    expect(reader.frame_locator("iframe").locator("#pages .page")).to_have_count(1)
    expect(reader).to_contain_text("이전 확정본을 보고 있습니다")
    expect(btn(reader, "수정·확정")).to_have_count(0)
    shot("11-previous")
    btn(reader, "최신 보고서 열기").click()
    expect(reader.locator(".collection-old-report")).to_have_count(0)
    expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
    _rendered(reader.frame_locator("iframe"), f"{total:,}명")
    expect(btn(reader, "수정·확정")).to_be_visible()
    expect(reader).not_to_contain_text("이전본 반영 중")
    expect(reader.frame_locator("iframe").locator("#pages .page")).to_have_count(1)
    shot("11-return-to-current")
    btn(reader, "보고서 닫기").click()
    card.locator(".report-comparison summary").click()
    passed("Compared 17 added, two replaced and zero excluded against the preceding confirmation. Opened the 1,035-person original.")
    btn(card, "보고서 검토").click()
    expect(line(overview_key).locator("textarea")).to_have_value(overview)
    if final_report["tables"]:
        grid = review.get_by_role("table", name="직전 확정본 대비 증감")
        expect(grid).to_be_visible()
        assert [tr.locator("th,td").all_text_contents() for tr in grid.locator("tr").all()] == table
        grid.scroll_into_view_if_needed()
        shot("11-review-table")
    review.get_by_text("반영 근거 47곳", exact=True).click()
    evidence = review.locator(".report-evidence:visible>li").filter(has_text=A)
    expect(evidence).to_have_count(1)
    btn(evidence, "원문 열기").click()
    expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
    _rendered(reader.frame_locator("iframe"), f"교육 {corrections[-1]}명")
    expect(reader).to_contain_text("현재 반영본")
    shot("12-current-evidence")
    original = download(btn(reader, "HWPX 다운로드"), "12-current-evidence")
    source_hash = sha256(original.read_bytes()).hexdigest()
    assert original.read_bytes() == docs[f"fix-{corrections[-1]}"]
    assert source_hash == files[final.name]["source_hashes"][0]
    btn(reader, "제출본 닫기").click()
    review.get_by_text("반영 근거 47곳", exact=True).click()
    review.get_by_text("확정 이력 1건", exact=True).click()
    archived = review.locator(".report-confirmed>li")
    prior = preview(btn(archived, "확정본 열기"), "13-confirmed-as-saved", edited_markers)
    assert prior.read_bytes() == signed.read_bytes()
    files[prior.name] = files[signed.name]
    archived.get_by_text("확정 당시 근거 30곳", exact=True).click()
    btn(archived.locator(".report-evidence>li").filter(has_text=A), "원문 열기").click()
    expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
    _rendered(reader.frame_locator("iframe"), "교육 20명")
    old = download(btn(reader, "HWPX 다운로드"), "13-confirmed-evidence")
    expect(reader).to_contain_text("이전 제출본")
    assert download_names["12-current-evidence"] != download_names["13-confirmed-evidence"]
    shot("13-confirmed-evidence")
    old_hash = sha256(old.read_bytes()).hexdigest()
    assert old.read_bytes() == docs["0"] and old_hash == files[signed.name]["source_hashes"][0]
    btn(reader, "제출본 닫기").click()
    btn(review, "검토 닫기").click()
    passed(
        f"Reopened the exact {corrections[-1]}-person source, then retrieved the confirmed 30-agency report and 20-person source byte-for-byte."
    )

    book = compilation(revised, final, "14-submissions-47", peek=True)
    checked = books[book.name]
    passed(
        "Every compiled book and report shared the current ordered editions, generation and cut-off time."
    )

    # Surface a rejected merge instead of timing out waiting for a file
    # that the browser cannot download after an unsuccessful response.
    with page.expect_download(timeout=90000) as covered_download:
        with page.expect_response(
            lambda r: r.url.endswith(f"/report/{revised}/download"), timeout=90000
        ) as response:
            report_action("보고서 포함 전체취합본 받기").click()
        assert response.value.ok, response.value.status
    covered_file = out / "14-with-report-48.hwpx"
    covered_download.value.save_as(covered_file)
    assert covered_file.read_bytes() == response.value.body()
    covered = _covered(assets, covered_file, files[final.name], checked)
    passed(
        "The report plus originals downloaded as 48 pages. The full first page, all 47 tables and the HTTPS response matched."
    )

    if not live:
        btn(board, "마감 점검").click()
        final_check = page.get_by_role("dialog",name="마감 전 확인",exact=True)
        expect(final_check).to_contain_text("47/47곳")
        expect(final_check).to_contain_text("추가 17곳 · 변경 2곳")
        shot("15-before-close")
        btn(final_check,"확정하고 마감").click()
        expect(final_check).not_to_be_visible()
        expect(btn(board,"취합 재개")).to_be_visible()
        expect(btn(board,"미제출 재안내")).to_have_count(0)
        expect(btn(board,"메일 확인")).to_have_count(0)
        shot("16-closed")
        sealed = preview(btn(card,"한 쪽 보고서 열기"),"16-final-as-saved", [overview])
        assert sealed.read_bytes()==final.read_bytes()
        btn(board,"취합 재개").click()
        btn(page,"다시 제출받기").click()
        expect(btn(board,"메일 확인")).to_be_visible()
        passed("Closed with 47 applied, reopened the exact final report, resumed mail and submission.")
        # A lasting outage must stop, leave the last success accessible and
        # explain what failed. Do not shorten the service's retry schedule.
        with patch("galpi.collection_report.render", return_value={"error": "layout"}) as broken:
            report_action("보고 지침").click()
            preferences.get_by_label("보고 지침", exact=True).fill("제출 현황 중심")
            btn(preferences, "지침 저장").click()
            expect(preferences).not_to_be_visible()
            recovery = card.locator(".report-recovery")
            expect(recovery).to_have_attribute("data-state", "stopped", timeout=90000)
            expect(card).to_have_attribute("data-status", "failed")
            expect(card).to_have_attribute("data-source", revised)
            expect(card.get_by_role("alert")).to_contain_text("온편집")
            expect(card.locator(".report-update")).to_contain_text("이전 보고서 유지")
            expect(btn(card, "이전 보고서 열기")).to_be_visible()
            expect(btn(card, "한 쪽 보고서 열기")).to_have_count(0)
            recovery.locator("summary").click()
            expect(recovery.locator("li")).to_have_count(3)
            assert broken.call_count == 3
            card.scroll_into_view_if_needed()
            shot("14-recovery-stopped")
            passed("A persistent failure stopped after two automatic retries and retained the last success.")

    # Independently reopen the file from disk in the standard editor.
    page.set_viewport_size({"width": 1640, "height": 1360})
    page.goto(host + "/", wait_until="domcontentloaded")
    btn(page, "첨부").click()
    btn(page, "한글 문서 열기").click()
    with page.expect_file_chooser() as choose:
        page.get_by_role("dialog", name="불러오기", exact=True).get_by_text("이 기기에서", exact=True).click()
    choose.value.set_files(final)
    frame = page.frame_locator('iframe[title="온편집"]')
    _rendered(frame, overview)
    expect(frame.locator("#pages .page")).to_have_count(1)
    displayed = frame.locator("#pages .page svg").first
    expect(displayed).to_contain_text(re.compile(r"\s*,?\s*".join(str(total)) + r"\s*명"))
    full_sheet(frame, "15-reopened-one-page")
    passed(
        f"Opened the current download through Onedit's file picker. It rendered one page with the user sentence and {total:,}."
    )
    assert not site.recorders[1].inputs
    if live:
        completed = [r for r in provider.calls if r["status"] == "completed"]
        assert {r["stage"] for r in completed} == {"read", "draft", "format"}
        assert {k for r in completed if r["stage"] == "read" for k in r["documents"]} == {
            f"A{i}" for i in range(1, 48)
        }
        drafts = [r for r in completed if r["stage"] == "draft"]
        assert {15, 30, 47} <= {r["applied"] for r in drafts}
        assert all(r["prior"] for r in drafts if r["applied"] == 47)
    else:
        assert not provider.inputs
    assert (site.work.state.store.root / ".galpi-primary").is_file()
    assert not retries
    results = dict(
        browser=browser.version,
        onedit=json.loads((out / "dist/onedit.json").read_bytes())["version"],
        database="isolated PostgreSQL",
        transport="local HTTPS OAuth and Mail fixture",
        reopening_seconds=timings,
        trial_files=bool(os.getenv("GALPI_SYNTHETIC_WORKS_FIXTURES")),
        fixture_sha256={key: sha256(docs[key]).hexdigest() for key in TRIAL_HASHES if key in docs},
        model_requests=len(provider.calls) if live else 0,
        models=sorted({call["model"] for call in provider.calls}) if live else [],
        instruction=instruction,
        field_notes=FIELD_NOTES,
        targets=len(AGENCIES),
        checks=checks,
        retries=retries,
        reports=files,
        compilations=books,
        downloads_sha256={name: data["sha256"] for name, data in (files | books).items()}
        | {
            original.name: source_hash,
            old.name: old_hash,
            covered_file.name: covered["sha256"],
        },
        with_report=covered,
        compilation=checked,
        template_sha256=sha256(docs["request"]).hexdigest(),
    )
    (out / "collection-report.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")


def verify_downloads(out):
    """Replay the live synthetic run offline, with no account or model configuration."""
    from galpi.collection_analysis import analyze
    from galpi.onedit.assets import Config
    from galpi_collection_report_samples import cases, long_evidence

    _, assets = Config("https://galpi.test", "https://editor.test").assets()
    audit = json.loads((out / "checks.json").read_bytes())
    # Legacy fixtures explicitly asked to feature one named agency. For a
    # general instruction, full-source coverage and editorial selection are
    # separate checks: a one-page brief need not print every condition.
    general = (out / "instruction.txt").exists()
    coverage = out / "coverage.json"
    long = False
    if coverage.exists():
        records = json.loads(coverage.read_bytes())
        long = any(r["evidence"] for r in records)
        assert len(records) == 48
        assert {(r["agency"], r["corrected"]) for r in records} == {
            *((f"A{i}", False) for i in range(1, 48)), ("A1", True)
        }
        for r in records:
            i = int(r["agency"][1:]) - 1
            key = "corrected" if r["corrected"] else str(i)
            raw = (out / "originals" / (key + ".hwpx")).read_bytes()
            assert r["sha256"] == sha256(raw).hexdigest()
            paragraphs = analyze(raw)["body"]
            assert isinstance(paragraphs, list)
            body = "\n".join(paragraphs)
            assert sha256(body.encode()).hexdigest() == r["input_sha256"]
            assert r["matched"] == r["runs"] > 0
            if long:
                evidence = long_evidence(i, r["corrected"])
                assert tuple(r["evidence"]) == evidence and r["in_input"] == [True, True]
                assert all(_compact(w) in _compact(r["summary"]) for w in evidence)
    expected = ("01-interim", "02-full", "03-edited", "04-corrected")
    for name, check in zip(expected, audit["reports"], strict=True):
        n = 30 if name == "01-interim" else 47
        rows = cases(name == "04-corrected")[:n]
        top = max(rows, key=lambda r: r.hours)
        count, hours = sum(r.count for r in rows), sum(r.hours for r in rows)
        markers = [f"{count}건", f"{hours}시간", top.name, f"{top.hours}시간"]
        if n < 47:
            markers.append("중간")
        if long and not general:
            markers.extend(long_evidence(0, name == "04-corrected"))
        if name in expected[2:]:
            markers.append("민원인의 재방문과 담당자의 반복 확인을 줄인 사례를 중심으로 확대 조건 검토")
        result = _inspect(assets, out / (name + ".hwpx"), markers)
        text = _compact("".join(result["text"]))
        if long and name == "04-corrected":
            assert all(_compact(w) not in text for w in long_evidence(0))
        if general:
            selected = [r for r in rows if _compact(r.name) in text]
            print("named agencies", [r.name for r in selected],
                  "exact project names", [r.case for r in selected if _compact(r.case) in text])
        assert name == check["name"] and check["applied"] == check["ai_sources"] == n
        assert result["sha256"] == check["sha256"] and check["method"] == "policy-report"
        assert check["count"] == count and check["hours"] == hours
        print(name, n, count, hours, top.name, result["pages"], result["sha256"])


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=verify_downloads.__doc__)
    parser.add_argument("--verify-downloads", type=Path, required=True)
    verify_downloads(parser.parse_args().verify_downloads)
