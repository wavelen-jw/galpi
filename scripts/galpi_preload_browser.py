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
    from scripts.galpi_panel_browser import title
    from galpi.onedit.policy import ms, prune_transient
    from galpi.onedit import transient
    from zipfile import ZipFile
    import json

    frame = page.frame_locator('iframe[title="온편집"]')
    title(page,frame)
    page.keyboard.type("Dormant-7531")
    expect(page.locator(".editor-status")).to_contain_text("임시 저장됨", timeout=25000)
    bridge = site.work.state.onedit
    if bridge.distributed:
        with bridge.store.db() as db:
            for raw, in db.execute("SELECT data FROM editor_transient"):
                if json.loads(raw)["session"]["active"]:
                    session = transient.decode(bridge,db,raw)
                    session.expires = ms()-1410988
                    transient.track(bridge,db,session)
                    break
            else:
                raise AssertionError("no active session")
        with bridge.store.db() as db:
            prune_transient(db)
    else:
        session=next(s for s in bridge.sessions.values() if s.active)
        session.expires = ms()-1410988
        bridge.prune()
    # Drop one wakeup request, then let the automatic retry reach the real server.
    page.route("**/onedit/renew",lambda route:route.abort(),times=1)
    with page.expect_response(lambda r:r.url.endswith("/onedit/renew"), timeout=18000) as renewal:
        page.evaluate("""() => {
          const original=Date.now;
          try {
            Date.now=()=>original()+4000000;
            document.dispatchEvent(new Event("visibilitychange"));
          } finally { Date.now=original; }
        }""")
    assert renewal.value.ok, renewal.value.status
    expect(page.locator(".editor-status")).to_contain_text("연결을 다시 확인했습니다")
    with page.expect_download() as recovered:
        btn(page,"한글 파일 받기").click()
    with ZipFile(recovered.value.path()) as z:
        assert b"Dormant-7531" in z.read("Contents/section0.xml")
    assert sessions == [True] and not errors, errors
    print("PASS suspended frame, transient network failure, automatic renewal and HWPX content")
    save_doc(page, "권한 변경 후 저장")
    expect(page.locator(".editor-status")).to_contain_text("권한 변경 후 저장.hwpx")
    page.screenshot(path=out/"opened.png")
    with page.expect_response(lambda r: r.url.endswith("/onedit/close")) as closed:
        btn(page, "문서 닫기").click()
    assert closed.value.ok and not errors, errors
    print("PASS shared preload handshake, save and close")

    # Genuine server-side loss: only the matching, unsaved personal export
    # already held by this tab may be offered for local rescue.
    page.get_by_text("한글문서 편집", exact=True).first.click()
    btn(page, "새 빈 문서로 시작하기").click()
    expect(page.locator(".doc-selection strong")).to_contain_text("편집 중", timeout=45000)
    title(page,frame)
    page.keyboard.type("Rescue-8971")
    expect(page.locator(".editor-status")).to_contain_text("임시 저장됨",timeout=25000)
    if bridge.distributed:
        with bridge.store.db() as db:
            for sid, raw in db.execute("SELECT sid,data FROM editor_transient"):
                if json.loads(raw)["session"]["active"]:
                    db.execute("DELETE FROM editor_transient WHERE sid=?", (sid,))
                    break
            else:
                raise AssertionError("no active copy")
    else:
        bridge.sessions.pop(next(s.sid for s in bridge.sessions.values() if s.active))
    with page.expect_response(lambda r:r.url.endswith("/onedit/renew")) as denied:
        page.evaluate("""() => {
          const original=Date.now;
          try {
            Date.now=()=>original()+4000000;
            document.dispatchEvent(new Event("visibilitychange"));
          } finally { Date.now=original; }
        }""")
    assert denied.value.status==403
    status=page.locator(".editor-status")
    expect(status).to_contain_text("다시 확인하고 있습니다")
    expect(status).to_contain_text("편집 연결이 종료됐습니다",timeout=15000)
    with page.expect_download(timeout=7000) as rescue:
        btn(page,"한글 파일 받기").click()
    with ZipFile(rescue.value.path()) as z:
        assert b"Rescue-8971" in z.read("Contents/section0.xml")
    assert len([e for e in errors if e[1]==403])==2,errors
    print("PASS confirmed session loss after two denials, matching unsaved HWPX download")
    page.unroute_all(behavior="wait")
