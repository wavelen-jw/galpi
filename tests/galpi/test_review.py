"""Only actual HWPX field containers delineate notes, never their words or styling."""
from xml.sax.saxutils import escape

import pytest
from tests.core.test_context import store
from galpi.backend.materials import parsed_blocks
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from tests.galpi.test_library import view, read, search
from tests.galpi.test_projection import package, put, table, attached, hits, assert_common, expand


def run(text, style=0):
    return f'<run charPrIDRef="{style}"><t>{escape(text)}</t></run>'


def memo(*items, kind="MEMO"):
    s = "".join("<p>"+item+"</p>" for item in items)
    return ('<run><ctrl><fieldBegin type="'+kind+'" id="77"><parameters><stringParam>'
            '<t>PRIVATE-AUTHOR</t></stringParam></parameters><subList>'+s+
            '</subList></fieldBegin></ctrl></run>')


def doc(inner):
    return package("<p>"+inner+"</p>")


def combine(row):
    return "".join(p["text"] for p in row["parts"])


def group(row, kind):
    return [p["text"] for p in row["parts"] if p["kind"] == kind]


@pytest.mark.parametrize("side", [0,1])
def test_memo_projection_reverses_but_text_stays_the_same(store,side):
    a = ["안내문 출발은 동쪽", "안내문 출발은 남쪽"]
    pieces = [run(x) for x in a]
    pieces[side] = memo(pieces[side])
    sid = put(store,doc("".join(pieces)))
    ev = view(store)
    d, = attached(ev,[sid])
    one, = d["passages"]
    assert combine(one) == "".join(a) and "body" not in one
    assert group(one,"body") == [a[1-side]]
    assert group(one,"review_comment") == [a[side]]
    assert "PRIVATE-AUTHOR" not in dump(d)
    broad, = search(ev,"안내문")["results"]["documents"]["hits"]
    assert_common(d,one,broad,*hits(ev,sid,"안내문"),*read(ev,sid),*read(ev,broad["ref"]))
    with store.db() as db:
        db.execute("update sources set approved=0")
    for key in (sid,broad["ref"]):
        with pytest.raises(PermissionError):
            read(ev,key)
    with pytest.raises(PermissionError, match="^unavailable_document$"):
        hits(ev, sid, "안내문")


def test_nested_review_preserves_parent_paragraph_and_style(store):
    raw = doc(run("앞")+memo(run("검토"),run("다음")+memo(run("하위🙂*",1))+run("뒤"),
                               run("문단"),run("끝"))+run("최종"))
    sid = put(store,raw)
    ev = view(store)
    row, = read(ev,sid)
    parts = row["parts"]
    assert [i.get("paragraph") for i in parts]==[None,1,2,1,2,3,4,None]
    assert parts[3]["parent"]==parts[1]["memo"]==1 and parts[3]["memo"]==2
    body=combine(row)
    assert body=="앞검토다음**하위🙂\\***뒤문단끝최종"
    assert "".join(body[m["start"]:m["end"]] for m in row["marks"])=="하위🙂*"
    assert "PRIVATE-AUTHOR" not in dump(row)


def test_styled_run_crossing_review_and_whitespace(store):
    raw=doc(run("  가*",1)+memo(run("자료🙂\\",1))+run("나 ",1))
    row, = read(view(store),put(store,raw))
    assert group(row,"review_comment")==["자료🙂\\\\"]
    assert combine(row)=="**가\\*자료🙂\\\\나**"


def test_table_within_review_is_not_an_adopted_table(store):
    raw = doc(run("본문")+memo(table('<p>'+run("금액")+'</p>'))+run("연속"))
    sid = put(store,raw)
    ev = view(store)
    all_rows = ev.tool("read", dict(source=sid,start=1,count=3), dense=False)
    first, nested, last = expand(all_rows)
    assert first["body"]=="본문" and last["body"]=="연속"
    assert "cell" in nested and group(nested,"review_comment")==["금액"]
    assert not group(nested,"body") and read(ev,nested["ref"])[0]==nested


def test_review_split_preview_and_stored_chunk(store):
    raw=doc(run("표식"+"가"*1596)+memo(run("문단하나"),run("나"*8397+"계속"))+run("원본"))
    sid=put(store,raw)
    ev=view(store)
    a,b=ev.tool("read", dict(source=sid,start=1,count=2),dense=False)
    first, = hits(ev,sid,"표식")
    assert combine(first)==combine(a)[:1600] and first["span"]==[0,1600,10000]
    assert group(first,"review_comment")==["문단"]
    assert group(b,"body")==["원본"]
    assert a["parts"][-1]["memo"] == b["parts"][0]["memo"]==1
    assert a["parts"][-1]["paragraph"] == b["parts"][0]["paragraph"]==2
    assert read(ev, first["ref"])[0]==a
    assert combine(a)+combine(b)=="표식"+"가"*1596+"문단하나"+"나"*8397+"계속원본"


def test_ambiguous_or_unreadable_review_is_disclosed(store):
    raw = doc(run("확인")+memo()+run("원래"))
    row, = read(view(store),put(store,raw))
    assert row["parts"]==[dict(kind="undetermined",text="확인원래")]
    assert row["status"]=="partial" and "review_boundary_unknown" in row["warnings"]
    assert "PRIVATE-AUTHOR" not in dump(row)
    broken, = attached(view(store), [put(store, b"broken")])
    assert broken["status"] == "failed" and not broken["passages"] and broken["warnings"]


def test_frequent_boundaries_disclose_limit(store):
    raw = doc(run("시작")+memo(*([run("가")]*2100))+run("종료"))
    row, = read(view(store),put(store,raw))
    assert row["status"]=="partial" and row["parts"][0]["kind"]=="undetermined"
    assert "review_metadata_incomplete" in row["warnings"]
    assert limits(row)<125000 and combine(row)=="시작"+"가"*2100+"종료"


def test_plain_and_other_field_never_promoted_to_comment(store):
    raw=doc(run("메모[검토 의견]")+memo(run("장소"),kind="FORMULA"))
    row,=read(view(store),put(store,raw))
    assert "parts" not in row and "메모[검토 의견]" in row["body"]
    assert "PRIVATE-AUTHOR" not in dump(row)


def test_comment_cannot_be_a_section_title(store):
    sid=put(store,doc(memo(run("# 검토의견 제목"))+run("주소")))
    view(store)
    from galpi.backend.sections import for_source
    with store.db()as db:
        data=for_source(db,db.execute("select * from sources where id=?", (sid,)).fetchone())
    assert "검토의견" not in dump(data)


def test_original_heading_and_content_detected_hwpx(store):
    from galpi.backend.sections import for_source

    sid = put(store, doc(run("# 변경") + memo(run("노출금지")) + run(" 공지")), "mixed.hwp")
    with store.db() as db:
        file = db.execute("select * from sources where id=?", (sid,)).fetchone()
        outline = for_source(db, file)
    assert outline[0]["title"] == "변경 공지"
    assert "노출금지" not in dump(outline)
    block, = read(view(store),sid)
    assert "memo" in block["format"]
    assert group(block,"review_comment") == ["노출금지"]


def test_saved_memo_targets_are_exact_and_not_guessed():
    from galpi.document_memos import project
    from galpi.backend.store import digest

    def extract(section):
        raw = package(section)
        return project("doc", dict(id="v", hash=digest(raw), number=1), raw)["items"]

    def para(inner):
        return "<p>"+inner+"</p>"

    begin = memo(run("확인")).replace("<stringParam>", '<stringParam name="Author">가람').replace(
        "<t>PRIVATE-AUTHOR</t>", "")
    end = '<run><ctrl><fieldEnd beginIDRef="77"/></ctrl></run>'
    sequence = run("😀")+begin+run("동일")+run("문구")+end+run("동일문구")
    item, = extract(table(para(sequence)))
    assert item["author"] == "가람" and item["created"] is None
    assert item["target"] == dict(start=1, end=5, text="동일문구")
    for section in (para(sequence)*2, para(sequence.replace(end, "")),
                    para(begin+run("동일문구"))+para(end), para(sequence+end)):
        rows = extract(section)
        assert rows and all(r["target"] is None for r in rows)


@pytest.mark.parametrize("style", [0, 1])
def test_numeric_review_is_separate_from_body_comparison_and_search(store, style):
    from galpi.edition_review import difference, read_pair
    from galpi.shared import _matching_files
    from galpi.backend.materials import excerpt

    body = "교육 인원은 38명입니다."
    note = "검토용 수치 99명은 본문에 반영하지 않음."
    v1 = put(store, doc(run(body.replace("38", "37"), style)))
    v2 = put(store, doc(memo(run("장소 수정 요청", style)) + run(body, style)))
    v3 = put(store, doc(memo(run("장소 수정 요청", style)) + memo(run(note, style)) + run(body, style)))
    rows = {k: {"status": "extracted"} for k in [v1, v2, v3]}
    with store.db() as db:
        first = difference(read_pair(db, rows, v1, v2))
        second = difference(read_pair(db, rows, v2, v3))
        assert first["diff"] == [dict(before=body.replace("38", "37"), after=body)]
        assert second["diff"] == [] and not second["partial"]
        assert second["memos"] == dict(before=1, after=2, changed=True)
        from galpi.edition_pages import _page_hits
        evidence = {}
        assert v3 in _matching_files(db, "self", "38명", evidence=evidence)
        hit = _page_hits(db, "self", [{"id":v3}], evidence)[v3]
        assert hit["match"] == "38명" and "99명" not in str(hit)
        for query in ("99", "99명", "검토용"):
            assert v3 not in _matching_files(db, "self", query)
        assert "99명" not in excerpt(db, v3, 1, 1)[0]["body"]
    ev = view(store)
    for block in [*read(ev, v3), *hits(ev, v3, "38명"), *attached(ev,[v3])[0]["passages"]]:
        assert "99명" not in "".join(group(block, "body"))
        assert "99명" in "".join(group(block, "review_comment"))


def test_review_does_not_mask_real_paragraph_edge_spacing():
    from galpi.backend.extraction import hwpx_edge_spaces
    from galpi.teams import compare_spaces

    original = hwpx_edge_spaces(doc(run("교육 38명")))
    review = memo(run("검토 99명"))
    assert hwpx_edge_spaces(doc(review + run("교육 38명"))) == original
    spaced = hwpx_edge_spaces(doc(review + run(" 교육 38명")))
    assert compare_spaces(original, spaced) == dict(lines=1, before=0, after=1)


def test_document_diagnostics_preserve_real_limits_only():
    from galpi.backend.materials import model_warnings

    warnings = ["preview_incomplete_body_used", "hwpx_detected_by_content", "review_metadata_incomplete"]
    assert model_warnings(warnings) == ["review_metadata_incomplete"]
    assert len(warnings) == 3
