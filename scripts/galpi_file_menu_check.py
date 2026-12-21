"""Opt-in Chrome checks for the embedded editor, inside a disposable Xvfb display."""

import os
import ctypes
import time

from playwright.sync_api import expect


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
