"""Small deterministic Chrome flows used with the isolated Galpi smoke site."""

import asyncio
import json
import threading
from pathlib import Path

from playwright.sync_api import expect


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def open_writing_skills(page):
    options = page.locator(".scope-trigger").filter(has_text="작성·검색 옵션")
    if options.is_visible():
        options.click()
    button(page, "작성 스킬").click()


def check_stream_cancellation(page, first, second, output):
    """Needs a real streaming HTTP server. The in-process client buffers SSE."""
    draft = "## 내일 오전 청사 냉난방기 점검\n\n청사는 내일 오전 9시부터 낮 12시까지 냉난방기 사용을 중단한다."
    ended = threading.Event()

    async def delayed(inputs, tools, final, cap):
        first.inputs.append(json.loads(json.dumps(inputs)))
        try:
            yield "delta", draft
            await asyncio.sleep(45)
            raise AssertionError("provider was not cancelled")
        finally:
            ended.set()

    first.stream = delayed
    model = page.get_by_role("combobox", name="대화 모델")
    model.select_option("luna")
    open_writing_skills(page)
    button(page.locator(".writing-panel"), "보도자료").click()
    button(page, "이번 요청에 사용").click()
    msg = page.get_by_label("메시지", exact=True)
    msg.fill("청사 냉난방기 점검으로 내일 오전 9시~12시 사용이 중단된다는 안내 보도자료를 짧게 작성해줘")
    button(page, "전송").click()
    expect(page.locator("article").first).to_contain_text("냉난방기 사용을 중단한다")
    assert len(first.inputs) == 1 and "발언 주체와 서술어를 맞추고" in str(first.inputs[0])
    msg.fill("한 줄 요약해줘")
    # Let the read of the accepted turn race ahead of the stop acknowledgement.
    # Both responses still come from the isolated server.
    page.evaluate("""() => {
        const original = window.fetch;
        window.stopRequests = 0;
        const stop = document.querySelector('button.send.stop');
        stop.addEventListener('click', () => {
          const start = performance.now();
          const observer = new MutationObserver(() => {
            if (!document.querySelector('button.send.primary:enabled')) return;
            window.stopToSend = performance.now() - start;
            observer.disconnect();
          });
          observer.observe(document.body, {childList:true,attributes:true,subtree:true});
        }, {once:true,capture:true});
        window.fetch = async (...args) => {
          if (String(args[0]).endsWith('/stop')) {
            window.stopRequests++;
            await new Promise(resolve=>setTimeout(resolve, 120));
          }
          return original(...args);
        };
    }""")
    button(page, "중지").click()
    expect(button(page, "전송")).to_be_enabled(timeout=4000)
    elapsed = page.evaluate("window.stopToSend")
    assert ended.wait(2)
    assert page.evaluate("window.stopRequests") == 1
    expect(msg).to_have_value("한 줄 요약해줘")
    expect(page.locator("article").first).to_contain_text("냉난방기 사용을 중단한다")
    expect(page.locator("article").first).to_contain_text("작성 중지")
    expect(page.locator(".error-banner")).to_have_count(0)
    page.screenshot(path=output / "cancelled.png")
    model.select_option("solar")
    followup = "청사 냉난방기 점검으로 내일 오전 9시부터 12시까지 사용이 일시 중단됩니다."
    second.replies = [followup]
    button(page, "전송").click()
    expect(page.locator("article").last).to_contain_text(followup)
    assert len(second.inputs) == len(first.inputs) == 1
    assert "냉난방기 사용을 중단한다" in str(second.inputs[-1])
    expect(button(page, "중지")).to_have_count(0)
    page.reload()
    expect(page.locator("article").first).to_contain_text("냉난방기 사용을 중단한다")
    expect(page.locator("article").last).to_contain_text(followup)
    page.screenshot(path=output / "follow-up.png")
    print(f"PASS stop to send {elapsed:.0f} ms (DOM), partial body, model change and reload", flush=True)

    # A rejected stop must remain actionable. Only a new user click may retry.
    ended.clear()
    model.select_option("luna")
    open_writing_skills(page)
    button(page.locator(".writing-panel"), "보도자료").click()
    button(page, "이번 요청에 사용").click()
    msg.fill("같은 시간과 내용으로 보도자료를 다시 작성해줘")
    button(page, "전송").click()
    expect(page.locator("article").last).to_contain_text("냉난방기 사용을 중단한다")
    page.route("**/runs/*/stop", lambda route: route.fulfill(status=503, json={}), times=1)
    button(page, "중지").click()
    expect(page.locator(".error-banner")).to_contain_text("중지 여부를 확인하지 못했습니다")
    expect(button(page, "중지")).to_be_enabled()
    assert not ended.is_set()
    button(page, "중지").click()
    expect(page.locator("article").last).to_contain_text("작성 중지")
    expect(page.locator(".error-banner")).to_have_count(0)
    assert ended.wait(2) and len(first.inputs) == 2
    print("PASS stop failure shown, explicit retry without resending the question", flush=True)


def check_turn_navigation(page, model, faults, sends):
    # TestClient buffers SSE. Hold the real final frame at the browser boundary,
    # after the first chunk is visible. This simulates network lag, not slow inference.
    page.evaluate(r"""() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const resp = await original(...args);
        if (!String(args[0]).endsWith('/send')) return resp;
        window.fetch = original;
        const frames = (await resp.text()).trimEnd().split(/\r?\n\r?\n/);
        const last = frames.pop();
        if (JSON.parse(last.slice(5)).type !== 'done') throw Error('missing finish');
        const encode = s => new TextEncoder().encode(s + '\n\n');
        const body = new ReadableStream({start(controller) {
          controller.enqueue(encode(frames.join('\n\n')));
          window.releaseReply = () => {controller.enqueue(encode(last)); controller.close()};
        }});
        return new Response(body, {status:resp.status,headers:resp.headers});
      };
    }""")
    page.get_by_role("combobox", name="대화 모델").select_option("luna")
    msg = page.get_by_label("메시지", exact=True)
    model.replies = ["먼저 도착한 결과", "연결 복구 결과"]
    msg.fill("첫 대화의 요청")
    button(page, "전송").click()
    expect(page.locator("article .markdown").last).to_contain_text("먼저 도착한 결과")
    expect(button(page, "중지")).to_be_enabled()
    msg.fill("첫 대화의 다음 초안")
    button(page, "새 대화 시작").click()
    expect(msg).to_have_value("")
    msg.fill("독립 초안")
    with page.expect_response(lambda r: "/work/sidebar" in r.url):
        page.evaluate("window.releaseReply()")
    expect(msg).to_have_value("독립 초안")
    expect(button(page, "중지")).to_have_count(0)
    expect(page.locator("article .markdown")).to_have_count(0)
    page.locator("#chat-sidebar .thread-item[data-anchor] .chat-row").first.click()
    expect(msg).to_have_value("첫 대화의 다음 초안")
    expect(page.locator("article .markdown")).to_have_text("먼저 도착한 결과")
    faults.add("drop")
    button(page, "전송").click()
    expect(page.locator(".error-banner")).to_contain_text("서버에 저장된 답변")
    expect(page.locator("article .markdown").last).to_have_text("연결 복구 결과")
    button(page, "새 대화 시작").click()
    expect(msg).to_have_value("독립 초안")
    assert len(sends) == len(model.inputs) == 2 and not faults
    print("PASS turn navigation, independent drafts and interrupted stream without replay")


def benchmark(page, model, sends, visits, dest, repeats=5, *, save=None, market=False):
    """Time browser events to the first frame meeting each readiness condition."""
    landing = page.evaluate("""() => performance.getEntriesByName('first-contentful-paint')[0]?.startTime""")
    page.add_init_script("""
      if (window === window.top) {
        window.markReady = (key, test, navigation=false) => {
          const begin = start => {
            function frame() {
              if (test()) window[key] = performance.now() - start;
              else requestAnimationFrame(frame);
            }
            requestAnimationFrame(frame);
          };
          if(navigation) begin(0);
          else addEventListener('click', () => begin(performance.now()), {once:true, capture:true});
        };
        window.markReady('readyMs', () => document.querySelector('textarea[aria-label="메시지"]:enabled'), true);
      }
    """)
    msg = page.get_by_label("메시지", exact=True)
    rows = page.locator("#chat-sidebar .thread-item[data-anchor] .chat-row")
    results = []

    def duration(key):
        return page.wait_for_function("key => window[key]", arg=key, timeout=30000).json_value()

    page.on("dialog", lambda dialog: dialog.accept())
    for i in range(repeats + 1):
        before = len(visits)
        if i:
            page.reload(wait_until="domcontentloaded")
        else:
            # First authenticated navigation, without an existing transcript.
            page.goto(page.url.split("#")[0], wait_until="domcontentloaded")
        timing = {"reload": duration("readyMs")}
        expect(page.locator(".onedit-pane.tucked")).to_have_attribute("data-editor-ready", "true", timeout=45000)
        button(page, "새 대화 시작").click()
        expect(msg).to_have_value("")
        page.get_by_role("combobox", name="대화 모델").select_option("luna")
        if market:
            page.evaluate("""window.markReady('catalogMs', () =>
              document.querySelector('dialog[open] .tm-grid[aria-busy=false] button[aria-label="보고서"]:enabled'))""")
            button(page, "업무도구").click()
            timing["catalog"] = duration("catalogMs")
            dialog = page.locator("dialog.tool-market")
            page.evaluate("""window.markReady('detailMs', () =>
              document.querySelector('dialog[open] .tm-options button[aria-pressed=true]:enabled'))""")
            button(dialog.locator(".tm-grid"), "보고서").click()
            timing["detail"] = duration("detailMs")
            expect(button(dialog, "자동 선택")).to_have_attribute("aria-pressed", "true")
            page.keyboard.press("Escape")
            if dialog.is_visible():
                page.keyboard.press("Escape")
            expect(dialog).to_have_count(0)
        model.replies = ["누리관에서 교육을 진행합니다."]
        msg.fill(f"연수 일정 {i} 확인")
        page.evaluate("""window.markReady('replyMs', () =>
          document.querySelector('article .markdown')?.textContent.includes('누리관'))""")
        button(page, "전송").click()
        timing["reply"] = duration("replyMs")
        expect(button(page, "중지")).to_have_count(0)
        msg.fill("첫 대화의 초안")
        button(page, "새 대화 시작").click()
        expect(msg).to_have_value("")
        page.evaluate("""window.markReady('returnMs', () =>
          document.querySelector('textarea[aria-label="메시지"]:enabled')?.value === '첫 대화의 초안'
          && document.querySelector('article .markdown')?.textContent.includes('누리관'))""")
        rows.filter(has_text=f"연수 일정 {i}").first.click()
        timing["return"] = duration("returnMs")
        msg.fill("")
        page.evaluate("""window.markReady('documentMs', () =>
          document.querySelector('.onedit-pane:not(.tucked) .editor-status')?.textContent.includes('저장 전'))""")
        button(page, "한글 문서로 열기").click()
        timing["document"] = duration("documentMs")
        expect(page.frame_locator("iframe:visible").locator("#pages svg").first).to_be_visible()
        if save:
            name = f"가상연수{i}"
            def start_save():
                page.evaluate("""window.markReady('saveMs', () =>
                  document.querySelector('.editor-status')?.textContent.includes('v1 저장됨')
                  && !document.querySelector('dialog[open]'))""")
            save(page, name, before_confirm=start_save)
            timing["save"] = duration("saveMs")
            button(page, "문서 닫기").click()
            expect(page.locator("iframe:visible")).to_have_count(0)
            button(page, "업무공간").click()
            entry = page.locator("#library .file-line").filter(has_text=name).first.locator(".file-open")
            page.evaluate("""window.markReady('reopenMs', () =>
              document.querySelector('.editor-status')?.textContent.includes('저장한 원본을 열었습니다'))""")
            entry.click()
            timing["reopen"] = duration("reopenMs")
            expect(page.locator(".doc-selection strong")).to_contain_text(f"{name}.hwpx · v1")
            glyphs = page.frame_locator("iframe:visible").locator("#pages svg text")
            expect(glyphs.first).to_be_visible()
            assert "누리관" in "".join(glyphs.all_text_contents())
        button(page, "문서 닫기").click()
        expect(page.locator("iframe:visible")).to_have_count(0)
        timing["requests"] = len(visits) - before
        print("Chrome sample", i, timing, flush=True)
        results.append(timing)
    assert len(sends) == len(model.inputs) == len(results)
    Path(dest).write_text(json.dumps({"chrome": page.context.browser.version,
        "landingFCP": landing, "first": results[0], "samples": results[1:], "sends": len(sends)}, indent=2))
    print("PASS Chrome timings")
