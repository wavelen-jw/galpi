"""Real UI, two fresh Galpi lifespans, one local Onedit peer, synthetic HWPX only."""
from hashlib import sha256
from io import BytesIO
from time import monotonic
from zipfile import ZipFile

from defusedxml import ElementTree
from playwright.sync_api import expect

from galpi_panel_browser import btn, text, title


def check_file(site, number, *tokens):
    with site.db() as db:
        versions = db.execute(
            """SELECT v.number,s.hash FROM team_versions v
               JOIN sources s ON s.id=v.source ORDER BY v.number"""
        ).fetchall()
    assert [v[0] for v in versions] == list(range(1, number+1))
    fingerprint = versions[-1][1]
    raw = (site.work.state.store.file_dir / fingerprint).read_bytes()
    assert sha256(raw).hexdigest() == fingerprint
    with ZipFile(BytesIO(raw)) as doc:
        content = "".join("".join(ElementTree.fromstring(doc.read(name)).itertext())
                          for name in doc.namelist() if name.startswith("Contents/section") and name.endswith(".xml"))
    assert all(content.count(token) == 1 for token in tokens)


def verify_switch(owner, browser, site, fixture, host):
    assert site.team_link.shared_channels and site.node.role == "web"
    opened, writes = [], []

    def observe(response):
        action = response.request.headers.get("x-galpi-live")
        if action == "enter" and response.status == 201:
            opened.append(1)
        elif action in ("text", "binary", "batch") and response.ok:
            writes.append(1)

    owner.on("response", observe)
    btn(owner, "공동편집").click()
    dialog = owner.get_by_role("dialog", name="공동편집", exact=True)
    dialog.get_by_label("한글 파일 선택").set_input_files(str(fixture))
    btn(dialog, "공동편집 링크 만들기").click()
    link = dialog.get_by_label("공동편집 초대 링크").input_value()
    assert link.startswith(host + "/#join=")
    btn(dialog, "문서 열기").click()
    status = owner.locator(".shared-pane .editor-status")
    expect(status).to_contain_text("동기화됨", timeout=25000)
    frame = owner.frame_locator(".shared-pane iframe")
    guest = browser.new_page(ignore_https_errors=True)
    guest.on("response", observe)
    guest.goto(link, wait_until="domcontentloaded")
    guest.get_by_label("이름", exact=True).fill("합성참여자")
    btn(guest, "참여하기").click()
    state = guest.get_by_role("status")
    expect(state).to_have_text("동기화됨", timeout=25000)
    peer = guest.frame_locator("iframe")

    def edit(token):
        title(guest, peer)
        guest.keyboard.type(token, delay=45)
        end = monotonic()+18
        while token not in text(frame):
            assert monotonic() < end, "edit was not delivered to owner"
            owner.wait_for_timeout(100)

    def save(current, version, *tokens):
        owner.bring_to_front()
        btn(owner, "버전 저장").click()
        expect(status).to_contain_text(f"v{version}", timeout=20000)
        check_file(current, version, *tokens)

    edit("GalpiBefore")
    save(site, 2, "GalpiBefore")
    assert len(opened) == 2
    prior = len(writes)
    print("PASS shared HTTPS owner and guest, v2 verified", flush=True)
    start = monotonic()
    replacement = site.restart_web(lambda: None)
    assert replacement.team_link is not site.team_link and not site.node.started and replacement.node.started
    assert replacement.team_link.shared_channels
    expect(state).to_have_text("동기화됨", timeout=25000)
    edit("GalpiAfter")
    elapsed = round(monotonic()-start, 3)
    assert len(writes) > prior
    save(replacement, 3, "GalpiBefore", "GalpiAfter")
    print("PASS web replacement to synchronized edit seconds", elapsed,
          "additional admissions", len(opened)-2, "v3 reopened and checked", flush=True)
    btn(owner, "공동편집 링크").click()
    btn(owner, "링크 해제").click()
    expect(owner.get_by_role("dialog")).to_contain_text("해제했습니다")
    expect(state).not_to_have_text("동기화됨", timeout=15000)
    guest.reload(wait_until="domcontentloaded")
    expect(guest.get_by_role("alert")).to_contain_text("해제", timeout=15000)
    check_file(replacement, 3, "GalpiBefore", "GalpiAfter")
    print("PASS former guest refused after revocation, v3 unchanged", flush=True)
