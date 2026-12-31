import io
from pathlib import Path
import os
import zipfile

from docx import Document
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
import pytest

from galpi.backend.materials import parsed_blocks, structured
from galpi.backend.ocr import ScanBudget
from tests.backend.test_hangul_attachments import hwpx, sample_hwp


def archive(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for name, data in entries.items():
            out.writestr(name, data)
    return buf.getvalue()


def saved(doc):
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_archive_documents():
    sheet = Workbook()
    sheet.active.append([23])
    sheet.active["A1"].number_format = "000000"
    doc = Document()
    doc.add_paragraph("본부 계획")
    slides = Presentation()
    slides.slides.add_slide(slides.slide_layouts[0]).shapes.title.text = "현장 의견"
    data = archive({"하나/보고.hwpx": hwpx(), "둘/보고.hwpx": hwpx(),
                    "본부.docx": saved(doc), "현장.pptx": saved(slides),
                    "원장.xlsx": saved(sheet), "첨부.csv": "한글,원문".encode("cp949")})
    result, rows = parsed_blocks("reports.zip", data)
    assert result["status"] == "extracted"
    from galpi.backend.sections import outline
    from galpi.packing import _groups
    assert len({row["member"] for row in rows}) == 6
    sections = outline("reports.zip", rows)
    assert [s["title"] for s in sections[:2]] == ["하나/보고.hwpx", "둘/보고.hwpx"]
    assert sections[-1]["end"] == len(rows)
    assert all(len({row["member"] for row in group}) == 1 for group in _groups(rows))
    assert len({row["locator"] for row in rows}) == len(rows)
    assert {row["cell"]["table"] for row in rows if "cell" in row} == {1, 2}
    assert all(word in str(rows) for word in ("000023", "한글", "본부 계획", "현장 의견"))


def test_archive_hwp():
    data = archive({"실적.hwp": sample_hwp("paragraph-split-page.hwp")})
    result = structured("data.zip", data)
    assert result["blocks"][0]["member"] == "실적.hwp"


def test_repeated_hwp_table_boundaries():
    original = sample_hwp("sample-5017.hwp")
    data = archive({"a/table.hwp": original, "b/table.hwp": original})
    _, rows = parsed_blocks("reports.zip", data)
    cells = [r["cell"] for r in rows if "cell" in r]
    assert {c["table"] for c in cells} == {1, 2, 3, 4}
    assert all(c["locator"].count("zip ") == 1 for c in cells)


def test_archive_partial_and_limits():
    data = archive({"good.txt": "내용".encode(), "nested.zip": archive({"n.txt": b"nested"}),
                    "bad.xlsx": b"bad", "other.exe": b"ignored"})
    result = structured("data.zip", data)
    assert result["status"] == "partial" and len(result["blocks"]) == 1
    assert {"archive_member_failed", "archive_members_skipped"} <= set(result["warnings"])
    for entries in ({"../bad.txt": b"bad"}, {"a/b.txt": b"1", "a\\b.txt": b"2"},
                    {str(n)+".txt": b"a" for n in range(121)}):
        assert structured("data.zip", archive(entries))["status"] == "failed"


def image(ext):
    font = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
    if not font.exists():
        pytest.skip("Noto CJK unavailable")
    im = Image.new("RGB", (1300, 280), "white")
    ImageDraw.Draw(im).text((55, 80), "서울시 접수번호 20271234",
                            font=ImageFont.truetype(str(font), 66, index=1), fill="black")
    buf = io.BytesIO()
    im.save(buf, format=ext)
    return buf.getvalue()


@pytest.mark.parametrize("ext", ["PNG", "JPEG", "WEBP", "PDF"])
def test_ocr_local(ext):
    if not Path(os.getenv("GALPI_OCR_MODEL", ".models/ocr/ko.onnx")).is_file():
        pytest.skip("Korean v5 weights unavailable")
    result = structured("scan."+ext, image(ext))
    assert "ocr_korean_v5" in result["warnings"]
    text = "".join(b["text"] for b in result["blocks"]).replace(" ", "")
    assert "서울시접수번호20271234" in text
    if ext == "PDF":
        assert result["blocks"][0]["locator"].startswith("page 1/OCR")


def test_budget_shared_and_no_invented_text(monkeypatch):
    monkeypatch.setattr("galpi.backend.ocr._infer", lambda *_: None)
    budget = ScanBudget()
    budget.left = 1
    monkeypatch.setattr("galpi.backend.ocr.shutil.which", lambda _, **options: None)
    img = image("PNG")
    result = structured("scan.zip", archive({"1.png": img, "2.png": img, "3.txt": b"ok"}), scans=budget)
    assert {"ocr_limit", "ocr_unavailable"} <= set(result["warnings"])
    assert [row["text"] for row in result["blocks"]] == ["ok"]


def test_paddle_result_keeps_cell_and_cpu_fallback(monkeypatch):
    monkeypatch.setenv("GALPI_OCR_DEVICE", "cuda")
    monkeypatch.setattr("galpi.backend.ocr._infer", lambda *_: [False, [["123", [10, 20, 90, 40]]], False])
    result = structured("scan.png", image("PNG"))
    assert result["blocks"][0]["grid_xywh"] == [10, 20, 90, 40]
    assert "ocr_cpu_fallback" in result["warnings"]
    assert "ocr_korean_v5" in result["warnings"]


@pytest.mark.parametrize("response,warning", [(None, "ocr_unavailable"), ([False, [], False], "ocr_empty")])
def test_paddle_only(monkeypatch, response, warning):
    monkeypatch.setattr("galpi.backend.ocr._infer", lambda *_: response)
    monkeypatch.setattr(ScanBudget, "_run", lambda *_: pytest.fail("unexpected external OCR"))
    result = structured("scan.png", image("PNG"))
    assert not result["blocks"]
    assert warning in result["warnings"]


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP", "TIFF"])
def test_upload_decoder_scope_before_ocr(monkeypatch, fmt):
    from galpi.backend import ocr
    buf = io.BytesIO()
    Image.new("RGB", (12, 10)).save(buf, format=fmt)
    calls = []
    monkeypatch.setattr(ocr, "_infer", lambda raster, _: calls.append(raster))
    if fmt == "TIFF":
        Image.init()
        def unexpected(*args):
            pytest.fail("unsupported decoder invoked")
        monkeypatch.setitem(Image.OPEN, fmt, (unexpected, Image.OPEN[fmt][1]))
    data = buf.getvalue()
    result = structured("sample." + ("png" if fmt == "TIFF" else fmt.lower()), data)
    if fmt == "TIFF":
        assert result["status"] == "failed"
        warnings = set()
        assert ScanBudget().read(data, warnings) == ""
        assert warnings == {"ocr_failed"} and not calls
    else:
        assert result["status"] == "visual"
        assert len(calls) == 1 and calls[0].startswith(b"\x89PNG")


@pytest.mark.parametrize("response,status,reason",[
    (None,503,"ocr_unavailable"),([False,[],False],422,"ocr_empty"),
    ([False,[["텍스트",None]],False],200,"ocr_text"),
])
def test_ocr_page_status_is_not_cell_count(monkeypatch,response,status,reason):
    from galpi.backend import ocr
    from galpi import ops_log
    monkeypatch.setattr(ocr,"_infer",lambda *_:response)
    events=[]
    token=ops_log.current.set((None,"fixture"))
    monkeypatch.setattr(ops_log,"emit",lambda event,**kw:events.append(kw))
    try:
        text=ocr.ScanBudget().read(image("PNG"),{"ocr_unavailable"})
    finally:
        ops_log.current.reset(token)
    assert events[0]["status"]==status
    assert events[0]["data"]==dict(pages=1,count=len(text),termination=reason)
    assert ops_log.diagnostics("ocr.read",events[0]["data"])=={"termination":reason}
