"""This week's assignments. Read saved plans and applied versions, never run a model."""

from . import collection_close, collection_review, collection_weekly as weekly
from . import editions, weekly_deliveries, weekly_department, weekly_plan, weekly_routes, workspace


def current_rounds(db, user, week):
    return db.execute(
        """SELECT r.series,r.job,c.deadline,r.clock,s.title FROM weekly_rounds r
           JOIN weekly_series s ON s.id=r.series JOIN hwpx_collections c ON c.id=r.job
           WHERE s.manager=? AND c.manager=? AND r.week=? ORDER BY c.deadline,r.clock,r.rowid""",
        (user, user, week),
    ).fetchall()


def managed(store, db, user, row, plans):
    from . import weekly_manager
    job = row["job"]
    counts = db.execute(
        """SELECT count(*) AS total,count(t.applied) AS applied,
           count(*) FILTER (WHERE EXISTS (
             SELECT 1 FROM hwpx_submissions h JOIN collection_reviews r ON r.source=h.source
             WHERE h.target=t.id AND r.state='pending')) AS review
           FROM hwpx_targets t WHERE t.collection=?""", (job,)
    ).fetchone()
    # A new Monday's board can suggest the same unit before the first receipt.
    levels = {r[0].partition(":")[0] for r in db.execute(
        """SELECT DISTINCT h.request_id FROM hwpx_submissions h JOIN hwpx_targets t ON t.id=h.target
           WHERE t.collection=? AND h.channel='weekly'""", (job,)
    )}
    if not levels:
        levels = {r[0] for r in db.execute(
            """SELECT DISTINCT r.level FROM weekly_routes r JOIN hwpx_targets t ON t.collection=?
               LEFT JOIN weekly_departments d ON d.target=t.id
               WHERE r.series=? AND r.active=1 AND coalesce(d.origin,t.id)=r.origin""", (job, row["series"])
        )}
    authored = db.execute(
        """SELECT coalesce(json_extract(w.plan,'$.level'),'department') AS level
           FROM weekly_department_plans w JOIN sources s ON s.id=w.source
           WHERE s.owner=? AND w.job=? ORDER BY w.rowid DESC LIMIT 1""", ("@account-" + user, job)
    ).fetchone()
    item: dict = dict(job=job, title=row["title"], deadline=row["deadline"] + " " + row["clock"],
                closed=bool(collection_close.receipt(db, job)), **dict(counts), plans=0, changed=[])
    level = authored[0] if authored else next(iter(levels)) if len(levels) == 1 else None
    schedule = weekly_manager.status(store, db, user, job, level)
    if schedule["enabled"]:
        item["automation"] = schedule
        level = schedule["level"]
    if level:
        item["level"] = level
    if authored or schedule["enabled"]:
        history = plans(job, "", level)
        if history:
            # Pausing or losing a model grant does not revoke the manager's own saved HWPX.
            if schedule["enabled"]:
                schedule["source"] = history[0]["source"]
            item.update(plans=len(history), source=history[0]["source"], changed=history[0]["changed"])
    return item


def personal_heads(db, user, start):
    owner = "@account-" + user
    records = db.execute(
        """SELECT p.space,p.source,'mine' AS level FROM weekly_plans p JOIN sources s ON p.source=s.id
           WHERE s.owner=? AND p.week=? ORDER BY p.rowid DESC""", (owner, start)
    ).fetchall()
    return {space: source for (space, _), source in _saved_heads(db, owner, records).items()}


def _saved_heads(db, owner, records):
    if not records:
        return {}
    heads = {r["id"]: group[0] for group in editions.families(db, owner, anchors=[r["source"] for r in records])
             for r in group}
    current = {}
    for row in records:
        head = heads.get(row["source"])
        if head and head["workspace"] in ("", row["space"]):
            current.setdefault((row["space"], row["level"]), head["id"])
    return current


def assignment(db, route, jobs, personal, plans, spaces):
    item = weekly_routes.describe(route)
    item["inputLevel"] = weekly_routes.input_level(route)
    # Show the series name next to the planning period, not a second week
    # (the automatically generated request title includes its send date).
    item["title"] = route["series_title"]
    if not route["active"]:
        # Show the sender's own receipt only. A pending request confers no
        # visibility into the current assignment of a later round.
        review = collection_review.pending(db, route["target"]) if route["target"] else None
        submitted = route["applied"] == route["receipt"]
        flagged = bool(review and review["id"] == route["receipt"])
        if not submitted and not flagged:
            item["deadline"] = None
        return dict(item, state="pending", submitted=submitted, review=flagged)
    if route["target"] and collection_close.receipt(db, route["job"]):
        return dict(item, state="closed")
    if not weekly_routes.available(db, route):
        return dict(item, state="waiting")
    space = route["space"]
    if space:
        if space not in spaces:
            return dict(item, state="waiting")
        item["workspace"] = space
    changed = False
    if item["inputLevel"] == "personal":
        source = personal.get(space)
    else:
        job = jobs.get(route["input_series"], "")
        if route["input_series"] and not job:
            return dict(item, state="waiting")
        if job:
            item["job"] = job
        history = plans(job, space, item["inputLevel"])
        source = history[0]["source"] if history else None
        changed = bool(history and not history[0]["current"])
    if source:
        item["source"] = source
    review = collection_review.pending(db, route["target"])
    if review:
        state = "review"
    elif changed:
        state = "changed"
    elif route["applied"] and route["applied"] != route["receipt"]:
        state = "replaced"
    elif route["applied"]:
        # Saving an identical file creates another edition, not another task.
        different = source and route["submitted_source"] != source and not db.execute(
            """SELECT 1 FROM hwpx_submissions h JOIN sources sent ON sent.id=h.source
               JOIN sources saved ON saved.hash=sent.hash AND saved.id=? WHERE h.id=? AND h.target=?""",
            (source, route["applied"], route["target"])
        ).fetchone()
        state = "changed" if different else "submitted"
    else:
        state = "draft" if source else "ready"
    return dict(item, state=state)


def overview(store, db, user):
    from . import weekly_auto
    period = weekly_plan.period()
    week = weekly.monday(weekly.today()).isoformat()
    owned = current_rounds(db, user, week)
    jobs = {r["series"]: r["job"] for r in owned}
    outgoing = weekly_routes.routes(db, user, week)
    owner = "@account-" + user
    heads = personal_heads(db, user, period["start"])
    # A plan made directly from a folder has no collection board. Keep one
    # shortcut per folder and level, even before a recurring route exists.
    units = db.execute(
        """SELECT w.space, w.source, coalesce(json_extract(w.plan,'$.level'),'department') AS level
           FROM weekly_department_plans w JOIN sources s ON s.id=w.source
           WHERE s.owner=? AND w.week=? AND w.job='' ORDER BY w.rowid DESC""",
        (owner, period["start"]),
    ).fetchall()
    drafts = {(space, "mine"): source for space, source in heads.items()}
    drafts.update(_saved_heads(db, owner, units))
    spaces = ({s["name"]: s.get("title") or s["name"] for s in workspace.catalog(db, owner)}
              if drafts or any(r["space"] for r in outgoing) else {})
    cache = {}

    def plans(job, space, level):
        key = (job, space, level)
        if key not in cache:
            page, _, _ = weekly_department.snapshot(store, db, user, job, space, level)
            cache[key] = [item for item in weekly_department.history(db, user, job, space, page)
                          if item["start"] == period["start"]]
        return cache[key]

    routes = [assignment(db, r, jobs, heads, plans, spaces) for r in outgoing]
    schedules = weekly_auto.overview(store, db, user)
    linked = {item.get("source") for item in routes + schedules}
    saved = [dict(workspace=space, title=spaces[space], level=level, source=source)
             for (space, level), source in drafts.items() if space in spaces and source not in linked]
    boards = [managed(store, db, user, row, plans) for row in owned]
    waiting = weekly_deliveries.waiting(db, [item["job"] for item in boards if item["applied"]])
    for item in boards:
        if item["job"] in waiting:
            item["downstream"] = waiting[item["job"]]
    return dict(**period, outgoing=routes, saved=saved, managed=boards,
                schedules=schedules, connections=weekly_routes.connections(db, user))
