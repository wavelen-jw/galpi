"""Joined from galpi_teams_browser on the live-embed kit. No external provider."""

from playwright.sync_api import expect


def btn(p, label):
    return p.get_by_role("button", name=label, exact=True)


def enter(p, viewer=False):
    p.bring_to_front()
    btn(p, "실시간 보기" if viewer else "공동편집").click()
    stage = p.locator(".shared-pane")
    try:
        expect(stage.locator("footer")).to_contain_text("동기화됨", timeout=24000)
    except AssertionError:
        print("screen", p.locator("body").inner_text()[-270:])
        raise
    assert len(p.context.pages) == 1
    return p.frame_locator('iframe[title="온편집 공동편집"]')


def title(p, frame):
    p.bring_to_front()
    frame.locator("#pages .page").first.click(position={"x": 135, "y": 133})
    p.keyboard.press("Control+Home")
    p.keyboard.press("Home")


def text(frame):
    return frame.locator("body").evaluate(
        "()=>JSON.stringify(window.studioNext.inspect().semantic)"
    )


def find(p, frame, token, ok=True):
    for _ in range(100):
        if (token in text(frame)) == ok:
            return
        p.wait_for_timeout(75)
    raise AssertionError((token, ok, text(frame)[:240]))


def verify(a, b, c, site, out):
    f = enter(a)
    before = geometry(f)
    print("owner connected")
    g = enter(b)
    print("editor connected")
    c.get_by_label("공유 업무공간 새로고침").click()
    h = enter(c, True)
    print("reviewer connected")
    assert not btn(c, "선택 수정").count() and not btn(c, "버전 저장").count()
    title(a, f)
    a.keyboard.type("Alpha", delay=28)
    find(b, g, "Alpha")
    find(c, h, "Alpha")
    title(b, g)
    b.keyboard.press("End")
    b.keyboard.type("Beta", delay=28)
    find(a, f, "Beta")
    find(c, h, "Beta")
    title(c, h)
    c.keyboard.type("READONLY")
    c.wait_for_timeout(500)
    for p, frame in ((c, h), (a, f), (b, g)):
        find(p, frame, "READONLY", False)
    print("viewer keyboard writes blocked")
    a.screenshot(path=out / "pair.png")
    c.screenshot(path=out / "viewer.png")
    print("three views synchronized")
    btn(a, "온편집 숨기기").click()
    btn(a, "온편집 열기").click()
    find(a, f, "Beta")
    btn(c, "대화").click()
    btn(c, "온편집 열기").click()
    find(c, h, "Beta")
    print("desktop/mobile hide and resume")
    title(b, g)
    b.keyboard.press("Control+z")
    find(a, f, "Beta", False)
    find(a, f, "Alpha")
    b.keyboard.press("Control+y")
    find(a, f, "Beta")
    print("Undo/Redo preserved peer")
    import sys

    if "--finish-race" in sys.argv:
        return finish_race(a, b, c, g, h, site, out)
    if "--join-only" in sys.argv:
        print("PASS P1")
        return
    if "--rich" in sys.argv:
        return rich(a, b, c, f, g, h, site, out)
    if site.team_link.phase >= 2:
        changes(a, b, c, f, g, h, site, out)
    btn(a, "공동편집 나가기").click()
    btn(a, "업무공간").click()
    btn(a, "공유 업무공간").click()
    a.get_by_text("행정혁신팀", exact=True).first.click()
    a.get_by_role("button", name="구성원", exact=False).click()
    a.get_by_label("이강민 권한").select_option("read")
    expect(b.locator(".shared-pane footer")).to_contain_text("권한 변경", timeout=8500)
    print("role revoked")
    if site.team_link.phase >= 3:
        saved(a, out, before)
        private_switch(a)
    print("PASS")


def changes(a, b, c, f, g, h, site, out):
    import json

    sent = []
    a.on(
        "request",
        lambda req: sent.append(1) if req.url.endswith("/shared/apply") else None,
    )
    recorder = site.recorders[0]

    def propose(original, result, cell=False):
        a.bring_to_front()
        if cell:
            page = f.locator("#pages .page").first
            box = page.bounding_box()
            # First data row, second column of this synthetic fixture at fit width.
            page.click(position={"x": box["width"] * 0.443, "y": box["height"] * 0.305})
            a.keyboard.press("Home")
        else:
            title(a, f)
        for _ in original:
            a.keyboard.press("Shift+ArrowRight")
        btn(a, "선택 수정").click()
        try:
            expect(a.locator(".doc-selection p")).to_have_text(original, timeout=4500)
            recorder.replies.append(result)
            chat = a.get_by_label("메시지", exact=True)
            chat.fill("이 부분만 더 간결하게 다듬어 줘.")
            chat.press("Enter")
            expect(a.locator(".team-change")).to_be_visible(timeout=8500)
        except AssertionError:
            print("current", a.locator("body").inner_text()[-420:])
            a.screenshot(path=out / "issue.png")
            raise
        assert a.locator(".team-change p").all_text_contents() == [original, result]
        raw = json.dumps(recorder.inputs[-1], ensure_ascii=False)
        assert original in raw and "current_document" in raw
        assert not any(
            key in raw
            for key in [
                "sessionProof",
                "sessionId",
                "targetId",
                "snapshotId",
                "operationId",
                "credential",
            ]
        )
        assert not btn(b, "적용").count() and not btn(c, "적용").count()
        find(b, g, result, False)

    propose("Alpha", "취소시험")
    a.screenshot(path=out / "review.png")
    btn(a, "취소").click()
    expect(a.locator(".team-change")).to_have_count(0)
    find(b, g, "Alpha")
    assert not sent
    print("proposed and cancelled, not broadcast")
    propose("Alpha", "시범")
    btn(a, "적용").click()
    find(b, g, "시범")
    find(c, h, "시범")
    find(b, g, "Beta")
    assert len(sent) == 1
    print("body applied once")
    title(a, f)
    a.keyboard.press("Control+z")
    find(b, g, "Alpha")
    find(b, g, "Beta")
    a.keyboard.press("Control+y")
    find(b, g, "시범")
    print("AI Undo/Redo")
    propose("안내문", "안내서", True)
    a.screenshot(path=out / "cell-review.png")
    # Inject loss only after the live server really commits the requested edit.
    import httpx

    post = site.team_link.post

    async def lose_response(path, *args, **kwargs):
        response = await post(path, *args, **kwargs)
        if path.endswith("/shared/apply") and response.status_code == 200:
            return httpx.Response(502)
        return response

    site.team_link.post = lose_response
    try:
        with a.expect_response(lambda r: r.url.endswith("/shared/operation")) as check:
            btn(a, "적용").click()
    finally:
        site.team_link.post = post
    assert check.value.json()["status"] == "committed"
    expect(a.locator(".team-change")).to_have_count(0)
    find(b, g, "안내서")
    find(c, h, "안내서")
    assert len(sent) == 2
    print("cell applied, lost response recovered by lookup, reviewer sees update")
    a.set_viewport_size({"width": 390, "height": 844})
    propose("시범", "미반영")
    a.screenshot(path=out / "mobile-review.png")
    title(b, g)
    b.keyboard.type("Z")
    find(a, f, "Z시범")
    if site.team_link.rich:
        # The Link server decides whether the pinned paragraph survived.
        btn(a, "적용").click()
        expect(a.locator(".team-change")).to_have_count(0)
        expect(a.locator(".shared-pane footer")).to_contain_text("다시")
        a.screenshot(path=out / "stale.png")
    else:
        expect(btn(a, "적용")).to_be_disabled()
        a.screenshot(path=out / "stale.png")
        btn(a, "취소").click()
    a.set_viewport_size({"width": 1340, "height": 860})
    find(b, g, "미반영", False)
    assert len(sent) in ([2, 3] if site.team_link.rich else [2])
    print("stale proposal not applied")
    if site.team_link.phase >= 3:
        a.bring_to_front()
        btn(a, "버전 저장").click()
        expect(a.locator(".shared-pane footer")).to_contain_text("v2 저장됨")
        a.screenshot(path=out / "saved.png")
        with a.expect_response(lambda r: "action=save" in r.url) as res:
            btn(a, "버전 저장").click()
        assert res.value.json()["number"] == 2
        print("idempotent version save")
        b.bring_to_front()
        with b.expect_response(lambda r: "action=save" in r.url) as outdated:
            btn(b, "버전 저장").click()
        assert outdated.value.status == 409
        expect(b.locator(".shared-pane footer")).to_contain_text("v2까지 저장")
        with b.expect_response(lambda r: "action=save" in r.url) as retry:
            btn(b, "버전 저장").click()
        assert retry.value.json()["number"] == 2
        print("peer save conflict resolved without overwriting")
        a.bring_to_front()


def geometry(frame):
    texts = frame.locator("#pages .page").first.locator("svg text")
    expect(texts.first).to_be_visible()
    return texts.evaluate_all("""items=>items.map(t=>{
        const r=t.getBoundingClientRect(), p=t.closest('.page').getBoundingClientRect();
        return [t.textContent, Math.round((r.left-p.left)/p.width*1000),
            Math.round((r.top-p.top)/p.height*1000)]
    })""")


def saved(a, out, before):
    import json
    import zipfile
    from defusedxml import ElementTree as ET

    a.get_by_role("button", name="구성원", exact=False).click()
    btn(a, "저장 후 종료").click()
    expect(btn(a, "버전 저장")).to_have_count(0)
    with a.expect_download() as download:
        btn(a, "공동작성.hwpx 저장본 다운로드").click()
    path = out / "공동작성-v2.hwpx"
    download.value.save_as(str(path))
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        data = z.read("Contents/section0.xml")
        root = ET.fromstring(data)
        content = "".join(root.itertext())
        assert all(
            s in content
            for s in ["Z시범", "Beta", "안내서", "시설팀", "장비 점검", "12월 21일"]
        )
        assert all(s not in content for s in ["취소시험", "미반영", "Alpha"])
    j = enter(a)
    for token in ("Z시범", "Beta", "안내서"):
        find(a, j, token)
    a.screenshot(path=out / "reopened.png")
    after = geometry(j)
    (out / "positions.json").write_text(json.dumps([before, after], ensure_ascii=False))
    check_copy(out, before, after)
    print("saved original reopened as new room")


def check_copy(out, before, after):
    """Read the two original archives without rewriting either document."""
    import hashlib
    import json
    import zipfile
    from defusedxml import ElementTree as ET

    def read(number):
        path = out / f"공동작성-v{number}.hwpx"
        with zipfile.ZipFile(path) as z:
            assert z.testzip() is None
            root = ET.fromstring(z.read("Contents/section0.xml"))
            assert len(root) == 7 and len(root.findall(".//{*}tc")) == 15
            return (
                root,
                hashlib.sha256(path.read_bytes()).hexdigest(),
                {n: hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist()},
            )

    first, src, original = read(1)
    last, dest, final = read(2)
    assert original.keys() == final.keys()
    changed = [n for n in original if original[n] != final[n]]
    assert set(changed) <= {"Contents/section0.xml", "Preview/PrvText.txt"}
    positions = []
    texts = []
    for idx, (p, q) in enumerate(zip(first.iter(), last.iter(), strict=True)):
        assert p.tag == q.tag and p.tail == q.tail
        if p.text != q.text:
            texts.append((p.text, q.text))
        for key in set(p.attrib) | set(q.attrib):
            if p.get(key) != q.get(key):
                assert key == "vertpos" and p.tag.endswith("}lineseg")
                positions.append([idx, p.get(key), q.get(key)])
    assert texts == [
        (None, "Z시범"),
        ("12월 주간업무계획", "12월 주간업무계획Beta"),
        ("안내문", "안내서"),
    ]

    # Compare all rendered labels after the edited title, including the table and last note.
    def body(items):
        return items[next(i for i, t in enumerate(items) if t[0] == "□") :]

    untouched = 0
    for u, v in zip(body(before), body(after), strict=True):
        if u[0] != v[0]:
            assert (u[0], v[0]) == ("문", "서")
        else:
            assert u == v
            untouched += 1
    (out / "preservation.json").write_text(
        json.dumps(
            dict(
                source=src,
                saved=dest,
                changed=changed,
                texts=texts,
                vertpos=positions,
                unchangedBodyGlyphs=untouched,
                cells=15,
                paragraphs=7,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


def private_switch(a):
    btn(a, "공동편집 나가기").click()
    btn(a, "온편집 열기").click()
    expect(btn(a, "저장")).to_be_enabled(timeout=20000)
    blank = a.frame_locator("iframe").locator("#pages svg").first
    blank.click(position={"x": 140, "y": 130}, force=True)
    a.keyboard.type("Galpi memo")
    expect(a.locator(".editor-status")).to_contain_text("임시 저장됨", timeout=12000)
    btn(a, "온편집 숨기기").click()
    btn(a, "업무공간").click()
    btn(a, "공유 업무공간").click()
    a.get_by_text("행정혁신팀", exact=True).first.click()
    a.protect_private = True
    with a.expect_event("dialog"):
        btn(a, "공동편집").click()
    assert "임시본" in a.private_prompt
    a.protect_private = False
    assert not a.locator(".shared-pane").count()
    assert "Galpi" in "".join(blank.locator("text").all_text_contents())
    live = enter(a)
    find(a, live, "Z시범")
    find(a, live, "Galpi", False)
    print("private draft survives cancelled transition and is absent in shared room")


def rich(a, b, c, f, g, h, site, out):
    """Real input against the known team-v1 fixture. The chat provider is a recorder."""
    import json
    import sys

    recorder = site.recorders[0]
    sent = []
    a.on(
        "request", lambda r: sent.append(1) if r.url.endswith("/shared/apply") else None
    )

    def select(original):
        a.bring_to_front()
        a.keyboard.press("Home")
        for _ in original:
            a.keyboard.press("Shift+ArrowRight")
        btn(a, "선택 수정").click()
        expect(a.locator(".doc-selection p")).to_have_text(original)
        assert a.locator(".doc-selection p").inner_text().strip() == original

    def review(replacement, invalid=False):
        a.bring_to_front()
        recorder.replies.append(replacement)
        chat = a.get_by_label("메시지", exact=True)
        chat.fill("선택한 부분만 다듬고 문단 순서와 수를 유지해 줘.")
        chat.press("Enter")
        if invalid:
            expect(a.locator(".shared-pane footer")).to_contain_text("문단 수")
            assert not a.locator(".team-change").count()
            return
        expect(a.locator(".team-change")).to_be_visible(timeout=10000)
        assert a.locator(".team-change p").last.text_content() == replacement
        expect(a.locator(".team-change")).to_contain_text("1쪽 → 1쪽")
        assert not btn(b, "적용").count() and not btn(c, "적용").count()
        raw = json.dumps(recorder.inputs[-1])
        assert "current_document" in raw and not any(
            s in raw
            for s in (
                "snapshotId",
                "targetId",
                "operationId",
                "credential",
                "sessionProof",
            )
        )

    def apply(token):
        a.bring_to_front()
        previous = len(sent)
        btn(a, "적용").dblclick()
        expect(a.locator(".team-change")).to_have_count(0)
        for p, frame in ((a, f), (b, g), (c, h)):
            find(p, frame, token)
        assert len(sent) == previous + 1

    def undo_redo(token, other):
        title(a, f)
        a.keyboard.press("Control+z")
        find(b, g, token, False)
        find(b, g, other)
        a.keyboard.press("Control+y")
        find(b, g, token)
        find(b, g, other)

    def point(x, y):
        a.bring_to_front()
        page = f.locator("#pages .page").first
        box = page.bounding_box()
        page.click(position={"x": box["width"] * x, "y": box["height"] * y})

    try:
        point(0.27, 0.204)
        select("지원대상")
        title(b, g)
        b.keyboard.type("Q")
        find(a, f, "QAlpha")
        review("신청대상")
        title(b, g)
        b.keyboard.type("Y")
        find(a, f, "YQAlpha")
        a.screenshot(path=out / "rebase.png")
        apply("신청대상")
        undo_redo("신청대상", "YQAlpha")
        print(
            "peer title edits during compose and review retained, one apply, local history"
        )
        title(a, f)
        first, second = json.loads(text(f))["body"][:2]
        assert first["chars"][0]["bold"] != first["chars"][7]["bold"]
        original = first["text"] + "\n" + second["text"]
        select(original)
        review("한 문단", invalid=True)
        assert len(sent) == 1
        review(first["text"].replace("Alpha", "Gamma") + "\n□ 주요 운영 사항")
        a.screenshot(path=out / "rich.png")
        apply("주요 운영 사항")
        undo_redo("주요 운영 사항", "신청대상")
        head, next_p = json.loads(text(g))["body"][:2]
        assert (
            head["chars"] == first["chars"]
            and next_p["properties"] == second["properties"]
        )
        print("mixed body paragraphs preserved, refused LF mismatch, undo redo")
        point(0.443, 0.305)
        a.keyboard.press("End")
        a.keyboard.press("Enter")
        a.keyboard.type("ABC", delay=40)
        find(b, g, "ABC")
        a.keyboard.press("Home")
        a.keyboard.press("ArrowUp")
        select("안내문\nABC")
        review("안내서\nABCD")
        a.screenshot(path=out / "rich-cell.png")
        if "--recovery" in sys.argv:
            import httpx

            post = site.team_link.post

            async def lose_apply(path, *args, **kwargs):
                response = await post(path, *args, **kwargs)
                if path.endswith("/shared/apply") and response.is_success:
                    return httpx.Response(502)
                return response

            site.team_link.post = lose_apply
            try:
                apply("ABCD")
                expect(a.locator(".shared-pane footer")).to_contain_text(
                    "공동 문서에 반영됨"
                )
            finally:
                site.team_link.post = post
        else:
            apply("ABCD")
        undo_redo("ABCD", "YQGamma")
        assert len(sent) == 3
        print("PASS P2 multiline cell, one apply per double click")
        if "--recovery" in sys.argv:
            recovery(a, b, c, f, g, h, site, out, select, review)
    except Exception:
        a.screenshot(path=out / "issue.png")
        print("last UI state", a.locator(".shared-pane footer").all_inner_texts())
        raise


def recovery(a, b, c, f, g, h, site, out, select, review):
    import asyncio, hashlib, threading, zipfile
    from starlette.exceptions import HTTPException

    post = site.team_link.post
    captured = []
    release = threading.Event()

    async def interrupt(path, *args, **kwargs):
        response = await post(path, *args, **kwargs)
        if path.endswith("/shared/export"):
            captured.append(hashlib.sha256(response.content).hexdigest())
            if len(captured) == 1:
                raise HTTPException(503, "link_unavailable")
            for _ in range(500):
                if release.is_set():
                    break
                await asyncio.sleep(0.04)
            assert release.is_set()
        return response

    site.team_link.post = interrupt
    try:
        a.bring_to_front()
        with a.expect_response(lambda r: "action=save" in r.url) as failed:
            btn(a, "버전 저장").click()
        assert failed.value.status == 503
        expect(a.locator(".shared-pane footer")).to_contain_text("다시")
        a.screenshot(path=out / "save-failed.png")
        print("save failure confirmed")
        with a.expect_response(
            lambda r: "action=save" in r.url, timeout=30000
        ) as saved_n:
            btn(a, "버전 저장").click()
            for _ in range(160):
                if len(captured) == 2:
                    break
                a.wait_for_timeout(50)
            assert len(captured) == 2
            title(b, g)
            b.keyboard.type("N")
            find(a, f, "NYQGamma")
            release.set()
        assert saved_n.value.json()["number"] == 2
        expect(a.locator(".shared-pane footer")).to_contain_text("이후 변경 있음")
        a.screenshot(path=out / "race.png")
        print("N saved v2, N+1 retained")
    finally:
        release.set()
        site.team_link.post = post

    title(a, f)
    select("NYQGamma")
    review("보류문구")
    site.restart()
    print("restarted workspace")
    a.reload(wait_until="domcontentloaded")

    def library():
        btn(a, "업무공간").click()
        btn(a, "공유 업무공간").click()
        a.get_by_text("행정혁신팀", exact=True).first.click()

    library()
    f = enter(a)
    expect(a.locator(".shared-pane footer")).to_contain_text("이전 수정이 반영")
    print("server lookup confirmed pending operation after restart")
    for token in ("NYQGamma", "ABCD", "신청대상"):
        find(a, f, token)
    find(a, f, "보류문구", False)
    assert not btn(a, "적용").count()
    btn(a, "버전 저장").click()
    expect(a.locator(".shared-pane footer")).to_contain_text("v3 저장됨")
    a.screenshot(path=out / "resumed.png")
    print("v3 after restart, pending review gone")
    btn(a, "공동편집 나가기").click()
    library()
    btn(a, "저장 후 종료").click()
    expect(btn(a, "버전 저장")).to_have_count(0)
    a.get_by_text("공동작성.hwpx", exact=True).click()

    def download(number, contains):
        row = a.locator(".team-version").filter(has_text="v" + str(number))
        with a.expect_download() as dl:
            btn(row, "다운로드").click()
        path = out / f"rich-v{number}.hwpx"
        dl.value.save_as(str(path))
        with zipfile.ZipFile(path) as z:
            assert z.testzip() is None
            from defusedxml import ElementTree as ET

            txt = "".join(ET.fromstring(z.read("Contents/section0.xml")).itertext())
            assert (
                ("NYQGamma" in txt) == contains
                and "YQGamma" in txt
                and "ABCD" in txt
                and "보류문구" not in txt
            )
        return hashlib.sha256(path.read_bytes()).hexdigest()

    prior = download(2, False)
    assert prior == captured[1] and prior != download(3, True)
    btn(a.locator(".team-version").filter(has_text="v2"), "새 버전으로 복원").click()
    expect(a.get_by_text("저장본 v4", exact=False).first).to_be_visible()
    assert download(4, False) == prior
    a.screenshot(path=out / "restored.png")
    independent = enter(a)
    find(a, independent, "YQGamma")
    find(a, independent, "NYQGamma", False)
    find(a, independent, "ABCD")
    assert not btn(a, "적용").count()
    a.screenshot(path=out / "independent.png")
    print("PASS P3 restored v4 equals v2, v3 retained, independent reopen")


def finish_race(a, b, c, g, h, site, out):
    """Let the second editor type after the owner's snapshot, before the real finish."""
    import asyncio, threading

    btn(a, "공동편집 나가기").click()
    btn(a, "업무공간").click()
    btn(a, "공유 업무공간").click()
    a.get_by_text("행정혁신팀", exact=True).first.click()
    post = site.team_link.post
    reached, release = threading.Event(), threading.Event()

    async def late_finish(path, *args, **kwargs):
        if path.endswith("/shared/finish"):
            reached.set()
            for _ in range(500):
                if release.is_set():
                    break
                await asyncio.sleep(0.04)
            assert release.is_set()
        return await post(path, *args, **kwargs)

    site.team_link.post = late_finish
    try:
        with a.expect_response(lambda r: "action=end" in r.url, timeout=30000) as end:
            btn(a, "저장 후 종료").click()
            for _ in range(240):
                if reached.is_set():
                    break
                a.wait_for_timeout(50)
            assert reached.is_set()
            title(b, g)
            b.keyboard.type("Late")
            find(c, h, "LateAlpha")
            release.set()
        assert end.value.status == 409
    finally:
        release.set()
        site.team_link.post = post
    a.bring_to_front()
    expect(a.get_by_text("저장본 v2", exact=False).first).to_be_visible()
    expect(btn(a, "저장 후 종료")).to_be_enabled()
    a.screenshot(path=out / "finish-conflict.png")
    btn(a, "저장 후 종료").click()
    expect(btn(a, "저장 후 종료")).to_have_count(0)
    expect(a.get_by_text("저장본 v3", exact=False).first).to_be_visible()
    new = enter(a)
    find(a, new, "LateAlpha")
    find(a, new, "Beta")
    print(
        "PASS P3 stale finish 409, explicit save-and-finish retained peer input in v3"
    )
