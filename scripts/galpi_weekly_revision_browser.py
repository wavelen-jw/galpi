"""Correct a delivered plan across four or five accounts, preserving private Onedit edits."""

from datetime import date
import json
import re
from unittest.mock import patch

from playwright.sync_api import expect

from galpi import collection, collection_weekly, weekly_plan, weekly_revision
from galpi.backend.store import dump
from galpi_collection_browser import _rendered
from galpi_weekly_ui import calendar
from galpi_panel_browser import btn
from galpi_weekly_chain_browser import (
    BASE, DIRECT, PERIOD, VIA_OFFICE, ChainTrialModel, _compose, _download, _examples,
    _lines, _open, _point_at, _prepare, _reopen, _sent, _submit, _weekly, folder,
)
from galpi_weekly_repeat_browser import _manage
from galpi_works_browser import _member

MARK = " (현장 안전 확인)"


class RevisionTrialModel(ChainTrialModel):
    """Allow only the exact received pair and our own generated lines, before manual edits."""

    def prior_calls(self, step, conflict):
        return 2 * len(self.stages) - 1 if conflict else len(self.stages) + step - 1

    def authorize_update(self, step, previous, current, conflict):
        if conflict and step != len(self.stages) - 1:
            raise ValueError("Unexpected conflict case")
        if self.expected or not 0 < step < len(self.stages) or len(self.calls) != self.prior_calls(step, conflict):
            raise ValueError("Unexpected revision order")

        def document(raw):
            return {"D1": {str(n): line for n, line in enumerate(_lines(raw), 1)}}

        root = self.out.parent if conflict else self.out
        draft = weekly_plan.manuscript((root / f"synthetic-answer-{step + 1}.txt").read_text())
        lines = [value for task in draft["tasks"]
                 for value in (task["title"], *(detail["text"] for detail in task["details"]))]
        plan = {f"P{n}": " ".join(line.split()) for n, line in enumerate(lines, 1)}
        assert (step != 1 or MARK not in dump(plan)) and "80명" in dump(plan)
        if conflict:
            plan = {k: line.replace("80명", "90명") for k, line in plan.items()}
        label = self.stages[step].level
        data = dict(start=PERIOD["start"], end=PERIOD["end"], level=label,
                    documents=document(current), previous=document(previous), plan=plan)
        self.expected = (label + "-update", weekly_revision.PROMPT, data)

    @staticmethod
    def mock_answer(data):
        if "plan" not in data:
            return ChainTrialModel.mock_answer(data)

        def evidence(key, value):
            return ["D1:" + next(n for n, text in data[key]["D1"].items() if value in text)]

        old, new = ("80명", "90명") if "80명" in dump(data["previous"]) else ("90명", "60명")
        line, = [k for k, v in data["plan"].items() if old in v]
        change = dict(line=line, before=old, after=new,
                      oldRefs=evidence("previous", old), refs=evidence("documents", new))
        return dump(dict(changes=[change], notices=[]))


def _check(text, headcount):
    for expected in ("마을버스", "결재", "설명회", "승강기", "솔빛역"):
        assert expected in text, expected
    assert text.count(headcount) == 1 and "출입증" not in text
    assert all(num not in text for num in {"60명", "70명", "80명", "90명"} - {headcount})


def _edit_department(page, result, out):
    _open(page, result, out, "department-original", count="80명")
    frame = page.frame_locator('iframe[title="온편집"]')
    frame.locator("#status-fit-width").click()
    expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "width")
    _point_at(page, frame.locator("#pages .page svg text").filter(has_text="승").last, "승")
    page.keyboard.press("End")
    page.keyboard.insert_text(MARK)
    _rendered(frame, MARK)
    pane = page.locator(".onedit-pane")
    expect(btn(pane, "국에 제출")).to_be_disabled()
    btn(page, "저장").click()
    expect(pane.locator(".editor-status")).to_contain_text("v2", timeout=30000)
    frame.locator("#status-fit-page").click()
    expect(frame.locator("#pages .page").first).to_be_in_viewport(ratio=0.999999)
    _rendered(frame, MARK)
    page.screenshot(path=out / "department-edited-onedit.png")
    return _reopen(page, 1)


def _tasks(page, host):
    page.goto(host + "/")
    page.bring_to_front()
    btn(page.locator("#chat-sidebar"), "주간업무보고").click()
    return page.get_by_role("dialog", name="자료 취합", exact=True)


def _review(page, host, step, out, model, previous, current, *, conflict=False):
    panel = _tasks(page, host)
    change = panel.locator('.weekly-task[data-kind="manage"]')
    expect(change).to_contain_text("자료 변경")
    expect(change).to_contain_text(model.stages[step-1].unit)
    expect(change.locator(".weekly-downstream")).to_have_count(0)
    label = model.stages[step].level
    page.screenshot(path=out / (label + "-changed.png"))
    btn(change, "변경 내용 확인").click()
    form = panel.locator(".weekly-update")
    preview = btn(form, "변경안 확인")
    expect(preview).to_be_disabled()
    calls = model.prior_calls(step, conflict)
    assert len(model.calls) == calls
    form.get_by_role("checkbox", name="변경안 작성에 필요한 자료 전송에 동의합니다.", exact=True).check()
    model.authorize_update(step, previous, current, conflict)
    preview.click()
    item = form.locator(".weekly-update-item")
    error = panel.locator("[role=alert]")
    expect(form.locator("h4").or_(error).first).to_be_visible(timeout=300000)
    page.screenshot(path=out / (label + "-proposal.png"))
    assert item.count() == 1, form.inner_text()
    old, new = ("70", "60") if conflict else ("80", "90")
    sentences = item.locator(".update-sentence")
    expect(sentences.first).to_contain_text(re.compile(old + r"\s*명"))
    expect(sentences.last).to_contain_text(re.compile(new + r"\s*명"))
    if conflict:
        expect(btn(form, "변경안 저장")).to_be_disabled()
        keep = form.get_by_role("radio", name="내 문장 유지", exact=True)
        expect(keep).not_to_be_checked()
        expect(form.get_by_role("radio", name="변경안 반영", exact=True)).not_to_be_checked()
        keep.check()
        page.screenshot(path=out / "keep-selected.png")
    else:
        expect(form.get_by_role("radio")).to_have_count(0)
    assert len(model.calls) == calls + 1
    btn(form, "기존 문장 유지 확인" if conflict else "변경안 저장").click()
    result = panel.locator(".weekly-plan-result")
    expect(result.locator(".plan-document").or_(error).first).to_be_visible(timeout=90000)
    page.screenshot(path=out / (label + "-saved.png"))
    expect(result.locator(".plan-document")).to_be_visible()
    assert len(model.calls) == calls + 1
    return result


def _kept_previous(page, stage, out, bridge, before):
    panel = _weekly(page)
    calendar(panel)
    btn(panel, "2027-01-04 회차 열기").click()
    btn(panel, stage.label + " 주간계획 작성").click()
    history = panel.locator(".weekly-plan-history .collection-job")
    expect(history).to_have_count(2)
    expect(history.first).not_to_contain_text("자료 변경")
    history.last.click()
    result = panel.locator(".weekly-plan-result")
    expect(result).to_contain_text("자료 변경")
    old, _ = _download(page, result, out, bridge, stage.level + "-history",
                       expected=lambda text: _check(text, "80명"))
    assert old == before


def _conflict(contexts, host, site, model, bridge, out, previous, receipts):
    """Two synthetic reviewers independently replace the same headcount."""
    out.mkdir(exist_ok=True)
    model.out = out
    stages = model.stages
    last = len(stages) - 1
    lower = stages[last-1].level
    docs = {}
    for step, digit in ((last, "7"), (last-1, "6")):
        page = contexts[step].new_page()
        page.goto(host + "/")
        result = _reopen(page, step, stages=stages)
        label = stages[step].level
        _open(page, result, out, label, count="90명")
        frame = page.frame_locator('iframe[title="온편집"]')
        frame.locator("#status-fit-width").click()
        expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "width")
        _point_at(page, frame.locator("#pages .page svg text").filter(has_text="9").first, "9")
        page.keyboard.press("Delete")
        page.keyboard.insert_text(digit)
        _rendered(frame, digit + "0명")
        btn(page, "저장").click()
        expect(page.locator(".onedit-pane .editor-status")).to_contain_text("v2", timeout=30000)
        result = _reopen(page, step, stages=stages)
        expect(result.locator(".weekly-saved-text")).to_contain_text(digit + "0명")
        _, docs[label] = _download(page, result, out, bridge, label,
                                   expected=lambda text: _check(text, digit + "0명"))
        if step == last-1:
            _submit(page, result, site, step, None, receipts, out, repeat=True, edition=2, stages=stages)
            assert _sent(site, step, stages=stages) == receipts + [docs[label]["sha256"]]
        page.close()
    agency = contexts[last].new_page()
    result = _review(agency, host, last, out, model, previous, (out / (lower + ".hwpx")).read_bytes(), conflict=True)
    _, docs["preserved"] = _download(agency, result, out, bridge, "preserved",
                                     expected=lambda text: _check(text, "70명"))
    assert docs["preserved"] == docs["agency"] and len(model.calls) == 2 * len(stages)
    managed = _tasks(agency, host).locator('.weekly-task[data-kind="manage"]')
    expect(managed).to_contain_text(stages[last].unit)
    expect(managed).not_to_contain_text("자료 변경")
    expect(managed.locator(".weekly-downstream")).to_have_count(0)
    (out / "result.json").write_text(json.dumps(docs, ensure_ascii=False, indent=2))
    agency.close()
    print("PASS conflict 70 vs 60, explicit preserve, same bytes after re-download", flush=True)


def _waiting(contexts, host, stages, out):
    """Only the immediate requesting department may see the submitter of the correction."""
    for step in range(2, len(stages)):
        page = contexts[step].new_page()
        panel = _tasks(page, host)
        managed = panel.locator('.weekly-task[data-kind="manage"]')
        badge = managed.locator(".weekly-downstream")
        expect(badge).to_contain_text("하위 부서 변경 검토 중")
        expect(badge).to_contain_text(stages[step-1].unit)
        for hidden in stages[:step-1]:
            expect(badge).not_to_contain_text(hidden.unit)
        expect(btn(managed, "변경 내용 확인")).to_have_count(0)
        page.screenshot(path=out / (stages[step].level + "-waiting.png"))
        btn(managed, "저장본 열기").click()
        plan = panel.locator(".weekly-plan-result")
        expect(plan.locator(".weekly-downstream")).to_contain_text("하위 부서 변경 검토 중")
        expect(plan).to_contain_text("80명")
        expect(plan).not_to_contain_text("90명")
        page.close()
    print("PASS upper managers see pending reviews only for immediate units, prior plans remain", flush=True)


def _shared_revision(page, host, site, out):
    """An explicit manager edit of one submission uses the existing coauthor copy."""
    panel = _tasks(page, host)
    btn(panel.locator('.weekly-task[data-kind="manage"]'), "제출 현황").click()
    btn(panel.locator(".collection-row"), "상세").click()
    detail = page.locator(".collection-detail")
    applied = detail.locator(".collection-submission[data-current=true]")
    btn(applied, "공동 작성본으로 수정").click()
    modal = page.locator(".collection-mail-draft")
    expect(modal).to_contain_text("같은 작성 링크")
    page.screenshot(path=out / "manager-copy.png")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/draft")) as response:
        btn(modal, "작성본에 적용").click()
    assert response.value.ok, response.value.status
    target, = response.value.json()["targets"]
    original = target["applied"]
    expect(modal).not_to_be_visible()
    btn(detail, "작성본 보기").click()
    title = "온편집 공동편집"
    frame = page.frame_locator(f'iframe[title="{title}"]')
    _rendered(frame, "90명")
    expect(btn(page, "수정 제출")).to_be_enabled()
    frame.locator("#status-fit-width").click()
    expect(frame.locator("#view-status")).to_have_attribute("data-view-mode", "width")
    _point_at(page, frame.locator("#pages .page svg text").filter(has_text="9").first, "9", title=title)
    page.keyboard.press("Delete")
    page.keyboard.insert_text("5")
    _rendered(frame, "50명")
    with site.db() as db:
        assert db.execute("SELECT applied FROM hwpx_targets WHERE id=?", (target["id"],)).fetchone()[0] == original
    btn(page, "수정 제출").click()
    expect(page.locator(".submission-status")).to_contain_text("제출 완료", timeout=30000)
    with site.db() as db:
        rows = db.execute("""SELECT h.id,h.channel,t.applied FROM hwpx_submissions h
                             JOIN hwpx_targets t ON t.id=h.target WHERE t.id=? ORDER BY h.rowid""",
                          (target["id"],)).fetchall()
        assert rows[-2]["id"] == original and rows[-1]["channel"] == "coauthor"
        assert rows[-1]["applied"] == rows[-1]["id"] != original
    page.screenshot(path=out / "manager-resubmitted.png")
    print("PASS manager edits received copy in Onedit, original retained after explicit resubmission", flush=True)


def verify_revision(browser, host, code, site, out, *, office=False):
    assert site.works_lab is None
    expect.set_options(timeout=30000)
    bridge = site.work.state.onedit
    model = site.recorders[0]
    assert not office or not model.live
    stages = model.stages = VIA_OFFICE if office else DIRECT
    prior, memo, form = _examples(bridge, out)
    contexts, uploads, links, docs = [], [], {}, {}
    before, after = [], []
    transfers = {}

    def observe(tab):
        tab.set_viewport_size({"width": 1440, "height": 1000})
        tab.on("filechooser", lambda _: uploads.append(True))

    def today():
        return date.fromisoformat(PERIOD["today"])

    def download(page, result, key, count):
        raw, docs[key] = _download(page, result, out, bridge, key, expected=lambda text: _check(text, count))
        return raw

    def save():
        (out / "revision.json").write_text(json.dumps(dict(
            chrome=browser.version, mail=False, accounts=len(contexts), model=model.calls[0]["model"],
            modelCalls=len(model.calls), documents=docs, transfers=transfers, reuploads=len(uploads),
            manualEdit=MARK.strip(),
        ), ensure_ascii=False, indent=2) + "\n")

    with patch.object(collection_weekly, "today", today), patch.object(collection, "today", today):
        try:
            for step, stage in enumerate(stages):
                page = _member(browser, host, code, stage.name, f"revision{step}@example.org", enter=False,
                               login_form=out / "00-login.png" if not step else None)
                # Keep the authenticated context, not five rendered editors.
                # A new tab also checks that delivery and drafts survive closing it.
                contexts.append(page.context)
                page.set_viewport_size({"width": 1440, "height": 1000})
                if step:
                    links[step-1] = _prepare(page, host, step, form, stages=stages)
                else:
                    btn(page, "업무공간").click()
                    folder(page, "대중교통", {BASE: prior, "교통시설 운영회의.hwpx": memo})
                page.context.on("page", observe)
                page.close()
            assert len(set(links.values())) == len(stages)-1 and not model.calls
            print("PASS", len(stages), "members, unique links, no mail", flush=True)

            for step, stage in enumerate(stages):
                label = stage.level
                page = contexts[step].new_page()
                page.goto(host + "/")
                approved = [before[-1]] if step else [prior, memo]
                result, _ = _compose(page, step, model, approved, out)
                early_edit = step == 1 and not office
                if early_edit:
                    original = download(page, result, "department-original", "80명")
                    result = _edit_department(page, result, out)
                key = label + "-before"
                raw = download(page, result, key, "80명")
                before.append(raw)
                if early_edit:
                    assert _lines(original) == [line.replace(MARK, "") for line in _lines(raw)]
                    assert sum(MARK in line for line in _lines(raw)) == 1
                if step in links:
                    _submit(page, result, site, step, links[step], [], out, repeat=True,
                            edition=2 if early_edit else 1, stages=stages)
                    transfers[label] = [docs[key]["sha256"]]
                    assert _sent(site, step, stages=stages) == transfers[label]
                if not early_edit:
                    _open(page, result, out, key, count="80명")
                assert len(model.calls) == step+1 and not uploads
                page.close()
                print("PASS", label, "reviewed 80-person plan downloaded and opened", flush=True)
                save()

            links.clear()
            for context in contexts[1:]:
                page = context.new_page()
                row = _manage(_tasks(page, host), "연결 허용")
                expect(row).to_contain_text("연결됨")
                page.close()

            # In the five-step flow the manager edits after the agency has its plan.
            # Keep this private save distinct from the 80-person receipt held by the bureau.
            saved = list(before)
            if office:
                page = contexts[1].new_page()
                page.goto(host + "/")
                result = _edit_department(page, _reopen(page, 1), out)
                expect(result.locator(".weekly-saved-text")).to_contain_text(MARK.strip())
                saved[1] = download(page, result, "department-edited", "80명")
                edited = _lines(saved[1])
                assert _lines(before[1]) == [line.replace(MARK, "") for line in edited]
                assert sum(MARK in line for line in edited) == 1
                assert _sent(site, 1, stages=stages) == transfers[stages[1].level]
                assert len(model.calls) == len(stages)
                page.screenshot(path=out / "department-edited.png")
                page.close()
                print("PASS local edit after agency draft shown in saved preview, original receipt untouched", flush=True)

            for step, stage in enumerate(stages):
                label = stage.level
                page = contexts[step].new_page()
                key = label + "-after"
                if step:
                    result = _review(page, host, step, out, model, before[step-1], after[step-1])
                else:
                    task = _tasks(page, host).locator('.weekly-task[data-kind="send"]')
                    expect(task).to_contain_text("제출 완료")
                    btn(task, "저장본 열기").click()
                    result = page.locator(".weekly-plan-result")
                    _open(page, result, out, "personal-review", edit=True)
                    frame = page.frame_locator('iframe[title="온편집"]')
                    frame.locator("#status-fit-page").click()
                    expect(frame.locator("#pages .page").first).to_be_in_viewport(ratio=0.999999)
                    page.screenshot(path=out / "personal-after-onedit.png")
                    assert _sent(site, step) == transfers[label]
                    result = _reopen(page, step)
                    expect(result.locator(".weekly-saved-text")).to_contain_text("90명")
                raw = download(page, result, key, "90명")
                after.append(raw)
                assert _lines(raw) == [line.replace("80명", "90명") for line in _lines(saved[step])]
                if step == 1:
                    assert any(MARK in line for line in _lines(raw))
                if step < len(stages)-1:
                    # Neither looking up the change nor saving the new HWPX submits it.
                    assert _sent(site, step, stages=stages) == transfers[label]
                    if office and label == "bureau":
                        expect(btn(result, "실에 제출")).to_be_visible()
                        expect(btn(result, "기관에 제출")).not_to_be_visible()
                    _submit(page, result, site, step, None, transfers[label], out, repeat=True,
                            edition=1 if step else 2, stages=stages)
                    transfers[label].append(docs[key]["sha256"])
                    assert _sent(site, step, stages=stages) == transfers[label]
                if step:
                    _open(page, result, out, key, count="90명")
                    if step == 1:
                        _rendered(page.frame_locator('iframe[title="온편집"]'), MARK)
                assert len(model.calls) == len(stages)+step and not uploads
                page.close()
                print("PASS", label, "only headcount changed, exact reviewed bytes verified", flush=True)
                save()
                if office and step == 0:
                    _waiting(contexts, host, stages, out)

            for step in range(1, len(stages)):
                page = contexts[step].new_page()
                managed = _tasks(page, host).locator('.weekly-task[data-kind="manage"]')
                expect(managed).to_contain_text("1/1")
                expect(managed.locator(".weekly-downstream")).to_have_count(0)
                expect(managed).not_to_contain_text("자료 변경")
                page.reload()
                _kept_previous(page, stages[step], out, bridge, saved[step])
                page.close()
            assert not uploads and len(model.calls) == 2 * len(stages) - 1
            print("PASS all prior upper plans re-downloaded unchanged, no pending changes, no uploads", flush=True)
            _conflict(contexts, host, site, model, bridge, out / "conflict", after[-2], transfers[stages[-2].level])
            if office:
                _shared_revision(contexts[1].new_page(), host, site, out)
            assert not uploads
        finally:
            for context in contexts:
                context.close()
