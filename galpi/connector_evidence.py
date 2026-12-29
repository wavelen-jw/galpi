"""Public Data Portal MCP records and official citations for administrative sources."""

import re
from urllib.parse import quote, unquote

# URL patterns describe citations only. Nothing here can supply an endpoint,
# authentication header or a network destination to the transport.
_DATA = r"https://www\.data\.go\.kr/data/([0-9]{1,20})/(fileData|openapi|standard)\.do"
_KOSIS = r"https://kosis\.kr/statHtml/statHtml\.do\?orgId=[0-9]{1,12}&tblId=[A-Za-z0-9_-]{1,100}"
_LAW = {
    "law": r"https://www\.law\.go\.kr/법령/[가-힣a-zA-Z0-9·ㆍ()「」,․ -]+(?:/제?[0-9]+조(?:의[0-9]+)?)?",
    "law-cases": r"https://www\.law\.go\.kr/LSW/precInfoP\.do\?precSeq=[0-9]{1,40}",
    "law-interpretations": r"https://www\.law\.go\.kr/LSW/lsExpcInfoP\.do\?expcSeq=[0-9]{1,40}",
}
DETAILS = {"public-data"}


def citation(profile, raw):
    """Keep recognized official references without trusting arbitrary links."""
    if not isinstance(profile, str) or not isinstance(raw, str) or len(raw) > 2048:
        return ""
    if profile in ("data-v1", "data-detail"):
        return raw if re.fullmatch(_DATA, raw) else ""
    if profile in ("kosis-search", "kosis-data"):
        return raw if re.fullmatch(_KOSIS, raw) else ""
    key, _, role = profile.rpartition("-")
    if key not in _LAW or role not in ("search", "read") or not raw.startswith("https://www.law.go.kr/"):
        return ""
    # The official service percent-encodes Korean titles, including spaces.
    value = unquote(raw) if key == "law" else raw
    return quote(value, safe=":/?=&") if re.fullmatch(_LAW[key], value) else ""


def _input(name, label, kind="string", required=False, **options):
    return {"name": name, "label": label, "in": "argument", "type": kind, "required": required, **options}


def templates():
    inputs = [_input("query", "검색어", required=True),
              _input("limit", "결과 수", "integer", default=10, choices=list(range(1, 21)))]
    fields = dict(title="title", body="body", url="url", id="id")
    return {
        "public-data": dict(
            name="공공데이터",
            description="공공데이터포털의 데이터셋 목록과 이용 조건을 찾습니다. 상세 조회는 자료를 받는 경로만 안내합니다.",
            operations={
                "search": dict(method="MCP", tool="evidence_search_v1", profile="data-v1",
                               inputs=inputs, fields=dict(fields, list="items")),
                "read": dict(method="MCP", tool="evidence_detail_v1", profile="data-detail",
                             inputs=[_input("officialId", "공식 식별자", required=True)],
                             id_input="officialId", fields=dict(fields, version="version")),
            }),
    }


def _text(value, max_length):
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise ValueError("remote_format")
    return value.strip()


def _check_locator(locator, url):
    match = re.fullmatch(_DATA, url)
    if not match or locator != match[1] + ":" + {"fileData":"FILE", "openapi":"API", "standard":"STD"}[match[2]]:
        raise ValueError("remote_format")


def normalize(profile, data, args):
    if (profile not in ("data-v1", "data-detail") or not isinstance(data, dict)
            or type(data.get("schemaVersion")) is not int or data["schemaVersion"] != 1):
        raise ValueError("remote_format")
    if profile == "data-detail":
        locator = args.get("officialId")
        url = _text(data.get("sourceUrl"), 2048)
        _check_locator(locator, url)
        blocks = data.get("blocks")
        if (data.get("truncated") is not True
                or data.get("verificationStatus") != "CANDIDATE_UNCONFIRMED"
                or not isinstance(blocks, list) or len(blocks) != 1 or not isinstance(blocks[0], dict)
                or blocks[0].get("type") != "paragraph"):
            raise ValueError("remote_format")
        return dict(id=locator, title=_text(data.get("title"), 300), url=url,
                    body="공식 자료 이용 안내 · 원문 미포함\n" + _text(blocks[0].get("text"), 1000),
                    version=_text(data.get("canonicalRevision"), 120))
    items = data.get("items")
    if not isinstance(items, list) or len(items) > args.get("limit", 20):
        raise ValueError("remote_format")
    rows = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("metadata"), dict):
            raise ValueError("remote_format")
        metadata = item["metadata"]
        title = _text(item.get("title"), 300)
        source = _text(item.get("sourceUrl"), 2048)
        _text(item.get("id"), 128)
        locator = _text(metadata.get("detailOfficialId"), 256)
        _check_locator(locator, source)
        lines = ["목록 정보 · 실제 데이터 미포함"]
        for field, label in (("institution", "제공기관"), ("materialTypeLabel", "자료 유형"),
                             ("updateDate", "갱신일"), ("sourceDocumentId", "자료 ID")):
            value = metadata.get(field)
            if isinstance(value, str) and value.isprintable() and 0 < len(value) <= 200:
                lines.append(f"{label} {value}")
        lines.append(_text(item.get("excerpt"), 4000))
        rows.append(dict(id=locator, title=title, body="\n".join(lines), url=source))
    return dict(items=rows)
