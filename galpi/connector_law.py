"""Read-only National Law Information Center tools exposed by OnAI Law MCP."""

import re
from datetime import date


# Each search pins the official ID accepted by its paired detail tool. A law ID
# can span multiple editions, so only the selected MST is used for get_law.
_SOURCES = {
    "law": ("국가법령정보 · 법령", "law", "laws", "mst", "법령명과 기준일로 시행본을 찾고 조문을 조회합니다."),
    "law-cases": ("국가법령정보 · 판례", "case", "cases", "caseId", "사건명 또는 본문을 검색하고 판결 내용을 확인합니다."),
    "law-interpretations": ("국가법령정보 · 법령해석례", "interpretation", "interpretations", "interpretationId",
                            "안건명 또는 본문을 검색하고 질의요지·회답·이유를 확인합니다."),
}
_DETAILS = {
    "law": (("법령 ID", "lawId"), ("시행일", "effectiveDate"), ("공포일", "promulgationDate"),
            ("소관 부처", "ministry"), ("상태", "status"), ("개정 구분", "revisionType")),
    "case": (("법원", "court"), ("사건번호", "caseNumber"), ("선고일", "decisionDate"), ("유형", "decisionType")),
    "interpretation": (("회신기관", "agency"), ("안건번호", "interpretationNumber"),
                       ("회신일", "decisionDate"), ("질의기관", "requestingAgency")),
}


def _argument(name, label, kind="string", *, required=False, **options):
    return {"name": name, "label": label, "in": "argument", "type": kind, "required": required, **options}


def templates() -> dict[str, dict]:
    result = {}
    for key, (name, kind, plural, identifier, description) in _SOURCES.items():
        search = [
            _argument("query", "검색어 (200자 이내)", required=True),
            _argument("searchScope", "검색 범위 (title 제목 · body 본문)", choices=["title", "body"],
                      default="title" if kind == "law" else "body"),
            _argument("display", "결과 수", "integer", default=5, choices=list(range(1, 21))),
        ]
        read = [_argument(identifier, "선택한 자료의 일련번호", required=True)]
        if kind == "law":
            search.append(_argument("referenceDate", "시행 기준일", "date"))
            read.append(_argument("articleNumber", "조문 번호 (예시 제3조의2, 비우면 전체)"))
        fields = dict(id="id", title="title", body="body", url="url", version="version")
        result[key] = dict(name=name, description=description, operations={
            "search": dict(method="MCP", tool="search_" + plural, profile=key + "-search",
                           inputs=search, fields=dict(fields, list="items")),
            "read": dict(method="MCP", tool="get_" + kind, profile=key + "-read",
                         inputs=read, id_input=identifier, fields=fields),
        })
    return result


def _article(value):
    match = re.fullmatch(r"(?:제\s*)?([0-9]{1,4})\s*조(?:\s*의\s*([0-9]{1,2}))?", value.strip())
    if not match:
        raise ValueError("remote_format")
    return f"제{int(match[1])}조" + (f"의{int(match[2])}" if match[2] else "")


def _row(item, kind, identifier, args, *, read, partial):
    if not isinstance(item, dict) or item.get("sourceType") != kind:
        raise ValueError("remote_format")
    locator = item.get(identifier)
    title = item.get("title")
    if (not isinstance(locator, str) or not re.fullmatch("[0-9]{1,40}", locator)
            or not isinstance(title, str) or not title.strip()):
        raise ValueError("remote_format")
    official_id = item.get("lawId") if kind == "law" else locator
    if ("officialId" in item and item["officialId"] != official_id) or (read and locator != args.get(identifier)):
        raise ValueError("remote_format")
    version = ("MST " if kind == "law" else "") + locator
    lines = []
    if not read:
        lines.append("검색 목록 · 원문은 별도로 조회하세요.")
    if partial:
        lines.append("일부만 제공된 원문입니다." if read else "검색 결과의 일부만 제공됐습니다.")
    if not read and (reference := args.get("referenceDate")):
        try:
            future = date.fromisoformat(item.get("effectiveDate", "")) > date.fromisoformat(reference)
        except (TypeError, ValueError):
            raise ValueError("remote_format") from None
        if (future or item.get("status") == "시행예정" or "폐지" in str(item.get("revisionType", ""))):
            raise ValueError("remote_format")
        lines.append("조회 기준일 " + reference)
    for label, field in _DETAILS[kind]:
        if read and field == "status":  # Detail status refers to response completeness.
            continue
        value = item.get(field)
        if isinstance(value, str) and value.strip():
            lines.append(label + " " + value.strip())
    if read:
        if article := args.get("articleNumber"):
            # The echo of the input alone does not establish which article was returned.
            expected = _article(article)
            articles = item.get("articles")
            if (not isinstance(articles, list) or len(articles) != 1 or not isinstance(articles[0], dict)
                    or articles[0].get("articleNumber") != expected):
                raise ValueError("remote_format")
            title += " " + expected
            text = articles[0].get("text")
        else:
            text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("remote_format")
        lines.extend(("", text.strip()))
    return dict(id=locator, title=title, body="\n".join(lines), url=item.get("sourceUrl"), version=version)


def normalize(profile: str, data, args: dict) -> dict:
    key, _, role = profile.rpartition("-")
    if key not in _SOURCES or role not in ("search", "read") or not isinstance(data, dict):
        raise ValueError("remote_format")
    _, kind, _, identifier, _ = _SOURCES[key]
    status = data.get("status")
    if data.get("sourceType") != kind or status not in ("confirmed", "partial", "not-found"):
        raise ValueError("remote_format")
    partial = status == "partial" or data.get("textTruncated") is True
    if role == "read":
        if status == "not-found":
            raise ValueError("read_unavailable")
        if data.get("partialReason") == "official-identity-missing":
            raise ValueError("remote_format")
        return _row(data, kind, identifier, args, read=True, partial=partial)
    if any(key in data and data[key] != args.get(key) for key in ("query", "referenceDate")):
        raise ValueError("remote_format")
    results = data.get("results")
    if not isinstance(results, list) or bool(results) != (status != "not-found"):
        raise ValueError("remote_format")
    return dict(items=[_row(item, kind, identifier, args, read=False, partial=partial) for item in results])
