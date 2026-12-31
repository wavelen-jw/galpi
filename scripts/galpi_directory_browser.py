"""Select a real, paginated local WORKS tag, save privately and reuse it."""
import json
from playwright.sync_api import expect

from galpi import works_auth
from galpi_panel_browser import btn
from galpi_test_works import WorksLab
from galpi_works_browser import AGENCIES


def select_directory(page, site, out, dialog, field):
    lab = site.works_lab
    assert isinstance(lab, WorksLab) and lab.base.startswith("https://127.0.0.1:")
    config = works_auth.settings()
    assert config.environment == "lab" and config.mail_url == lab.base + "/v1.0/users/me/mail"
    assert config.authorize_url.startswith(lab.base+"/") and config.token_url.startswith(lab.base+"/")
    lab.tags[lab.account] = [
        dict(contactTagName="교육 실적",contactTagId="education",type="COMPANY"),
        dict(contactTagName="기타",contactTagId="other",type="USER")]
    lab.contacts[lab.account] = [
        dict(contactId=str(i), contactName=dict(lastName="담당",firstName=str(i)),
             emails=[dict(email=email,primary=True)], organizations=[dict(name=name,primary=True)],
             contactTagIds=["education"]) for i,(name,email) in enumerate(AGENCIES,1)]
    lab.contacts[lab.account].extend([
        dict(contactId="48",contactName=dict(lastName="신규"),contactTagIds=["education"]),
        dict(contactId="49",contactName=dict(lastName="다른 조사"),contactTagIds=["other"])])
    picker = page.get_by_role("dialog", name="주소록·수신처 그룹", exact=True)
    btn(dialog,"주소록·수신처 그룹").click()
    with page.expect_popup() as popup:
        btn(picker,"네이버웍스 주소록 연결").click()
    if not popup.value.is_closed():
        popup.value.wait_for_event("close")
    btn(picker,"전체 연락처 보기").click()
    expect(picker).to_contain_text("전체 연락처 · 49명")
    expect(picker).to_contain_text("선택 0곳")
    picker.get_by_label("연락처 검색").fill("garam@")
    btn(picker,"검색 결과 선택").click()
    expect(picker).to_contain_text("선택 1곳 · 이메일 1개")
    expect(picker.locator("li input:not([type=checkbox])")).to_have_count(0)
    btn(picker,"가람시 수정").click()
    expect(picker.get_by_label("이메일 1",exact=True)).to_have_value(AGENCIES[0][1])
    btn(picker,"완료").click()
    btn(picker,"다른 명단 선택").click()
    before = lab.calls["contacts"]
    picker.get_by_label("주소록 태그").select_option("education")
    expect(picker).to_contain_text("교육 실적 · 48명")
    expect(btn(picker,"선택한 명단 가져오기")).to_be_disabled()
    btn(picker,"확인할 항목만 보기").click()
    expect(picker.locator("li")).to_have_count(1)
    expect(picker.locator("li")).to_contain_text("신규")
    btn(picker,"검색 결과 해제").click()
    btn(picker,"모두 보기").click()
    expect(picker).to_contain_text("선택 47곳 · 이메일 47개")
    expect(btn(picker,"선택한 명단 가져오기")).to_be_in_viewport()
    page.screenshot(path=out/"15-directory.png")
    page.set_viewport_size({"width":390,"height":844})
    expect(btn(picker,"선택한 명단 가져오기")).to_be_in_viewport()
    assert picker.evaluate("el=>el.scrollWidth<=el.clientWidth")
    page.screenshot(path=out/"15-mobile.png")
    page.set_viewport_size({"width":1366,"height":768})
    picker.locator("summary").click()
    picker.get_by_label("그룹 이름").fill("교육 담당 기관")
    btn(picker,"그룹 저장").click()
    expect(picker).to_contain_text("그룹을 저장했습니다.")
    btn(picker,"닫기").click()
    expect(field).to_have_value("")
    btn(dialog,"주소록·수신처 그룹").click()
    btn(picker,"교육 담당 기관").click()
    expect(picker).to_contain_text("선택 47곳 · 이메일 47개")
    page.screenshot(path=out/"15-group.png")
    btn(picker,"선택한 명단 가져오기").click()
    expect(dialog).to_contain_text("메일 주소 포함 47곳")
    expect(dialog.locator(".contact-list .contact-chip")).to_have_count(47)
    expect(btn(dialog, "주소록·수신처 그룹")).to_be_visible()
    assert not lab.sent and lab.calls["contacts"] - before == 4
    (out/"directory.json").write_text(json.dumps(dict(tagMembers=48,pages=4,excluded=1,
        reused=47,sentOnImport=len(lab.sent),server="loopback HTTPS",browser=page.context.browser.version)))
    print("PASS directory 4 pages, excluded missing record, saved and reopened 47, no send",flush=True)
