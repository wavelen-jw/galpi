"""Local --unified --invite-link --presence [--ten] scenario. Never log payloads."""

import json
from math import ceil
from statistics import median
import sys
import time

from playwright.sync_api import expect

from galpi_panel_browser import btn, enter, title

METER = """
// In the QA pages only. Record counts and timestamps, never identities or text.
window.WebSocket = class extends WebSocket {
  constructor(...args) {
    super(...args);
    this.addEventListener('close', () => { if (window.meter) meter.closed++; });
    this.addEventListener('open', () => { if (window.meter) meter.opened++; });
    this.addEventListener('message', e => {
      if (!window.meter || typeof e.data !== 'string') return;
      const {type:kind,entry} = JSON.parse(e.data);
      if (kind === 'commit') {
        meter.messages++;
        meter.commits.push(...Array.from(entry.action.text,()=>Date.now()));
      }
      if (kind === 'cursor') meter.seen++;
    });
  }
  send(data) {
    if (window.meter && typeof data === 'string') {
      const {type:kind,action} = JSON.parse(data);
      if (kind === 'submit') {
        meter.writes++;
        meter.sent.push(...Array.from(action.text,()=>Date.now()));
      }
      if (kind === 'cursor') meter.cursors++;
    }
    if (window.meter?.delay) {
      setTimeout(()=>{if(this.readyState===1) super.send(data)},meter.delay);
      return;
    }
    return super.send(data);
  }
};
"""

START = """(_,[n,sample,delay])=>{
  window.meter={frames:0,missing:0,typing:0,seen:0,cursors:0,opened:0,closed:0,keys:[],sent:[],commits:[],
                rendered:[],writes:0,messages:0,delay};
  const peers=document.querySelector('#co-peers');
  const poll=()=>{
    if (!window.meter) return;
    meter.frames++;
    if(sample && meter.commits.length>meter.rendered.length){
      const page=document.querySelector('#pages .page:not([data-render-pending]) svg');
      if(page){
        const text=[...page.querySelectorAll("text")].map(t=>t.textContent.trim()).join("");
        let length=meter.commits.length;
        while(length>meter.rendered.length && !text.includes(sample.slice(0,length))) length--;
        while(meter.rendered.length<length) meter.rendered.push(Date.now());
      }
    }
    const tags=[...peers.querySelectorAll("span")];
    if(tags.filter(s=>s.offsetHeight).length<n) meter.missing++;
    if(tags.some(s=>s.dataset.peer?.includes("입력 중")||s.dataset.peer?.includes("입력중"))) meter.typing++;
    requestAnimationFrame(poll);
  };
  poll();
  addEventListener('keydown',()=>window.meter?.keys.push(Date.now()),true);
}"""

NAMES = """el=>[...el.querySelectorAll('#co-peers span')].every(tag=>{
    const name=getComputedStyle(tag,'::after');
    return tag.dataset.peer && name.visibility==='visible' && Number(name.opacity)>0 &&
      name.display!=='none' && name.content!=='none';
})"""


def dist(values):
    return dict(
        n=len(values),
        median=median(values),
        p95=sorted(values)[ceil(0.95 * len(values)) - 1],
    )


def measure(out, user, a, b, f, g, *, ten):
    others = []
    if ten:
        btn(a, "문서 닫기").click()
        a.get_by_role("button", name="구성원", exact=False).click()
        for i in "cdefghij":
            page = user(i)
            a.get_by_label("이름 또는 이메일").fill(i + "@example.org")
            btn(a, "파일에 초대").click()
            expect(
                a.locator(".team-member").filter(has_text=i + "@example.org")
            ).to_be_visible()
            # Time admission separately from keystroke-to-render latency.
            invitation_start = time.monotonic()
            page.reload()
            btn(page, "공유 초대 1건 보기").click(timeout=45000)
            print("invite ready ms", len(others) + 3, round(1000 * (time.monotonic() - invitation_start)))
            btn(page, "수락").click()
            frame = enter(page)
            title(page, frame)
            others.append((page, frame))
            print("joined", len(others) + 2)
        f = enter(a)
    title(b, g)
    title(a, f)
    a.wait_for_timeout(4200)
    bodies = [frame.locator("body") for frame in (f, g, *(fr for _, fr in others))]
    slow, fast = "QZXYZXYZXYZ", "XYZXYZXYZ"
    for i, body in enumerate(bodies):
        expect(body.locator("#co-peers span:visible")).to_have_count(len(bodies) - 1)
        assert body.evaluate(NAMES)
        body.evaluate(
            START,
            [
                len(bodies) - 1,
                slow + fast if i == 1 else None,
                160 if not i and "--wire-delay" in sys.argv else 0,
            ],
        )
    a.bring_to_front()
    a.keyboard.type(slow, delay=360)
    a.wait_for_timeout(1200)
    a.keyboard.type(fast, delay=45)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        received = [body.evaluate("()=>meter.commits.length") for body in bodies]
        print("commits", received)
        if min(received) >= len(slow + fast):
            break
        a.wait_for_timeout(1000)
    a.wait_for_timeout(2400)
    data = [
        body.evaluate("()=>{const m=meter;window.meter=null;return m}")
        for body in bodies
    ]
    (out / "samples.json").write_text(json.dumps(data))
    # A reconnect can replace a stream of commits with a snapshot. Keep a
    # separate content check even when the timing sample is incomplete.
    copies = [
        body.evaluate(
            "(_,s)=>JSON.stringify(window.studioNext.inspect().semantic).includes(s)",
            slow + fast,
        )
        for body in bodies
    ]
    (out / "copies.json").write_text(json.dumps(copies))
    print("matching documents", sum(copies), "of", len(bodies))
    assert all(copies)
    keys = data[0]["keys"]
    assert len(keys) == len(data[0]["sent"]) == len(slow + fast)
    assert all(len(r["commits"]) == len(keys) for r in data)
    lags = [
        [t - key for key, t in zip(keys, r["commits"], strict=True)] for r in data[1:]
    ]
    result = dict(
        participants=len(data),
        keys=len(keys),
        cursorSent=sum(r["cursors"] for r in data),
        passiveSent=sum(r["cursors"] for r in data[1:]),
        cursorReceived=sum(r["seen"] for r in data),
        charsReceived=sum(len(r["commits"]) for r in data),
        commits=sum(r["messages"] for r in data),
        writes=data[0]["writes"],
        wireDelayMs=data[0]["delay"],
        keyToPageMs=dist([t - key for key, t in zip(keys, data[1]["rendered"])])
        if data[1]["rendered"]
        else None,
        frames=sum(r["frames"] for r in data),
        missing=sum(r["missing"] for r in data),
        typing=sum(r["typing"] for r in data),
        keyToSendMs=dist(
            [t - key for key, t in zip(keys, data[0]["sent"], strict=True)]
        ),
        keyToRemoteMs=dist(sum(lags, [])),
        slowMs=dist(sum((r[: len(slow)] for r in lags), [])),
        fastMs=dist(sum((r[len(slow) :] for r in lags), [])),
    )
    print("METRICS", result)
    (out / "metrics.json").write_text(json.dumps(result, indent=2))
    assert len(data[1]["rendered"]) == len(keys)
    for body in bodies:
        assert body.evaluate(NAMES)
    if not ten:
        # A period of no edits must not stop cursor-only navigation.
        marker = g.locator("#co-peers span")
        before = marker.get_attribute("style")
        a.keyboard.press("Control+Home")
        a.keyboard.press("Home")
        a.keyboard.press("ArrowRight")
        expect(marker).not_to_have_attribute("style", before)
        print("PASS idle labels and cursor-only navigation")
        # Real keyboard, one personal Undo then Redo, with a remote observer.
        a.keyboard.press("Control+z")

        def on_page(present, value=slow + fast):
            return bodies[1].evaluate(
                """async (_, [value,present])=>{
              const end=Date.now()+8000;
              while(Date.now()<end){
                const nodes=[...document.querySelectorAll("#pages .page:not([data-render-pending]) svg text")];
                if(nodes.length && nodes.map(t=>t.textContent.trim()).join("").includes(value)===present)return true;
                await new Promise(r=>setTimeout(r,70));
              }
              return false;
            }""",
                [value, present],
            )

        assert on_page(False)
        a.keyboard.press("Control+y")
        assert on_page(True)
        print("PASS undo and redo")
        if "--wire-delay" in sys.argv:
            title(a, f)
            bodies[0].evaluate("""()=>{
              const send=WebSocket.prototype.send, held=[];
              WebSocket.prototype.send=function(data){held.push([this,data]);};
              window.release=()=>{
                WebSocket.prototype.send=send;
                held.forEach(([socket,data])=>send.call(socket,data));
              };
            }""")
            a.keyboard.type("ABCD")
            a.keyboard.press("Backspace")
            a.keyboard.type("EFG")
            expect(btn(a, "버전 저장")).to_be_disabled()
            bodies[0].evaluate("()=>window.release()")
            assert on_page(True, "ABCEFG" + slow + fast)
            print("PASS queue, deletion, continuation and save guard")
    btn(a, "버전 저장").click()
    expect(a.locator(".shared-pane .editor-status")).to_contain_text(
        "v2 저장됨", timeout=25000
    )
    for page, _ in others:
        page.close()
    btn(b, "문서 닫기").click()
    expect(f.locator("#co-peers span")).to_have_count(0)
    assert result["missing"] == result["typing"] == 0
    print("PASS all copies, v2 and departure")
