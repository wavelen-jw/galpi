"""Transient worksheet interchange. Only the host sees the uploaded file."""
from base64 import b64encode
import csv
import re
from datetime import date, datetime, time
from io import BytesIO, StringIO
from zipfile import ZipFile

from defusedxml.ElementTree import iterparse
from openpyxl import load_workbook
from openpyxl.utils import coordinate_to_tuple
from starlette.exceptions import HTTPException
import xlsxwriter

from .plugin_privacy import guard

MAX_ROWS, MAX_COLS = 2001, 40


def _read_xlsx(raw, index):
    # Check expansion, sparse coordinates and hidden data before loading.
    with ZipFile(BytesIO(raw)) as archive:
        names = archive.namelist()
        if (len(names) > 200 or len(set(names)) != len(names)
                or sum(i.file_size for i in archive.infolist()) > 12_000_000):
            raise ValueError
        for name in names:
            if not name.endswith((".xml", ".rels")):
                continue
            with archive.open(name) as part:
                for _, element in iterparse(part, forbid_dtd=True):
                    tag = element.tag.split("}")[-1]
                    if tag in ("row", "col") and element.get("hidden") in ("1", "true"):
                        raise HTTPException(400, "숨긴 행·열을 제외한 사본을 사용하세요.")
                    if tag == "c" and element.get("r"):
                        row, col = coordinate_to_tuple(element.get("r"))
                        if row > MAX_ROWS or col > MAX_COLS:
                            raise ValueError
                    element.clear()
    book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    try:
        sheets = [sheet for sheet in book.worksheets if sheet.sheet_state == "visible"]
        if index >= len(sheets):
            raise ValueError
        sheet = sheets[index]
        sheet.reset_dimensions()
        rows = []
        for cells in sheet.iter_rows():
            if len(rows) >= MAX_ROWS or len(cells) > MAX_COLS:
                raise ValueError
            row = []
            for cell in cells:
                if cell.data_type in ("f", "e"):
                    raise HTTPException(400, "수식·오류 셀을 확인하고 값만 붙여넣은 사본을 사용하세요.")
                value = cell.value
                if isinstance(value, datetime) and value.time() == time.min:
                    value = value.date()
                row.append("" if value is None else value.isoformat() if isinstance(value, date) else str(value))
            rows.append(row)
        return [s.title for s in sheets], rows
    finally:
        book.close()


def read(raw, kind, index):
    if len(raw) > 2 * 1024**2:
        raise HTTPException(413, "2 MiB 이하의 표 파일을 선택하세요.")
    try:
        if not str(index).isdigit() or int(index) < 0:
            raise ValueError
        if kind == "xlsx":
            sheets, rows = _read_xlsx(raw, int(index))
        elif kind == "csv" and int(index) == 0:
            sheets, rows = ["CSV"], []
            for row in csv.reader(StringIO(raw.decode("utf-8-sig")), strict=True):
                if len(rows) >= MAX_ROWS or len(row) > MAX_COLS:
                    raise ValueError
                rows.append(row)
        else:
            raise ValueError
        # A short XLSX shared-string table can expand into millions of repeated characters.
        if (not any(any(row) for row in rows) or sum(len(v) for row in rows for v in row)>2_000_000
                or any(len(v)>6000 or "\0" in v for row in rows for v in row)):
            raise ValueError
        return dict(rows=rows, sheets=sheets)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "XLSX 또는 UTF-8 CSV를 확인하세요. 머리글 포함 2,001행·40열까지 가능합니다.") from None


def write(rows, kind, types=None):
    if (not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS
            or any(not isinstance(r, list) or not 1 <= len(r) <= MAX_COLS or
                   any(not isinstance(v, str) or len(v)>6000 or "\0" in v for v in r) for r in rows)):
        raise HTTPException(400, "내보낼 행과 열을 확인하세요.")
    if types is not None and (not isinstance(types,list) or len(types)!=len(rows[0])
            or any(t not in ("text","number","date") for t in types)
            or any(len(row)!=len(types) for row in rows)):
        raise HTTPException(400, "열별 자료형을 확인하세요.")
    guard(rows)
    if kind == "xlsx":
        stream = BytesIO()
        with xlsxwriter.Workbook(stream, {"in_memory":True}) as book:
            sheet = book.add_worksheet("결과")
            header = book.add_format({"bold":True,"bg_color":"#DCEAFE"})
            dates = book.add_format({"num_format":"yyyy-mm-dd"})
            money = book.add_format({"num_format":"#,##0"})
            sheet.autofilter(0,0,len(rows)-1,len(rows[0])-1)
            sheet.freeze_panes(1, 0)
            sheet.set_column(0, max(map(len, rows))-1, 22)
            for i, row in enumerate(rows):
                for j, cell in enumerate(row):
                    typ = types[j] if types and i else "text"
                    if typ=="number" and re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?",cell) and len(cell.strip("-").replace(".",""))<=15:
                        sheet.write_number(i,j,float(cell),money if "." not in cell else None)
                    elif typ=="date" and re.fullmatch(r"[1-9]\d{3}-\d{2}-\d{2}",cell):
                        try:
                            parsed = date.fromisoformat(cell)
                        except ValueError:
                            raise HTTPException(400,"날짜를 확인하세요.") from None
                        if parsed.year>=1900:
                            sheet.write_datetime(i,j,datetime.combine(parsed, time.min),dates)
                        else:
                            sheet.write_string(i,j,cell)
                    else:
                        sheet.write_string(i,j,cell,header if i==0 else None)
        body = stream.getvalue()
    elif kind == "csv":
        text = StringIO()
        writer = csv.writer(text, quoting=csv.QUOTE_ALL)
        for row in rows:
            writer.writerow(["'"+v if v.lstrip().startswith(("=", "+", "-", "@")) else v for v in row])
        body = text.getvalue().encode("utf-8-sig")
    else:
        raise HTTPException(400)
    return {"base64":b64encode(body).decode("ascii")}
