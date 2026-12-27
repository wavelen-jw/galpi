"""Exercise the shipped examples in fresh sandboxed frames with the real work client."""
from base64 import b64decode

import pytest

from galpi import plugin_package
from galpi.plugin_examples import example
from tests.galpi.test_plugin_examples import sandbox


def add(frame, **fields):
    for key, value in fields.items():
        frame.locator(f'#{key}').fill(value)
    frame.locator('#add').click()


def prepare(kind, frame):
    if kind == "html":
        add(frame, item="명패")
        frame.get_by_label("명패", exact=True).check()
    elif kind == "zip":
        for topic, owner in [("점검", "시설팀"), ("일정", "운영팀")]:
            frame.locator('[name=topic]').fill(topic)
            frame.locator('[name=owner]').fill(owner)
            frame.get_by_role("button", name="추가").click()
        frame.get_by_role("button", name="위로").last.click()
    elif kind == "travel":
        add(frame, day="2027-03-09", destination="부산항", purpose="점검", fare="37000", stay="55000")
        add(frame, day="2027-03-02", destination="세종청사", purpose="보고", fare="9000")
    elif kind == "budget":
        frame.locator("#allocation").fill("1000000")
        frame.locator("#apply").click()
        add(frame, item="자료집", amount="250000")
    elif kind == "project":
        add(frame, task="의견 수렴", team="기획팀", due="2027-02-10")
        frame.get_by_role("button", name="의견 수렴 시작").click()
    elif kind == "requests":
        add(frame, issue="표시 보수")
        add(frame, issue="도로 점검")
        frame.get_by_label("도로 점검 처리 단계").select_option(label="검토 중")
        frame.get_by_role("button", name="검토 중", exact=True).click()


def check_and_continue(kind, frame):
    if kind == "html":
        assert frame.locator("#count").inner_text() == "1 / 4개 완료"
        frame.get_by_label("명패", exact=True).uncheck()
        assert frame.locator("#count").inner_text() == "0 / 4개 완료"
    elif kind == "zip":
        assert frame.locator("textarea").input_value() == "1. 일정 (운영팀)\n2. 점검 (시설팀)"
        assert frame.locator('[name=owner]').input_value() == ""
        frame.get_by_role("button", name="삭제").first.click()
        assert frame.locator("textarea").input_value() == "1. 점검 (시설팀)"
    elif kind == "travel":
        assert frame.locator("#total").inner_text() == "101,000원"
        assert "세종청사" in frame.locator("#itinerary li").first.inner_text()
        frame.get_by_role("button", name="세종청사 일정 삭제").click()
        assert frame.locator("#total").inner_text() == "92,000원"
    elif kind == "budget":
        assert frame.locator("#balance").inner_text() == "750,000원"
        assert frame.locator("#ratio").inner_text() == "집행률 25.0%"
        add(frame, amount="800000")
        assert frame.locator("#label").inner_text() == "초과액"
        assert frame.locator("#balance").inner_text() == "50,000원"
    elif kind == "project":
        assert "의견 수렴" in frame.locator("#board section").nth(1).inner_text()
        frame.get_by_role("button", name="의견 수렴 완료 처리").click()
        assert frame.locator("#progress").inner_text() == "1 / 1건 완료"
    elif kind == "requests":
        assert frame.locator("#summary").inner_text() == "검토 중 · 1건 표시"
        assert frame.locator("#filters b").all_text_contents() == ["2", "1", "1", "0"]
        frame.get_by_label("도로 점검 처리 단계").select_option(label="처리 완료")
        assert frame.locator("#filters b").all_text_contents() == ["2", "1", "0", "1"]


@pytest.mark.parametrize("kind,partial", [
    ("html", "#item"), ("zip", "[name=topic]"), ("travel", "#destination"),
    ("budget", "#item"), ("project", "#task"), ("requests", "#issue"),
])
def test_work_survives_frame_replacement(sandbox, kind, partial):
    page, open_files = sandbox
    files = plugin_package.files(None, "zip" if kind == "zip" else "html", b64decode(example(kind)["base64"]))
    # The sandbox fixture already collects input deltas in draft. A work snapshot
    # replaces these so committed rows cannot reappear in cleared input fields.
    page.evaluate("""() => {
      window.readyCount = window.saves = 0;
      addEventListener("message", ({data}) => {
        if (data.type === "galpi.work.ready") readyCount++;
        if (data.type === "galpi.state.v1") {
          window.snapshot = data.state;
          window.draft = data.fields;
          saves++;
        }
        if (data.type === "galpi.restored.v1") window.ack = data;
      });
    }""")
    frame = open_files(files)
    page.wait_for_function("readyCount === 1")
    prepare(kind, frame)
    frame.locator(partial).fill("입력 중")
    page.wait_for_function("Object.values(draft).includes('입력 중')")
    assert page.evaluate("Object.values(draft)") == ["입력 중"]
    before = page.evaluate("saves")
    assert before > 0

    page.locator("iframe").evaluate("f => f.replaceWith(f.cloneNode(false))")
    page.wait_for_function("readyCount === 2")
    assert frame.locator(partial).input_value() == ""
    page.evaluate("""document.querySelector('iframe').contentWindow.postMessage({
        type:'galpi.restore.v1', request:'resume', fields:draft,
        state:JSON.parse(JSON.stringify(snapshot))
    }, '*')""")
    page.wait_for_function("window.ack?.request === 'resume'")
    assert page.evaluate("ack.restored && ack.count === 1")
    assert page.evaluate("saves") == before
    assert frame.locator(partial).input_value() == "입력 중"
    check_and_continue(kind, frame)
    page.wait_for_function("prior => saves > prior", arg=before)


def test_native_reset_drops_submitted_fields_and_keeps_only_selected_output(sandbox):
    page, open_files = sandbox
    page.evaluate("""addEventListener('message', ({data}) => {
      if (data.type === 'galpi.work.sync') window.reconciled = data.fields;
      if (data.type === 'galpi.work.text') window.selected = data;
    })""")
    frame = open_files({"index.html": b"""
      <input id="outside">
      <form><input id="inside"><button type="reset">Reset</button></form>
      <textarea readonly>finished work</textarea>"""})
    frame.locator("#outside").fill("keep")
    frame.locator("#inside").fill("discard")
    frame.get_by_role("button", name="Reset").click()
    page.wait_for_function("window.reconciled !== undefined")
    assert page.evaluate("Object.values(reconciled)") == ["keep"]
    frame.locator("textarea").click()
    frame.locator("textarea").press("Control+a")
    page.evaluate("""document.querySelector('iframe').contentWindow.postMessage(
        {type:'galpi.work.selection', request:'read'}, '*')""")
    page.wait_for_function("window.selected?.request === 'read'")
    assert page.evaluate("selected.text") == "finished work"


def test_failed_state_restore_leaves_inputs_untouched(sandbox):
    page, open_files = sandbox
    page.evaluate("""addEventListener('message', ({data}) => {
      if (data.type === 'galpi.restored.v1') window.ack = data;
    })""")
    frame = open_files({"index.html": b"""
      <input id="current" value="unchanged">
      <script>galpiWork.onRestore(state => state.v === 1)</script>"""})
    assert frame.locator("#current").input_value() == "unchanged"
    page.evaluate("""document.querySelector('iframe').contentWindow.postMessage(
      {type:'galpi.restore.v1', request:'incompatible', state:{v:2},
       fields:{'text:id:current':'should not apply'}}, '*')""")
    page.wait_for_function("window.ack?.request === 'incompatible'")
    assert not page.evaluate("ack.restored")
    assert page.evaluate("ack.count") == 0
    assert frame.locator("#current").input_value() == "unchanged"
