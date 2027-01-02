"""Opt-in Chrome and sequential loopback HTTPS check with disposable PostgreSQL."""
import hashlib
import json
from datetime import timedelta
from time import monotonic
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import expect

from galpi import collection, collection_analysis as facts, collection_compile as comp
from galpi_panel_browser import btn
from galpi_works_browser import _member
from tests.galpi.test_form_volume import guest, raw


def check_heading(page, board, out):
    size = page.viewport_size
    heading = board.locator(".intake-head")
    controls = board.locator(".collection-controls")
    rows = board.locator(".intake-row:not(.intake-head)")
    search = board.get_by_label("기관명 검색")
    status = board.get_by_label("상태별 보기")

    def scroll(label):
        box = board.bounding_box()
        page.mouse.move(box["x"] + 20, box["y"] + box["height"] - 40)
        page.mouse.wheel(0, 20000)
        expect(controls).to_be_in_viewport()
        expect(rows.last).to_be_in_viewport(ratio=0.5)
        head = heading.bounding_box()
        panel = controls.bounding_box()
        print(label, "controls bottom", panel["y"] + panel["height"], "heading", head)
        page.screenshot(path=out / (label + ".png"))
        assert abs(head["y"] + head["height"] - panel["y"] - panel["height"]) < 1
        columns = "el => [...el.children].map(cell => cell.getBoundingClientRect().x)"
        assert heading.evaluate(columns) == rows.last.evaluate(columns)
        assert heading.evaluate("""el => [...el.children].every(cell => {
          const r = cell.getBoundingClientRect()
          return cell.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))
        })""")

    try:
        expect(rows).to_have_count(50)
        expect(heading.locator("b")).to_have_text(["담당자", "상태", "제출 링크", "합본 반영"])
        scroll("bottom")
        board.locator(".collection-links summary").click()
        status.select_option("waiting")
        expect(status).to_have_value("waiting")
        scroll("filtered")
        search.fill("가상기관050")
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text("가상기관050")
        btn(board, "전체 50").click()
        expect(rows).to_have_count(50)
        page.set_viewport_size({"width": 390, "height": 844})
        expect(heading).to_be_hidden()
        search.fill("가상기관049")
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text("가상기관049")
        search.scroll_into_view_if_needed()
        page.screenshot(path=out / "mobile.png")
        assert board.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        search.fill("")
        expect(rows).to_have_count(50)
        print("PASS heading, filter, mobile")
    finally:
        page.set_viewport_size(size)


def verify_scale(browser, host, code, site, out):
    origin = urlsplit(host)
    assert origin.hostname == "galpi.test"
    page = _member(browser, host, code, "취합 담당자", "scale@example.org", enter=False)
    page.set_default_timeout(12000)
    print("Chrome", browser.version)
    directory = page.locator("dialog.directory")
    board = page.locator(".collection-board")
    links = board.get_by_role("link", name="제출 화면", exact=True)
    picker = page.get_by_role("region", name="대상 기관 확인")

    def begin(saved=False):
        btn(page.locator("#chat-sidebar"), "문서 취합").click()
        if saved:
            btn(page, "새 취합 요청 만들기").click()
            btn(page, "작성 내용 지우기").click()
        else:
            btn(page, "새 한글 서식으로 요청하기").click()
        with page.expect_file_chooser() as choice:
            btn(page, "기기에서 선택").click()
        choice.value.set_files(dict(name=title + ".hwpx", mimeType="application/hwp+zip", buffer=raw()))
        page.get_by_label("제출 기한", exact=True).fill((collection.today() + timedelta(days=7)).isoformat())

    def invitations():
        expect(links).to_have_count(count, timeout=120000)
        values = links.evaluate_all("nodes => nodes.map(node => node.href.split('#join=')[1])")
        assert len(set(values)) == count
        return [dict(zip(("doc", "token"), value.split(".", 1))) for value in values]

    try:
        for count in (50, 120):
            title = f"교육조사{count}"
            roster = {f"가상기관{i:03}": [f"a{i}@example.org"] for i in range(1, count + 1)}
            begin()
            text = "기관명\t이메일\n" + "\n".join(k + "\t" + v[0] for k, v in roster.items())
            page.evaluate("s => navigator.clipboard.writeText(s)", text)
            page.get_by_label("대상 기관", exact=True).focus()
            page.keyboard.press("Control+v")
            expect(picker.locator("li")).to_have_count(count)
            btn(picker, "명단 가져오기").click()
            expect(page.locator(".contact-chip")).to_have_count(count)
            btn(page, "주소록·수신처 그룹").click()
            btn(directory, "현재 명단으로 그룹 만들기").click()
            if count > 100:
                btn(directory, f"더 보기 · 100/{count}명").click()
            expect(directory.locator("li input[type=checkbox]:checked")).to_have_count(count)
            directory.locator("summary").filter(has_text="선택한 명단을 내 그룹으로 저장").click()
            directory.get_by_label("그룹 이름", exact=True).fill(title)
            btn(directory, "그룹 저장").click()
            expect(directory).to_contain_text("그룹을 저장했습니다.")
            print("PASS saved", count)
            page.reload()
            begin(saved=True)
            btn(page, "주소록·수신처 그룹").click()
            btn(directory, title).click()
            page.screenshot(path=out / f"group-{count}.png")
            # Import without expanding, including recipients past the first 100.
            btn(directory, "선택한 명단 가져오기").click()
            expect(page.locator(".contact-chip")).to_have_count(count)
            mark = monotonic()
            btn(page, "취합 시작").click()
            auth = invitations()
            print("PASS created", count, round(monotonic() - mark, 2), "s")
            with site.db() as db:
                job = db.execute("SELECT id FROM hwpx_collections WHERE title=?", (title,)).fetchone()["id"]
                assert collection.contacts(db, job) == roster
                rows = db.execute("SELECT name,doc FROM hwpx_targets WHERE collection=? ORDER BY ordinal", (job,)).fetchall()
                assert [r["name"] for r in rows] == list(roster)
                assert [r["doc"] for r in rows] == [a["doc"] for a in auth]
            btn(page, "취합 목록").click()
            page.locator(".collection-job").filter(has_text=title).click()
            assert invitations() == auth
            print("PASS reopened", count)
            if count == 50:
                check_heading(page, board, out)
            hashes = []
            mark = monotonic()
            with httpx.Client(base_url=f"https://127.0.0.1:{origin.port}", verify=False,
                              trust_env=False, timeout=90, headers={"Host": origin.netloc, "Origin": host}) as client:
                for i, link in enumerate(auth, 1):
                    version = client.post(guest + "receive", json=link).raise_for_status().json()["version"]
                    payload = raw(i, i)
                    hashes.append(hashlib.sha256(payload).hexdigest())
                    for attempt in range(2 if i in (1, count) else 1):
                        result = client.post(guest + "submit", data={"link": json.dumps(dict(link, version=version))},
                                             files={"file": ("교육.hwpx", payload)})
                        if attempt:
                            assert result.status_code == 409
                            continue
                        result = result.raise_for_status().json()
                        assert result["number"] == 1 and not result["review"]
                    if i % 10 == 0:
                        print("submitted", i, round(monotonic() - mark, 2), "s")
                assert not client.cookies
            expect(board.locator(".collection-total")).to_have_text(f"{count}/{count}", timeout=60000)
            page.screenshot(path=out / f"board-{count}.png")
            with site.db() as db:
                items = comp.manifest(db, job)
                assert [r["hash"] for r in items] == hashes
                assert db.execute("""SELECT count(*) AS n FROM hwpx_submissions s JOIN hwpx_targets t
                    ON t.id=s.target WHERE t.collection=?""", (job,)).fetchone()["n"] == count
            totals = facts.aggregate(facts.collect(site.work.state.onedit.store, job, items), "")[0]
            print("totals", totals)
            total = sum(range(1, count + 1))
            assert f"{total}명" in str(totals).replace(",", "")
            assert f"{3 * total}만원" in str(totals).replace(",", "")
            print("PASS applied and aggregated", count)
            page.reload()
        print("PASS complete")
    except Exception:
        page.screenshot(path=out / "failure.png")
        raise
    finally:
        page.context.close()
