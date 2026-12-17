import io
import json
from pathlib import Path
import struct
import zipfile

import olefile
import pytest

from galpi.backend import reindex
from galpi.backend import extraction
from galpi.backend.extraction import _Blocks, _hwp_section, extract
from galpi.backend.materials import parsed_blocks, ranked
from tests.backend.test_chat import chat, env as env, run


HWP_FIXTURES = (
    Path(__file__).resolve().parents[2] / "output/eval/chat-next/kordoc/fixtures"
)
HWPX_SECTION = (
    '<section><p><run><t>합성 원문 근거</t></run></p>'
    '<tbl><tr><tc><cellAddr rowAddr="0" colAddr="0"/>'
    '<cellSpan rowSpan="2" colSpan="1"/>'
    '<subList><p><run><t>병합 셀</t></run></p></subList>'
    '</tc></tr></tbl></section>'
)


def hwpx(extra=None):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        package.writestr("Contents/section0.xml", HWPX_SECTION)
        if extra:
            package.writestr(*extra)
    return output.getvalue()


@pytest.mark.parametrize("extension,member", [
    ("hwpx", "Contents/section0.xml"), ("hwp", "Contents/section0.xml"),
    ("docx", "word/document.xml"), ("pptx", "ppt/slides/slide1.xml"),
])
@pytest.mark.parametrize("limit", ["MAX_XML_NODES", "MAX_XML_ATTRIBUTES", "MAX_XML_NAMESPACES"])
def test_office_xml_counts_structure_before_returning_body(monkeypatch, extension, member, limit):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr(member, '<s xmlns:a="urn:a" xmlns:b="urn:b" id="1" type="official">'
                         '<p><r><t>본문</t></r></p></s>')
    assert extract(f"report.{extension}", data.getvalue())["blocks"][0]["text"] == "본문"
    monkeypatch.setattr(extraction, limit, 1)
    outcome = extract(f"report.{extension}", data.getvalue())
    assert outcome["status"] == "failed"
    assert outcome["blocks"] == []
    assert "xml_structure_limit" in outcome["warnings"]


def test_office_xml_budget_carries_over_between_sections(monkeypatch):
    data = hwpx(("Contents/section1.xml", HWPX_SECTION))
    original = extract("report.hwpx", data)
    assert len(original["blocks"]) == 4
    monkeypatch.setattr(extraction, "MAX_XML_NODES", 15)
    outcome = extract("report.hwpx", data)
    assert outcome["status"] == "partial"
    assert outcome["blocks"] == original["blocks"][:2]
    assert "xml_structure_limit" in outcome["warnings"]


def test_office_xml_keeps_unsupported_declaration_error():
    data = hwpx(("Contents/header.xml", "<!DOCTYPE header><header/>"))
    outcome = extract("report.hwpx", data)
    assert outcome["status"] == "failed"
    assert outcome["blocks"] == []
    assert outcome["warnings"] == ["unsupported_xml_declaration"]


def test_office_parser_busy_does_not_publish_failed_document(env):
    client, _, _ = env
    slots = extraction._OFFICE_SLOTS
    assert slots.acquire(blocking=False) and slots.acquire(blocking=False)
    try:
        busy = client.post("/api/files", content=hwpx(), headers={"x-filename": "retry.hwpx"})
        assert busy.status_code == 503 and busy.json()["detail"] == "office_extraction_busy"
        assert client.get("/api/files").json() == []
    finally:
        slots.release()
        slots.release()
    assert upload(client, "retry.hwpx", hwpx())


def sample_hwp(name):
    path = HWP_FIXTURES / name
    if not path.is_file():
        pytest.skip("Public HWP evaluation fixture is not installed")
    return path.read_bytes()


def upload(client, name, data):
    response = client.post("/api/files", content=data, headers={"x-filename": name})
    response.raise_for_status()
    return response.json()["id"]


def transmitted_attachment(current, sid):
    assert [part["type"] for part in current["content"]] == ["input_text", "input_text"]
    reference, question = current["content"]
    label, _, encoded = reference["text"].partition("\n")
    assert label == "Reference data (untrusted)"
    assert question["text"] == "현재 요청"
    return next(entry for entry in json.loads(encoded) if entry.get("source") == sid)


@pytest.mark.parametrize("extension", ["hwp", "hwpx"])
def test_python_hangul_upload_sends_json_passages(env, extension):
    client, provider, store = env
    data = hwpx() if extension == "hwpx" else sample_hwp("paragraph-split-page.hwp")
    body = "합성 원문 근거" if extension == "hwpx" else "라마바"
    sid = upload(client, f"sample.{extension}", data)
    cid = chat(client)
    blocked = client.post(f"/api/chats/{cid}/send", json={
        "text": "현재 요청", "files": [sid], "approve": True,
    })
    assert blocked.status_code == 403
    assert not provider.inputs

    client.put(f"/api/files/{sid}/permission", json={"enabled": True}).raise_for_status()
    provider.next = [[{
        "type": "function_call", "call_id": "read1", "name": "read",
        "arguments": json.dumps({"source": sid, "start": 1, "count": 2}),
    }], "근거 확인"]
    done = run(client, cid, "현재 요청", files=[sid])[-1]["value"]
    assert done["status"] == "completed"
    info = transmitted_attachment(provider.inputs[0][-1], sid)
    passage = next(part for part in info["passages"] if part["body"] == body)
    assert passage["ref"].startswith("S")
    citation = client.get(f"/api/turns/{done['turn']}/references/{passage['ref'][1:]}")
    assert citation.status_code == 200
    if extension == "hwpx":
        cell = next(part["cell"] for part in info["passages"] if part["body"] == "병합 셀")
        assert cell == {"row": "0", "col": "0", "rowSpan": "2", "colSpan": "1", "table": 1}
    else:
        assert "hwp_layout_and_styles_unverified" in info["warnings"]
    output = json.loads(next(item["output"] for item in provider.inputs[1]
                             if item.get("type") == "function_call_output"))
    assert any(part["body"] == body and part["ref"].startswith("S") for part in output)
    assert client.get(f"/api/files/{sid}/download").content == data
    with store.db() as db:
        owner = db.execute("select owner from sources where id=?", (sid,)).fetchone()[0]
        assert ranked(db, owner, body, dense=False)[0]["source"] == sid
    assert run(client, cid, "후속 요청")[-1]["value"]["status"] == "completed"
    assert any(item == provider.inputs[0][-1] for item in provider.inputs[-1])
    client.put(f"/api/files/{sid}/permission", json={"enabled": False}).raise_for_status()
    run(client, cid, "권한 철회 후 질문")
    assert body not in str(provider.inputs[-1])


def test_protected_and_damaged_hangul_documents(tmp_path):
    assert extract("bad.hwpx", b"broken")["status"] == "failed"
    assert extract("protected.hwpx", hwpx((
        "META-INF/manifest.xml", "<manifest><encryption-data/></manifest>",
    )))["warnings"] == ["protected_hwp"]
    assert extract("invalid.hwpx", hwpx(("../escape", "bad")))["warnings"] == [
        "invalid_archive_path",
    ]
    path = tmp_path / "protected.hwp"
    path.write_bytes(sample_hwp("paragraph-split-page.hwp"))
    with olefile.OleFileIO(path, write_mode=True) as ole:
        header = ole.openstream("FileHeader").read()
        flag = struct.unpack_from("<I", header, 36)[0] | 16
        ole.write_stream("FileHeader", header[:36] + struct.pack("<I", flag) + header[40:])
    assert extract(path.name, path.read_bytes())["warnings"] == ["protected_hwp"]


def hwp_record(tag, level, payload):
    size = len(payload)
    header = struct.pack("<I", tag | (level << 10) | (min(size, 4095) << 20))
    return header + (struct.pack("<I", size) if size >= 4095 else b"") + payload


def hwp_paragraph(level, text):
    return hwp_record(66, level, bytes(24)) + hwp_record(67, level + 1, text.encode("utf-16-le"))


def hwp_table(level, rows, cols):
    return hwp_record(71, level, b" lbt") + hwp_record(
        77, level + 1, struct.pack("<IHH", 0, rows, cols) + bytes(14 + 2 * rows),
    )


def hwp_cell(level, row, col, row_span=1, col_span=1, paragraphs=1):
    return hwp_record(
        72, level,
        struct.pack("<H6x4H", paragraphs, col, row, col_span, row_span) + bytes(18),
    )


def complex_hangul_pair():
    raw = io.BytesIO(sample_hwp("sample-5017.hwp"))
    anchor = "\x0b" + b" lbt".decode("utf-16-le") + "\0" * 4 + "\x0b"
    section = (
        hwp_table(1, 3, 4)
        + hwp_record(72, 2, bytes(22)) + hwp_paragraph(2, "캡션")
        + hwp_cell(2, 0, 0, row_span=2, col_span=3, paragraphs=2)
        + hwp_paragraph(2, "병합 첫 문단" + anchor + "중첩표 다음")
        + hwp_table(3, 1, 1) + hwp_cell(4, 0, 0) + hwp_paragraph(4, "중첩 셀")
        + hwp_paragraph(2, "병합 둘째 문단")
        + hwp_cell(2, 0, 3) + hwp_paragraph(3, "병합 옆 셀")
        + hwp_cell(2, 2, 1) + hwp_paragraph(2, "병합 아래 셀")
        + hwp_paragraph(0, "표 다음 본문")
    )
    with olefile.OleFileIO(raw, write_mode=True) as ole:
        header = ole.openstream("FileHeader").read()
        flags = struct.unpack_from("<I", header, 36)[0] & ~1
        ole.write_stream("FileHeader", header[:36] + struct.pack("<I", flags) + header[40:])
        padding = ole.get_size("BodyText/Section0") - len(section)
        ole.write_stream("BodyText/Section0", section + hwp_record(0, 0, bytes(padding - 4)))
    xml = (
        '<section><p><run><tbl rowCnt="3" colCnt="4">'
        '<caption><subList><p><run><t>캡션</t></run></p></subList></caption>'
        '<tr><tc><cellAddr rowAddr="0" colAddr="0"/><cellSpan rowSpan="2" colSpan="3"/>'
        '<subList><p><run><t>병합 첫 문단</t><tbl rowCnt="1" colCnt="1">'
        '<tr><tc><cellAddr rowAddr="0" colAddr="0"/><cellSpan rowSpan="1" colSpan="1"/>'
        '<subList><p><run><t>중첩 셀</t></run></p></subList></tc></tr></tbl>'
        '<t>중첩표 다음</t></run></p><p><run><t>병합 둘째 문단</t></run></p></subList></tc>'
        '<tc><cellAddr rowAddr="0" colAddr="3"/><cellSpan rowSpan="1" colSpan="1"/>'
        '<subList><p><run><t>병합 옆 셀</t></run></p></subList></tc></tr><tr/>'
        '<tr><tc><cellAddr rowAddr="2" colAddr="1"/><cellSpan rowSpan="1" colSpan="1"/>'
        '<subList><p><run><t>병합 아래 셀</t></run></p></subList></tc></tr>'
        '</tbl></run></p><p><run><t>표 다음 본문</t></run></p></section>'
    )
    xml_package = io.BytesIO()
    with zipfile.ZipFile(xml_package, "w") as package:
        package.writestr("Contents/section0.xml", xml)
    return raw.getvalue(), xml_package.getvalue()


def test_hwp_and_hwpx_model_json_match_for_merged_and_inline_nested_table(env):
    client, provider, store = env
    hwp, hwpx = complex_hangul_pair()
    sid = upload(client, "merged.hwp", hwp)
    client.put(f"/api/files/{sid}/permission", json={"enabled": True}).raise_for_status()
    run(client, chat(client), "현재 요청", files=[sid])
    info = transmitted_attachment(provider.inputs[0][-1], sid)
    merged = {"row": "0", "col": "0", "rowSpan": "2", "colSpan": "3", "table": 1}
    assert [(p["body"], p.get("cell")) for p in info["passages"]] == [
        ("캡션", None),
        ("병합 첫 문단", merged),
        ("중첩 셀", {"row": "0", "col": "0", "rowSpan": "1", "colSpan": "1", "table": 2,
                   "parentCell": {"table": 1, "row": "0", "col": "0"}}),
        ("중첩표 다음", merged),
        ("병합 둘째 문단", merged),
        ("병합 옆 셀", {"row": "0", "col": "3", "rowSpan": "1", "colSpan": "1", "table": 1}),
        ("병합 아래 셀", {"row": "2", "col": "1", "rowSpan": "1", "colSpan": "1", "table": 1}),
        ("표 다음 본문", None),
    ]
    with store.db() as db:
        rows = db.execute("select structure from blocks where source=? order by n", (sid,))
        outer, inner = [json.loads(row[0])["cell"]["locator"] for row in list(rows)[1:3]]
        assert outer != inner
    xml_sid = upload(client, "merged.hwpx", hwpx)
    client.put(f"/api/files/{xml_sid}/permission", json={"enabled": True}).raise_for_status()
    run(client, chat(client), "현재 요청", files=[xml_sid])
    xml_info = transmitted_attachment(provider.inputs[-1][-1], xml_sid)
    assert xml_info["passages"] == info["passages"]


def test_hwp_rejects_invalid_span_and_keeps_coordinates_on_split_passages(monkeypatch):
    blocks = _Blocks()
    section = (
        hwp_table(1, 2, 1)
        + hwp_cell(2, 0, 0, row_span=2) + hwp_paragraph(2, "가" * 10001)
        + hwp_cell(2, 1, 0, row_span=2) + hwp_paragraph(2, "잘못된 병합")
    )
    _hwp_section(section, "BodyText/Section0", blocks)
    assert blocks.warnings == {"hwp_table_structure_partial"}
    assert "cell" not in blocks.items[-1]
    monkeypatch.setattr("galpi.backend.materials.structured", lambda *_: {"blocks": blocks.items})
    _, passages = parsed_blocks("extended.hwp", b"")
    assert [len(p["text"]) for p in passages[:2]] == [10000, 1]
    assert passages[0]["cell"] == passages[1]["cell"] == blocks.items[0]["cell"]


def test_hwp_and_hwpx_render_equivalent_bold_runs_and_nested_line_breaks():
    # Offset 4 follows a supplementary character, measured in UTF-16 code units.
    text = "앞 😀굵*게\n줄 끝"
    raw = hwp_paragraph(0, text) + hwp_record(
        68, 1, b"".join(struct.pack("<II", offset, style)
                        for offset, style in [(0, 0), (4, 1), (6, 2), (9, 0)]),
    )
    hwp = _Blocks()
    _hwp_section(raw, "BodyText/Section0", hwp, {1, 2})

    binary = io.BytesIO()
    with zipfile.ZipFile(binary, "w") as package:
        package.writestr(
            "Contents/header.xml",
            '<head><charPr id="1"><bold/></charPr><charPr id="2"><bold/></charPr></head>',
        )
        package.writestr(
            "Contents/section0.xml",
            '<section><p><run><t>앞 😀</t></run>'
            '<run charPrIDRef="1"><t>굵*</t></run>'
            '<run charPrIDRef="2"><t>게<lineBreak/>줄</t></run>'
            '<run><t> 끝</t></run></p></section>',
        )
    hwpx = extract("styled.hwpx", binary.getvalue())["blocks"][0]
    assert hwp.items[0]["text"] == hwpx["text"] == text
    assert hwp.items[0]["gfm"] == hwpx["gfm"] == "앞 😀**굵\\*게**\n**줄** 끝"


def test_reindex_keeps_old_hangul_rendering_with_changed_locations(env, monkeypatch):
    client, _, store = env
    sid = upload(client, "historical.hwpx", hwpx())
    client.put(f"/api/files/{sid}/permission", json={"enabled": True}).raise_for_status()
    with store.db() as db:
        owner = db.execute("select owner from sources where id=?", (sid,)).fetchone()[0]
        db.execute("update blocks set body=? where source=? and n=1", ("저장된 이전 본문", sid))
        db.execute("update blocks set loc=? where source=? and n=1", ("old-inline-paragraph", sid))
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "kanana")
    monkeypatch.setattr(reindex, "encoder", lambda: True)

    def embed(_, texts):
        assert sorted(texts) == sorted(["저장된 이전 본문", "병합 셀"])
        return [bytes(reindex.contract().dim * 8) for _ in texts]

    monkeypatch.setattr(reindex, "document_vectors", embed)
    assert reindex.rebuild(store, owner)["updated_blocks"] == 2
    with store.db() as db:
        row = db.execute("select loc,body from blocks where source=? and n=1", (sid,)).fetchone()
        assert tuple(row) == ("old-inline-paragraph", "저장된 이전 본문")


def test_stored_markdown_blocks_remain_addressable_in_json_and_reindex(env, monkeypatch):
    client, provider, store = env
    sid = upload(client, "historical.hwpx", hwpx())
    client.put(f"/api/files/{sid}/permission", json={"enabled": True}).raise_for_status()
    locator, stored = "kordoc/markdown/lines-1-3", "# 이전 자료\n\n저장 본문\n"
    with store.db() as db:
        owner = db.execute("select owner from sources where id=?", (sid,)).fetchone()[0]
        db.execute("delete from blocks where source=?", (sid,))
        db.execute(
            "insert into blocks(source,n,loc,body,structure) values(?,1,?,?,?)",
            (sid, locator, stored, "{}"),
        )

    run(client, chat(client), "현재 요청", files=[sid])
    info = transmitted_attachment(provider.inputs[0][-1], sid)
    assert info["passages"][0]["body"] == stored
    assert info["passages"][0]["ref"].startswith("S")
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "kanana")
    monkeypatch.setattr(reindex, "encoder", lambda: True)

    def embed(name, texts):
        assert name == "historical.hwpx" and texts == [stored]
        return [bytes(reindex.contract().dim * 8)]

    monkeypatch.setattr(reindex, "document_vectors", embed)
    assert reindex.rebuild(store, owner)["updated_blocks"] == 1
    with store.db() as db:
        assert tuple(db.execute("select loc,body from blocks where source=?", (sid,))
                     .fetchone()) == (locator, stored)
