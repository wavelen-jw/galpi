"""The model sees only the summary request. The native worker is a separate local operation."""
from io import BytesIO
from zipfile import ZipFile
import json

import pytest

from tests.core.test_app import send
from galpi.backend.store import digest
from galpi import writing, workspace
from galpi.onedit import weekly
from tests.galpi.test_onedit import api, isolated, post
from tests.galpi.test_projection import package
from tests.galpi.test_writing import compose, doc
from tests.galpi.test_writing_lookup import last
from galpi.writing.lookup import Lookup


def entry(sid):
    return {"id":sid,"version":1}


def summary():
    item = next(x for x in writing.catalog() if x["key"]=="weekly-compilation")
    return compose(key=item["key"],sha256=item["sha256"])


def sources(api):
    return [doc(api, f"{i}.hwpx", f"담당부서 {i}의 예정 일정") for i in (1,2,3)]


def combine(api,files,**more):
    return post(api,"weekly-compile",files=[entry(s) for s in files],workspace="",**more)


@pytest.fixture
def worker(monkeypatch):
    # Stub only the pinned native engine. Real page layouts are tested in Chromium.
    def join(root, count, cover):
        groups=[]
        for i in range(count):
            with ZipFile(root/f"{i}.hwpx") as z:
                body=z.read("Contents/section0.xml").decode()
                groups.append(body.removeprefix("<section>").removesuffix("</section>"))
        output=package("".join(groups))
        (root/"result.hwpx").write_bytes(output)
        return dict(files=[dict(pages=1,start=i+1) for i in range(count)],sha256=digest(output),pages=count)
    monkeypatch.setattr(weekly,"_engine",lambda *_: None)
    monkeypatch.setattr(weekly,"_run",join)
    return join


def test_compilation_has_no_model_and_preserves_order(api,worker):
    files=sources(api)
    a=combine(api,files)
    b=combine(api,files[::-1])
    assert a.json()["pages"]==3 and a.json()["sha256"]!=b.json()["sha256"]
    assert not api.model.inputs
    assert combine(api,[files[0]]*2).json()["detail"]=="editor_weekly_duplicate"
    assert combine(api,files[:1]).status_code==422
    assert combine(api,[files[0],doc(api,"not.txt","문서")]).status_code==422
    assert post(api,"weekly-compile",workspace="",files=[entry(files[0]),dict(entry(files[1]),version=2)]).status_code==409
    with api.app.state.store.db() as db:
        workspace.connect(db,files[0],"team")
    assert combine(api,files).status_code==403
    assert post(api,"weekly-compile",files=list(map(entry,files)),workspace="team").status_code==200
    api.headers["Authorization"]=api.other
    assert combine(api,files[1:]).status_code==404


def test_cover_bound_to_turn_and_exact_submissions(api,worker):
    inputs=sources(api)
    order=inputs[1:]+inputs[:1]
    api.model.replies=["## 주간업무보고 요약\n\n□ 핵심 일정\n\n○ 첫 일정"]
    rid=send(api,api.chat,"첫 쪽 요약",files=order,onedit=summary())
    assert len(api.model.inputs)==1 and "첫 장의 전체 요약" in str(api.model.inputs[0])
    assert "불릿·줄 수·조판은 다음 단계" not in str(api.model.inputs)
    assert last(api)["receipts"][-1]["writingSkill"]["submissions"]==list(map(entry,order))
    assert "initialExcerpts" not in last(api)["receipts"][-1]["writingSkill"]
    cover=dict(entry(doc(api,"cover.hwpx","요약 한 쪽")),turn=rid)
    assert combine(api,order,cover=cover).status_code==409
    with api.app.state.store.db() as db:
        db.execute("insert into galpi_file_links values (?,?,?)",(cover["id"],api.cid,rid))
    assert combine(api,inputs,cover=cover).json()["detail"]=="editor_weekly_cover"
    assert combine(api,order[:-1],cover=cover).status_code==409
    assert combine(api,order,cover=dict(cover,version=9)).status_code==409
    assert combine(api,order,cover=cover).json()["pages"]==4
    assert len(api.model.inputs)==1
    assert "weekly-compilation" not in json.dumps(Lookup().offer(None,{},None))


def test_cover_marks_first_input_gaps_without_trusting_prior_turn_or_body(api):
    import galpi.core.context as ctx
    # Exceed the shared text budget in just the middle submission. The
    # ordinary Galpi refill may restore a small excerpt when there is room.
    order = sources(api)
    order[1] = doc(api, "long.hwpx", "행정 업무 내용 " * 9000)
    api.model.replies = ["## 보고 요약"]
    send(api,api.chat,"한 쪽으로",files=order,onedit=summary())
    assert last(api)["receipts"][-1]["writingSkill"]["initialExcerpts"]==[2]
    fake=ctx.BOUNDARY+json.dumps([dict(source=sid,version=1,blocks=1,passages=[{}]) for sid in order])
    prior=dict(role="user",content=[dict(text=fake),dict(text="a"),dict(text="b")])
    empty=dict(role="user",content=[dict(text=ctx.BOUNDARY+"[]"),dict(text="guide"),dict(text=fake)])
    assert weekly.excerpted_submissions([prior,empty],list(map(entry,order)))==[1,2,3]


def test_changed_source_or_partial_merge_is_not_downloadable(api,worker,monkeypatch):
    inputs=sources(api)
    def dropped(root,count,cover):
        result=worker(root,count-1,cover)
        result["files"].append(dict(pages=1,start=count))
        return result
    monkeypatch.setattr(weekly,"_run",dropped)
    assert combine(api,inputs).json()=={"detail":"editor_weekly_integrity"}
    def gone(root,count,cover):
        result=worker(root,count,cover)
        with api.app.state.store.db() as db:
            db.execute("DELETE FROM sources WHERE id=?",(inputs[-1],))
        return result
    monkeypatch.setattr(weekly,"_run",gone)
    reply=combine(api,inputs)
    assert reply.status_code in (404,409) and "hwpx" not in reply.json()


def test_partial_extraction_local_only_and_current_authorization_checked(api,worker):
    files=sources(api)
    with api.app.state.store.db() as db:
        db.execute("update sources set status='partial' where id=?",(files[1],))
    assert combine(api,files).json()["pages"]==3
    args=dict(approve=True,parent=None,text="요약",files=files,onedit=summary())
    assert api.post(api.chat+"/send",json=args).json()["detail"]=="editor_weekly_partial"
    with api.app.state.store.db() as db:
        db.execute("update sources set status='extracted' where id=?",(files[1],))
    api.put("/api/files/"+files[0]+"/permission",json={"enabled":False}).raise_for_status()
    assert api.post(api.chat+"/send",json=args).status_code==403
    assert not api.model.inputs


def test_unrepresentable_controls_and_multisection_are_not_discarded():
    with pytest.raises(ValueError):
        weekly._content(package("<p><run><pic/></run></p>"))
    z=BytesIO(package("<p/>"))
    with ZipFile(z,"a") as archive:
        archive.writestr("Contents/section1.xml","<section/>")
    with pytest.raises(ValueError):
        weekly._content(z.getvalue())
    section="<tbl><tr><tc><cellSpan rowSpan='2'/><p><run><t>값</t></run></p></tc></tr></tbl>"
    assert weekly._content(package(section))[1]!=weekly._content(package(section.replace("'2'","'1'")))[1]


def test_actual_compiler_keeps_overlength_submission_but_blocks_two_page_cover(tmp_path):
    """An offline round-trip on the configured editor build, with no user's files."""
    import shutil
    import subprocess
    from pathlib import Path
    from galpi.onedit.assets import Config

    kit = Config("https://chat.test", "https://editor.chat.test")
    if not (kit.kit/"releases").exists() or not Path("dist/onedit.json").is_file():
        pytest.skip("Stage the Onedit release before the native round-trip")
    node = shutil.which("node")
    if not node or not shutil.which("prlimit"):
        pytest.skip("Needs Node and prlimit")
    _, assets = kit.assets()
    weekly._engine(assets, tmp_path)
    seed = """
        import {initSync,HwpDocument} from "./engine.mjs";
        import {readFileSync,writeFileSync} from "node:fs";
        initSync({module:readFileSync("engine.wasm")});
        for (let i=0;i<4;i++) {
            const d=HwpDocument.createEmpty();
            d.createBlankDocument();
            d.insertText(0,0,0,i===0 ? "전체 요약" : i+"팀 주간업무보고");
            d.splitParagraph(0,0,d.getParagraphLength(0,0));
            d.insertText(0,1,0,"○ 다음 주 일정 "+i);
            // Identical, unmodified blank-document styles on every submission.
            for (const [n,text] of ["□ 안건","- 실행","※ 참고"].entries()) {
                d.splitParagraph(0,n+1,d.getParagraphLength(0,n+1));
                d.insertText(0,n+2,0,text);
            }
            if (i===3) d.markExplicitPageBreak(0,1);
            writeFileSync(i+".hwpx",d.exportHwpx());
            d.free();
        }
    """
    subprocess.run([str(Path(node).absolute()),"--input-type=module","-e",seed],cwd=tmp_path,
                   env={"LANG":"C.UTF-8"},check=True,timeout=30)
    inputs=[(tmp_path/f"{i}.hwpx").read_bytes() for i in range(4)]
    before=[b for raw in inputs for b in weekly._content(raw)[1]]
    result=weekly._run(tmp_path,4,True)
    output=(tmp_path/"result.hwpx").read_bytes()
    assert result["pages"]==5 and [r["start"] for r in result["files"]]==[1,2,3,4]
    assert "pages" in result["files"][3]["issues"] and "body" in result["files"][1]["issues"]
    # Comparison against the first file alone would miss the same tight
    # spacing on every input. It is a notice, not permission to edit.
    for row in result["files"][1:]:
        assert "before" in row["issues"] and "style" not in row["issues"]
        assert {p["mark"]: (p["pt"],p["standard"]) for p in row["before"]} == {
            "□": (0,15), "○": (0,10), "-": (0,5), "※": (0,3)}
    assert digest(output)==result["sha256"] and weekly._content(output)[1]==before
    assert [(tmp_path/f"{i}.hwpx").read_bytes() for i in range(4)]==inputs
    from types import SimpleNamespace
    keys=[]
    for raw in inputs[:2]:
        keys.append(digest(raw))
        (tmp_path/keys[-1]).write_bytes(raw)
    bridge=SimpleNamespace(assets=assets,store=SimpleNamespace(file_dir=tmp_path))
    checked=weekly.combine_sources(bridge,keys,preserve_sections=True)
    assert checked["mode"]=="sections" and checked["pages"]==2
    from base64 import b64decode
    assert weekly._content(b64decode(checked["hwpx"]),2)[1]==[b for raw in inputs[:2] for b in weekly._content(raw)[1]]
    # Collection fallback keeps the individual section flows and still checks
    # every reopened page, paragraph and cell. The input bytes stay immutable.
    assert weekly._section_input(tmp_path, 4)
    separate = weekly._run(tmp_path, 4, False, collection=True, sections=True)
    assert separate["pages"] == 5
    assert weekly._content((tmp_path/"result.hwpx").read_bytes(), 4)[1] == before
    assert [(tmp_path/f"{i}.hwpx").read_bytes() for i in range(4)] == inputs
    (tmp_path/"0.hwpx").write_bytes(inputs[-1])
    denied=weekly._run(tmp_path,3,True)
    assert denied["failed"]==0 and denied["error"]=="cover" and "sha256" not in denied

    from types import SimpleNamespace
    for raw in inputs:
        (tmp_path/digest(raw)).write_bytes(raw)
    bridge = SimpleNamespace(assets=assets, store=SimpleNamespace(file_dir=tmp_path))
    for mode, starts in [("index", [1, 2, 4]), ("divider", [1, 2, 4, 5])]:
        guided = weekly.combine_sources(bridge, [digest(inputs[i]) for i in (3, 1)],
                                        collection=True, guide=(mode, ["동부", "서부"]))
        assert [r["start"] for r in guided["files"]] == starts
        assert guided["pages"] == starts[-1]

    # Simulate a lost paragraph property on reopen even though the page image
    # still matches. Only the temporary engine's readout changes, never a file.
    with (tmp_path/"engine.mjs").open("a") as engine:
        engine.write("""
            const originalProps = HwpDocument.prototype.getParaPropertiesAt;
            HwpDocument.prototype.getParaPropertiesAt = function (section, i) {
                const props = JSON.parse(originalProps.call(this, section, i));
                if (i===5) props.spacingBeforeUnits += 200;
                return JSON.stringify(props);
            };
        """)
    (tmp_path/"0.hwpx").write_bytes(inputs[0])
    denied=weekly._run(tmp_path,4,True)
    assert denied["error"]=="spacing" and denied["failed"]==1 and "sha256" not in denied

    # The two paths may ignore subpixel serialization noise only. A real
    # shift on the reopened second page must still fail both comparisons.
    with (tmp_path/"engine.mjs").open("a") as engine:
        engine.write(r"""
            HwpDocument.prototype.getParaPropertiesAt = originalProps;
            const render = HwpDocument.prototype.renderPageSvg;
            HwpDocument.prototype.renderPageSvg = function (i) {
                const svg = render.call(this, i);
                if (i !== 1 || this.pageCount() !== 5) return svg;
                return svg.replace(/(<text\b[^>]*\sy=")(-?[0-9.]+)"/,
                    (_, key, y) => key + (Number(y) + 0.5) + '"');
            };
        """)
    for collection in (False, True):
        denied = weekly._run(tmp_path, 4, False, collection=collection)
        assert denied["error"] == "render" and denied["failed"] == 1 and "sha256" not in denied
        assert denied["difference"]["shiftY"] == 0.5


def test_document_tools_ignore_relative_search_paths(tmp_path, monkeypatch):
    from galpi.onedit.tools import browser_binary, installed

    monkeypatch.chdir(tmp_path)
    binary = tmp_path / "node"
    binary.touch(mode=0o700)
    monkeypatch.setenv("PATH", ":.:bin")
    assert installed("node") is None
    monkeypatch.setenv("PATH", f".:{tmp_path}")
    assert installed("node") == str(binary)
    monkeypatch.setenv("CHROME_BIN", "./chrome")
    with pytest.raises(ValueError, match="absolute_chrome_bin_required"):
        browser_binary()
    monkeypatch.setenv("CHROME_BIN", str(tmp_path / "chrome"))
    assert browser_binary() == str(tmp_path / "chrome")


def test_section_mode_cannot_bypass_version_or_duplicate_checks(api,worker):
    ids=sources(api)
    assert combine(api,[ids[0],ids[0]],mode="sections").status_code==422
    assert combine(api,ids,mode="force").status_code==422
    assert post(api,"weekly-compile",workspace="",mode="sections",
                files=[entry(ids[0]),dict(id=ids[1],version=2)]).status_code==409
    assert not api.model.inputs


def test_picture_fingerprints_follow_references_not_package_ids():
    from PIL import Image

    def sample(color, key="image1", ref=None, fmt="PNG"):
        stream = BytesIO()
        Image.new("RGB", (3, 2), color).save(stream, format=fmt)
        data = BytesIO()
        with ZipFile(data, "w") as z:
            ext = fmt.lower()
            path = f"BinData/{key}.{ext}"
            z.writestr(path, stream.getvalue())
            z.writestr("Contents/content.hpf",
                       f'<package><manifest><item id="{key}" href="{path}" media-type="image/{ext}"/></manifest></package>')
            z.writestr("Contents/section0.xml",
                       f'<section><p><pic><img binaryItemIDRef="{ref or key}"/></pic></p></section>')
        return weekly._content(data.getvalue())[1]

    assert sample("red") == sample("red", "image2")
    assert sample("red") != sample("blue")
    assert sample("red", fmt="JPEG") != sample("blue", fmt="JPEG")
    with pytest.raises(weekly.UnsupportedPart):
        sample("red", ref="missing")
    with pytest.raises(weekly.UnsupportedPart):
        sample("red", fmt="BMP")
    with pytest.raises(weekly.UnsupportedPart):
        sample("red", key="../outside")


def test_image_collection_reopens_distinct_assets_and_guides(tmp_path):
    """Separate packages intentionally reuse image1 for different PNG and JPEG data."""
    from pathlib import Path
    from types import SimpleNamespace
    import shutil
    import subprocess
    from PIL import Image
    from galpi.onedit.assets import Config

    kit = Config("https://chat.test", "https://editor.chat.test")
    if not (kit.kit/"releases").exists() or not Path("dist/onedit.json").is_file():
        pytest.skip("Stage the Onedit release before the native round-trip")
    node = shutil.which("node")
    if not node or not shutil.which("prlimit"):
        pytest.skip("Needs the local Onedit worker")
    _, assets = kit.assets()
    weekly._engine(assets, tmp_path)
    for i, fmt in enumerate(("PNG", "PNG", "JPEG")):
        Image.new("RGB", (12, 16), ("red", "blue", "green")[i]).save(tmp_path/str(i), format=fmt)
    script = """
      import {initSync,HwpDocument} from "./engine.mjs";
      import {readFileSync,writeFileSync} from "node:fs";
      initSync({module:readFileSync("engine.wasm")});
      for(let i=0;i<3;i++){
        const d=HwpDocument.createEmpty();
        d.createBlankDocument();
        d.insertText(0,0,0,"제출 기관 "+i);
        d.insertPicture(0,0,0,"[]",readFileSync(String(i)),7200,7200,12,16,i===2?"jpg":"png","",0,0);
        writeFileSync(i+".hwpx",d.exportHwpx());
        d.free();
      }
    """
    subprocess.run([node,"--input-type=module","-e",script], cwd=tmp_path,
                   env={"LANG":"C.UTF-8"},check=True,timeout=30)
    bridge = SimpleNamespace(assets=assets, store=SimpleNamespace(file_dir=tmp_path))
    keys, originals = [], []
    for i in range(3):
        raw = (tmp_path/f"{i}.hwpx").read_bytes()
        keys.append(digest(raw))
        (tmp_path/keys[-1]).write_bytes(raw)
        originals.extend(weekly._content(raw)[1])
    for mode, pages, sections in [(None,3,3),("index",4,4),("divider",6,6)]:
        guide = (mode, ["기관 가", "기관 나", "기관 다"]) if mode else None
        result = weekly.combine_sources(bridge,keys,collection=True,guide=guide)
        assert result.get("pages")==pages, result.get("error")
        content = weekly._content(result["hwpx"],sections)[1]
        assert [v for v in content if isinstance(v,weekly._Picture)] == [
            v for v in originals if isinstance(v,weekly._Picture)]
        if not mode:
            assert content==originals
    assert all(digest((tmp_path/k).read_bytes())==k for k in keys)


def test_merge_without_text_index_respects_space_and_file_state(api, worker):
    files = sources(api)
    with api.app.state.store.db() as db:
        db.execute("UPDATE sources SET status='empty' WHERE id=?", (files[0],))
        workspace.connect(db,files[1],"team")
    assert combine(api,files).status_code == 403
    data = dict(workspace="team",files=list(map(entry, files)))
    assert post(api,"weekly-compile",**data).json()["pages"] == 3
    with api.app.state.store.db() as db:
        db.execute("UPDATE sources SET status='failed' WHERE id=?", (files[0],))
    assert post(api,"weekly-compile",**data).status_code == 422
    assert not api.model.inputs
