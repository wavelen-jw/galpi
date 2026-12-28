"""--open --collection-review: local HTTPS mailbox, real Onedit, synthetic HWPX only."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from defusedxml import ElementTree as ET
from playwright.sync_api import expect

from galpi.onedit import weekly
from galpi_collection_browser import _document, _editor, _expand_links, _rendered
from galpi_collection_mail_browser import MANAGER, TITLE, _expand_book, _page, _ready_results, _start_from_mail, _worker
from galpi_panel_browser import btn
from galpi_works_browser import A, B, C, AGENCIES, REQUEST, _member

HEADER = "2027년 1월 교육 실적"
LABEL = "교육 실적 (필수)"
NORMAL = {0: "교육 20명", **{i: f"교육 {100 + i}명" for i in range(3, 32)}, 3: "0", 4: "해당 없음"}
# Generate directly from manuscript in the authenticated host's native engine.
# No file, XML or style patching, including after a download.
_SEED = """
import {readFileSync,writeFileSync} from "node:fs";
import {initSync,HwpDocument} from "./engine.mjs";
initSync({module: readFileSync("engine.wasm")});
const {title,label,items} = JSON.parse(readFileSync(0, "utf8"));
for(const [key,agency,value,pageNumber,notes=["비고 (선택)",""]] of items) {
    const doc=HwpDocument.createEmpty();
    doc.createBlankDocument();
    doc.insertText(0,0,0,title);
    doc.splitParagraph(0,0,doc.getParagraphLength(0,0));
    doc.createTable(0,1,0,2+notes.length/2,2);
    for (const [i,v] of ["기관명",agency,label,value,...notes].entries())
        if(v) doc.insertTextInCell(0,1,0,i,0,0,v);
    if(pageNumber) doc.setEditorPageNumber(0,5);
    if(doc.pageCount()!==1) throw Error("fixture_pages");
    writeFileSync(key+".hwpx",doc.exportHwpx());
    doc.free();
}
"""
_REOPEN = """
import {readFileSync} from "node:fs";
import {initSync,HwpDocument} from "./engine.mjs";
initSync({module: readFileSync("engine.wasm")});
const doc=HwpDocument.openExternalDocument(readFileSync(0),"hwpx");
const pages=[];
for(let i=0;i<doc.pageCount();i++)
    pages.push(doc.renderPageSvg(i));
console.log(JSON.stringify(pages));
doc.free();
"""


def _native(assets, code, data, files=()):
    with TemporaryDirectory(prefix="galpi-review-") as temp:
        root = Path(temp)
        weekly._engine(assets, root)
        node = shutil.which("node")
        assert node
        result = subprocess.run(
            [node, "--input-type=module", "-e", code],
            cwd=root,
            check=True,
            env={"LANG": "C.UTF-8"},
            input=data,
            capture_output=True,
            timeout=60,
        ).stdout
        if files:
            return {key: (root / f"{key}.hwpx").read_bytes() for key in files}
        return json.loads(result)


def _samples(assets):
    rows = [("request", "", "", False)]
    for i, v in {**NORMAL, 1: "", 2: "", 32: "교육 132명"}.items():
        rows.append((str(i), AGENCIES[i][0], v, False))
    rows.append(("number", AGENCIES[32][0], "교육 130명", True))
    rows.append(("corrected", AGENCIES[5][0], "교육 155명", False))
    raw = json.dumps(dict(title=HEADER, label=LABEL, items=rows)).encode()
    return _native(assets, _SEED, raw, [k for k, *_ in rows])


def _cell(page, frame):
    """Use the visible row label to locate the value cell with real browser input."""
    page.bring_to_front()
    sheet = frame.locator("#pages .page").first
    label = sheet.locator("svg text").filter(has_text=re.compile("^교$")).nth(1)
    expect(label).to_be_visible()
    label.scroll_into_view_if_needed()
    box, anchor = sheet.bounding_box(), label.bounding_box()
    assert box and anchor
    page.mouse.click(box["x"] + box["width"] * 0.59, anchor["y"] + anchor["height"] / 2)
    page.keyboard.press("Home")
    page.keyboard.press("Shift+End")


def _readback(assets, path, expected, form, *, heading=HEADER, notes=None):
    """Inspect downloaded bytes and the native engine's independent rendering of every page."""
    sha, text, tables = _document(path)
    names = [AGENCIES[i][0] for i in sorted(expected)]
    with ZipFile(path) as z:
        root = ET.fromstring(z.read("Contents/section0.xml"))
    groups = []
    for paragraph in root.findall("{*}p"):
        if not groups or paragraph.get("pageBreak") == "1":
            groups.append([])
        groups[-1].append(paragraph)
    assert len(groups) == len(tables) == len(expected)
    assert text.count(heading) == len(groups)
    rendered = _native(assets, _REOPEN, path.read_bytes())
    assert len(rendered) == len(groups)
    for n, i in enumerate(sorted(expected)):
        cells = [c for p in groups[n] for c in p.findall(".//{*}tc")]
        values = ["기관명", names[n], LABEL, expected[i], *(notes[i] if notes else ["비고 (선택)", ""])]
        assert ["".join(c.itertext()) for c in cells] == values, (n + 1, names[n])
        assert [c[1:] for c in tables[n]] == [c[1:] for c in form]
        page = ET.fromstring(rendered[n])
        glyphs = "".join(node.text or "" for node in page.findall(".//{*}text"))
        assert "".join(glyphs.split()) == "".join((heading + "".join(values)).split()), (n + 1, names[n])
    return dict(
        sha256=sha,
        pages=len(groups),
        page_breaks=len(groups) - 1,
        cells=len(groups) * len(form),
        contents=[(AGENCIES[i][0], expected[i]) for i in sorted(expected)],
    )


def verify_collection_review(browser, host, code, site, out):
    expect.set_options(timeout=30000)
    assets = site.work.state.onedit.assets
    docs = _samples(assets)
    form = out / "교육실적-서식.hwpx"
    form.write_bytes(docs["request"])
    template, _, [structure] = _document(form)
    lab = site.works_lab
    worker = site.work.state.collection_mail
    _worker(worker, worker.task.get_loop())
    start = datetime(2026, 12, 21, tzinfo=timezone.utc)
    lab.add(REQUEST, start, TITLE, docs["request"], recipients=AGENCIES)

    def reply(key, i, kind="", correction=False):
        lab.add(
            key,
            start + timedelta(minutes=key),
            "Re: " + TITLE + (" 정정" if correction else ""),
            docs[kind or str(i)],
            author=AGENCIES[i],
            thread=REQUEST,
        )

    # Mail arrives in reverse order. The ordered roster, not time of arrival, controls page order.
    for index, i in enumerate(reversed(sorted([*NORMAL, 1]))):
        reply(100 + index, i)
    page = _member(browser, host, code, *MANAGER)
    dialog = page.get_by_role("dialog", name="자료 취합", exact=True)
    board = page.locator(".collection-board")
    total = board.locator(".collection-total")
    filters = board.locator(".collection-filter")
    statuses = filters.get_by_label("상태별 보기", exact=True)
    needs_review = statuses.locator('option[value="review"]')
    detail = page.locator(".collection-detail")
    review = detail.locator(".collection-review")
    aggregate = board.locator(".collection-aggregate")
    reader = page.locator(".collection-reader")
    rows = board.locator(".collection-row")
    checks, outputs, downloads = [], {}, {}
    applied = dict(NORMAL)

    def report(label):
        checks.append(label)
        print("PASS", label, flush=True)

    def shot(label, active=page):
        visible = active.evaluate("""() => JSON.stringify([document.body.innerText,
          localStorage,sessionStorage,document.cookie])""")
        assert not any(value in visible for value in (lab.secret, *lab.access, *lab.refresh, *lab.files))
        active.screenshot(path=out / (label + ".png"))

    def row(name):
        return rows.filter(has_text=name)

    def scan():
        with page.expect_response(
            lambda r: r.url.endswith("/check") and r.request.method == "POST", timeout=120000
        ) as response:
            btn(board, "메일 확인").click()
        assert response.value.ok, response.value.status
        expect(board.locator(".collection-mail [role=alert]")).to_have_count(0)

    def roster():
        _expand_links(board)
        btn(board, "전체 링크 복사").click()
        expect(board.locator(".collection-notice")).to_contain_text("링크")
        pairs = page.evaluate("navigator.clipboard.readText()").splitlines()
        links = dict(line.split("\t", 1) for line in pairs)
        assert list(links) == [x[0] for x in AGENCIES] and len(set(links.values())) == 47
        return links

    def recorded(name):
        with site.db() as db:
            return tuple(
                db.execute(
                    """SELECT s.hash,(SELECT count(*) FROM hwpx_submissions h WHERE h.target=t.id)
                FROM hwpx_targets t JOIN hwpx_collections c ON c.id=t.collection
                LEFT JOIN hwpx_submissions a ON a.id=t.applied LEFT JOIN sources s ON s.id=a.source
                WHERE c.title=? AND t.name=?""",
                    (TITLE, name),
                ).fetchone()
            )

    def ready():
        expect(total).to_have_text(f"{len(applied)}/47", timeout=30000)
        expect(aggregate).to_have_attribute("data-status", re.compile("ready|failed"), timeout=120000)
        assert aggregate.get_attribute("data-status") == "ready", aggregate.inner_text()[:270]
        expect(aggregate).to_contain_text(f"{len(applied)}/47곳 반영")
        expect(aggregate).to_contain_text(f"{len(applied)}쪽")
        expect(aggregate).to_contain_text("기준")
        expect(aggregate.locator("ol li")).to_have_text([AGENCIES[i][0] for i in sorted(applied)])

    def save(trigger, label):
        dest = out / (label + ".hwpx")
        with page.expect_download(timeout=60000) as download:
            trigger.click()
        download.value.save_as(dest)
        downloads[dest.name] = hashlib.sha256(dest.read_bytes()).hexdigest()
        return dest

    def merged(label, peek=False):
        ready()
        _expand_book(aggregate)
        if peek:
            btn(aggregate, "전체취합본 열기").click()
            expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
            frame = reader.frame_locator("iframe")
            _rendered(frame, applied[0])
            shot(label)
            path = save(btn(reader, "HWPX 다운로드"), label)
            btn(reader, "전체취합본 닫기").click()
        else:
            aggregate.get_by_label("다운로드 형식").select_option("original")
            path = save(btn(aggregate, "전체취합본 다운로드"), label)
        outputs[path.name] = _readback(assets, path, applied, structure)
        with site.db() as db:
            saved = db.execute(
                """SELECT s.hash FROM collection_results r JOIN sources s ON s.id=r.source
                JOIN hwpx_collections c ON c.id=r.job WHERE c.title=? ORDER BY r.generation DESC LIMIT 1""",
                (TITLE,),
            ).fetchone()
            assert saved and saved[0] == downloads[path.name]
        return path

    def draft(org):
        btn(row(org), "상세").click()
        btn(detail, "작성본으로 보완").click()
        btn(page.locator(".collection-mail-draft"), "작성본에 적용").click()
        expect(page.locator(".collection-mail-draft")).not_to_be_visible()
        if detail.is_visible():
            btn(detail, "상세 닫기").click()
        guest = _page(browser)
        guest.goto(urls[org], wait_until="domcontentloaded")
        guest.get_by_label("이름", exact=True).fill("나래")
        btn(guest, "참여하기").click()
        frame = _editor(guest)
        _rendered(frame, org)
        return guest, frame

    def submit(guest, label="수정 제출"):
        action = btn(guest, label)
        expect(action).to_be_enabled()
        with guest.expect_response(
            lambda r: r.url.endswith("/guest/submission") and "requestId" in r.request.post_data_json,
            timeout=60000,
        ) as result:
            action.click()
        assert result.value.ok, result.value.status
        return result.value.json()

    def issues(scope):
        listed = scope.locator(".collection-issues li")
        expect(listed).to_have_count(1)
        for marker in ("2행", "2열", "교육 실적"):
            expect(listed).to_contain_text(marker)
        assert listed.locator("b").inner_text() != listed.inner_text()

    grants = lab.calls["authorization_code"]
    with page.expect_popup() as popup:
        btn(dialog, "보낸 메일에서 회신 모으기").click()
    if not popup.value.is_closed():
        popup.value.wait_for_event("close")
    picker = page.locator(".collection-mail-picker")
    expect(picker).to_be_visible()
    assert lab.calls["authorize"] == lab.calls["authorization_code"] == grants + 1
    picker.locator(".collection-sent").filter(has_text=TITLE).click()
    _start_from_mail(page, dialog, "30/47")
    urls = roster()
    ready()
    expect(statuses).to_be_visible()
    expect(statuses.locator("option:not(:disabled)")).to_have_text(
        ["미제출 16", "작성 중 0", "보완 필요 1", "반영 완료 30"]
    )
    assert recorded(B) == (None, 1)
    assert all(recorded(AGENCIES[i][0]) == (hashlib.sha256(docs[str(i)]).hexdigest(), 1) for i in applied)
    shot("01-thirty-of-47")
    first = merged("02-first-30", peek=True)
    report(
        "30/47 applied from reverse-order mail. Blank required held, optional blank, 0 and 해당 없음 accepted. Verified all 30 rendered pages, tables and breaks."
    )
    btn(filters, "미반영·보완 17곳").click()
    expect(rows).to_have_count(17)
    expect(row(B)).to_have_count(1)
    statuses.select_option(label="보완 필요 1")
    expect(rows).to_have_count(1)
    btn(row(B), "보완 확인").click()
    issues(review)
    btn(review, "보완 요청문 복사").click()
    expect(review.get_by_role("status")).to_contain_text("복사")
    text = page.evaluate("navigator.clipboard.readText()")
    request = review.locator(".collection-request-text").input_value()
    assert request in text and urls[B] in text and urls[A] not in text
    assert all(k in request for k in (B, "2행", "2열", "교육 실적"))
    shot("03-mail-missing-location")
    btn(detail, "상세 닫기").click()
    btn(filters, "전체 47").click()
    report(
        "Manager filtered one incomplete agency, inspected the exact cell and copied its request with only that agency's private link."
    )

    guest, frame = draft(A)
    old = recorded(A)
    assert old[1] == 1
    _rendered(frame, "교육 20명")
    submit(guest)
    status = guest.locator(".submission-status")
    expect(status).to_contain_text("제출 완료")
    assert recorded(A) == old
    page.bring_to_front()
    expect(row(A)).to_contain_text("공동편집", timeout=30000)
    expect(row(A)).to_contain_text("메일")
    ready()
    report(
        "Submitting the same HWPX through the original guest link added coauthor provenance, not another edition."
    )

    _cell(guest, frame)
    guest.keyboard.press("Backspace")
    expect(guest.locator(".guest-editor .editor-status")).to_contain_text("동기화됨")
    result = submit(guest)
    assert result.get("warning") and recorded(A) == old
    warning = guest.locator(".submission-review")
    issues(warning)
    shot("04-pre-submit", guest)
    btn(warning, "돌아가서 수정").click()
    expect(warning).not_to_be_visible()
    assert recorded(A) == old
    assert submit(guest).get("warning")
    submitted = submit(guest, "그대로 제출")
    expect(status).to_contain_text("보완 필요")
    expect(status).to_contain_text("이전본 반영 중")
    assert submitted.get("review") and submitted["review"]["id"] != submitted["current"]["id"]
    page.bring_to_front()
    expect(row(A)).to_contain_text("보완 필요 · 이전본 반영 중", timeout=30000)
    expect(needs_review).to_have_text("보완 필요 2")
    assert recorded(A) == (old[0], 2)
    ready()
    _expand_book(aggregate)
    aggregate.get_by_label("다운로드 형식").select_option("original")
    kept = save(btn(aggregate, "전체취합본 다운로드"), "05-kept-30")
    assert kept.read_bytes() == first.read_bytes()
    btn(filters, "미반영·보완 18곳").click()
    expect(rows).to_have_count(18)
    expect(row(A)).to_have_count(1)
    expect(row(B)).to_have_count(1)
    shot("05-kept-30")
    btn(filters, "전체 47").click()
    btn(board, "보완 위치 보기").click()
    issues(review)
    for trigger, label, amount in (
        ("보완본 열기", "06-incomplete", ""),
        ("이전 반영본 열기", "07-applied-20", "교육 20명"),
    ):
        btn(review, trigger).click()
        expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
        _rendered(reader.frame_locator("iframe"), amount or LABEL)
        shot(label)
        original = save(btn(reader, "HWPX 다운로드"), label)
        _readback(assets, original, {0: amount}, structure)
        if amount:
            assert original.read_bytes() == docs["0"]
        btn(reader, "제출본 닫기").click()
    btn(detail, "상세 닫기").click()
    report(
        "An empty revision was warned before submission, canceled, then acknowledged. The original 20-person file and 30-page aggregate stayed byte-identical. Both versions reopened."
    )

    _cell(guest, frame)
    guest.keyboard.insert_text("교육 25명")
    _rendered(frame, "교육 25명")
    submit(guest)
    expect(status).to_contain_text("제출 완료")
    shot("08-coauthor-25", guest)
    guest.context.close()
    page.bring_to_front()
    expect(row(A)).to_contain_text("반영 완료", timeout=30000)
    expect(needs_review).to_have_text("보완 필요 1")
    assert recorded(A)[1] == 3 and recorded(A)[0] != old[0]
    applied[0] = "교육 25명"
    updated = merged("09-revised-30", peek=True)
    assert updated.read_bytes() != first.read_bytes()
    report(
        "A valid 25-person revision replaced only the current version. The refreshed aggregate retained 30 agencies and contained 25, not 20."
    )

    second, frame = draft(B)
    _cell(second, frame)
    second.keyboard.insert_text("교육 18명")
    _rendered(frame, "교육 18명")
    submit(second)
    expect(second.locator(".submission-status")).to_contain_text("제출 완료")
    second.context.close()
    page.bring_to_front()
    applied[1] = "교육 18명"
    ready()
    assert recorded(B)[0] and recorded(B)[1] == 2
    expect(needs_review).to_have_text("보완 필요 0")
    report(
        "An incomplete mail submission was completed on its own coauthor link. The applied tally moved from 30/47 to 31/47."
    )

    reply(201, 2)
    scan()
    ready()
    assert recorded(C) == (None, 1)
    btn(row(C), "보완 확인").click()
    issues(review)
    shot("10-manager-override")
    btn(review, "정상 처리").click()
    expect(review).not_to_be_visible()
    expect(detail.locator(".collection-submission")).to_contain_text("정상 처리")
    btn(detail, "상세 닫기").click()
    applied[2] = ""
    ready()
    assert recorded(C) == (hashlib.sha256(docs["2"]).hexdigest(), 1)
    expect(needs_review).to_have_text("보완 필요 0")
    report(
        "The manager explicitly accepted a blank exception. It entered the roster once with its original HWPX preserved."
    )

    reply(202, 5, "corrected", True)
    scan()
    applied[5] = "교육 155명"
    assert recorded(AGENCIES[5][0]) == (hashlib.sha256(docs["corrected"]).hexdigest(), 2)
    stable = merged("11-corrected-32")
    reply(203, 32, "number")
    scan()
    incompatible = AGENCIES[32][0]
    expect(total).to_have_text("33/47")
    expect(row(incompatible)).to_contain_text("반영 완료")
    assert recorded(incompatible) == (hashlib.sha256(docs["number"]).hexdigest(), 1)
    expect(aggregate).to_have_attribute("data-status", "failed", timeout=120000)
    expect(aggregate.get_by_role("alert")).to_contain_text(incompatible)
    expect(aggregate.get_by_role("alert")).to_contain_text("쪽")
    expect(btn(aggregate, "전체취합본 다운로드")).to_have_count(0)
    prior = save(btn(aggregate, "이전 취합본 다운로드"), "12-kept-32")
    assert prior.read_bytes() == stable.read_bytes()
    shot("12-unmergeable")
    report(
        "A numbered HWPX was accepted as the 33rd agency but refused by the merger. The board named the affected agency and offered the last valid 32-page file as previous only."
    )

    reply(204, 32, correction=True)
    scan()
    applied[32] = "교육 132명"
    ready()
    expect(aggregate.get_by_role("alert")).to_have_count(0)
    assert recorded(incompatible) == (hashlib.sha256(docs["32"]).hexdigest(), 2)
    shot("13-recovered-33")
    final = merged("14-final-33", peek=True)
    report(
        "A compatible correction rebuilt the aggregate automatically in roster order. All 33 pages and 198 cells match the selected versions."
    )

    # Reopen the file chosen from disk in a regular editor, independently of the aggregate viewer.
    page.goto(host + "/", wait_until="domcontentloaded")
    btn(page, "첨부").click()
    btn(page, "한글 문서 열기").click()
    local = page.get_by_role("dialog", name="불러오기", exact=True)
    with page.expect_file_chooser() as selected:
        local.get_by_text("이 기기에서", exact=True).click()
    selected.value.set_files(final)
    editor = page.frame_locator('iframe[title="온편집"]')
    _rendered(editor, applied[0])
    pages = editor.locator("#pages .page")
    expect(pages).to_have_count(len(applied), timeout=60000)
    for index in (0, 1, 5, len(applied) - 1):
        sheet = pages.nth(index)
        sheet.scroll_into_view_if_needed()
        for value in (AGENCIES[index][0], applied[index]):
            pattern = re.compile(r"\s*".join(map(re.escape, value.replace(" ", ""))))
            expect(sheet.locator("svg").first).to_contain_text(pattern, timeout=30000)
    # Move the caret as well so the Onedit page indicator follows the scrolled view.
    glyph = pages.last.locator("svg text").first.bounding_box()
    assert glyph
    page.mouse.click(glyph["x"] + glyph["width"] / 2, glyph["y"] + glyph["height"] / 2)
    shot("15-reopened-download")
    btn(page, "문서 닫기").click()
    btn(page, "자료 취합").click()
    dialog.locator(".collection-job").filter(has_text=TITLE).click()
    ready()
    _ready_results(board, f"{len(applied)}/47")
    assert roster() == urls
    assert downloads[final.name] == hashlib.sha256(final.read_bytes()).hexdigest()
    report(
        "Reopened the downloaded 33-page HWPX via the device file picker in Onedit. First, corrected, added and last page matched, original links persisted."
    )

    assert not any(model.inputs for model in site.recorders)
    assert (site.work.state.store.root / ".galpi-primary").is_file()
    result = dict(
        browser=browser.version,
        onedit=json.loads((out / "dist/onedit.json").read_bytes())["version"],
        database="isolated PostgreSQL",
        transport="local HTTPS OAuth and Mail fixture",
        targets=len(AGENCIES),
        initial=len(NORMAL),
        applied=len(applied),
        checks=checks,
        model_requests=0,
        template_sha256=template,
        downloads_sha256=downloads,
        aggregates=outputs,
    )
    (out / "collection-review.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
