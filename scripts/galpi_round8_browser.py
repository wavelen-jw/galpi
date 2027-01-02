"""Isolated synthetic accounts, production UI, recorded model replies."""
from playwright.sync_api import expect
from tests.galpi.test_application import action, result
from scripts.galpi_studio_sharing_browser import btn, signup


def verify(a, visit, code, out, luna):
    b = visit()
    for p in (a,b):
        p.set_viewport_size(dict(width=1280,height=712))
        p.set_default_timeout(7000)
        p.on("response",lambda r: print("status",r.status,r.url.split("/")[-1][:12]) if r.status>=400 else None)
    signup(a,code,"owner8@example.org","합동 담당")
    signup(b,code,"edit8@example.org","합동 담당")
    a.evaluate("""async () => {
      const workspace=(await (await fetch('/work/session')).json()).workspace;
      const post=async (route,data)=>{
        const r=await fetch('/work/solar/api/'+route,{method:'POST',
          headers:{'Content-Type':'application/json','X-Galpi-Workspace':workspace},
          body:JSON.stringify(data)});
        if(!r.ok)throw Error(String(r.status));return r.json()
      };
      const folder=await post('workspaces',{title:'공유 합동반'});
      await post('workspaces',{title:'비공개 분과',parent:folder.name});
      await post('workspace-note',{space:folder.name,text:'합동반 일정은 금요일',revision:''});
      await post('teams/bind',{workspace:folder.name});
    }""")

    def shared(p):
        btn(p.locator("#chat-sidebar"),"문서함").click()
        btn(p.locator("#library"),"공유 문서함").click()
        expect(p.locator(".team-panel")).to_be_visible()
    try:
        shared(a)
        btn(a,"내가 공유함").click()
        a.locator(".team-open").filter(has_text="공유 합동반").click()
        a.locator(".team-panel button").filter(has_text="구성원 1").first.click()
        a.get_by_label("이름 또는 이메일",exact=True).fill("edit8@example.org")
        a.get_by_label("초대 권한",exact=True).select_option("edit")
        btn(a,"업무공간에 초대").click()
        expect(a.locator(".team-member").filter(has_text="수락 대기")).to_be_visible()
        shared(b)
        btn(b,"수락").click()
        expect(b.locator(".team-panel")).to_contain_text("관리자에게 권한을 요청")
        expect(b.locator(".team-panel")).not_to_contain_text("비공개 분과")
        print("PASS invite and default deny")
        for label in ("문서 만들기와 파일 올리기","공유 업무 메모와"):
            toggle=a.get_by_role("checkbox",name=label)
            toggle.click()
            expect(toggle).to_be_checked()
        members=a.locator(".team-member").all_inner_texts()
        names=[item.splitlines()[0] for item in members]
        assert len(set(names))==2 and all("합동 담당-" in value for value in names)
        a.screenshot(path=out/"qa8-owner.png")
        b.reload()
        btn(b,"공유받은 공간과 문서").click()
        b.locator(".team-open").filter(has_text="공유 합동반").click()
        b.get_by_label("공유 공간 파일 선택").set_input_files(dict(name="합동.txt",mimeType="text/plain",buffer=b"sample"))
        expect(b.locator(".team-panel")).to_contain_text("합동.txt")
        btn(b.locator(".team-panel"),"새 한글 문서").click()
        b.get_by_label("새 공동 문서 이름").fill("합동 계획")
        btn(b.locator(".team-panel"),"만들기").click()
        expect(b.locator(".team-panel")).to_contain_text("합동 계획.hwpx")
        print("PASS editor upload and blank")
        b.locator("summary").filter(has_text="이 공간으로 AI 대화").click()
        b.locator(".team-card textarea").last.fill("이 공간에서 사용할 수 있는 자료는?")
        luna.replies=[action("search_in","memo8",collection="shared_files",source=None,query="합동반"),
                      "가상 합동반 확인 [S1]"]
        btn(b,"질문 보내기").click()
        expect(btn(b,"내 대화에서 답변 보기")).to_be_visible()
        b.screenshot(path=out/"qa8-editor.png")
        btn(b,"내 대화에서 답변 보기").click()
        expect(b.locator("body")).to_contain_text("가상 합동반 확인")
        assert "합동반 일정은 금요일" in str(result(luna,"memo8"))
        print("PASS private shared-space question with scoped note lookup")
        with b.expect_response(lambda r:r.url.endswith("/work/connectors") and r.request.method=="POST"
                               and r.request.post_data_json.get("inboxOnly")) as inbox:
            b.locator(".desk-alert:visible").first.click()
        assert inbox.value.ok and "notifications" in inbox.value.json()
        expect(b.get_by_role("dialog",name="알림함")).to_be_visible()
        b.screenshot(path=out/"qa8-market.png")
        b.keyboard.press("Escape")
        expect(b.locator(".tool-market")).to_have_count(0)
        expect(b.locator("body")).to_contain_text("가상 합동반 확인")
        print("PASS unified inbox returns to conversation")
        c=visit()
        c.goto(c.url.split("#")[0]+"#login")
        btn(c,"비밀번호를 잊으셨나요?").click()
        submit=btn(c,"복구하고 새 비밀번호 받기")
        expect(submit).to_be_disabled()
        c.locator("#account-email").fill("qauser")
        c.locator("#recovery-key").fill("sample")
        expect(submit).to_be_enabled()
        c.locator("#recovery-key").fill(" ")
        expect(submit).to_be_disabled()
        print("PASS account recovery validation")
    except Exception:
        for tag,p in zip(("a","b"),(a,b)):
            p.screenshot(path=out/f"qa8-{tag}.png")
            print(tag,p.locator("body").inner_text()[-550:])
        raise
