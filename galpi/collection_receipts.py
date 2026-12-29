"""Durable mail provenance, conflict decisions and presentation of both submission paths."""

import json

from .backend.extraction import MAX_UPLOAD
from .backend.materials import ingest
from .backend.store import dump, digest, now, uid
from . import edition_review, collection_review, collection_validation
from .collection_submit import register
from .team_access import require


def connect(db, job, spec):
    targets = {
        row["name"]: row["id"]
        for row in db.execute("SELECT id,name FROM hwpx_targets WHERE collection=?", (job,))
    }
    require(all(name in targets for name in spec["addresses"].values()), 422)
    spec = dict(
        spec,
        names=targets,
        addresses={k: targets[v] for k, v in spec["addresses"].items()},
    )
    old = db.execute("SELECT spec FROM collection_mail WHERE job=?", (job,)).fetchone()
    if old:
        require(json.loads(old[0]) == spec, 409)
        return
    db.execute("INSERT INTO collection_mail(job,spec) VALUES(?,?)", (job, dump(spec)))


def same(db, target, sha):
    return db.execute(
        """SELECT h.id,h.source FROM hwpx_submissions h JOIN sources s ON s.id=h.source
           WHERE h.target=? AND s.hash=? ORDER BY h.rowid DESC LIMIT 1""",
        (target, sha),
    ).fetchone()


def decision(db, item, target, stamp, *, issues=()):
    current = db.execute(
        """SELECT h.*,s.hash FROM hwpx_submissions h JOIN sources s ON s.id=h.source
           WHERE h.id=? AND h.target=?""",
        (target["applied"], target["id"]),
    ).fetchone()
    if item["reason"]:
        return item["reason"]
    # Time is a veto, never sufficient evidence for a replacement.
    newest = db.execute(
        """SELECT max(submitted) FROM (
               SELECT submitted FROM hwpx_submissions WHERE target=?
               UNION ALL SELECT submitted FROM collection_points WHERE target=?
           ) AS receipts""",
        (target["id"], target["id"]),
    ).fetchone()[0]
    if newest is not None and stamp <= newest:
        return "기존 반영본보다 발송 시각이 이르거나 같습니다."
    # A known reply needing completion can be registered without changing
    # the applied file. Ambiguous identity, round and older mail stay candidates.
    if not current or (issues and item["threaded"]):
        return ""
    if not item["correction"]:
        return "다른 내용의 회신입니다. 정정 대상이 명확하지 않습니다."
    authors = db.execute("SELECT 1 FROM collection_points WHERE submission=?", (current["id"],)).fetchone()
    if current["channel"] == "weekly":
        return "주간계획 제출본과 정정 메일의 내용이 다릅니다."
    if current["channel"] != "mail" or authors:
        return "공동편집 제출본과 정정 메일의 내용이 다릅니다."
    if (
        not db.execute(
            "SELECT 1 FROM collection_mail_items WHERE submission=? AND sender=?",
            (current["id"], item["sender"]),
        ).fetchone()
        or not item["threaded"]
    ):
        return "같은 발신자의 원 요청 회신인지 확인하세요."
    if (
        target["dirty"]
        or target["room"]
        or (target["head"] != target["series"] and target["draft_hash"] != current["hash"])
    ):
        return "공동 작성본이 있습니다. 정정 메일과 비교한 뒤 선택하세요."
    if db.execute(
        "SELECT 1 FROM collection_mail_items WHERE target=? AND state='candidate'",
        (target["id"],),
    ).fetchone():
        return "이 기관에 먼저 확인할 다른 회신이 있습니다."
    return ""


class Recorded(Exception):
    """No additional file is needed for this message."""


def receive(store, user, job, item, name, data, origin, *, guard=None):
    """Pin bytes and their disposition together. Never write a mail arrival to the live team head."""
    sha = digest(data)
    key = uid("M")
    issues = collection_validation.inspect(store, job, data)
    if issues and item.get("structure") and item["threaded"]:
        # The request and sender are known. Record a malformed reply as a
        # submission under review, never an eligible automatic replacement.
        item = dict(item, reason="")

    def reserve(db, sid, status):
        from .collection_close import ensure_open
        ensure_open(db,job)
        if guard:
            guard(db)
        if db.execute(
            "SELECT 1 FROM collection_mail_items WHERE job=? AND origin=?",
            (job, origin),
        ).fetchone():
            raise Recorded
        require(status in ("extracted", "partial", "empty"), 422)
        target = db.execute(
            """SELECT t.*, d.head,g.series,r.room,b.hash AS draft_hash FROM hwpx_targets t
               LEFT JOIN team_docs d ON d.id=t.doc LEFT JOIN sources b ON b.id=d.head
               LEFT JOIN galpi_shares g ON g.doc=t.doc LEFT JOIN team_rooms r ON r.doc=t.doc
               WHERE t.collection=? AND t.id=?""",
            (job, item["target"]),
        ).fetchone()
        # A request can become weekly while the mailbox scan is in progress.
        # Check at registration, before even attributing an identical file to this round.
        uncertain_week = not item["threaded"] and db.execute(
            "SELECT 1 FROM weekly_rounds WHERE job=?", (job,)
        ).fetchone()
        prior = same(db, item["target"], sha) if target and not uncertain_week else None
        # Multiple message identifiers can attest to the same immutable file.
        if prior:
            raise Duplicate(prior)
        if uncertain_week:
            reason = item["reason"] or "주간 요청과의 회신 관계가 불분명합니다. 해당 주의 자료인지 확인하세요."
        else:
            reason = decision(db, item, target, item["stamp"], issues=issues) if target else item["reason"]
        submission = None
        if not reason:
            submission = register(
                db,
                target["id"],
                "mail",
                key,
                dict(id=sid, number=0),
                target["applied"],
                submitted=item["stamp"],
                issues=issues,
            )["id"]
        elif issues:
            collection_review.flag(db, sid, issues, "candidate")
        db.execute("INSERT INTO galpi_editions VALUES(?,?,?)", (sid, sid, ""))
        db.execute(
            """INSERT INTO collection_mail_items
               (id,job,origin,target,source,submission,sender,subject,stamp,state,reason,filename)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                key,
                job,
                origin,
                item["target"],
                sid,
                submission,
                item["sender"],
                item["subject"],
                item["stamp"],
                "candidate" if reason else "accepted",
                reason,
                name,
            ),
        )

    try:
        ingest(
            store,
            "@account-" + user,
            "메일 " + key[1:9] + " " + name[:172] + ("" if len(name) <= 172 else ".hwpx"),
            data,
            reserve_version=reserve,
            upload_limit=MAX_UPLOAD,
            defer_vectors=True,
            allow_empty_hwpx=True,
        )
    except Recorded:
        return
    except Duplicate as dup:
        ref = dup.args[0]
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if guard:
                guard(db)
            db.execute(
                """INSERT OR IGNORE INTO collection_mail_items
                   (id,job,origin,target,source,submission,sender,subject,stamp,state,reason,filename)
                   VALUES(?,?,?,?,?,?,?,?,?,'accepted','',?)""",
                (
                    key,
                    job,
                    origin,
                    item["target"],
                    ref["source"],
                    ref["id"],
                    item["sender"],
                    item["subject"],
                    item["stamp"],
                    name,
                ),
            )


class Duplicate(Exception):
    pass


def choose(db, job, change):
    item = db.execute(
        "SELECT i.*,s.hash FROM collection_mail_items i JOIN sources s ON s.id=i.source WHERE i.job=? AND i.id=?",
        (job, change.id),
    ).fetchone()
    require(item)
    if item["state"] != "candidate":
        require(
            (change.action == "ignore" and item["state"] == "ignored")
            or (change.action == "apply" and item["state"] == "accepted" and item["target"] == change.target),
            409,
        )
        return
    if change.action == "ignore":
        db.execute("UPDATE collection_mail_items SET state='ignored' WHERE id=?", (change.id,))
        return
    target = db.execute(
        "SELECT * FROM hwpx_targets WHERE collection=? AND id=?", (job, change.target)
    ).fetchone()
    require(target)
    require(target["applied"] == change.previous, 409)
    prior = same(db, change.target, item["hash"])
    if prior:
        submission = prior["id"]
        collection_review.apply(db, change.target, submission, change.previous, override=True)
    else:
        submission = register(
            db,
            change.target,
            "mail",
            item["id"],
            dict(id=item["source"], number=0),
            change.previous,
            submitted=item["stamp"] or now(),
            override=True,
        )["id"]
    db.execute(
        "UPDATE collection_mail_items SET submission=?,target=?,state='accepted' WHERE id=?",
        (submission, change.target, change.id),
    )


def compare(db, previous, source):
    if not previous:
        return None
    rows = {
        r["id"]: r for r in db.execute("SELECT id,status FROM sources WHERE id IN (?,?)", (previous, source))
    }
    if len(rows) != 2:
        return None
    return edition_review.difference(edition_review.read_pair(db, rows, previous, source))


def describe(db, job, rows, history):
    link = db.execute("SELECT * FROM collection_mail WHERE job=?", (job,)).fetchone()
    applied = {t["id"]: t["applied"] for t in rows}
    items, candidates, senders, mail_times = {}, [], {}, {}
    unselected = {target: [] for target in history}
    for target, entries in history.items():
        for h in entries:
            items[h["id"]] = h
    points = {
        r["submission"]: r
        for r in db.execute(
            """SELECT p.* FROM collection_points p JOIN hwpx_targets t ON t.id=p.target
           WHERE t.collection=? ORDER BY p.rowid""",
            (job,),
        )
    }
    mail = None
    if link:
        spec = json.loads(link["spec"])
        provider = spec.get("provider", "imap")
        waiting = (
            [
                r["subject"] or "제목 없는 회신"
                for r in db.execute(
                    "SELECT subject FROM collection_works_queue WHERE job=? AND done=0 ORDER BY stamp,rowid",
                    (job,),
                )
            ]
            if provider == "works"
            else [
                r["subject"] or "UID " + str(r["message_uid"])
                for r in db.execute(
                    "SELECT subject,message_uid FROM collection_mail_queue WHERE job=? ORDER BY message_uid",
                    (job,),
                )
            ]
        )
        mail = dict(
            title=spec["title"],
            dispatched=bool(spec.get("dispatch")),
            provider=provider,
            last=link["success"],
            pending=len(waiting),
            unchecked=waiting,
            error=link["error"],
            checking=bool(link["lease"] and link["expires"] > now()),
            ignored=link["ignored"],
        )
        for r in db.execute(
            """SELECT i.*,r.issues FROM collection_mail_items i LEFT JOIN collection_reviews r ON r.source=i.source
               WHERE i.job=? ORDER BY i.rowid DESC""",
            (job,),
        ):
            if r["submission"]:
                senders.setdefault(r["submission"], set()).add(r["sender"])
                mail_times[r["submission"]] = r["stamp"]
            difference = None
            if r["state"] == "candidate":
                current = items.get(applied.get(r["target"]))
                difference = compare(db, current["source"] if current else None, r["source"])
                candidates.append(
                    dict(
                        id=r["id"],
                        source=r["source"],
                        time=r["stamp"],
                        sender=r["sender"],
                        subject=r["subject"],
                        target=r["target"],
                        reason=r["reason"],
                        filename=r["filename"],
                        difference=difference,
                        issues=json.loads(r["issues"] or "[]"),
                    )
                )

            if not r["submission"] and r["target"] in unselected:
                unselected[r["target"]].append(
                    dict(
                        id=r["id"],
                        source=r["source"],
                        number=0,
                        time=r["stamp"],
                        mailTime=r["stamp"],
                        channels=["mail"],
                        senders=[r["sender"]],
                        state=r["state"],
                        difference=difference,
                        issues=json.loads(r["issues"] or "[]"),
                    )
                )

    def show(h):
        key = h["id"]
        channels = [h["channel"]]
        if key in points and "coauthor" not in channels:
            channels.append("coauthor")
        if key in senders and "mail" not in channels:
            channels.append("mail")
        last = points.get(key, h)
        return dict(
            id=key,
            source=h["source"],
            number=last["number"],
            time=last["submitted"],
            channels=channels,
            mailTime=mail_times.get(key),
            senders=sorted(senders.get(key, ())),
            state="applied"
            if applied[h["target"]] == key
            else "review"
            if h["review_state"] == "pending"
            else "previous",
            issues=json.loads(h["issues"] or "[]"),
            overridden=h["review_state"] == "overridden",
            difference=None,
        )

    versions = {
        target: unselected[target] + [show(h) for h in entries] for target, entries in history.items()
    }
    return mail, candidates, versions
