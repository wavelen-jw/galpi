import io
import zipfile
from datetime import datetime

import openpyxl
import pytest

from galpi.backend.materials import structured


def test_display_and_cache():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append([73, "73", datetime(2027, 3, 4), -12345, "=A1+1", "=A1-A1", "=A1"])
    for key, fmt in (("A1", "00000"), ("C1", "yyyy-mm-dd"), ("D1", "#,##0")):
        sheet[key].number_format = fmt
    raw, original = io.BytesIO(), io.BytesIO()
    book.save(raw)
    with zipfile.ZipFile(raw) as src, zipfile.ZipFile(original, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "xl/worksheets/sheet1.xml":
                data = data.replace(b"</f><v></v>", b"</f><v>74</v>", 1)
                data = data.replace(b"</f><v></v>", b"</f><v>0</v>", 1)
            dst.writestr(name, data)
    row, = structured("ledger.xlsx", original.getvalue())["blocks"]
    assert row["cells"] == ["00073", "73", "2027-03-04", "-12,345", "74", "0", ""]
    info = row["cell_info"]
    assert info["A1"]["stored"] == 73 and "B1" not in info
    assert info["E1"]["cached_result"] == 74 and info["E1"]["formula"] == "=A1+1"
    assert info["F1"]["cached_result"] == 0
    assert info["G1"]["cached_result"] is None and info["G1"]["cache_status"] == "unavailable"
    assert all(v in row["text"] for v in ("00073", "-12,345", "-12345", "=A1+1", "74"))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp949"])
def test_csv(encoding):
    data = '00073,사업,"환급, 확인"'.encode(encoding)
    assert structured("a.csv", data)["blocks"][0]["cells"] == ["00073", "사업", "환급, 확인"]


@pytest.mark.parametrize("bad", [b"a,\xff", b"a,\0", b"\xef\xbb\xbf" + "사업".encode("cp949")])
def test_invalid_encoding(bad):
    result = structured("a.csv", bad)
    assert not result["blocks"] and "table_encoding" in result["warnings"]
