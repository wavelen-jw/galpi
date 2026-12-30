"""Real Chromium entry/re-entry timings on a disposable Galpi + Onedit pair.

Pass the pinned kit directory, --warm --ops and optionally --delay. Never point
this at a remote host. Credentials, links, source text and screenshots stay out
of the results, including when an assertion fails.
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
import zipfile
import hashlib
from defusedxml import ElementTree as ET
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect

from galpi_teams_browser import init, KIT_VERSION, OUT, TEST_PG


def button(p, text):
    return p.get_by_role("button", name=text, exact=True)


def limited(site):
    """Reproducible response delays on loopback, not an Internet throughput estimate."""

    async def serve(scope, receive, send):
        if scope["type"] == "http":
            path = scope["path"]
            delay = 0.075
            if path.endswith("-rhwp_bg.wasm"):
                delay = 6.3 if args.slow else 1.5
            elif path.startswith("/work/assets/index-") and path.endswith(".js"):
                delay = 0.52
            await asyncio.sleep(delay)
        await site(scope, receive, send)

    return serve


def late_sync(site):
    """Keep the real grant and socket, delay just the first data frame."""
    opened = 0

    async def serve(scope, receive, send):
        nonlocal opened
        if scope["type"] != "websocket":
            return await site(scope, receive, send)
        opened += 1
        ordinal = {"member": 2, "guest": 3, "memberReturn": 4}[args.late_sync]
        if opened != ordinal:
            return await site(scope, receive, send)
        first = True

        async def delayed_frame(message):
            nonlocal first
            if first and message["type"] == "websocket.send":
                first = False
                print("holding first snapshot", args.late_sync, flush=True)
                await asyncio.sleep(13.4)
            await send(message)

        await site(scope, receive, delayed_frame)

    return serve


OBSERVE = """
(() => {
  const now=()=>Math.round(performance.timeOrigin+performance.now());
  const t=window.trial={nav:Math.round(performance.timeOrigin)};
  if(window===top) {
    addEventListener('click',e=>{
      if(!e.isTrusted)return;
      const b=e.target.closest?.('button');
      if(['문서 열기','참여하기'].includes(b?.textContent.trim())||b?.ariaLabel?.endsWith('다시 열기')||
         b?.matches('.coauthor .move-to'))
        t.click=now();
    },true);
    new MutationObserver(()=>{
      const status=[...document.querySelectorAll('.editor-status')].find(e=>e.offsetHeight>0);
      if(t.click && !t.sync && status?.textContent.includes('동기화됨'))t.sync=now();
    }).observe(document,{subtree:true,childList:true,characterData:true});
    addEventListener('message',e=>{
      if(e.origin!=='https://editor.galpi.test:'+location.port||
         ![...document.querySelectorAll('iframe[title="온편집 공동편집"]')].some(f=>f.contentWindow===e.source))return;
      if(e.data?.type==='galpi-ready')t.ready=now();
      if(e.data?.type==='onedit-entry-metrics-v1')t.metrics=now();
    });
  } else if(location.pathname==='/ai/live/'){
    new MutationObserver((_,ob)=>{if(document.querySelector('#pages svg')){t.svg=now();ob.disconnect();}})
      .observe(document,{subtree:true,childList:true});
  }
})();
"""

LIVE = 'iframe[title="온편집 공동편집"]'


async def page(browser, state=None, constrained=None):
    context = await browser.new_context(
        ignore_https_errors=True, viewport={"width": 1440, "height": 920}, storage_state=state
    )
    await context.add_init_script(OBSERVE)
    if constrained:
        await context.add_init_script(
            {
                "small": "Object.defineProperty(navigator,'deviceMemory',{value:2});",
                "reduced": "Object.defineProperty(navigator,'connection',{value:{saveData:true}});",
                "heap": (
                    "if (window===top) Object.defineProperty(performance,'memory',"
                    "{value:{usedJSHeapSize:85,jsHeapSizeLimit:100}});"
                ),
                "no-move": "delete Element.prototype.moveBefore;",
            }[constrained]
        )
    p = await context.new_page()
    p.down_mbps = getattr(browser, "down_mbps", 0)
    if p.down_mbps:
        # Per-tab link shaping includes same-site iframe transfers. Verify the
        # actual encoded and decoded sizes in the frame's Resource Timing API.
        cdp = await context.new_cdp_session(p)
        await cdp.send("Network.enable")
        await cdp.send("Network.emulateNetworkConditions", {
            "offline": False, "latency": 40,
            "downloadThroughput": p.down_mbps * 125000, "uploadThroughput": -1,
        })
    p.set_default_timeout(30000)
    p.counts = {"hcr": 0, "engine": 0, "live": 0, "lookup": 0, "redeem": 0, "engineOK": 0}

    def count(r):
        path = urlsplit(r.url).path
        if path.endswith("-rhwp_bg.wasm"):
            p.counts["engine"] += 1
        elif path.endswith(("/HCRDotum.woff", "/HANBatang.woff")):
            p.counts["hcr"] += 1
        elif path == "/ai/live/":
            p.counts["live"] += 1
        elif path == "/work/guest" and r.method == "POST":
            p.counts["lookup"] += 1
        elif path.endswith(("/redeem", "/link/open", "/panel/join")):
            p.counts["redeem"] += 1

    def completed(r):
        if urlsplit(r.url).path.endswith("-rhwp_bg.wasm"):
            p.counts["engineOK"] += 1

    p.on("request", count)
    p.on("requestfinished", completed)
    p.on("dialog", lambda d: d.accept())
    return p


async def account(browser, host, code, i):
    p = await page(browser)
    await p.goto(host + "/")
    await p.get_by_role("link", name="회원가입", exact=True).click()
    await p.locator("#account-email").fill(f"timing{i}@example.org")
    await p.locator("#account-name").fill(("가상하늘", "가상바다")[i])
    await p.locator("#signup-code").fill(code)
    await button(p, "가입하고 비밀번호 받기").click()
    await button(p, "보관했어요. 시작하기").click()
    await expect(p.locator("#chat-sidebar .identity")).to_be_visible()
    state = await p.context.storage_state()
    await p.context.close()
    return state


async def begin(p, host, file, password, during):
    await p.goto(host + "/", wait_until="domcontentloaded")
    await expect(p.locator("#chat-sidebar .identity")).to_be_visible()
    if during:
        for _ in range(160):
            if p.counts["engine"]:
                break
            await asyncio.sleep(0.05)
        assert p.counts["engine"] == 1
    await button(p, "함께 쓰기").click()
    d = p.get_by_role("dialog", name="함께 쓰기", exact=True)
    if file:
        await d.locator("input[type=file]").set_input_files(
            {"name": "가상공동.hwpx", "mimeType": "application/hwp+zip", "buffer": file.read_bytes()}
        )
    else:
        await button(d, "새 문서").click()
        await d.get_by_label("문서 제목").fill("가상공동" + secrets.token_hex(4))
    if password:
        await d.get_by_label("입장 암호 설정").check()
        await d.get_by_label("입장 암호", exact=True).fill(password)
    await button(d, "게스트 참여 링크 만들기").click()
    link = await d.get_by_label("함께 쓰기 초대 링크").input_value()
    assert link.startswith(host + "/#join=")
    assert p.counts["redeem"] == 0
    return link, button(d, "문서 열기")


async def visit(p, link, name, password):
    await p.bring_to_front()
    await p.goto(link, wait_until="domcontentloaded")
    go = button(p, "참여하기")
    await expect(go).to_be_visible()
    if name:
        await p.get_by_label("이름", exact=True).fill(name)
    else:
        await expect(p.get_by_label("이름", exact=True)).to_have_count(0)
    if password:
        await p.get_by_label("입장 암호", exact=True).fill(password)
        assert not p.counts["live"] and not p.counts["engine"]
    assert not p.counts["redeem"] and p.counts["lookup"] == 1
    return go


async def verify(f, text):
    # A boolean crosses the frame boundary, never the user's document.
    for _ in range(160):
        if await f.locator("body").evaluate(
            "(el,t)=>JSON.stringify(window.studioNext.inspect().semantic).includes(t)", text
        ):
            return
        await asyncio.sleep(0.075)
    raise AssertionError("The test edit was not observed")


async def write(p, text, glyph=None):
    f = p.frame_locator(LIVE)
    await p.bring_to_front()
    edit_page = getattr(p.context.browser, "edit_page", None)
    if edit_page or glyph is not None:
        # SVG glyphs can be pointer-transparent. Click the actual text layer
        # after scrolling and two layout frames, never call an editing API.
        if edit_page:
            sheet = f.locator("#pages .page").nth(edit_page - 1)
            await sheet.evaluate("e=>e.scrollIntoView({block:'center'})")
            chars = sheet.locator("svg text")
            await expect(chars.first).to_be_visible(timeout=12000)
            if glyph is None:
                glyph = await chars.evaluate_all("""nodes=>nodes.findIndex(e=>{
                  const r=e.getBoundingClientRect();
                  return r.y>130 && r.bottom<innerHeight-80 && r.width>5 && e.textContent.trim();
                })""")
                assert glyph >= 0, "No visible text on the specified page"
            target = chars.nth(glyph)
        else:
            target = f.locator("#pages svg text").nth(glyph)
        await target.scroll_into_view_if_needed()
        await target.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        box = await target.bounding_box()
        assert box and box["width"] > 0
        await p.mouse.click(box["x"] + min(3, box["width"] / 2), box["y"] + box["height"] / 2)
    else:
        page1 = f.locator("#pages .page").first
        await page1.click(position={"x": 135, "y": 133})
        await p.keyboard.press("Control+Home")
    await p.keyboard.press("Home")
    await p.keyboard.type(text, delay=35)
    await verify(f, text)


async def enter(p, go, role, text="", peer=None, *, glyph=None):
    await go.click()
    await p.wait_for_function("""()=>!!window.trial?.sync ||
        !!document.querySelector('.guest-page [role="status"],.shared-pane .editor-placeholder button')""",
        timeout=55000)
    if not await p.evaluate("()=>!!window.trial?.sync"):
        raise AssertionError(f"{role} could not synchronize")
    f = p.frame_locator(LIVE)
    await expect(f.locator("#pages svg").first).to_be_visible(timeout=20000)
    visible = await p.evaluate("Math.round(performance.timeOrigin+performance.now())")
    if text:
        try:
            await write(p, text, glyph)
        except Exception:
            print("synchronized, input not confirmed", role)
            raise
    first = await p.evaluate("Math.round(performance.timeOrigin+performance.now())")
    if peer:
        await verify(peer.frame_locator(LIVE), text)
    top = await p.evaluate("""()=>({...window.trial,
      lookup:Math.round(performance.timeOrigin+(performance.getEntriesByType('resource')
       .find(x=>new URL(x.name).pathname==='/work/guest')?.startTime??0))})""")
    metrics = await f.locator("body").evaluate("""()=> {
      const entries=performance.getEntriesByType('resource');
      const code=entries.filter(e=>/[/]ai[/]live[/]assets[/].+[.](js|css)$/.test(new URL(e.name).pathname));
      const engine=entries.find(e=>new URL(e.name).pathname.endsWith('-rhwp_bg.wasm'));
      const fonts=entries.filter(e=>/[/](HCRDotum|HANBatang)\\.woff$/.test(new URL(e.name).pathname));
      const extra=entries.filter(e=>!fonts.includes(e)&&e.transferSize>0&&
        /[/]public[/]fonts[/][^/]+[.](woff2?|ttf|otf)$/.test(new URL(e.name).pathname));
      return {...window.trial,engineAt:engine?Math.round(performance.timeOrigin+engine.startTime):null,
        engineBytes:engine?.transferSize??0,fontBytes:fonts.reduce((a,e)=>a+e.transferSize,0),
        extraFontBytes:extra.reduce((a,e)=>a+e.transferSize,0),
        extraFontTimes:extra.map(e=>[e.startTime,e.responseEnd].map(x=>Math.round(performance.timeOrigin+x))),
        codeBytes:code.reduce((a,e)=>a+(e.transferSize?e.encodedBodySize:0),0),
        decodedCode:code.reduce((a,e)=>a+(e.transferSize?e.decodedBodySize:0),0),
        downloadedCode:code.filter(e=>e.transferSize).length,
        fonts:fonts.length,fontHints:fonts.filter(e=>e.initiatorType==='link').length,
        local:[...document.fonts].filter(f=>f.status==='loaded' &&
        /함초롬|HCR ?(Batang|Dotum)/i.test(f.family)).length};
    }""")
    click = top["click"]
    if args.late_sync == role:
        assert top["sync"] - click >= 13400, "Slow socket fixture did not delay this participant"
        assert p.counts["redeem"] == (1 if role == "guest" else 3), "Unexpected re-admission"
    # Include only completed transfers and separate late fonts. A resource
    # spanning synchronization cannot be attributed wholly to time to entry.
    extra = metrics["extraFontTimes"]
    return dict(
        role=role,
        click=click,
        sync=top["sync"] - click,
        navSync=top["sync"] - top["nav"],
        ready=top.get("ready", click) - click,
        visible=visible - click,
        typed=first - click if text else None,
        lookupAt=top["lookup"] - top["nav"],
        editorAt=metrics["nav"] - click,
        entryEvent=bool(top.get("metrics")),
        **p.counts,
        wasmAt=metrics["engineAt"] - click if metrics["engineAt"] else None,
        fontBytes=metrics["fontBytes"],
        extraFontBytes=metrics["extraFontBytes"],
        extraFontCount=len(extra),
        extraFontBeforeSync=sum(end <= top["sync"] for _, end in extra),
        extraFontFirstAt=min((start - click for start, _ in extra), default=None),
        extraFontLastAt=max((end - click for _, end in extra), default=None),
        fonts=metrics["fonts"],
        fontHints=metrics["fontHints"],
        local=metrics["local"],
        engineBytes=metrics["engineBytes"],
        codeBytes=metrics["codeBytes"],
        decodedCode=metrics["decodedCode"],
        downloadedCode=metrics["downloadedCode"],
        downMbps=p.down_mbps,
    )


def report(rows, run):
    for row in rows:
        row["run"] = run
        row["version"] = KIT_VERSION
        print(
            run,
            row["role"],
            "sync",
            row["sync"],
            "typed",
            row["typed"],
            "engine",
            row["engine"],
            "lookup",
            row["lookupAt"],
            "wasm",
            row["wasmAt"],
            flush=True,
        )
    with (OUT / "entry.jsonl").open("a") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


def contents(path):
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        roots = [
            ET.fromstring(z.read(k))
            for k in z.namelist()
            if k.startswith("Contents/section") and k.endswith(".xml")
        ]
        nodes = [n for root in roots for n in root.iter()]
        tags = [n.tag.rsplit("}", 1)[-1] for n in nodes]
        counts = {k: tags.count(k) for k in ["p", "tbl", "tc", "pic", "fieldBegin", "lineBreak", "tab"]}
        counts["memos"] = sum(n.attrib.get("type") == "MEMO" for n in nodes)
        counts["images"] = sum(k.startswith("BinData/") for k in z.namelist())
        # Text following hp:lineBreak and hp:tab lives in the child's tail.
        return counts, "".join(part for n in nodes if n.tag.endswith("}t") for part in n.itertext())


async def save_reopen(a, b, host, args, tokens, run):
    name = "가상공동.hwpx"
    await a.bring_to_front()
    await button(a, "버전 저장").click()
    await expect(a.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨", timeout=40000)
    print("PASS v2")
    tab = await a.context.new_page()
    await tab.goto(host + "/")
    await button(tab, "업무공간").click()
    d = tab.get_by_role("dialog", name="업무공간", exact=True)
    await button(d, "공유 문서함").click()
    await button(d, "내가 공유함").click()
    await button(d, name + " 상세 보기").click()
    async with tab.expect_download() as received:
        await button(d, name + " 저장본 다운로드").click()
    download = await received.value
    saved = await download.path()
    initial, before = contents(args.file)
    counts, after = contents(saved)
    print("structure", initial, counts)
    assert counts == initial
    for t in tokens:
        assert after.count(t) == before.count(t) + 1
        after = after.replace(t, "", 1)
    assert after == before
    print("PASS downloaded CRC, unchanged text and counts")
    await tab.close()
    await b.bring_to_front()
    await button(b, "문서 닫기").click()
    await b.goto("about:blank")
    b.counts.update(dict.fromkeys(b.counts, 0))
    await b.goto(host + "/")
    await button(b, "함께 쓰기").click()
    report([await enter(b, button(b, name + " 다시 열기"), "memberReturn")], run)
    for t in tokens:
        await verify(b.frame_locator(LIVE), t)
    print("PASS member reopen v2 without invitation")
    if args.check_pages:
        # Long documents can render off-screen pages lazily. A semantic
        # snapshot alone does not establish that a person can see them.
        pages = b.frame_locator(LIVE).locator("#pages .page")
        size = await pages.count()
        assert size >= args.check_pages
        for idx in (size - 1, size // 2, 0):
            sheet = pages.nth(idx)
            await sheet.scroll_into_view_if_needed()
            await expect(sheet).to_be_in_viewport(timeout=12000)
            await expect(sheet.locator("svg text").first).to_be_visible(timeout=12000)
        print("PASS last, middle, first page rendered after reopen", size)


async def vacant_reentry(site, browser, host, states, args, run, link, tokens):
    """No open client can supply the in-memory draft after the service restarts."""
    start = time.monotonic()
    await asyncio.sleep(args.vacant)
    print("empty room seconds", round(time.monotonic() - start, 2))
    await asyncio.to_thread(site.restart)
    b = await page(browser, states[1])
    await b.goto(host + "/")
    await button(b, "함께 쓰기").click()
    report([await enter(b, button(b, "가상공동.hwpx 다시 열기"), "memberReturn")], run)
    for token in tokens:
        await verify(b.frame_locator(LIVE), token)
    g = await page(browser)
    report([await enter(g, await visit(g, link, "재참여", ""), "revisit", "Rsm", b, glyph=args.glyph)], run)
    a = await page(browser, states[0])
    await a.goto(host + "/")
    await button(a, "함께 쓰기").click()
    owner_doc = a.locator(".coauthor .move-to").filter(has_text="가상공동.hwpx")
    report([await enter(a, owner_doc, "owner")], run)
    await verify(a.frame_locator(LIVE), "Rsm")
    await save_reopen(a, b, host, args, [*tokens, "Rsm"], run)
    print("PASS restored room and previous guest link, edited again after restart")
    await asyncio.gather(*(p.context.close() for p in (a, b, g)))


async def cache_reentry(browser, host, state):
    """Exercise cold, warm and storage-denied guest frames in the same tab."""
    a = await page(browser, state)
    link, go = await begin(a, host, None, "", False)
    report([await enter(a, go, "owner", "Own")], 0)
    g = await page(browser)
    for step, marker in enumerate(("Ont", "Two", "Thr", "For")):
        if step:
            await g.goto("about:blank")
            g.counts.update(dict.fromkeys(g.counts, 0))
        if step > 1:
            storage = "indexedDB" if step == 2 else "localStorage"
            await g.context.add_init_script(f"""
                if(location.pathname==='/ai/live/')Object.defineProperty(window,'{storage}',{{
                  get(){{throw new DOMException('storage denied','SecurityError')}}
                }});
            """)
        go = await visit(g, link, "대조", "")
        row = await enter(g, go, "revisit" if step else "guest", marker, a)
        report([row], step)
        if not step:
            fallback = row["hcr"]
            assert 0 <= fallback <= 2 and row["fontHints"] == fallback
        assert row["hcr"] == (0 if step == 1 else fallback)
        assert row["fontHints"] == (fallback if step in (0, 3) else 0)
        assert (row["engine"] == 0) == (step == 1)
        print("font requests", row["hcr"], "transfer bytes", row["fontBytes"])
    print("PASS cold, warm, no byte cache and no local storage")
    await asyncio.gather(a.context.close(), g.context.close())


async def warm_member(p, host):
    """A slow private frame must not block the public Core or admit a user."""
    # Chrome also reports 3g on high-latency links with fast body transfers.
    # Leave the entry module's actual Resource Timing measurements intact.
    await p.add_init_script("""if(window===top)Object.defineProperty(navigator,'connection',{
        value:Object.assign(new EventTarget(),{effectiveType:'3g',saveData:false})});""")
    paused = asyncio.Event()
    resume = asyncio.Event()
    resumed = asyncio.Event()

    async def hold(route):
        paused.set()
        await resume.wait()
        await route.continue_()
        resumed.set()

    await p.route("**/galpi-connect", hold, times=1)
    try:
        await p.goto(host + "/", wait_until="domcontentloaded")
        await asyncio.wait_for(paused.wait(), 12)
        await p.wait_for_function("()=>!!window.trial?.ready", timeout=20000)
        assert p.counts["live"] == p.counts["engine"] == p.counts["engineOK"] == 1
        assert not p.counts["lookup"] and not p.counts["redeem"]
    finally:
        resume.set()
        if paused.is_set():
            await asyncio.wait_for(resumed.wait(), 5)
    await p.goto("about:blank")
    p.counts.update(dict.fromkeys(p.counts, 0))


async def trial(browser, host, states, args, run, site):
    password = secrets.token_urlsafe(12) if args.protected else ""
    a = await page(browser, states[0], args.constrained)
    link, open_doc = await begin(a, host, args.file, password, args.during)
    if args.constrained in ("small", "reduced", "heap"):
        await asyncio.sleep(0.65)
        assert not a.counts["live"] and not a.counts["engine"]
    report([await enter(a, open_doc, "owner", "Own", glyph=args.glyph)], run)
    b = await page(browser, states[1], args.constrained)
    if args.warm_member:
        await warm_member(b, host)
    go = await visit(b, link, "", password)
    if args.constrained:
        assert not b.counts["live"]
    member = await enter(b, go, "member", "Mbr", a, glyph=args.glyph)
    report([member], run)
    if args.warm_member:
        assert member["live"] == 1 and not member["engine"] and not member["engineBytes"]
        print("PASS invite reused verified engine across navigation despite pending personal admission")
    g = await page(browser, constrained=args.constrained)
    go = await visit(g, link, "참여자", password)
    if args.constrained:
        assert not g.counts["live"]
    if password:
        await g.get_by_label("입장 암호", exact=True).fill("wrong-code")
        await go.click()
        await expect(g.get_by_role("alert")).to_contain_text("입장 암호")
        assert not g.counts["live"] and not g.counts["engine"] and not g.counts["redeem"]
        await g.get_by_label("입장 암호", exact=True).fill(password)
        print("PASS wrong password, no frame, engine or redemption")
    report([await enter(g, go, "guest", "Gst", b, glyph=args.glyph)], run)
    await verify(a.frame_locator(LIVE), "Gst")
    tokens = ["Own", "Mbr", "Gst"]
    if args.vacant:
        await asyncio.gather(*(p.goto("about:blank") for p in (a, b, g)))
        await asyncio.gather(*(p.context.close() for p in (a, b, g)))
        return await vacant_reentry(site, browser, host, states, args, run, link, tokens)
    if args.idle:
        start = time.monotonic()
        print("begin idle", args.idle, flush=True)
        await asyncio.sleep(args.idle)
        await write(b, "Rsm", args.glyph)
        await asyncio.gather(*(verify(p.frame_locator(LIVE), "Rsm") for p in (a, g)))
        tokens.append("Rsm")
        print("PASS real idle", round(time.monotonic() - start, 1), "then edit and receive")
    if args.save:
        await save_reopen(a, b, host, args, tokens, run)
    if args.revisit:
        await g.goto("about:blank")
        g.counts.update(dict.fromkeys(g.counts, 0))
        go = await visit(g, link, "재참여", password)
        report([await enter(g, go, "revisit", "Rev", a, glyph=args.glyph)], run)
    await asyncio.sleep(0.3)
    for p in (g, b, a):
        await p.context.close()


async def check_timings(site, browser, host, state, slow):
    rows = [json.loads(line) for line in (OUT / "entry.jsonl").read_text().splitlines()]

    # The dashboard caps recent events across all features. For multi-run
    # trials read only the non-identifying measurements in the disposable DB.
    def read_entries():
        with site.ops.connect() as pg:
            return pg.execute(
                "SELECT status,ms,metrics FROM events WHERE event='browser.live.startup' ORDER BY ms"
            ).fetchall()

    for _ in range(25):
        entries = await asyncio.to_thread(read_entries)
        if len(entries) >= len(rows):
            break
        await asyncio.sleep(0.2)
    report = await asyncio.to_thread(site.ops.report)
    samples = [dict(status=r[0], duration=r[1], values=r[2]) for r in entries]
    (OUT / "samples.json").write_text(json.dumps(samples, indent=2))
    print("timings", len(samples), "expected", len(rows), "errors", site.ops.failures)
    assert len(entries) == len(rows)
    for row in sorted(rows, key=lambda r: r["sync"]):
        role = {"owner": 1, "member": 2, "memberReturn": 2}.get(row["role"], 3)
        sample = next(r for r in samples if r["values"]["entryRole"] == role)
        samples.remove(sample)
        values = sample["values"]
        assert sample["status"] == 200 and values["entryRole"] == role
        assert abs(sample["duration"] - row["sync"]) < 350, "Dashboard time differs from observed DOM"
        assert "displayMs" in values
        assert values["engine"] in (1, 2) and "verifiedMs" in values
        assert ("longest" in values) == (sample["duration"] >= 6000)
    if slow:
        assert report["longEntries"]
    a = await page(browser, state)
    await a.goto(host + "/")
    uid = await a.evaluate("async()=> (await (await fetch('/work/session')).json()).workspace")
    assert uid
    os.environ["GALPI_OPS_ADMINS"] = uid
    await a.goto(host + "/work/ops")
    await a.get_by_role("link", name="문서·공동편집", exact=True).click()
    section = a.locator("article").filter(has=a.locator("h2").filter(has_text="공동편집 입장"))
    await expect(section.get_by_text("개설자", exact=True).first).to_be_visible()
    await expect(section.get_by_text("게스트", exact=True).first).to_be_visible()
    await section.screenshot(path=OUT / "timing-summary.png")
    await a.context.close()
    print("PASS operations timings and dashboard")


async def participants(browser, host, states, args, run):
    """10 independent browser profiles, one writer, one room."""
    a = await page(browser, states[0])
    link, launch = await begin(a, host, args.file, "", False)
    pages = [a, await page(browser, states[1])]
    pages.extend(await asyncio.gather(*(page(browser) for _ in range(8))))
    buttons = [
        launch,
        *await asyncio.gather(
            *(visit(p, link, "" if i == 1 else f"동료{i}", "") for i, p in enumerate(pages[1:], 1))
        ),
    ]
    roles = ["owner", "member"] + ["guest"] * 8
    if args.think:
        await asyncio.sleep(args.think)
        assert all(not p.counts["redeem"] for p in pages)
    cdp = await browser.new_browser_cdp_session()

    async def cpu():
        data = await cdp.send("SystemInfo.getProcessInfo")
        return {x["id"]: x["cpuTime"] for x in data["processInfo"]}

    previous = await cpu()
    started = time.monotonic()
    server = time.process_time()
    tasks = [enter(p, go, role) for p, go, role in zip(pages, buttons, roles, strict=True)]
    if args.group == "together":
        rows = await asyncio.gather(*tasks)
    else:
        rows = [await t for t in tasks]
    elapsed = time.monotonic() - started
    python_cpu = time.process_time() - server
    current = await cpu()
    browser_cpu = sum(n - previous.get(pid, 0) for pid, n in current.items())
    await cdp.detach()
    cpus = len(os.sched_getaffinity(0))
    print(
        "elapsed",
        round(elapsed, 2),
        "Chrome CPU seconds",
        round(browser_cpu, 2),
        "test + web CPU seconds",
        round(python_cpu, 2),
        "available CPUs",
        cpus,
    )
    with (OUT / "cpu.jsonl").open("a") as out:
        out.write(
            json.dumps(dict(elapsed=elapsed, browser=browser_cpu, python=python_cpu, cpus=cpus)) + "\n"
        )
    report(rows, run)
    span = max(r["click"] for r in rows) - min(r["click"] for r in rows)
    print("click spread", span, "ms")
    assert span < 1000 if args.group == "together" else span >= sum(r["sync"] for r in rows[:-1])
    await asyncio.gather(
        *(expect(p.locator(".editor-status:visible")).to_contain_text("동기화됨") for p in pages)
    )
    await write(a, "GroupX", args.glyph)
    await asyncio.gather(*(verify(p.frame_locator(LIVE), "GroupX") for p in pages[1:]))
    print("PASS 1 writer, 9 peers received")
    for p in pages[1:]:
        assert p.counts["lookup"] == 2
    await button(a, "버전 저장").click()
    await expect(a.locator(".shared-pane .editor-status")).to_contain_text("v2 저장됨", timeout=40000)
    print("PASS saved v2")
    await asyncio.gather(*(p.context.close() for p in pages))


async def retry_admission(p, link, owner, *, guest):
    """Delay the first redemption. A new grant requires an explicit user action."""
    held, release = asyncio.Event(), asyncio.Event()

    async def pause(route):
        held.set()
        await release.wait()
        await route.abort()

    await p.route("**/shared/redeem", pause, times=1)
    try:
        go = await visit(p, link, "게스트" if guest else "", "")
        await go.click()
        await asyncio.wait_for(held.wait(), 25)
        retry = button(p, "다시 참여" if guest else "다시 연결")
        await expect(retry).to_be_enabled(timeout=30000)
        await expect(p.locator(LIVE)).to_have_count(0)
        attempts = p.counts["redeem"]
        release.set()
        if guest:
            await retry.click()
            await p.get_by_label("이름", exact=True).fill("다시참여")
            retry = button(p, "참여하기")
        assert attempts == (1 if guest else 3) and p.counts["redeem"] == attempts
        await retry.click()
        await expect(p.locator(".editor-status")).to_contain_text("동기화됨", timeout=30000)
        assert p.counts["redeem"] == attempts * 2
        await verify(p.frame_locator(LIVE), "OK1")
        mark = "Gz1" if guest else "Mz1"
        await write(p, mark)
        await verify(owner.frame_locator(LIVE), mark)
        print("PASS pending admission detached, explicit retry synchronized", "guest" if guest else "member")
    finally:
        release.set()
        await p.context.close()


async def timeout_case(browser, host, states, site):
    a = await page(browser, states[0])
    link, open_doc = await begin(a, host, None, "", False)
    await enter(a, open_doc, "owner")
    g = await page(browser)
    held = asyncio.Event()
    release = asyncio.Event()

    async def pause(route):
        held.set()
        await release.wait()
        await route.abort()

    await g.route("**/ai/live/", pause, times=1)
    try:
        go = await visit(g, link, "지연점검", "")
        await go.click()
        await asyncio.wait_for(held.wait(), 10)
        await expect(g.get_by_role("status")).to_contain_text("초과", timeout=50000)
        assert not g.counts["redeem"]
        await expect(g.locator(LIVE)).to_have_count(0)
        for _ in range(24):
            data = await asyncio.to_thread(site.ops.report)
            if data["longEntries"]:
                break
            await asyncio.sleep(0.25)
        samples = [r for r in data["longEntries"] if r[2] == 408]
        assert len(samples) == 1
        _, _, _, ms, values = samples[0]
        assert 44500 <= ms <= 50000 and values["longest"] == 3 and values["entryRole"] == 3
        print("PASS stalled guest timeout", ms, "no redemption")
        await write(a, "OK1")
        release.set()
        await button(g, "다시 참여").click()
        await g.locator('input[name="name"]').fill("재입장")
        assert not g.counts["redeem"]
        await enter(g, button(g, "참여하기"), "revisit", "Try", a)
        await verify(g.frame_locator(LIVE), "OK1")
        assert g.counts["redeem"] == 1
        print("PASS fresh guest admission after explicit retry, original editor and content retained")
        await retry_admission(await page(browser, states[1]), link, a, guest=False)
        await retry_admission(await page(browser), link, a, guest=True)
    finally:
        release.set()
        await g.context.close()
        await a.context.close()


async def check(host, code, site, args):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            env=dict(os.environ),
            headless=True,
            executable_path=os.getenv("CHROME_BIN", "/usr/bin/google-chrome"),
            args=[
                "--host-resolver-rules=MAP *.galpi.test 127.0.0.1,MAP galpi.test 127.0.0.1",
                "--no-proxy-server",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows",
            ],
        )
        try:
            browser.down_mbps = args.down_mbps
            browser.edit_page = args.edit_page
            print("Chrome", browser.version, "Onedit", KIT_VERSION, "delay", args.delay, flush=True)
            states = [await account(browser, host, code, i) for i in range(2)]
            if args.timeout_case:
                return await timeout_case(browser, host, states, site)
            for run in range(args.runs):
                if args.cache_check:
                    await cache_reentry(browser, host, states[0])
                elif args.group:
                    await participants(browser, host, states, args, run)
                else:
                    await trial(browser, host, states, args, run, site)
            if args.timings:
                await check_timings(site, browser, host, states[0], args.slow)
            if args.ops:
                report = await asyncio.to_thread(site.ops.report)
                rooms = [row for row in report["summary"] if row[0].startswith("live.room.")]
                (OUT / "rooms.json").write_text(json.dumps(rooms))
        except Exception:
            if args.ops:
                with site.ops.connect() as db:
                    samples = db.execute(
                        "SELECT status,ms,metrics FROM events WHERE event='browser.live.startup' ORDER BY ms"
                    ).fetchall()
                (OUT / "failure-samples.json").write_text(json.dumps(samples))
            raise
        finally:
            await browser.close()


if __name__ == "__main__":
    opts = argparse.ArgumentParser()
    opts.add_argument("kit")
    opts.add_argument("--warm", action="store_true")
    opts.add_argument("--ops", action="store_true")
    opts.add_argument("--delay", action="store_true")
    opts.add_argument("--late-sync", choices=("member", "guest", "memberReturn"),
                      help="Deliver the first socket response after 13.4 seconds on one real connection")
    opts.add_argument("--down-mbps", type=int, default=0, help="Chrome download limit per tab and 40 ms latency")
    opts.add_argument("--group", choices=("together", "sequential"))
    opts.add_argument(
        "--think", type=float, default=0, help="Time in seconds before clicking in a group test"
    )
    opts.add_argument("--constrained", choices=("small", "reduced", "heap", "no-move"))
    opts.add_argument("--timeout-case", action="store_true")
    opts.add_argument("--slow", action="store_true")
    opts.add_argument("--timings", action="store_true")
    opts.add_argument("--during", action="store_true")
    opts.add_argument("--warm-member", action="store_true",
                      help="Verify a signed-in desktop opens the invitation without a second Core request")
    opts.add_argument("--save", action="store_true")
    opts.add_argument("--check-pages", type=int, default=0, help="Minimum pages to expect in a long text fixture")
    opts.add_argument("--revisit", action="store_true")
    opts.add_argument("--protected", action="store_true")
    opts.add_argument("--file", type=Path)
    opts.add_argument("--edit-page", type=int, help="One-based page for the click in a lazily rendered document")
    opts.add_argument(
        "--glyph", type=int, help="Click an editable text position across pages (zero-based SVG text index)"
    )
    opts.add_argument("--idle", type=int, default=0)
    opts.add_argument(
        "--vacant",
        type=int,
        default=0,
        help="Seconds to leave the room empty before restarting the test room server",
    )
    opts.add_argument(
        "--cache-check", action="store_true", help="Verify font and engine cache reuse and storage fallback"
    )
    opts.add_argument("--runs", type=int, default=1)
    args = opts.parse_args()
    if args.warm_member and (args.constrained or args.cache_check or args.group or args.timeout_case):
        opts.error("--warm-member needs a regular desktop entry run")
    if args.runs < 1 or min(args.idle, args.vacant, args.think, args.down_mbps) < 0:
        opts.error("Choose at least one run and nonnegative delays")
    if args.down_mbps and args.delay:
        opts.error("Choose per-tab shaping or fixed server delays")
    if args.late_sync:
        if args.runs != 1 or any((args.delay, args.down_mbps, args.vacant, args.cache_check,
                                  args.group, args.timeout_case, args.protected)):
            opts.error("--late-sync requires a single normal three-person run")
        if args.late_sync == "memberReturn" and not args.save:
            opts.error("--late-sync memberReturn requires --save")
    if args.save and (not args.file or args.runs != 1):
        opts.error("--save requires --file and one run per output folder")
    if args.check_pages and (not args.save or args.check_pages < 1):
        opts.error("--check-pages requires --save and a positive lower bound")
    if args.edit_page is not None and (not args.file or args.edit_page < 1):
        opts.error("--edit-page requires --file and a positive page number")
    if args.vacant and (not args.save or args.protected or args.revisit or args.idle):
        opts.error("--vacant requires --save --file and an unprotected link without --idle or --revisit")
    if sum(map(bool, (args.group, args.cache_check, args.timeout_case, args.vacant))) > 1:
        opts.error("Choose one of --group, --cache-check, --timeout-case or --vacant")
    if (args.timings or args.timeout_case) and not args.ops:
        opts.error("Telemetry checks require --ops")
    assert TEST_PG and not (OUT / "entry.jsonl").exists()
    if args.file:
        args.file = args.file.resolve(strict=True)
        original = hashlib.sha256(args.file.read_bytes()).digest()
    with (
        tempfile.TemporaryDirectory(prefix="galpi-entry-") as tmp,
        init(Path(tmp), limited if args.delay else late_sync if args.late_sync else None) as setup,
    ):
        try:
            asyncio.run(check(*setup[1:], args))
            if args.file:
                assert original == hashlib.sha256(args.file.read_bytes()).digest()
        except Exception as exc:
            # Avoid exposing links, passwords or DOM text in failed traces.
            import traceback

            print(type(exc).__name__, [(f.name, f.lineno) for f in traceback.extract_tb(exc.__traceback__)])
            raise SystemExit(1) from None
