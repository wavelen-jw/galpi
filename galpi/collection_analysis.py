"""Read-only collection facts. Never infer a case count from the number of senders."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import re
from typing import Any

from .backend.store import dump
from .backend.extraction import _tag
from .collection_text import MASK, TEXT_VERSION, paragraphs, private_label, redact, roots
from .collection_validation import text, grid, entry, reason as field_problem, EXAMPLE, OPTIONAL, REQUIRED
from .collection_context import from_form
from .collection_messages import clean
from .team_access import original

KST = timezone(timedelta(hours=9))
UNITS = r"명|건|개소|개|곳|회|시간|분|억원|만원|천원|원|일|대|가구|부"
AMOUNT = re.compile(
    rf"([^0-9.,:+~/%-]{{0,30}}?)\s*([+-]?(?:\d{{1,3}}(?:,\d{{3}})+|\d{{1,18}})(?:\.\d{{1,6}})?)\s*({UNITS})?"
)
UNIT = re.compile(rf"[（(]\s*({UNITS})\s*[)）]")
CASE = re.compile(r"^(?:우수\s*)?(?:사례|과제|사업)\s*(?:명|제목)$")
PRIVATE = re.compile(
    r"연락처|전화|휴대폰|담당자|성명|메일|주소|생년|이름|계좌|주민|팩스|기관명|소속|부서명|작성자|일련번호"
)
MARKERS = re.compile(r"[（(\[]?\s*(?:필수|선택)(?:\s*입력)?\s*[)）\]]?|[＊*]")
TOTAL = re.compile(r"^(?:소계|총계|합계|계)$")


def field(value):
    return clean(MARKERS.sub("", value).strip(" :："))


def safe_measure(label, value):
    # A numeric answer can move its free-text prefix into the metric label.
    # Test the whole field, including contacts made up entirely of digits.
    field_text = f"{label} {value}"
    return MASK not in field_text and redact(field_text) == field_text


def safe_amounts(amounts):
    """Old cached measurements predate the field check. Keep the redacted reading."""
    return [row for row in amounts if safe_measure(row[0], row[1] + row[2])]


NOT_ADDITIVE = re.compile(r"평균|비율|단가|누계|누적|일자|기한|날짜|코드|번호|목표 대비")


def implied_unit(label):
    if re.search("인원|인원수|인력|참여자 수", label):
        return "명"
    if re.search("건수|사례 수|사례수", label):
        return "건"
    return ""


def measurement(label, value):
    """Accept one unambiguous quantity, never dates, identifiers, ranges or percentages."""
    # Korean monetary amounts may include a space before the currency.
    value = re.sub(r"(?<=\d)\s*(천|만|억)\s+원$", r"\1원", value)
    match = AMOUNT.fullmatch(value)
    if not match or NOT_ADDITIVE.search(label):
        return
    prefix, number, unit = match.groups()
    declared = UNIT.search(label)
    if declared and unit and unit != declared[1]:
        return
    unit = unit or (declared[1] if declared else implied_unit(label))
    if not unit and (prefix.strip() or Decimal(number.replace(",", "")) != 0):
        return
    label = clean(UNIT.sub("", label))
    prefix = prefix.strip()
    if prefix and prefix not in label:
        label = clean(label + " " + prefix)
    number = number.replace(",", "")
    if label and not TOTAL.match(label) and safe_measure(label, number + unit):
        return label, number, unit


def cells_of(table, template=None, section=0, index=0):
    cells = {key: text for key, (_, text, nested) in grid(table).items() if not nested}
    by_row = defaultdict(dict)
    for (r, c), v in cells.items():
        by_row[r][c] = v
    headers = by_row.get(0, {})
    # Separate row records from key/value forms. A total row is never a second case.
    # A key/value form such as 사업명 | (blank) remains one after the
    # project name is supplied. A case-like first label alone is ambiguous.
    # A manager may accept a redesigned submission. A different table at
    # the same ordinal must not inherit the previous key/value orientation.
    first_pair = template.get((section, index, (0, 1))) if template else None
    horizontal = first_pair is not None and first_pair[0] == headers.get(0)
    columns = (
        not horizontal
        and len(by_row) > 1
        and len(headers) > 1
        and all(not entry(value) and not measurement(field(value), value) for value in headers.values())
        and (
            # Filled text rows can otherwise be mistaken for alternating
            # label/value cells. Keep the column names of the issued blank form.
            (template and all(template.get((section, index, (1, c))) == (v, "") for c, v in headers.items()))
            or any(CASE.fullmatch(field(v)) or UNIT.search(v) for v in headers.values())
            or all(not v or entry(v) for v in by_row.get(1, {}).values())
            or any(re.search(r"인원|사례명|절감|건수|금액|수량|예산", v) for v in list(headers.values())[1:])
        )
    )
    for r, row in sorted(by_row.items()):
        if columns:
            kind = row.get(0, "").replace(" ", "")
            if not r or kind == "소계" or EXAMPLE.match(row.get(0, "")) or kind in {"예시", "작성예시", "예제", "작성례"}:
                continue
            for c, v in row.items():
                header = headers.get(c, "")
                # Spare empty rows, free text, optional columns and sample rows
                # are not an implicit obligation to supply a number.
                numeric = UNIT.search(header) or re.search("인원|인력|인원수|건수|금액|수량|예산", header)
                expected = bool(c and kind and numeric and not OPTIONAL.search(header + " " + row[0]))
                yield r, c, bool(TOTAL.fullmatch(kind)), header, v, expected
        else:
            for c, v in row.items():
                if c % 2 and c - 1 in row:
                    yield r, c, False, row[c - 1], v, False


def fields(raw):
    yield from _fields(roots(raw))


def _fields(sections, locations=None, template=None):
    for i, root in enumerate(sections):
        tables = list(root.iterfind(".//{*}tbl"))
        paragraphs = (text(p) for p in root if _tag(p) == "p")
        for j, para in enumerate(paragraphs):
            line = re.split(r"[:：]", para, 1)
            if len(line) == 2:
                yield (i, -1, j), (line[0], line[1].strip())
            elif para:
                yield (i, -1, j), ("제출 내용", para)
        for j, table in enumerate(tables):
            yield from _table_fields(table, i, j, locations, template)


def _table_fields(table, i, j, locations=None, template=None):
    for r, c, total, label, value, expected in cells_of(table, template, i, j):
        key = (i, j, (r, c))
        if locations is not None:
            locations[key] = (r, c, total, expected)
        if not total or locations is not None:
            yield key, (label, value)


def analyze(raw, template=None):
    sections = list(roots(raw))
    locations = {}
    result = _summarize(_fields(sections, locations, template), locations, template, [])
    return dict(result, body=paragraphs(sections), textVersion=TEXT_VERSION)


def check_totals(base, reply, where):
    """Check the same detail rows and units before accepting a submission."""
    issues, locations = [], {}
    template = dict(_table_fields(base, 0, 0))
    _summarize(_table_fields(reply, 0, 0, locations, template), locations, template, issues, where)
    return issues


def _summarize(pairs, locations, template, issues, table_name=None):
    amounts, entries, explicit_none = [], [], []
    case_count = 0

    evidence, problems = [], []
    groups = defaultdict(list)
    axes, breakdown = {}, []
    missing, blanks = {}, set()

    def add(position, raw_name, value):
        nonlocal case_count
        name = field(raw_name)
        i, j, point = position
        if j >= 0 and point[1] == 0 and template and template.get(position) == (raw_name, value):
            # Only a short, preprinted row dimension can become a column.
            axis = clean(value)
            if (not PRIVATE.search(name) and not private_label(name) and 0 < len(axis) <= 10
                    and re.fullmatch(r"[가-힣A-Za-z0-9 ]+", axis) and redact(axis) == axis):
                axes[i, j, point[0]] = axis
        if not name or PRIVATE.search(name) or private_label(name):
            return
        if re.fullmatch(r"(?:해당|대상)\s*없음|없음|N/?A", value, re.I):
            # An explicit negative is an answer, but never a case or a
            # quantity. Keep it out of the examples in the local summary.
            explicit_none.append([redact(name), value])
        number = measurement(name, value)
        if j >= 0:
            r, c, total, expected = locations[position]
            table = table_name or f"{i+1}구역 표 {j+1}"
            where = f"{table} · {r+1}행 {c+1}열"
            if re.fullmatch(r"(?:해당|대상)\s*없음|없음|N/?A", value, re.I):
                evidence.append(f"{where} · {name} 해당 없음 (집계 제외)")
                return
            if entry(value) and not EXAMPLE.match(value) and expected:
                reason = "수치가 비어 있습니다. 실적이 없으면 0, 조사 대상이 아니면 ‘해당 없음’을 입력하세요."
                location = where + " · " + name
                if not REQUIRED.search(raw_name):
                    issues.append(dict(location=location, reason=reason))
                problems.append(location + " · " + reason)
                blanks.add((i, j, c, name))
            elif (expected and not number and not entry(value) and not NOT_ADDITIVE.search(name)
                  and (UNIT.search(name) or implied_unit(name))):
                # A value with the wrong unit must not quietly drop out and
                # leave a subtotal that happens to agree with the entered sum.
                problem = field_problem(raw_name, "", value)
                location = where + " · " + name
                reason = problem or "수치와 항목의 단위를 확인하세요."
                if not problem:  # compare_table already reports field-format errors.
                    issues.append(dict(location=location, reason=reason))
                problems.append(location + " · " + reason)
                blanks.add((i, j, c, name))
            if not number and not OPTIONAL.search(raw_name) and (total or (
                template and position in template and measurement(name, template[position][1])
            )):
                missing[i, j, c, name] = where
        if entry(value) or re.fullmatch(r"(?:해당|대상)\s*없음|없음|N/?A", value, re.I):
            return
        unchanged = template and template.get(position) == (raw_name, value)
        if unchanged and (not number or j < 0 or re.search(r"참고|예시|작성례|기준값", name)):
            return
        if CASE.fullmatch(name) and not locations.get(position, (0, 0, False))[2]:
            case_count += 1
        if j < 0:
            if number:
                amounts.append(number)
            else:
                entries.append([redact(name), redact(value)])
            return
        if number:
            groups[i, j, c, name, number[0]].append((number, total, where, r))
        elif not total:
            entries.append([redact(name), redact(value)])

    for position, (raw_name, value) in pairs:
        add(position, raw_name, value)

    for (i, j, c, name, label), group in groups.items():
        details = [n for n, total, _, _ in group if not total]
        checks = [n for n, total, _, _ in group if total]
        units = {n[2] for n, _, _, _ in group if n[2]}
        if (i, j, c, name) in blanks:
            continue
        invalid_cell = missing.get((i, j, c, name))
        comparable = not invalid_cell and len(units) <= 1 and len(checks) == 1 and bool(details)
        subtotal = sum((Decimal(n[1]) for n in details), Decimal(0))
        valid = not invalid_cell and (not checks or (comparable and subtotal == Decimal(checks[0][1])))
        if valid:
            amounts.extend(details)
            if 2 <= len(details) <= 4:
                series = [(axes.get((i, j, r)), n[1]) for n, total, _, r in group if not total]
                if all(k for k, _ in series) and len(dict(series)) == len(series):
                    breakdown.append(dict(label=label, unit=next(iter(units), ""), values=series))
        else:
            location = invalid_cell or next((loc for _, total, loc, _ in group if total), group[-1][2])
            if comparable:
                unit = next(iter(units), "")
                reason = (f"합계가 일치하지 않습니다. 입력한 합계 {fmt(Decimal(checks[0][1]))}{unit}, "
                          f"세부 항목의 합 {fmt(subtotal)}{unit}.")
            else:
                reason = "세부값·합계·단위를 확인하세요."
            location += " · " + label
            problems.append(location + " · " + reason)
            issues.append(dict(location=location, reason=reason))
        for (label, number, unit), total, where, _ in group:
            role = "확인 필요" if not valid else "합계 대조" if total else "집계"
            evidence.append(f"{where} · {label} {number}{unit} ({role})")
    return dict(
        amounts=amounts, breakdown=breakdown,
        audit=dict(blankCheck=True, columnCheck=True, cells=evidence[:100], truncated=len(evidence) > 100, problems=problems[:20],
                   metrics=sorted({label + (f"({unit})" if unit else "") for label, _, unit in amounts})),
        entries=entries,
        explicitNone=explicit_none,
        cases=case_count,
    )


def collect(store, job, items):
    """Reuse facts only for the same target and immutable edition in this job."""
    with store.db() as db:
        source = db.execute(
            "SELECT s.hash FROM hwpx_collections c JOIN sources s ON s.id=c.template WHERE c.id=?",
            (job,),
        ).fetchone()
        # An earlier ordinal arriving later must not renumber the institutions
        # whose analyses are already current.
        keys = {r[0]: (f"A{r[1] + 1}", json.loads(r[2]) if r[2] else None) for r in db.execute(
            """SELECT t.id,t.ordinal,v.value FROM hwpx_targets t
               LEFT JOIN settings v ON v.name=('forms.edition.' || t.id) WHERE t.collection=?""", (job,)
        )}
        cached = {
            r["applied"]: r
            for r in db.execute(
                """SELECT f.* FROM collection_report_facts f JOIN hwpx_targets t
               ON t.id=f.target AND t.collection=f.job AND t.applied=f.applied WHERE f.job=?""",
                (job,),
            )
        }
    out = []
    template = revision = None
    inserts = []
    for item in items:
        agency, edition = keys[item["target"]]
        row = cached.get(item["applied"])
        facts: dict[str, Any] = json.loads(row["facts"]) if row and row["hash"] == item["hash"] else {}
        needs_text = ("breakdown" not in facts or not facts.get("audit", {}).get("blankCheck")
                      or not facts.get("audit", {}).get("columnCheck")
                      or facts.get("textVersion") != TEXT_VERSION or "body" not in facts)
        needs_context = needs_text or "formContext" not in facts or "explicitNone" not in facts
        if needs_context:
            # Replacements apply only to targets without an earlier receipt.
            # Use that target's immutable edition, just as receipt and recheck do.
            if template is None or revision != edition:
                revision = edition
                if edition:
                    with store.db() as db:
                        packet = db.execute(
                            "SELECT content FROM galpi_form_packets WHERE id=? AND parent=? AND kind='edition'",
                            (edition, job),
                        ).fetchone()
                    if not packet:
                        raise ValueError("missing form edition")
                    template = dict(fields(bytes(packet[0])))
                else:
                    template = dict(fields(original(store, source)))
            if needs_text:
                fresh = analyze(original(store, item), template)
                if "reading" in facts and fresh["body"] == facts.get("body"):
                    fresh["reading"] = facts["reading"]
                facts = fresh
            elif "explicitNone" not in facts:
                # Backfill cached editions locally without losing AI readings.
                facts["explicitNone"] = analyze(original(store, item), template)["explicitNone"]
            facts["formContext"] = from_form(template, facts["body"], field)
        amounts = facts["amounts"]
        if not needs_text:
            facts["amounts"] = safe_amounts(amounts)
        if needs_context or amounts != facts["amounts"]:
            inserts.append((job, item["target"], item["applied"], item["hash"], dump(facts)))
        out.append(dict(item, agency=agency, **facts))
    if inserts:
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany(
                """INSERT INTO collection_report_facts(job,target,applied,hash,facts) VALUES(?,?,?,?,?)
                   ON CONFLICT(job,target,applied) DO UPDATE SET hash=excluded.hash,facts=excluded.facts""",
                inserts,
            )
    return out


def audit(db, job, *, preview=None):
    """Read only current, immutable receipts. Never expose cached body or model input."""
    rows = db.execute(
        """SELECT t.id, t.applied, t.name, json_extract(f.facts,'$.audit'),
               CASE WHEN ?=1 THEN json_extract(f.facts,'$.amounts') END,
               CASE WHEN ?=1 THEN json_extract(f.facts,'$.breakdown') END FROM hwpx_targets t
           JOIN hwpx_submissions h ON h.target=t.id AND h.id=t.applied
           JOIN sources s ON s.id=h.source
           LEFT JOIN collection_report_facts f ON f.job=t.collection AND f.target=t.id
             AND f.applied=t.applied AND f.hash=s.hash
           WHERE t.collection=? ORDER BY t.ordinal""", (int(preview is not None), int(preview is not None), job)
    )
    result = []
    for target, applied, name, raw, amounts, series in rows:
        detail = json.loads(raw) if raw else {}
        if not detail.pop("blankCheck", False):
            detail = {}
        if preview is not None and detail and not detail["problems"] and amounts and series:
            preview.append(dict(name=name, audit=detail, cases=0, amounts=safe_amounts(json.loads(amounts)),
                                breakdown=json.loads(series)))
        result.append(dict(target=target, applied=applied, name=name, pending=not detail,
                           **(detail or dict(cells=[], problems=[], metrics=[], truncated=False))))
    return result


def fmt(value):
    string = format(value, ",f")
    return string.rstrip("0").rstrip(".") if "." in string else string


def measures(records, instruction):
    units = defaultdict(set)
    for record in records:
        for label, _, unit in record["amounts"]:
            if unit:
                units[label].add(unit)
    totals = defaultdict(lambda: defaultdict(Decimal))
    repeated = set()
    for index, record in enumerate(records):
        for label, number, unit in record["amounts"]:
            if not unit and len(units[label]) == 1:
                unit = next(iter(units[label]))
            if unit:
                amounts = totals[label, unit]
                if index in amounts:
                    repeated.add((label, unit, index))
                amounts[index] += Decimal(number)
    terms = re.findall(r"[가-힣a-zA-Z]{2,}", instruction)

    def score(label):
        return sum(1 for word in terms if word[:2] in label)

    ranked = sorted(totals, key=lambda k: (-score(k[0]), -len(totals[k])))
    metrics = []
    cases = sum(r["cases"] for r in records)
    for label, unit in ranked:
        counts = totals[label, unit]
        total = fmt(sum(counts.values()))
        coverage = ""
        if len(counts) < len(records):
            coverage = f"({len(counts)}/{len(records)}곳 · 일부 집계)"
        metrics.append((label, f"{total}{unit}{coverage}"))
    if cases and not any(re.search("사례 *수", k[0]) for k in ranked):
        metrics.append((None, f"{cases}건"))
    return metrics, ranked, totals, score, repeated


def aggregate(records, instruction):
    values, ranked, totals, score, _ = measures(records, instruction)
    metrics = [f"{name} 합계 {value}" if name else f"사례 {value}" for name, value in values]
    examples = []
    if ranked:
        label, unit = ranked[0]
        counts = totals[label, unit]
        if len(counts) > 1:
            mean = (sum(counts.values(), Decimal(0)) / len(counts)).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
            if mean or not any(counts.values()):
                metrics[0] += f", 기관당 평균 {fmt(mean)}{unit}"
        for n in sorted(counts, key=lambda n: -counts[n])[:2]:
            examples.append(f"{records[n]['name']} {fmt(counts[n])}{unit}")
    details = [(r["name"], label, v) for r in records for label, v in r["entries"]]
    details.sort(key=lambda x: -score(x[1] + " " + x[2]))
    themes = Counter()
    for r in records:
        themes.update(sorted(set(v for _, v in r["entries"] if len(v) > 1)))
    repeated = [f"‘{v[:28]}’ {n}곳" for v, n in themes.most_common(2) if n > 1]
    evidence = []
    if repeated:
        evidence.append("공통 응답은 " + " · ".join(repeated))
    if details:
        name, key, value = details[0]
        evidence.append(f"{name} · {key} {value}")
    if examples:
        examples_text = "주요 제출 사례는 " + ", ".join(examples)
        if details and score(details[0][1]) > score(ranked[0][0]):
            evidence.append(examples_text)
        else:
            evidence.insert(0, examples_text)
    return metrics, evidence


def _aligned_series(records, key, counts):
    series = []
    for i, record in enumerate(records):
        matches = [v["values"] for v in record.get("breakdown", []) if (v["label"], v["unit"]) == key]
        if len(matches) != 1 or sum(Decimal(x) for _, x in matches[0]) != counts[i]:
            return []
        values = {k: Decimal(v) for k, v in matches[0]}
        if series and values.keys() != series[0].keys():
            return []
        series.append(values)
    return series


def institution_grid(records, instruction, *, paired=False):
    """A compact table only for fully comparable, validated submissions."""
    if not 2 <= len(records) <= 8 or any(r.get("audit", {}).get("problems") for r in records):
        return
    _, ranked, totals, _, _ = measures(records, instruction)
    names = [clean(r["name"]) for r in records]
    if len(set(names)) != len(names) or any(not re.fullmatch(r"[가-힣A-Za-z0-9 ()·-]{1,16}", n) for n in names):
        return
    common = [k for k in ranked if len(totals[k]) == len(records) and
              re.fullmatch(r"[가-힣A-Za-z0-9 ]{1,10}", k[0])]
    if not common:
        return
    label, unit = common[0]
    series = _aligned_series(records, common[0], totals[common[0]])
    axes = list(series[0]) if series else []
    keys = common[:min(3, 5-len(axes))]
    columns = [[Decimal(s[a]) for s in series] for a in axes]
    columns.extend([totals[k][i] for i in range(len(records))] for k in keys)
    headings = ["기관", *axes, *(f"{key}({u})" for key, u in keys)]
    if len(set(headings)) != len(headings):
        return
    grid = [headings, *[[name, *map(fmt, values)] for name, values in zip(names, zip(*columns))],
            ["계", *(fmt(sum(col)) for col in columns)]]
    secondary = []
    if paired and axes and len(keys) > 1:
        secondary = _aligned_series(records, keys[1], totals[keys[1]])
        if secondary and secondary[0].keys() == series[0].keys():
            # Render paired values only if both axes reconcile independently.
            secondary.append({a: sum(r[a] for r in secondary) for a in axes})
            for j, axis in enumerate(axes, 1):
                grid[0][j] = f"{axis}({unit}/{keys[1][1]})"
                for row, amounts in zip(grid[1:], secondary):
                    row[j] += "/" + fmt(amounts[axis])
        else:
            secondary = []
    detail = ""
    if axes:
        total = sum(columns[len(axes)])
        parts = []
        for axis, col in zip(axes, columns):
            value = sum(col)
            share = ""
            if total > 0 and all(min(c) >= 0 for c in columns[:len(axes)]):
                percent = (Decimal(100) * value / total).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                share = f"({fmt(percent)}%)"
            amount = f" · {keys[1][0]} {fmt(secondary[-1][axis])}{keys[1][1]}" if secondary else ""
            parts.append(f"{axis} {fmt(value)}{unit}{share}{amount}")
        detail = label + " · " + ", ".join(parts)
    summary = ", ".join(f"{name} {value}{unit}" for name, value in
                        ((row[0], row[1+len(axes)]) for row in grid[1:-1]))
    return dict(id="breakdown", section="기관별 집계", grid=grid, detail=detail,
                auto=detail or summary, short=detail or summary)


def draft(task, records):
    n, total = len(records), task["total"]
    stamp = datetime.fromtimestamp(task["requested"], KST).strftime("%Y. %m. %d. %H:%M")
    metrics, examples = aggregate(records, task["instruction"])
    rows = []

    def add(key, section, text, short=None):
        rows.append(dict(id=key, section=section, auto=text, short=short or text))

    deadline = task["deadline"].replace("-", ". ") + "."
    add("overview", "조사 개요", f"조사 대상 {total}개 기관 · 제출 기한 {deadline}")
    add("status", "제출 현황", f"전체 {total}곳 중 {n}곳 반영({100 * n / total:.1f}%) · {stamp} 기준")
    if metrics:
        add("metrics", "주요 결과", " · ".join(metrics[:3]), metrics[0])
    if table := institution_grid(records, task["instruction"]):
        rows.append(table)
    elif examples:
        add("examples", "주요 결과", " · ".join(examples[:2]), examples[0])
    if not metrics and not examples:
        add("metrics", "주요 결과", f"기관별 회신 {n}건을 반영했으며 공통 집계 항목은 확인이 필요합니다.")
    return rows
