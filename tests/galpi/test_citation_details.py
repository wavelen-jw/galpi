import base64
from hashlib import sha256
import io
from zipfile import ZipFile

from PIL import Image

from galpi.backend.citation_details import slide_details, REL


def test_article_labels_only_use_visible_contiguous_passages():
    from galpi.backend.citation_details import article_labels
    from galpi.backend.runtime import Evidence
    def part(n, body, **extra):
        return dict(n=n, body=body, **extra)
    assert list(article_labels([
        part(1, "제3조에 따라 검토함."), part(2, "제4조의2(시행일) 다음과 같이 정한다."),
        part(3, "① 본문"), part(5, "중간 발췌 누락"), part(6, "제5조"), part(7, "별표 1"),
        part(8, "부칙"), part(9, "제22조", cell={"table":1}), part(10, "다음 표"),
        part(11, "제6조", span=[2, 6, 8]),
    ])) == [None, "제4조의2", "제4조의2", None, "제5조", None, "부칙", None, None, None]
    evidence = Evidence(None, "owner", 1, False, False, "fixture")
    assert evidence.cite("D1", "2", "가상 지침") == "S1"
    evidence.refs[0]["article"] = "제4조의2"
    assert evidence.cite("D1", "2", "가상 지침") == "S1"
    assert evidence.cite("D2", "2", "가상 지침") == "S2"


def test_pptx_order_internal_media_and_selected_slide(tmp_path):
    path = tmp_path / "deck.pptx"
    pic = io.BytesIO()
    Image.new("RGB", (3, 2)).save(pic, "PNG")
    with ZipFile(path, "w") as z:
        z.writestr("ppt/presentation.xml",
                   f'<doc xmlns:r="{REL[1:-1]}"><sldIdLst><id r:id="b"/><id r:id="a"/></sldIdLst></doc>')
        z.writestr("ppt/_rels/presentation.xml.rels",
                   '<rels><r Id="a" Target="slides/slide1.xml"/><r Id="b" Target="slides/slide2.xml"/></rels>')
        for i, mode in enumerate(("Internal", "External"), 1):
            z.writestr(f"ppt/slides/slide{i}.xml", f'<doc xmlns:r="{REL[1:-1]}"><blip r:embed="a"/></doc>')
            z.writestr(f"ppt/slides/_rels/slide{i}.xml.rels",
                       f'<rels><r Id="a" Target="../media/mark.png" TargetMode="{mode}"/></rels>')
        z.writestr("ppt/media/mark.png", pic.getvalue())
    expected = sha256(path.read_bytes()).hexdigest()
    slides = slide_details(path, "file", expected)["slides"]
    assert len(slides) == 1 and slides[0]["page"] == 2
    assert base64.b64decode(slides[0]["data"]) == pic.getvalue()
    assert slide_details(path, "ppt/slides/slide2.xml/0/p", expected) == {"slides": [], "slideNumber": 1}
    assert slide_details(path, "ppt/slides/slide1.xml/0/p", expected)["slides"] == slides
    # A readable ZIP from a different revision must not supply the preview.
    with ZipFile(path, "a") as z:
        z.writestr("revision", "changed")
    assert slide_details(path, "file", expected) == {"slides": []}
    path.unlink()
    assert slide_details(path, "file", expected) == {"slides": []}
