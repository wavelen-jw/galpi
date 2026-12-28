from base64 import b64decode
from io import BytesIO

from openpyxl import load_workbook, Workbook
import pytest
from starlette.exceptions import HTTPException

from galpi import plugin_sheets
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_plugin_bridge import command, bridge
from tests.galpi.test_plugins import URL, upload
from tests.galpi.test_plugin_saved_work import work
from tests.galpi.test_website import site


def test_sheet_access_is_session_bound_and_export_is_literal(browsers):
    user, other = browsers(), browsers()
    register(user)
    register(other, SECOND)
    item = upload(user, "create", permissions=["sheet.read","sheet.write"]).json()
    run = command(user, item, "run").json()["run"]
    rows = [["기관", "번호"], ["=1+1", "001"]]
    req = dict(action="sheet.write", run=run, rows=rows, format="xlsx")
    assert other.post(URL, json=req).status_code == 403
    content = b64decode(user.post(URL, json=req).json()["base64"])
    assert load_workbook(BytesIO(content)).active["A2"].data_type == "s"
    assert b'"\'=1+1"' in b64decode(plugin_sheets.write(rows,"csv")["base64"])
    def read(key):
        return user.post(URL, data=dict(action="sheet.read",run=key,format="xlsx",index="0"),
                         files={"file":("test.xlsx",content)})
    assert read(run).json()["rows"] == rows
    limited = upload(user, "create").json()
    assert read(command(user,limited,"run").json()["run"]).status_code == 403
    user.post(URL,json=dict(action="release",run=run))
    assert not read(run).is_success


def test_sheet_excludes_hidden_and_formulas():
    book = Workbook()
    book.active.append(["=2+2"])
    for hidden in (False, True):
        if hidden:
            book.active["A1"]="private"
            book.active.row_dimensions[1].hidden=True
        buf=BytesIO()
        book.save(buf)
        with pytest.raises(HTTPException):
            plugin_sheets.read(buf.getvalue(),"xlsx",0)


def test_private_values_are_not_saved_or_echoed(browsers):
    user=browsers()
    register(user)
    item=upload(user,"create",permissions=["storage"]).json()
    run=command(user,item,"run").json()["run"]
    for value in ("synthetic@example.invalid","010-0000-0000","계좌번호 123-1234-5678", {"phone":"123"}):
        response=bridge(user,run,"storage.set",action="storage",key="memo",value=value)
        assert response.status_code==400 and str(value) not in response.text
        draft=dict(fields={},state=dict(v=1,rows=[[value]]),updated=1)
        work(user,"save",run=run,draft=draft,revision="",status=400)
    assert not work(user)["items"]
    draft=dict(fields={},state=dict(v=1,rows=[["예산", 1234567890123]]*4000),updated=1)
    assert work(user,"save",run=run,draft=draft,revision="")["item"]


def test_typed_export_keeps_identifiers_and_never_runs_formulas():
    rows=[["번호","금액","작성일","메모"],["001","20000","2026-01-01","=3+2"]]
    content=plugin_sheets.write(rows,"xlsx",["text","number","date","text"])
    sheet=load_workbook(BytesIO(b64decode(content["base64"]))).active
    assert sheet["A2"].value=="001" and sheet["B2"].value==20000
    assert sheet["C2"].value.isoformat().startswith("2026-01-01")
    assert sheet["D2"].data_type=="s"
