"""Real uploads, isolated account, synthetic clock for overnight processing."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import io
from datetime import datetime
from unittest.mock import patch

from PIL import Image, ImageDraw
from playwright.sync_api import expect
from galpi import card_nightly as night
from scripts.galpi_studio_sharing_browser import signup


def verify(p, code, out, site):
    signup(p, code, "media@example.org", "시험 담당")
    p.set_default_timeout(16000)
    files = []
    for name,fmt in [("안내도.png","PNG"),("현장.jpg","JPEG"),("자료.webp","WEBP"),("보고서.pdf","PDF")]:
        buf = io.BytesIO()
        im = Image.new("RGB", (960, 1280) if fmt in ("PDF", "JPEG") else (1280, 720), "white")
        draw = ImageDraw.Draw(im)
        draw.rectangle((70,100,890,145), fill="#1f3f68")
        for i in range(5):
            draw.rectangle((70,200+i*58,850-i*57,225+i*58), fill="#acbfde")
        draw.ellipse((120,im.height-205,270,im.height-55), fill="#2563eb")
        im.save(buf, fmt)
        files.append(dict(name=name, mimeType=Image.MIME[fmt], buffer=buf.getvalue()))
    p.locator(".library-trigger").first.click()
    p.get_by_label("업무공간 파일 첨부",exact=True).set_input_files(files)
    cards=p.locator(".document-tile")
    expect(cards).to_have_count(4,timeout=45000)
    expect(cards.locator(".document-pin")).to_have_count(0)
    expect(cards.locator(".doc-preview img")).to_have_count(0)
    p.screenshot(path=out/"before.png")
    work = site.work
    with work.state.store.db() as db:
        latest = db.execute("SELECT MAX(created) FROM sources").fetchone()[0]
    midnight = int(datetime.fromtimestamp(latest,night.SEOUL).replace(hour=1).timestamp())+86400
    with patch.object(night,"now",return_value=midnight), ThreadPoolExecutor(1) as worker:
        for count in [3,1,0]:
            results,_ = worker.submit(asyncio.run,night.run_batch(work,3)).result()
            print("night",results)
            assert results==["night"]*count
    p.reload()
    p.locator(".library-trigger").first.click()
    expect(cards.locator(".doc-preview img")).to_have_count(4)
    expect(cards.locator(".document-pin")).to_have_count(0)
    for img in cards.locator(".doc-preview img").all():
        assert img.evaluate("async e=>{await e.decode();return e.naturalWidth>0}")
    p.wait_for_load_state("networkidle")
    p.screenshot(path=out/"after.png")
    print("PASS PNG JPEG WebP PDF library, nightly cache and no pins")
