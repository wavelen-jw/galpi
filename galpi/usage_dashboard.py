"""Server-rendered monthly model usage for administrators."""
from decimal import Decimal
import os
import re
from datetime import date
from html import escape
from urllib.parse import urlencode

from .model_usage import LUNA_THRESHOLD
from .ops_log import STYLE


def _usd(amount):
    if amount is None:
        return "미산정"
    # A single call can cost much less than one cent.
    value = Decimal(amount)
    if 0 < value < Decimal("0.0001"):
        return "&lt;$0.0001"
    whole, _, cents = f"{value:,.4f}".partition(".")
    return f"${whole}.{cents.rstrip('0').ljust(2, '0')}"


def _conversion(params):
    # Display only. Never write an operator's estimate to the usage ledger.
    try_rate = "rate" in params or "rate_date" in params
    source = params if try_rate else {"rate": os.getenv("GALPI_USD_KRW", ""),
                                     "rate_date": os.getenv("GALPI_USD_KRW_DATE", "")}
    rate = source.get("rate", "").strip()
    day = source.get("rate_date", "").strip()
    if not rate and not day and try_rate:
        return _conversion({})
    try:
        if re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,4})?", rate) and Decimal(rate) > 0:
            return (Decimal(rate), date.fromisoformat(day)), ""
    except (ValueError, ArithmeticError):
        pass
    return None, ("환율과 기준일을 모두 확인해 주세요." if rate or day else "원화 환산 기준 미설정")


def _won(amount, conversion):
    if amount is None or conversion is None:
        return ""
    won = Decimal(amount) * conversion[0]
    text = "1원 미만" if 0 < won < 1 else f"약 {won:,.0f}원"
    return f"<small>{text}</small>"


def _tokens(row, key):
    if not row["calls"] or (row["missing_usage"] == row["calls"] and not row[key]):
        return "—"
    return f"{row[key]:,}"


def _cache(row):
    read = _tokens(row, "cached_tokens")
    if row.get("cache_write_tokens", 0):
        return f'캐시 읽기 {read}<br>캐시 쓰기 {_tokens(row, "cache_write_tokens")}'
    return f"캐시 읽기 {read}"


def _pricing(result):
    rows = {row["model"]: row for row in result["by_model"]}
    rates, long_rates = result.get("rates", {}), result.get("long_rates", {})
    columns = {"input": "일반 입력", "cached_input": "캐시 읽기", "output": "출력"}
    if any("write_30m" in r or "write_12h" in r for r in (*rates.values(), *long_rates.values())):
        columns.update(write_30m="캐시 쓰기 30분", write_12h="캐시 쓰기 12시간")
    lines = []
    for key, name in result["models"].items():
        standard, long = rates.get(key), long_rates.get(key)
        if standard:
            for label, rate in (("기본", standard), ("장문", long)):
                if not rate:
                    continue
                title = escape(name) + (f"<small>{label}</small>" if long else "")
                amounts = {"cached_input": rate["input"], **rate}
                cells = "".join(f'<td data-label="{text}">{_usd(amounts[k]) if k in amounts else "일반 입력과 동일"}</td>'
                                for k, text in columns.items())
                lines.append(f"<tr><td>{title}</td>{cells}</tr>")
        else:
            row = rows.get(key)
            sources = []
            if row and row["reported"]:
                sources.append("공급자 보고액")
            if row and row["calls"] > row["reported"] + row["unpriced"]:
                sources.append("모델 기본 단가 추정액")
            status = " · ".join(sources) or "단가 미설정"
            lines.append(f'<tr><td>{escape(name)}</td><td colspan="{len(columns)}">{status}</td></tr>')
    if not lines:
        return ""
    headers = "".join(f"<th>{text}</th>" for text in columns.values())
    tier_note = (f"<p>장문 단가가 있는 모델은 한 번의 호출에서 캐시를 포함한 입력이 {LUNA_THRESHOLD:,}토큰을 넘으면 "
                 "해당 호출의 모든 입력과 출력에 장문 단가를 적용합니다.</p>" if long_rates else "")
    return f"""<details><summary>요금 기준 · 100만 토큰당 USD</summary>
    <p>공급자가 보고한 금액을 우선 적용합니다. 보고액이 없으면 조회 월의 설정 단가로 계산하고,
    설정이 없으면 모델에서 제공한 추정액을 사용합니다. 금액을 알 수 없는 호출은 비용 합계에서 제외합니다.</p>
    {tier_note}<section tabindex="0" aria-label="요금 기준"><table class="breakdown"><thead><tr><th>모델</th>
    {headers}</tr></thead><tbody>{"".join(lines)}</tbody></table></section></details>"""


def dashboard(result, params=None):
    filters = {key: result[key] for key in ("month", "org", "user", "model")}
    params = params or {}
    conversion, notice = _conversion(params)
    rate, day = conversion or ("", "")
    download = escape(urlencode({k: v for k, v in filters.items() if v}))
    if conversion:
        notice = f"{day} 기준 1달러당 {rate:,}원"
        if params.get("rate"):
            filters.update(rate=str(rate), rate_date=str(day))
    labels = {
        "month": {m: m for m in result["months"]},
        "org": {o: o for o in result["orgs"]},
        "user": result["users"],
        "model": result["models"],
    }

    def query(**updates):
        return escape(urlencode({k: v for k, v in (filters | updates).items() if v}))

    def select(key, label):
        options = "" if key == "month" else '<option value="">전체</option>'
        for value, text in labels[key].items():
            selected = " selected" if filters[key] == value else ""
            options += f'<option value="{escape(value)}"{selected}>{escape(text)}</option>'
        return f'<label>{label}<select name="{key}" aria-label="{label}">{options}</select></label>'

    def link(row, key):
        value = row[key]
        url = query(**{key: value})
        return f'<a href="?{url}">{escape(labels[key][value])}</a>'

    def table(title, dimension, key, rows, *, detail=False):
        if not rows:
            return ""
        lines = []
        labels = ("총 토큰", "예상 비용 (USD)", "호출 수", "입력 토큰", "출력 토큰")
        for row in rows:
            name = link(row, key)
            if key == "user":
                name += f'<small>{link(row, "org")}</small>'
            if detail:
                name += f'<small>{link(row, "model")}</small>'
            missing = (f'<small class="bad">토큰 미보고 {row["missing_usage"]:,}건</small>'
                       if row["missing_usage"] else "")
            partial = (f'<small class="bad">미산정 {row["unpriced"]:,}건</small>'
                       if row["unpriced"] and row["cost_usd"] is not None else "")
            cost = (_usd(row["cost_usd"]) + _won(row["cost_usd"], conversion)) if row["calls"] else "—"
            cells = (
                _tokens(row, "total_tokens"), cost + partial, f'{row["calls"]:,}{missing}',
                f'{_tokens(row, "input_tokens")}<small>{_cache(row)}</small>',
                f'{_tokens(row, "output_tokens")}<small>추론 {_tokens(row, "reasoning_tokens")}</small>',
            )
            fields = "".join(f'<td data-label="{label}">{value}</td>' for label, value in zip(labels, cells))
            lines.append(f'<tr><td>{name}</td>{fields}</tr>')
        headings = "".join(f'<th>{label}</th>' for label in labels)
        body = (f'<section tabindex="0" aria-label="{title}"><table class="breakdown"><thead><tr>'
                f'<th>{dimension}</th>{headings}</tr></thead><tbody>{"".join(lines)}</tbody></table></section>')
        if detail:
            return f"<details><summary>{title}</summary>{body}</details>"
        return f"<article><h2>{title}</h2>{body}</article>"

    total = result["total"]
    month = escape(result["month"])
    if total["calls"]:
        estimated = total["calls"] - total["reported"] - total["unpriced"]
        coverage = (f'공급자 보고액 {total["reported"]:,}건과 단가로 추정한 금액 {estimated:,}건을 합산했습니다. '
                    '실제 청구액과 차이가 있을 수 있습니다.')
        if total["unpriced"] or total["missing_usage"]:
            coverage += (f'<small class="bad">토큰 미보고 {total["missing_usage"]:,}건 · '
                         f'비용 미산정 {total["unpriced"]:,}건 · 확인된 수치만 합산했습니다.</small>')
        summary = f"""<div class="stats">
        <div>총 토큰<strong>{_tokens(total, "total_tokens")}</strong>모델 호출 {total["calls"]:,}건</div>
        <div>입력 토큰<strong>{_tokens(total, "input_tokens")}</strong>{_cache(total)}</div>
        <div>출력 토큰<strong>{_tokens(total, "output_tokens")}</strong>추론 {_tokens(total, "reasoning_tokens")} 포함</div>
        <div>예상 비용 (USD)<strong>{_usd(total["cost_usd"])}</strong>{_won(total["cost_usd"], conversion)} 산정 {total["calls"] - total["unpriced"]:,}건</div></div>
        <p>{coverage}</p>"""
    else:
        summary = f"""<article class="empty"><h2>{month}에 조회된 모델 호출이 없습니다</h2>
        <p>다른 달을 선택하거나 조회 조건을 초기화해 보세요.</p></article>"""
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>모델 사용량과 예상 비용 · 모두의 행정AI</title>
    <style>{STYLE}</style><body class="usage"><header><b>모두의 행정AI　/　관리자</b>
    <a href="/work/ops">← 서비스 운영 현황</a></header>
    <main><nav><h1>모델 사용량과 예상 비용</h1><a href="/work/ops/usage/data?{download}" download="usage-{month}.json">JSON 다운로드</a></nav>
    <form action="/work/ops/usage" method="get">
    {select("month", "조회 월 (한국 시간)")}{select("org", "기관")}{select("user", "사용자")}{select("model", "모델")}
    <button>조회</button><a href="/work/ops/usage">초기화</a>
    <details class="exchange"{' open' if not conversion else ''}>
    <summary>원화 환산 · {notice}</summary>
    <div><label>1달러당 원화<input name="rate" type="number" step="0.0001" min="0.0001" max="99999.9999" value="{rate}"></label>
    <label>환율 기준일<input type="date" name="rate_date" value="{day}"></label>
    <button>환산하기</button></div>
    <small>입력한 환율은 현재 조회에만 사용합니다. 청구액 및 내려받는 기록은 바뀌지 않습니다.</small>
    </details></form>
    {summary}
    {_pricing(result)}
    {table("모델별 사용량", "모델", "model", result["by_model"])}
    {table("기관별 사용량", "기관", "org", result["by_org"])}
    {table("사용자별 사용량", "사용자 · 기관", "user", result["by_user"])}
    {table("사용자별 모델 상세", "사용자 · 기관 · 모델", "user", result["details"], detail=True)}
    {table("월별 사용량", "월 (한국 시간)", "month", result["by_month"])}
    </main></body></html>"""
