"""Exercise downloadable files with the real frame client and synthetic input."""
from base64 import b64decode

import pytest

from galpi import plugin_package
from galpi.plugin_examples import example
from tests.galpi.test_plugin_examples import sandbox

# Unsorted observations, offsetting available balances and late closures
# must not hide a per-line exception.
CASES = [
    ("fund", "시설\t보수\t1000000\t800000\t300000\n운영\t소모품\t500000\t100000\t0", "가용액 -100,000원"),
    ("deadline", "A01\t시설과\t2025-02-25\t2025-02-28\t완료\t2025-03-02\nA02\t운영과\t2025-02-28\t2025-03-01\t검토\t", "지연 완료"),
    ("progress", "정비\t시설\t곳\t10\t12\t1\t2025-04-01\n개선\t도로\tkm\t20\t10\t3\t2025-04-01", "부족분 10km"),
    ("minutes", "2025-02-10\t운영\t보완\t자료 제출\t운영과\t2025-03-01\t보류\t회신 대기\n2025-02-10\t운영\t보완\t결과 통지\t운영과\t2025-03-15\t진행\t", "운영과 미결 2건"),
    ("clauses", "제1조\t초안1\t기한 10일\t기한 20일\t서식 변경\t협의 중\n제2조\t초안1\t\t시행일\t\t미검토", "신설"),
    ("series", "이용\t가람\t건\t2025\t125\t연보\n이용\t가람\t건\t2024\t100\t연보", "2024 대비 25건 (25%)"),
]


@pytest.mark.parametrize("kind,data,result", CASES)
def test_office_work(sandbox, kind, data, result):
    page, open_files = sandbox
    files = plugin_package.files(None, "html", b64decode(example("office-"+kind)["base64"]))
    page.evaluate("""() => workBus.addEventListener('message',e=>{
      if(e.data.type==='galpi.state.v1')window.saved=e.data;
    })""")
    f = open_files(files)
    f.locator("#importer summary").click()
    f.locator("#bulk").fill(data)
    f.locator("#import").click()
    page.wait_for_function("window.saved?.state.rows.length===2")
    assert result in f.locator("main").inner_text()
    assert page.evaluate("saved.fields") == {}
    if kind == "progress":
        assert "62.5%" in f.locator("#summary").inner_text()
    if kind == "clauses":
        assert f.locator("mark").first.inner_text() == "1"
    f.locator("#importer summary").click()
    f.locator("#bulk").fill(data)
    f.locator("#import").click()
    assert "같은 항목" in f.locator("#notice").inner_text()
    assert f.locator("article").count() == 2
    f.locator("#export").click()
    assert result in f.locator("#report").input_value()

    # Replace the entire app, including the draft under edit. Do not replay
    # import, keep clipboard contents, or apply a snapshot to another app.
    field = "#col1" if kind == "minutes" else "#col0"
    f.locator(field).fill("미완성")
    page.wait_for_function("saved.state.draft.includes('미완성')")
    page.evaluate("""() => {
      window.ack = null;
      workBus.addEventListener("message", e => {
        if(e.data.type === "galpi.restored.v1") window.ack=e.data;
      });
      const frame = document.querySelector("iframe");
      window.previousPort=workPort;
      frame.replaceWith(frame.cloneNode(false));
    }""")
    page.wait_for_function("workPort !== previousPort")
    assert f.locator(field).input_value() == ""
    for expected in (False, True):
        page.evaluate("""ok => {
          window.ack=null;
          const state = {...saved.state};
          if(!ok) state.app="another-app";
          workPort.postMessage({
            type:"galpi.restore.v1", fields:{}, state
          });
        }""", expected)
        page.wait_for_function("window.ack !== null")
        assert page.evaluate("ack.restored") is expected
        assert f.locator(field).input_value() == ("미완성" if expected else "")
    assert f.locator("#bulk").input_value() == ""
    assert result in f.locator("main").inner_text()
    f.locator("#reset").click()
    f.locator("article button").first.click()
    f.locator("#apply").click()
    f.locator("article button").nth(1).click()
    f.get_by_text("삭제 확정", exact=True).click()
    assert f.locator("article").count() == 1


def test_series_groups_units_zero_baseline_and_untrusted_text(sandbox):
    page, open_files = sandbox
    f = open_files(plugin_package.files(None, "html", b64decode(example("office-series")["base64"])))
    f.locator("#importer summary").click()
    f.locator("#bulk").fill(
        "이용\t북부\t건\t2025\t20\t<b>연보</b>\n이용\t북부\t건\t2024\t0\t연보\n"
        "이용\t북부\t명\t2024\t5\t연보\n이용\t북부\t건\t2024-12\t10\t월보"
    )
    f.locator("#import").click()
    assert "20건 (산출 제외)" in f.locator("main").inner_text()
    assert "<b>연보</b>" in f.locator("main").inner_text()
    assert f.locator("main p b").count() == 0
    assert "3" == f.locator("#summary strong").first.inner_text()
    f.locator("#query").fill("월보")
    f.locator("#export").click()
    assert "연보" not in f.locator("#report").input_value()


def test_private_and_oversize_input_keep_previous_snapshot(sandbox):
    page, open_files = sandbox
    page.evaluate("""() => workBus.addEventListener('message',e=>{
      if(e.data.type==='galpi.state.v1')window.saved=e.data;
    })""")
    f = open_files(plugin_package.files(None, "html", b64decode(example("office-fund")["base64"])))
    f.locator("#importer summary").click()
    f.locator("#bulk").fill("\n".join(f"사업{i}\t비목\t2000\t1000\t0" for i in range(2000)), timeout=30000)
    f.locator("#import").click()
    page.wait_for_function("window.saved?.state.rows.length===2000")
    f.locator("#importer summary").click()
    f.locator("#bulk").fill("추가\t비목\t2000\t1000\t0")
    f.locator("#import").click()
    assert "한도 초과" in f.locator("#notice").inner_text()
    f.locator("#col0").fill("synthetic@example.invalid")
    assert "개인정보" in f.locator("#notice").inner_text()
    assert page.evaluate("saved.state.draft[0]") == ""
    assert f.locator("article").count() == 50
    f.get_by_text("다음 50건 더 보기").click()
    assert f.locator("article").count() == 100
    f.locator("#query").fill("사업1999")
    assert f.locator("article").count() == 1


def test_exact_integer_totals_and_evidence_after_filter(sandbox):
    _,open_files=sandbox
    f=open_files(plugin_package.files(None,"html",b64decode(example("office-fund")["base64"])))
    f.locator("#importer summary").click()
    f.locator("#bulk").fill("\n".join(f"부서{i}\t인쇄\t9,999,999,999,999원\t1\t0" for i in range(1001)),timeout=30000)
    f.locator("#import").click()
    assert f"{9999999999999*1001:,}원" in f.locator("#summary").inner_text()
    f.locator("#query").fill("부서1000")
    f.locator("#export").click()
    report=f.locator("#report").input_value()
    assert "목록 1001 |" in report and "총 배정" not in report
