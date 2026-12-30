"""Only synthetic XML. No user files, production grants or source rewrites."""
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile
from types import SimpleNamespace
import sqlite3
import pytest
from fastapi import HTTPException
from galpi import edition_pages, edition_review
from galpi.backend.extraction import _Blocks, _office, hwpx_review_regions


def hwpx(header="머리 1",body="문장 11",footer="꼬리 2"):
    stream = BytesIO()
    def p(t):
        return f"<p><run><t>{t}</t></run></p>"
    with ZipFile(stream, "w") as z:
        z.writestr("Contents/section0.xml",
            f"<sec><p><run><ctrl><header><subList>{p(header)}</subList></header></ctrl>"
            f"<t>{body}</t><ctrl><footer><subList>{p(footer)}</subList></footer></ctrl>"
            f"<fieldBegin type='MEMO'><parameters>저자</parameters>"
            f"<subList>{p('비공개 의견')}</subList></fieldBegin></run></p></sec>")
    return stream.getvalue()


def test_layout_sections_are_read_only_and_anchored():
    data = hwpx()
    before = sha256(data).hexdigest()
    text = ["머리 1문장 11꼬리 2"]
    assert hwpx_review_regions(data, text) == [
        ("header","머리 1"), ("body","문장 11"), ("footer","꼬리 2")]
    normal = _Blocks()
    _office(data, "hwpx", normal)
    assert "머리 1문장 11꼬리 2" in normal.items[0]["text"]
    assert "region" not in normal.items[0]
    with pytest.raises(ValueError):
        hwpx_review_regions(data, ["다른 문서"])
    assert sha256(data).hexdigest() == before


def test_identical_repeated_text_and_changed_header_footer():
    left = hwpx("문장 11","문장 11","꼬리 2")
    right = hwpx("머리 1","문장 11","꼬리 3")
    pair=(["문장 11문장 11꼬리 2"],["머리 1문장 11꼬리 3"],False,{}, {})
    d = edition_review.section_difference(pair, (lambda:left, lambda:right))
    assert d["changed"] == 2
    assert d["diff"] == [
        {"region":"header", "before":"문장 11", "after":"머리 1"},
        {"region":"footer", "before":"꼬리 2", "after":"꼬리 3"}]
    d = edition_review.section_difference(pair, (lambda:right,lambda:left))
    assert d["regionsUnavailable"] and d["diff"]==edition_review.difference(pair)["diff"]
    assert edition_review.section_difference(None,(None,None))=={"unavailable":True}


def test_read_exact_edition_not_latest(tmp_path,monkeypatch):
    db=sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE sources (id, owner, hash, name, status);
    CREATE TABLE blocks (source, n, body, vec_plain, structure);
    """)
    rows=[]
    for version,word in [(2,"문장 22"),(1,"문장 11")]:
        data=hwpx(body=word)
        key=sha256(data).hexdigest()
        sid="v"+str(version)
        (tmp_path / key).write_bytes(data)
        rows.append({"id":sid,"version":version,"status":"extracted"})
        db.execute("INSERT INTO sources VALUES(?, 'reader',?, '문서.hwpx','extracted')",(sid,key))
        db.execute("INSERT INTO blocks VALUES(?,1,?,NULL,NULL)",(sid,"머리 1"+word+"꼬리 2"))
    db.commit()
    store=SimpleNamespace(db=lambda:db,file_dir=tmp_path)
    monkeypatch.setattr(edition_pages, "documents",
        lambda conn,owner,ids,history:rows if owner=="reader" and history else [])
    for row in rows:
        result=edition_review.version_text(store,"reader",row["id"])
        assert result["id"]==row["id"]
        assert result["regions"]==["header","body","footer"]
        assert result["lines"][1]=="문장 "+str(11*row["version"])
    with pytest.raises(HTTPException) as refused:
        edition_review.version_text(store,"other","v1")
    assert refused.value.status_code==404
    with pytest.raises(HTTPException):
        edition_review.version_text(store,"reader","absent")
