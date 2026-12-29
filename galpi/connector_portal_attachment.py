"""Bounded anonymous downloads of portal-hosted fileData attachments only."""
from html.parser import HTMLParser
import json
import re
from time import monotonic

import httpx

from .connector_network import operation_url


_ORIGIN = "https://www.data.go.kr"
_LOOKUP = "/tcs/dss/selectFileDataDownload.do"
ENDPOINTS = (
    _ORIGIN + "/data/{officialId}/fileData.do",
    _ORIGIN + _LOOKUP,
    _ORIGIN + "/cmm/cmm/check-limit.json",
    _ORIGIN + "/cmm/cmm/fileDownload.do",
)
_PAGE, _SELECT, _CHECK, _DOWNLOAD = ENDPOINTS
_MAX_FILE = 32 * 1024 * 1024
_BUTTON = re.compile(
    r"fileDetailObj\.fn_fileDataDown\(\s*'([0-9]{1,20})',\s*"
    r"'(uddi:[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}(?:_[0-9]{1,20})?)',\s*"
    r"'',\s*'([0-9]{1,8})',\s*'([0-9]{1,8})'\s*\);?"
)
_MEDIA = {
    "csv": {"text/csv", "application/csv", "application/vnd.ms-excel", "application/octet-stream"},
    "xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/octet-stream"},
}


class _Page(HTMLParser):
    """Recognise a single public download control. Never run or follow page code."""
    def __init__(self):
        super().__init__()
        self.ids = {}
        self.buttons = []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        key = data.get("id")
        if tag == "input" and key in ("publicDataPk", "publicDataDetailPk"):
            if key in self.ids or len(data) != len(attrs) or data.get("type") != "hidden":
                raise ValueError("file_format")
            self.ids[key] = data.get("value")
        if tag == "button" and "disabled" not in data:
            onclick = data.get("onclick") or ""
            if "fileDetailObj.fn_fileDataDown" in onclick:
                match = _BUTTON.fullmatch(onclick.strip())
                if not match or len(data) != len(attrs):
                    raise ValueError("file_unavailable")
                self.buttons.append(match.groups())

    def lookup(self, number):
        if len(self.buttons) != 1:
            raise ValueError("file_unavailable")
        pk, detail, serial, history = self.buttons[0]
        if pk != number or self.ids != {"publicDataPk": pk, "publicDataDetailPk": detail}:
            raise ValueError("file_format")
        form = dict(self.ids, atchFileId="", fileDetailSn=serial, publicDataTyCode="PR0051", url=_LOOKUP)
        return form, int(history)


def _extension(headers, media):
    disposition = headers.get("content-disposition", "")
    match = re.fullmatch(r'attachment;\s*filename="[^"\\/;\x00-\x1f]{1,250}\.(csv|xlsx)"', disposition, re.I)
    if not match or media not in _MEDIA[match[1].lower()]:
        raise ValueError("file_format")
    return match[1].lower()


def _fetch(endpoint, transport_for, check, *, path=None, form=None, params=None):
    check()
    transport = transport_for(endpoint)
    address = operation_url(endpoint, path or {}, transport)
    limit = _MAX_FILE if endpoint == _DOWNLOAD else (1024 * 1024 if endpoint == _PAGE else 256 * 1024)
    with httpx.Client(transport=transport, follow_redirects=False, trust_env=False, timeout=12,
                      headers={"Accept-Encoding": "identity"}) as client:
        check()
        with client.stream("POST" if form else "GET", address, data=form, params=params) as response:
            if (response.status_code != 200 or "content-range" in response.headers
                    or response.headers.get("content-encoding", "identity").lower() != "identity"):
                raise ValueError("file_unavailable")
            length = response.headers.get("content-length")
            if length is not None:
                if not re.fullmatch(r"[0-9]{1,15}", length):
                    raise ValueError("file_format")
                if int(length) > limit:
                    raise ValueError("file_limit")
            media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            ext = ""
            if endpoint == _DOWNLOAD:
                ext = _extension(response.headers, media)
            elif media not in {"text/html", "application/json"}:
                raise ValueError("file_format")
            data = bytearray()
            last, start = 0, monotonic()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > limit:
                    raise ValueError("file_limit")
                data.extend(chunk)
                if len(data) - last >= 512 * 1024 or monotonic() - start >= 0.5:
                    check()
                    last, start = len(data), monotonic()
            check()
            if not data or (length is not None and len(data) != int(length)):
                raise ValueError("file_format")
            if ext == "xlsx" and not data.startswith(b"PK\x03\x04"):
                raise ValueError("file_format")
            if ext == "csv" and (b"\0" in data or data[:512].removeprefix(b"\xef\xbb\xbf").lstrip().startswith(
                    (b"<", b"PK\x03\x04", b"%PDF", b"\xd0\xcf\x11\xe0"))):
                raise ValueError("file_format")
            return bytes(data), ext


def _unique(entries):
    result = dict(entries)
    if len(result) != len(entries):
        raise ValueError("file_format")
    return result


def _attachment(result, form, history):
    if not isinstance(result, dict) or result.get("status") is not True or result.get("error"):
        raise ValueError("file_unavailable")
    info = result.get("dataSetFileDetailInfo")
    attachment = result.get("atchFileId")
    if (not isinstance(info, dict) or not isinstance(attachment, str)
            or not re.fullmatch("FILE_[0-9]{15}", attachment)
            or result.get("dpk") != form["publicDataDetailPk"] or result.get("fileDetailSn") != form["fileDetailSn"]
            or any(info.get(k) != form[k] for k in ("publicDataPk", "publicDataDetailPk", "publicDataTyCode", "fileDetailSn"))
            or type(info.get("publicDataHistSn")) is not int or info["publicDataHistSn"] != history
            or info.get("atchFileId") not in (None, "", attachment)):
        raise ValueError("file_format")
    if (info.get("ctLevyUnitCode") != "COUN01" or type(info.get("infoPrcuseAmount")) is not int
            or info["infoPrcuseAmount"] != 0
            or info.get("deleteAt") != "N" or info.get("usePrmisnEnnc") != "N"
            or any(info.get(k) for k in ("downloadUrl", "dataUrl", "dataLimit", "apiLinkUrl"))):
        raise ValueError("file_unavailable")
    return dict(atchFileId=attachment, fileDetailSn=form["fileDetailSn"])


def download(number: str, transport_for, check) -> tuple[bytes, str]:
    """Use the official lookup and limit check, with fresh cookieless requests."""
    if not isinstance(number, str) or not re.fullmatch("[0-9]{1,20}", number) or not callable(check):
        raise ValueError("file_format")
    try:
        html, _ = _fetch(_PAGE, transport_for, check, path={"officialId": number})
        page = _Page()
        page.feed(html.decode("utf-8-sig"))
        page.close()
        form, history = page.lookup(number)
        lookup, _ = _fetch(_SELECT, transport_for, check, form=form)
        params = _attachment(json.loads(lookup, object_pairs_hook=_unique), form, history)
        # The portal serves both JSON documents as text/html. A missing or
        # challenged limit response is never permission to fetch the file.
        limit, _ = _fetch(_CHECK, transport_for, check, form=params)
        approval = json.loads(limit, object_pairs_hook=_unique)
        if not isinstance(approval, dict) or len(approval) != 1 or approval.get("needCaptcha") is not False:
            raise ValueError("file_unavailable")
        return _fetch(_DOWNLOAD, transport_for, check, params=params)
    except (TimeoutError, PermissionError):
        raise
    except (httpx.HTTPError, OSError, RecursionError, ValueError) as error:
        if str(error) in ("file_limit", "file_format", "file_unavailable"):
            raise ValueError(str(error)) from None
        raise ValueError("file_unavailable") from None
