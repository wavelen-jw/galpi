"""Named, revocable weekly deliveries. Never persist or return a recurring guest token."""

from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from . import collection, collection_close, collection_weekly as weekly, team_access
from .backend.store import uid


# The first destination remains the default for clients without a selector.
DESTINATIONS = {
    "personal": ("department",),
    "department": ("bureau",),
    "bureau": ("agency", "office"),
    "office": ("agency",),
}
# Before the optional office step each destination had one possible sender.
LEGACY_INPUT = {"department": "personal", "bureau": "department", "agency": "bureau"}


def input_level(row):
    return row["input_level"] or LEGACY_INPUT[row["level"]]


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["accept", "remove"]


def revoke(db, doc, sender=None):
    # A link replacement or withdrawal ends the corresponding recurring grants.
    # Initial provisioning runs with a NULL link_seed and must keep prior grants.
    db.execute(
        """DELETE FROM weekly_routes WHERE (series,origin) IN (
           SELECT w.series,coalesce(o.origin,t.id) FROM hwpx_targets t
           JOIN weekly_rounds w ON w.job=t.collection
           LEFT JOIN weekly_departments o ON o.target=t.id
           WHERE t.doc=? AND t.link_seed IS NOT NULL)"""
        + (" AND sender=?" if sender else ""), (doc, sender) if sender else (doc,)
    )


def record(db, user, data, source, target, receipt):
    """Only a real, explicitly requested delivery can ask for future weeks."""
    route = db.execute(
        """SELECT * FROM weekly_routes WHERE series=? AND origin=? AND sender=?""",
        (target["series"], target["origin"], user),
    ).fetchone()
    if route:
        if not matches(route, source):
            return None
        db.execute("UPDATE weekly_routes SET receipt=?,submitted_source=? WHERE id=?",
                   (receipt, data.source, route["id"]))
        return "active" if route["active"] else "pending"
    if not data.remember:
        return None
    db.execute(
        """INSERT INTO weekly_routes
           (id,sender,series,origin,level,input_level,input_series,space,receipt,submitted_source)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (uid("R"), user, target["series"], target["origin"], source["level"], source["input_level"],
         source["input_series"], source["space"], receipt, data.source)
    )
    return "pending"


def matches(route, source):
    # A folder or series may yield both a bureau plan and an office plan.
    # An agency connection for one of them never authorizes the other.
    return (input_level(route) == source["input_level"]
            and route["level"] in DESTINATIONS[source["input_level"]]
            and route["level"] == source.get("level", route["level"])
            and all(route[k] == source[k] for k in ("space", "input_series")))


# The recurring grant authorizes submission of a single plan. Resolve the actual
# current-week target afresh, never an editor URL, by the original roster ID.
ROUTES = """SELECT r.*,s.title AS series_title,s.manager AS owner,a.display_name AS manager,
                   b.name,c.title,c.deadline,w.clock,w.job,t.id AS target,t.doc,t.team,room.room,
                   t.applied,t.link_seed,x.value AS guest,m.grant_id
            FROM weekly_routes r JOIN weekly_series s ON r.series=s.id
            JOIN galpi_accounts a ON a.workspace=s.manager
            JOIN hwpx_targets b ON b.id=r.origin
            LEFT JOIN weekly_rounds w ON r.series=w.series AND w.week=?
            LEFT JOIN hwpx_collections c ON c.id=w.job AND c.manager=s.manager
            LEFT JOIN (hwpx_targets t LEFT JOIN weekly_departments d ON d.target=t.id)
              ON t.collection=c.id AND coalesce(d.origin,t.id)=r.origin
            LEFT JOIN team_rooms room ON room.doc=t.doc
            LEFT JOIN team_members m ON m.team=t.team AND m.account=s.manager AND m.role='owner' AND m.joined=1
            LEFT JOIN settings x ON x.name=('galpi.guest.' || t.doc)
            WHERE r.sender=? AND """ + weekly._ACTIVE


def routes(db, user, week, route_id=None):
    sql, args = ROUTES, [week, user]
    if route_id:
        sql += " AND r.id=?"
        args.append(route_id)
    return db.execute(sql + " ORDER BY r.rowid", tuple(args)).fetchall()


def writable(db, user, access):
    return not db.execute(
        """SELECT 1 FROM team_members WHERE team=? AND account=? AND role NOT IN ('owner','edit')
           UNION ALL SELECT 1 FROM team_room_access WHERE room=? AND account=? AND kind='removed'""",
        (access["team"], user, access["room"], user)
    ).fetchone()


def available(db, row):
    return (row["active"] and row["target"] and collection.active_token(row)
            and writable(db, row["sender"], row) and not collection_close.receipt(db, row["job"]))


def describe(row):
    return dict(id=row["id"], title=row["title"] or row["series_title"], name=row["name"],
                manager=row["manager"], level=row["level"],
                deadline=row["deadline"] + " " + row["clock"] if row["target"] else None)


def last_delivery(db, user, source, *, target=None, applied=None):
    """Return sender-owned version metadata only. A receipt confers no grant.

    A link holder may have submitted once without enrolling. On reopen show
    only that document family's own record, never a target or its live state.
    An authorized destination may additionally show whether this sender's
    latest delivery to that target is still applied or needs correction.
    """
    where = "h.target=?" if target else "e.series=?"
    row = db.execute(
        """SELECT h.id,h.number,h.submitted,s.hash,r.state
           FROM weekly_deliveries d JOIN hwpx_submissions h ON h.id=d.receipt
           JOIN sources s ON s.id=d.source
           LEFT JOIN galpi_editions e ON e.source=s.id
           LEFT JOIN collection_reviews r ON r.source=h.source
           WHERE d.sender=? AND s.owner=? AND h.channel='weekly' AND """ + where + " ORDER BY h.rowid DESC LIMIT 1",
        (user, "@account-" + user, target or source["root"]),
    ).fetchone()
    if not row:
        return None
    delivery = dict(number=row["number"], time=row["submitted"], same=row["hash"] == source["hash"])
    if target:
        delivery["state"] = ("review" if row["state"] == "pending" else
                             "applied" if row["id"] == applied else "replaced")
    return delivery


def resolve(db, user, data, source):
    week = weekly.monday(weekly.today())
    if source["week"] == weekly.following(week).isoformat():
        rows = routes(db, user, week.isoformat(), data.route)
        if len(rows) == 1:
            row = rows[0]
            if (not data.level or data.level == row["level"]) and matches(row, source) and available(db, row):
                return data.model_copy(update=dict(doc=row["doc"], token=collection.active_token(row),
                                                   level=row["level"]))
    raise HTTPException(409, "weekly_handoff_link")


def connections(db, user):
    rows = db.execute(
        """SELECT r.id,s.title,t.name,r.active,r.level,a.display_name,a.email
           FROM weekly_routes r JOIN weekly_series s ON r.series=s.id
           JOIN hwpx_targets t ON t.id=r.origin JOIN galpi_accounts a ON a.workspace=r.sender
           WHERE s.manager=? ORDER BY r.active,r.rowid DESC""", (user,)
    )
    return [dict(id=row["id"], title=row["title"], name=row["name"], sender=row["display_name"],
                 email=row["email"], level=row["level"], active=bool(row["active"])) for row in rows]


def install(app, routes_api, user_auth):
    from . import weekly_handoff, weekly_tasks

    @routes_api.get("/teams/weekly/destinations")
    def destinations(user: Annotated[str, user_auth], source: str):
        with app.state.store.db() as db:
            db.execute("BEGIN")
            week = weekly.monday(weekly.today())
            plans = weekly_handoff.saved(app.state.store, db, user, source)
            items = []
            if plans["week"] == weekly.following(week).isoformat():
                for row in routes(db, user, week.isoformat()):
                    if matches(row, plans) and available(db, row) and row["job"] != plans["job"]:
                        item = describe(row)
                        delivery = last_delivery(db, user, plans, target=row["target"], applied=row["applied"])
                        if delivery:
                            item["delivery"] = delivery
                        items.append(item)
            result = dict(items=items, number=plans["number"])
            if not items and (delivery := last_delivery(db, user, plans)):
                result["delivery"] = delivery
            return result

    @routes_api.get("/teams/weekly/tasks")
    def tasks(user: Annotated[str, user_auth]):
        with app.state.store.db() as db:
            db.execute("BEGIN")
            return weekly_tasks.overview(app.state.store, db, user)

    @routes_api.post("/teams/weekly/routes/{route}")
    def update(user: Annotated[str, user_auth], route: str, change: Change):
        with app.state.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT s.manager,r.sender FROM weekly_routes r JOIN weekly_series s ON s.id=r.series
                   WHERE r.id=?""", (route,)
            ).fetchone()
            team_access.require(row and user in (row["sender"], row["manager"]))
            if change.action == "accept":
                team_access.require(user == row["manager"], 403)
                db.execute("UPDATE weekly_routes SET active=1 WHERE id=?", (route,))
            else:
                db.execute("DELETE FROM weekly_routes WHERE id=?", (route,))
        return dict(ok=True)
