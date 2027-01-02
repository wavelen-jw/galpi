"""Synthetic participant preview and the two weekly report starting paths."""
from datetime import timedelta
from urllib.parse import urlsplit

from playwright.sync_api import expect

from galpi import collection
from galpi_panel_browser import btn
from galpi_works_browser import _member


def verify_entry(browser, host, code, site, out, fixture):
    email = "manager@example.org"
    page = _member(browser, host, code, "총괄자", email, enter=False)
    page.set_default_timeout(10000)
    print("Chrome", browser.version, flush=True)
    with site.db() as db:
        owner = db.execute("SELECT workspace FROM galpi_accounts WHERE email=?", (email,)).fetchone()[0]
    job = collection.create(site.work.state.onedit.store, owner, collection.Start(
        requestId="preview", title="교육 조사", names=["가람시", "누리군"],
        deadline=collection.today() + timedelta(days=7)
    ), "교육 조사.hwpx", fixture.read_bytes())

    def snapshot():
        with site.db() as db:
            return [tuple(row) for row in db.execute("""
                SELECT t.id,t.doc,t.link_seed,t.applied,t.dirty,h.id FROM hwpx_targets t
                LEFT JOIN hwpx_submissions h ON t.id=h.target WHERE t.collection=? ORDER BY t.ordinal
            """, (job,)).fetchall()]

    def shot(name):
        page.screenshot(path=out / (name + ".png"))
        print("PASS", name, flush=True)

    try:
        sidebar = page.locator("#chat-sidebar")
        btn(sidebar, "문서 취합").click()
        page.locator(".collection-job").filter(has_text="교육 조사").click()
        board = page.locator(".collection-board")
        links = board.get_by_role("link", name="제출 화면", exact=True)
        expect(links).to_have_count(2)
        addresses = links.evaluate_all("nodes=>nodes.map(a=>a.href)")
        assert len(set(addresses)) == 2 and all("#join=" in link for link in addresses)
        before = snapshot()
        assert len(before) == 2 and all(not any(row[3:]) for row in before)
        shot("dashboard")
        calls = []

        def record(request):
            path = urlsplit(request.url).path
            if "/guest/" in path or request.method != "GET" and not path.endswith("/access"):
                calls.append(request.method)

        page.on("request", record)
        preview = page.locator("dialog.intake-preview")
        btn(board, "제출자 화면 미리보기").click()
        expect(btn(preview, "참여하기")).to_be_disabled()
        expect(preview.locator("form,a")).to_have_count(0)
        shot("personal")
        preview.locator("select").select_option(value="")
        expect(btn(preview, "개인 제출 링크 받기")).to_be_disabled()
        expect(preview.locator("input:disabled")).to_have_count(4)
        shot("group")
        btn(preview, "닫기").click()
        page.remove_listener("request", record)
        assert not calls, calls
        assert before == snapshot() and addresses == links.evaluate_all("nodes=>nodes.map(a=>a.href)")
        print("PASS no registration, guest requests, submission, revision, link or count changes", flush=True)
        controls = board.locator(".intake-controls")
        controls.locator("summary").click()
        mode = controls.get_by_role("checkbox", name="PC 한/글 파일로만 제출받기")
        with page.expect_response(lambda r: r.url.endswith("/access") and r.request.post_data_json["action"] == "mode"):
            mode.click()
        expect(mode).to_be_checked()
        btn(board, "제출자 화면 미리보기").click()
        expect(btn(preview, "PC 한/글 파일 제출")).to_be_disabled()
        expect(btn(preview, "참여하기")).to_have_count(0)
        shot("upload-only")
        btn(preview, "닫기").click()
        mode.click()
        expect(mode).not_to_be_checked()
        assert before == snapshot() and addresses == links.evaluate_all("nodes=>nodes.map(a=>a.href)")
        btn(board, "취합 목록").click()
        btn(page.locator(".collection-jobs"), "주간업무보고").click()
        home = page.locator(".weekly-home")
        expect(home.get_by_text("기존 문서 사용", exact=True)).to_be_visible()
        shot("weekly")
        btn(home, "과 주간계획 작성").click()
        btn(page, "업무공간에서 자료 관리").click()
        if not page.locator(".space-grid").is_visible():
            btn(sidebar, "내 업무공간 전체").click()
        btn(page, "새 업무공간").last.click()
        page.get_by_label("업무공간 이름", exact=True).fill("기존 계획")
        btn(page, "만들기").click()
        expect(btn(page, "주간계획으로 돌아가기")).to_be_visible()
        with page.expect_file_chooser() as chooser:
            btn(page, "파일 올리기").first.click()
        chooser.value.set_files(dict(name="행정팀.hwpx", mimeType="application/hwp+zip", buffer=fixture.read_bytes()))
        expect(page.get_by_text("행정팀.hwpx", exact=True).first).to_be_visible()
        btn(page, "주간계획으로 돌아가기").click()
        plan = page.locator(".department-plan")
        expect(plan).to_contain_text("행정팀.hwpx")
        plan.get_by_label("행정팀.hwpx").check()
        expect(plan).to_contain_text("한글 파일 1개 선택")
        expect(plan.locator(".plan-consent input:checked")).to_have_count(0)
        shot("existing")
        btn(plan, "주간업무보고").click()
        btn(home, "담당자·부서에 제출 요청").click()
        with page.expect_file_chooser() as chooser:
            btn(page, "기기에서 선택").click()
        chooser.value.set_files(fixture)
        page.get_by_label("제출할 담당자·부서", exact=True).fill("행정팀\n기획팀")
        expect(btn(page, "주간보고 시작")).to_be_enabled()
        shot("request")
        btn(page, "주간보고 시작").click()
        expect(board.locator(".collection-row")).to_have_count(2)
        shot("requested")
        assert before == snapshot()
    except Exception:
        page.screenshot(path=out / "failure.png")
        raise
    finally:
        page.context.close()
