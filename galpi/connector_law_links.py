"""Bound OPEN LAW lookups to a law returned by this turn's public search."""
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import unquote

from . import connector_openlaw as law
from .connector_adapter import _row, tool_output
from .connector_operations import _scrub

_OPERATIONS = {
    "articles": ("law", "search_articles_in_law"),
    "compare": ("law", "compare_law_versions"),
    "cases": ("law-cases", "search_precedent"),
    "interpretations": ("law-interpretations", "search_law_interpretation"),
}
_NUMBER = re.compile(r"제[1-9][0-9]{0,3}조(?:의[1-9][0-9]?)?")
_EDITION = "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq={}&efYd={}"


def manual_request(values, locator):
    if not isinstance(values, dict):
        raise ValueError
    if values.keys() == {"query"}:
        return plan("articles", locator, query=values["query"])
    if values.keys() - {"article", "from_date", "to_date"}:
        raise ValueError
    options = values.copy()
    for key in ("from_date", "to_date"):
        if key in values:
            date = values[key]
            if not isinstance(date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
                raise ValueError
            options[key] = date.replace("-", "")
    return plan("compare", locator, **options)


def reference_query(template, query):
    """An explicit provision is a citation, not a case title. No new keywords."""
    section = re.fullmatch(r"(.+(?:법|법률|령|규칙|조례|규정))\s*(제[1-9][0-9]{0,3}조(?:의[1-9][0-9]?)?)", query)
    if not section:
        return None
    title = section[1]
    term = title + " " + section[2]
    if template == "law-cases":
        return dict(template=template, operation="cases", title=title, args=dict(ref_law=term, display=10))
    if template == "law-interpretations":
        return dict(template=template, operation="interpretations", title=title, args=dict(query=term, display=10))
    return None


def plan(operation, locator, *, article=None, from_date=None, to_date=None, query=None):
    """Only an accepted law locator supplies the name and MST. Never use a model URL."""
    if not isinstance(operation, str) or operation not in _OPERATIONS or not isinstance(locator, str):
        raise ValueError("invalid_locator")
    mst, effective, title = locator.split(":", 2)
    law._id(mst)
    law._date(effective)
    if not re.fullmatch(r"[가-힣A-Za-z0-9 ·ㆍ()\-.,]{1,180}", title) or title.strip() != title:
        raise ValueError("invalid_locator")
    if article is not None:
        if not isinstance(article, str) or not _NUMBER.fullmatch("제" + article.removeprefix("제")):
            raise ValueError("invalid_locator")
        article = "제" + article.removeprefix("제")
    if ((operation != "articles" and query is not None)
            or (operation != "compare" and (from_date is not None or to_date is not None))):
        raise ValueError("invalid_locator")
    if operation == "articles":
        if article is not None or not isinstance(query, str) or not re.fullmatch("[가-힣A-Za-z0-9 ·]{2,40}", query):
            raise ValueError("invalid_locator")
        args = dict(mst=mst, ef_yd=effective, query=query, limit=20)
    elif operation == "compare":
        args = {"mst": mst}
        if from_date is None:
            end = effective if to_date is None else to_date
            law._date(end)
            args["date"] = end
        else:
            end = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d") if to_date is None else to_date
            if law._date(from_date) >= law._date(end):
                raise ValueError("invalid_locator")
            args.update(from_date=from_date, to_date=end)
        if article:
            args["no"] = article
    else:
        term = title + (" " + article if article else "")
        args = dict(ref_law=term, display=10) if operation == "cases" else dict(query=term, display=10)
    return dict(template=_OPERATIONS[operation][0], operation=operation, locator=locator,
                title=title, effective=effective, args=args)


def _articles(request, data):
    args, title = request["args"], request["title"]
    rows = data.get("결과")
    effective, mst = args["ef_yd"], args["mst"]
    path = f"https://www.law.go.kr/법령/{title}/({effective},"
    if (data.get("법령명") != title or data.get("query") != args["query"]
            or not isinstance(rows, list) or len(rows) > args["limit"]
            or type(data.get("count")) is not int or data["count"] != len(rows)
            or not re.fullmatch(re.escape(path) + r"[0-9]+,[0-9]{8}\)", unquote(law._text(data, "출처")))):
        raise ValueError("remote_format")
    if not rows:
        return []
    lines = ["시행일 " + law._date(effective), "조문 검색 결과(최대 20개) · 조문 번호로 원문을 조회하세요."]
    for row in rows:
        if not isinstance(row, dict) or not _NUMBER.fullmatch(law._text(row, "조문")):
            raise ValueError("remote_format")
        lines.append(row["조문"] + " " + law._text(row, "제목"))
    return [_row(title + " · 조문 검색 " + args["query"], "\n".join(lines), _EDITION.format(mst, effective),
                 locator=request["locator"], version=f"MST {mst} {effective}")]


def _related(request, data):
    args = request["args"]
    if request["operation"] == "cases":
        term = args["ref_law"]
        if (data.get("검색방식") != "참조법령" or data.get("조건") != {"참조법령": term}
                or data.get("query") is not None):
            raise ValueError("remote_format")
        data = dict(data, query=term)
    else:
        term = args["query"]
        if data.get("검색방식") != "안건명":
            raise ValueError("remote_format")
    profile = "open" + request["template"] + "-search"
    items = law.normalize(profile, data, dict(query=term, display=args["display"]))["items"]
    if not isinstance(items, list):
        raise ValueError("remote_format")
    # Partial law names and matches on other provisions are possible. Show
    # candidates only. The original decision must be fetched by its own ID.
    if request["operation"] == "cases":
        items.sort(key=lambda r: "법원명 대법원" not in r["body"])
    else:
        # Preserve word boundaries. A longer title ending in the chosen law
        # name or an added branch of an article can be a different issue.
        title = request["title"]
        name = r"\s*".join(re.escape(word) for word in title.split())
        section = term.removeprefix(title).strip()
        suffix = r"」?\s*" + re.escape(section) + r"(?!의[0-9])" if section else r"(?=\W|제[0-9]|$)"
        match = re.compile(r"(?<!\w)" + name + suffix)
        items = [r for r in items if match.search(r["title"])]
    note = f"{term} 관련 후보 · 정확한 조문과 판단은 원문에서 확인하세요.\n"
    return [_row(r["title"], note + r["body"], r["url"], locator=r["id"], version=r["version"])
            for r in items[:3]]


def _edition(row, as_of):
    if not isinstance(row, dict):
        raise ValueError("remote_format")
    mst, effective, number = law._id(row.get("mst")), law._text(row, "ef_yd"), law._id(row.get("공포번호"))
    if row.get("시행일자") != effective or law._date(effective) > law._date(as_of):
        raise ValueError("remote_format")
    return mst, effective, f"시행 {law._date(effective)} · 공포 제{number}호 · MST {mst}"


def _changes(data, article):
    table = data.get("대비")
    if not isinstance(table, dict) or not isinstance(table.get("요약"), dict):
        raise ValueError("remote_format")
    counts, changes = table["요약"], table.get("변경조문")
    kinds = ("신설", "개정", "삭제")
    if (not isinstance(changes, list) or any(type(counts.get(k)) is not int or counts[k] < 0 for k in kinds)
            or article and sum(counts[k] for k in kinds) > 1):
        raise ValueError("remote_format")
    lines = [law._text(table, "방식") + " · " + " · ".join(f"{k} {counts[k]}건" for k in kinds)]
    totals = dict.fromkeys(kinds, 0)
    for change in changes:
        if not isinstance(change, dict) or change.get("구분") not in kinds:
            raise ValueError("remote_format")
        number = law._text(change, "조문")
        section = number.partition("(")[0].strip()
        if not _NUMBER.fullmatch(section) or article and section != article:
            raise ValueError("remote_format")
        totals[change["구분"]] += 1
        lines.append(change["구분"] + " " + number)
        parts = change.get("바뀐_부분", [change])
        if not isinstance(parts, list):
            raise ValueError("remote_format")
        for part in parts:
            if not isinstance(part, dict):
                raise ValueError("remote_format")
            lines.extend(law._metadata(part, ("위치", "구", "신")))
        moves = change.get("번호만_바뀐_곳")
        if isinstance(moves, list) and all(isinstance(s, str) for s in moves):
            lines.append("번호 이동 " + ", ".join(moves))
    if any(totals[k] > counts[k] for k in kinds):
        raise ValueError("remote_format")
    if any(totals[k] < counts[k] for k in kinds) or table.get("생략"):
        lines.insert(1, "일부 조문이 생략되어 변경 내역 전체를 확인할 수 없습니다.")
    if full := data.get("조문_전문"):
        if not article or not isinstance(full, dict) or full.get("조문") != article:
            raise ValueError("remote_format")
        lines.extend(law._metadata(full, ("직전_시행본", "대상", "시작_시점", "끝_시점")))
    return lines


def _compare(request, data):
    args, title = request["args"], request["title"]
    status = data.get("결과")
    if data.get("법령명") != title or status not in ("비교함", "같은 버전", "조 없음", "대비 없음"):
        raise ValueError("remote_format")
    if "date" in args:
        end = args["date"]
        if data.get("비교") != "한 번의 개정":
            raise ValueError("remote_format")
        prior = _edition(data.get("직전_시행본"), end)
        target = _edition(data.get("대상"), end)
        label = f"{law._date(end)} 기준 직전 시행본과 비교"
    else:
        before, after = data.get("시작_시점"), data.get("끝_시점")
        start, end = args["from_date"], args["to_date"]
        if (data.get("비교") != "두 시점" or not isinstance(before, dict) or not isinstance(after, dict)
                or before.get("날짜") != start or after.get("날짜") != end):
            raise ValueError("remote_format")
        prior, target = _edition(before.get("시행본"), start), _edition(after.get("시행본"), end)
        label = f"{law._date(start)} → {law._date(end)}"
    # A single MST can take effect in stages, so the version always includes both dates.
    url = _EDITION.format(*target[:2])
    if (data.get("출처") != url or prior[1] > target[1] or (prior[:2] == target[:2]) != (status == "같은 버전")
            or end == request["effective"] and target[:2] != (args["mst"], end)):
        raise ValueError("remote_format")
    lines = [label, "구 " + prior[2], "신 " + target[2]]
    if status == "비교함":
        if "from_date" in args:
            lines.append("두 시점의 문구를 대조합니다. 개별 조문의 변경일은 법령 시행일과 다를 수 있습니다.")
        lines.extend(_changes(data, args.get("no")))
    else:
        lines.append("비교 결과 " + status)
    article = " " + args["no"] if "no" in args else ""
    version = f"MST {prior[0]} {prior[1]} → {target[0]} {target[1]}"
    return [_row(title + article + " · 신구 비교", "\n".join(lines), url, version=version)]


def execute(plan, headers, transport, check):
    template, tool = _OPERATIONS[plan["operation"]]
    if headers or template != plan["template"]:
        raise ValueError("invalid_endpoint")
    check()
    data = _scrub(tool_output(law.ENDPOINT, tool, plan["args"], {}, transport), {})
    check()
    if not isinstance(data, dict):
        raise ValueError("remote_format")
    if plan["operation"] == "articles":
        return _articles(plan, data)
    if plan["operation"] == "compare":
        return _compare(plan, data)
    return _related(plan, data)
