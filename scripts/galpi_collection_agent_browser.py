"""--open --collection-agent: a normal chat turn and a local WORKS mailbox."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import sys

from playwright.sync_api import expect

from galpi.backend.runtime import Luna
from galpi.core.context import BOUNDARY
from galpi_collection_browser import _rendered
from galpi_collection_mail_browser import MANAGER, _worker
from galpi_collection_report_browser import TITLE, _samples
from galpi_panel_browser import btn
from galpi_works_browser import AGENCIES, REQUEST, _member


TASK = "이 한글 서식으로 금요일까지 47개 부처 자료를 취합해 줘. 지금까지 온 메일도 확인하고, 한 장으로 보고할 수 있게 준비해 줘."
FOLLOWUP = "대상은 가람시, 누리군 2곳으로 바꾸고 기한은 다음 주 수요일로 해 줘. 메일 없이 공동작성 링크로만 받고, AI 보고서 대신 자동 집계만 해 줘."
FORM = "교육실적-서식.hwpx"
TOOL = "prepare_collection"


class SyntheticChatModel(Luna):
    """Opt-in, one generated form in an empty test account. No report calls."""

    def __init__(self, out):
        super().__init__()
        if os.getenv("GALPI_TEST_PG") != "1" or not os.getenv("PGHOST", "").startswith(
            "/tmp/galpi-check."
        ):
            raise ValueError("Use scripts/isolated_postgres.sh")
        self.path = out / "chat-calls.json"
        self.calls = []
        self.allowed = None

    async def stream(self, inputs, tools, final, cap):
        users = [item["content"] for item in inputs if item.get("role") == "user"]
        following = len(users) == 2 and "--agent-followup" in sys.argv
        if following:
            if users[-1] != [{"type": "input_text", "text": FOLLOWUP}]:
                raise ValueError("Unexpected follow-up input")
            users.pop()
        if (
            not self.allowed
            or len(users) != 1
            or not isinstance(users[0], list)
            or len(users[0]) != 2
        ):
            raise ValueError("Expected only the synthetic chat and its attachment")
        context, question = users[0]
        if question != {"type": "input_text", "text": TASK} or not context.get(
            "text", ""
        ).startswith(BOUNDARY):
            raise ValueError("Unexpected test question")
        records = json.loads(context["text"][len(BOUNDARY) :])
        # The context builder prefixes a prior exchange with its turn ID.
        db_factory, digest = self.allowed
        if following:
            with db_factory() as db:
                previous = db.execute(
                    "SELECT id FROM turns WHERE question=? AND status='completed'",
                    (TASK,),
                ).fetchone()
            if not previous or records.pop(0) != {"turn": previous[0]}:
                raise ValueError("Unexpected previous turn")
        if len(records) != 1 or records[0].get("name") != FORM:
            raise ValueError("Unexpected reference data")
        with db_factory() as db:
            item = db.execute(
                "SELECT hash FROM sources WHERE id=? AND approved=1",
                (records[0]["source"],),
            ).fetchone()
        if not item or item[0] != digest:
            raise ValueError("Only the generated HWPX may be used")
        async for event, value in super().stream(inputs, tools, final, cap):
            if event == "response":
                self.calls.append(
                    dict(
                        model=value["model"],
                        status=value["status"],
                        tools=[
                            i["name"]
                            for i in value["output"]
                            if i["type"] == "function_call"
                        ],
                        output_sha256=sha256(
                            json.dumps(value["output"], sort_keys=True).encode()
                        ).hexdigest(),
                    )
                )
                self.path.write_text(json.dumps(self.calls, indent=2) + "\n")
            yield event, value


def verify_collection_agent(browser, host, code, site, out):
    expect.set_options(timeout=30000)
    if os.getenv("GALPI_SYNTHETIC_WORKS_FIXTURES"):
        raise ValueError("Only generated attachments are supported")
    docs = _samples(site.work.state.onedit.assets)
    form = sha256(docs["request"]).hexdigest()
    (out / FORM).write_bytes(docs["request"])
    model = site.recorders[0]
    live = isinstance(model, SyntheticChatModel)
    if live:
        model.allowed = site.db, form
    lab = site.works_lab
    worker = site.work.state.collection_mail
    _worker(
        worker, worker.task.get_loop()
    )  # The browser's initial check must perform the import.
    now = datetime.now(timezone.utc)
    requested = now - timedelta(days=1)
    lab.add(REQUEST, requested, TITLE, docs["request"], recipients=AGENCIES)
    lab.add(
        101,
        requested + timedelta(minutes=1),
        "Re: " + TITLE,
        docs["0"],
        author=AGENCIES[0],
        thread=REQUEST,
    )
    day = now.astimezone(timezone(timedelta(hours=9))).date()
    friday = (day + timedelta(days=(4 - day.weekday()) % 7)).isoformat()
    page = _member(
        browser, host, code, *MANAGER, enter=False, login_form=out / "login.png"
    )
    dialog = page.get_by_role("dialog", name="자료 취합", exact=True)
    sent = page.locator(".collection-sent").filter(has_text=TITLE)
    board = page.locator(".collection-board")
    tally = board.locator(".collection-total")
    preview = btn(page, "취합 내용 확인")
    open_job = btn(page, "취합 현황 열기")
    checks = []

    def passed(label):
        print("PASS", label, flush=True)
        checks.append(label)

    def shot(label):
        visible = page.evaluate(
            "() => JSON.stringify([document.body.innerText,localStorage,sessionStorage])"
        )
        assert not any(
            secret in visible
            for secret in (lab.secret, *lab.access, *lab.refresh, *lab.files)
        )
        page.screenshot(path=out / (label + ".png"))

    def jobs():
        with site.db() as db:
            return [
                r[0] for r in db.execute("SELECT id FROM hwpx_collections ORDER BY id")
            ]

    if "--collection-home" in sys.argv:
        assert not live
        form_start = btn(page, "한글 서식으로 시작")
        mail_start = btn(page, "보낸 메일로 시작")
        for width, height in [(1366, 768), (390, 844), (320, 640)]:
            page.set_viewport_size({"width": width, "height": height})
            expect(mail_start).to_be_visible()
            shot(f"home-{width}")
            expect(form_start).to_be_in_viewport(ratio=1)
            expect(mail_start).to_be_in_viewport(ratio=1)
            assert page.locator(".collection-feature").evaluate(
                "e=>e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth"
            )
        assert not jobs() and not lab.calls
        passed(
            "Desktop and mobile first screens show both starts without reading mail."
        )
        page.set_viewport_size({"width": 390, "height": 844})
        btn(page, "빠른 시작 숨기기").click()
        expect(form_start).to_be_hidden()
        btn(page, "빠른 시작 보기").click()
        form_start.click()
        expect(dialog.locator(".collection-create")).to_be_visible()
        with page.expect_file_chooser() as chooser:
            btn(dialog, "기기에서 선택").click()
        chooser.value.set_files(out / FORM)
        expect(dialog.get_by_label("취합명", exact=True)).to_have_value(FORM[:-5])
        dialog.get_by_label("제출 기한", exact=True).fill(friday)
        dialog.get_by_label("대상 기관", exact=True).fill("가람시\n누리군")
        shot("mobile-setup")
        btn(dialog, "취합 시작").click()
        expect(tally).to_have_text("0/2")
        btn(dialog, "닫기").click()
        btn(page, "기관 자료 취합").click()
        expect(dialog.locator(".collection-task")).to_contain_text(FORM[:-5])
        btn(dialog, "닫기").click()
        assert len(jobs()) == 1 and not lab.calls
        passed(
            "Started a two-agency job from a device on mobile and found it in my jobs."
        )
        page.set_viewport_size({"width": 1366, "height": 768})
        mail_start.click()
        expect(btn(dialog, "네이버웍스 연결")).to_be_visible()
        expect(dialog.locator(".collection-create")).to_have_count(0)
        shot("connect")
        with page.expect_popup() as popup:
            btn(dialog, "네이버웍스 연결").click()
        if not popup.value.is_closed():
            popup.value.wait_for_event("close")
        expect(sent).to_be_visible()
        btn(page.get_by_role("dialog", name="보낸 요청 메일 선택"), "닫기").click()
        btn(dialog, "닫기").click()
        mail_start.click()
        sent.click()
        expect(dialog.locator(".collection-roster summary")).to_contain_text("47곳")
        expect(dialog.get_by_label("취합명", exact=True)).to_have_value(TITLE)
        assert len(jobs()) == 1
        shot("mail-setup")
        btn(dialog, "취합 시작").click()
        expect(tally).to_have_text("1/47", timeout=90000)
        expect(
            board.locator(".collection-row").filter(has_text=AGENCIES[0][0])
        ).to_contain_text("메일")
        shot("mail-board")
        assert len(jobs()) == 2 and not model.inputs
        passed("First connection and linked mail start imported 1/47. No model calls.")
        btn(dialog, "닫기").click()
        # A deployment without a mail connection must still expose the HWPX path.
        page.route(
            "**/collections/mail",
            lambda route: route.fulfill(
                json={"imap": False, "works": {"available": False, "connected": False}}
            ),
        )
        page.reload()
        expect(page.locator(".collection-feature")).to_contain_text("기관별 작성 링크")
        expect(mail_start).to_have_count(0)
        form_start.click()
        expect(dialog.locator(".collection-create")).to_be_visible()
        btn(dialog, "닫기").click()
        with page.expect_file_chooser() as chooser:
            btn(page, "자료로 보고서 작성").click()
        chooser.value.set_files(out / FORM)
        expect(page.get_by_text("본문 추출 완료").first).to_be_visible()
        expect(page.get_by_label("메시지", exact=True)).to_have_attribute(
            "placeholder", "예) 이 서식으로 금요일까지 기관별 자료를 취합해 줘"
        )
        shot("chat-example")
        assert len(jobs()) == 2 and not model.inputs
        passed(
            "Mail-free setup and chat example are available without automatic submission."
        )
        (out / "home.json").write_text(
            json.dumps(
                dict(browser=browser.version, mailbox="local HTTPS", checks=checks),
                indent=2,
            )
        )
        return

    def send(task, mail):
        if not live:
            from tests.galpi.test_application import action

            names = [] if mail else ["가람시", "누리군"]
            model.replies = [
                action(
                    TOOL,
                    "mail" if mail else "form",
                    title="",
                    deadline="금요일",
                    names=names,
                    count=47 if mail else 0,
                    mail=mail,
                    report=mail,
                ),
                "요청하신 취합 내용을 정리했습니다.",
            ]
        page.get_by_role("combobox", name="대화 모델").select_option("luna")
        with page.expect_file_chooser() as chooser:
            btn(page, "자료로 보고서 작성").click()
        chooser.value.set_files(out / FORM)
        expect(page.get_by_text("본문 추출 완료").first).to_be_visible()
        page.get_by_label("메시지", exact=True).fill(task)
        btn(page, "전송").click()
        if live:
            page.locator(".transcript .actions").first.wait_for(
                state="attached", timeout=240000
            )
        expect(preview).to_be_visible()
        if live:
            assert any(TOOL in call["tools"] for call in model.calls)
            model.allowed = None
        else:
            assert not model.replies

    if live or "--agent-followup" in sys.argv:
        # Set up the same state as an already linked manager, using local OAuth only.
        btn(page, "자료 취합").click()
        with page.expect_popup() as popup:
            btn(dialog, "보낸 메일에서 회신 모으기").click()
        if not popup.value.is_closed():
            popup.value.wait_for_event("close")
        expect(sent).to_be_visible()
        btn(page.get_by_role("dialog", name="보낸 요청 메일 선택"), "닫기").click()
        btn(dialog, "닫기").click()
    before = lab.calls.copy()
    send(TASK, True)
    assert not jobs() and lab.calls == before
    calls = len(model.calls if live else model.inputs)
    card = page.get_by_role("region", name="대화에서 자료 취합")
    expect(card).to_contain_text("47곳")
    expect(card).to_contain_text(friday)
    expect(card).to_contain_text("시작 후 확인 창")
    page.set_viewport_size({"width": 1366, "height": 940})
    shot("01-chat")
    page.set_viewport_size({"width": 390, "height": 844})
    preview.scroll_into_view_if_needed()
    assert card.evaluate(
        "e=>e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth"
    )
    shot("01-mobile")
    page.set_viewport_size({"width": 1366, "height": 768})
    if "--agent-followup" in sys.argv:
        if live:
            model.allowed = site.db, form
        else:
            from tests.galpi.test_application import action

            model.replies = [
                action(
                    TOOL,
                    "update",
                    title="",
                    deadline="다음 주 수요일",
                    names=["가람시", "누리군"],
                    count=2,
                    mail=False,
                    report=False,
                    continue_plan=True,
                    roster_change="replace",
                ),
                "대상과 기한을 바꿨습니다.",
            ]
        wednesday = (day + timedelta(days=9 - day.weekday())).isoformat()
        page.get_by_label("메시지", exact=True).fill(FOLLOWUP)
        btn(page, "전송").click()
        page.locator(".transcript .actions").nth(1).wait_for(
            state="attached", timeout=240000
        )
        if live:
            model.allowed = None
        expect(card).to_have_count(1)
        expect(card).to_contain_text(wednesday)
        expect(card).to_contain_text("2곳")
        shot("02-revised")
        preview.click()
        expect(dialog.get_by_label("대상 기관", exact=True)).to_have_value(
            "가람시\n누리군"
        )
        expect(dialog.get_by_label("제출 기한", exact=True)).to_have_value(wednesday)
        expect(dialog.get_by_role("radio", name="자동 집계")).to_be_checked()
        expect(dialog.locator(".collection-source b")).to_contain_text(FORM)
        assert not jobs() and lab.calls == before
        shot("03-revised-form")
        btn(dialog, "취합 시작").click()
        expect(tally).to_have_text("0/2")
        assert len(jobs()) == 1 and lab.calls == before
        passed(
            "Follow-up replaced roster, date, mail and AI choices, retaining the exact HWPX."
        )
        (out / "collection-agent.json").write_text(
            json.dumps(
                dict(
                    browser=browser.version,
                    model="live" if live else "fixture",
                    mailbox="local HTTPS",
                    form_sha256=form,
                    wednesday=wednesday,
                    checks=checks,
                ),
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
        return
    preview.click()
    if not live:
        with page.expect_popup() as popup:
            btn(dialog, "네이버웍스 연결").click()
        if not popup.value.is_closed():
            popup.value.wait_for_event("close")
        expect(sent).to_be_visible()
        passed(
            "First-time local OAuth returned to mail selection without dropping the chat plan."
        )
    sent.click()
    expect(dialog.get_by_label("취합명", exact=True)).to_have_value(TITLE)
    expect(dialog.get_by_label("제출 기한", exact=True)).to_have_value(friday)
    expect(dialog.locator(".collection-roster summary")).to_contain_text("47곳")
    expect(dialog.locator(".collection-source option:checked")).to_contain_text(FORM)
    expect(dialog.get_by_role("radio", name="AI 한 쪽 작성")).to_be_checked()
    assert not jobs()
    shot("02-review")
    passed(
        "Typed request and its attached edition survived send. Local mail supplied 47 recipients. No job yet."
    )
    btn(dialog, "취합 시작").click()
    consent = page.get_by_role("dialog", name="AI로 보낼 자료 확인", exact=True)
    expect(consent).to_be_visible(timeout=90000)
    expect(consent).to_contain_text("본문·표 텍스트 전체")
    shot("03-consent")
    btn(consent, "자동 집계만 사용").click()
    expect(tally).to_have_text("1/47", timeout=120000)
    row = board.locator(".collection-row").filter(has_text=AGENCIES[0][0])
    expect(row).to_contain_text("메일")
    original = jobs()
    assert len(original) == 1
    reply = sha256(docs["0"]).hexdigest()
    with site.db() as db:
        row_info = db.execute(
            """SELECT c.deadline,form.name,form.hash,answer.hash,COALESCE(r.destination,'')
               FROM hwpx_collections c JOIN sources form ON form.id=c.template
               JOIN hwpx_targets t ON t.collection=c.id JOIN hwpx_submissions a ON a.id=t.applied
               JOIN sources answer ON answer.id=a.source LEFT JOIN collection_report_runs r ON r.job=c.id
               WHERE c.id=? AND t.name=?""",
            (original[0], AGENCIES[0][0]),
        ).fetchone()
        assert row_info and tuple(row_info) == (friday, FORM, form, reply, "")
    shot("04-board")
    btn(row, "제출본 열기").click()
    reader = page.locator(".collection-reader")
    expect(reader.locator("iframe")).to_have_attribute(
        "data-ready", "true", timeout=60000
    )
    _rendered(reader.frame_locator("iframe"), "교육 20명")
    shot("05-response")
    btn(reader, "제출본 닫기").click()
    passed(
        "Initial import retrieved the existing 20-person reply. Opened in Onedit without AI reporting consent."
    )
    btn(dialog, "닫기").click()
    expect(open_job).to_be_visible()
    expect(card).to_contain_text("1/47")
    report = btn(card, "한 쪽 보고서 열기")
    expect(report).to_be_visible(timeout=120000)
    previous = page.locator(".collection-original")
    expect(previous.locator("summary")).to_be_visible()
    expect(previous.locator(".markdown")).to_be_hidden()
    shot("06-card")
    previous.locator("summary").click()
    expect(previous.locator(".markdown")).to_be_visible()
    previous.locator("summary").click()
    passed("Live counts took priority while the original answer remained available.")
    report.click()
    expect(reader.locator("iframe")).to_have_attribute(
        "data-ready", "true", timeout=60000
    )
    frame = reader.frame_locator('iframe[title="온편집 한 쪽 보고서"]')
    expect(frame.locator("#pages .page")).to_have_count(1)
    _rendered(frame, "20명")
    shot("06-report")
    btn(reader, "보고서 닫기").click()
    btn(dialog, "닫기").click()
    passed(
        "The linked chat card opened the current one-page aggregate without a new model call."
    )
    page.reload()
    page.locator("#chat-sidebar .thread-item .chat-row").filter(
        has_text="이 한글 서식"
    ).first.click()
    open_job.click()
    expect(tally).to_have_text("1/47")
    assert jobs() == original and len(model.calls if live else model.inputs) == calls
    passed(
        "Reopened the same job from chat after reload. No duplicate or extra model request."
    )
    if not live:
        btn(dialog, "닫기").click()
        page.locator("#chat-sidebar .new-chat").click()
        send("이 서식으로 가람시, 누리군에서 금요일까지 자료를 받아 줘.", False)
        preview.click()
        expect(dialog.get_by_label("대상 기관", exact=True)).to_have_value(
            "가람시\n누리군"
        )
        expect(dialog.get_by_label("제출 기한", exact=True)).to_have_value(friday)
        expect(dialog.get_by_role("radio", name="자동 집계")).to_be_checked()
        expect(dialog.locator(".collection-source b")).to_contain_text(FORM)
        shot("07-named")
        btn(dialog, "취합 시작").click()
        expect(tally).to_have_text("0/2")
        assert len(jobs()) == 2
        passed(
            "A named roster used the chat HWPX without opening mail, even with a linked account."
        )
        btn(dialog, "닫기").click()
        page.locator("#chat-sidebar .new-chat").click()
        send(TASK, True)
        from tests.galpi.test_application import action

        model.replies = [
            action(
                TOOL,
                "exclude",
                title="",
                deadline="",
                names=["누리군"],
                count=46,
                mail=None,
                report=None,
                continue_plan=True,
                roster_change="remove",
            ),
            "누리군을 제외했습니다.",
        ]
        page.get_by_label("메시지", exact=True).fill("누리군은 빼고 46곳만 해 줘")
        btn(page, "전송").click()
        expect(card).to_contain_text("46곳")
        preview.click()
        sent.click()
        expect(dialog.locator(".collection-roster summary")).to_contain_text("46곳")
        expect(dialog.locator(".collection-plan-count")).to_contain_text("누리군")
        dialog.locator(".collection-roster summary").click()
        expect(
            dialog.get_by_label(AGENCIES[1][1] + " 기관명", exact=True)
        ).to_have_value("")
        assert len(jobs()) == 2
        passed("A removed agency was not silently restored from the mail recipients.")
    result = dict(
        browser=browser.version,
        model="live" if live else "fixture",
        mailbox="local HTTPS",
        form_sha256=form,
        reply_sha256=reply,
        chat_requests=calls,
        friday=friday,
        checks=checks,
    )
    (out / "collection-agent.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    )
