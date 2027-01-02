"""QA6 UI regression with synthetic workspaces and a local HWPX."""
import os
from pathlib import Path
import re
from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import btn, signup


def verify(p, code, out):
    p.set_default_timeout(12000)
    p.set_viewport_size(dict(width=1280, height=712))
    before = bool(os.getenv("QA6_BEFORE"))
    if not before:
        p.get_by_role("link", name="로그인", exact=True).first.click()
        field = p.locator("#account-email")
        field.focus()
        assert field.evaluate("""el=>{
          const s=getComputedStyle(el.closest(".entry-field"));
          return getComputedStyle(el).outlineStyle==="none" && s.outlineOffset==='-2px' && s.outlineWidth==='2px' && s.boxShadow==='none';
        }""")
        p.screenshot(path=out/"login.png")
        p.goto("https://galpi.test/")
    signup(p, code, "maple6@example.org", "단풍 시험자")
    trigger = p.locator(".scope-trigger")
    if not before:
        btn(p, "새 대화 시작").first.focus()
        p.keyboard.press("Control+/")
        expect(p.get_by_role("dialog", name="키보드 단축키")).to_be_visible()
        p.keyboard.press("Escape")
        print("QA6 shortcuts")
    btn(p, "새 업무공간").click()
    p.get_by_placeholder("업무공간 이름").fill("사업관리")
    btn(p, "만들기").click()
    expect(btn(p, "사업관리")).to_be_visible()
    if not p.locator(".desk-heading h3").is_visible():
        btn(p, "사업관리").click()
    leaf = "장기 사업관리 자료와 기타 계획서 담당자 회의 결과 정리"
    for child in ("운영팀", leaf):
        btn(p, "업무공간 옵션").click()
        btn(p, "하위 업무공간 만들기").click()
        form = p.get_by_role("dialog", name="새 업무공간")
        form.get_by_label("업무공간 이름").fill(child)
        btn(form, "만들기").click()
        expect(p.locator(".desk-heading h3")).to_contain_text(child)
    library = p.locator("#library")
    name = "업무자료.hwpx"
    library.get_by_label("업무공간 파일 첨부", exact=True).set_input_files(
        {"name":name, "mimeType":"application/hwp+zip", "buffer":Path(os.environ["QA6_FIXTURE"]).read_bytes()})
    card = library.locator(".document-tile").filter(has_text=name)
    card.locator(".tile-face").click()
    p.locator('.file-drawer [aria-label^="온편집에서 열기"]').first.click()
    frame = p.frame_locator('iframe[title="온편집"]')
    expect(frame.locator("#pages .page").first).to_be_visible(timeout=30000)
    expect(trigger).to_contain_text("선택")
    expect(trigger).to_have_attribute("title",re.compile(re.escape(leaf)))
    expect(btn(p,"문서 연결 해제")).to_be_enabled(timeout=30000)
    btn(p, "편집창 접기").click()
    expect(trigger).to_contain_text("선택")
    expect(trigger).to_have_attribute("title",re.compile(re.escape(leaf)))
    for width, height in [(1280,712), (812,375), (640,360), (375,812)]:
        p.set_viewport_size(dict(width=width,height=height))
        expect(btn(p,"전송")).to_be_in_viewport()
        p.screenshot(path=out/f"scope-{width}.png")
        diff = trigger.evaluate("(el)=>el.getBoundingClientRect().y-el.closest('.toolbar').querySelector('.send').getBoundingClientRect().y")
        print("QA6 scope vs send", width, diff)
        if not before:
            assert abs(diff) < 10
    p.set_viewport_size(dict(width=1280,height=712))
    btn(p,"온편집 열기").click()
    btn(p,"문서 연결 해제").click()
    print("QA6 after disconnect", trigger.inner_text().replace("\n", " "))
    if not before:
        expect(trigger).to_contain_text("기본")
    btn(p,"문서 닫기").click()
    expect(p.locator('iframe[title="온편집"]')).to_have_count(0)
    print("QA6 after close", trigger.inner_text().replace("\n", " "))
    if before:
        return
    expect(trigger).to_contain_text("기본")
    btn(p.locator("#chat-sidebar"), leaf).click()
    card.locator(".tile-face").click()
    p.locator('.file-drawer [aria-label^="온편집에서 열기"]').first.click()
    expect(btn(p,"문서 연결 해제")).to_be_enabled(timeout=30000)
    expect(trigger).to_contain_text("선택")
    expect(trigger).to_have_attribute("title",re.compile(re.escape(leaf)))
    btn(p,"문서 닫기").click()
    expect(trigger).to_contain_text("기본")
    print("QA6 close without detach")
    trigger.click()
    group = p.locator(".scope-list")
    first = group.get_by_role("switch", name="사업관리", exact=True)
    first.click()
    expect(group.locator("input:checked")).to_have_count(1)
    p.get_by_label("하위 업무공간도 함께 켜고 끄기").check()
    first.click()
    expect(group.locator("input:checked")).to_have_count(0)
    first.click()
    expect(group.locator("input:checked")).to_have_count(3)
    p.screenshot(path=out/"group.png")
    print("QA6 three levels independent and grouped")
    p.keyboard.press("Escape")
    expect(trigger).to_contain_text("선택")
    expect(trigger).to_have_attribute("title",re.compile(re.escape("3개 공간")))
    side = p.locator("#chat-sidebar")
    side.get_by_text("운영팀", exact=True).click()
    btn(library,"이 공간으로 AI 대화").click()
    expect(trigger).to_contain_text("선택")
    expect(trigger).to_have_attribute("title",re.compile(re.escape("운영팀")))
    for manual in (False, True):
        side.get_by_text(leaf, exact=True).click()
        card.locator(".tile-face").click()
        p.locator('.file-drawer [aria-label^="온편집에서 열기"]').first.click()
        expect(btn(p,"문서 연결 해제")).to_be_enabled(timeout=30000)
        expect(trigger).to_contain_text("선택")
        expect(trigger).to_have_attribute("title",re.compile(re.escape(leaf)))
        if manual:
            trigger.click()
            p.locator(".scope-spaces").get_by_role("switch").click()
            expect(trigger).to_contain_text("선택")
            expect(trigger).to_have_attribute("title",re.compile(re.escape("3개 공간")))
            p.keyboard.press("Escape")
        btn(p,"문서 닫기").click()
        expect(p.locator('iframe[title="온편집"]')).to_have_count(0)
        expect(trigger).to_contain_text("선택")
        expect(trigger).to_have_attribute("title",re.compile(re.escape("3개 공간" if manual else "운영팀")))
        print("QA6 restored explicit selection", manual)
