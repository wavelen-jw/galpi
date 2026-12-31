"""Multi-page form regression using only the local practice form and a synthetic logo."""
from base64 import b64decode
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile, ZipInfo

from lxml import etree as et
from PIL import Image

from galpi.onedit import raster
from galpi.onedit.agent_body import _insert_picture
from scripts.form_lab import local_document as local

PLAN = Path(__file__).resolve().parents[2] / "scripts/form_lab/examples/plan.hwpx"
SECTION = "Contents/section0.xml"
MANIFEST = "Contents/content.hpf"
LOGO = "BinData/practice.png"
VALUES = {
    "제목": "가상시 독서 교실 운영 계획",
    "사업명": "책과 함께하는 토요일",
    "주관부처": "가상교육과",
    "기간": "9월부터 11월까지",
    "소요예산": "300만 원",
    "교육과정": "그림책 함께 읽기",
    "담당자": "가상 담당자",
    "과제명": "독서 교실 월별 운영 일정",
    "장소": "가람도서관",
    "신청기간": "9월",
    "사업기간": "10월",
    "추진계획": "가람도서관에서 매주 토요일에 독서 교실을 운영합니다.",
}


def fixture_bytes(*, explicit=True):
    """Build the input only. No editing of any generated or downloaded output."""
    data = b64decode(local.example_source(PLAN.read_bytes(), "[가상 N02] 독서 교실 시행 계획"))
    buf = BytesIO()
    with ZipFile(BytesIO(data)) as src, ZipFile(buf, "w") as out:
        root = et.fromstring(src.read(SECTION))
        title, anchor, heading, body = root.findall("{*}p")
        if explicit:
            title.find(".//{*}t").text = "{{제목}}"
            body.find(".//{*}t").text = "{{추진계획}}"
            for row in anchor.iter("{*}tr"):
                key, value = row.findall("{*}tc")
                value.find(".//{*}t").text = "{{" + key.find(".//{*}t").text + "}}"
        # The same synthetic, plain blue mark used in test_local_document.py.
        mark = deepcopy(body)
        run = mark.find("{*}run")
        run.clear()
        run.set("charPrIDRef", "0")
        _insert_picture(run, SimpleNamespace(width=9000, height=3100), 9000, "practice", "910201")
        et.SubElement(run, "{%s}t" % root.nsmap["hp"])
        title.addnext(mark)

        second = deepcopy(heading)
        second.set("pageBreak", "1")
        second.find(".//{*}t").text = "□ 운영 일정표"
        root.append(second)
        schedule = deepcopy(anchor)
        tab = schedule.find(".//{*}tbl")
        tab.set("id", "910202")
        tab.set("zOrder", "1")
        details = [("{{과제명}}", ""), ("{{장소}}", "{{신청기간}}"), ("", "{{사업기간}}")] if explicit else [
            ("독서 교실 월별 운영 일정", ""), ("가람도서관", "9월"), ("", "10월")]
        local._practice_table(tab, details)
        # One horizontal and one vertical span. The last cell keeps address (2, 1).
        for r, c, axis in ((0, 1, "width"), (1, 0, "height")):
            base = tab.findall("{*}tr")[r].find("{*}tc")
            covered = tab.findall("{*}tr")[r + (axis == "height")].findall("{*}tc")[c]
            base.find("{*}cellSpan").set("colSpan" if c else "rowSpan", "2")
            size = base.find("{*}cellSz")
            size.set(axis, str(int(size.get(axis)) + int(covered.find("{*}cellSz").get(axis))))
            covered.getparent().remove(covered)
        root.append(schedule)
        manifest = et.fromstring(src.read(MANIFEST))
        et.SubElement(manifest.find("{*}manifest"), "{%s}item" % manifest.nsmap["opf"],
                      {"id": "practice", "href": LOGO, "media-type": "image/png", "isEmbeded": "1"})
        replacements = {SECTION: root, MANIFEST: manifest}
        for entry in src.infolist():
            payload = src.read(entry)
            if entry.filename in replacements:
                payload = et.tostring(replacements[entry.filename], encoding="utf-8", xml_declaration=True)
            out.writestr(entry, payload)
        out.writestr(ZipInfo(LOGO), raster.png(Image.new("RGB", (90, 31), "blue")))
    return buf.getvalue()


def inspect(data):
    with ZipFile(BytesIO(data)) as z:
        assert z.testzip() is None
        root = et.fromstring(z.read(SECTION))
        manifest = et.fromstring(z.read(MANIFEST))
        items = {x.get("id"): x.get("href") for x in manifest.iter("{*}item")}
        image, = root.iter("{*}img")
        raw = z.read(items[image.get("binaryItemIDRef")])
        with Image.open(BytesIO(raw)) as png:
            assert png.size == (90, 31)
            pixels = sha256(png.convert("RGB").tobytes()).hexdigest()
        assert len(root.findall("{*}p[@pageBreak='1']")) == 1
        tables = list(root.iter("{*}tbl"))
        assert len(tables) == 2
        shape = []
        for table in tables:
            cells = []
            for cell in table.iter("{*}tc"):
                addr, span = cell.find("{*}cellAddr"), cell.find("{*}cellSpan")
                cells.append((addr.get("rowAddr"), addr.get("colAddr"), span.get("rowSpan"), span.get("colSpan")))
            shape.append(cells)
        assert shape[-1] == [("0", "0", "1", "2"), ("1", "0", "2", "1"),
                             ("1", "1", "1", "1"), ("2", "1", "1", "1")]
        return dict(logo=pixels, cells=shape), "".join(root.itertext())


def reopen(data):
    try:
        details = local._open(data, '{"bounds":[]}')
        return local._run("recipient", json.dumps({"handle": details["handle"]}))["mapping"]
    finally:
        local.dispatch("release", "{}")


def test_complex_form_fill_and_reopen():
    source = fixture_bytes()
    before, text = inspect(source)
    assert VALUES["사업명"] not in text
    try:
        details = local._open(source, '{"bounds":[]}')
        mapping = local._run("recipient", json.dumps({"handle": details["handle"]}))["mapping"]
        assert set(VALUES) <= set(mapping["slots"].values())
        result = local._run("fill", json.dumps(dict(mapping=mapping, inputs=VALUES, text="가상 독서 교실")))
        saved = b64decode(result["file"])
    finally:
        local.dispatch("release", "{}")
    after, actual = inspect(saved)
    assert after == before
    assert all(value in actual for value in VALUES.values())
    assert "독서 교실 월별 운영 일정" in actual and "가람도서관9월10월" in actual
    assert reopen(saved)["slots"]


def test_logo_does_not_authorize_silent_expansion_into_the_last_table():
    source = fixture_bytes(explicit=False)
    _, text = inspect(source)
    assert "독서 교실 월별 운영 일정" in text
    try:
        opened = local._open(source, '{"bounds":[]}')
        handle = json.dumps({"handle": opened["handle"]})
        assert opened["pictures"][0]["kept"]
        plan = local._run("recipient", handle)
        # The automatic plan for an unmarked form with artwork deliberately stops
        # early. Reading all the choices must not itself extend the saved scope.
        through = plan["mapping"]["through"]
        choices = local._run("template-front", handle)["choices"]
        assert through < max(item["through"] for item in choices)
        result = local._run("fill", json.dumps(dict(
            mapping=plan["mapping"], inputs={"사업명": VALUES["사업명"]}, text="합성 시험")))
        with ZipFile(BytesIO(b64decode(result["file"]))) as saved:
            content = et.fromstring(saved.read(SECTION))
            assert len(list(content.iter("{*}tbl"))) == 1
            assert VALUES["사업명"] in "".join(content.itertext())
            assert "독서 교실 월별 운영 일정" not in "".join(content.itertext())
    finally:
        local.dispatch("release", "{}")
