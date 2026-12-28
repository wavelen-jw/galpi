"""Local file parsing in Chrome without uploading worksheet bytes."""
from base64 import b64encode
from datetime import date
from io import BytesIO
from pathlib import Path
import shutil
import subprocess

from openpyxl import Workbook
import pytest

from tests.galpi.test_plugin_examples import sandbox


def test_browser_local_workbook_date_csv_and_refusals(sandbox):
    page,_=sandbox
    if not shutil.which("node") or subprocess.run(
            ["node","-e","require.resolve('typescript')"],capture_output=True).returncode:
        pytest.skip("requires the web build dependencies")
    source=subprocess.check_output(["node","-e", """
        const ts=require("typescript");
        const source=require("fs").readFileSync("web/localSheet.ts","utf8");
        process.stdout.write(ts.transpile(source,{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}));
    """],cwd=Path(__file__).resolve().parents[2],text=True)
    page.evaluate("()=>{const exports={};"+source+";window.readSheet=exports.readLocalSheet}")
    def parse(raw,name="data.xlsx"):
        return page.evaluate("""async ([data,name])=>{
          const file=new File([Uint8Array.from(atob(data),s=>s.charCodeAt(0))],name);
          try{return await window.readSheet(file,0);}catch(e){return {error:e.message};}
        }""",[b64encode(raw).decode(),name])
    book=Workbook()
    sheet=book.active
    def read():
        stream=BytesIO()
        book.save(stream)
        return parse(stream.getvalue())
    sheet.merge_cells("A1:C1")
    sheet["A1"]="업무 대장"
    sheet.append(["사업","기준일","달성률"])
    sheet.append(["가람",date(2026,3,2),0.125])
    sheet["C3"].number_format="0.0%"
    private=book.create_sheet("비공개")
    private.sheet_state="hidden"
    private.append(["미선택 값"])
    grid=read()
    assert grid["rows"][2]==["가람","2026-03-02","12.5%"]
    assert "비공개" not in str(grid) and "미선택" not in str(grid)
    sheet.row_dimensions[3].hidden=True
    assert "숨긴" in read()["error"]
    sheet.row_dimensions[3].hidden=False
    sheet["A3"]="=1+2"
    assert "수식" in read()["error"]
    csv='부서,금액\r\n"총무,정책","1,000"\r\n'
    assert parse(csv.encode("cp949"),"data.csv")["rows"][-1]==["총무,정책","1,000"]
    assert "error" in parse(b'"unfinished',"data.csv")
    assert "error" in parse(b'not a workbook')
