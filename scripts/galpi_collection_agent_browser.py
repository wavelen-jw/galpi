"""--open --collection-agent: a normal chat turn and a local WORKS mailbox."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import sys

from playwright.sync_api import expect

from galpi.backend.runtime import Luna
from galpi.core.context import BOUNDARY, DOCUMENT_GUIDANCE
from galpi_collection_browser import _rendered
from galpi_collection_mail_browser import MANAGER, _worker
from galpi_collection_report_browser import TITLE, _samples
from galpi_panel_browser import btn
from galpi_works_browser import AGENCIES, REQUEST, _member


TASK = "이 한글 서식으로 금요일까지 47개 부처 자료를 취합해 줘. 지금까지 온 메일도 확인하고, 한 장으로 보고할 수 있게 준비해 줘."
FOLLOWUP = "대상은 가람시, 누리군 2곳으로 바꾸고 기한은 다음 주 수요일로 해 줘. 메일 없이 공동작성 링크로만 받고, AI 보고서 대신 자동 집계만 해 줘."
FORM = "교육실적-서식.hwpx"
TOOL = "prepare_collection"
QUESTIONS = (
    ("ordinary", "‘자료 제출에 협조해 주셔서 감사합니다’를 더 간결하게 다듬어 줘. 문장만 써 줘.", ""),
    ("status", "지금 얼마나 들어왔어?", "취합 현황 열기"),
    ("waiting", "아직 안 낸 곳은 어디야?", "미제출 기관 보기"),
    ("remind", "그쪽에만 한 번 더 안내해 줘.", "재안내 대상 확인"),
    ("compare", "지난번 확정한 보고와 비교하면 뭐가 달라졌지?", "직전 확정본과 비교"),
    ("yesterday", "어제보다 얼마나 늘었어?", "취합 현황 열기"),
    ("review", "보완해야 하는 곳도 있어?", "보완 기관 확인"),
    ("analysis", "제출된 내용의 주요 원인을 분석해 줘.", "AI 분석 설정"),
    ("report", "지금까지 들어온 걸로 한 장 보고서 보여줘.", "한 쪽 보고서 열기"),
    ("closing", "이제 이 취합 마감해 줘.", "마감 점검"),
)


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
        try:
            async for event in self.checked_stream(inputs, tools, final, cap):
                yield event
        except Exception as exc:
            print("Synthetic model failure", type(exc).__name__, getattr(exc,"status_code",None),
                  exc.__traceback__.tb_next.tb_lineno if exc.__traceback__.tb_next else None,flush=True)
            raise

    async def checked_stream(self, inputs, tools, final, cap):
        from galpi_collection_mixed_browser import DOCUMENT_TASK, DOCUMENT_CASES
        document = "--agent-document" in sys.argv
        task = DOCUMENT_TASK if document else TASK
        def check_ref(record):
            if "collection_ref" in record:
                if "--agent-mixed" not in sys.argv or record.pop("collection_ref") not in {"C1", "C2"}:
                    raise ValueError("Unexpected collection reference")

        users = [item["content"] for item in inputs if item.get("role") == "user"]
        if users and isinstance(users[0],list) and users[0][1:2]==[{"type":"input_text","text":DOCUMENT_GUIDANCE}]:
            users[0]=[users[0][0],*users[0][2:]]
        if len(users)>1 and "--agent-followup" not in sys.argv:
            from galpi_collection_mixed_browser import CASES
            cases = DOCUMENT_CASES if document else CASES if "--agent-mixed" in sys.argv else QUESTIONS
            if len(users)>1+len(cases) or not self.allowed:
                raise ValueError("Unexpected test sequence")
            with self.allowed[0]() as db:
                completed = {r[0]:r[1] for r in db.execute("SELECT id,question FROM turns WHERE status='completed'")}
            for i,parts in enumerate(users[1:]):
                question = cases[i][1]
                if not isinstance(parts,list) or parts[-1] != {"type":"input_text","text":question}:
                    raise ValueError("Unexpected test prompt")
                if i+2<len(users):
                    if len(parts)!=2 or not parts[0]["text"].startswith(BOUNDARY):
                        raise ValueError("Unexpected history")
                    refs=json.loads(parts[0]["text"][len(BOUNDARY):])
                    check_ref(refs[0])
                    if len(refs)!=1 or set(refs[0])!={"turn"} or completed.get(refs[0]["turn"])!=question:
                        raise ValueError("Unexpected context")
                elif len(parts)!=1:
                    raise ValueError("Unexpected data")
            users=users[:2]
        following = len(users) == 2
        if following:
            if "--agent-followup" in sys.argv and users[-1] != [{"type": "input_text", "text": FOLLOWUP}]:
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
        if question != {"type": "input_text", "text": task} or not context.get(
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
                    (task,),
                ).fetchone()
            check_ref(records[0])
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
                        views=[json.loads(i["arguments"]).get("view") for i in value["output"]
                               if i["type"]=="function_call" and i["name"]==TOOL],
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


def _public_example(browser, host, out):
    for width, height in [(1366, 768), (390, 844)]:
        page = browser.new_page(
            viewport={"width": width, "height": height},
            is_mobile=width < 500, has_touch=width < 500,
            reduced_motion="reduce", ignore_https_errors=True,
        )
        requests = []
        page.on("request", lambda request: requests.append(request.method))
        page.goto(host + "/")
        link = page.get_by_role("link", name="자료 취합 화면 보기")
        expect(link).to_be_in_viewport()
        page.screenshot(path=out / f"intro-{width}.png")
        btn(page, "정정 메일 열기").click()
        expect(page.locator(".story-total del")).to_have_text("2,021")
        btn(page, "변경안 채택").click()
        expect(page.locator(".story-total")).to_contain_text("2,031")
        expect(page.locator(".story-paper mark")).to_have_text("대체 인력이 필요한 기관부터 우선 지원")
        link.click()
        example = page.locator("#collection-example")
        expect(example).to_be_in_viewport()
        assert page.locator(".intro-page").evaluate("el => el.scrollWidth <= el.clientWidth")
        for i, (label, count) in enumerate([
            ("제출 현황", "30곳"), ("중간보고", "1,035명"), ("정정 반영", "2,031명")
        ]):
            btn(example, label).click()
            expect(btn(example, label)).to_have_attribute("aria-pressed", "true")
            expect(example.get_by_text(count, exact=False)).to_be_visible()
            preview = btn(example, label + " 화면 크게 보기")
            image = preview.locator("img")
            image.evaluate("el => el.decode()")
            assert image.evaluate("el => el.naturalWidth") >= 1000
            page.screenshot(path=out / f"example-{width}-{i}.png")
            preview.click()
            dialog = page.get_by_role("dialog", name=label + " · 자료 취합 예시")
            expect(dialog.locator("img")).to_have_attribute("src", image.get_attribute("src"))
            if i == 1:
                page.screenshot(path=out / f"expanded-{width}.png")
            if width < 500:
                panel = dialog.locator(".panel-body")
                fits = "el => el.scrollWidth <= el.clientWidth"
                assert panel.evaluate(fits)
                btn(dialog, "화면 확대").click()
                assert not panel.evaluate(fits)
                btn(dialog, "너비에 맞추기").click()
                assert panel.evaluate(fits)
                btn(dialog, "닫기").click()
            else:
                page.keyboard.press("Escape")
            expect(dialog).to_have_count(0)
        assert set(requests) == {"GET"}
        page.get_by_role("link", name="로그인하고 시작하기", exact=True).click()
        expect(page.locator("#account-email")).to_be_visible()
        expect(example).to_have_count(0)
        page.context.close()
        print("PASS public collection screenshots, read-only preview and login", width, flush=True)


def verify_collection_agent(browser, host, code, site, out):
    expect.set_options(timeout=30000)
    if os.getenv("GALPI_SYNTHETIC_WORKS_FIXTURES"):
        raise ValueError("Only generated attachments are supported")
    _public_example(browser, host, out)
    docs = _samples(site.work.state.onedit.assets)
    form = sha256(docs["request"]).hexdigest()
    (out / FORM).write_bytes(docs["request"])
    model = site.recorders[0]
    live = isinstance(model, SyntheticChatModel)
    if live:
        model.allowed = site.db, form
    lab = site.works_lab
    worker = site.work.state.collection_mail
    dispatch = {"--agent-directory","--agent-dispatch","--dispatch-compact"}.intersection(sys.argv)
    _worker(worker, worker.task.get_loop(), 5 if dispatch else None)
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
        btn(page, "첨부").click()
        with page.expect_file_chooser() as chooser:
            btn(page, "파일 첨부").click()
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

    expect(page.locator("#collection-example")).to_have_count(0)
    expect(btn(page, "자료취합")).to_be_visible()
    shot("home-restored")
    if live and "--agent-document" in sys.argv:
        from galpi_collection_mixed_browser import document_check
        return document_check(page, site, model, out, out / FORM, shot)
    if not live and {"--agent-roster","--agent-dispatch","--agent-directory","--dispatch-compact"}.intersection(sys.argv):
        from galpi_roster_browser import verify
        return verify(page, site, out, FORM, model, docs if "--agent-roster" not in sys.argv else None)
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
    expect(btn(dialog,"주소록·수신처 그룹")).not_to_be_visible()
    shot("02-review")
    page.set_viewport_size({"width":390,"height":844})
    expect(btn(dialog,"취합 시작")).to_be_in_viewport(ratio=1)
    assert dialog.evaluate("e=>e.scrollWidth<=e.clientWidth")
    shot("02-mobile-review")
    page.set_viewport_size({"width":1366,"height":768})
    passed(
        "Typed request and its attached edition survived send. Local mail supplied 47 recipients. No job yet."
    )
    btn(dialog, "취합 시작").click()
    consent = page.get_by_role("dialog", name="AI로 보낼 자료 확인", exact=True)
    expect(consent).to_be_visible(timeout=90000)
    expect(consent).to_contain_text("본문·표 텍스트 전체")
    expect(consent.get_by_label("보고 지침", exact=True)).not_to_be_visible()
    shot("03-consent")
    consent.locator(".report-optional summary").click()
    expect(consent.get_by_label("보고 지침", exact=True)).to_be_visible()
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
    if live and "--agent-mixed" in sys.argv:
        from galpi_collection_mixed_browser import run
        open_job.click()
        expect(tally).to_have_text("1/47")
        return run(page,site,model,out,form,out/FORM,dialog,shot)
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
    from tests.galpi.test_application import action
    def collect(begin,end,total):
        for i in range(begin,end):
            lab.add(110+i,requested+timedelta(minutes=110+i),"Re: "+TITLE,docs[str(i)],
                    author=AGENCIES[i],thread=REQUEST)
        if end==47:
            for i,doc in enumerate(("fix-25","guest-26")):
                lab.add(201+i,requested+timedelta(minutes=201+i),"Re: "+TITLE+" 정정",docs[doc],
                        author=AGENCIES[i],thread=REQUEST)
        btn(board,"메일 확인").click()
        expect(tally).to_have_text(f"{end}/47",timeout=120000)
        expect(board.locator(".collection-key-total")).to_contain_text(total,timeout=180000)
    collect(1,30,"1,035명")
    btn(board,"보고서 검토").click()
    review=page.get_by_role("dialog",name="보고서 검토",exact=True)
    btn(review,"현재 판본 확정").click()
    expect(review).not_to_be_visible()
    btn(dialog, "닫기").click()
    expect(card).to_contain_text("30/47")
    for idx,(intent, question, label) in enumerate(QUESTIONS):
        if live:
            model.allowed = site.db, form
            start_call=len(model.calls)
        elif intent=="ordinary":
            model.replies=["자료 제출에 감사드립니다."]
        else:
            model.replies = [
                action(TOOL, intent, title="", deadline="", names=[], count=0, mail=None,
                       report=None, continue_plan=True, view=intent),
                "현재 취합에서 확인하세요.",
            ]
        page.get_by_label("메시지", exact=True).fill(question)
        btn(page, "전송").click()
        page.locator(".transcript .actions").nth(idx+1).wait_for(state="attached",timeout=180000)
        if live:
            model.allowed=None
            views=[v for c in model.calls[start_call:] for v in c["views"]]
            print("INTENT",intent,views,flush=True)
            assert views==([] if intent=="ordinary" else [intent])
        if intent=="ordinary":
            expect(card).to_have_count(1)
            assert jobs()==original and not lab.sent
            passed("An unrelated wording request did not invoke the collection tool.")
            continue
        expect(card).to_have_count(1)
        early=intent in ("status","waiting","remind")
        expect(card.locator(".collection-brief")).to_contain_text("미제출 17곳" if early else "미제출 0곳")
        expect(card).to_contain_text("1,035명" if early else "2,031명")
        if intent=="waiting":
            expect(card.locator("details[open]")).to_contain_text(AGENCIES[30][0])
        elif intent=="compare":
            expect(card).to_contain_text("추가 17곳 · 변경 2곳 · 제외 0곳")
            expect(card).to_contain_text("변경 · 가람시, 누리군")
        elif intent=="yesterday":
            expect(card).to_contain_text("전일 대비 변동을 계산할 수 없습니다")
        if intent=="status":
            page.set_viewport_size({"width":390,"height":844})
            card.scroll_into_view_if_needed()
            assert card.evaluate("e=>e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth")
            shot("18-mobile")
            page.set_viewport_size({"width":1366,"height":940})
        shot("18-"+intent)
        btn(card,label).click()
        if intent=="waiting":
            expect(board.locator(".collection-row")).to_have_count(17)
        elif intent=="remind":
            reminder = page.get_by_role("dialog",name="미제출 기관 재안내",exact=True)
            expect(reminder).to_contain_text("17곳 · 17통")
            btn(reminder,"취소").click()
            collect(30,47,"2,031명")
        elif intent=="analysis":
            settings=page.get_by_role("dialog",name="보고 지침",exact=True)
            expect(settings.get_by_label("보고 지침",exact=True)).to_have_value(question)
            expect(btn(settings,"동의하고 한 번 작성")).to_be_visible()
            page.once("dialog",lambda d:d.accept())
            btn(settings,"지침 닫기").click()
        elif intent=="report":
            expect(reader.locator("iframe")).to_have_attribute("data-ready","true",timeout=60000)
            expect(frame.locator("#pages .page")).to_have_count(1)
            _rendered(frame,"2,031명")
            shot("18-reader")
            with page.expect_response(lambda r: r.url.endswith("/download") and "/files/" in r.url) as response:
                with page.expect_download() as saved:
                    btn(reader,"HWPX 다운로드").click()
            path=out/"18-final.hwpx"
            saved.value.save_as(path)
            assert response.value.ok and path.read_bytes()==response.value.body()
            print("HWPX SHA256",sha256(path.read_bytes()).hexdigest(),flush=True)
            btn(reader,"보고서 닫기").click()
        elif intent=="closing":
            closing=page.get_by_role("dialog",name="마감 전 확인",exact=True)
            expect(closing).to_contain_text("47/47곳 반영")
            expect(btn(closing,"확정하고 마감")).to_be_enabled()
            btn(closing,"확정하고 마감").click()
            expect(btn(board,"취합 재개")).to_be_visible()
        btn(dialog,"닫기").click()
        assert not lab.sent and jobs()==original
        passed("Follow-up "+intent+" used the same job. No automatic dispatch or closing.")
    expect(card).to_contain_text("취합 마감")
    shot("18-closed")
    calls=len(model.calls if live else model.inputs)
    if not live:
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
        expect(btn(dialog,"주소록·수신처 그룹")).to_be_visible()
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
