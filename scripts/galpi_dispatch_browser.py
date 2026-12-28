"""Isolated WORKS HTTPS test. Never select a configured external endpoint."""
import json
import sys
from datetime import datetime, timezone

from playwright.sync_api import expect

from galpi import works_auth
from galpi_collection_browser import _editor, _rendered
from galpi_collection_mail_browser import _page
from galpi_collection_review_browser import _cell
from galpi_panel_browser import btn
from galpi_test_works import WorksLab
from galpi_works_browser import AGENCIES


def verify(page, site, out, lines, docs, documents):
    lab = site.works_lab
    assert isinstance(lab, WorksLab)
    config = works_auth.settings()
    assert config.environment == "lab" and config.mail_url == lab.base + "/v1.0/users/me/mail"
    assert config.authorize_url.startswith(lab.base+"/") and config.token_url.startswith(lab.base+"/")
    assert lab.base.startswith("https://127.0.0.1:")
    request = page.get_by_role("dialog", name="네이버웍스 요청 메일 발송", exact=True)
    btn(page, "요청 메일 발송").click()
    expect(request).to_contain_text("47곳 · 47통")
    expect(btn(request,"47통 발송")).to_be_disabled()
    with page.expect_popup() as popup:
        btn(request,"네이버웍스 발송 권한 연결").click()
    if not popup.value.is_closed():
        popup.value.wait_for_event("close")
    expect(btn(request,"47통 발송")).to_be_enabled()
    assert not lab.sent
    expect(request.get_by_label("메일 안내문")).to_have_count(0)
    page.screenshot(path=out/"16-preview.png")
    btn(request,"안내문 수정").click()
    request.get_by_label("메일 안내문").fill("교육 실적을 제출해 주세요.")
    btn(request,"미리보기").click()
    expect(request).to_contain_text("교육 실적을 제출해 주세요.")
    btn(request,"47통 발송").click()
    expect(request).to_contain_text("네이버웍스 접수 47건",timeout=90000)
    page.screenshot(path=out/"08-requests.png")
    btn(request,"확인").click()
    links = [line.split("\t")[2] for line in lines]
    assert len(set(links)) == len(lab.sent) == 47

    def check(message, i):
        name, address = AGENCIES[i]
        assert message["to"] == address and message["body"].startswith(name+" 담당자님께")
        assert message["body"].count("#join=")==1 and links[i] in message["body"]
        assert "2027-04-30" in message["body"]
        assert not {"cc","bcc"}.intersection(message)
    for i, message in enumerate(lab.sent):
        check(message,i)
        assert "교육 실적을 제출해 주세요." in message["body"]
    page.get_by_text("요청 메일 관리",exact=True).click()
    btn(page,"요청 메일 발송").click()
    expect(request).to_contain_text("0곳 · 0통")
    btn(request,"취소").click()
    print("PASS 47 private request envelopes, independent links, no duplicate request", flush=True)

    # Replies travel through the same HTTPS attachment listing as a real mailbox.
    stamp = datetime.now(timezone.utc)
    for i in range(30):
        lab.add(20000+i,stamp,"Re: "+lab.sent[i]["subject"],docs[str(i)],author=AGENCIES[i])
    expect(page.locator(".collection-total")).to_have_text("30/47",timeout=120000)
    page.screenshot(path=out/"17-inbox.png")
    print("PASS automatic HTTPS collection for 30 individual requests",flush=True)
    guests=[]
    compact = "--dispatch-compact" in sys.argv
    if compact:
        with site.db() as db:
            rows = db.execute("""SELECT id,name,doc FROM hwpx_targets
                WHERE collection=(SELECT collection FROM hwpx_targets WHERE doc=?) ORDER BY ordinal""",
                (next(iter(documents)),)).fetchall()
            assert {r["doc"] for r in rows} == documents
            assert [r["name"] for r in rows] == [a[0] for a in AGENCIES]
            db.execute("UPDATE hwpx_targets SET dirty=1 WHERE id IN (?,?)", tuple(r["id"] for r in rows[30:32]))
    for i in (() if compact else (30,31)):
        guest=_page(page.context.browser)
        guest.goto(links[i],wait_until="domcontentloaded")
        guest.get_by_label("이름",exact=True).fill("교육 담당자")
        btn(guest,"참여하기").click()
        frame=_editor(guest)
        _cell(guest,frame)
        guest.keyboard.insert_text("교육 20명")
        _rendered(frame,"교육 20명")
        expect(guest.locator(".guest-editor .editor-status")).to_contain_text("동기화됨")
        guests.append(guest)
        page.bring_to_front()
        row=page.locator(".collection-row").filter(has_text=AGENCIES[i][0])
        expect(row.locator(".collection-state")).to_have_text("작성 중")
    btn(page,"미제출 재안내").click()
    reminder=page.get_by_role("dialog",name="미제출 기관 재안내",exact=True)
    expect(reminder).to_contain_text("15곳 · 15통")
    btn(reminder,"15통 발송").click()
    expect(reminder).to_contain_text("네이버웍스 접수 15건",timeout=90000)
    assert len(lab.sent)==62
    for i,message in enumerate(lab.sent[47:],32):
        check(message,i)
        assert "재안내" in message["subject"]
    page.screenshot(path=out/"09-reminders.png")
    btn(reminder,"확인").click()
    for guest in guests:
        guest.context.close()
    (out/"dispatch.json").write_text(json.dumps(dict(requests=47,uniqueLinks=47,submitted=30,editing=2,reminded=15,
        editorSessions=len(guests),envelopeChecks=62,server="loopback HTTPS",browser=page.context.browser.version)))
    print("PASS 30 submitted, 2 editing, 15 reminders only; 62 exact deliveries to local mock",flush=True)
