"""Map the existing administrative evidence search contracts to Galpi records."""

import re
from urllib.parse import quote, unquote

# URL patterns describe citations only. Nothing here can supply an endpoint,
# authentication header or a network destination to the transport.
_DATA = r"https://www\.data\.go\.kr/data/([0-9]{1,20})/(fileData|openapi|standard)\.do"
_NTIS = r"https://www\.ntis\.go\.kr/(?:ThSearch(?:Project|Total|ResultResearchReport)List\.do\?searchWord=[A-Za-z0-9_-]{1,200}|outcomes/popup/srchTotlRschRpt\.do\?cmd=get_contents&rstId=REP-[A-Za-z0-9-]{3,180})"
_LINKS = {
    "law": r"https://www\.law\.go\.kr/법령/[가-힣a-zA-Z0-9·ㆍ()「」,․ -]+(?:/제?[0-9]+조(?:의[0-9]+)?)?",
    "law-cases": r"https://www\.law\.go\.kr/LSW/precInfoP\.do\?precSeq=[0-9]{1,40}",
    "law-interpretations": r"https://www\.law\.go\.kr/LSW/lsExpcInfoP\.do\?expcSeq=[0-9]{1,40}",
    "kosis": r"https://kosis\.kr/statHtml/statHtml\.do\?orgId=[0-9]{1,12}&tblId=[A-Za-z0-9_-]{1,100}",
    "data": _DATA,
    "rnd": _NTIS,
    "research": r"https://www\.nkis\.re\.kr/subject_view1\.do\?otpId=[a-zA-Z0-9_-]+&otpSeq=[0-9]+",
    "briefing": r"https://www\.korea\.kr/(?:briefing/pressReleaseView|news/policyNewsView)\.do\?newsId=[0-9]+",
}
DETAILS = {"public-data", "national-rnd"}


def citation(profile, raw):
    """Keep recognized official references without trusting arbitrary links."""
    if not profile or not isinstance(raw, str) or len(raw) > 2048:
        return ""
    if profile.startswith("law-"):
        key = profile.rsplit("-", 1)[0]
        # The official service percent-encodes Korean titles, including spaces.
        value = unquote(raw)
        valid = re.fullmatch(_LINKS[key], value)
        if valid and raw.startswith("https://www.law.go.kr/") and (
                key == "law" or raw == value):
            return quote(value, safe=":/?=&")
        return ""
    family = profile.split("-")[0]
    patterns = ("data", "research", "rnd", "briefing") if family == "evidence" else (family,)
    return raw if any(re.fullmatch(_LINKS[p], raw) for p in patterns if p in _LINKS) else ""


def _input(name, label, kind="string", required=False, **options):
    return {"name": name, "label": label, "in": "argument", "type": kind, "required": required, **options}


def _template(key, name, description, *, version=1):
    inputs = [_input("query", "검색어", required=True),
              _input("limit", "결과 수", "integer", default=10, choices=list(range(1, 21)))]
    if key == "briefing":
        inputs += [_input("mode", "검색 방식 (의미·인명·부처 비교·정책 추적)", default="semantic",
                          choices=["semantic", "exact-person", "ministry-comparison", "timeline"]),
                   _input("date_from", "시작일", "date"), _input("date_to", "종료일", "date"),
                   _input("ministry", "부처")]
    profile = {"public-data": "data", "national-rnd": "rnd", "briefing": "briefing"}.get(key, "evidence")
    fields = dict(title="title", body="body", url="url", id="id")
    search = dict(method="MCP", tool=f"evidence_search_v{version}", inputs=inputs,
                  profile=f"{profile}-v{version}", fields=dict(fields, list="items"))
    operations = {"search": search}
    if key in DETAILS:
        operations["read"] = dict(method="MCP", tool="evidence_detail_v1", profile=profile+"-detail",
                                  inputs=[_input("officialId", "공식 식별자", required=True)],
                                  id_input="officialId", fields=dict(fields, version="version"))
    if key == "evidence-api":
        search.pop("tool")
        search["method"] = "POST"
        for arg in inputs:
            arg["in"] = "body"
    return dict(name=name, description=description, operations=operations)


def templates():
    return {
        "public-data": _template("public-data", "공공데이터", "공공데이터포털의 데이터셋 목록과 이용 조건을 찾습니다. 상세 조회는 자료를 받는 경로만 안내합니다."),
        "national-rnd": _template("national-rnd", "국가연구개발", "NTIS 과제·보고서·성과를 검색하고 공식 상세 페이지의 경로를 확인합니다.", version=2),
        "briefing": _template("briefing", "정부 보도자료", "GovPress에서 발표 자료와 부처별 정책 근거를 검색합니다."),
        "evidence-v1": _template("evidence-v1", "행정자료 검색 · MCP v1", "정책연구·입법동향·지방재정 등 연결한 자료원의 제목과 발췌문을 검색합니다."),
        "evidence-v2": _template("evidence-v2", "행정자료 검색 · MCP v2", "검색어와 결과 수로 행정자료의 제목과 발췌문을 검색합니다.", version=2),
        "evidence-api": _template("evidence-api", "행정자료 검색 · JSON API", "검색어와 결과 수를 POST로 보내고 행정자료 목록과 발췌문을 받습니다."),
    }


def _text(value, max_length):
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise ValueError("remote_format")
    return value.strip()


def _check_locator(family, locator, url):
    if family == "data":
        match = re.fullmatch(_DATA, url)
        if not match or locator != match[1] + ":" + {"fileData":"FILE", "openapi":"API", "standard":"STD"}[match[2]]:
            raise ValueError("remote_format")
    elif family == "rnd":
        match = re.fullmatch(r"(?:project|report|outcome-paper|outcome-patent|outcome-equipment):([A-Za-z0-9][A-Za-z0-9_-]{0,199})", locator)
        if not match or not re.fullmatch(_NTIS, url) or url.rsplit("=", 1)[1] != match[1]:
            raise ValueError("remote_format")


def normalize(profile, data, args):
    family, mode = profile.split("-")
    if not isinstance(data, dict) or type(data.get("schemaVersion", 1)) is not int:
        raise ValueError("remote_format")
    if mode == "detail":
        locator = args["officialId"]
        url = _text(data.get("sourceUrl"), 2048)
        _check_locator(family, locator, url)
        blocks = data.get("blocks")
        if (data.get("schemaVersion") != 1 or data.get("truncated") is not True
                or data.get("verificationStatus") != "CANDIDATE_UNCONFIRMED"
                or not isinstance(blocks, list) or len(blocks) != 1 or not isinstance(blocks[0], dict)
                or blocks[0].get("type") != "paragraph"):
            raise ValueError("remote_format")
        return dict(id=locator, title=_text(data.get("title"), 300), url=url,
                    body="공식 자료 이용 안내 · 원문 미포함\n" + _text(blocks[0].get("text"), 1000),
                    version=_text(data.get("canonicalRevision"), 120))
    items = data.get("items")
    if (data.get("schemaVersion", 1 if family == "briefing" else None) != int(mode[1:])
            or not isinstance(items, list) or len(items) > args.get("limit", 20)):
        raise ValueError("remote_format")
    rows = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("metadata"), dict):
            raise ValueError("remote_format")
        metadata = item["metadata"]
        title = _text(item.get("title"), 300)
        source = _text(item.get("sourceUrl"), 2048)
        locator = _text(item.get("id"), 128)
        if family in ("data", "rnd"):
            locator = _text(metadata.get("detailOfficialId"), 256)
            _check_locator(family, locator, source)
        lines = ["목록 정보 · 실제 데이터 미포함" if family == "data" else "검색 결과 · 발췌"]
        for field, label in (("institution", "제공기관"), ("materialTypeLabel", "자료 유형"),
                             ("updateDate", "갱신일"), ("sourceDocumentId", "자료 ID")):
            value = metadata.get(field)
            if isinstance(value, str) and value.isprintable() and 0 < len(value) <= 200:
                lines.append(f"{label} {value}")
        lines.append(_text(item.get("excerpt"), 4000))
        rows.append(dict(id=locator, title=title, body="\n".join(lines), url=source))
    return dict(items=rows)
