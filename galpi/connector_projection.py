"""Select statistics by matching the current question to observation keys and measures.

No network, conversation search or model call. Always start from the immutable
observations, never subtract previously rounded aggregates or parse the preview.
"""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re

from . import connector_regions as regions
from .connector_statistics import _fmt, _summary, _total_change


_DATE = re.compile(
    r"(?<!\d)(?:(\d{4})(?:-(\d{2})(?!\d)(?:-(\d{2}))?|([01]\d)([0-3]\d)?)?"
    r"(?!\d|\s*(?:명|원|개|건|%))|(\d{1,2})월(?:\s*(\d{1,2})일)?)"
)
_ALL = re.compile(r"전체\s*(?:집계표|표|목록|결과|데이터|행)|빠짐없이|모든\s*(?:국가|나라|대상|연도|시점|행)")
_CHANGE = re.compile(r"증감|증가|감소|변화|늘었|줄었|차이|성장|상승|하락|growth|change|difference")
_RATE = re.compile(r"[률율]|퍼센트|%|percent|growth rate")
_TOP = re.compile(r"상위\s*(\d{1,4})?|top\s*(\d{1,4})?|1위|가장\s*(?:많|높|크|큰|컸|늘)|최대")
_BOTTOM = re.compile(r"하위\s*(\d{1,4})?|bottom\s*(\d{1,4})?|최하위|가장\s*(?:적|낮|작)|최소")
_MEAN = re.compile(r"평균|평균값|average|mean")
_SUM = re.compile(r"합계|합산|총합|총계|sum\b|total\b")
_PEAK = re.compile(r"정점|고점|최고|최댓값|peak|maximum")
_LOW = re.compile(r"저점|최저|최솟값|minimum")
_TREND = re.compile(r"추세|추이|trend")
_EXPLICIT_ROWS = re.compile(r"연도별|년도별|시점별|매년|해마다|각\s*연도|월별|일별|yearly")
_UNSUPPORTED = re.compile(r"제외|빼고|말고|이외|나머지|중앙값|분산|표준편차|가중|연평균|이상|이하|초과|미만")


def _match_names(names, question):
    """Match complete labels, accepting postpositions on Korean names."""
    # Normalize spacing for Korean labels without joining unrelated substrings.
    words = set(re.findall(r"[^\W_]+", question))
    compact = "".join(question.split())
    hits = set()
    for name in names:
        folded = name.casefold()
        if folded in words:
            hits.add(name)
        elif "".join(folded.split()) in compact:
            pattern = re.escape(folded)
            if re.fullmatch(r"[가-힣 ]+", folded):
                pattern = r"\s*".join("".join(folded.split()))
            if re.search(r"(?<!\w)" + pattern + r"(?:에서|부터|까지|보다|[의은는이가을를과와에로도만])?(?!\w)",
                         question):
                hits.add(name)
    return hits


def _dates(question, periods):
    """Get explicit time keys, expanding year prefixes on monthly/daily sources."""
    dates, last_year = set(), None
    for m in _DATE.finditer(question):
        year, month, day, mm, dd, relative_month, relative_day = m.groups()
        if year:
            last_year = year
        if last_year:
            if relative_month:
                dates.discard(last_year)
            parts = [str(int(n)).zfill(2) for n in (month or mm or relative_month, day or dd or relative_day) if n]
            dates.add(last_year+"".join(parts))
    if not dates:
        return [], []
    # Uniform numeric keys, YYYY-MM and YYYY-MM-DD are all ordered by time.
    found, requested = set(), []
    for p in periods:
        key = p.replace("-", "")
        matches = dates.intersection((key[:4], key[:6], key[:8]))
        if matches:
            found.update(matches)
            requested.append(p)
    return requested, sorted(dates - found)


def _rank(series, dates, question):
    """Compare exact values on common endpoints, including ties at the cutoff."""
    ranks = {}
    change, rate = _CHANGE.search(question), _RATE.search(question)
    for name, obs in series.items():
        if dates[-1] not in obs or (end := obs[dates[-1]]) is None:
            continue
        if not change:
            ranks.setdefault("최종값", {})[name] = end
        elif len(dates) > 1 and (start := obs.get(dates[0])) is not None:
            diff = end - start
            if not rate or re.search(r"인원|규모|폭|수치|금액|증감(?!률)|변화량|(?:증가|감소)[량액]", question):
                ranks.setdefault("증감", {})[name] = diff
            if rate and start:
                ranks.setdefault("증감률(%)", {})[name] = diff * 100 / start
    picked, notes = set(), []
    for pattern, direction, reverse in [(_TOP,"상위",True),(_BOTTOM,"하위",False)]:
        hit = pattern.search(question)
        if not hit:
            continue
        n = int(next((v for v in hit.groups() if v), "1"))
        for label, column in ranks.items():
            descending = reverse
            if label != "최종값" and re.search(r"감소|하락|줄어", question) and not re.search(r"증가|상승", question):
                descending = not reverse
            ordered = sorted(column, key=column.get, reverse=descending)
            if not n or not ordered:
                continue
            cutoff = column[ordered[min(n,len(ordered))-1]]
            names = [s for s in ordered if (column[s] >= cutoff if descending else column[s] <= cutoff)]
            picked.update(names)
            if descending != reverse:
                label = "감소 기준 " + label
            notes.append(f"{label} 유효 {len(ordered)}개 중 {direction} {n}개(동률 포함) " + ", ".join(names))
    return picked, notes


def _time_table(by_time, dates, requested, question, lines):
    points = {d:list(by_time[d].items()) for d in dates}
    keys = requested or dates
    if _EXPLICIT_ROWS.search(question):
        keys = dates
    sums = bool(_SUM.search(question))
    means = bool(_MEAN.search(question))
    cols = [0,1,2]
    if sums:
        cols.append(3)
    if means:
        cols.append(4)
    if _LOW.search(question) or _BOTTOM.search(question):
        cols.append(5)
    if _PEAK.search(question) or _TOP.search(question):
        cols.append(6)
    if len(cols) == 3:
        cols.extend([3,4,5,6])
    if 3 in cols and len(dates) > 1:
        lines[-1] += _total_change(points)
    if 3 in cols and _TREND.search(question) and len(dates)>2:
        # Trend is over ALL intervening periods, even when only endpoints are shown.
        if all(set(by_time[k]) == set(by_time[dates[0]]) and None not in by_time[k].values() for k in dates):
            totals = [sum(by_time[k].values()) for k in dates]
            up = sum(b>a for a,b in zip(totals,totals[1:]))
            down = sum(b<a for a,b in zip(totals,totals[1:]))
            lines.append(f"전 시점 대비 합계 상승 {up}회, 하락 {down}회, 동일 {len(dates)-1-up-down}회")
    header = ["시점","유효","결측","합계","평균","최저(대상=값)","최고(대상=값)"]
    return cols, [header,*(_summary(d, points[d], False) for d in keys)]


def _series_table(series, dates, requested, named, question, lines, bank):
    subjects = set(named)
    if _TOP.search(question) or _BOTTOM.search(question):
        # When comparison is explicitly limited to named subjects, rank within them.
        population = series
        if named and not re.search(r"전체|모든|전국|전\s*대상|전체에서|중에서|\d+\s*개",question):
            population = {s:series[s] for s in named}
        ranked, notes = _rank(population, dates, question)
        subjects.update(ranked)
        lines.extend(notes)
    if not subjects:
        subjects.update(series)
    keys = sorted(subjects)
    if len(dates)==1 or len(requested)>2 or _EXPLICIT_ROWS.search(question):
        chosen = requested if len(requested)>2 and not _EXPLICIT_ROWS.search(question) else dates
        if len(keys)*len(chosen)>800:
            return None
        rows = [["대상", *chosen]]
        for name in keys:
            rows.append([name,*(_fmt(n) if (n:=series[name].get(d)) is not None else "—" for d in chosen)])
        return list(range(len(chosen)+1)), rows
    if len(keys)*len(dates) > 100_000:
        return None
    header = ["대상","유효","결측","최초(시점=값)","최종(시점=값)","증감","증감률(%)","평균",
              "최저(시점=값)","최고(시점=값)","최종−최고"]
    cols = [0,3,4]
    if _CHANGE.search(question) or _RATE.search(question) or _TREND.search(question):
        cols.extend([5,6])
    if _MEAN.search(question):
        cols.append(7)
    if _LOW.search(question) or ("최소" in question and len(keys)==1):
        cols.append(8)
    if _PEAK.search(question) or ("최대" in question and len(keys)==1):
        cols.extend([9,10])
    if len(cols)==3 and not requested:
        cols.extend([5,6,7,8,9,10])
    # A local request for an extreme need not add two columns for all
    # other subjects in the same comparison.
    peak_names = set()
    if 9 in cols and len(keys)>1:
        for part in re.split(r"[.!?\n]", question):
            if _PEAK.search(part):
                peak_names.update(_match_names(named, part))
                if bank:
                    codes = regions.mentioned(part)
                    peak_names.update(s for s in named if s.split()[0] in codes)
        if peak_names and peak_names != subjects:
            cols = [i for i in cols if i not in (9,10)]
    rows = [header]
    for name in keys:
        values = series[name]
        row = _summary(name, [(d,values.get(d)) for d in dates], True)
        if row[2] != "0":
            cols = sorted(set(cols) | {1,2})
        # Do not relabel the next available observation as a requested endpoint.
        if requested and (values.get(dates[0]) is None or values.get(dates[-1]) is None):
            row[3:7] = [d+"="+(_fmt(n) if (n:=values.get(d)) is not None else "—")
                        for d in (dates[0],dates[-1])] + ["—","—"]
            row[10] = "—"
        if name in peak_names and 9 not in cols:
            lines.append(f"{name} 최고(시점=값) {row[9]} · 최종−최고 {row[10]}")
        rows.append(row)
    return cols, rows


def project(record, question):
    """Produce a citation-ready excerpt. Preserve the full chosen summary on ambiguity."""
    stats = record["statistics"]
    original = record["body"]
    # The model already chose this query's periods, subjects and indicators.
    # Re-filtering by the whole question can drop observations due to dates
    # from another source, or turn part of an indicator name into an operation.
    if record.get("_automatic") and stats.get("comparison"):
        return original
    if not question.strip() or len(question)>12_000 or not stats.get("group"):
        return original
    q = question.casefold()
    if _ALL.search(q) or _UNSUPPORTED.search(q):
        return original
    bank = stats.get("country_codes")
    outside = []
    names = {row[2] for row in stats["rows"]}
    if bank:
        codes = regions.mentioned(q) | set(re.findall(r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])",question))
        named = {s for s in names if s.split()[0] in codes}
        labels = {s.split(" ",1)[-1]:s for s in names}
        named.update(labels[n] for n in _match_names(labels, q))
        outside = sorted(code for code in codes if regions.aliases(code) and code not in {s.split()[0] for s in names})
        if outside and not named:
            return "선택한 통계에 없는 대상 " + ", ".join(outside)
    else:
        named = _match_names(names, q)
    indicators = _match_names({r[1] for r in stats["rows"]}, q)
    if not named and not indicators and not any(p.search(q) for p in (_DATE,_TOP,_BOTTOM,_SUM,_MEAN,_PEAK,_LOW,_CHANGE)):
        return original

    groups = defaultdict(list)
    for source, indicator, subject, period, value, unit, _ in stats["rows"]:
        if not indicators or indicator in indicators:
            groups[source,indicator,unit].append((subject,period,value))
    lines = [f"조회 {stats['count']}행 · 결측 {stats['missing']}행 · 질문 관련 계산(— 산출 불가, 결측 제외)"]
    if not bank:
        lines.append(stats["conditions"])
    elif outside:
        lines.append("조회 자료에 없는 대상 " + ", ".join(outside))
    with localcontext() as ctx:
        ctx.prec = 180
        ctx.rounding = ROUND_HALF_UP
        for (source,indicator,unit), rows in groups.items():
            periods = sorted({r[1] for r in rows})
            requested, absent = _dates(q, periods)
            if absent:
                lines.append(f"{source} · {indicator} · 조회 범위 {periods[0]}~{periods[-1]} · 자료에 없는 시점 "+", ".join(absent))
                continue
            dates = periods if not requested else [p for p in periods if requested[0]<=p<=requested[-1]]
            subjects = {s for s,_,_ in rows}
            chosen = named & subjects
            if named and not chosen:
                continue
            label = f"{source} · {indicator} · 단위 {unit or '미제공'} · 전체 대상 {len(subjects)}개 · {dates[0]}~{dates[-1]}"
            lines.append(label)
            by_time, series = defaultdict(dict), defaultdict(dict)
            for subject,d,value in rows:
                if dates[0] <= d <= dates[-1]:
                    number = Decimal(value) if value else None
                    series[subject][d] = number
                    if not named or subject in chosen:
                        by_time[d][subject] = number
            by_period = _SUM.search(q.replace(indicator.casefold(), "")) or (
                stats["group"]=="period" and not (chosen and not _MEAN.search(q)))
            if by_period:
                if chosen:
                    lines[-1] += " · 계산 대상 " + ", ".join(sorted(chosen))
                    if len(chosen)*len(dates)>100_000:
                        return original
                    for d in dates:
                        for s in chosen:
                            by_time[d].setdefault(s, None)
                table = _time_table(by_time, dates, requested, q, lines)
            else:
                table = _series_table(series, dates, requested, chosen, q, lines, bank)
            if not table:
                return original
            cols, table_rows = table
            lines.extend(" | ".join(row[i].replace("|","｜") for i in cols) for row in table_rows)
    body = "\n".join(lines)
    return body if len(body)<=12_000 else original
