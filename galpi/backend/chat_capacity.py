"""Optional, shared admission limits for signed-in Galpi chat turns."""
from dataclasses import dataclass
import json
import os
import re

from fastapi import HTTPException


def _limit(name):
    value = os.getenv(name, "0")
    if not re.fullmatch(r"0|[1-9][0-9]{0,8}", value):
        raise ValueError("invalid_" + name)
    return int(value)


def _advance(buckets, stamp, limit):
    # Keep at most sixty nonempty one-second buckets. A backward jump of
    # the writer's clock must not grant another window or grow this list.
    now = max(stamp, buckets[-1][0]) if buckets else stamp
    window = [[ts, count] for ts, count in buckets if ts > now - 60]
    used = sum(count for _, count in window)
    if used >= limit:
        # Account for a newly reduced limit when estimating a retry time.
        for ts, count in window:
            used -= count
            if used < limit:
                delay = min(60, ts + 60 - stamp)
                raise HTTPException(429, "chat_rate_limit", headers={"Retry-After": str(delay)})
    if window and window[-1][0] == now:
        window[-1][1] += 1
    else:
        window.append([now, 1])
    return window


def _charge_turn(db, model, limit):
    # The receipt has already been checked. Rollback discards this charge
    # together with the turn if any later admission step rejects the send.
    name = "chat.rpm." + model
    stamp, raw = db.execute(
        """SELECT floor(extract(epoch FROM clock_timestamp()))::bigint,
                  (SELECT value FROM settings WHERE name=?)""", (name,)
    ).fetchone()
    counts = _advance(json.loads(raw) if raw else [], stamp, limit)
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (name, json.dumps(counts)))


@dataclass(frozen=True)
class ChatCapacity:
    user: int
    org: int
    model: int
    rpm: int = 0

    @classmethod
    def configured(cls):
        limits = cls(_limit("GALPI_CHAT_USER_LIMIT"), _limit("GALPI_CHAT_ORG_LIMIT"),
                     _limit("GALPI_CHAT_MODEL_LIMIT"), _limit("GALPI_CHAT_MODEL_RPM"))
        return limits if limits.user or limits.org or limits.model or limits.rpm else None

    def check(self, db, store, owner, policy):
        # Hosted member requests have a trusted workspace ID and organization
        # mapping even with operations logging disabled. Local replays do not.
        organizations = getattr(store, "works_organizations", None)
        if organizations is None:
            return
        model = policy.models.model_id(policy.provider.key) if self.model or self.rpm else None
        if (self.model or self.rpm) and not model:
            raise HTTPException(403, "model_unavailable")
        if self.user or self.org or self.model:
            self._concurrent(db, organizations, owner, policy, model)
        if self.rpm:
            _charge_turn(db, model, self.rpm)

    def _concurrent(self, db, organizations, owner, policy, model):
        uid = owner.partition("-")[2]
        org = organizations.get(uid)  # Unassigned members share one fallback pool.
        users = groups = models = 0

        # The caller holds the same namespace transaction lock as turns INSERT.
        # Only the active set is scanned (turn_running partial index). Continue
        # to count cancelled/expired leases until their turns are fenced.
        for active, provider in db.execute("SELECT owner,provider FROM turns WHERE status='running'"):
            member = active.partition("-")[2]
            users += member == uid
            groups += organizations.get(member) == org
            if self.model:
                models += policy.models.model_id(provider) == model
            if ((self.user and users >= self.user) or (self.org and groups >= self.org)
                    or (self.model and models >= self.model)):
                raise HTTPException(429, "chat_capacity", headers={"Retry-After": "2"})
