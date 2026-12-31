"""Content-free collection operations. The manager's current organization controls visibility."""
import asyncio
from datetime import date
from functools import wraps
import json
import logging
import re
import secrets

from fastapi import HTTPException

from .backend.store import digest, dump, now, uid
from .ops_log import current

DAY = 86400
AUDIT_TTL = 30 * DAY
EVENTS = {
    "issue": "개인 링크 발급", "revoke": "개인 링크 회수", "open": "배포 서식 열기",
    "public_issue": "공용 링크 발급", "public_revoke": "공용 링크 회수",
    "join": "공동편집 입장", "submit": "제출", "check": "제출 상태 확인",
    "member_ai": "회원 초안 작성", "guest_ai": "외부 초안 작성",
}
REASONS = {
    400: "요청 형식", 401: "로그인 만료", 403: "접근 권한 또는 암호", 404: "대상 없음",
    409: "판본 또는 제출 상태 변경", 410: "기한 만료 또는 회수", 413: "파일 크기",
    415: "파일 형식", 422: "입력값 또는 문서 검사", 423: "취합 마감", 429: "사용 한도 또는 처리 대기",
    499: "요청 중단", 500: "내부 처리 오류", 502: "연결 오류", 503: "일시 중지", 504: "응답 시간 초과",
}


def record(db, job, action, *, ordinal=None, status=200):
    trace = current.get()
    stamp = now()
    detail = dict(action=action, ordinal=ordinal, status=status, at=stamp,
                  trace=trace[1] if trace else secrets.token_hex(12))
    db.execute("""INSERT INTO galpi_form_packets(id,parent,kind,expires,metadata)
               VALUES(?,?,'activity',?,?)""", (uid("F"), job, stamp+AUDIT_TTL, dump(detail)))


def target_event(db, action, *, doc="", target="", status=200):
    # Keep weekly and unrelated team documents on their own audit paths.
    row = db.execute("""SELECT collection,ordinal FROM hwpx_targets t
                        WHERE """ + ("t.doc=?" if doc else "t.id=?") + """
                        AND NOT EXISTS (SELECT 1 FROM weekly_rounds WHERE job=t.collection)""",
                     (doc or target,)).fetchone()
    if row:
        record(db, row[0], action, ordinal=row[1]+1, status=status)


def _attempt(store, doc, action, status):
    # A failed upload rolls back its transaction. Record the category after rollback.
    try:
        with store.db() as db:
            target_event(db, action, doc=doc, status=status)
    except Exception as exc:
        logging.getLogger(__name__).warning("Form event unavailable (%s)", type(exc).__name__)


def submission_failure(store, doc, status):
    _attempt(store, doc, "submit", status)


def observe_exchange(fn):
    @wraps(fn)
    def exchange(store, user, link, raw=None):
        event = "submit" if raw is not None else "check" if type(link).__name__ == "Probe" else "open"
        try:
            result = fn(store, user, link, raw)
        except Exception as exc:
            _attempt(store, link.doc, event, exc.status_code if isinstance(exc, HTTPException) else 500)
            raise
        # Submissions are recorded inside register() so a receipt retry is not a new submission.
        if raw is None:
            _attempt(store, link.doc, event, 200)
        return result
    return exchange


def observe_member_ai(store):
    """Bind only invited jobs. Never send a link or password to the model."""
    def decorator(fn):
        @wraps(fn)
        async def write(user, model, data, request):
            from . import form_agent, weekly_handoff
            details = data.get("invitation")
            if not details:
                return await fn(user, model, data, request)
            try:
                link = form_agent.Link.model_validate(details)
            except ValueError:
                raise HTTPException(422) from None
            key = digest(link.token.encode())

            def verify():
                with store.db() as db:
                    row, version = form_agent.target(db, user, link, key, store)
                    if row["uploadOnly"] or version != link.version:
                        raise HTTPException(409)

            await asyncio.to_thread(weekly_handoff.authorize, store, link, key)
            await asyncio.to_thread(verify)
            packet = {k: v for k, v in data.items() if k != "invitation"}
            result = await fn(user, model, packet, request)
            await asyncio.to_thread(verify)
            await asyncio.to_thread(_attempt, store, link.doc, "member_ai", 200)
            return result
        return write
    return decorator


def _size(db, store, job):
    # Logical size per saved file. Only stat hashes for the visible page.
    rows = db.execute("""WITH files AS (
        SELECT template AS source FROM hwpx_collections WHERE id=?
        UNION SELECT s.source FROM hwpx_targets t JOIN hwpx_submissions s ON t.id=s.target WHERE t.collection=?
        UNION SELECT source FROM collection_reports WHERE job=?
        UNION SELECT source FROM collection_results WHERE job=?)
        SELECT s.hash FROM files LEFT JOIN sources s ON files.source=s.id""", (job,)*4)
    size = db.execute("""SELECT coalesce(sum(octet_length(content)),0)
                         FROM galpi_form_packets WHERE parent=? AND kind='edition'""", (job,)).fetchone()[0]
    missing = 0
    for key, in rows:
        if not key or not re.fullmatch("[0-9a-f]{64}", key):
            missing += 1
            continue
        try:
            size += (store.file_dir/key).stat().st_size
        except OSError:
            missing += 1
    return int(size), missing


def _stats(db, store, job, stamp):
    size, missing = _size(db, store, job)
    daily = [json.loads(row[0]) for row in db.execute(
        "SELECT metadata FROM galpi_form_packets WHERE parent=? AND kind='budget' AND expires>?", (job, stamp))]
    members, errors = db.execute("""SELECT count(*) FILTER (WHERE metadata::jsonb->>'action'='member_ai'),
        count(*) FILTER (WHERE (metadata::jsonb->>'status')::int>=400)
        FROM galpi_form_packets WHERE parent=? AND kind='activity' AND expires>?""",
        (job, stamp+AUDIT_TTL-DAY)).fetchone()
    ai_reports = db.execute("SELECT count(*) FROM collection_reports WHERE job=? AND ai_used=1 AND created>=?",
                            (job, stamp-DAY)).fetchone()[0]
    return dict(bytes=size, missing=missing, members=members, errors=errors, reports=ai_reports,
                guest=len(daily), cents=sum(entry.get("cents", 0) for entry in daily))


def overview(registry, db, user, data):
    from . import collection, market_access
    from .connectors import Problem
    role = market_access.role(registry, db, user)
    org = registry.organizations.get(user)
    if role != "root" and not (role == "manager" and org):
        raise Problem("취합 현황을 볼 수 없습니다.", 403)
    job, offset = data.get("job", ""), data.get("offset", 0)
    state, trace = data.get("state", "all"), data.get("trace", "")
    if (not isinstance(trace, str) or trace and not re.fullmatch("[0-9a-f]{24}", trace)
            or not isinstance(job, str) or job and not re.fullmatch("C[0-9a-f]{16}", job)
            or type(offset) is not int or not 0 <= offset < 2**31 or state not in ("all","soon","late","old")):
        raise Problem("취합 번호나 조회 조건을 확인하세요.", 422)
    today, stamp = collection.today(), now()
    scope = ""
    params = []
    if role == "manager":
        scope = " AND c.manager=ANY(?::text[])"
        params.append([owner for owner, unit in registry.organizations.items() if unit == org])
    if job:
        scope += " AND c.id=?"
        params.append(job)
    if trace:
        scope += """ AND EXISTS (SELECT 1 FROM galpi_form_packets p
                         WHERE p.parent=c.id AND p.kind='activity' AND p.expires>?
                           AND p.metadata::jsonb->>'trace'=?)"""
        params.extend([stamp, trace])
    rows = db.execute("""SELECT c.id, c.deadline, s.created, cl.closed,
        count(t.id) AS total, count(t.applied) AS applied
        FROM hwpx_collections c LEFT JOIN sources s ON s.id=c.template
        LEFT JOIN collection_closures cl ON cl.job=c.id
        LEFT JOIN hwpx_targets t ON t.collection=c.id
        WHERE NOT EXISTS(SELECT 1 FROM weekly_rounds WHERE job=c.id)""" + scope +
        " GROUP BY c.id,c.deadline,c.rowid,s.created,cl.closed ORDER BY c.rowid DESC", tuple(params))
    entries = []
    for row in rows:
        days = (date.fromisoformat(row["deadline"])-today).days
        active = not row["closed"] and row["total"] > row["applied"]
        flags = []
        if active and 0 <= days <= 3:
            flags.append("soon")
        if active and days < 0:
            flags.append("late")
        if active and row["created"] and row["created"] <= stamp-7*DAY:
            flags.append("old")
        if state == "all" or state in flags:
            entries.append(dict(id=row["id"], deadline=row["deadline"], closed=bool(row["closed"]),
                                total=row["total"], applied=row["applied"], flags=flags))
    if job and not entries:
        raise Problem("취합 번호나 조회 범위를 확인하세요.", 404)
    items = entries[offset:offset+10] if not job else entries
    for item in items:
        item.update(_stats(db, registry.store, item["id"], stamp))
    events = []
    more = False
    if job:
        details = db.execute("""SELECT metadata FROM galpi_form_packets
                    WHERE parent=? AND kind='activity' AND expires>?
                      AND (?='' OR metadata::jsonb->>'trace'=?)
                    ORDER BY rowid DESC LIMIT 51 OFFSET ?""", (job, stamp, trace, trace, offset))
        for meta, in details:
            entry = json.loads(meta)
            status = entry["status"]
            events.append(dict(label=EVENTS.get(entry["action"], "기타"), ordinal=entry["ordinal"],
                               trace=entry["trace"], at=entry["at"], status=status,
                               reason=REASONS.get(status, "처리 오류" if status >= 400 else "")))
        more = len(events) > 50
    return dict(total=len(entries), items=items, events=events[:50], more=more)
