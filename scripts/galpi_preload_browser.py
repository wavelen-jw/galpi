"""Change the account revision during the first, unbound editor asset fetch."""
from urllib.parse import urlsplit

from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import signup, btn


def verify(page, code, out, site, save_doc):
    changed = []
    errors = []
    loads = []
    sessions = []

    def advance(route):
        if not changed:
            store = site.work.state.store
            with store.db() as db:
                owner, before = db.execute("SELECT id,epoch FROM users WHERE id LIKE '@account-%'").fetchone()
                store.invalidate(db, owner)
                assert db.execute("SELECT epoch FROM users WHERE id=?", (owner,)).fetchone()[0] == before + 1
            changed.append(True)
        route.fallback()

    def observe(response):
        path = urlsplit(response.url).path
        if path.endswith("/onedit/session"):
            sessions.append(bool(response.request.post_data_json.get("preload")))
        if path.endswith(".wasm") and path.startswith("/ai/editor/"):
            loads.append(response.status)
        if response.status >= 400 and (path.startswith("/ai/editor/") or "/onedit/" in path):
            errors.append((path.rsplit(".", 1)[-1][:10], response.status))

    page.on("response", observe)
    page.route("**/ai/editor/**/*.wasm*", advance)
    signup(page, code, "preload@example.org", "예열 시험")
    page.set_default_timeout(9000)
    with page.expect_response(lambda r: urlsplit(r.url).path.endswith(".wasm"), timeout=30000):
        expect(page.get_by_label("메시지", exact=True)).to_be_visible()
    page.wait_for_timeout(450)
    print("account changed during preload", changed, "warm sessions", sessions, "wasm", loads, "failures", errors)
    assert changed and sessions == [True] and loads == [200] and not errors
    page.get_by_text("한글문서 편집", exact=True).first.click()
    btn(page, "새 빈 문서로 시작하기").click()
    expect(page.locator(".doc-selection strong")).to_contain_text("편집 중", timeout=45000)
    assert sessions == [True]
    save_doc(page, "권한 변경 후 저장")
    expect(page.locator(".editor-status")).to_contain_text("권한 변경 후 저장.hwpx")
    page.screenshot(path=out/"opened.png")
    with page.expect_response(lambda r: r.url.endswith("/onedit/close")) as closed:
        btn(page, "문서 닫기").click()
    assert closed.value.ok and not errors, errors
    print("PASS shared preload handshake, save and close")
