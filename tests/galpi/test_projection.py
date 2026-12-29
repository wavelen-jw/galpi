"""Document projection through the actual Galpi context and read-only tools."""
from io import BytesIO
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from galpi.core import context
from tests.core.test_context import POLICY, store
from galpi.backend.materials import ingest
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from tests.galpi.test_library import view, narrower, search, read


def package(section, ext="hwpx"):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as z:
        if ext == "hwpx":
            z.writestr("Contents/header.xml", '<header><charPr id="1"><bold/>'
                        '<underline type="BOTTOM"/></charPr></header>')
            z.writestr("Contents/section0.xml", "<section>" + section + "</section>")
        else:
            z.writestr("word/document.xml", "<document><body>" + section + "</body></document>")
    return buffer.getvalue()


def put(st, content, name="form.hwpx", who="self"):
    source = ingest(st, who, name, content)
    with st.db() as db:
        db.execute("update sources set approved=1 where id=?", (source,))
    return source


@pytest.mark.parametrize("ref,duplicate,empty", [
    ("0", False, True), ("99", False, False), ("1", False, False), ("0", True, False)
])
def test_explicit_absence_requires_resolved_styles(store, ref, duplicate, empty):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as z:
        p = '<charPr id="0"><underline type="NONE"/></charPr>'
        z.writestr("Contents/header.xml", "<header>" + p + p * duplicate
                   + '<charPr id="1"><underline type="BOTTOM"/></charPr></header>')
        z.writestr("Contents/section0.xml", '<section><p><run charPrIDRef="0"><t>안내</t>'
                   f'</run><run charPrIDRef="{ref}"><t> 검사</t></run></p></section>')
    sid = put(store, buffer.getvalue())
    ev = view(store)
    doc, = attached(ev, [sid])
    hit, = hits(ev, sid, "안내")
    match, = search(ev, "안내")["results"]["documents"]["hits"]
    row, = read(ev, doc["passages"][0]["ref"])
    assert doc["format"] == hit["format"] == match["format"] == row["format"]
    assert ("underline:none" in doc["format"]) == empty


def attached(ev, files):
    row = dict(id="Trequest", parent=None, epoch=1, provider=POLICY, workspace="project",
               question="기준 문서 확인", attachments=dump(files))
    with ev.store.db() as db:
        frames = context.assemble(db, row, SimpleNamespace(web=False, history=False, target=None),
                                  SimpleNamespace(native_media=False), ev)
    payload = context.flatten(frames)[-1]["content"]
    assert payload[-1]["text"] == row["question"]
    return [r for r in json.loads(payload[0]["text"][len(context.BOUNDARY):]) if "blocks" in r]


def hits(ev, source, q):
    value = narrower(ev, "documents", q, source)
    return value["passages"] if isinstance(value, dict) else value


def table(value):
    return ('<tbl><tr><tc><cellAddr rowAddr="1" colAddr="3"/>'
            '<cellSpan rowSpan="2" colSpan="3"/><subList>' + value + '</subList></tc></tr></tbl>')


def assert_common(doc, block, *items):
    for item in items:
        assert item["source"] == doc["source"] and item["edition"] == doc["version"]
        assert item["title"] == doc["name"] and item["format"] == doc["format"]
        assert "structure" not in item
        for k in ("body", "cell", "cells", "n", "ref", "marks", "level", "parts"):
            assert item.get(k) == block.get(k)


def expand(rows):
    """Headers are local to this tool result; never look in a previous answer."""
    headers = {}
    for row in rows:
        key = row["source"], row["edition"]
        if key not in headers:
            headers[key] = {k: row[k] for k in ("title", "registered", "status", "format")}
        else:
            assert not (headers[key].keys() & row.keys())
        yield headers[key] | row


@pytest.mark.parametrize("legacy", [False, True])
def test_merged_nested_blocks_match_across_paths_even_on_old_edition(store, legacy):
    text = '<p><run charPrIDRef="1"><t>표식🙂*<lineBreak/>온도</t></run></p>'
    old = put(store, package(table(text+text) + table(table(text))))
    new = put(store, package(table(text.replace("표식", "구별"))))
    if legacy:
        with store.db() as db:
            for n, raw in db.execute("select n,structure from blocks where source=?", (old,)).fetchall():
                data = json.loads(raw)
                data.pop("_inline", None)
                data["cell"].pop("table")
                data["cell"].pop("parentCell", None)
                db.execute("update blocks set structure=? where source=? and n=?", (dump(data), old, n))
    ev = view(store)
    doc, other = attached(ev, [old,new])
    assert doc["version"] == 1 and other["version"] == 2
    assert (doc["format"] == "coverage_unknown") == legacy
    found = {h["n"]:h for h in expand(hits(ev, old, "표식"))}
    federated = {h["n"]:h for h in expand(search(ev, "표식")["results"]["documents"]["hits"])}
    rows = list(expand(ev.tool("read", dict(source=old,start=1,count=3), dense=False)))
    assert len(rows) == 3 and len(found) == 3
    assert rows[-1]["cell"]["parentCell"]["table"] == 2
    assert [b["cell"]["table"] for b in rows] == [1,1,3]
    assert len(set(b["loc"] for b in rows)) == 3
    for b, row in zip(doc["passages"], rows):
        assert b["cell"]["rowSpan"] == "2" and b["cell"]["colSpan"] == "3"
        assert_common(doc,b,found[b["n"]],federated[b["n"]],row,*read(ev,b["ref"]))
    with store.db() as db:
        db.execute("update sources set approved=0 where id=?", (old,))
    for key in (old,rows[0]["ref"]):
        with pytest.raises(PermissionError):
            read(ev,key)
    with pytest.raises(PermissionError, match="^unavailable_document$"):
        hits(ev, old, "표식")


def test_lookup_preview_codepoints_and_exact_restoration(store):
    src = put(store, package('<p><run><t>어절🙂'+'x'*1591+'</t></run><run charPrIDRef="1">'
                             '<t>중간🙂가나다라*<lineBreak/>계속</t></run></p>'))
    ev = view(store)
    doc, = attached(ev,[src])
    hit, = hits(ev,src,"어절")
    first,end,total = hit["span"]
    full, = read(ev,hit["ref"])
    assert [first,end,total] == [0,1600,len(full["body"])]
    assert hit["body"] == full["body"][:1600] and "preview" in hit
    assert hit["marks"][-1]["end"] == 1600
    assert_common(doc,doc["passages"][0],full)


def test_dense_rows_keep_every_rank_and_readable_address(store):
    src = put(store, package(table(('<p><run charPrIDRef="1"><t>표식'+"*"*750+
                                    '</t></run></p>')*16)))
    ev = view(store)
    rows = hits(ev,src,"표식")
    assert len(rows) == 16 and limits(rows) < 125000
    assert all(r.get("format_missing") and r["cell"]["row"]=="1" for r in rows)
    for r in rows:
        restored, = read(ev,r["ref"])
        assert restored["body"] == r["body"] and restored["marks"]
        assert "format_missing" not in restored


def test_spreadsheet_row_is_not_repeated_as_json_text(store):
    sid = put(store,'형식,동일조건,단가\n왼쪽,,70\n'.encode(),"test.csv")
    ev = view(store)
    doc, = attached(ev,[sid])
    row, = hits(ev,sid,"동일조건")
    assert row["cells"] == ["형식","동일조건","단가"] and "body" not in row
    assert_common(doc,doc["passages"][0],row,*read(ev,row["ref"]))


def test_restore_markdown_layout_without_duplicate_text(store):
    raw = "\n\n# 원본  \r\n\r\n   세부\n\n  - 날짜  \n"
    sid = put(store,raw.encode(),"example.md")
    ev = view(store)
    doc, = attached(ev,[sid])
    gaps = doc["spacing"]
    assert "verbatim" not in doc and dump(doc).count("원본")==1
    restored = "".join(gaps["before_block"].get(str(b["n"]), gaps["join"] if i else "")+b["body"]
                       for i,b in enumerate(doc["passages"]))+gaps["suffix"]
    assert restored == raw


@pytest.mark.parametrize("size", [1000, 1080, 1600])
def test_federated_budget_keeps_ranked_addresses_and_reopens(store, size):
    from tests.galpi.test_library import journal, memo, prior
    docs = package(table(("<p><run><t>표식 " + "가" * size + "</t></run></p>") * 16))
    sid = put(store, docs, "시험.hwpx")
    memo(store, "확인", source=None)
    ev = view(store, journal(), head=prior(store, "T1", question="기록"))
    result = search(ev, "표식")
    rows = result["results"]["documents"]["hits"]
    assert len(rows) == 6 and limits(rows) < 20_000
    assert "documents" in result["more_in"]
    assert [r["n"] for r in rows] == [r["n"] for r in hits(ev, sid, "표식")[:6]]
    for b in expand(rows):
        full, = read(ev, b["ref"])
        assert full["loc"] == b["loc"] and full["cell"] == b["cell"]
        assert full["title"] == b["title"] and full["body"].startswith(b["body"])
        if b["body"] != full["body"]:
            assert b["span"] == [0,len(b["body"]),len(full["body"])]
        if size == 1000:
            assert b["body"] == full["body"]


def test_docx_outline_and_section_read(store):
    sid = put(store,package('<p><pPr><outlineLvl val="1"/></pPr><r><t>오래된개요</t></r></p>'
                            '<p><r><t>본문</t></r></p>',"docx"),"level.docx")
    ev = view(store)
    doc, = attached(ev,[sid])
    row, = hits(ev,sid,"오래된개요")
    assert row["level"]==2
    from galpi.backend.sections import for_source
    with store.db() as db:
        file = db.execute("select * from sources where id=?",(sid,)).fetchone()
        section = for_source(db,file)[0]
    assert_common(doc,doc["passages"][0],row,*read(ev,row["ref"]),*read(ev,sid+"@"+str(section["start"])))


def test_no_forged_id_other_owner_or_branch(store):
    ev = view(store)
    hidden = put(store,package('<p><run><t>다른소유자</t></run></p>'),who="other")
    ev.cite(hidden,"Contents/section0.xml/0/p","form.hwpx")
    for key in ("S1",hidden,"S2"):
        with pytest.raises((ValueError,PermissionError)):
            read(ev,key)
    with pytest.raises(PermissionError, match="^unavailable_document$"):
        hits(ev, hidden, "다른소유자")
    assert search(ev,"다른소유자")["results"] == {}
    with pytest.raises((ValueError,PermissionError)):
        read(view(store),"S1")
