"""Practice area regression with disposable local members only."""
from zipfile import ZipFile
from hashlib import sha256

from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import btn, signup


def verify(p, visit, code, out, site, luna):
    def counts():
        with site.work.state.store.db() as db:
            return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                    for t in ("sources", "turns", "memories", "galpi_workspaces", "galpi_daily_input", "index_jobs")}

    def enter(page):
        page.get_by_role("button", name="온AI 체험하기 예시").click()
        expect(btn(page, "보고서 작성")).to_be_visible()

    p.set_default_timeout(6000)
    p.on("response", lambda r: print("experience", r.status) if r.url.endswith("/experience") else None)
    try:
        signup(p, code, "practice1@example.org", "체험 담당")
        before = counts()
        enter(p)
        cards = p.locator(".practice-samples img")
        expect(cards).to_have_count(3)
        for card in cards.all():
            expect(card).to_be_visible()
            expect(card).to_have_js_property("naturalWidth", 480)
        assert len(set(cards.evaluate_all("imgs => imgs.map(i => i.currentSrc)"))) == 3
        p.screenshot(path=out/"desktop.png")
        for tab, action in (("보고서 작성", "예시 답변 열고 다듬기"), ("공동편집", "의견 반영해 편집하기"),
                            ("서식 채우기", "채운 서식 열기"), ("문서 취합", "취합본 열기"), ("파일 합치기", "본문 합치기")):
            btn(p.locator("dialog.practice"), tab).click()
            if tab == "문서 취합":
                for branch in ("가람", "누리", "다온"):
                    btn(p, branch+"도서관 제출 체험").click()
            btn(p, action).click()
            assert p.get_by_label("본문", exact=True).input_value()
            btn(p, "목록으로").click()
        btn(p, "시범 운영 계획.hwpx").click()
        for i, title in enumerate(("시범 운영 계획", "만족도 조사", "예산 집행 내역")):
            if i:
                btn(p, title+".hwpx").click()
            with p.expect_download() as receipt:
                btn(p, "예시 원본 HWPX 내려받기").click()
            artifact = receipt.value
            assert artifact.suggested_filename == "온AI 예시 "+title+".hwpx"
            artifact.save_as(out/artifact.suggested_filename)
            raw = artifact.path().read_bytes()
            assert sha256(raw).digest() == sha256((out/artifact.suggested_filename).read_bytes()).digest()
            with ZipFile(artifact.path()) as z:
                assert z.testzip() is None
                text = z.read("Contents/section0.xml").decode()
                assert title in text and ("평일", "174명", "960만 원")[i] in text
            btn(p, "목록으로").click()
        print("PASS 3 HWPX downloads, filename, SHA, CRC and body")
        btn(p, "시범 운영 계획.hwpx").click()
        p.get_by_label("본문", exact=True).fill("수정본 보관 시험")
        btn(p, "내 문서로 저장").click()
        expect(btn(p, "시범 운영 계획")).to_be_visible()
        btn(p, "+ 새 문서").click()
        p.get_by_label("문서 이름", exact=True).fill("직접 쓴 문서")
        p.get_by_label("본문", exact=True).fill("독립문서 EXCLUSIVE-937")
        btn(p, "내 문서로 저장").click()
        expect(btn(p, "직접 쓴 문서")).to_be_visible()
        assert counts() == before
        print("PASS practice scenarios, saved copies and isolation", before)
        assert not luna.inputs
        p.keyboard.press("Escape")
        p.get_by_label("메시지", exact=True).fill("도서관 야간 개방 계획과 예산 자료를 찾아 줘")
        luna.replies = ["일반 업무 확인 완료"]
        btn(p, "전송").click()
        expect(p.locator("article .markdown")).to_contain_text("일반 업무 확인 완료", timeout=25000)
        assert luna.inputs and all(x not in str(luna.inputs) for x in
                                   ("EXCLUSIVE-937", "수정본 보관 시험", "960만 원", "174명이 만족", "가람도서관"))
        print("PASS ordinary model input excludes practice data")
        enter(p)
        b = visit()
        b.set_default_timeout(7000)
        signup(b, code, "practice2@example.org", "다른 담당")
        enter(b)
        expect(btn(b, "직접 쓴 문서")).to_have_count(0)
        b.set_viewport_size(dict(width=375, height=812))
        b.screenshot(path=out/"mobile.png")
        assert b.locator("dialog.practice .panel-body").first.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        btn(p, "체험 업무공간 삭제").click()
        btn(p, "취소").click()
        expect(btn(p, "직접 쓴 문서")).to_be_visible()
        btn(p, "체험 업무공간 삭제").click()
        p.screenshot(path=out/"keep.png")
        btn(p, "작성한 문서만 보관").click()
        expect(btn(p, "체험 업무공간 설치")).to_be_visible()
        p.reload()
        expect(btn(p, "내 업무공간 전체")).to_be_visible()
        expect(btn(p, "온AI 체험하기 예시")).to_have_count(0)
        btn(p, "내 업무공간 전체").click()
        btn(p, "체험 업무공간 설치 · 보관 문서 보기").click()
        for title, body in (("직접 쓴 문서","독립문서 EXCLUSIVE-937"),("시범 운영 계획","수정본 보관 시험")):
            btn(p, "보관 · "+title).click()
            expect(p.get_by_label("본문", exact=True)).to_have_value(body)
            with p.expect_download() as receipt:
                btn(p, "TXT 내려받기").click()
            assert receipt.value.path().read_text(encoding="utf-8-sig") == body
            btn(p, "목록으로").click()
        btn(p, "체험 업무공간 설치").click()
        expect(btn(p, "보고서 작성")).to_be_visible()
        p.reload()
        enter(p)
        btn(p, "시범 운영 계획.hwpx").click()
        assert "평일" in p.get_by_label("본문",exact=True).input_value()
        btn(p, "내 문서로 저장").click()
        expect(btn(p, "시범 운영 계획")).to_be_visible()
        btn(p, "체험 업무공간 삭제").click()
        btn(p, "모두 삭제").click()
        btn(p, "삭제 확인").click()
        expect(btn(p, "체험 업무공간 설치")).to_be_visible()
        expect(btn(p, "시범 운영 계획")).to_have_count(0)
        expect(btn(p, "보관 · 직접 쓴 문서")).to_be_visible()
        print("PASS second account, mobile, cancel, keep, reinstall, erase, download")
    finally:
        p.screenshot(path=out/"last.png")
