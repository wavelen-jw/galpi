"""Local status and arithmetic for the brief, separate from narrative and private edits."""

from datetime import datetime
from decimal import Decimal
from typing import Any
import json

from . import collection_analysis as analysis
from .collection_messages import clean


def workload(db, job):
    """One category per target. A held correction does not remove the applied edition."""
    counts: dict[str, Any] = dict(missing=0, editing=0, incomplete=0, held=0)
    for r in db.execute(
        """SELECT t.applied,t.dirty,t.name,EXISTS(
            SELECT 1 FROM hwpx_submissions h JOIN collection_reviews q ON q.source=h.source
            WHERE h.target=t.id AND q.state='pending') AS review
           FROM hwpx_targets t WHERE t.collection=? ORDER BY t.ordinal""",
        (job,),
    ):
        if r["review"]:
            counts["held" if r["applied"] else "incomplete"] += 1
            if r["applied"]:
                counts.setdefault("heldNames", []).append(clean(r["name"]))
        elif not r["applied"]:
            counts["editing" if r["dirty"] else "missing"] += 1
    return counts


def sync_workload(db, job):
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
        parts={k: difference(v) for k, v in deltas.items() if counts[k]},
        corrections=[
            (new[k]["name"], value(before[k]), value(after[k]))
            for k in corrected
            if before[k] != after[k]
        ],
    )
    return summary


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
    lead = "직전 확정본 대비 "
    if "net" in change:
        lead += f"{change['label']} {change['before']} → {change['after']}({change['net']}). "
    short = lead + ", ".join(pieces)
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


LOCAL = {"tracking", "comparison", "correction"}


def integrate(task, rows):
    """Refresh facts even on a cached narrative. Never transfer these local rows as user text."""
    if "workload" not in task:
        return rows
    rows = [dict(r) for r in rows if r["id"] not in LOCAL]
    rows[0]["workload"] = task["workload"]
    status = tracking(task["workload"])
    if status:
        rows.append(dict(id="tracking", section="제출 현황", auto=status, short=status))
    # The narrative refers to the applied editions. A later incomplete
    # correction needs its own action even when all originals were received.
    held = task["workload"].get("heldNames", [])
    if held:
        rows.append(
            dict(
                id="correction",
                section="향후 조치",
                auto="(정정본 별도 확인) " + ", ".join(held) + "에 수정본 보완 요청",
                short=f"정정본 보완 요청 {len(held)}곳",
            )
        )
    if task.get("movement"):
        text, short = comparison(task["movement"])
        index = next(
            (i for i, r in enumerate(rows) if r["section"] == "주요 결과"), len(rows)
        )
        rows.insert(
            index, dict(id="comparison", section="주요 결과", auto=text, short=short)
        )
    return rows
