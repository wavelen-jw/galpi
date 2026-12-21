"""Read displayed cells and their source evidence without evaluating formulas."""
import io
import re
from contextlib import closing
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from openpyxl import load_workbook
from openpyxl.utils.datetime import to_excel


def decode_table(data):
    if b"\0" in data:
        raise ValueError("binary_or_unsupported_encoding")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if data.startswith(b"\xef\xbb\xbf"):
            raise
        return data.decode("cp949")


def display(value, fmt):
    if value is None:
        return ""
    if isinstance(value, datetime):
        if fmt.lower() in {"yyyy-mm-dd", "yyyy/mm/dd", "yyyy.mm.dd"}:
            return value.date().isoformat().replace("-", fmt[4])
        return value.isoformat(" ")
    if type(value) in (int, float):
        match = re.fullmatch(r"(0{1,32}|#,##0)(?:\.(0{1,12}))?", fmt)
        if match:
            places = len(match[2] or "")
            number = Decimal(str(value))
            if number.adjusted() + places < 26:
                rounded = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
                if match[1] == "#,##0":
                    return f"{rounded:,.{places}f}"
                width = len(match[1]) + (places + 1 if places else 0)
                return ("-" if rounded < 0 else "") + f"{abs(rounded):0{width}.{places}f}"
    return str(value)


def sheet_rows(sheet, cached, epoch):
    for row, results in zip(sheet, cached, strict=True):
        cells, info = [], {}
        for cell, result in zip(row, results, strict=True):
            formula = cell.data_type == "f"
            value = result.value if formula else cell.value
            fmt = cell.number_format or "General"
            text = display(value, fmt)
            cells.append(text)
            if formula or (value is not None and (text != str(value) or cell.data_type == "d")):
                stored = to_excel(value, epoch) if isinstance(value, datetime) else value
                if not isinstance(stored, (int, float, str, type(None))):
                    stored = str(stored)
                detail = {"number_format": fmt}
                if formula:
                    detail["formula"] = getattr(cell.value, "text", cell.value if isinstance(cell.value, str) else None)
                    detail["cached_result"] = stored
                    detail["cache_status"] = "unavailable" if value is None else "freshness_unknown"
                else:
                    detail["stored"] = stored
                info[cell.coordinate] = detail
        yield cells, info


def read_excel(data, table):
    def book(cached):
        return closing(load_workbook(io.BytesIO(data), read_only=True, data_only=cached, keep_links=False))

    with book(False) as source, book(True) as results:
        for sheet in source.worksheets:
            if (sheet.max_column or 0) > 512 or (sheet.max_row or 0) > 20000:
                raise ValueError("sheet_limit")
            table(sheet.title, sheet_rows(sheet, results[sheet.title], source.epoch))
