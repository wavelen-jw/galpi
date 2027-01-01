"""Official Public Data Portal catalogue over HTTPS, without any login or API key."""

from html.parser import HTMLParser
from hashlib import sha256
import json
import re

import httpx

from . import connector_portal_attachment, connector_portal_standard
from .connector_adapter import _row, request_bytes
from .connector_network import operation_url


_BASE = "https://www.data.go.kr"
ENDPOINT = _BASE + "/tcs/dss/selectDataSetList.do"
DETAIL_ENDPOINT = _BASE + "/catalog/{officialId}/{resource}"
_TYPES = {"FILE": ("fileData", "파일데이터"), "API": ("openapi", "OpenAPI"), "STD": ("standard", "표준데이터")}
_CODES = {path: code for code, (path, _) in _TYPES.items()}
_LINK = re.compile(r"/data/([0-9]{1,20})/(fileData|openapi|standard)\.do")
_LOCATOR = re.compile(r"([0-9]{1,20}):(FILE|API|STD)")
DOWNLOAD_ENDPOINTS = (*connector_portal_attachment.ENDPOINTS,
                      connector_portal_standard.COLUMNS, connector_portal_standard.DATA)
FILE_DESCRIPTION = "공공데이터포털의 파일·API·표준데이터를 찾고 공개 CSV·XLSX 파일과 표준데이터의 내용을 분석합니다."


def can_download(item):
    return (item.get("_builtin") and item.get("template") == "public-data" and item.get("endpoint") == ENDPOINT
            and item.get("auth") == "none" and not item.get("personal"))


def file_locator(hit):
    """Bind downloads to a specific server-issued portal card from this turn."""
    locator = hit.get("locator")
    if isinstance(locator, str) and (m := _LOCATOR.fullmatch(locator)) and m[2] in ("FILE", "STD"):
        if hit.get("url") == f"{_BASE}/data/{m[1]}/{_TYPES[m[2]][0]}.do":
            return locator
    return ""


class TurnFile:
    """At most one in-memory file per active turn. Never serialize it as evidence."""

    def __init__(self):
        self.locator = ""
        self.raw = b""
        self.ext = ""

    def analyze(self, selected, options, transport_for, check):
        from .connector_table_analysis import analyze
        locator = file_locator(selected)
        if not locator:
            raise ValueError("invalid_locator")
        check()
        number, kind = locator.split(":")
        if locator != self.locator:
            self.locator, self.raw = "", b""
            source = connector_portal_standard if kind == "STD" else connector_portal_attachment
            raw, ext = source.download(number, transport_for, check)
            check()
            self.locator, self.raw, self.ext = locator, raw, ext
        columns, groups, metrics = [], [], {}
        body = analyze(self.raw, self.ext, options, check, columns=columns, group_choices=groups, metrics=metrics)
        check()
        digest = sha256(self.raw).hexdigest()
        origin = "표준데이터 전체 페이지를 CSV로 구성" if kind == "STD" else f"포털 원본 {self.ext.upper()}"
        body = f"{origin} · {len(self.raw)}바이트\n분석 파일 SHA-256 {digest}\n{body}"
        return dict(_row(selected["title"] + " · 파일 분석", body, selected["url"], version=digest[:16]),
                    analysis_columns=columns, analysis_groups=groups, analysis_metrics=metrics)


def _section_order(hits, field):
    # Portal cards are grouped by type. Truncating the raw list first can
    # eliminate the entire API and standard dataset sections.
    first, rest = {}, []
    for i, hit in enumerate(hits):
        locator = hit.get(field)
        if not isinstance(locator, str) or not (match := _LOCATOR.fullmatch(locator)):
            continue
        kind = match[2]
        if kind in first:
            rest.append(i)
        else:
            first[kind] = i
    return [*first.values(), *rest]


def automatic_hits(hits):
    """Keep the first result per portal section, then fill in original order."""
    return [hits[i] for i in _section_order(hits, "locator")[:3]]


def template():
    fields = dict(id="id", title="title", url="url", body="body", updated="updated")
    search = [
        {"name": "query", "label": "검색어", "in": "query", "type": "string", "required": True},
        {"name": "limit", "label": "최대 결과 수", "in": "query", "type": "integer",
         "default": 10, "choices": list(range(1, 21)), "required": False},
    ]
    read = [{"name": "officialId", "label": "공식 식별자", "in": "path", "type": "string", "required": True}]
    return dict(name="공공데이터",
                # The operator template is catalog-only. The built-in exposes
                # file analysis separately without revoking earlier citations.
                description="공공데이터포털의 공개 목록에서 파일·API·표준데이터를 찾고 이용 조건과 제공 형식을 확인합니다. 실제 데이터 행과 파일은 포함하지 않습니다.",
                operations={
                    "search": dict(method="GET", endpoint=ENDPOINT, name="공식 목록 검색", profile="datagokr-search",
                                   inputs=search, fields=dict(fields, list="items")),
                    "read": dict(method="GET", endpoint=DETAIL_ENDPOINT, name="카탈로그 이용 안내", profile="datagokr-detail",
                                 inputs=read, id_input="officialId", fields=fields),
                })


def _text(value, length=300):
    return " ".join(value.split())[:length] if isinstance(value, str) else ""


class _Listing(HTMLParser):
    """Read only portal result cards, never page controls, advertising, or external links."""

    def __init__(self):
        super().__init__()
        self.items: dict[str, dict] = {}
        self.card: dict[str, str] = {}
        self.depth = 0
        self.end = ""
        self.slot = ""
        self.pieces: list[str] = []
        self.ignore = ""
        self.empty = False
        self.keyword = None

    def handle_starttag(self, tag, attrs):
        if self.ignore:
            return
        if tag in ("script", "style", "template", "noscript"):
            self.ignore = tag
            return
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "input" and attr.get("id") == "search-form-keyword":
            self.keyword = attr.get("value")
        if tag == "div" and (self.depth or "in-result-item" in classes):
            self.depth += 1
        if not self.depth or self.end:
            return
        if tag == "a" and (match := _LINK.fullmatch(attr.get("href") or "")):
            if "id" in self.card:
                raise ValueError("remote_format")
            self.card.update(id=match[1] + ":" + _CODES[match[2]], url=_BASE + match[0])
            self.slot = "title"
        elif tag == "span" and "apply-result-summary" in classes:
            self.slot = "summary"
        elif tag == "li":
            self.slot = "property"
        else:
            return
        self.end = tag
        self.pieces = []

    def handle_data(self, data):
        if self.ignore:
            return
        if self.end:
            self.pieces.append(data)
        elif self.depth and data.strip() == "검색 결과가 없습니다.":
            self.empty = True

    def handle_endtag(self, tag):
        if self.ignore:
            if tag == self.ignore:
                self.ignore = ""
            return
        if tag == self.end:
            text = _text("".join(self.pieces), 2000)
            if self.slot == "property":
                for prefix, name in (("제공기관", "agency"), ("수정일", "updated")):
                    if text.startswith(prefix):
                        self.card[name] = text[len(prefix):].strip()[:200]
            else:
                self.card[self.slot] = text
            self.end = ""
        if tag == "div" and self.depth:
            self.depth -= 1
            if not self.depth:
                self._finish()
                self.card = {}
                self.end = ""

    def _finish(self):
        card = self.card
        if "id" not in card:
            return
        if not card.get("title"):
            raise ValueError("remote_format")
        identifier = card["id"]
        kind = _TYPES[identifier.split(":")[1]][1]
        lines = ["목록 정보 · 실제 데이터 미포함", "자료 유형 " + kind]
        for name, label in (("agency", "제공기관 "), ("updated", "수정일 "), ("summary", "")):
            if card.get(name):
                lines.append(label + card[name])
        self.items.setdefault(identifier, dict(id=identifier, title=card["title"][:300], url=card["url"],
                                                updated=card.get("updated", ""), body="\n".join(lines)))


def _detail(data, number, kind):
    stem, category = _TYPES[kind]
    url = f"{_BASE}/data/{number}/{stem}.do"
    if (not isinstance(data, dict) or data.get("@type") != "Dataset"
            or data.get("identifier") != number or data.get("url") != url or not _text(data.get("name"))):
        raise ValueError("remote_format")
    lines = ["공식 자료 이용 안내 · 원문 미포함", "자료 유형 " + category]
    for label, field in (("제공기관", "creator"), ("수정일", "dateModified"),
                         ("제공 형식", "encodingFormat"), ("이용허락", "license")):
        value = data.get(field)
        if isinstance(value, dict):
            value = value.get("name")
        if text := _text(value):
            lines.append(label + " " + text)
    properties = data.get("additionalProperty")
    if isinstance(properties, list):
        for prop in properties:
            if isinstance(prop, dict) and prop.get("name") in ("업데이트 주기", "제공형태", "분류체계"):
                if text := _text(prop.get("value")):
                    lines.append(prop["name"] + " " + text)
    if description := _text(data.get("description"), 2000):
        lines.append(description)
    return dict(id=number + ":" + kind, title=_text(data["name"]), url=url,
                updated=_text(data.get("dateModified")), body="\n".join(lines))


def response(op, args, headers, transport):
    """Only a validated portal number and one of three fixed resource paths can reach the network."""
    if headers:
        raise ValueError("invalid_endpoint")
    if op.get("profile") == "datagokr-search" and op.get("endpoint") == ENDPOINT:
        query, limit = args.get("query"), args.get("limit", 10)
        if (not isinstance(query, str) or not query.strip() or len(query) > 500
                or type(limit) is not int or not 1 <= limit <= 20):
            raise ValueError("remote_format")
        address = httpx.URL(ENDPOINT).copy_set_param("keyword", query)
        html = request_bytes(address, {}, transport, accept="text/html").decode("utf-8-sig")
        listing = _Listing()
        listing.feed(html)
        listing.close()
        if (listing.depth or listing.keyword != query or (not listing.items and not listing.empty)):
            raise ValueError("remote_format")
        cards = list(listing.items.values())
        # Manual results keep the portal's order even when some are omitted.
        if len(cards) > limit:
            cards = [cards[i] for i in sorted(_section_order(cards, "id")[:limit])]
        return dict(items=cards), address
    if op.get("profile") != "datagokr-detail" or op.get("endpoint") != DETAIL_ENDPOINT:
        raise ValueError("invalid_endpoint")
    locator = args.get("officialId")
    if not isinstance(locator, str) or not (match := _LOCATOR.fullmatch(locator)):
        raise ValueError("invalid_locator")
    number, kind = match.groups()
    address = operation_url(DETAIL_ENDPOINT, dict(officialId=number, resource=_TYPES[kind][0] + ".json"), transport)
    raw = request_bytes(address, {}, transport, accept="application/ld+json, application/json, text/html")
    return _detail(json.loads(raw), number, kind), address
