"""Download a complete standard dataset using the portal's CSV export feeds."""
import csv
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
import re

import httpx


COLUMNS = "https://www.data.go.kr/download/columList.json"
DATA = "https://www.data.go.kr/download/standard.json"
PAGE = 10_000
MAX_BYTES = 32 * 1024 * 1024


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("file_format")
    return result


def _get(endpoint, params, transport_for, check, limit):
    check()
    with httpx.Client(transport=transport_for(endpoint), timeout=15, trust_env=False,
                      follow_redirects=False) as client:
        with client.stream("GET", endpoint, params=params, headers={"Accept": "application/json",
                                                                  "Accept-Encoding": "identity"}) as response:
            if (response.status_code != 200 or "content-range" in response.headers
                    or response.headers.get("content-encoding", "identity").lower() != "identity"):
                raise ValueError("file_unavailable")
            buf = bytearray()
            for chunk in response.iter_bytes(256 * 1024):
                if len(buf) + len(chunk) > limit:
                    raise ValueError("file_limit")
                if len(buf) % (4 * 1024 * 1024) == 0:
                    check()
                buf.extend(chunk)
            if int(response.headers.get("content-length", len(buf))) != len(buf):
                raise ValueError("file_format")
    return json.loads(buf, object_pairs_hook=_object), len(buf)


def _metadata(number, transport_for, check):
    data, _ = _get(COLUMNS, dict(pk=number, ext="CSV"), transport_for, check, 512 * 1024)
    if not isinstance(data, dict) or not isinstance(data.get("tableVO"), dict):
        raise ValueError("file_format")
    info = data["tableVO"]
    total, columns = data.get("totalCount"), data.get("columList")
    table = info.get("svcTableNm")
    if (info.get("publicDataPk") != number or type(total) is not int or total <= 0
            or not isinstance(table, str) or not re.fullmatch(r"tn_pubr_[a-z0-9_]{1,90}_svc", table)
            or not isinstance(columns, list) or not 1 <= len(columns) <= 160):
        raise ValueError("file_format")
    if total > 400_000:
        raise ValueError("file_limit")
    codes, names = [], []
    for column in columns:
        if not isinstance(column, dict):
            raise ValueError("file_format")
        code, name = column.get("columCode"), column.get("columNm")
        if (not isinstance(code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", code)
                or not isinstance(name, str) or not name.isprintable() or not 1 <= len(name) <= 80
                or code in codes or name in names):
            raise ValueError("file_format")
        codes.append(code)
        names.append(name)
    # The export service may append the two institution fields itself.
    requested = info.get("colNmList")
    if (not isinstance(requested, list) or not requested
            or not (requested == codes or requested + ["INSTT_CODE", "INSTT_NM"] == codes)):
        raise ValueError("file_format")
    return total, table, requested, codes, names


def download(number, transport_for, check):
    """Use only validated identifiers from a server-selected public result.

    The portal assembles CSV on the client. Preserve nulls as blanks and use a
    CSV writer so embedded commas, newlines and quotes round-trip correctly.
    """
    if not isinstance(number, str) or not re.fullmatch("[0-9]{1,20}", number):
        raise ValueError("file_format")
    metadata = _metadata(number, transport_for, check)
    total, table, requested, codes, names = metadata
    codes_set = set(codes)
    seen = set()
    budget = 3 * MAX_BYTES
    buf = BytesIO()
    with TextIOWrapper(buf, encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(names)
        for offset in range(0, total, PAGE):
            params = dict(publicDataPk=number, colNmList=requested, totalCount=total, svcTableNm=table,
                          perPage=PAGE, page=1 + offset // PAGE)
            rows, size = _get(DATA, params, transport_for, check, min(budget, MAX_BYTES))
            budget -= size
            if not isinstance(rows, list) or len(rows) != min(PAGE, total - offset):
                raise ValueError("file_format")
            stream.flush()
            start = buf.tell()
            for i, row in enumerate(rows):
                if (not isinstance(row, dict) or len(row) != len(codes)
                        or any(value is not None and not isinstance(value, str) for value in row.values())):
                    raise ValueError("file_format")
                if i % 2048 == 0:
                    check()
                if row.keys() != codes_set:
                    raise ValueError("file_format")
                writer.writerow([row[code] for code in codes])
                if buf.tell() > MAX_BYTES:
                    raise ValueError("file_limit")
            del rows
            stream.flush()
            if buf.tell() > MAX_BYTES:
                raise ValueError("file_limit")
            digest = sha256(buf.getbuffer()[start:]).digest()
            if digest in seen:
                raise ValueError("file_format")
            seen.add(digest)
        if _metadata(number, transport_for, check) != metadata:
            raise ValueError("file_format")
        return buf.getvalue(), "csv"
