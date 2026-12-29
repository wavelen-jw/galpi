"""Collect complete, bounded datasets using the same grants and transports as search."""

from dataclasses import dataclass
from datetime import date
import json
import re
from time import monotonic

import httpx

from . import connector_evidence, connector_operations as ops
from .connector_adapter import _row
from .connector_statistics import summarize


MAX_ROWS = 10_000
MAX_PAGES = 50
MAX_SECONDS = 45
MAX_SNAPSHOT = 4_000_000
BANK_PAGE_SIZE = 2_000


@dataclass
class Plan:
    op: dict
    args: dict
    group: str
    conditions: str
    countries: tuple[str, ...] = ()
    years: tuple[int, int] = (0, 0)


def available(item, network):
    op = item.get("operations", {}).get("search", {})
    if mapping := op.get("statistics"):
        page_keys = {mapping.get(k) for k in ("page", "page_size")}
        return dict(inputs=[i for i in ops.public_inputs(op) if i["name"] not in page_keys])
    # Only the uncredentialed, public World Bank preset supports replacing
    # the country segment. Never reinterpret a pinned route or a fixed filter.
    if (item["kind"] != "worldbank" or item.get("auth") != "none"
            or network.internal(item["endpoint"]) or not network.allow_public):
        return None
    match = re.fullmatch(
        r"https://api\.worldbank\.org/v2/country/([A-Za-z]{3})/indicator/[A-Za-z0-9_.-]+\?format=json",
        item["endpoint"])
    if not match or match[1].lower() == "all":
        return None
    return dict(inputs=[
        dict(name="countries", label="국가 코드 (쉼표로 구분, 예 KOR,JPN,USA)", type="string",
             required=True, default=match[1].upper()),
        dict(name="start", label="시작 연도", type="integer", required=True, default=2010),
        dict(name="end", label="종료 연도", type="integer", required=True, default=date.today().year-2),
    ])


def plan(item, network, data):
    spec = available(item, network)
    group = data.get("group", "series")
    if not spec or group not in ("series", "period"):
        raise ops.InvalidInput("이 자료원의 전체 집계 설정과 집계 기준을 확인하세요.")
    profile = item.get("operations", {}).get("search", {}).get("profile", "")
    args = ops.values(dict(spec, profile=profile), data.get("values", {}))
    if item["kind"] != "worldbank":
        op = item["operations"]["search"]
        conditions = " · ".join(f"{i.get('label') or i['name']}={args[i['name']]}"
                                for i in spec["inputs"] if i["name"] in args)
        return Plan(op, args, group, conditions or "등록된 전체 범위")
    countries = tuple(dict.fromkeys(re.split(r"[\s,;]+", args["countries"].upper())))
    if (not countries or len(countries) > 100
            or any(not re.fullmatch("[A-Z]{3}", code) or code == "ALL" for code in countries)):
        raise ops.InvalidInput("국가별 영문 세 자리 코드를 최대 100개까지 쉼표로 구분해 입력하세요.")
    start, end = args["start"], args["end"]
    if not 1960 <= start <= end <= date.today().year:
        raise ops.InvalidInput("1960년부터 올해까지 시작 연도와 종료 연도를 순서대로 입력하세요.")
    indicator = httpx.URL(item["endpoint"]).path.split("/")[-1]
    url = f"https://api.worldbank.org/v2/country/{';'.join(countries)}/indicator/{indicator}?format=json"
    network.endpoint(url)
    op = dict(endpoint=url, method="GET",
              inputs=[{"name":key, "in":"query"} for key in ("page","date","per_page")],
              fields=dict(list="1", version="@.0.lastupdated", updated="@.0.lastupdated"),
              statistics=dict(subject="countryiso3code", period="date", value="value",
                              indicator="indicator.value", unit="unit", page="page",
                              total="0.total", pages="0.pages"))
    return Plan(op, dict(date=f"{start}:{end}", per_page=BANK_PAGE_SIZE), group,
                f"{', '.join(countries)} · {start}~{end}년 · {indicator}", countries, (start, end))


def _count(number):
    if type(number) not in (int, str) or not re.fullmatch("[0-9]{1,12}", str(number)):
        raise ValueError("statistics_incomplete")
    return int(number)


def _label(value):
    if value is None:
        return ""
    if type(value) not in (str, int) or len(str(value)) > 200 or not str(value).isprintable():
        raise ValueError("statistics_format")
    return str(value).strip()


def _observations(query, transport, headers, check):
    op = query.op
    fields, mapping = op["fields"], op["statistics"]
    rows = []
    expected = None
    revision = None
    updated = 0
    deadline = monotonic() + MAX_SECONDS
    args = query.args.copy()
    if "page_size" in mapping:
        key = mapping["page_size"]
        args[key] = next(i["default"] for i in op["inputs"] if i["name"] == key)
    bank_keys = set()
    for page in range(1, MAX_PAGES + 1):
        if "page" in mapping:
            args[mapping["page"]] = page
        check()
        if monotonic() >= deadline:
            raise TimeoutError
        data, address = ops.response(op, args, headers, transport(op["endpoint"]), parse_float=str)
        if monotonic() >= deadline:
            raise TimeoutError
        total = _count(ops._find(data, mapping["total"]))
        pages = _count(ops._find(data, mapping["pages"])) if "pages" in mapping else None
        if total > MAX_ROWS or (pages is not None and pages > MAX_PAGES):
            raise ValueError("statistics_size")
        if expected is None:
            expected = (total, pages)
        if expected != (total, pages) or (query.countries and _count(ops._find(data, "0.page")) != page):
            raise ValueError("statistics_incomplete")
        records = ops._field(data, data, fields["list"])
        if not total and records in (None, []) and pages in (None, 0, 1):
            return [], page, "", 0, ""
        if not isinstance(records, list) or not records or len(rows) + len(records) > total:
            raise ValueError("statistics_incomplete")
        for record in records:
            row = {k:_label(ops._field(data, record, mapping[k])) if k in mapping else ""
                   for k in ("subject","period","indicator","unit","source")}
            row["unit"] = row["unit"] or mapping.get("fixed_unit", "")
            row["source"] = row["source"] or address.host
            row["indicator"] = row["indicator"] or mapping["value"]
            if "version" in fields:
                current = _label(ops._field(data, record, fields["version"]))
                if revision is not None and current != revision:
                    raise ValueError("statistics_incomplete")
                revision = current
            if "updated" in fields:
                updated = max(updated, ops._timestamp(ops._field(data, record, fields["updated"])))
            if query.countries:
                iso, year = row["subject"], _count(row["period"])
                code = ops._find(record, "indicator.id")
                if (iso not in query.countries or not query.years[0] <= year <= query.years[1]
                        or code != address.path.split("/")[-1] or not revision or not updated):
                    raise ValueError("statistics_incomplete")
                if (iso, year) in bank_keys:
                    raise ValueError("statistics_duplicate")
                bank_keys.add((iso, year))
                row["source"] = "세계은행"
                row["subject"] = iso + " " + _label(ops._find(record, "country.value"))
                if code == "SP.POP.TOTL":
                    row.update(indicator="총인구", unit="명")
            rows.append(dict(row, value=ops._field(data, record, mapping["value"]), page=page))
        if pages is not None and (page > pages or (page == pages) != (len(rows) == total)):
            raise ValueError("statistics_incomplete")
        if len(rows) == total:
            url = str(address.copy_with(query=None))
            if op.get("profile") == "kosis-data":
                url = connector_evidence.citation(op["profile"], records[0].get("url")) or url
            if query.countries:
                if len(bank_keys) != len(query.countries) * (query.years[1] - query.years[0] + 1):
                    raise ValueError("statistics_incomplete")
                url = str(address.copy_merge_params(query.args))
            return rows, page, revision, updated, url
        if "page" not in mapping:
            raise ValueError("statistics_incomplete")
    raise ValueError("statistics_size")


def collect(query, transport, headers, check):
    rows, pages, revision, updated, url = _observations(query, transport, headers, check)
    if not rows:
        return []
    result = summarize(rows, query.group, pages=pages, conditions=query.conditions,
                       compare=query.op.get("profile") == "kosis-data")
    evidence = result["statistics"]
    if query.countries:
        evidence["country_codes"] = True
    if len(json.dumps(evidence, ensure_ascii=False).encode()) > MAX_SNAPSHOT:
        raise ValueError("statistics_size")
    version = ((revision[:90] + " · ") if revision else "") + evidence["digest"][:16]
    return [dict(_row(result["title"], result["body"], url, version=version, updated=updated),
                 statistics=evidence)]
