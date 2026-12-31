"""Synthetic privacy and resource checks. Do not add real user attachments."""
from io import BytesIO
from zipfile import ZipFile

from PIL import Image
import pytest

from scripts.form_lab import pictures
from galpi.onedit.share_form import protect_pictures
from .fixtures import package


def sample(*edges):
    def pic(right):
        return ('<pic><img binaryItemIDRef="x"/><imgClip left="0" top="0" '
                f'right="{right}" bottom="60"/><imgDim dimwidth="60" dimheight="60"/></pic>')
    return package("<p><run>"+"".join(map(pic,edges))+"</run></p>",
                   other={"BinData/x.wmf":b"private-layer"},
                   manifest='<item id="x" href="BinData/x.wmf" media-type="image/wmf"/>')


def test_ambiguous_or_cropped_metafile_never_rendered(monkeypatch):
    monkeypatch.setattr(pictures,"vector",lambda _:pytest.fail("unconfirmed view"))
    for edges in [(30,), (60,30), (61,), (0,)]:
        src=sample(*edges)
        assert pictures.normalize(src)==(src,{})
        protected,info=protect_pictures(src)
        assert info["omittedPictures"]==1
        with ZipFile(BytesIO(protected)) as z:
            assert not any(name.endswith(".wmf") for name in z.namelist())


def test_repeated_picture_converted_once_and_original_removed(monkeypatch):
    calls=[]
    def convert(data):
        calls.append(data)
        buf=BytesIO()
        Image.new("RGB",(10,10),"red").save(buf,format="PNG")
        return buf.getvalue()
    monkeypatch.setattr(pictures,"vector",convert)
    src=sample(60,60)
    result,info=pictures.normalize(src)
    assert calls==[b"private-layer"] and info=={"converted":1,"reduced":0}
    clean,details=protect_pictures(result)
    assert not details["omittedPictures"]
    for data in (result,clean):
        with ZipFile(BytesIO(data)) as z:
            assert not any(name.endswith(".wmf") for name in z.namelist())
            assert all(b"private-layer" not in z.read(name) for name in z.namelist())


def test_converter_unavailable_fails_closed(monkeypatch):
    def unavailable(_):
        raise OSError
    monkeypatch.setattr(pictures,"vector",unavailable)
    src=sample(60)
    output,details=pictures.normalize(src)
    assert not details
    assert protect_pictures(output)[1]["omittedPictures"]==1


def test_streamed_bitmap_preserves_orientation_and_band_boundary():
    buf=BytesIO()
    im=Image.new("RGB",(2101,159),"red")
    im.paste("blue",(0,95,2101,159))
    im.save(buf,"BMP")
    archive=BytesIO()
    with ZipFile(archive,"w") as z:
        z.writestr("picture.bmp",buf.getvalue())
    with ZipFile(archive) as z:
        data=pictures.bitmap(z,z.getinfo("picture.bmp"))
    with Image.open(BytesIO(data)) as png:
        assert png.size==(1051,80)
        assert png.getpixel((50,0))==(255,0,0) and png.getpixel((50,79))==(0,0,255)
        assert all(png.getpixel((x,y))!=(0,0,0) for x in (0,1050) for y in range(80))


def test_skip_shell_thumbnail_and_drop_private_export_history(tmp_path):
    from galpi.onedit.layout_preview import prepare
    path="META-INF/onai-hancom-export.json"
    raw=package("<p><run><t>본문</t></run></p>", other={path:b"history","Preview/PrvImage.png":b"bad"})
    data,_=pictures.normalize(raw)
    prepare(data,tmp_path,omit_thumbnail=True)
    with ZipFile(tmp_path/"input.hwpx") as z:
        assert path not in z.namelist() and "Preview/PrvImage.png" not in z.namelist()
        assert "본문" in z.read("Contents/section0.xml").decode()


def test_fallback_font_list_keeps_id_and_single_face():
    src=package("<p/>",refs=r'<font id="2" face="글꼴 A\,글꼴 B"/><font id="3" face="글꼴 C"/><font id="4" face=" 글꼴 D "/>')
    out,info=pictures.normalize(src)
    assert info["singleFace"]
    with ZipFile(BytesIO(out)) as z:
        xml=z.read("Contents/header.xml").decode()
        assert 'id="2" face="글꼴 A"' in xml and 'id="3" face="글꼴 C"' in xml
        assert 'id="4" face="글꼴 D"' in xml
