"""Local Chrome with synthetic users. Run via isolated_postgres.sh only."""
import os
import runpy

from playwright.sync_api import expect
from scripts import galpi_studio_sharing_browser as sharing
from scripts.galpi_chat_browser import open_writing_skills
from scripts.galpi_studio_sharing_browser import COLLEAGUE, btn, signup


def paste(page, field, text):
    field.focus()
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.evaluate("text=>navigator.clipboard.writeText(text)", text)
    page.keyboard.press("Control+v")


def market(page, out):
    endpoint = "**/work/connectors"
    with page.expect_response(lambda r: r.url.endswith("/work/connectors") and
                              r.request.post_data_json.get("action") == "market.list") as response:
        btn(page, "업무도구").click()
    catalog = response.value.json()
    panel = page.locator(".tool-market")
    card = panel.locator(".tm-card").first
    expect(card).to_be_enabled()
    session = page.context.new_cdp_session(page)
    tree = session.send("Accessibility.getFullAXTree")["nodes"]
    cards = panel.locator(".tm-card").all()
    for row in cards:
        name = row.locator(".tm-name b").inner_text()
        desc = row.locator(".tm-name small").first.inner_text()+" · "+row.locator(".tm-description-text").inner_text()
        expect(row).to_have_accessible_name(name)
        expect(row).to_have_accessible_description(desc)
        assert any(node.get("role", {}).get("value") == "button"
                   and node.get("name", {}).get("value") == name
                   and node.get("description", {}).get("value") == desc for node in tree), (name, desc)
    print("PASS Chrome AX names and descriptions", len(cards), flush=True)
    page.screenshot(path=out/"cards.png")
    reports = []
    sample = dict(catalog["items"][0], published=True, owned=False)
    mock = dict(catalog, items=[sample], detail=sample, total=1)
    fail = True

    def intercept(route):
        data = route.request.post_data_json
        if data["action"] == "market.report":
            reports.append(data["reason"])
        elif data["action"] != "market.list":
            return route.fallback()
        if fail:
            return route.fulfill(status=500, json={"error": "모의 검색 실패"})
        route.fulfill(json=mock)

    page.route(endpoint, intercept)
    search = page.get_by_label("업무도구 검색")
    held = []
    page.route(endpoint, lambda route: held.append(route), times=1)
    search.fill("진행중")
    expect(panel).to_contain_text("검색 중…")
    for _ in range(40):
        if held:
            break
        page.wait_for_timeout(50)
    assert held
    page.screenshot(path=out/"search.png")
    search.fill("")
    expect(card).to_be_enabled()
    held[0].fulfill(json=mock)
    expect(panel.locator(".tm-card")).to_have_count(len(cards))
    print("PASS cancelled search restored catalog", flush=True)
    search.fill(sample["name"])
    expect(panel).to_contain_text("검색 중…")
    expect(panel).to_contain_text("모의 검색 실패")
    expect(panel).not_to_contain_text("조건에 맞는 도구가 없습니다")
    page.screenshot(path=out/"failure.png")
    fail = False
    btn(panel, "다시 시도").click()
    expect(card).to_be_enabled()
    page.route(endpoint, lambda r: r.fulfill(json=mock), times=1)
    page.evaluate("""()=>{window.states=[];new MutationObserver(()=>window.states.push(
        document.querySelector('.tm-list [role=status]')?.textContent
    )).observe(document.body,{subtree:true,childList:true,characterData:true})}""")
    card.click()
    btn(panel, "신고").click()
    assert "권한 확인 중…" in page.evaluate("states")
    reason = panel.get_by_role("textbox", name="신고 사유", exact=True)
    paste(page, reason, "점검"*254)
    expect(reason).to_have_value("점검"*250)
    expect(panel).to_contain_text("500/500")
    expect(panel).to_contain_text("초과")
    page.screenshot(path=out/"mock-report.png")
    btn(panel, "신고 제출").click()
    expect(panel).to_contain_text("신고를 접수했습니다")
    assert reports == ["점검"*250]
    print("PASS search failure, retry, permission check and mock-only report", flush=True)


def verify(page, visit, invite_code, luna, out, save_doc):
    before = os.getenv("QA_VARIANT") == "before"
    title = "행사 계획"
    signup(page, invite_code, "author@example.org", "가상교육")
    other = visit()
    other.set_default_timeout(6500)
    signup(other, invite_code, COLLEAGUE, "가상시설")
    page.bring_to_front()
    open_writing_skills(page)
    btn(page, "스킬 만들기").click()
    studio = page.locator("dialog.skill-studio")
    name = studio.get_by_label("스킬 이름")
    if not before:
        name.focus()
        ime = page.context.new_cdp_session(page)
        ime.send("Input.imeSetComposition", dict(text="한", selectionStart=1, selectionEnd=1))
        ime.send("Input.insertText", dict(text="한"))
        expect(name).to_have_value("한")
        expect(studio).to_contain_text("1/80")
        name.select_text()
        paste(page, name, "가"*85)
        expect(name).to_have_value("가"*80)
        expect(studio).to_contain_text("80/80")
        expect(studio).to_contain_text("초과")
        page.screenshot(path=out/"limit.png")
    name.fill(title)
    btn(studio, "다음").click()
    studio.get_by_label("지침 1", exact=True).fill("일정과 참가 인원을 정리합니다.")
    btn(studio, "다음").click()
    btn(studio, "시험 건너뛰기").click()
    btn(studio, "내 스킬로 저장").click()
    btn(page.get_by_role("dialog"), "수정").click()
    page.get_by_label("공유 범위").select_option("people")
    page.get_by_label("공유할 이메일", exact=True).fill(COLLEAGUE)
    page.once("dialog", lambda d: d.accept())
    btn(page, "스킬 저장").click()
    expect(btn(page, "이번 요청에 사용")).to_be_visible()
    other.bring_to_front()
    for index, suffix in enumerate([" (사본)", " (사본 2)"]):
        open_writing_skills(other)
        other.get_by_label("스킬 분류").select_option(label="추가한 공유 스킬" if index else "받은 공유 스킬")
        btn(other, title).click()
        if not index:
            btn(other, "내 스킬에 등록").click()
        expect(btn(other, "이번 요청에 사용")).to_be_enabled()
        btn(other, "내 스킬로 복제").click()
        field = other.get_by_label("스킬 이름", exact=True)
        expect(field).to_have_value(title if before else title+suffix)
        other.screenshot(path=out/f"copy{index+1}.png")
        if before:
            print("PASS reproduced same title", flush=True)
            return
        expect(field).to_be_focused()
        assert field.evaluate("e=>e.selectionStart===0 && e.selectionEnd===e.value.length")
        other.keyboard.press("Escape")
    print("PASS copies, focus, registration", flush=True)
    market(other, out)


if __name__ == "__main__":
    if not os.getenv("CHECK_STUDIO_SHARING"):
        raise SystemExit("Set CHECK_STUDIO_SHARING to the isolated output directory.")
    sharing.verify = verify
    runpy.run_module("scripts.galpi_browser_smoke", run_name="__main__")
