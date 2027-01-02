"""Synthetic browser-worker requests. No public samples or server process required."""
from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from . import local_document as local, pictures
from .fixtures import line, package


@pytest.fixture
def source():
    raw = package(line("이전 문서의 제목", 1) + line("문서에서 지난달에 확인하여 보관 중인 자료입니다."))
    try:
        yield raw
    finally:
        local.dispatch("release", "{}")


def call(op, **kw):
    return json.loads(local.dispatch(op, json.dumps(kw, ensure_ascii=False)))


def test_browser_source_and_scratch_lifetime(source):
    handle = json.loads(local.open_source(source))["handle"]
    assert handle.startswith("local-")
    scan = call("template-scan", handle=handle)
    assert call("template-front", handle=handle)["sha256"] == scan["sha256"]
    request = dict(handle=handle, sha256=scan["sha256"], page=0)
    assert call("template-preview", **{**request, "sha256":"0"*64})["status"] == 409
    assert local._job is None
    preview = Path(call("template-preview", **request)["root"])
    assert (preview/"input.hwpx").is_file() and len(json.loads((preview/"positions.json").read_bytes())) == 2
    local.clear_job()
    assert not preview.exists()
    assert json.loads(local.open_source(source))["handle"] != handle
    assert call("template-scan", handle=handle)["status"] == 409
    assert call("release") == {}
    assert local._source is None


def test_browser_trials_and_filled_copy(source):
    handle = json.loads(local.open_source(source))["handle"]
    plan = call("template-suggest", handle=handle, press=True)
    assert plan["slots"] == {"P0_0":"제목", "P0_1":"본문"}
    mapping = dict(handle=handle, sha256=plan["scan"]["sha256"], slots=plan["slots"],
                   fitPlacement=True, labFlow=True, labArt=True, labTrim=True)
    texts = call("texts", mapping=mapping, press=True)
    review = call("template-check", mapping=mapping, press=True)
    assert "reflowed" in review["review"]
    root = Path(review["root"])
    cases = json.loads((root/"cases.json").read_bytes())
    assert len(cases) == len(texts) == 3
    for i, case in enumerate(cases):
        assert case["name"] == texts[i][0]
        assert (root/f"{i}.hwpx").is_file()
    filled = call("fill", mapping=mapping, text="## 시험 제목\n\n새 문구를 넣습니다.")
    assert not root.exists()
    with ZipFile(BytesIO(b64decode(filled["file"]))) as z:
        xml = z.read("Contents/section0.xml").decode()
    assert "시험 제목" in xml and "새 문구" in xml and "지난달" not in xml
    assert call("fill", mapping=mapping, text="가상 원고", inputs={"초과": "연결되지 않음"})["status"] == 422


def test_browser_input_limits_and_failed_open_clear_previous_source(source):
    handle = json.loads(local.open_source(source))["handle"]
    assert json.loads(local.dispatch("template-scan", " "*(2*1024**2+1)))["status"] == 413
    assert json.loads(local.open_source(bytes.fromhex("d0cf11e0")))["detail"] == "lab_hwp"
    assert call("template-scan", handle=handle)["status"] == 409
    error = json.loads(local.open_source(b"confidential bytes"))
    assert error == {"status":422, "detail":"editor_template"}


def test_browser_no_native_vector_conversion(source, monkeypatch):
    monkeypatch.setattr(pictures, "vector", lambda _: pytest.fail("server-only converter invoked"))
    picture = ('<p><run><pic><img binaryItemIDRef="x"/><imgClip left="0" top="0" right="60" '
               'bottom="60"/><imgDim dimwidth="60" dimheight="60"/></pic></run></p>')
    raw = package(line("이전 제목", 1) + picture, other={"BinData/x.wmf": b"private-layer"},
                  manifest='<item id="x" href="BinData/x.wmf" media-type="image/wmf"/>')
    details = json.loads(local.open_source(raw))
    assert details["unconvertedVectors"] == 1
    scan = call("template-scan", handle=details["handle"])
    assert scan["vectors"]
    mapping = dict(handle=details["handle"], sha256=scan["sha256"], slots={"P0_0":"제목"})
    filled = call("fill", mapping=mapping, text="## 새로운 제목")
    assert filled["info"]["omittedPictures"] == 1
    with ZipFile(BytesIO(b64decode(filled["file"]))) as z:
        assert all(b"private-layer" not in z.read(name) for name in z.namelist())


def test_worker_bundle_reproducible_without_server_or_files(monkeypatch, tmp_path):
    from hashlib import sha256
    from . import bundle

    raw = bundle.archive()
    assert raw == bundle.archive()
    with ZipFile(BytesIO(raw)) as z:
        assert "scripts/form_lab/local_document.py" in z.namelist()
        assert "scripts/form_lab/server.py" not in z.namelist()
        assert [k for k in z.namelist() if not k.endswith(".py")] == ["galpi/onedit/blank-1.8.0.hwpx"]
        for name in z.namelist():
            if name.endswith(".py"):
                code = z.read(name)
                assert b"subprocess" not in code and b"urlopen" not in code and b"psycopg" not in code
    monkeypatch.setattr(bundle, "VENDOR", tmp_path)
    monkeypatch.setattr(bundle, "urlopen", lambda *a, **k: pytest.fail("unexpected download"))
    pin = sha256(b"known").hexdigest()
    with pytest.raises(SystemExit):
        bundle.verified("lib", pin, False)
    path = tmp_path/"lib"
    path.write_bytes(b"changed")
    with pytest.raises(SystemExit):
        bundle.verified("lib", pin, True)
    path.write_bytes(b"known")
    assert bundle.verified("lib", pin, False) == path


def test_oversized_body_can_only_use_a_bounded_prefix(monkeypatch):
    from galpi.onedit import layout_map

    monkeypatch.setattr(layout_map, "SECTION_BUDGET", 4096)
    raw = package(line("문서 제목", 1) + line("업무 자료입니다.") + line("뒷부분"*2000))
    opened = json.loads(local.open_source(raw))
    assert opened["frontOnly"]
    handle = opened["handle"]
    try:
        assert call("template-scan", handle=handle)["status"] == 413
        options = call("template-front", handle=handle)
        stamp = options["sha256"]
        assert call("template-preview", handle=handle, sha256=stamp, page=0)["status"] == 413
        scan = call("template-scan", handle=handle, through=2)
        assert len(scan["items"]) == 2
        mapping = dict(handle=handle, sha256=stamp, through=2, slots={"P0_0":"제목"})
        copy = call("fill", mapping=mapping, text="## 다음 제목")
        with ZipFile(BytesIO(b64decode(copy["file"]))) as z:
            xml = z.read("Contents/section0.xml").decode()
            assert "다음 제목" in xml and "뒷부분" not in xml
    finally:
        local.dispatch("release", "{}")


def test_vector_exchange_is_scoped_and_validates_each_replacement(source):
    from base64 import b64encode
    from PIL import Image, PngImagePlugin
    from .test_pictures import sample

    for edges in [(30,), (60,30)]:
        denied = json.loads(local.open_source(sample(*edges)))
        assert not denied["choices"]
    original = sample(60,60)
    details = json.loads(local.open_source(original))
    assert details["choices"] == ["BinData/x.wmf"]
    kw = dict(handle=details["handle"], name=details["choices"][0])
    assert call("replace", png="AAAA", **kw)["status"] == 422
    image = Image.new("RGBA", (16, 10), (230, 140, 100, 0))
    meta = PngImagePlugin.PngInfo()
    meta.add_text("author", "private-metadata")
    data = BytesIO()
    image.save(data, "PNG", pnginfo=meta)
    changed = call("replace", png=b64encode(data.getvalue()).decode(), **kw)
    assert changed["handle"] != details["handle"] and not changed.get("choices")
    with ZipFile(BytesIO(local._source[1])) as z:
        assert "BinData/x.wmf" not in z.namelist()
        png = z.read("BinData/x-lab.png")
        assert b"private-metadata" not in png
        assert Image.open(BytesIO(png)).getpixel((0,0)) == (0,0,0,0)


def test_jpeg_pixels_bound_to_bytes_size_and_worker(source):
    from hashlib import sha256
    from PIL import Image
    from galpi.onedit import share_form

    local.open_source(source)
    image = Image.new("RGB", (4,5))
    local._pixels[sha256(b"one").digest()] = image
    assert local.decoded(b"one", (4,5)) is image
    assert local.decoded(b"one", (5,4)) is None
    assert local.decoded(b"other", (4,5)) is None
    assert call("template-scan", handle="stale")["status"] == 409
    assert share_form.jpeg_decoder.get() is None
    local.open_source(source)
    assert not local._pixels


def test_rotated_or_ambiguous_jpeg_never_uses_screen_orientation():
    from PIL import Image
    for rotation in (1, 2, 6, 8):
        meta = Image.Exif()
        meta[274] = rotation
        raw = BytesIO()
        Image.new("RGB", (8, 8)).save(raw, "JPEG", exif=meta)
        with Image.open(raw) as image:
            assert local.upright(image) == (rotation == 1)
            image.applist.extend(image.applist.copy())
            assert not local.upright(image)


def test_emf_allows_local_replacement_after_decode_failure(source):
    from base64 import b64encode
    from PIL import Image

    name = "BinData/x.emf"
    raw = package(
        '<p><run><pic><img binaryItemIDRef="x"/><imgClip left="0" top="0" right="60" bottom="60"/>'
        '<imgDim dimwidth="60" dimheight="60"/></pic></run></p>',
        other={name: b"private-layer"},
        manifest='<item id="x" href="BinData/x.emf" media-type="image/emf"/>')
    opened = json.loads(local.open_source(raw))
    assert opened["choices"] == [name]
    kw = dict(handle=opened["handle"], name=name)
    data = BytesIO()
    Image.new("RGB", (60, 60), "blue").save(data, "PNG")
    reply = call("replace", png=b64encode(data.getvalue()).decode(), **kw)
    assert reply["handle"] != opened["handle"] and not reply.get("unconvertedVectors")
    with ZipFile(BytesIO(local._source[1])) as z:
        assert name not in z.namelist() and "BinData/x-lab.png" in z.namelist()


def test_auto_vectors_only_visible_complete_images_and_fallback(source, monkeypatch):
    import asyncio
    import sys
    from types import SimpleNamespace
    from PIL import Image
    from .test_pictures import sample

    monkeypatch.setitem(sys.modules, "pyodide.ffi", SimpleNamespace(to_js=bytes))
    calls = []
    output = BytesIO()
    Image.new("RGB", (64, 64), "blue").save(output, "PNG")

    async def render(data, fmt):
        calls.append((data, fmt))
        return SimpleNamespace(byteLength=output.tell(), to_py=output.getvalue)

    for edges in [(61,), (60, 30)]:
        opened = local.open_source(sample(*edges))
        assert asyncio.run(local.convert_artwork(opened, render)) == opened
    assert not calls
    opened = local.open_source(sample(60, 60))
    original = local._source

    async def broken(*args):
        raise ValueError

    assert asyncio.run(local.convert_artwork(opened, broken)) == opened
    assert local._source is original
    reply = json.loads(asyncio.run(local.convert_artwork(opened, render)))
    assert calls == [(b"private-layer", "wmf")]
    assert reply["converted"] == 1 and not reply["unconvertedVectors"]
    assert local._source[2] != original[2]
    with ZipFile(BytesIO(local._source[1])) as z:
        assert "BinData/x.wmf" not in z.namelist()
        assert "BinData/x-lab.png" in z.namelist()

    # Inward rounding discards the hidden half before the working copy exists.
    opened = local.open_source(sample(30))
    reply = json.loads(asyncio.run(local.convert_artwork(opened, render)))
    assert reply["converted"] == 1
    with ZipFile(BytesIO(local._source[1])) as z:
        image = Image.open(BytesIO(z.read("BinData/x-lab.png")))
        assert image.size == (32, 64)
        assert b'right="60"' in z.read("Contents/section0.xml")


def test_large_pictures_skipped_before_read_and_restored_individually(source, monkeypatch):
    def pic(key, w=30000, h=20000):
        return f'<pic><sz width="{w}" height="{h}"/><img binaryItemIDRef="{key}"/></pic>'

    keys = ["logo", "header", "shared", "chart", "photo"]
    body = (line("문서", controls=pic("logo", 40000, 6400) + pic("shared", 6000, 3000))
            + line("본문", controls="<header>"+pic("header")+"</header>")
            + line("붙임 1", controls=pic("shared")+pic("chart")+pic("chart")+pic("photo")))
    raw = package(body, manifest="".join(
        f'<item id="{k}" href="BinData/{k}.wmf" media-type="image/wmf"/>' for k in keys),
        other={f"BinData/{k}.wmf": k.encode() for k in keys})
    orig = ZipFile.open
    reads = []

    def observe(self, item, mode="r", *args, **kw):
        if mode == "r":
            reads.append(getattr(item, "filename", item))
        return orig(self, item, mode, *args, **kw)

    monkeypatch.setattr(ZipFile, "open", observe)
    default = json.loads(local.open_source(raw))
    assert default["unconvertedVectors"] == 3
    assert [(p["count"], p["kept"]) for p in default["pictures"]] == [(1, True), (2, True), (2, False), (1, False)]
    assert all(p["label"].startswith("붙임 3문단") for p in default["pictures"][2:])
    assert not {"BinData/chart.wmf", "BinData/photo.wmf"}.intersection(reads)
    restored = json.loads(local.open_source(raw, "[0,1,3]"))
    assert restored["handle"] != default["handle"]
    assert restored["unconvertedVectors"] == 4
    assert restored["pictures"][3]["kept"]
    assert json.loads(local.open_source(raw, "[4]"))["status"] == 422
    assert local._source[0] == restored["handle"]
    with ZipFile(BytesIO(local._source[1])) as z:
        assert z.read("BinData/photo.wmf") == b"photo"
        assert "BinData/chart.wmf" not in z.namelist()
        assert z.read("Contents/section0.xml") == ("<section>"+body+"</section>").encode()
    assert json.loads(local.open_source(raw, "[0,1]"))["pictures"] == default["pictures"]


def test_wide_body_capture_in_opening_table_is_not_a_masthead(source):
    data = package('<p><tbl><pic><sz width="42000" height="9500"/>'
                   '<img binaryItemIDRef="x"/></pic></tbl></p>',
                   manifest='<item id="x" href="BinData/x.png" media-type="image/png"/>',
                   other={"BinData/x.png": b"old document text"})
    assert not json.loads(local.open_source(data))["pictures"][0]["kept"]
    with ZipFile(BytesIO(local._source[1])) as z:
        assert "BinData/x.png" not in z.namelist()


def test_gallery_only_displays_visible_pixels_and_releases_original(source, monkeypatch):
    import asyncio
    import sys
    from types import SimpleNamespace
    from PIL import Image

    monkeypatch.setitem(sys.modules, "pyodide.ffi", SimpleNamespace(to_js=bytes))
    png = BytesIO()
    image = Image.new("RGB", (800, 500), "red")
    image.paste("blue", (0, 0, 400, 500))
    image.save(png, "PNG")

    def load(*edges):
        pics = "".join('<pic><sz width="30000" height="12000"/><img binaryItemIDRef="x"/>'
                       f'<imgClip left="0" top="0" right="{edge}" bottom="500"/>'
                       '<imgDim dimwidth="800" dimheight="500"/></pic>' for edge in edges)
        raw = package(f"<p>{pics}</p>", other={"BinData/x.png":png.getvalue()},
                      manifest='<item id="x" href="BinData/x.png" media-type="image/png"/>')
        assert json.loads(local.open_source(raw))["pictures"]

    def preview(large=False):
        return asyncio.run(local.preview_picture(0, large, None, None))

    load(400)
    original = local._source
    for large, size in [(False,(384,480)), (True,(400,500))]:
        with Image.open(BytesIO(b64decode(preview(large).split(",")[1]))) as view:
            assert view.size == size
            assert view.getcolors() == [(size[0]*size[1], (0,0,255))]
    assert local._source is original
    load(400, 800)
    assert not preview()
    load(1000)
    assert not preview()
    local.dispatch("release", "{}")
    assert local._gallery is None


def test_only_selected_pixels_follow_the_scope_not_attachment_text(source):
    from PIL import Image
    from lxml import etree
    from galpi.onedit import raster

    def pic(key, width, height, right=80):
        return (f'<pic><sz width="{width}" height="{height}"/><img binaryItemIDRef="{key}"/>'
                f'<imgClip left="0" top="0" right="{right}" bottom="40"/>'
                '<imgDim dimwidth="80" dimheight="40"/><shapeComment>private.png</shapeComment></pic>')

    image = Image.new("RGB", (80,40), "red")
    image.paste("blue", (0,0,40,40))
    keys = ["mark", "chart", "other"]
    body = (line("", controls=pic("mark",7000,3000)) + line("기존 문서 제목", 1)
            + line("이전 문서에 넣은 본문입니다. 이 부분을 새 내용으로 교체합니다.")
            + line("붙임 1 비공개 010-1234-5678", controls=pic("chart",30000,18000,40))
            + line("이전 담당자", controls=pic("chart",30000,18000,40)+pic("other",30000,18000)))
    raw = package(body, manifest="".join(
        f'<item id="{k}" href="BinData/{k}.png" media-type="image/png"/>' for k in keys),
        other={f"BinData/{k}.png":raster.png(image if k=="chart" else Image.new("RGB",(80,40),"green")) for k in keys})
    opened = json.loads(local.open_source(raw))
    assert [p["recommended"] for p in opened["pictures"]] == [True, False, False]
    opened = json.loads(local.open_source(raw, "[0,1]"))
    h,_,stamp=local._source
    mapping=dict(handle=h, sha256=stamp, through=3, slots={"P0_1":"제목","P0_2":"본문"})
    result=call("fill", mapping=mapping, text="## 새 제목\n새로운 본문")
    assert "file" in result, result
    with ZipFile(BytesIO(b64decode(result["file"]))) as z:
        for name in z.namelist():
            data=z.read(name)
            assert all(x.encode() not in data for x in ("010-1234-5678","이전 담당자","private.png","붙임 1"))
        section=etree.fromstring(z.read("Contents/section0.xml"))
        assert len(list(section.iter("{*}pic"))) == 2
        assert section[-1].get("pageBreak") == "0"
        images=[Image.open(BytesIO(z.read(n))) for n in z.namelist() if n.startswith("BinData/")]
        assert len(images)==2
        assert any(i.size==(40,40) and i.getcolors()==[(1600,(0,0,255))] for i in images)

    mapping["labAppendPage"] = True
    result = call("fill", mapping=mapping, text="## 새 제목\n새로운 본문")
    with ZipFile(BytesIO(b64decode(result["file"]))) as z:
        section = etree.fromstring(z.read("Contents/section0.xml"))
        assert section[-1].get("pageBreak") == "1"
        assert not "".join(section[-1].itertext()).strip()
        assert len(list(section.iter("{*}pic"))) == 2


def test_compound_logo_in_top_table_is_suggested(source):
    data = package('<p><tbl><pic><sz width="28000" height="8500"/>'
                   '<img binaryItemIDRef="x"/></pic><pic><sz width="4000" height="1500"/>'
                   '<img binaryItemIDRef="y"/></pic></tbl></p>',
                   manifest=''.join(f'<item id="{i}" href="BinData/{i}.png" media-type="image/png"/>'
                                    for i in ("x", "y")),
                   other={"BinData/x.png": b"logo", "BinData/y.png": b"mark"})
    assert [p["kept"] for p in json.loads(local.open_source(data))["pictures"]] == [True, True]


def test_automatic_copy_without_gallery_removes_previous_entries(source):
    from .test_analysis import table

    raw = package(table(("주관부처/부서", "이전부서", "협조기관", "이전기관"))
                  + line("담당 010-1234-5678")
                  + table(("회계", "사업명", "‘26", "‘27"), ("일반", "이전사업", "100", "200")))
    handle = json.loads(local.open_source(raw))["handle"]
    plan = call("template-suggest", handle=handle)
    mapping = dict(handle=handle, sha256=plan["scan"]["sha256"], slots=plan["slots"],
                   clearOtherText=plan.get("clearOtherText", False))
    filled = call("fill", mapping=mapping, text="가상 자료", inputs={"주관부처/부서": "새부서", "협조기관": "새기관"})
    with ZipFile(BytesIO(b64decode(filled["file"]))) as z:
        xml = z.read("Contents/section0.xml").decode()
    assert xml.count("<tbl") == 2 and "협조기관" in xml and "사업명" in xml
    assert "이전" not in xml and "010-1234" not in xml


def test_inconsistent_clips_cannot_restore_a_private_scan(source):
    controls = "".join(
        f'<pic><sz width="40000" height="2000"/><imgClip left="0" top="{top}" right="40000" bottom="{top+2000}"/>'
        '<imgDim dimwidth="40000" dimheight="60000"/><img binaryItemIDRef="x"/></pic>'
        for top in (0, 36000))
    data = package(line("제목", controls=controls) + line("이전 문서의 본문입니다."),
                   manifest='<item id="x" href="BinData/x.png" media-type="image/png"/>',
                   other={"BinData/x.png": b"private page"})
    item, = json.loads(local.open_source(data))["pictures"]
    assert not item["safe"] and not item["recommended"] and not item["kept"]
    with ZipFile(BytesIO(local._source[1])) as z:
        assert "BinData/x.png" not in z.namelist()
        assert b"imgClip" not in z.read("Contents/section0.xml")
    from galpi.onedit import share_form
    assert not share_form.protect_pictures(local._source[1])[1].get("omittedPictures")
    assert json.loads(local.open_source(data, "[0]"))["status"] == 422


def test_recommended_logo_after_prefix_matches_explicit_selection(source):
    from lxml import etree
    from PIL import Image
    from galpi.onedit import raster

    logo = '<pic><sz width="9000" height="3100"/><img binaryItemIDRef="logo"/></pic>'
    raw = package(line("기존 제목", 1) + line("이전 사본에 쓰던 본문입니다.")
                  + line("이전 연락처 010-1111-2222", controls=logo),
                  manifest='<item id="logo" href="BinData/logo.png" media-type="image/png"/>',
                  other={"BinData/logo.png": raster.png(Image.new("RGB", (90, 31), "blue"))})
    for keep, count in ((None, 1), ("[0]", 1), ("[]", 0)):
        opened = json.loads(local.open_source(raw, keep))
        assert opened["pictures"][0]["recommended"]
        h, _, stamp = local._source
        mapping = dict(handle=h, sha256=stamp, through=2, slots={"P0_0":"제목","P0_1":"본문"})
        result = call("fill", mapping=mapping, text="## 새 제목\n새로운 본문")
        with ZipFile(BytesIO(b64decode(result["file"]))) as z:
            xml = z.read("Contents/section0.xml")
            assert b"010-1111" not in xml
            assert len(list(etree.fromstring(xml).iter("{*}pic"))) == count


def test_long_notice_uses_prose_before_annex_unless_whole_selected(source):
    from .test_analysis import table

    rows = (("이전담당자", "이전기관", "월별") for _ in range(70))
    data = package(line("사업 신청 공고", 1)
                   + line("사업 신청을 희망하시는 기관은 다음의 일정과 기준을 확인하여 신청해 주시기 바랍니다.")
                   + table(("담당자", "소속", "구분"), *rows))
    h = json.loads(local.open_source(data))["handle"]
    first = call("template-suggest", handle=h)
    assert first["scan"]["through"] == 2 and set(first["slots"].values()) == {"제목", "본문"}
    whole = call("template-suggest", handle=h, whole=True)
    assert not whole["scan"].get("through") and whole["scan"]["tableCount"] == 1


def test_cleanup_offered_for_body_run_not_table_cells(source):
    from .test_analysis import table

    grid = table(("주관기관", "과거기관", "협조기관", "이전기관"), ("비고", "기존", "내용", "자료"))
    def plan(extra):
        h = json.loads(local.open_source(package(grid + extra)))["handle"]
        return call("template-suggest", handle=h)

    assert not plan("").get("labTrim")
    assert plan(line("지난번 본문") * 3)["labTrim"]


def test_only_empty_trailing_page_break_is_trimmed():
    from lxml import etree
    from .flow import trim_cleared_breaks

    for fragment in ("<t>유지</t>", "<pic/>", "<fieldBegin/>", "<t/>"):
        root = etree.fromstring(f'<sec><p/><p pageBreak="1"><run>{fragment}</run></p></sec>')
        trim_cleared_breaks(root, [])
        assert len(root) == 2
        trim_cleared_breaks(root, [root[-1]])
        assert len(root) == (1 if fragment == "<t/>" else 2)


def test_skip_cleanup_across_field_boundaries():
    from lxml import etree
    from .flow import trim_cleared_breaks

    begin, end = '<fieldBegin id="a"/>', '<fieldEnd beginIDRef="a"/>'
    for closed in (False, True):
        root = etree.fromstring(f'<sec><p>{begin}{end if closed else ""}</p><p/><p/>'
                                f'<p pageBreak="1">{"" if closed else end}</p></sec>')
        trim_cleared_breaks(root, [root[1], root[2]])
        assert len(root) == (3 if closed else 4)
        assert root[-1].get("pageBreak") == "1"


def test_offline_archive_starts_and_bounds_xml(tmp_path):
    import subprocess
    import sys
    from . import bundle

    # -I keeps the checkout off sys.path. Only the shipped modules may satisfy imports.
    with ZipFile(BytesIO(bundle.archive())) as z:
        z.extractall(tmp_path)
    subprocess.run([sys.executable, "-I", "-c", """
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from scripts.form_lab.local_document import open_source
from galpi.onedit.template_xml import parse_xml
assert json.loads(open_source(Path(sys.argv[1]).read_bytes()))["handle"]
for data in (b"<!DOCTYPE x><x/>", b"<x>" * 82 + b"</x>" * 82, b"<x>\\0</x>"):
    try:
        parse_xml(data)
    except ValueError:
        continue
    raise AssertionError("invalid XML accepted")
""", str(Path(__file__).resolve().parent / "examples/plan.hwpx")], cwd=tmp_path, check=True)


def test_offline_archive_rejects_missing_dependency(monkeypatch):
    from . import bundle

    monkeypatch.setattr(bundle, "MODULES", [m for m in bundle.MODULES if m != "template_xml"])
    with pytest.raises(ValueError, match=r"Missing form dependency: .*template_xml\.py"):
        bundle.archive()


def test_worker_preserves_tabs_in_values_and_existing_controls(source):
    from galpi.onedit.layout_map import paragraph_text
    from .fixtures import section

    original = package(line("기존\t탭<tab width=\"1728\" leader=\"3\" type=\"2\"/>뒤\t끝", 1,
                            attrs='paraPrIDRef="5"') + line("교체할 문구", 1))
    handle = json.loads(local.open_source(original))["handle"]
    mapping = dict(handle=handle, sha256=call("template-scan", handle=handle)["sha256"],
                   slots={"P0_1": "본문"})
    value = "\tA\t\tB &amp; <문구>\t\n금액 1,234,567,890,123원(34.5%)\t"
    filled = call("fill", mapping=mapping, text=value, inputs={"본문": value})
    raw = b64decode(filled["file"])
    root = section(raw)
    prior, first, second = root.findall("p")
    assert paragraph_text(prior) == "기존\t탭\t뒤\t끝"
    assert prior.get("paraPrIDRef") == "5"
    assert prior.findall(".//tab")[1].attrib == dict(width="1728", leader="3", type="2")
    assert "\n".join(map(paragraph_text, (first, second))) == value
    assert all(p.find("run").get("charPrIDRef") == "1" for p in (first, second))
    assert len(list(root.iter("tab"))) == 8 and "\t" not in "".join(root.itertext())
    with ZipFile(BytesIO(original)) as a, ZipFile(BytesIO(raw)) as b:
        assert a.read("Contents/header.xml") == b.read("Contents/header.xml")


def test_placeholder_tabs_roundtrip_and_literal_backslash():
    from galpi.onedit.layout_map import paragraph_text
    from galpi.onedit.template_fill import render
    from .fixtures import section

    value = "가\t\t나 & <다> \\t 50%)"
    raw = package(line("{{내용}}") + line("그대로  두기"))
    first, _ = render(raw, "", inputs={"내용": value})
    root = section(first)
    assert [paragraph_text(p) for p in root.findall("p")] == [value, "그대로  두기"]
    again, _ = render(first, "", slots={"P0_1": "내용"}, inputs={"내용":"교체"})
    assert paragraph_text(section(again)[0]) == value
    assert len(list(section(again).iter("tab"))) == 2
