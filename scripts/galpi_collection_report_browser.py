"""--open --collection-report: 47 synthetic agencies and one-page reports in real Onedit."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
import time
from typing import Any
from zipfile import ZipFile

from defusedxml import ElementTree as ET
from playwright.sync_api import expect

from galpi_collection_browser import _document, _editor, _rendered
from galpi_collection_mail_browser import MANAGER, TITLE, _page, _worker
from galpi_collection_review_browser import HEADER, LABEL, _REOPEN, _SEED, _cell, _native, _readback
from galpi_panel_browser import btn
from galpi_works_browser import A, AGENCIES, REQUEST, _member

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
// A justified line can end with an invisible space. Its advance is rounded
// separately from x. Measure the last printed character as well.
const printedRight=r=>r.x+(/ $/.test(r.text) ? r.charX[Array.from(r.text.trimEnd()).length] : r.w);
console.log(JSON.stringify({pages,svg,bottom:Math.max(...runs.map(r=>r.y+r.h)),
    printedRight:Math.max(...runs.map(printedRight)),
    left:Math.min(...runs.map(r=>r.x)),right:Math.max(...runs.map(r=>r.x+r.w)),top:Math.min(...runs.map(r=>r.y))}));
doc.free();
"""


def _samples(assets):
    rows = [("request", "", "", False)]
    rows.extend((str(i), name, f"교육 {20 + i}명", False) for i, (name, _) in enumerate(AGENCIES[:31]))
    return _native(
        assets,
        _SEED,
        json.dumps(dict(title=HEADER, label=LABEL, items=rows)).encode(),
        [key for key, *_ in rows],
    )


def _compact(value):
    return "".join(value.split()).replace(",", "")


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
    )


def _covered(assets, path, report, submissions):
    """One page of report followed by the very same 31 tables and originals, in order."""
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
            expected = "".join(report["text"])
            assert "1090명" in _compact(expected)
        else:
            agency, value = submissions["contents"][i - 1]
            cells = ["기관명", agency, LABEL, value, "비고 (선택)", ""]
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
    )


def verify_collection_report(browser, host, code, site, out):
    expect.set_options(timeout=30000)
    assets = site.work.state.onedit.assets
    docs = _samples(assets)
    (out / "교육실적-서식.hwpx").write_bytes(docs["request"])
    lab = site.works_lab
    worker = site.work.state.collection_mail
    _worker(worker, worker.task.get_loop())  # Control mail batches. Leave reporting running throughout.
    start = datetime(2026, 12, 21, tzinfo=timezone.utc)
    lab.add(REQUEST, start, TITLE, docs["request"], recipients=AGENCIES)
    page = _member(browser, host, code, *MANAGER)
    dialog = page.get_by_role("dialog", name="자료 취합", exact=True)
    board = page.locator(".collection-board")
    tally = board.locator(".collection-total")
    card = board.locator(".collection-report")
    reader = page.locator(".collection-reader")
    review = page.get_by_role("dialog", name="보고서 검토", exact=True)
    checks, files = [], {}
    applied = {}

    def passed(label):
        print("PASS", label, flush=True)
        checks.append(label)

    def shot(label, active=page):
        visible = active.evaluate("""() => JSON.stringify([document.body.innerText,
          localStorage,sessionStorage,document.cookie])""")
        assert not any(value in visible for value in (lab.secret, *lab.access, *lab.refresh, *lab.files))
        active.screenshot(path=out / (label + ".png"))

    def deliver(begin, end):
        for i in range(begin, end):
            lab.add(
                100 + i,
                start + timedelta(minutes=100 + i),
                "Re: " + TITLE,
                docs[str(i)],
                author=AGENCIES[i],
                thread=REQUEST,
            )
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
        captured.value.save_as(dest)
        return dest

    def update_garam(url):
        row = board.locator(".collection-row").filter(has_text=A)
        detail = page.locator(".collection-detail")
        btn(row, "상세").click()
        btn(detail, "작성본으로 보완").click()
        btn(page.locator(".collection-mail-draft"), "작성본에 적용").click()
        expect(page.locator(".collection-mail-draft")).not_to_be_visible()
        if detail.is_visible():
            btn(detail, "상세 닫기").click()
        # The successful revision and background publication cannot depend on dashboard polling.
        page.goto("about:blank")
        guest = _page(browser)
        guest.goto(url, wait_until="domcontentloaded")
        guest.get_by_label("이름", exact=True).fill("나래")
        btn(guest, "참여하기").click()
        frame = _editor(guest)
        _rendered(frame, "교육 20명")
        _cell(guest, frame)
        guest.keyboard.insert_text("교육 25명")
        _rendered(frame, "교육 25명")
        expect(guest.locator(".guest-editor .editor-status")).to_contain_text("동기화됨")
        btn(guest, "수정 제출").click()
        expect(guest.locator(".submission-status")).to_contain_text("제출 완료")
        shot("10-guest-revision", guest)
        guest.context.close()
        page.bring_to_front()
        applied[0] = 25
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            with site.db() as db:
                current = db.execute(
                    """SELECT state FROM collection_report_runs WHERE job=(
                       SELECT id FROM hwpx_collections WHERE title=?)""",
                    (TITLE,),
                ).fetchone()
            if current and current[0] != "pending":
                break
            time.sleep(0.5)
        assert current and current[0] == "ready", current[0] if current else "no report"
        reopen()
        expect(row).to_contain_text("공동편집")

    def ready(prior=None):
        expect(card).to_be_visible(timeout=60000)
        if prior:
            expect(card).not_to_have_attribute("data-source", prior, timeout=120000)
        expect(card).to_have_attribute("data-status", re.compile(r"ready|failed|review"), timeout=120000)
        assert card.get_attribute("data-status") == "ready", card.inner_text()
        expect(card).to_contain_text(f"{len(applied)}/47곳 반영 · 1쪽")
        expect(card).to_contain_text("기준")
        return card.get_attribute("data-source")

    def full_sheet(frame, label):
        # Change the editor's viewing scale only. Never adjust the document or crop screenshots.
        frame.locator("#status-fit-page").click()
        expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "page")
        expect(frame.locator("#pages .page")).to_be_in_viewport(ratio=1)
        shot(label)

    def preview(trigger, label, markers):
        page.set_viewport_size({"width": 1160, "height": 1480})
        trigger.click()
        expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
        frame = reader.frame_locator('iframe[title="온편집 한 쪽 보고서"]')
        expect(frame.locator("#pages .page")).to_have_count(1)
        for value in markers:
            _rendered(frame, value)
        full_sheet(frame, label)
        path = download(btn(reader, "HWPX 다운로드"), label)
        btn(reader, "보고서 닫기").click()
        page.set_viewport_size({"width": 1360, "height": 980})
        return path

    def snapshot(label, prior=None, *markers, peek=False):
        source = ready(prior)
        amount = sum(applied.values())
        if peek:
            path = preview(btn(card, "한 쪽 보고서 열기"), label, ("중간결과", *markers))
        else:
            path = download(btn(card, "한 쪽 보고서 다운로드"), label)
        checked = _inspect(
            assets, path, (f"{amount}명", "중간결과", f"전체 47곳 중 {len(applied)}곳 반영", *markers)
        )
        assert checked["right"] <= checked["body_right"]
        checked["people"] = amount
        with site.db() as db:
            report = db.execute(
                """SELECT r.*,s.hash FROM collection_reports r JOIN sources s ON s.id=r.source
                                 WHERE r.source=?""",
                (source,),
            ).fetchone()
            assert report and report["hash"] == checked["sha256"] and report["pages"] == 1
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
                AGENCIES[i][0] for i in applied
            ]
        checked.update(
            agencies=len(manifest),
            version=report["version"],
            as_of=report["requested"],
            source_hashes=[entry["hash"] for entry in manifest],
        )
        files[path.name] = checked
        return source, path

    def line(key):
        return review.locator(f'.report-line[data-line="{key}"]')

    def reopen():
        page.goto(host + "/", wait_until="domcontentloaded")
        btn(page, "자료 취합").click()
        dialog.locator(".collection-job").filter(has_text=TITLE).click()
        expect(tally).to_have_text(f"{len(applied)}/47")
        ready()

    deliver(0, 15)
    with page.expect_popup() as popup:
        btn(dialog, "네이버웍스 연결").click()
    if not popup.value.is_closed():
        popup.value.wait_for_event("close", timeout=30000)
    expect(btn(dialog, "네이버웍스 재인증")).to_be_enabled()
    btn(dialog, "새 취합").click()
    btn(dialog, "요청 메일 선택").click()
    page.locator(".collection-sent").filter(has_text=TITLE).click()
    btn(dialog, "취합 시작").click()
    expect(tally).to_have_text("0/47", timeout=60000)
    preferences = page.get_by_role("dialog", name="보고 지침", exact=True)
    for enabled in (True, False):
        btn(card, "보고 지침").click()
        checkbox = preferences.get_by_role("checkbox", name="AI 분석으로 보고서 전체 작성")
        expect(checkbox).to_be_checked(checked=not enabled)
        checkbox.set_checked(enabled)
        btn(preferences, "지침 저장").click()
        expect(preferences).not_to_be_visible()
        expect(card).to_contain_text("첫 제출이 반영되면 " + ("AI" if enabled else "자동 집계"))
    assert not site.recorders[0].inputs
    passed("Manager enabled and revoked AI writing before the first receipt. No data sent.")
    btn(board, "전체 링크 복사").click()
    expect(board.locator(".collection-notice")).to_contain_text("링크")
    pairs = page.evaluate("navigator.clipboard.readText()").splitlines()
    links = dict(line.split("\t", 1) for line in pairs)
    assert list(links) == [x[0] for x in AGENCIES] and len(set(links.values())) == 47
    scan()
    first, _ = snapshot("02-first-15", peek=True)
    shot("01-board-15")
    passed("15 of 47 synthetic agencies submitted 405 people. The board and the first one-page report agree.")

    instruction = "교육 인원을 중심으로 작성해 주세요."
    btn(card, "보고 지침").click()
    preferences.get_by_label("보고 지침", exact=True).fill(instruction)
    btn(preferences, "지침 저장").click()
    expect(preferences).not_to_be_visible()
    changed = ready(first)
    deliver(15, 30)
    scan()
    second, _ = snapshot("04-report-30", changed, peek=True)
    shot("03-board-30")
    page.set_viewport_size({"width": 390, "height": 844})
    card.scroll_into_view_if_needed()
    assert card.evaluate("e => e.scrollWidth<=e.clientWidth")
    shot("03-board-30-mobile")
    page.set_viewport_size({"width": 1360, "height": 980})
    reopen()
    btn(card, "보고 지침").click()
    expect(preferences.get_by_label("보고 지침", exact=True)).to_have_value(instruction)
    btn(preferences, "지침 닫기").click()
    passed("30 of 47 now cover 1,035 people. Report instructions persisted after reload.")
    btn(card, "보고서 검토").click()
    overview = "현장 교육 운영 현황을 파악하기 위한 기관별 실적 조사"
    line("overview").locator("textarea").fill(overview)
    metrics = line("metrics").locator("textarea")
    managed = "기관별 제출 기준 " + metrics.input_value()
    assert "1035명" in _compact(managed)
    metrics.fill(managed)
    shot("05-edit-30")
    btn(review, "수정 저장").click()
    expect(review).not_to_be_visible()
    edited, signed = snapshot("06-edited-30", second, overview, managed, peek=True)
    btn(card, "보고서 검토").click()
    btn(review, "현재 판본 확정").click()
    expect(review).not_to_be_visible()
    expect(card.locator("strong")).to_contain_text("확정")
    assert ready() == edited
    shot("07-confirmed-30")
    passed(
        "Edited two sentences in the review dialog. Confirmed the revised one-page version at 30 agencies."
    )

    deliver(30, 31)
    scan()
    expect(card).to_have_attribute("data-status", "review", timeout=120000)
    expect(card.locator("strong")).to_contain_text("검토 필요")
    btn(card, "보고서 검토").click()
    expect(line("overview").locator("textarea")).to_have_value(overview)
    expect(metrics).to_have_value(managed)
    expect(review.locator(".report-proposal")).to_have_count(1)
    proposal = line("metrics").locator(".report-proposal")
    expect(proposal).to_contain_text(re.compile("1,?085명"))
    expect(btn(review, "현재 판본 확정")).to_have_count(0)
    proposal.scroll_into_view_if_needed()
    shot("08-proposal-31")
    pending_source = card.get_attribute("data-source")
    btn(proposal, "변경안 채택").click()
    expect(review).not_to_be_visible()
    latest, _ = snapshot("09-accepted-31", pending_source, overview, peek=True)
    passed(
        "Only the user-edited total conflicted on arrival 31. Accepted 1,085 while the custom overview survived."
    )

    update_garam(links[A])
    revised, final = snapshot("11-current-31", latest, overview, peek=True)
    assert files[final.name]["people"] == 1090
    assert files[final.name]["source_hashes"][0] != files["09-accepted-31.hwpx"]["source_hashes"][0]
    assert files[final.name]["source_hashes"][1:] == files["09-accepted-31.hwpx"]["source_hashes"][1:]
    passed(
        "The original guest link changed 20 to 25. The total rose to 1,090 across 31 agencies with one source replacement."
    )

    reopen()
    assert ready() == revised
    btn(card, "보고서 검토").click()
    expect(line("overview").locator("textarea")).to_have_value(overview)
    review.get_by_text("반영 근거 31곳", exact=True).click()
    evidence = review.locator(".report-evidence:visible>li").filter(has_text=A)
    expect(evidence).to_have_count(1)
    btn(evidence, "원문 열기").click()
    expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
    _rendered(reader.frame_locator("iframe"), "교육 25명")
    shot("12-current-evidence")
    original = download(btn(reader, "HWPX 다운로드"), "12-current-evidence")
    source_hash = sha256(original.read_bytes()).hexdigest()
    assert source_hash == files[final.name]["source_hashes"][0]
    btn(reader, "제출본 닫기").click()
    review.get_by_text("반영 근거 31곳", exact=True).click()
    review.get_by_text("확정 이력 1건", exact=True).click()
    archived = review.locator(".report-confirmed>li")
    prior = preview(btn(archived, "확정본 열기"), "13-confirmed-as-saved", (overview, managed))
    assert prior.read_bytes() == signed.read_bytes()
    files[prior.name] = files[signed.name]
    archived.get_by_text("확정 당시 근거 30곳", exact=True).click()
    btn(archived.locator(".report-evidence>li").filter(has_text=A), "원문 열기").click()
    expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
    _rendered(reader.frame_locator("iframe"), "교육 20명")
    old = download(btn(reader, "HWPX 다운로드"), "13-confirmed-evidence")
    old_hash = sha256(old.read_bytes()).hexdigest()
    assert old.read_bytes() == docs["0"] and old_hash == files[signed.name]["source_hashes"][0]
    btn(reader, "제출본 닫기").click()
    btn(review, "검토 닫기").click()
    passed(
        "Reopened the exact 25-person evidence, then retrieved the previously confirmed 30-agency file byte-for-byte."
    )

    aggregate = board.locator(".collection-aggregate")
    expect(aggregate).to_have_attribute("data-status", "ready", timeout=120000)
    book = download(btn(aggregate, "전체취합본 다운로드"), "14-submissions-31")
    _, _, [structure] = _document(out / "교육실적-서식.hwpx")
    checked = _readback(assets, book, {i: f"교육 {count}명" for i, count in applied.items()}, structure)
    with site.db() as db:
        current = db.execute(
            """SELECT s.hash,a.manifest,r.manifest FROM collection_results a
            JOIN collection_reports r ON r.job=a.job AND r.generation=a.generation
            JOIN sources s ON s.id=a.source WHERE r.source=?""",
            (revised,),
        ).fetchone()
        assert (
            current and current[0] == checked["sha256"] and json.loads(current[1]) == json.loads(current[2])
        )
    passed(
        "The 31-page compilation contains the same exact ordered submission editions as the single-page report."
    )

    with page.expect_response(
        lambda r: r.url.endswith(f"/report/{revised}/download"), timeout=90000
    ) as response:
        covered_file = download(btn(board, "보고서 포함 전체취합본 받기"), "14-with-report-32")
    assert response.value.ok and covered_file.read_bytes() == response.value.body()
    covered = _covered(assets, covered_file, files[final.name], checked)
    passed(
        "The report plus originals downloaded as 32 pages. The full first page, all 31 tables and the HTTPS response matched."
    )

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
    expect(frame.locator("#pages .page svg").first).to_contain_text(re.compile(r"1\s*,?\s*0\s*9\s*0\s*명"))
    full_sheet(frame, "15-reopened-one-page")
    passed(
        "Opened the current browser download through Onedit's file picker. It rendered one page with the user sentence and 1,090."
    )
    assert not any(model.inputs for model in site.recorders)
    assert (site.work.state.store.root / ".galpi-primary").is_file()
    results = dict(
        browser=browser.version,
        onedit=json.loads((out / "dist/onedit.json").read_bytes())["version"],
        database="isolated PostgreSQL",
        transport="local HTTPS OAuth and Mail fixture",
        model_requests=0,
        targets=len(AGENCIES),
        checks=checks,
        reports=files,
        downloads_sha256={name: data["sha256"] for name, data in files.items()}
        | {
            original.name: source_hash,
            old.name: old_hash,
            book.name: checked["sha256"],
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
        markers = [f"{count}건", f"{hours}시간", top.name, f"{top.hours}시간", "조사 개요",
                   "제출 현황", "주요 결과", "향후 조치"]
        if n < 47:
            markers.append("중간결과")
        if long:
            markers.extend(long_evidence(0, name == "04-corrected"))
        if name in expected[2:]:
            markers.append("민원인의 재방문과 담당자의 반복 확인을 줄인 사례를 중심으로 확대 조건 검토")
        result = _inspect(assets, out / (name + ".hwpx"), markers)
        if long and name == "04-corrected":
            assert all(_compact(w) not in _compact("".join(result["text"])) for w in long_evidence(0))
        assert name == check["name"] and check["applied"] == check["ai_sources"] == n
        assert result["sha256"] == check["sha256"] and check["method"] == "policy-report"
        assert check["count"] == count and check["hours"] == hours
        print(name, n, count, hours, top.name, result["pages"], result["sha256"])


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=verify_downloads.__doc__)
    parser.add_argument("--verify-downloads", type=Path, required=True)
    verify_downloads(parser.parse_args().verify_downloads)
