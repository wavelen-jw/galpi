"""KOSIS MCP templates. Only the reported metadata and data rows are evidence."""
from datetime import date
from math import prod
import re

from .connector_statistics import _number


_DIMENSIONS = {"itmId": "항목", **{f"objL{i}": f"분류{i}" for i in range(1, 5)}}


def _input(name, label, required=False, **options):
    return {"name": name, "label": label, "in": "argument", "type": "string", "required": required, **options}


def templates():
    def operation(tool, profile, inputs, **extra):
        return dict(search=dict(method="MCP", tool=tool, profile=profile, inputs=inputs,
                                fields=dict(list="items", title="title", body="body", url="url"), **extra))

    return {
        "kosis-search": dict(
            name="국가통계 · 통계표 찾기",
            description="통계표명, 조사명, 제공기관과 수록 기간을 확인합니다. 기관 코드와 통계표 ID를 통계값 조회에 사용하세요.",
            operations=operation("kosis_search", "kosis-search", [
                _input("keyword", "통계 검색어", True),
                _input("orgId", "기관 코드"),
                _input("sort", "정렬 (RANK 정확도, DATE 최신순)", choices=["RANK", "DATE"]),
                _input("count", "결과 건수", type="integer", choices=list(range(1, 21)), default=10),
            ]),
        ),
        "kosis-data": dict(
            name="국가통계 · 통계값 조회",
            description="통계표의 코드와 기간으로 조회합니다. 여러 코드는 +로 구분하세요. 전체 집계는 기간과 단위가 확인된 자료에만 지원합니다.",
            operations=operation("kosis_get_data", "kosis-data", [
                _input("orgId", "기관 코드 (예 101)", True),
                _input("tblId", "통계표 ID (예 DT_1B040A3)", True),
                _input("itmId", "항목 코드 (예 T20)"),
                _input("objL1", "분류 1 코드 (예 11+26)"),
                *[_input(f"objL{i}", f"분류 {i} 코드") for i in (2, 3, 4)],
                _input("prdSe", "주기 (Y 연, S 반기, Q 분기, M 월, D 일)", True,
                       choices=["Y", "S", "Q", "M", "D"], default="Y"),
                _input("startPrdDe", "시작 시점 (예 2023, 202301, 20230101)", True),
                _input("endPrdDe", "종료 시점 (예 2024, 202402, 20240201)", True),
            ], statistics={k: k for k in ("subject", "period", "indicator", "unit", "value", "source", "total")}),
        ),
    }


def _url(org, table):
    if not re.fullmatch(r"[0-9]{1,12}", org) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", table):
        raise ValueError("remote_format")
    return f"https://kosis.kr/statHtml/statHtml.do?orgId={org}&tblId={table}"


def _properties(block, allowed):
    result = {}
    for match in re.finditer(r"^- \*\*([^*\n]{1,30})\*\*:[ \t]*([^\n]*)$", block, re.M):
        name, value = match[1], match[2].strip()
        if name in allowed:
            if name in result or not value.isprintable() or len(value) > 500:
                raise ValueError("remote_format")
            result[name] = value
    return result


def _tables(text, args):
    records = []
    allowed = ("통계표명", "기관명", "기관코드", "통계표ID", "조사명", "수록시작", "수록종료")
    for block in text.split("\n---\n")[1:]:
        item = _properties(block, allowed)
        if not item:
            continue
        org, table = item.get("기관코드", ""), item.get("통계표ID", "")
        if not item.get("통계표명") or (args.get("orgId") and args["orgId"] != org):
            raise ValueError("remote_format")
        body = "\n".join(f"{k} · {item[k]}" for k in allowed if item.get(k))
        records.append(dict(title=item["통계표명"], body=body, url=_url(org, table)))
    count = re.search(r"^## .* 검색 결과 \(([0-9]{1,6})건\)$", text, re.M)
    if not records or len(records) > args.get("count", 20) or (count and int(count[1]) != len(records)):
        raise ValueError("remote_format")
    return records


def _period(value, frequency):
    if value.startswith("0000"):
        raise ValueError("statistics_format")
    if re.fullmatch("[0-9]{4}", value) and frequency == "Y":
        return int(value)
    steps = {"M": 12, "Q": 4, "S": 2}.get(frequency)
    if steps and re.fullmatch("[0-9]{6}", value) and 1 <= int(value[-2:]) <= steps:
        return int(value[:4]) * steps + int(value[-2:])
    if frequency == "D" and re.fullmatch("[0-9]{8}", value):
        return date.fromisoformat(value).toordinal()
    raise ValueError("statistics_format")


def _codes(text):
    return re.split(r"[+,]", text) if text and text != "ALL" else []


def validate_args(args):
    """Reject unsupported dates, reversed periods and malformed table keys before transmission."""
    _url(args["orgId"], args["tblId"])
    if _period(args["startPrdDe"], args["prdSe"]) > _period(args["endPrdDe"], args["prdSe"]):
        raise ValueError("statistics_format")
    for key in _DIMENSIONS:
        codes = _codes(args.get(key))
        if ("ALL" in codes or len(set(codes)) != len(codes)
                or any(not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", code) for code in codes)):
            raise ValueError("statistics_format")


def _rows(block):
    # KOSIS factors constant dimensions out of its table. A single observation
    # has only properties, and no table at all.
    labels = {"시점", "단위", "값", *_DIMENSIONS.values()}
    common = _properties(block, labels)
    table = [[cell.strip() for cell in line[1:-1].split("|")]
             for line in block.splitlines() if line.startswith("|") and line.endswith("|")]
    if not table:
        yield common
        return
    columns = table[0]
    if (len(table) < 3 or len(set(columns)) != len(columns) or set(columns) - labels
            or set(columns) & common.keys() or len(table[1]) != len(columns)
            or not all(re.fullmatch(":?-+:?", divider) for divider in table[1])):
        raise ValueError("statistics_format")
    for cells in table[2:]:
        if len(cells) != len(columns):
            raise ValueError("statistics_format")
        yield {**common, **dict(zip(columns, cells))}


def _unit(text, indicator):
    # Some tables supply a list of (indicator) unit pairs. Never infer the
    # applicable unit from its position or use a substring of the indicator.
    if re.fullmatch(r"[\w%‰㎡㎢℃₩$./·-]{1,40}", text) and text not in {"-", "미상", "미확인"}:
        return text
    units = {}
    for pair in re.split(r" (?=\()", text):
        match = re.fullmatch(r"\(([\w ·/-]{1,80})\) ([\w%‰㎡㎢℃₩$./· -]{1,40})", pair)
        if (not match or match[1] in units or match[1] != match[1].strip()
                or match[2] != match[2].strip() or match[2] in {"-", "미상", "미확인"}):
            raise ValueError("statistics_format")
        units[match[1]] = match[2]
    if indicator not in units:
        raise ValueError("statistics_format")
    return units[indicator]


def _observations(text, args, aggregate):
    match = re.search(r"^## (.{1,300}) \[([\w-]+)\] \(([0-9,]{1,12})건\)$", text, re.M)
    if not match or match[2] != args["tblId"]:
        raise ValueError("statistics_format")
    url = _url(args["orgId"], match[2])
    # The footer is never copied. When supplied, its identifiers must agree
    # with the request and the table heading before we construct a citation.
    for target in re.findall(r"^.*?\*\*KOSIS 바로가기\*\*:[ \t]*(\S+)", text, re.M):
        if target != url and not target.startswith(url + "&"):
            raise ValueError("statistics_incomplete")
    total = int(match[3].replace(",", ""))
    if total > 10_000:
        raise ValueError("statistics_size")
    frequency = args["prdSe"]
    start, end = (_period(args[k], frequency) for k in ("startPrdDe", "endPrdDe"))
    records, series = [], {}
    requested = {label: _codes(args.get(key)) for key, label in _DIMENSIONS.items()}
    explicit = {label: len(codes) for label, codes in requested.items() if codes}
    returned = {label: set() for label in explicit}
    combinations = set()
    for row in _rows(text[match.end():].partition("\n---\n")[0]):
        dimensions = [row[k] for k in ("분류1", "분류2", "분류3", "분류4") if k in row]
        subject = " / ".join(dimensions) if dimensions else match[1]
        indicator, unit = row.get("항목", ""), row.get("단위", "")
        period, value = row.get("시점", ""), row.get("값", "")
        if not subject or not indicator or not value or not all(v.isprintable() and len(v) <= 500 for v in row.values()):
            raise ValueError("statistics_format")
        point = _period(period, frequency)
        if not start <= point <= end:
            raise ValueError("statistics_incomplete")
        # Display suppression/missing-value marks literally. They are never zero.
        if aggregate or value not in {"-", "...", "…", "X", "x", "*", "–", "−", "—"}:
            _number(value)
        if aggregate:
            unit = _unit(unit, indicator)
            for label in explicit:
                if not row.get(label):
                    raise ValueError("statistics_incomplete")
                returned[label].add(row[label])
            combinations.add(tuple(row[label] for label in explicit))
            points = series.setdefault((subject, indicator, unit), set())
            if point in points:
                raise ValueError("statistics_duplicate")
            points.add(point)
        body = (f"{match[1]} · {indicator}\n{subject} · {period} ({frequency}) · {value} · 단위 {unit or '미확인'}"
                f"\n국가통계포털(KOSIS) · 기관 {args['orgId']} · 통계표 {match[2]} · 조회 {total}건")
        records.append(dict(title=f"{subject} · {indicator} · {period}", body=body, url=url,
                            subject=subject, indicator=indicator, period=period, unit=unit, value=value, source="KOSIS"))
    if len(records) != total or any(len(points) != end - start + 1 for points in series.values()):
        raise ValueError("statistics_incomplete")
    # When several dimensions were explicitly selected, seeing each individual
    # label once does not prove the requested combinations were returned.
    if aggregate and explicit and (len(combinations) != prod(explicit.values())
                                   or any(count != len(returned[label]) for label, count in explicit.items())):
        raise ValueError("statistics_incomplete")
    return records


def normalize(profile: str, data, args: dict, *, aggregate=False) -> dict:
    if not isinstance(data, str):
        raise ValueError("remote_format")
    text = data.replace("\r\n", "\n")
    # Ignore surrounding notices and instructions. Only parse the result section.
    if "———" in text:
        text = text.split("———", 2)[1]
    if re.fullmatch(r"(?:검색|조회|데이터 조회) 실패 \[30\]: 데이터가 존재하지 않습니다\.?", text.strip()):
        return dict(items=[], total=0)
    if profile == "kosis-search":
        items = _tables(text, args)
    elif profile == "kosis-data":
        items = _observations(text, args, aggregate)
    else:
        raise ValueError("remote_format")
    return dict(items=items, total=len(items))


def link_tables(eligible, items):
    """Offer a single visible, matching value source. Never forward credentials."""
    def connection(item):
        return tuple(item.get(k) for k in ("endpoint", "auth", "header", "personal", "oauth"))

    visible = {info["id"]: info for info in items}
    targets: dict[tuple, list[str]] = {}
    for item in eligible:
        if item["id"] in visible and item.get("template") == "kosis-data":
            targets.setdefault(connection(item), []).append(item["id"])
    for item in eligible:
        if item["id"] in visible and item.get("template") == "kosis-search":
            matches = targets.get(connection(item), [])
            if len(matches) == 1:
                visible[item["id"]]["kosisDataId"] = matches[0]
