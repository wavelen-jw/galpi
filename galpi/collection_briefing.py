"""Local status and arithmetic for the brief, separate from narrative and private edits."""

from datetime import datetime
from decimal import Decimal
from typing import Any
import json

from . import collection_analysis as analysis
from . import collection_revision as revision
from .collection_messages import clean


def workload(db, job):
    """One category per target. A held correction does not remove the applied edition."""
    counts: dict[str, Any] = dict(missing=0, editing=0, incomplete=0, held=0)
    for r in db.execute(
        """SELECT t.id,t.applied,t.dirty,t.name,(
            SELECT q.issues FROM hwpx_submissions h JOIN collection_reviews q ON q.source=h.source
            WHERE h.target=t.id AND q.state='pending' ORDER BY h.rowid DESC LIMIT 1) AS review
           FROM hwpx_targets t WHERE t.collection=? ORDER BY t.ordinal""",
        (job,),
    ):
        if r["review"]:
            counts["held" if r["applied"] else "incomplete"] += 1
            if r["applied"]:
                counts.setdefault("heldNames", []).append(clean(r["name"]))
                counts.setdefault("issues", {})[r["id"]] = json.loads(r["review"])
        elif not r["applied"]:
            counts["editing" if r["dirty"] else "missing"] += 1
    return counts


def sync_workload(db, job):
    from .collection_close import receipt
    if receipt(db,job):
        return
    # Leave a running job and its lease alone. Publication also calls this to
    # catch edits made during composition. Never revive a failed job here.
    previous = db.execute(
        """SELECT p.lines FROM collection_report_runs r JOIN collection_reports p
           ON r.job=p.job AND r.version=p.version
           WHERE r.job=? AND r.state IN ('ready','review')""",
        (job,),
    ).fetchone()
    if not previous:
        return
    before = json.loads(previous[0])[0].get("workload")
    if before != workload(db, job):
        db.execute(
            """UPDATE collection_report_runs SET version=version+1,state='pending',problem=NULL
               WHERE job=? AND state IN ('ready','review')""",
            (job,),
        )


def context(db, task):
    """Freeze the reference at claim time. Read historical values only from the exact cached editions."""
    job = task["job"]
    data: dict[str, Any] = dict(
        workload=workload(db, job), writingDay=datetime.now(analysis.KST).date().isoformat()
    )
    prior = db.execute(
        """SELECT manifest,confirmed FROM collection_reports WHERE job=? AND confirmed IS NOT NULL
           ORDER BY version DESC LIMIT 1""",
        (job,),
    ).fetchone()
    if not prior:
        return data
    from .collection_report import inputs

    records = inputs(prior)
    if not records or len({r["target"] for r in records}) != len(records):
        return data
    expected = {r["applied"]: r for r in records}
    for cached in db.execute(
        "SELECT target,applied,hash,facts FROM collection_report_facts WHERE job=?",
        (job,),
    ):
        item = expected.get(cached["applied"])
        if (
            item
            and cached["target"] == item["target"]
            and cached["hash"] == item["hash"]
        ):
            saved = json.loads(cached["facts"])
            item.update(amounts=analysis.safe_amounts(saved["amounts"]), cases=saved["cases"])
            if "body" in saved and "entries" in saved:
                item["answers"] = revision.single_answers(saved)
    data.update(baseline=records)
    return data


def _metric(rows, metric, instruction):
    if metric is None:
        return {r["target"]: Decimal(r["cases"]) for r in rows}
    totals = analysis.measures(rows, instruction)[2]
    return {rows[i]["target"]: value for i, value in totals.get(metric, {}).items()}


def movement(task, facts):
    """Compare the main measure by field AND unit. A missing value isn't zero."""
    if not task.get("baseline"):
        return
    prior = task["baseline"]
    old = {r["target"]: r for r in prior}
    new = {r["target"]: r for r in facts}
    added = new.keys() - old.keys()
    removed = old.keys() - new.keys()
    corrected = [
        k
        for k in new
        if k in old
        and any(
            new[k][field] != old[k][field] for field in ("applied", "source", "hash")
        )
    ]
    if not (added or removed or corrected):
        return
    counts = dict(added=len(added), revised=len(corrected), removed=len(removed))
    summary: dict[str, Any] = dict(counts=counts)
    values, ranked, *_ = analysis.measures(facts, task["instruction"])
    if not values or any("amounts" not in r for r in prior):
        return summary
    metric = ranked[0] if ranked else None
    before = _metric(prior, metric, task["instruction"])
    after = _metric(facts, metric, task["instruction"])
    if before.keys() != old.keys() or after.keys() != new.keys():
        return summary
    unit = metric[1] if metric else "건"
    start, end = sum(before.values()), sum(after.values())
    deltas = dict(
        added=sum((after[k] for k in added), Decimal(0)),
        revised=sum((after[k] - before[k] for k in corrected), Decimal(0)),
        removed=-sum((before[k] for k in removed), Decimal(0)),
    )
    if sum(deltas.values()) != end - start:
        return summary

    def value(amount):
        return analysis.fmt(amount) + unit

    def difference(amount):
        return (
            value(abs(amount)) + (" 증가" if amount > 0 else " 감소")
            if amount
            else "증감 없음"
        )

    summary.update(
        label=metric[0] if metric else "사례 수",
        before=value(start),
        after=value(end),
        net=difference(end - start),
        # Local identities only. The same display name can have different
        # changes. Keep the numeric role separate from the rendered table.
        currentOnly={k: value(after[k]) for k in corrected
                     if before[k] != after[k] and after[k] != abs(after[k] - before[k])},
        totalOnly=end != abs(end - start),
        parts={k: difference(v) for k, v in deltas.items() if counts[k]},
        corrections=[
            (new[k]["name"], value(before[k]), value(after[k]))
            for k in corrected
            if before[k] != after[k]
        ],
    )
    # Only compare like-for-like totals. A dash denotes a population outside
    # that report's scope, not a zero response from that population.
    continued = old.keys() & new.keys()
    if added or removed:
        grid = [["구분", "직전 확정본", "현재", "증감"]]

        def append(label, group, original, current):
            if group:
                delta = (current or 0) - (original or 0)
                grid.append([
                    label + f" {len(group)}곳" if label else "합계",
                    value(original) if original is not None else "—",
                    value(current) if current is not None else "—",
                    ("+" if delta > 0 else "") + value(delta),
                ])

        append("기존", continued, sum(before[k] for k in continued), sum(after[k] for k in continued))
        append("추가", added, None, deltas["added"])
        append("제외", removed, -deltas["removed"], None)
        append("", new, start, end)
        summary["grid"] = grid
    return summary


def current_refs(change, facts, data):
    """Identify verified current values that cannot denote a change in magnitude."""
    refs = ["M1"] if change.get("totalOnly") else []
    for fact in facts:
        current = change.get("currentOnly", {}).get(fact["target"])
        if current is None:
            continue
        labels = data["agencies"].get(fact["agency"], {}).get("values", {})
        for ref, label in labels.items():
            if label in (change["label"], change["label"] + " (기관 합계)") and data["slots"][ref] == current:
                refs.append(ref)
    return refs


def evidence(task, facts, permitted):
    """Only aggregates, never an unapproved historical document or a target name."""
    change = task.get("movement")
    current = len(facts)
    when = task.get("writingDay") or datetime.fromtimestamp(task["requested"], analysis.KST).date().isoformat()
    stage: dict[str, Any] = dict(
        appliedAll=current == task["total"],
        outstanding=task["total"] - current,
        pastDeadline=when > task["deadline"],
        basis="직전 확정본" if change else "현재 제출분",
    )
    if change:
        stage.update(change["counts"])
        if "net" in change and all(
            r["source"] in permitted for r in task["baseline"] + facts
        ):
            stage["M1Change"] = {
                k: change[k] for k in ("before", "after", "net", "parts")
            }
    return stage


def comparison(change):
    groups = {"added": "추가 제출", "revised": "정정", "removed": "제외"}
    pieces = []
    for key, label in groups.items():
        count = change["counts"][key]
        if count:
            detail = change.get("parts", {}).get(key)
            pieces.append(f"{label} {count}곳" + (" " + detail if detail else ""))
    short = "직전 확정본 대비 " + ", ".join(pieces)
    if "net" in change:
        if len(pieces) == 1 and change["counts"]["revised"]:
            short = (f"직전 확정본 대비 {change['label']} {change['net']}"
                     f" · 정정 기관 {change['counts']['revised']}곳")
        elif len(pieces) == 1:
            short = f"직전 확정본({change['before']}) 대비 " + pieces[0]
        else:
            short = f"직전 확정본({change['before']}) 대비 {change['net']} · " + ", ".join(pieces)
    items = [f"{clean(name)} {a} → {b}" for name, a, b in change.get("corrections", [])]
    return short + (" · " + ", ".join(items) if items else ""), short


def tracking(counts):
    parts = []
    for key, label in (
        ("missing", "미제출"),
        ("editing", "작성 중"),
        ("incomplete", "보완 필요"),
    ):
        if counts[key]:
            parts.append(f"{label} {counts[key]}곳")
    left = counts["missing"] + counts["editing"] + counts["incomplete"]
    text = f"미반영 {left}곳({', '.join(parts)})" if len(parts) > 1 else "".join(parts)
    if counts["held"]:
        text += (
            " · " if text else ""
        ) + f"수정본 보완 필요 {counts['held']}곳은 이전본 반영 중"
    return text


LOCAL = {"validation", "tracking", "comparison", "correction", "followup"}


def _correction(counts, facts):
    # The draft under review is not an authorised AI source. Use only the
    # local check and the matching value in the currently applied document.
    details = []
    for row in facts:
        issues = counts.get("issues", {}).get(row["target"])
        if not issues:
            continue
        reasons = []
        for issue in issues:
            label = analysis.field(issue["location"].rsplit(" · ", 1)[-1])
            if issue["reason"] == "필수 입력란이 비어 있습니다.":
                values = [(v, u) for k, v, u in row["amounts"] if k == label and u]
                kept = ""
                if len(values) == 1:
                    v, u = values[0]
                    kept = f"(기존 {analysis.fmt(Decimal(v))}{u} 유지)"
                reasons.append(f"{label} 누락{kept}")
            else:
                reasons.append(clean(issue["location"]) + " " + clean(issue["reason"]))
        details.append(clean(row["name"]) + " 수정본 " + ", ".join(reasons))
    return " · ".join(details)


def integrate(task, rows, facts=()):
    """Combine local facts and the narrative before measuring the page."""
    if "workload" not in task:
        return rows
    rows = [dict(r) for r in rows if r["id"] not in LOCAL]
    counts = task["workload"]
    rows[0]["workload"] = counts
    if any(f.get("audit", {}).get("problems") for f in facts):
        warning = "일부 수치 집계 제외 · 세부값과 합계 확인 필요"
        rows.append(dict(id="validation", section="제출 현황", auto=warning, short=warning))
    actions = []
    if counts["missing"]:
        late = task.get("writingDay", "") > task.get("deadline", "")
        actions.append("미제출 기관에 " + ("제출 가능 시점 확인" if late else "제출 기한 재안내"))
    if counts["editing"]:
        actions.append("작성 중인 기관은 제출 완료 여부 확인")
    if counts["incomplete"]:
        actions.append("보완이 필요한 기관에 누락·오류 항목 확인 요청")
    if status := tracking(counts):
        rows.append(dict(id="tracking", section="제출 현황", auto=status, short=status))
    if actions:
        note = " · ".join(actions)
        rows.append(dict(id="followup", section="제출 현황", auto=note, short=note))
    if held := counts.get("heldNames"):
        detail = _correction(counts, facts)
        action = ", ".join(held) + "에 수정본 보완 요청"
        rows.append(dict(
            id="correction", section="제출 현황",
            auto=detail + " · 보완 요청" if detail else action, short=action,
        ))
    if change := task.get("movement"):
        text, short = comparison(change)
        index = next((i for i, r in enumerate(rows) if r["section"] not in
                      ("조사 개요", "제출 현황", "향후 조치")), None)
        if index is not None:
            row = dict(id="comparison", section=rows[index]["section"], auto=text, short=short)
            if "grid" in change and rows[0].get("presentation") != "{변동요약}":
                row["grid"] = change["grid"]
                detail = ", ".join(
                    f"{clean(name)} {a} → {b}" for name, a, b in change["corrections"]
                )
                revised = change["counts"]["revised"]
                row["detail"] = " · ".join(filter(None, [f"정정 {revised}곳" if revised else "", detail]))
            rows.insert(index + 1, row)
    return rows
