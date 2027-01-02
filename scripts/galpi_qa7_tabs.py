"""Synthetic form with actual U+0009. Check both viewer paths and the unmodified download."""
import os
from base64 import b64decode
from hashlib import sha256
from zipfile import ZipFile

from lxml import etree
from playwright.sync_api import expect

from scripts.galpi_studio_sharing_browser import btn, signup

AMOUNT = "금 1,234,567,890,123,456,789원(국비 60%, 지방비 40%)"
CELL = "교육\t사업 & <안전> ‘봄’"
BODY = "시작\t중간\t\t끝 & < > ± ① ※"


def verify(page, code, out):
    page.set_default_timeout(14000)
    page.set_viewport_size(dict(width=1280, height=712) if os.getenv("QA_VARIANT")=="compact"
                           else dict(width=1440, height=960))
    signup(page, code, "qa7-tabs@example.org", "가상교육")
    btn(page, "서식 채우기").click()
    f=page.frame_locator('iframe[title="서식 채우기"]')
    btn(f,"사업 계획 예시로 체험 →").click()
    expect(f.get_by_label("제목", exact=True)).to_be_enabled(timeout=60000)
    fields=f.locator('[placeholder="직접 입력 가능"]').evaluate_all("els=>els.map(e=>e.getAttribute('aria-label'))")
    print("fields", fields,flush=True)
    for key,value in [("제목","교육 계획"), ("사업명",CELL), ("소요예산",AMOUNT), (fields[-1],BODY)]:
        box=f.get_by_label(key,exact=True)
        box.fill(value)
        expect(box).to_have_value(value)
    save=btn(f,"HWPX 사본 저장")
    expect(save).to_be_enabled(timeout=45000)
    with page.expect_download() as received:
        save.click()
    target=out/"작성본.hwpx"
    received.value.save_as(target)
    assert target.read_bytes()==received.value.path().read_bytes()
    print("SHA256",sha256(target.read_bytes()).hexdigest())
    with ZipFile(target) as z:
        assert z.testzip() is None
        root=etree.fromstring(z.read("Contents/section0.xml"))
    tabs=list(root.iter("{*}tab"))
    print("tabs",len(tabs), "raw", "".join(root.itertext()).count("\t"), flush=True)
    image=f.locator(".copy-sheet img").first
    expect(image).to_be_visible(timeout=30000)
    page.wait_for_timeout(600)
    svg=b64decode(image.get_attribute("src").split(",",1)[1])
    (out/"preview.svg").write_bytes(svg)
    f.get_by_label("소요예산",exact=True).scroll_into_view_if_needed()
    amount=f.get_by_label("소요예산",exact=True)
    fits=amount.evaluate("e=>e.scrollWidth<=e.clientWidth+1 && e.scrollHeight<=e.clientHeight+1")
    print("amount input fits",fits)
    page.screenshot(path=out/"workbench.png")
    image.screenshot(path=out/"preview.png")
    print("preview", "".join("".join(etree.fromstring(svg).itertext()).split())[:270],flush=True)
    page.reload()
    btn(page.locator("#chat-sidebar"), "한글문서 편집").click()
    page.get_by_role("dialog",name="불러오기").locator("input[type=file]").set_input_files(
        {"name":"작성본.hwpx","mimeType":"application/hwp+zip","buffer":target.read_bytes()})
    sheet = page.frame_locator('iframe[title="온편집"]').locator("#pages .page").first
    expect(sheet).to_be_visible(timeout=45000)
    expect(sheet).to_contain_text("육")
    expect(sheet).to_contain_text("※")
    page.wait_for_timeout(650)
    page.screenshot(path=out/"reopened.png")
    print("editor","".join(sheet.text_content().split())[:260],flush=True)
    if os.environ.get("QA_VARIANT")=="before":
        assert not tabs and "\t" in "".join(root.itertext())
        assert not fits
        print("PASS reproduced raw tabs and clipped input")
    else:
        from galpi.onedit.layout_map import paragraph_text
        assert fits and len(tabs)==4 and "\t" not in "".join(root.itertext())
        assert all(t.attrib==dict(width="0",leader="0",type="1") and
                   t.tag==t.getparent().tag[:-1]+"tab" for t in tabs)
        paragraphs=[paragraph_text(p) for p in root.iter("{*}p")]
        assert CELL in paragraphs and BODY in paragraphs and AMOUNT in paragraphs
        for text in ["".join(etree.fromstring(svg).itertext()),sheet.text_content()]:
            condensed="".join(text.split()).replace("→","").replace("↵","")
            for value in (CELL,AMOUNT,BODY):
                assert "".join(value.split()) in condensed, condensed[:360]
        print("PASS four native tabs, text, input width, preview, exact download and editor reopen")
    btn(page,"문서 닫기").click()
    expect(page.locator('iframe[title="온편집"]')).to_have_count(0)
    page.goto("about:blank")
    page.wait_for_load_state("networkidle")
