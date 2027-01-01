"""Exact, reproducible calculations on complete connector result sets.

Only title/body go to the model. The normalized rows, including missing cells
and their source page, belong to the access-controlled citation snapshot.
"""
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import hashlib
import json
import re


_COLUMNS = ("출처", "지표", "대상", "시점", "값", "단위", "페이지")
_FORMAT = "statistics_format"
_EMPTY = "—"
_MAX_BODY = 12_000


def _number(raw):
    if raw is None:
        return None
    if type(raw) not in (str, int, float, Decimal) or (type(raw) is int and raw.bit_length() > 140):
        raise ValueError(_FORMAT)
    if isinstance(raw, str) and len(raw) > 128:
        raise ValueError(_FORMAT)
    text = str(raw).strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", text):
        raise ValueError(_FORMAT)
    try:
        number = Decimal(text.replace(",", ""))
    except InvalidOperation:
        raise ValueError(_FORMAT) from None
    # Bound both fixed-point expansion and exact arithmetic. Check even zero
    # before expanding it, since Decimal('0e-999999999') has adjusted() < 0.
    exponent = number.as_tuple().exponent
    if not isinstance(exponent, int) or number.adjusted() >= 40 or exponent < -36:
        raise ValueError(_FORMAT)
    return number


def _fmt(number):
    if not number:
        return "0"
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _label(value, *, optional=False):
    if not isinstance(value, str) or len(value) > 250 or not value.isprintable():
        raise ValueError(_FORMAT)
    value = value.strip()
    if not value and not optional:
        raise ValueError(_FORMAT)
    return value


def _period(value):
    # Lexical order is chronological only for a consistent, padded format.
    if re.fullmatch(r"[0-9]{1,14}", value):
        return len(value)
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}(?:-[0-9]{2})?", value):
        try:
            date.fromisoformat(value + "-01" if len(value) == 7 else value)
            return -len(value)
        except ValueError:
            pass
    raise ValueError(_FORMAT)


def _change(start, end):
    diff = end - start
    rate = _fmt((diff * 100 / start).quantize(Decimal("0.01"))) if start else _EMPTY
    return _fmt(diff), rate


def _summary(key, observations, series):
    valid = [(k, n) for k, n in sorted(observations) if n is not None]
    count = len(valid)
    total = sum((n for k, n in valid), Decimal(0))
    mean = _fmt((total / count).quantize(Decimal("0.000001"))) if count else _EMPTY

    def cell(pair):
        return pair[0] + "=" + _fmt(pair[1])

    row = [key, str(count), str(len(observations) - count)]
    if series:
        diff = rate = _EMPTY
        if count >= 2:
            start, end = valid[0][1], valid[-1][1]
            diff, rate = _change(start, end)
        row.extend([cell(valid[0]) if count else _EMPTY, cell(valid[-1]) if count else _EMPTY, diff, rate])
    else:
        row.append(_fmt(total) if count else _EMPTY)
    row.append(mean)
    for extreme in min, max:
        row.append(cell(extreme(valid, key=lambda pair: pair[1])) if count else _EMPTY)
    if series:
        row.append(_fmt(valid[-1][1] - max(n for _, n in valid)) if count else _EMPTY)
    return row


def _total_change(by_period):
    """Avoid comparing sums over different populations, including missing cells."""
    if len(by_period) < 2:
        return ""
    first, last = min(by_period), max(by_period)
    a, b = (dict(by_period[p]) for p in (first, last))
    if a.keys() != b.keys() or None in a.values() or None in b.values():
        return " · 양 끝 시점의 대상이 다르거나 결측이 있어 합계 증감 미산출"
    diff, rate = _change(sum(a.values()), sum(b.values()))
    return f" · 합계 증감({first}→{last}) {diff} · 증감률(%, 소수 2자리 반올림) {rate}"


def _comparisons(label, unit, by_subject):
    """Compare the same subjects within a single verified indicator and unit."""
    names = sorted(by_subject)
    series = [dict(by_subject[name]) for name in names]
    dates = sorted(series[0])
    # KOSIS checks for a complete grid before aggregation. Never compare
    # different cohorts or substitute an observed period for a missing one.
    if any(values.keys() != series[0].keys() or None in values.values() for values in series):
        return []
    delta_unit = "%p" if unit == "%" else unit
    tables = []
    if len(names) > 1:
        gaps = []
        rows = []
        for date_key in dates:
            points = [(name, values[date_key]) for name, values in zip(names, series)]
            high, large = max(points, key=lambda pair: pair[1])
            low, small = min(points, key=lambda pair: pair[1])
            gap = large - small
            rows.append([date_key, high + "=" + _fmt(large), low + "=" + _fmt(small), _fmt(gap),
                         _fmt(gap - gaps[-1]) if gaps else _EMPTY])
            gaps.append(gap)
        title = f"{label} · 조회 대상 간 격차(최고−최저, {delta_unit})"
        if len(dates) > 1:
            title += f" · 격차 증감({dates[0]}→{dates[-1]}) {_fmt(gaps[-1] - gaps[0])}"
        tables.append(dict(label=title, columns=["시점", "최고(대상=값)", "최저(대상=값)", "격차",
                                                "직전 시점 대비 격차 증감"], rows=rows))
    # With just two dates the standard series table already gives both
    # values, the absolute change and the percentage change.
    if len(dates) > 2:
        rows = []
        for i, date_key in enumerate(dates):
            cells = [date_key]
            for values in series:
                number = values[date_key]
                cell = _fmt(number)
                if i:
                    diff, rate = _change(values[dates[i-1]], number)
                    cell += f" ({diff}, {rate})"
                cells.append(cell)
            rows.append(cells)
        tables.append(dict(label=f"{label} · 값 (직전 시점 대비 증감 {delta_unit}, 증감률 %)",
                           columns=["시점", *names], rows=rows))
    return tables


def _render(tables):
    for table in tables:
        yield table["label"]
        for row in (table["columns"], *table["rows"]):
            yield " | ".join(cell.replace("|", "｜") for cell in row)


def summarize(rows, group, *, pages, conditions, compare=False) -> dict:
    """Aggregate by subject across periods, or by period across subjects."""
    if group not in ("series", "period") or type(pages) is not int or pages < 1:
        raise ValueError(_FORMAT)
    series = group == "series"
    groups = defaultdict(lambda: defaultdict(list))
    periods, seen, evidence = {}, set(), []
    missing = 0
    for row in rows:
        source = _label(row["source"])
        indicator = _label(row["indicator"])
        unit = _label(row["unit"], optional=True)
        subject, period = _label(row["subject"]), _label(row["period"])
        number, page = _number(row["value"]), row["page"]
        key = (source, indicator, unit)
        width = _period(period)
        if periods.setdefault(key, width) != width or type(page) is not int or not 1 <= page <= pages:
            raise ValueError(_FORMAT)
        identity = (subject, period, indicator, unit)
        if identity in seen:
            raise ValueError("statistics_duplicate")
        seen.add(identity)
        a, b = (subject, period) if series else (period, subject)
        groups[key][a].append((b, number))
        missing += number is None
        evidence.append([source, indicator, subject, period, "" if number is None else _fmt(number), unit, str(page)])
    count = len(evidence)
    if not count:
        raise ValueError(_FORMAT)

    mode = "대상별 추이" if series else "시점별 집계"
    lines = [f"{mode} · {conditions}",
             f"전체 {count}건 · {pages}페이지 · 유효 {count-missing}건 · 결측 {missing}건",
             "결측 제외, 단순평균 소수 6자리 반올림, 동률은 정렬순 첫 항목, —는 산출 불가."]
    if series:
        lines.append("유효 시점 기준 증감=최종−최초, 증감률(%)=증감÷최초×100(소수 2자리 반올림).")
        header = ["대상", "유효", "결측", "최초(시점=값)", "최종(시점=값)", "증감", "증감률(%)", "평균",
                  "최저(시점=값)", "최고(시점=값)", "최종−최고"]
    else:
        header = ["시점", "유효", "결측", "합계", "평균", "최저(대상=값)", "최고(대상=값)"]
    caption = "\n".join(lines)
    tables = []
    extra = []
    # Each operand spans ≤76 digits. Leave room for sums, differences, and
    # rounding the final quotient even with a very small starting value.
    with localcontext() as ctx:
        ctx.prec = 180
        ctx.rounding = ROUND_HALF_UP
        for (source, indicator, unit), by_key in sorted(groups.items()):
            label = f"{source} · {indicator} · 단위 {unit or '미제공'}"
            if not series:
                label += _total_change(by_key)
            values = [_summary(k, observations, series) for k, observations in sorted(by_key.items())]
            tables.append(dict(label=label, columns=header, rows=values))
            if compare and series:
                extra.extend(_comparisons(label, unit, by_key))
    body = "\n".join([caption, *_render(tables)])
    if len(body) > _MAX_BODY:
        raise ValueError("statistics_size")
    if extra:
        # Preserve the full standard summary on large datasets. Never expose
        # an arbitrary prefix of a period series as a complete comparison.
        details = "\n".join(_render(extra))
        if len(body) + len(details) + 1 <= _MAX_BODY:
            tables.extend(extra)
            body += "\n" + details
        else:
            note = "\n시점별 비교표가 길어 요약만 표시합니다. 중간 시점은 집계 원자료에서 확인하세요."
            if len(body) + len(note) <= _MAX_BODY:
                body += note

    columns = list(_COLUMNS)
    normalized = json.dumps([columns, evidence], ensure_ascii=False, separators=(",", ":")).encode()
    stats = dict(group=group, conditions=conditions, count=count, pages=pages, missing=missing, columns=columns, rows=evidence,
                 digest=hashlib.sha256(normalized).hexdigest(), caption=caption, tables=tables)
    if compare and series:
        stats["comparison"] = True
    indicators = {key[1] for key in groups}
    prefix = next(iter(indicators))[:40] + " · " if len(indicators) == 1 else ""
    return dict(title=f"{prefix}{mode} · {count}건", body=body, statistics=stats)
