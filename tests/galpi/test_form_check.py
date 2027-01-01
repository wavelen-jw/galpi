"""The check uses the real fill path and never publishes a sample or the original."""
from io import BytesIO
from zipfile import ZipFile
from lxml import etree
from base64 import b64decode
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from galpi.backend.store import digest
from galpi.onedit import skill_form, form_check, layout_map, weekly


def source(*, inline=1, protect=0, extra=""):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/header.xml", f"""<head>
            <charPr id="0" height="600" textColor="#000000"/>
            <charPr id="1" height="1400" textColor="#000000"/>
            <charPr id="2" height="1600" textColor="#FFFFFF"/>
            <charPr id="3" height="1300" textColor="#000000"><bold/></charPr>
            <charPr id="4" height="1400" textColor="#000000"/>{extra}</head>""")
        z.writestr("Contents/section0.xml", f"""<section>
            <p><run><t>지난 제목</t></run></p>
            <p><run><tbl><pos treatAsChar="{inline}"/><tr>
            <tc protect="{protect}"><cellAddr rowAddr="0" colAddr="0"/>
            <subList><p styleIDRef="7" paraPrIDRef="3" pageBreak="1">
            <run charPrIDRef="0"><t>지난 본문</t></run></p></subList>
            </tc></tr></tbl></run></p>
            <p><run><t>고정 표지</t></run></p></section>""")
    return out.getvalue()


def link(monkeypatch, raw, **rule):
    monkeypatch.setattr(layout_map, "read_source", lambda *args: (raw, digest(raw)))
    return dict(handle="local", sha256=digest(raw), slots={"P0_0": "제목", "P0_2": "본문"},
                properties={"P0_2": rule} if rule else {})


def section(data):
    with ZipFile(BytesIO(data)) as z:
        return etree.fromstring(z.read("Contents/section0.xml"))




def host(assets=None):
    return SimpleNamespace(store=SimpleNamespace(db=nullcontext), assets=assets or {})


def test_synthetic_copies_cover_absent_subtitle_long_dates_and_long_body(tmp_path):
    spec = {"slots": {"P0_0": "제목", "P0_2": "본문", "P0_3": "부제"}, "properties": {"P0_2": {"lead": "hanging"}}}
    form_check._inputs(tmp_path, source(), spec, True)
    cases = json.loads((tmp_path/"cases.json").read_text())
    assert len(cases) == 3 and not any(x["issues"] for x in cases)
    short, extended, body = ["".join(section((tmp_path/f"{i}.hwpx").read_bytes()).itertext()) for i in range(3)]
    assert "지난" not in short and "고정 표지" not in short and "3월 17일 오전 10시" in short
    assert "신청 기간 안에" not in short and "신청 기간 안에" in extended and "장비가 필요한" in extended
    assert "시범 운영을 마친 뒤" in body and "2028년 11월 13일 조간" in extended
    # A missing value kept by the owner is different from a blank subtitle.
    spec["properties"]["P0_3"] = {"missing": "original"}
    form_check._inputs(tmp_path, source(), spec, True)
    first = json.loads((tmp_path/"cases.json").read_text())[0]
    assert first["issues"][0]["kind"] == "retained" and first["issues"][0]["id"] == "P0_3"
    assert "고정 표지" not in json.dumps(first, ensure_ascii=False)


def test_non_press_form_and_unmapped_lead(tmp_path):
    fields = {"slots": {"P0_0": "프로젝트", "P0_2": "책임 부서"}}
    form_check._inputs(tmp_path, source(), fields, False)
    cases = json.loads((tmp_path/"cases.json").read_text())
    assert all(not x["issues"] and len(x["probes"]) == 2 for x in cases)
    assert "보도" not in "".join(section((tmp_path/"0.hwpx").read_bytes()).itertext())
    form_check._inputs(tmp_path, source(), {"slots": {"P0_0": "제목", "P0_2": "본문"}}, True)
    for c in json.loads((tmp_path/"cases.json").read_text()):
        assert any(i["kind"] == "missing" and i["id"] == "P0_2" for i in c["issues"])


def test_check_rejects_other_owner_stale_source_and_changed_access(monkeypatch):
    raw = source()
    spec = link(monkeypatch, raw)
    payload = {"mapping": spec}
    calls = []
    def lookup(store, db, owner, handle, prefix):
        if owner != "creator":
            raise HTTPException(409, "editor_template_gone")
        calls.append(handle)
        return raw, digest(raw if len(calls) == 1 else b"other")
    monkeypatch.setattr(layout_map, "read_source", lookup)
    monkeypatch.setattr(weekly, "_engine", lambda *_: None)
    monkeypatch.setattr(weekly, "_worker", lambda *_: [])
    for owner in ("colleague", "creator", "creator"):
        with pytest.raises(HTTPException) as exc:
            skill_form.check_form(host(), owner, payload)
        assert exc.value.status_code == 409
    assert len(calls) == 3
    for bad in (None, {**payload, "prompt": "금지"}, {**payload, "press": 1}):
        with pytest.raises(HTTPException) as exc:
            skill_form.check_form(host(), "creator", bad)
        assert exc.value.status_code == 422


def test_onedit_measures_overrun_overlap_missing_and_incomplete(tmp_path):
    if not shutil.which("node") or not shutil.which("prlimit"):
        pytest.skip("Node worker required")
    # Supply a deterministic page tree including a missing word, a crossed
    # table line, one clipped cell and one page with only a page number.
    (tmp_path/"engine.mjs").write_text("""
        export function initSync() {}
        export class HwpDocument {
          static openExternalDocument(bytes){
            const doc=new HwpDocument();
            doc.pages=bytes[0]??2;
            return doc;
          }
          pageCount(){return this.pages}
          renderPageSvg(){return '<svg></svg>'}
          getPageRenderTree(i){
            const bbox={x:0,y:0,h:300,w:300};
            const cell={type:'Cell',bbox:{x:0,y:0,w:45,h:10}, children:[
              {type:'TextRun',bbox:{x:0,y:0,w:50,h:12},text:'시험 제목'}]};
            const line={type:'Line',bbox:{x:0,y:8,w:80,h:0.48}};
            const footer={type:'Footer',children:[{type:'TextRun',text:'본문',bbox}]};
            return JSON.stringify({bbox,children:[{type:'Body',children:i?[]:[cell,line]},footer]})
          }
          free(){}
        }
    """)
    (tmp_path/"engine.wasm").touch()
    (tmp_path/"0.hwpx").touch()
    (tmp_path/"1.hwpx").write_bytes(bytes([32]))
    (tmp_path/"cases.json").write_text(json.dumps([
        {"name": "시험", "probes": [["P0_2", "시험 제목"], ["P0_3", "본문"]], "issues": []},
        {"name": "쪽수 제한", "probes": [["P0_3", "뒤쪽 본문"]], "issues": []}]))
    shutil.copy(Path(form_check.__file__).with_suffix(".mjs"), tmp_path)
    result, partial = weekly._worker(tmp_path, "form_check.mjs")
    assert partial["count"] == 32 and partial["checked"] == 12
    assert {x["kind"] for x in partial["issues"]} == {"review", "blank"}
    assert result["checked"] == result["count"] == 2
    assert len(result["more"]) == 1 and len(partial["more"]) == 2
    assert {(x["kind"], x.get("id"), x.get("page")) for x in result["issues"]} == {
        ("blank", None, 2), ("missing", "P0_3", None), ("overlap", "P0_2", 1), ("overflow", "P0_2", 1)}


def test_verified_engine_renders_fresh_synthetic_document(monkeypatch, tmp_path):
    runtime = Path(__file__).resolve().parents[2]/".onedit/current/runtime/assets"
    node = shutil.which("node")
    if not runtime.is_dir() or not node or not shutil.which("prlimit"):
        pytest.skip("Requires the pinned Onedit build")
    assets = {"/"+p.name: p.read_bytes() for p in runtime.glob("*-rhwp*") if p.is_file()}
    weekly._engine(assets, tmp_path)
    subprocess.run([node, "--input-type=module", "-e", """
      import {readFileSync, writeFileSync} from "node:fs";
      import {HwpDocument, initSync} from "./engine.mjs";
      initSync({module:readFileSync("engine.wasm")});
      const doc=HwpDocument.createEmpty();
      doc.createBlankDocument();
      doc.insertText(0,0,0,"기존 제목");
      doc.splitParagraph(0,0,doc.getParagraphLength(0,0));
      doc.insertText(0,1,0,"기존 본문");
      writeFileSync("original.hwpx",doc.exportHwpx());
      doc.free();
    """], cwd=tmp_path, check=True, timeout=20)
    raw = (tmp_path/"original.hwpx").read_bytes()
    spec = link(monkeypatch, raw)
    scan = layout_map.inspect(None, None, None, "local")
    title, body = [x["id"] for x in scan["items"]]
    spec.update(slots={title: "제목", body: "본문"}, properties={body: {"lead": "hanging"}})
    result = skill_form.check_form(host(assets), "owner", {"mapping": spec, "press": True})
    assert len(result["trials"]) == 3
    for trial in result["trials"]:
        assert trial["count"] == trial["checked"] > 0
        assert not trial["issues"]
        svg = b64decode(trial["svg"]).decode()
        assert "<svg" in svg and "기존" not in svg
