"""Real downloads and navigation on a synthetic account."""
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree
from playwright.sync_api import expect
from scripts.galpi_studio_sharing_browser import btn, signup


def verify(p, code, out):
    p.set_default_timeout(12000)
    signup(p, code, "qa4@example.org", "단풍 시험자")
    btn(p, "문서함").click()
    library = p.locator("#library")
    name = "가상 업무 (초안) 4.hwpx"
    raw = (out / "sample.hwpx").read_bytes()
    library.get_by_label("업무공간 파일 첨부", exact=True).set_input_files(
        {"name":name, "mimeType":"application/hwp+zip", "buffer":raw})
    card = library.locator(".document-tile").filter(has_text=name)
    card.locator(".tile-face").click()
    drawer = p.locator(".file-drawer")
    with p.expect_download() as first:
        drawer.locator('[aria-label^="원본 다운로드"]').first.click()
    assert first.value.suggested_filename == name
    assert first.value.path().read_bytes() == raw
    print("PASS original HWPX", first.value.suggested_filename)
    drawer.locator('[aria-label^="온편집에서 열기"]').first.click()
    frame = p.frame_locator('iframe[title="온편집"]')
    expect(frame.locator("#pages svg").first).to_be_visible(timeout=45000)
    with p.expect_download() as second:
        btn(p, "한글 파일 받기").click()
    filename = second.value.suggested_filename
    print("editor filename", filename)
    assert filename.endswith(".hwpx") and "가상 업무" in filename
    second.value.save_as(out / filename)
    with ZipFile(out / filename) as z:
        assert z.testzip() is None
        ElementTree.fromstring(z.read("Contents/section0.xml"))
    print("PASS editor HWPX", filename)
