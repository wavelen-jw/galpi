"""Hand off reviewed editions between isolated members through the UI, with or without an office."""

from datetime import date
from hashlib import sha256
import json
import re
import time
from typing import NamedTuple
from unittest.mock import patch
from xml.etree.ElementTree import fromstring
from zipfile import ZipFile

from playwright.sync_api import expect

from galpi import collection, collection_text, collection_weekly, weekly_department, weekly_plan
from galpi.backend.store import digest, dump
from galpi.onedit.weekly_plan import render
from galpi_collection_browser import _rendered
from galpi_collection_review_browser import _native, _REOPEN
from galpi_weekly_ui import calendar, more_plans
from galpi_panel_browser import btn, find
from galpi_weekly_model import WeeklyTrialModel
from galpi_weekly_plan_browser import BASE, folder
from galpi_weekly_plan_model import PERIOD
from galpi_works_browser import _member


class Stage(NamedTuple):
    level: str
    name: str
    label: str
    unit: str


DIRECT = (
    Stage("personal", "김하늘", "개인", "김하늘"),
    Stage("department", "장서윤", "과", "대중교통과"),
    Stage("bureau", "오은결", "국", "교통국"),
    Stage("agency", "문지호", "기관", "해솔시"),
)
VIA_OFFICE = (*DIRECT[:-1], Stage("office", "유지안", "실", "도시정책실"), DIRECT[-1])
# Existing multi-week and revision scenarios follow the direct route.
STEPS, NAMES, LABELS, UNITS = zip(*DIRECT)


def _lines(raw):
    return collection_text.paragraphs(collection_text.roots(raw))


class ChainTrialModel(WeeklyTrialModel):
    """Authorize only fresh synthetic inputs, then the exact preceding reviewed HWPX."""

    expected = None
    stages = DIRECT

    def authorize(self, step, raw_files):
        if self.expected or step != len(self.calls) or len(raw_files) != (1 if step else 2):
            raise ValueError("Unexpected weekly chain order")
        self.expect_step(step, raw_files, PERIOD, self.stages[step].level)

    def expect_step(self, step, raw_files, period, label):
        if step:
            prefix = weekly_department.WRITING[self.stages[step].level]
            dates = dict(start=period["start"], end=period["end"])
        else:
            prefix, dates = weekly_plan.PROMPT + weekly_plan.MARKER, period
        docs = {f"D{i}": {str(n): text for n, text in enumerate(_lines(raw), 1)}
                for i, raw in enumerate(raw_files, 1)}
        self.expected = (label, prefix, dict(**dates, documents=docs))

    def packet(self, inputs):
        if not self.expected:
            raise ValueError("No weekly draft has been authorized")
        step, prefix, data = self.expected
        self.expected = None
        if inputs != [dict(role="user", content=prefix + dump(data))]:
            raise ValueError("Unexpected source or prompt in weekly chain")
        hashes = {k: digest(dump(list(doc.values())).encode()) for k, doc in data["documents"].items()}
        (self.out / (step + "-input.json")).write_text(json.dumps(data, ensure_ascii=False, indent=2))
        return data, dict(step=step, documents=hashes)

    @staticmethod
    def mock_answer(data):
        tasks = []
        count = "80명" if "80명" in dump(data["documents"]) else "90명"
        for name, term, text in (
            ("마을버스 노선 개편안", "결재", "1월 11일 마을버스 노선 개편안 시장 결재"),
            ("마을버스 노선 개편 주민 설명회", count, f"1월 13일 시청 대회의실에서 주민 {count} 대상 설명회 개최"),
            ("정류장 승강기 교체", "승강기", "1월 15일 솔빛역 정류장 승강기 교체"),
        ):
            refs = [f"{k}:{n}" for k, doc in data["documents"].items() for n, line in doc.items() if term in line]
            if "today" in data:
                tasks.append(dict(title=name, details=[text], refs=refs))
            else:
                tasks.append(dict(title=name, details=[dict(text=text, refs=refs)]))
        return dump(dict(tasks=tasks, questions=[]))


def _examples(bridge, out):
    def make(title, period, rows):
        return render(bridge, None, title, period, [dict(title=k, details=[v]) for k, v in rows])[0]

    prior = make("주간업무계획", "2027. 1. 4. ~ 1. 10.", [
        ("마을버스 노선 개편", "1월 11일 마을버스 노선 개편안 시장 결재 예정"),
        ("청사 출입증 회수", "1월 6일 출입증 회수 완료"),
    ])
    memo = make("교통시설 운영회의", "2027. 1. 7.", [
        ("마을버스 노선 개편 주민 설명회", "1월 13일 시청 대회의실에서 주민 80명 대상 설명회 개최"),
        ("정류장 승강기 교체", "1월 15일 솔빛역 정류장 승강기 교체"),
    ])
    form = make("주간업무계획", "2027. 1. 11. ~ 1. 17.", [("사업명", "추진 일정과 내용")])
    for name, raw in (("prior", prior), ("memo", memo), ("form", form)):
        (out / (name + ".hwpx")).write_bytes(raw)
    return prior, memo, form


def _weekly(page):
    page.bring_to_front()
    btn(page, "자료 취합").click()
    panel = page.get_by_role("dialog", name="자료 취합", exact=True)
    btn(panel, "주간업무보고").click()
    return panel


def _prepare(page, host, step, form, *, stages=DIRECT):
    panel = _weekly(page)
    btn(panel, "담당자·부서에 제출 요청").click()
    with page.expect_file_chooser() as chooser:
        btn(panel, "기기에서 선택").click()
    chooser.value.set_files(dict(name=stages[step].unit + " 주간업무계획.hwpx", mimeType="application/hwp+zip", buffer=form))
    panel.get_by_label("제출할 담당자·부서", exact=True).fill(stages[step-1].unit)
    panel.get_by_label("제출 기한", exact=True).fill(PERIOD["today"])
    btn(panel, "주간보고 시작").click()
    board = panel.locator(".collection-board")
    expect(board.locator(".collection-total")).to_have_text("0/1", timeout=90000)
    btn(board.locator(".collection-row"), "링크 복사").click()
    expect(board.locator(".collection-notice")).to_contain_text("링크를 복사했습니다")
    link = page.evaluate("navigator.clipboard.readText()")
    page.evaluate("navigator.clipboard.writeText('')")
    if not link.startswith(host + "/#join="):
        raise AssertionError("No local weekly collection link")
    page.goto("about:blank")
    return link


def _download(page, result, out, bridge, label, *, expected=None):
    with page.expect_response(lambda r: "/files/" in r.url and r.url.endswith("/download")) as reply, \
            page.expect_download() as saved:
        btn(result, "HWPX 다운로드").click()
    path = out / (label + ".hwpx")
    saved.value.save_as(path)
    raw = path.read_bytes()
    assert reply.value.ok and reply.value.body() == raw
    with ZipFile(path) as archive:
        assert archive.testzip() is None
    lines = _lines(raw)
    text = "\n".join(lines)
    path.with_suffix(".txt").write_text(text + "\n")
    compact = re.sub(r"\s", "", text)
    if expected:
        expected(compact)
    else:
        for term in ("마을버스", "결재", "설명회", "솔빛역", "승강기"):
            assert term in compact, term
        count, old = ("80명", "90명") if label == "personal" else ("90명", "80명")
        assert compact.count(count) == 1 and old not in compact and "출입증" not in compact
    pages = _native(bridge.assets, _REOPEN, raw)
    glyphs = "".join(node.text or "" for svg in pages for node in fromstring(svg).findall(".//{*}text"))
    assert pages and "".join(glyphs.split()) == compact
    return raw, dict(sha256=sha256(raw).hexdigest(), pages=len(pages), lines=lines)


def _point_at(page, glyph, value, *, title="온편집"):
    glyph.scroll_into_view_if_needed()
    point = glyph.evaluate("""(el, value) => {
      const r=el.getExtentOfChar(el.textContent.indexOf(value));
      const p=new DOMPoint(r.x+r.width*.18,r.y+r.height*.5).matrixTransform(el.getScreenCTM());
      return [p.x,p.y]
    }""", value)
    frame_box = page.locator(f'iframe[title="{title}"]').bounding_box()
    page.mouse.click(frame_box["x"] + point[0], frame_box["y"] + point[1])


def _open(page, result, out, label, *, edit=False, count=None, station="솔빛역"):
    btn(result, "온편집에서 열기").click()
    pane = page.locator(".onedit-pane")
    frame = page.frame_locator('iframe[title="온편집"]')
    expect(pane.locator(".editor-status")).to_contain_text("v1", timeout=30000)
    btn(page, "문서만 보기").click()
    _rendered(frame, count or ("80명" if label.startswith("personal") else "90명"))
    find(page, frame, station)
    frame.locator("#status-fit-page").click()
    expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "page")
    expect(frame.locator("#pages .page").first).to_be_in_viewport(ratio=0.999999)
    page.screenshot(path=out / (label + "-onedit.png"))
    if edit:
        frame.locator("#status-fit-width").click()
        expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "width")
        # Change the headcount with the pointer and keyboard, just as the reviewer would.
        _point_at(page, frame.locator("#pages .page svg text").filter(has_text="8").first, "8")
        page.keyboard.press("Delete")
        page.keyboard.insert_text("9")
        _rendered(frame, "90명")
        expect(btn(pane, "과에 제출")).to_be_disabled()
        btn(page, "저장").click()
        expect(pane.locator(".editor-status")).to_contain_text("v2", timeout=30000)
        expect(btn(pane, "과에 제출")).to_be_enabled()
        page.screenshot(path=out / "personal-v2-saved.png")


def _compose(page, step, model, approved, out):
    page.bring_to_front()
    page.locator("#chat-sidebar .weekly-shortcut").click()
    panel = page.get_by_role("dialog", name="자료 취합", exact=True)
    if step:
        card = panel.locator('.weekly-task[data-kind="manage"]')
        expect(card).to_contain_text("1/1")
        page.screenshot(path=out / (model.stages[step].level + "-received.png"))
        btn(card, model.stages[step].label + " 계획 작성").click()
        expect(panel.locator(".plan-files")).to_contain_text(model.stages[step-1].unit)
    else:
        more_plans(panel)
        btn(panel, "내 다음 주 계획 작성").click()
        panel.get_by_label("지난주 계획", exact=True).select_option(label=BASE)
    return _generate(page, panel, step, model, approved, out, step)


def _generate(page, panel, step, model, approved, out, call):
    create = btn(panel, "초안 작성")
    expect(create).to_be_disabled()
    panel.get_by_role("checkbox", name="제출 자료 전문 전송에 동의합니다." if step else "전문 전송 동의",
                      exact=True).check()
    assert len(model.calls) == call
    model.authorize(step, approved)
    start = time.monotonic()
    create.click()
    result = panel.locator(".weekly-plan-result")
    error = panel.locator(".weekly-plan [role=alert]")
    expect(result.or_(error).first).to_be_visible(timeout=300000)
    page.screenshot(path=out / (model.stages[step].level + "-draft.png"))
    assert result.is_visible(), error.first.inner_text()
    assert len(model.calls) == call + 1
    expect(result.locator(".plan-document")).to_be_visible()
    return result, round(time.monotonic() - start, 2)


def _reopen(page, step, *, week="2027-01-04", direct=False, stages=DIRECT):
    page.reload()
    if direct:
        page.locator("#chat-sidebar .weekly-shortcut").click()
        panel = page.get_by_role("dialog", name="자료 취합", exact=True)
        btn(panel.locator('.weekly-task[data-kind="saved"]'), "저장본 열기").click()
        return panel.locator(".weekly-plan-result")
    panel = _weekly(page)
    if step:
        calendar(panel)
        btn(panel, week + " 회차 열기").click()
        board = panel.locator(".collection-board")
        expect(board.locator(".collection-total")).to_have_text("1/1")
        expect(board.locator(".collection-row")).to_contain_text("주간계획 제출")
        btn(panel, stages[step].label + " 주간계획 작성").click()
    else:
        more_plans(panel)
        btn(panel, "내 다음 주 계획 작성").click()
    panel.locator(".weekly-plan-history .collection-job").first.click()
    return panel.locator(".weekly-plan-result")


def _sent(site, step, week="2027-01-04", *, stages=DIRECT):
    with site.db() as db:
        rows = db.execute(
            """SELECT h.channel,h.id,t.applied,s.hash,s.owner,c.manager FROM hwpx_targets t
               JOIN hwpx_collections c ON c.id=t.collection JOIN hwpx_submissions h ON h.target=t.id
               JOIN weekly_rounds w ON w.job=c.id JOIN sources s ON s.id=h.source
               WHERE t.name=? AND w.week=? ORDER BY h.rowid""", (stages[step].unit, week)
        ).fetchall()
    if rows:
        assert [row["id"] for row in rows if row["id"] == row["applied"]] == [rows[-1]["id"]]
    assert all(r["channel"] == "weekly" and r["owner"] == "@account-" + r["manager"] for r in rows)
    return [r["hash"] for r in rows]


def _submit(page, result, site, step, link, previous, out, *, period=PERIOD, week="2027-01-04", repeat=False,
            edition=None, stages=DIRECT):
    label = stages[step].level + ("-v2" if previous else "")
    destination = stages[step+1]
    target = destination.label
    box = page.locator(".plan-handoff")
    invitation = box.get_by_label("전용 작성 링크", exact=True)

    def send(action, scope=box):
        with page.expect_response(lambda r: r.url.endswith("/weekly/handoff") and r.request.method == "POST") as req:
            btn(scope, action).click()
        response = req.value
        if repeat and not link:
            payload = response.request.post_data_json
            if not payload.get("route") or any(k in payload for k in ("doc", "token", "password")):
                raise AssertionError("Expected a recurring route without an invitation or password")
        if not response.ok:
            raise AssertionError((label, action, response.status, response.json().get("detail")))
        return response.json()

    if link:
        btn(result, target + "에 제출").click()
        invitation.focus()
        page.evaluate("text => navigator.clipboard.writeText(text)", link)
        def preview_action():
            return page.expect_response(lambda r: r.url.endswith("/weekly/handoff") and r.request.method == "POST")

        try:
            with preview_action() as req:
                page.keyboard.press("Control+v")
        finally:
            page.evaluate("navigator.clipboard.writeText('')")
        assert req.value.ok and not req.value.request.post_data_json.get("confirm")
        preview = req.value.json()
        assert not preview["sent"] and preview["level"] == destination.level
        remember = box.get_by_role("checkbox", name="다음 주에도 이 제출처 사용")
        expect(remember).to_be_checked()
        if not repeat:
            with preview_action() as req:
                remember.uncheck()
            assert req.value.ok and not req.value.request.post_data_json.get("confirm")
            assert req.value.request.post_data_json["remember"] is False
            preview = req.value.json()
    else:
        preview = send(target + "에 제출", result)
        expect(invitation).to_have_count(0)
    assert preview["name"] == stages[step].unit and preview["level"] == destination.level
    assert preview["manager"] == destination.name and preview["number"] == (edition or (2 if previous else 1))
    assert preview["start"] == period["start"] and preview["end"] == period["end"]
    assert not preview["issues"] and not preview["sent"] and bool(preview["previous"]) == bool(previous)
    assert _sent(site, step, week, stages=stages) == previous
    expect(box).to_contain_text(stages[step].unit)
    action = "수정 제출" if previous else "제출하기"
    expect(btn(box, action)).to_be_enabled()
    # The UI hides the invitation during preview. Never save link or password input.
    hidden = [page.locator('input[type="password"], .plan-handoff input')]
    page.screenshot(path=out / (label + "-preview.png"), mask=hidden)
    receipt = send(action)
    assert receipt["sent"] and not receipt["review"]
    assert receipt["level"] == destination.level and receipt["name"] == stages[step].unit
    if repeat:
        assert receipt["route"] == ("pending" if link else "active")
    expect(box.get_by_role("status")).to_contain_text("수정 제출 완료" if previous else "제출 완료")
    page.screenshot(path=out / (label + "-sent.png"), mask=hidden)
    assert receipt["number"] == preview["number"] and receipt["time"]


def verify_weekly_chain(browser, host, code, site, out, *, office=False):
    assert site.works_lab is None
    expect.set_options(timeout=30000)
    bridge = site.work.state.onedit
    model = site.recorders[0]
    assert not office or not model.live
    stages = VIA_OFFICE if office else DIRECT
    model.stages = stages
    prior, memo, form = _examples(bridge, out)
    approved = [prior, memo]
    checks, docs, transfers, elapsed = [], {}, {}, {}

    def passed(message):
        print("PASS", message, flush=True)
        checks.append(message)

    def today():
        return date.fromisoformat(PERIOD["today"])

    pages = []
    links = {}
    uploads = []
    with patch.object(collection_weekly, "today", today), patch.object(collection, "today", today):
        try:
            for i, stage in enumerate(stages):
                page = _member(browser, host, code, stage.name, f"chain{i}@example.org", enter=False,
                               login_form=out / "00-login.png" if not i else None)
                pages.append(page)
                page.set_viewport_size({"width": 1440, "height": 1000})
                if i:
                    links[i-1] = _prepare(page, host, i, form, stages=stages)
                else:
                    btn(page, "업무공간").click()
                    folder(page, "대중교통", {BASE: prior, "교통시설 운영회의.hwpx": memo})
                    page.goto("about:blank")
                page.close()  # Retain only the account context between stages.
            assert len(set(links.values())) == len(stages)-1 and not model.calls
            passed(f"{len(stages)} isolated accounts with {len(links)} unique weekly links without mail")

            for step, stage in enumerate(stages):
                label = stage.level
                page = pages[step].context.new_page()
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.on("filechooser", lambda _: uploads.append(True))
                page.goto(host + "/")
                result, elapsed[label] = _compose(page, step, model, approved, out)
                passed(label + " draft from exactly the authorized inputs after consent")
                if label == "agency":
                    expect(result.get_by_role("button", name=re.compile("에 제출$"))).to_have_count(0)
                if label == "bureau":
                    expect(btn(result, "실에 제출")).to_be_visible()
                    expect(btn(result, "기관에 제출")).to_be_visible()
                if label == "office":
                    expect(btn(result, "기관에 제출")).to_be_visible()
                _open(page, result, out, label)
                previous = []
                pane = page.locator(".onedit-pane")
                if label == "bureau":
                    expect(btn(pane, "실에 제출")).to_be_enabled()
                    expect(btn(pane, "기관에 제출")).to_be_enabled()
                via_editor = label in ("department", "office")
                if via_editor:
                    _submit(page, pane, site, step, links[step], previous, out, stages=stages)
                elif label == "agency":
                    expect(pane.get_by_role("button", name=re.compile("에 제출$"))).to_have_count(0)
                result = _reopen(page, step, direct=not step, stages=stages)
                if step in links and not via_editor:
                    _submit(page, result, site, step, links[step], previous, out, stages=stages)
                # Downloads only verify what was sent. No downloaded file is ever uploaded.
                raw, docs[label] = _download(page, result, out, bridge, label)
                if label in ("office", "agency"):
                    assert f"({stages[step-1].unit})" in "".join(docs[label]["lines"])
                if step in links:
                    previous.append(docs[label]["sha256"])
                    assert _sent(site, step, stages=stages) == previous
                    passed(label + " handoff to another account, exact reviewed bytes in the current submission")
                if step == 0:
                    _open(page, result, out, "personal-review", edit=True)
                    assert _sent(site, step, stages=stages) == previous
                    _submit(page, pane, site, step, links[step], previous, out, stages=stages)
                    result = _reopen(page, step, direct=True, stages=stages)
                    expect(result).to_contain_text("수정한 주간업무계획")
                    raw, docs["personal-v2"] = _download(page, result, out, bridge, "personal-v2")
                    assert docs["personal-v2"]["sha256"] != previous[0]
                    previous.append(docs["personal-v2"]["sha256"])
                    assert _sent(site, step, stages=stages) == previous
                    passed("personal edit preserved v1 until explicit v2 resubmission, both immutable receipts retained")
                if step in links:
                    transfers[label] = dict(to=stages[step+1].level, receipts=previous, applied=previous[-1])
                assert len(model.calls) == step + 1 and not uploads
                approved = [raw]
                page.close()
            assert [c["step"] for c in model.calls] == [s.level for s in stages]
            passed(f"{len(stages)} levels and one revision verified in Onedit and Chrome, no file picker between steps")
            (out / "chain.json").write_text(json.dumps(dict(
                chrome=browser.version, mail=False, accounts=len(pages), checks=checks,
                model=model.calls[0]["model"], modelCalls=len(model.calls), secondsToDraft=elapsed,
                documents=docs, transfers=transfers, reuploads=len(uploads),
            ), ensure_ascii=False, indent=2) + "\n")
        finally:
            for page in pages:
                page.context.close()
