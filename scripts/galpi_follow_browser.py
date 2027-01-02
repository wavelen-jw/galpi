"""Exercise the host close sequence and personal HWPX picker against isolated storage."""
from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import btn, signup


def verify(p, code, out, site, save_doc):
    p.set_default_timeout(8000)
    signup(p,code,"follow@example.org","가상 담당")
    p.get_by_role("combobox", name="대화 모델").select_option("solar")
    closes=[]
    def observe(r):
        if r.url.endswith("/onedit/close"):
            sid=r.request.post_data_json["sessionId"]
            with site.work.state.store.db() as db:
                active = db.execute("SELECT 1 FROM editor_transient WHERE sid=?", (sid,)).fetchone()
            closes.append((r.status, bool(active) or sid in site.work.state.onedit.sessions))
            print("close status, still active",closes[-1])
    p.on("response",observe)
    try:
        p.get_by_text("한글문서 편집", exact=True).first.click()
        btn(p,"새 빈 문서로 시작하기").click()
        expect(p.locator(".doc-selection strong")).to_contain_text("편집 중",timeout=45000)
        save_doc(p,"빈 원본")
        expect(p.locator(".editor-status")).to_contain_text("빈 원본.hwpx")
        btn(p,"저장 옵션").click()
        btn(p,"사본으로 저장").click()
        dialog=p.get_by_role("dialog",name="사본으로 저장")
        dialog.get_by_label("파일명").fill("별도 사본")
        btn(dialog,"사본으로 저장").click()
        expect(dialog).to_have_count(0)
        expect(p.locator(".editor-status")).to_contain_text("별도 사본.hwpx")
        with p.expect_response(lambda r:r.url.endswith("/onedit/close")):
            btn(p,"문서 닫기").click()
        p.wait_for_timeout(500)
        with site.work.state.store.db() as db:
            print("saved", [tuple(r) for r in db.execute("SELECT name,status,version FROM sources")])
        p.get_by_text("한글문서 편집",exact=True).first.click()
        btn(p,"새 빈 문서로 시작하기").click()
        expect(p.locator(".doc-selection strong")).to_contain_text("편집 중",timeout=45000)
        blank=p.frame_locator(".onedit-pane:not(.tucked) iframe").locator("#pages svg").first
        blank.click(position={"x":140,"y":130},force=True)
        p.keyboard.type("Merge example")
        save_doc(p,"본문 원본")
        expect(p.locator(".editor-status")).to_contain_text("본문 원본.hwpx")
        with p.expect_response(lambda r:r.url.endswith("/onedit/close")):
            btn(p,"문서 닫기").click()
        def in_folder():
            btn(p,"+ 새 폴더").click()
            p.get_by_label("새 폴더 이름").fill("시험 부서")
            btn(p,"폴더 만들기").click()
            expect(p.locator(".save-location option:checked")).to_contain_text("시험 부서")

        p.get_by_text("한글문서 편집",exact=True).first.click()
        btn(p,"새 빈 문서로 시작하기").click()
        expect(p.locator(".doc-selection strong")).to_contain_text("편집 중",timeout=45000)
        save_doc(p,"공간 빈 문서",in_folder)
        expect(p.locator(".editor-status")).to_contain_text("공간 빈 문서.hwpx")
        blank.click(position={"x":140,"y":130},force=True)
        p.keyboard.type("Second source")
        expect(p.locator(".editor-status")).to_contain_text("임시 저장됨",timeout=15000)
        btn(p,"저장 옵션").click()
        btn(p,"사본으로 저장").click()
        dialog.get_by_label("파일명").fill("공간 본문 사본")
        expect(dialog.locator(".save-location option:checked")).to_contain_text("시험 부서")
        btn(dialog,"사본으로 저장").click()
        expect(dialog).to_have_count(0)
        expect(p.locator(".editor-status")).to_contain_text("공간 본문 사본.hwpx")
        with p.expect_response(lambda r:r.url.endswith("/onedit/close")):
            btn(p,"문서 닫기").click()
        p.locator("#chat-sidebar").get_by_text("시험 부서",exact=True).click()
        btn(p.locator("#library"),"이 공간으로 AI 대화").click()
        btn(p,"첨부").click()
        btn(p.locator(".attach-menu"),"파일 합치기").click()
        picker=p.locator(".weekly-compile select").first
        expect(picker).to_be_visible()
        p.wait_for_timeout(750)
        print("options",picker.inner_text())
        p.screenshot(path=out/"picker.png")
        assert closes and all(s==200 and not active for s,active in closes)
        for title in ("빈 원본", "별도 사본", "본문 원본", "공간 빈 문서", "공간 본문 사본"):
            expect(picker).to_contain_text(title+".hwpx")
        for title in ("빈 원본", "본문 원본"):
            picker.select_option(value=picker.locator("option").filter(has_text=title+".hwpx").get_attribute("value"))
        with p.expect_response("**/weekly-compile",timeout=60000) as merged:
            btn(p,"문서 합치기").click()
        r=merged.value
        print("merge",r.status,r.json().get("error"),r.json().get("pages"))
        expect(p.locator(".merge-success")).to_be_visible(timeout=15000)
        expect(btn(p,"첫 쪽 요약 추가")).to_be_disabled()
        with p.expect_download() as saved:
            btn(p.locator(".weekly-actions"),"다운로드").click()
        from zipfile import ZipFile
        with ZipFile(saved.value.path()) as z:
            assert not z.testzip() and b"Merge example" in z.read("Contents/section0.xml")
        print("PASS blank + saved HWPX merge, summary guarded, close",closes)
        btn(p,"빈 원본.hwpx v1 · 1번째 제외").click()
        picker.select_option(value=picker.locator("option").filter(has_text="공간 본문 사본.hwpx").get_attribute("value"))
        with p.expect_response("**/weekly-compile",timeout=60000) as merged:
            btn(p,"문서 합치기").click()
        assert merged.value.json()["pages"] == 2
        expect(btn(p,"첫 쪽 요약 추가")).to_be_enabled()
        print("PASS multi-scope text originals, explicit summary available")
    finally:
        p.screenshot(path=out/"last.png")
