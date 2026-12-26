"""Isolated 2.0.32 checks. Do not log URLs, proof values or request bodies."""

import json


def sync(coro):
    from concurrent.futures import ThreadPoolExecutor
    import asyncio

    with ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, coro).result()


def receipts(a, b, f, g, site, out, propose):
    import httpx
    from playwright.sync_api import expect
    from galpi_panel_browser import btn, find, title, enter

    link = site.team_link
    post = link.post
    attempts = []
    revisions = []
    with link.store.db() as db:
        room = dict(db.execute("SELECT * FROM team_rooms").fetchone())

    def latest():
        with link.store.db() as db:
            return dict(
                db.execute(
                    "SELECT * FROM team_live_approvals ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
            )

    async def drop(path, *args, **kwargs):
        if path.endswith("/shared/apply"):
            attempts.append((path, args, kwargs))
            if len(attempts) in (1, 4):
                r = await post(path, *args, **kwargs)
                assert r.is_success
                revisions.append(r.json()["revision"])
            return httpx.Response(502)
        if len(attempts) == 4 and path.endswith(
            ("/shared/operation", "/shared/lookup")
        ):
            if kwargs.get("relay"):
                return httpx.Response(502)
            raise httpx.ReadTimeout("lookup offline")
        return await post(path, *args, **kwargs)

    link.post = drop
    footer = a.locator(".shared-pane .editor-status")
    propose("Alpha", "First")
    btn(a, "적용").click()
    expect(footer).to_contain_text("공동 문서에 반영됨", timeout=13000)
    find(b, g, "First")
    assert latest()["outcome"] == "committed" and latest()["revision"] == revisions[0]
    title(a, f)
    a.keyboard.press("Control+z")
    find(b, g, "Alpha")
    find(b, g, "Beta")
    a.keyboard.press("Control+y")
    find(b, g, "First")
    print("PASS lost reply, committed once, undo/redo retained Beta")
    for n in (2, 3):
        propose("First", "Blocked" + str(n))
        btn(a, "적용").click()
        cancel = btn(a, "미반영 요청 취소")
        expect(cancel).to_be_enabled(timeout=19000)
        assert latest()["outcome"] is None
        with a.expect_request("**/panel/lookup") as lookup:
            btn(a, "결과 확인").click()
        expect(footer).to_contain_text("아직 확인되지")
        assert latest()["outcome"] is None
        if n == 2:
            a.screenshot(path=out / "unknown.png")
            info = latest()
            with link.store.db() as db:
                peer = db.execute("""SELECT p.sid,m.account FROM team_panels p
                    JOIN team_seats s ON s.id=p.seat
                    JOIN team_members m ON m.grant_id=s.grant_id
                    WHERE m.role='edit'""").fetchone()
            for action in ("lookup", "finalize"):
                code = b.evaluate(
                    """async ([url,user,sid,op])=>(await fetch(url,{
                  method:"POST",headers:{"Content-Type":"application/json","X-Galpi-Workspace":user},
                  body:JSON.stringify({sessionId:sid,operationId:op})})).status""",
                    [
                        lookup.value.url.rsplit("/", 1)[0] + "/" + action,
                        peer["account"],
                        peer["sid"],
                        info["operation"],
                    ],
                )
                assert code == 409, code
            print("PASS peer cannot read or cancel owner operation")
            stamp = {k: info[k] for k in ("room", "source", "generation", "edition")}
            stamp.update(
                userId=info["identity"], operationId=info["operation"], finalize=True
            )
            for key in ("userId", "room", "edition", "generation", "source"):
                v = stamp[key]
                wrong = {**stamp, key: v + 1 if isinstance(v, int) else "f" * len(v)}
                r = sync(
                    post(
                        "/r/" + room["room"] + "/shared/lookup",
                        room["owner_key"],
                        json.dumps(wrong).encode(),
                        relay=True,
                        **{"Content-Type": "application/json"},
                    )
                )
                assert r.status_code == (403 if key == "userId" else 409), (
                    key,
                    r.status_code,
                )
            print("PASS wrong user 403, wrong room/edition/generation/source 409")
        cancel.click()
        expect(footer).to_contain_text("미반영 확정")
        assert latest()["outcome"] == "cancelled"
        if n == 3:
            path, args, kw = attempts[-1]
            r = sync(post(path, *args, **kw))
            assert r.status_code == 409, r.status_code
            print("PASS delayed application rejected", r.status_code)
        find(b, g, "First")
        find(b, g, "Blocked", False)
        print("PASS cancelled", n)
    propose("First", "Final")
    btn(a, "적용").click()
    find(b, g, "Final")
    expect(btn(a, "결과 확인")).to_be_enabled(timeout=18000)
    assert latest()["outcome"] is None
    link.post = post
    site.restart()
    a.reload(wait_until="domcontentloaded")
    btn(a, "업무공간").click()
    btn(a.get_by_role("dialog"), "공유 문서함").click()
    a.get_by_text("행정혁신팀", exact=True).first.click()
    f = enter(a)
    expect(footer).to_contain_text("이전 수정이 반영")
    find(a, f, "Final")
    find(a, f, "Beta")
    find(a, f, "Blocked", False)
    assert latest()["revision"] == revisions[-1] and latest()["outcome"] == "committed"
    with link.store.db() as db:
        assert not db.execute("SELECT 1 FROM team_unconfirmed").fetchone()
        results = [
            list(r)
            for r in db.execute(
                "SELECT outcome,revision FROM team_live_approvals ORDER BY rowid"
            )
        ]
    assert len(attempts) == len(results) == 4 and len(revisions) == 2
    (out / "approvals.json").write_text(json.dumps(results))
    a.screenshot(path=out / "restart.png")
    print("PASS restart, 4 approvals", results)


def personal_save(p, out, site):
    import zipfile
    from galpi_panel_browser import btn, find, title
    from playwright.sync_api import expect

    sent = []
    p.on(
        "request", lambda r: sent.append(1) if r.url.endswith("/onedit/save") else None
    )
    btn(p, "온편집 열기").click()
    pane = p.locator(".onedit-pane")
    f = p.frame_locator('iframe[title="온편집"]')
    save = f.locator("#save")
    modal = p.get_by_role("dialog", name="문서 저장")
    expect(btn(p, "저장")).to_be_enabled(timeout=30000)
    expect(f.locator('meta[name="onedit-host-save"]')).to_have_attribute(
        "content", "request-v1"
    )

    def observe():
        p.evaluate("""() => {
        window.saveRequestCount=0;
        window.addEventListener("message",event=>{
          if(!event.isTrusted||event.data?.type!=="onedit-save-request-v1")return;
          window.saveRequestCount++;
          window.testInvalidSave=()=>{
            for (const invalid of [{source:window},{origin:location.origin},
                                  {data:{...event.data,sessionId:"old-session"}}]) {
              window.dispatchEvent(new MessageEvent("message",{
                source:event.source,origin:event.origin,data:event.data,...invalid
              }));
            }
          };
        });
    }""")

    observe()
    positions = []

    def check(label, w, h):
        p.set_viewport_size({"width": w, "height": h})
        p.wait_for_timeout(650)
        expect(f.locator("label:has(>#open)")).to_be_hidden()
        expect(save).to_be_visible()
        pos = save.evaluate("""el=>{
          const {left,top,width,height}=el.getBoundingClientRect();
          return {left,top,width,height,hit:[2,width-2].every(x=>[2,height-2].every(y=>el.contains(document.elementFromPoint(left+x,top+y))))}
        }""")
        positions.append([label, w, h, pos])
        print(label, pos)
        assert pos["hit"] and pos["width"] >= 24 and pos["height"] >= 24
        p.screenshot(path=out / (label + ".png"))
        save.click()
        expect(modal).to_be_visible()
        btn(modal, "취소").click()
        expect(modal).to_have_count(0)

    check("first390", 390, 844)
    p.evaluate("window.testInvalidSave()")
    p.wait_for_timeout(300)
    expect(modal).to_have_count(0)
    assert not sent
    print("PASS mismatched frame, origin and session ignored")
    title(p, f)
    p.keyboard.type("Galpi First Document")
    expect(pane.locator(".editor-status")).to_contain_text("임시 저장됨", timeout=16000)
    title(p, f)
    p.keyboard.press("Control+s")
    modal.get_by_label("파일명").fill("자체시험")
    p.route(
        "**/onedit/save",
        lambda r: r.fulfill(status=422, json={"detail": "editor_filename"}),
        times=1,
    )
    btn(modal, "저장").click()
    expect(modal.locator("[role=alert]")).to_be_visible(timeout=12000)
    assert len(sent) == 1
    p.screenshot(path=out / "failure.png")
    btn(modal, "취소").click()
    save.click()
    modal.get_by_label("파일명").fill("자체시험")
    btn(modal, "저장").click()
    expect(modal).to_have_count(0, timeout=18000)
    expect(btn(p, "저장")).to_be_disabled()
    assert len(sent) == 2
    assert p.evaluate("window.saveRequestCount") == 3
    print("PASS host cancel, 422, retry v1")
    p.set_viewport_size({"width": 1440, "height": 900})
    p.reload()

    def reopen(n):
        btn(p, "업무공간").click()
        with p.expect_download() as dl:
            btn(p, f"원본 다운로드 · 자체시험.hwpx v{n}").click()
        path = out / f"personal-v{n}.hwpx"
        dl.value.save_as(path)
        with zipfile.ZipFile(path) as z:
            assert z.testzip() is None
            data = z.read("Contents/section0.xml")
            assert (b"Galpi First Document" in data) == (n == 1)
            if n == 2:
                assert b"Edited Document" in data
        btn(p, f"온편집에서 열기 · 자체시험.hwpx v{n}").click()
        expect(btn(p, "문서만 보기")).to_be_visible(timeout=24000)
        find(p, f, "Galpi First Document" if n == 1 else "Edited Document")

    reopen(1)
    observe()
    title(p, f)
    p.keyboard.press("End")
    p.keyboard.type(" Draft")
    expect(btn(p, "저장")).to_be_enabled()
    for label, w, h in [
        ("desktop", 1440, 900),
        ("narrow", 390, 844),
        ("landscape", 844, 390),
        ("split", 320, 844),
        ("back", 390, 844),
    ]:
        check(label, w, h)
    assert len(sent) == 2
    (out / "buttons.json").write_text(json.dumps(positions))
    p.set_viewport_size({"width": 1440, "height": 900})
    expect(p.locator("#chat-workspace")).to_be_visible()
    title(p, f)
    p.keyboard.press("Shift+End")
    btn(p, "선택한 글로 대화").click()
    expect(p.locator(".doc-selection p")).to_contain_text("Galpi First Document Draft")
    site.recorders[0].replies.append("Edited Document")
    p.get_by_label("메시지", exact=True).fill("이 문장만 줄여줘")
    btn(p, "전송").click()
    expect(p.locator(".edit-compare.after p")).to_have_text(
        "Edited Document", timeout=12000
    )
    p.screenshot(path=out / "private-review.png")
    btn(p, "문서에 반영").click()
    expect(p.locator(".editor-status")).to_contain_text("문서에 반영했습니다")
    title(p, f)
    p.keyboard.press("Control+s")
    btn(modal, "저장").click()
    expect(modal).to_have_count(0, timeout=18000)
    assert len(sent) == 3
    assert p.evaluate("window.saveRequestCount") == 6
    p.reload()
    reopen(2)
    p.screenshot(path=out / "private-reopened.png")
    print("PASS toolbar, private selection, ctrl+s, v2 reopen, CRC")


def room_row(link):
    with link.store.db() as db:
        return dict(
            db.execute("SELECT * FROM team_rooms WHERE room IS NOT NULL").fetchone()
        )


async def explicit_room_status(link, row):
    value = (await link.rpc(row, "status")).json()
    assert value["room"] == row["room"] and value["hostOnly"] is True
    assert value["lifetime"] == "explicit-close-v1" and value["expiresAt"] is None
    assert value["recoverUntil"] is None and value["recoverable"] is False
    return value


async def closed_checks(link, old):
    from starlette.exceptions import HTTPException

    value = await explicit_room_status(link, old)
    assert value["closed"] is True and value["reason"] == "finished"
    stamp = {
        k: value[k]
        for k in ("room", "source", "generation", "edition", "revision", "head")
    }
    try:
        await link.rpc(old, "export", **stamp)
    except HTTPException as e:
        assert e.status_code == 410
    else:
        raise AssertionError("unexpected export after room closed")

    # Reopening creates a new host-only room, independent of the finished one.
    current = room_row(link)
    assert current["room"] != old["room"]
    reopened = await explicit_room_status(link, current)
    assert reopened["closed"] is False
    print("PASS closed room export denied 410, new room remains active")
