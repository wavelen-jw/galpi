"""Isolated Chrome smoke. Only synthetic files, accounts and local host responses."""
from base64 import b64encode
from pathlib import Path

from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import btn

FRAME = 'iframe[title="서식 채우기"]'
NAME = "가상 교육 서식"
VALUE = "가상 행사 회신 431"


def register(page, code, address):
    page.get_by_role("link", name="회원가입", exact=True).click()
    page.locator("#account-email").fill(address)
    page.locator("#signup-code").fill(code)
    page.get_by_label("이름", exact=True).fill("가상부서")
    btn(page, "가입하고 비밀번호 받기").click()
    password = page.locator("#issued-password").input_value()
    btn(page, "보관했어요. 시작하기").click()
    expect(page.locator("#chat-sidebar .identity")).to_be_visible()
    return password


def logout(page):
    page.locator("#chat-sidebar .identity").click()
    btn(page, "로그아웃").click()
    expect(page.get_by_role("link", name="로그인", exact=True)).to_be_visible()


def verify(p, site, code, out):
    out.mkdir(exist_ok=True, parents=True)
    p.set_default_timeout(12000)
    p.set_viewport_size({"width": 1280, "height": 712})
    try:
        exercise(p, site, code, out)
    except Exception:
        p.screenshot(path=out / "failure.png")
        raise


def exercise(p, site, code, out):
    direct = site + "/work/forms/index.html"
    p.goto(direct)
    expect(p.get_by_text("이 주소로는", exact=False)).to_be_visible()
    p.screenshot(path=out / "01-direct.png")
    p.get_by_role("link", name="홈으로 돌아가기").click()
    expect(p.get_by_role("link", name="로그인", exact=True)).to_be_visible()
    address = "form-a@example.org"
    password = register(p, code, address)
    p.goto(direct)
    p.get_by_role("link", name="온AI에서 서식 채우기 열기").click()
    f = p.frame_locator(FRAME)
    library = f.locator(".library")
    expect(library).to_be_visible()
    print("PASS standalone home and signed-in reentry", flush=True)
    # An unowned, pre-upgrade record must never silently become the current user's.
    library.evaluate("""() => new Promise((resolve,reject)=>{
      const db=indexedDB.open('galpi-form-lab',1);
      db.onupgradeneeded=()=>db.result.createObjectStore('forms',{keyPath:'name'});
      db.onsuccess=()=>{
        const t=db.result.transaction("forms","readwrite");
        t.objectStore("forms").put({name:"이전 사용자 합성 서식",file:"{}"});
        t.oncomplete=()=>{db.result.close();resolve(true)};t.onerror=reject
      }})""")
    f.locator("body").evaluate("""el=>{
        window.stages=[];
        new MutationObserver(()=>{
            const v=document.querySelector(".opening p")?.textContent;
            if(v&&window.stages.at(-1)!==v)window.stages.push(v);
        }).observe(el,{childList:true,subtree:true,characterData:true});
    }""")
    demo = btn(f, "사업 계획 예시로 체험 →")
    demo.click()
    expect(f.locator(".opening")).to_be_visible()
    btn(f, "열기 취소").click()
    expect(f.locator(".opening")).to_have_count(0)
    demo.click()
    expect(f.locator(".opening")).to_be_visible()
    p.screenshot(path=out / "02-analysis.png")
    title = f.get_by_label("제목", exact=True)
    expect(title).to_be_enabled(timeout=60000)
    stages = f.locator("body").evaluate("()=>window.stages")
    print("stages", stages, flush=True)
    assert len(set(stages)) >= 3 and any("그림" in s for s in stages)
    title.fill(VALUE)
    btn(f, "초안 저장").click()
    btn(f, "계정에 저장").click()
    expect(f.get_by_text("초안 저장 완료", exact=False)).to_be_visible()
    btn(f, "서식 저장·공유").click()
    modal = f.locator(".publish-form")
    modal.get_by_label("서식 이름").fill(NAME)
    btn(modal, "공유 내용 확인").click()
    modal.get_by_role("checkbox").check()
    btn(modal, "이 PC에 저장").click()
    expect(btn(modal, "저장됨")).to_be_visible()
    btn(modal, "닫기").click()
    title.fill(VALUE + " 임시")
    clear = btn(f, "현재 작성 내용 지우기")
    clear.click()
    p.screenshot(path=out / "03-confirm.png")
    btn(f.locator("dialog.lab-decision"), "취소").click()
    expect(title).to_have_value(VALUE + " 임시")
    calls = []
    p.on("request", lambda r: calls.append(r.method) if "/forms/" in r.url and r.method != "GET" else None)
    clear.click()
    btn(f, "지우고 닫기").click()
    expect(library.get_by_text(NAME, exact=True)).to_be_visible()
    expect(library).not_to_contain_text("이전 사용자")
    expect(f.locator(".work")).to_have_count(0)
    expect(btn(f, "이어서 작성")).to_be_visible()
    assert not calls, calls
    p.screenshot(path=out / "04-preserved.png")
    btn(f, "이어서 작성").click()
    expect(title).to_have_value(VALUE, timeout=60000)
    clear.click()
    btn(f, "지우고 닫기").click()
    expect(library).to_be_visible()
    print("PASS cancel, clear only current writing, retain template and account draft", flush=True)
    assert not p.evaluate("val=>[localStorage,sessionStorage].some(s=>JSON.stringify(s).includes(val))", VALUE)
    logout(p)
    register(p, code, "form-b@example.org")
    btn(p, "서식 채우기").click()
    expect(library.get_by_text("아직 저장된 서식", exact=False)).to_be_visible()
    expect(f.locator(".shelf")).not_to_contain_text(NAME)
    expect(btn(f, "이어서 작성")).to_have_count(0)
    p.screenshot(path=out / "05-other.png")
    logout(p)
    p.get_by_role("link", name="로그인", exact=True).click()
    p.locator("#account-email").fill(address)
    p.locator("#account-password").fill(password)
    btn(p, "로그인").click()
    btn(p, "서식 채우기").click()
    expect(library.get_by_text(NAME, exact=True)).to_be_visible()
    expect(btn(f, "이어서 작성")).to_be_visible()
    p.screenshot(path=out / "06-return.png")
    assert p.evaluate("""async()=>new Promise(resolve=>{
        const db=indexedDB.open('galpi-form-lab');
        db.onsuccess=()=>{
          const req=db.result.transaction('forms').objectStore('forms').get('이전 사용자 합성 서식');
          req.onsuccess=()=>{db.result.close();resolve(!!req.result)}
        }
    })""")
    print("PASS same browser logout, second account isolation, login and legacy preservation", flush=True)
    check_submission_storage(p, f, site, out)


def check_submission_storage(p, f, site, out):
    # Only the intake packet and its authorization are simulated in this part.
    # Use real browser fields, autosave, IndexedDB and sign-out.
    packet = dict(version="b"*64, name="가상 부서", title="교육 계획", portable=False,
                  file=b64encode(Path("scripts/form_lab/examples/plan.hwpx").read_bytes()).decode())
    p.route("**/teams/forms/receive", lambda route: route.fulfill(json=packet))
    p.route("**/teams/forms/status", lambda route: route.fulfill(json={"version":packet["version"]}))
    title = f.get_by_label("제목", exact=True)

    def packet_open():
        f.locator(".invitation-choice summary").click()
        f.get_by_label("취합 작성 링크", exact=True).fill(site+"/#join=T"+"b"*16+"."+"c"*64)
        btn(f, "작성 링크 열기").click()
        btn(f, "바로 작성").click()
        expect(title).to_be_enabled(timeout=60000)
        title.fill(VALUE)
        expect(f.get_by_role("status").filter(has_text="입력값 임시 저장됨")).to_be_visible()

    def count():
        return p.evaluate("""async()=>new Promise(resolve=>{
            const db=indexedDB.open("galpi-submission-drafts");
            db.onsuccess=()=>{
              const req=db.result.transaction("drafts").objectStore("drafts").count();
              req.onsuccess=()=>{db.result.close();resolve(req.result)}
            }
        })""")

    packet_open()
    btn(f,"탭을 닫아도 이어쓰기").click()
    btn(f,"암호화 저장 켜기").click()
    expect(f.get_by_role("status").filter(has_text="이 PC에 암호화 저장됨")).to_be_visible()
    assert count()==1
    btn(f,"현재 작성 내용 지우기").click()
    btn(f,"지우고 닫기").click()
    expect(p.locator(FRAME)).to_have_count(0)
    assert count()==0
    btn(p,"서식 채우기").click()
    packet_open()
    btn(f,"현재 작성 내용 지우기").click()
    btn(f,"지우고 닫기").click()
    expect(p.locator(FRAME)).to_have_count(0)
    assert not p.evaluate("val=>JSON.stringify(sessionStorage).includes(val)",VALUE)
    print("PASS clear tab and encrypted active revision",flush=True)
    btn(p,"서식 채우기").click()
    packet_open()
    p.screenshot(path=out / "07-submission.png")
    p.evaluate("sessionStorage.setItem('fixture-other','retained')")
    p.goto(site)
    expect(p.locator("#chat-sidebar .identity")).to_be_visible()
    assert p.evaluate("val=>JSON.stringify(sessionStorage).includes(val)",VALUE)
    logout(p)
    assert p.evaluate("sessionStorage.getItem('fixture-other')")== "retained"
    assert not p.evaluate("val=>JSON.stringify(sessionStorage).includes(val)",VALUE)
    print("PASS member logout drops temporary form fields only",flush=True)
