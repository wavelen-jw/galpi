"""Chrome checks for the embedded editor. Native printing needs a disposable Xvfb display."""

import os
import ctypes
import time

from playwright.sync_api import expect


def check_frame_policy(frame):
    blocked = frame.locator("body").evaluate("""() => {
      const features = ["clipboard-read", "clipboard-write", "fullscreen", "local-fonts"];
      return features.filter(k => document.featurePolicy.features().includes(k)
        && !document.featurePolicy.allowsFeature(k));
    }""")
    assert not blocked, blocked


def check_save_focus(page, frame, saved=False):
    """Exercise real shortcuts and make sure focus crosses the origin twice."""
    from galpi_panel_browser import btn, title

    title(page, frame)
    if not saved:
        page.keyboard.press("Control+g")
        page.keyboard.press("z")
        page.wait_for_function("() => document.fullscreenElement?.tagName === 'IFRAME'")
    page.keyboard.press("Control+Shift+s" if saved else "Control+s")
    modal = page.get_by_role("dialog", name="사본으로 저장" if saved else "문서 저장", exact=True)
    expect(modal.get_by_label("파일명")).to_be_focused()
    assert not page.evaluate("() => !!document.fullscreenElement")
    btn(modal, "취소").click()
    expect(frame.locator("#input")).to_be_focused()


def check_guest_commands(page, frame):
    from galpi_panel_browser import title

    title(page, frame)
    page.keyboard.press("Control+o")
    expect(page.get_by_role("status")).to_contain_text("초대받은 문서만")
    page.keyboard.press("Control+s")
    expect(page.get_by_role("status")).to_contain_text("참여 회원에게")
    expect(page.get_by_role("dialog")).to_have_count(0)

    # Hold only this guest's writes. Onedit can use either a socket or POST,
    # and HTTPS reads must remain live while the acknowledgement is delayed.
    body = frame.locator("body")
    body.evaluate("""()=>{
      const send=WebSocket.prototype.send, fetch=window.fetch, held=[];
      WebSocket.prototype.send=function(data){held.push(()=>send.call(this,data))};
      window.fetch=(url,options)=>{
        const action=new Headers(options?.headers).get("X-Galpi-Live");
        if (!["text","binary","batch"].includes(action)) return fetch(url,options);
        return new Promise(resolve=>held.push(()=>resolve(fetch(url,options))));
      };
      window.resumeTestSocket=()=>{
        WebSocket.prototype.send=send;
        window.fetch=fetch;
        delete window.resumeTestSocket;
        held.forEach(release=>release());
        return held.length;
      };
    }""")
    try:
        page.keyboard.type("GuestDraft", delay=35)
        backup = frame.locator("#co-unsent")
        expect(backup).to_be_visible(timeout=8000)
        with page.expect_download() as event:
            backup.click()
        assert event.value.suggested_filename.endswith(".txt")
        assert "GuestDraft" in event.value.path().read_text(encoding="utf-8-sig")
    finally:
        held = body.evaluate("()=>window.resumeTestSocket()")
    assert held, "No guest write was held for the recovery test"


def print_preview(browser, page, frame, mode, out):
    from galpi_panel_browser import title, text

    if not os.getenv("XVFB_RUN") or not os.environ.get("DISPLAY", "").startswith(":"):
        raise RuntimeError("Use a dedicated Xvfb display for the print test")
    from PIL import ImageGrab

    session = browser.new_browser_cdp_session()
    page.bring_to_front()
    before = text(frame)
    try:
        for action in ("button", "menu", "keyboard"):
            frame.locator("body").evaluate("""body=>{
              window.printCheck=null;
              const observer=new MutationObserver(()=>{
                const f=body.querySelector('iframe[data-print-document]');
                if(!f)return;
                observer.disconnect();
                f.addEventListener("load",()=>f.contentWindow.addEventListener("beforeprint",()=>{
                  const doc=f.contentDocument;
                  window.printCheck={
                    pages:doc.querySelectorAll(".print-page svg").length,
                    controls:doc.querySelectorAll("button,input,textarea,#toolbar").length
                  };
                }));
              });
              observer.observe(body,{childList:true,subtree:true});
            }""")
            if action == "button":
                frame.locator("#print-button").click()
            elif action == "menu":
                frame.get_by_text("파일", exact=True).first.click()
                frame.locator('[data-file-entry="p"]:visible').click()
            else:
                title(page, frame)
                page.keyboard.press("Control+p")
            deadline = time.monotonic() + 10
            while not any(
                t["url"].startswith("chrome://print")
                for t in session.send("Target.getTargets")["targetInfos"]
            ):
                if time.monotonic() > deadline:
                    page.screenshot(path=out / (mode + "-no-print.png"))
                    raise AssertionError(mode + " " + action + " preview missing")
                time.sleep(0.15)
            time.sleep(1.5)
            ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).save(
                out / f"{mode}-{action}-print.png"
            )
            # Native Chrome preview is outside the page. Escape cancels, never print.
            x = ctypes.CDLL("libX11.so.6")
            x.XOpenDisplay.restype = ctypes.c_void_p
            display = ctypes.c_void_p(x.XOpenDisplay(None))
            assert display
            try:
                xt = ctypes.CDLL("libXtst.so.6")
                for down in (1, 0):
                    xt.XTestFakeKeyEvent(
                        display, x.XKeysymToKeycode(display, 0xFF1B), down, 0
                    )
                x.XSync(display, 0)
            finally:
                x.XCloseDisplay(display)
            expect(frame.locator("iframe[data-print-document]")).to_have_count(
                0, timeout=8000
            )
            audit = frame.locator("body").evaluate("()=>window.printCheck")
            assert audit and audit["pages"] > 0 and not audit["controls"], audit
            assert text(frame) == before
            print(mode, action, "preview cancelled, document preserved", audit)
    finally:
        session.detach()


def fit_width(page, frame, mode, out):
    """Exercise the host's actual divider, without changing the editor DOM."""
    divider = page.locator(".document-divider")

    def measure(label):
        page.wait_for_timeout(350)
        row = frame.locator("#viewport").evaluate("""v => {
            const d=document.querySelector('#view-status').dataset;
            const paper=document.querySelector('#pages .page').getBoundingClientRect();
            const left=paper.left-v.getBoundingClientRect().left;
            return {width:v.clientWidth,mode:d.viewMode,zoom:Number(d.viewZoom),
                left,right:left+paper.width,overflow:v.scrollWidth-v.clientWidth};
        }""")
        print(mode, label, row)
        page.screenshot(path=out / f"{mode}-{label}.png")
        assert row["mode"] == "width" and row["overflow"] == 0
        assert row["left"] >= -1 and row["right"] <= row["width"] + 1
        return row["zoom"]

    def drag(x):
        box = divider.bounding_box()
        assert box
        y = box["y"] + box["height"] / 2
        page.mouse.move(box["x"] + box["width"] / 2, y)
        page.mouse.down()
        page.mouse.move(x, y, steps=18)
        page.mouse.up()

    initial = measure("initial")
    if page.viewport_size["width"] == 390:
        page.set_viewport_size({"width": 1340, "height": 860})
        assert measure("expanded") > initial
    expect(divider).to_be_visible()
    drag(490)
    wide = measure("wide")
    drag(1090)
    narrow = measure("narrow")
    assert narrow < wide
    divider.dblclick()
    normal = measure("reset")
    page.set_viewport_size({"width": 390, "height": 844})
    mobile = measure("mobile")
    assert mobile < normal
    page.set_viewport_size({"width": 1340, "height": 860})
    assert measure("restored") == normal

    frame.locator("#status-zoom-in").click(timeout=5000)
    status = frame.locator("#view-status")
    expect(status).to_have_attribute("data-view-mode", "custom")
    custom = status.get_attribute("data-view-zoom")
    assert custom and float(custom) > normal
    for width, height in [(390, 844), (1340, 860)]:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(350)
        expect(status).to_have_attribute("data-view-mode", "custom")
        expect(status).to_have_attribute("data-view-zoom", custom)
    print(mode, "manual zoom preserved", custom)
    frame.locator("#status-fit-width").click(timeout=5000)
    assert measure("refit") == normal
