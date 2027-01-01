"""Synthetic HWPX containers only. Do not embed a real agency's source here."""
from io import BytesIO
from zipfile import ZipFile

from fastapi import HTTPException
from lxml import etree
from PIL import Image, PngImagePlugin
import pytest

from galpi.onedit import skill_form, share_form, template_fill


def package(*, link="PrivateLogo", embedded="1", tail="", header="", metadata=""):
    # Real templates may have a JPEG inside a PNG-named part.
    logo, photo = BytesIO(), BytesIO()
    image = Image.new("RGB", (30, 20), "white")
    image.paste("red", (4, 7, 14, 12))
    image.save(logo, "JPEG", exif=b"Exif\x00\x00Private Camera")
    notes = PngImagePlugin.PngInfo()
    notes.add_text("Creator", "Private photographer")
    image.save(photo, "PNG", pnginfo=notes)
    bio = BytesIO()
    with ZipFile(bio, "w") as z:
        z.writestr("mimetype", b"application/hwp+zip")
        z.writestr("Contents/header.xml", f'<head><img binaryItemIDRef="PrivateLogo"/>{header}</head>')
        z.writestr("Contents/section0.xml", f"""<section>
          <p><run><t>Private body<lineBreak/>Private second line</t></run></p>
          <p><run><t>표기<fwSpace/>유지{tail}</t></run></p>
          <p><run><container href="https://example.org/PrivateGroup">
            <pic name="Private name" href="https://example.org/Private">
            <img binaryItemIDRef="{link}" name="Private image"/><metaTag>Private notes</metaTag>
            <shapeComment>Private caption</shapeComment>
          </pic></container><subList metatag="Private label"/></run></p>
          <p><run><pic><img binaryItemIDRef="PrivatePhoto"/></pic></run></p></section>""")
        z.writestr("settings.xml", '<settings><config-item-set><config-item name="device">Private printer'
                   '</config-item></config-item-set></settings>')
        z.writestr("META-INF/container.xml", '<container><rootfile full-path="Preview/PrvText.txt"/></container>')
        z.writestr("Contents/content.hpf", f"""<package id="Private author" unique-identifier="Private ID">
          <metadata lastModifiedBy="Private"><creator>Private</creator><author>Private</author>
            <publisher>Private</publisher><company>Private</company><meta name="owner">Private</meta>
          {metadata}</metadata><manifest>
          <item id="PrivateLogo" href="BinData/PrivateLogo.PNG" media-type="image/png" isEmbeded="{embedded}"/>
          <item id="PrivatePhoto" href="BinData/PrivatePhoto.png" media-type="image/png"/>
          <item id="PrivateUnused" href="BinData/PrivateUnused.png" media-type="image/png"/>
          </manifest></package>""")
        z.writestr("BinData/PrivatePhoto.png", photo.getvalue())
        z.writestr("BinData/PrivateUnused.png", b"unreferenced private data")
        z.writestr("BinData/PrivateLogo.PNG", logo.getvalue())
        z.writestr("Preview/PrvText.txt", b"Private preview")
    return bio.getvalue()


LAYOUT = {"slots": {"P0_0": "본문"}}


def test_rebinds_only_used_images_and_drops_hidden_metadata_and_old_text():
    raw = package()
    data, mapping, details = share_form.prepare(raw, LAYOUT)
    assert "유지" in details["fixed"] and len(details["images"]) == 2
    assert skill_form.review_copy(data, mapping) == {k:v for k,v in details.items() if k != "meta"}
    filled, result = template_fill.render(data, "# 제목\n\n새 본문", **mapping)
    assert result["filled"] == ["본문"]
    for output in (data, filled):
        with ZipFile(BytesIO(output)) as z, ZipFile(BytesIO(raw)) as source:
            for name in z.namelist():
                assert "Private" not in name and b"Private" not in z.read(name)
            head = etree.fromstring(z.read("Contents/header.xml"))
            body = etree.fromstring(z.read("Contents/section0.xml"))
            assert b"Preview/" not in z.read("META-INF/container.xml")
            assert b"https:" not in z.read("Contents/section0.xml")
            assert [el.get("binaryItemIDRef") for el in body.iter("img")] == ["image2", "image1"]
            assert head.find("img").get("binaryItemIDRef") == "image2"
            manifest = etree.fromstring(z.read("Contents/content.hpf"))
            assert len(list(manifest.iter("item"))) == 2
            for item in manifest.iter("item"):
                entry = item.get("href")
                assert item.get("media-type") == "image/png"
                assert entry == "BinData/" + item.get("id") + ".png"
                old = "PrivatePhoto.png" if item.get("id") == "image1" else "PrivateLogo.PNG"
                original = Image.open(BytesIO(source.read("BinData/" + old)))
                copy = Image.open(BytesIO(z.read(entry)))
                assert copy.format == "PNG" and copy.size == original.size
                assert copy.tobytes() == original.tobytes() and not copy.info


def test_exclusion_blanks_pixels_preserving_references_and_dimensions():
    raw = package()
    original, _, before = share_form.prepare(raw, LAYOUT)
    data, _, after = share_form.prepare(raw, LAYOUT, exclude=[0])
    assert before["meta"]["id"] != after["meta"]["id"]
    assert before["images"][0] != after["images"][0] and before["images"][1] == after["images"][1]
    with ZipFile(BytesIO(data)) as z, ZipFile(BytesIO(original)) as previous:
        for name in previous.namelist():
            if name != "BinData/image1.png":
                assert z.read(name) == previous.read(name)
        image = Image.open(BytesIO(z.read("BinData/image1.png")))
        assert image.mode == "RGBA" and image.size == (1, 1)
        assert set(image.tobytes()) == {0}


def test_invisible_rgb_data_is_removed_but_visible_and_translucent_pixels_survive():
    image = Image.new("RGBA", (3, 1))
    image.putdata([(13, 24, 35, 0), (50, 100, 150, 127), (10, 60, 90, 255)])
    source = BytesIO()
    image.save(source, "PNG")
    clean = Image.open(BytesIO(share_form._image(source.getvalue(), [])))
    assert clean.getpixel((0, 0)) == (0, 0, 0, 0)
    for x in (1, 2):
        assert clean.getpixel((x, 0)) == image.getpixel((x, 0))


def test_empty_bullet_image_in_style_definition_does_not_hide_missing_artwork(tmp_path):
    from galpi.onedit import layout_preview

    raw = package(header='<bullet char="•" useImage="1"><img binaryItemIDRef=""/></bullet>'
                         '<bullet char="○" useImage="1"><img binaryItemIDRef="PrivateLogo"/></bullet>')
    approved, _, details = share_form.prepare(raw, LAYOUT)
    assert len(details["images"]) == 2
    private, _ = template_fill.render(raw, "새 문안", slots={"P0_0": "전체"})
    layout_preview.prepare(raw, tmp_path)
    for data in (private, approved, (tmp_path / "input.hwpx").read_bytes()):
        with ZipFile(BytesIO(data)) as z:
            bullets = etree.fromstring(z.read("Contents/header.xml")).findall("bullet")
        assert bullets[0].get("char") == "•" and bullets[0].get("useImage") == "0"
        assert bullets[0].find("img") is None
        assert bullets[1].get("useImage") == "1" and bullets[1].find("img").get("binaryItemIDRef")
    with ZipFile(BytesIO(raw)) as z:
        assert b'binaryItemIDRef=""' in z.read("Contents/header.xml")
    with pytest.raises(HTTPException):
        share_form.prepare(package(link=""), LAYOUT)
    with pytest.raises(HTTPException):
        share_form.prepare(package(header='<bullet char="•"><img binaryItemIDRef="Missing"/></bullet>'), LAYOUT)
    with pytest.raises(HTTPException):
        share_form.prepare(package(header='<bullet char="•"><img binaryItemIDRef=""><ole/></img></bullet>'), LAYOUT)


def test_custom_style_display_names_are_private_without_changing_style_references():
    styles = """<styles>
        <style id="0" name="바탕글" engName="Normal" paraPrIDRef="0" charPrIDRef="1"/>
        <style id="1" name="Private owner" engName="Private user" paraPrIDRef="2" charPrIDRef="4"
               nextStyleIDRef="0" lockForm="1"/>
        <style id="2" name="개요 1" engName="Private alternate"/>
        </styles>"""
    data, _, _ = share_form.prepare(package(header=styles), LAYOUT)
    with ZipFile(BytesIO(data)) as z:
        header = z.read("Contents/header.xml")
    assert b"Private" not in header
    result = list(etree.fromstring(header).iter("style"))
    assert [(s.get("name"), s.get("engName")) for s in result] == [
        ("바탕글", "Normal"), ("스타일 1", "Style 1"), ("개요 1", "Style 2")]
    for old, new in zip(etree.fromstring(styles), result, strict=True):
        for key in ("name", "engName"):
            del old.attrib[key], new.attrib[key]
        assert old.attrib == new.attrib


def test_custom_numbering_literals_are_reviewable_even_when_not_used_by_any_paragraph():
    header = """<numbering id="7">
        <paraHead>^1.</paraHead><paraHead>^1.^2.</paraHead><paraHead>^N</paraHead>
        <paraHead>[안내 ^1]</paraHead><paraHead>[안내 ^1]</paraHead></numbering>"""
    source = package(header=header)
    data, mapping, review = share_form.prepare(source, LAYOUT)
    assert review["fixed"].count("[안내 ^1]") == 1
    assert "^1." not in review["fixed"] and "^N" not in review["fixed"]
    assert skill_form.review_copy(data, mapping)["fixed"] == review["fixed"]
    filled, _ = template_fill.render(data, "## 제목\n\n새 본문", **mapping)
    for output in (data, filled):
        with ZipFile(BytesIO(output)) as z:
            result = etree.fromstring(z.read("Contents/header.xml"))
        assert result.xpath("//paraHead/text()") == etree.fromstring(header).xpath("//paraHead/text()")


@pytest.mark.parametrize("contact", ["010.0000.0000", "qa＠example.invalid", "０１０‐００００‐００００"])
def test_custom_numbering_contacts_are_blocked_before_consent(contact):
    raw = package(header=f"<numbering><paraHead>{contact} ^1</paraHead></numbering>")
    with pytest.raises(HTTPException) as exc:
        share_form.prepare(raw, LAYOUT)
    assert exc.value.detail == "editor_shared_form_private"


def test_review_covers_format_text_in_package_metadata():
    source = package(metadata="<format>부록 ^1</format><language>ko-KR</language>")
    data, mapping, review = share_form.prepare(source, LAYOUT)
    assert "부록 ^1" in review["fixed"]
    assert skill_form.review_copy(data, mapping)["fixed"] == review["fixed"]
    with pytest.raises(HTTPException) as exc:
        share_form.prepare(package(metadata="<format>０１０.００００.００００</format>"), LAYOUT)
    assert exc.value.detail == "editor_shared_form_private"


def test_numbering_label_obeys_the_review_text_limit(monkeypatch):
    raw = package(header="<numbering><paraHead>공동사업 선정 안내 ^1</paraHead></numbering>")
    monkeypatch.setattr(share_form, "MAX_TEXT", 10)
    with pytest.raises(HTTPException) as exc:
        share_form.prepare(raw, LAYOUT)
    assert exc.value.status_code == 413 and exc.value.detail == "editor_size"


def test_rebuilt_archive_must_fit_the_reader_expansion_budget(monkeypatch):
    original = template_fill.checked_entries
    visits = 0

    def checked(z):
        nonlocal visits
        visits += 1
        if visits == 2:
            # Simulate an image growing after conversion without a large allocation.
            z.getinfo("BinData/image1.png").file_size = 64 * 1024 * 1024
        yield from original(z)

    monkeypatch.setattr(template_fill, "checked_entries", checked)
    with pytest.raises(HTTPException) as exc:
        share_form.prepare(package(), LAYOUT)
    assert visits == 2 and exc.value.detail == "editor_template"


@pytest.mark.parametrize("indices", [[0, 0], [-1], [2], [False], ["0"], 0, None])
def test_exclusions_are_validated(indices):
    with pytest.raises(HTTPException) as exc:
        share_form.prepare(package(), LAYOUT, exclude=indices)
    assert exc.value.status_code == 422


@pytest.mark.parametrize("args", [dict(link="unknown"), dict(embedded="0"),
                                  dict(tail="<hidden/>비공개"), dict(tail="<tab/>contact@example.org")])
def test_missing_or_external_reference_and_unreviewable_tails_fail_closed(args):
    with pytest.raises(HTTPException):
        share_form.prepare(package(**args), LAYOUT)


@pytest.mark.parametrize("text", [
    "<tab/>staff<tab/>@example.org", "<fwSpace/>staff＠example.org",
    "<tab/>010<lineBreak/>1234<tab/>5678", "<tab/>010\u200b1234\u20605678",
])
def test_contact_checks_span_inline_controls_but_allow_redacted_input(text):
    raw = package(tail=text)
    with pytest.raises(HTTPException) as exc:
        share_form.prepare(raw, LAYOUT)
    assert exc.value.detail == "editor_shared_form_private"
    _, _, details = share_form.prepare(raw, {"slots": {"P0_0": "본문", "P0_1": "비우기"}})
    assert not details["fixed"]


def test_image_too_large_for_editor_is_rejected_before_consent():
    image = BytesIO()
    Image.new("1", (5000, 810)).save(image, "PNG")
    for action in (lambda: share_form._image(image.getvalue(), [], for_copy=True),
                   lambda: template_fill.compatible_asset("BinData/a.png", image.getvalue(), [])):
        with pytest.raises(HTTPException) as exc:
            action()
        assert exc.value.detail == "editor_template_pixels"


def _with_cell(*parts, separated=False):
    from tests.galpi.test_projection import package as form
    cells = (["".join(f"<p><run><t>{text}</t></run></p>" for text in parts)] if not separated else
             [f"<p><run><t>{text}</t></run></p>" for text in parts])
    row = "".join(f'<tc><cellAddr rowAddr="0" colAddr="{i}"/><subList>{ps}</subList></tc>'
                  for i, ps in enumerate(cells))
    return form(f"<p><run><t>기존 본문</t></run></p><p><run><tbl><tr>{row}</tr></tbl></run></p>")


@pytest.mark.parametrize("parts", [
    ("010.0000.0000",), ("(010) 0000–0000",), ("연락처 ０１０）００００－００００",),
    ("담당 010-0000-", "0000"), ("010", "0000", "0000"), ("qa@", "example.invalid"),
])
def test_rejects_phone_variants_and_contacts_wrapped_in_one_cell(parts):
    raw = _with_cell(*parts)
    with pytest.raises(HTTPException) as exc:
        share_form.prepare(raw, LAYOUT)
    assert exc.value.detail == "editor_shared_form_private"
    slots = {**LAYOUT["slots"], **{f"P0_{i+2}": "비우기" for i in range(len(parts))}}
    safe, mapping, review = share_form.prepare(raw, dict(slots=slots))
    assert not review["fixed"]
    output, _ = template_fill.render(safe, "## 제목\n\n새 본문", **mapping)
    with ZipFile(BytesIO(output)) as z:
        assert not etree.fromstring(z.read("Contents/section0.xml")).xpath("//tc//t/text()")


def test_never_merges_numbers_from_independent_cells_or_replaced_paragraphs():
    raw = _with_cell("010", "20260101", separated=True)
    assert share_form.prepare(raw, LAYOUT)[2]["fixed"] == "010\n20260101"
    raw = _with_cell("010", "old", "20260101")
    slots = dict(LAYOUT["slots"], P0_3="비우기")
    assert share_form.prepare(raw, dict(slots=slots))[2]["fixed"] == "010\n20260101"
    raw = _with_cell("2010.0000.0000", "2027. 4. 10.", "안내 02-000-0000")
    assert "안내" in share_form.prepare(raw, LAYOUT)[2]["fixed"]


def _click_form():
    from tests.galpi.test_projection import package as form
    return form("""<p><run><ctrl><fieldBegin type="CLICK_HERE" id="7" fieldid="5" editable="1">
      <parameters cnt="3" name="Private label"><integerParam name="Prop">1</integerParam>
      <stringParam name="Private operator" value="Private note">Private details</stringParam>
      <stringParam name="Direction" xml:space="preserve">Private prompt</stringParam></parameters>
      </fieldBegin></ctrl><t>Private value</t><ctrl><fieldEnd beginIDRef="7" fieldid="5"/></ctrl>
      </run></p>""")


def test_input_field_keys_do_not_hide_unreviewed_text():
    raw = _click_form()
    safe, mapping, review = share_form.prepare(raw, LAYOUT)
    assert not review["fixed"]
    filled, _ = template_fill.render(safe, "## 제목\n\n새 본문", **mapping)
    for copy in (safe, filled):
        with ZipFile(BytesIO(copy)) as z:
            data = z.read("Contents/section0.xml")
            assert b"Private" not in data
            doc = etree.fromstring(data)
            assert doc.find(".//parameters").get("cnt") == "3"
            assert doc.find('.//integerParam[@name="Prop"]').text == "1"
            assert doc.find('.//stringParam[@name="Direction"]') is not None
            assert doc.find(".//fieldEnd").get("beginIDRef") == doc.find(".//fieldBegin").get("id")
    assert b"Private" in raw


@pytest.mark.parametrize("unsafe", [
    _click_form(), _with_cell("010.0000.", "0000"), _with_cell("qa@", "example.invalid"),
    package(header="<numbering><paraHead>010.0000.0000 ^1</paraHead></numbering>"),
    package(metadata="<format>qa＠example.invalid</format>"),
    package(metadata="<language>０１０.００００.００００</language>"),
])
def test_previously_approved_copy_requires_review_before_delivery_or_renewal(unsafe, monkeypatch):
    from galpi.backend.store import digest, dump
    from galpi.onedit.policy import fingerprint

    mapping = dict(properties={}, **LAYOUT)

    class Saved:
        payload = unsafe

        def execute(self, *_):
            return self

        def fetchone(self):
            return self.payload, dump(mapping)

        def meta(self):
            stamp = digest(self.payload)
            return dict(sha256=stamp, id=fingerprint([stamp, mapping]))

    db = Saved()
    old = db.meta()
    monkeypatch.setattr(skill_form, "enabled", lambda _: True)
    for action in (lambda: skill_form.read(db, "key", old),
                   lambda: skill_form.save(None, db, None, "key", {"sharedForm": old}, old["id"])):
        with pytest.raises(HTTPException) as exc:
            action()
        assert exc.value.detail == "editor_shared_form_private"
        assert db.payload == unsafe
    db.payload = share_form.prepare(_click_form(), LAYOUT)[0]
    new = db.meta()
    assert skill_form.read(db, "key", new) == (db.payload, mapping)
    def unexpected(*_):
        raise AssertionError("reparsed an unchanged copy")
    monkeypatch.setattr(skill_form, "_xml", unexpected)
    assert skill_form.read(db, "key", new) == (db.payload, mapping)
    db.payload = unsafe
    with pytest.raises(HTTPException) as exc:
        skill_form.read(db, "key", new)
    assert exc.value.detail == skill_form.GONE
