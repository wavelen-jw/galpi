"""Real browser, two synthetic accounts, isolated team and one-use trial grants."""
import os
from pathlib import Path

from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import btn, signup
from galpi import trial_entry


def verify(a, visit, code, out, site):
    b = visit()
    for page in (a, b):
        page.set_viewport_size(dict(width=1280, height=712))
        page.set_default_timeout(10000)

    signup(a, code, "owner7@example.org", "공유 담당")
    signup(b, code, "view7@example.org", "공유 열람")
    # Seed a legacy shared space. Use the UI for files, invitation and access.
    a.evaluate("""async () => {
      const workspace=(await (await fetch('/work/session')).json()).workspace;
      const r=await fetch('/work/solar/api/teams',{method:'POST',
        headers:{'Content-Type':'application/json','X-Galpi-Workspace':workspace},
        body:JSON.stringify({title:'가상 공유팀'})});
      if(!r.ok)throw Error(String(r.status));
    }""")

    def shared(p):
        btn(p.locator("#chat-sidebar"), "문서함").click()
        btn(p.locator("#library"), "공유 문서함").click()
        expect(p.locator(".team-panel")).to_be_visible()

    shared(a)
    a.locator(".team-open").filter(has_text="가상 공유팀").click()
    raw = Path(os.environ["QA7_FIXTURE"]).read_bytes()
    name = "가상공유.hwpx"
    a.get_by_label("팀 파일 선택").set_input_files(dict(name=name, mimeType="application/hwp+zip", buffer=raw))
    expect(btn(a, name+" 저장본 다운로드")).to_be_visible()
    a.locator(".team-panel button").filter(has_text="구성원 1").first.click()
    a.get_by_label("이름 또는 이메일", exact=True).fill("view7@example.org")
    a.get_by_label("초대 권한", exact=True).select_option("view")
    btn(a, "공간에 초대").click()
    expect(a.locator(".team-member").filter(has_text="수락 대기")).to_be_visible()
    shared(b)
    btn(b, "수락").click()
    expect(b.locator(".team-panel")).to_contain_text("초대를 수락했습니다.")
    a.locator(".desk-alert").click()
    expect(a.locator(".alert-center")).to_contain_text("초대 수락")
    a.screenshot(path=out/"owner.png")
    a.keyboard.press("Escape")
    print("PASS invitation accepted, owner notified")
    if os.getenv("QA7_BEFORE"):
        expect(btn(b, "저장본 열람")).to_have_count(0)
        expect(btn(b, "공유받은 공간과 문서")).to_have_count(0)
        print("PASS reproduced missing reader and shortcut")
        return
    b.reload()
    btn(b, "공유받은 공간과 문서").click()
    b.locator(".team-open").filter(has_text="가상 공유팀").click()
    expect(btn(b, "공동편집").and_(b.locator(".team-panel button"))).to_have_count(0)
    with b.expect_download() as download:
        btn(b, name+" 저장본 다운로드").click()
    assert download.value.path().read_bytes() == raw
    btn(b, "저장본 열람").click()
    viewer = b.locator('iframe[title="공유 저장본"]')
    expect(viewer).to_have_attribute("data-ready", "true", timeout=45000)
    expect(viewer.content_frame.locator("#pages .page").first).to_be_visible()
    b.screenshot(path=out/"viewer.png")
    print("PASS saved reader, original bytes match")
    btn(b, "저장본 닫기").click()
    b.set_viewport_size(dict(width=390, height=844))
    btn(b, "저장본 열람").click()
    expect(viewer).to_have_attribute("data-ready", "true", timeout=45000)
    b.screenshot(path=out/"mobile.png")
    a.once("dialog", lambda d: d.accept())
    btn(a, "내보내기").click()
    expect(a.locator(".team-member").filter(has_text="공유 열람")).to_have_count(0)
    b.bring_to_front()
    expect(viewer).to_have_count(0, timeout=25000)
    b.reload()
    expect(b.get_by_role("combobox",name="대화 모델")).to_be_visible()
    expect(btn(b, "공유받은 공간과 문서")).to_have_count(0)
    print("PASS revoke while reading")
    with site.accounts.db() as db:
        token, _ = trial_entry.issue(db)
    for page in (a,b):
        page.goto("about:blank")
        page.wait_for_load_state("networkidle")
        page.context.close()
    p = visit()
    p.goto("https://galpi.test/work/test-entry#invalid")
    expect(p.get_by_role("link", name="온AI 홈으로 이동")).to_be_visible()
    p.evaluate("token=>location.hash=token", token)
    expect(p.locator("#chat-sidebar .identity")).to_contain_text("테스트 사용자 1")
    print("PASS trial same-page fragment recovery")
    p.wait_for_load_state("networkidle")
    p.goto("about:blank")
    p.wait_for_load_state("networkidle")
