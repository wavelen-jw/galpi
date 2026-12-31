"""Exercise the same synthetic templates and repeated row bindings as the local worker."""
from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import ZipFile

from lxml import etree
import pytest

from . import local_document as local

PLAN = Path(__file__).with_name("examples").joinpath("plan.hwpx").read_bytes()


def section(data):
    with ZipFile(BytesIO(data)) as doc:
        return etree.fromstring(doc.read("Contents/section0.xml"))


def test_offline_catalog_has_distinct_structures_and_synthetic_labels():
    source = Path(__file__).with_name("Examples.tsx").read_text()
    records = re.search('codes="([^"]+)"', source)[1].split()
    assert len(records) == len(set(records)) == 142
    for field, expected in (("subjects", local._SUBJECT_FIELDS), ("types", local._CASE_FIELDS)):
        actual = json.loads(re.search(r"const " + field + r"=(\[.*\]);", source)[1])
        assert actual == list(expected)
    structures = set()
    for i, key in enumerate(records):
        subject = list(local._SUBJECT_FIELDS)[i % 12]
        kind = list(local._CASE_FIELDS)[i // 12]
        raw = b64decode(local.example_source(PLAN, f"[가상 {key}] {subject} {kind}"))
        root = section(raw)
        tables = root.findall(".//{*}tbl")
        assert len(tables) == 1 + int(kind in local._CASE_LISTS)
        labels = [r.find(".//{*}t").text for r in tables[0].findall("{*}tr")]
        assert "담당자" in labels and local._SUBJECT_FIELDS[subject] in labels
        structures.add(tuple(labels))
        try:
            handle = json.dumps({"handle": local._open(raw, '{"bounds":[]}')["handle"]})
            mapped = local._run("recipient", handle)["mapping"]["slots"].values()
            assert set(labels) <= set(mapped)
        finally:
            local.dispatch("release", "{}")
        for t in tables:
            rows = t.findall("{*}tr")
            assert len(rows) == int(t.get("rowCnt"))
            assert all(len(r.findall("{*}tc")) == int(t.get("colCnt")) for r in rows)
            assert all(sum(int(c.get("width")) for c in r.iter("{*}cellSz")) ==
                       int(t.find("{*}sz").get("width")) for r in rows)
    assert len(structures) == len(records)


@pytest.mark.parametrize("kind", list(local._CASE_FIELDS))
def test_category_blanks_and_three_row_copy(kind):
    raw = b64decode(local.example_source(PLAN, "[가상] 독서 교실 "+kind))
    try:
        handle = json.dumps({"handle": local._open(raw, '{"bounds":[]}')["handle"]})
        mapping = local._run("recipient", handle)["mapping"]
        slots = mapping["slots"]
        assert "담당자" in slots.values()
        matrix = local._CASE_LISTS.get(kind)
        if matrix:
            table, = [item for item in local._run("template-scan", handle)["items"] if item.get("repeatTable")]
            for k in table["repeatTable"]["members"]:
                slots.pop(k, None)
                mapping["properties"].pop(k, None)
            slots[table["id"]] = "전체"
            mapping["properties"][table["id"]] = {"tableRows": "repeat"}
        fields = {v: "합성 시험" for v in slots.values() if v != "비우기"}
        if matrix:
            rows = [matrix, ["---"]*len(matrix)] + [[f"자료{i}항목{j}" for j in range(len(matrix))] for i in range(3)]
            fields["전체"] = "\n".join("| " + " | ".join(r) + " |" for r in rows)
        answer = local._run("fill", json.dumps(dict(mapping=mapping, inputs=fields, text="합성 시험")))
        output = section(b64decode(answer["file"]))
        assert "합성 시험" in "".join(output.itertext())
        if matrix:
            table = output.findall(".//{*}tbl")[1]
            assert table.get("rowCnt") == "4"
            assert section(raw).findall(".//{*}tbl")[1].get("rowCnt") == "2"
            content = [[c.find(".//{*}t").text for c in row.findall("{*}tc")] for row in table.findall("{*}tr")]
            assert content == [list(matrix), *rows[2:]]
    finally:
        local.dispatch("release", "{}")
