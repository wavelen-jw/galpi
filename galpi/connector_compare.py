"""Compare cited numeric results already accepted in the same turn. No I/O."""
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re

from .connector_statistics import _fmt, _number
from .connector_table_regions import PROVINCE_GROUP, mixed_boundaries, province


def _file(hit, measure):
    metrics = hit["analysis_metrics"]
    if (not metrics or metrics["truncated"] or not metrics["overall"]["rows"]
            or measure == "sum" and not metrics["numeric_column"]):
        raise ValueError
    cells = metrics["groups"] if metrics["group_by"] else {"전체": metrics["overall"]}
    values = {}
    for name, cell in cells.items():
        if measure == "sum" and (cell["missing"] or cell["invalid"]):
            continue
        if cell[measure] is not None:
            values[name] = _number(cell[measure])
    period = metrics["reference_dates"]
    scope = "기준일 미확인"
    if period and period["first"] and period["last"]:
        scope = f'{period["first"]}~{period["last"]} (미확인 {period["unknown"]}행)'
    return metrics, values, (f'{scope} · 반복 행 {metrics["duplicates"]}건 포함'
                             f' · 그룹 미분류 {metrics["unassigned"]}행')


def _population(hit):
    values, dimensions = {}, set()
    for source, indicator, subject, period, value, unit, _ in hit["statistics"]["rows"]:
        if source != "KOSIS" or unit != "명" or not re.fullmatch(r"[0-9]{4,8}", period):
            raise ValueError
        dimensions.add((period, indicator))
        name = province(subject.removesuffix(" / 계"))
        number = _number(value)
        if not name or name in values or number is None or number <= 0:
            raise ValueError
        values[name] = number
    if len(dimensions) != 1:
        raise ValueError
    date, measure = dimensions.pop()
    return values, f"{date} · {measure} · 명"


def compare(hits, args):
    """No user-provided numbers, URLs, expressions or join labels are accepted."""
    if (not isinstance(args, dict) or args.keys() != {"left", "right", "measure", "scale"}
            or args["measure"] not in ("rows", "sum") or args["left"] == args["right"]):
        raise ValueError
    left, right, measure, scale = (args[k] for k in ("left", "right", "measure", "scale"))
    a_key, a = hits[left]
    b_key, b = hits[right]
    if a_key != "public-data":
        raise ValueError
    metrics, first, period_a = _file(a, measure)
    label = "행 수" if measure == "rows" else metrics["numeric_column"] + " 합계"
    if b_key == "kosis-data":
        if (type(scale) is not int or scale not in (1, 100, 1000, 10000, 100000, 1000000)
                or metrics["group_by"] != PROVINCE_GROUP):
            raise ValueError
        second, period_b = _population(b)
        formula = f"{left}의 {label} ÷ {right} 수치 × {scale} (소수 4자리 반올림)"
    elif b_key == "public-data" and scale is None:
        other, second, period_b = _file(b, measure)
        if (metrics["group_by"] != other["group_by"]
                or measure == "sum" and metrics["numeric_column"] != other["numeric_column"]):
            raise ValueError
        formula = f"{label} 차이 = {left} − {right}"
    else:
        raise ValueError
    common = sorted(first.keys() & second.keys())
    if not common:
        raise ValueError
    notes = [f"{left} {period_a}", f"{right} {period_b}",
             "두 원자료를 모두 인용한다. 기준일·집계 대상·단위가 다를 수 있어 같은 시점이나 모집단으로 간주하지 않는다.",
             "양쪽에서 확인된 그룹만 계산한다. 한쪽에만 있는 그룹과 결측은 0으로 대체하지 않는다."]
    if metrics["group_by"] == PROVINCE_GROUP and mixed_boundaries(set(first) | set(second)):
        notes.append("통합 전후 시도명 혼재. 행정구역 경계는 보정하지 않았다.")
    rows = []
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 180, ROUND_HALF_UP
        for key in common:
            x, y = first[key], second[key]
            result = x - y if scale is None else (x * scale / y).quantize(Decimal("0.0001"))
            rows.append([key, _fmt(x), _fmt(y), _fmt(result)])
    return dict(sources=[left, right], formula=formula, columns=["그룹", left, right, "계산값"],
                rows=rows, notes=notes)
