"""Single synthetic recipient and actual read-only Galpi/Onedit web session."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from playwright.sync_api import expect

from galpi import collection, collection_compile, collection_receipts, collection_report
from galpi_collection_browser import _rendered
from galpi_collection_mail_browser import _expand_book
from galpi_panel_browser import btn
from galpi_works_browser import _member


def verify_reader(browser, host, code, site, out, fixture, *, retry):
    email = "reader@example.org"
    page = _member(browser, host, code, "취합 담당자", email, enter=False)
    bridge = site.work.state.onedit
    with site.db() as db:
        owner = db.execute("SELECT workspace FROM galpi_accounts WHERE email=?", (email,)).fetchone()[0]
    form = fixture.read_bytes()
    job = collection.create(bridge.store, owner, collection.Start(
        requestId="reader", title="교육 조사", names=["가람시"], deadline=collection.today()+timedelta(days=7)
    ), "교육 조사.hwpx", form)
    with bridge.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        target = db.execute("SELECT id FROM hwpx_targets WHERE collection=?", (job,)).fetchone()[0]
        collection_receipts.connect(db, job, dict(title="교육 조사", addresses={"test@example.org": "가람시"}))
    collection_receipts.receive(bridge.store, owner, job, dict(
        sender="test@example.org", stamp=1001, target=target, subject="교육 조사", threaded=True,
        reason="", correction=False), "교육.hwpx", form, "synthetic")
    with ThreadPoolExecutor(1) as pool:
        pool.submit(asyncio.run, collection_report.build(bridge, job)).result()
    collection_compile.build(bridge, job)
    board = page.locator(".collection-board")
    reader = page.locator("dialog.collection-reader")
    trigger = "한 쪽 보고서 열기"
    print("Chrome", browser.version, flush=True)

    def visible(label, text="교육 조사 종합결과"):
        expect(reader.locator("iframe")).to_have_attribute("data-ready", "true", timeout=60000)
        expect(reader.locator(".document-opening")).to_have_count(0)
        frame = reader.frame_locator("iframe")
        expect(frame.locator("html[data-galpi-reader]")).to_have_count(1)
        for selector in ("#main-menu", "#format-bar", "#toolbar"):
            expect(frame.locator(selector)).to_be_hidden()
        expect(frame.locator("#pages .page")).to_have_count(1)
        _rendered(frame, text)
        expect(frame.locator("#pages .page svg").first).to_be_visible()
        page.screenshot(path=out / (label + ".png"))
        print("PASS", label, "body, one page, reader mode, no editing bars", flush=True)

    def close(kind="보고서"):
        btn(reader, kind + " 닫기").click()
        expect(reader).to_have_count(0)

    btn(page, "자료 취합").click()
    if retry:
        page.locator(".collection-job").filter(has_text="교육 조사").click()
        held = []
        page.route("**/onedit/plan", lambda route: held.append(route), times=1)
        btn(board, trigger).click()
        alert = reader.get_by_role("alert")
        expect(alert).to_contain_text("문서 열기 응답이 지연", timeout=65000)
        assert len(held) == 1 and held[0].request.post_data_json["readonly"] is True
        expect(reader.locator(".document-opening")).to_have_count(0)
        expect(reader.locator("iframe")).to_have_count(0)
        page.screenshot(path=out / "timeout.png")
        with page.expect_download() as download:
            btn(reader, "HWPX 다운로드").click()
        download.value.save_as(out / "report.hwpx")
        with page.expect_request("**/onedit/plan") as replay:
            btn(alert, "다시 열기").click()
        assert replay.value.post_data_json["source"] == held[0].request.post_data_json["source"]
        visible("retry")
        held[0].abort()
        btn(reader, "크게 읽기").click()
        visible("late-failure")
        close()

        btn(board, "취합 목록").click()
        page.route("**/chats?document=true", lambda route: route.fulfill(status=503, json={}), times=1)
        btn(page.locator(".collection-task"), trigger).click()
        expect(btn(alert, "다시 열기")).to_be_visible()
        # A dashboard poll must not unmount the error or discard this edition.
        with page.expect_response(lambda r: r.url.endswith("/collections/" + job) and r.request.method == "GET"):
            pass
        btn(alert, "다시 열기").click()
        visible("binding-retry")
        close()
    else:
        btn(page.locator(".collection-task"), trigger).click()
        visible("list")
        close()
        btn(board, trigger).click()
        visible("dashboard")
        close()

        btn(board, "제출본 열기").first.click()
        visible("submission", "행정팀")
        close("제출본")
        _expand_book(board.locator(".collection-aggregate"))
        btn(board, "전체취합본 열기").click()
        visible("aggregate", "행정팀")
        close("전체취합본")

    page.context.close()
