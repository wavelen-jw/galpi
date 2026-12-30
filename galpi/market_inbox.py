"""Member notices are scoped to accessible tools. No review reasons or recipient names."""
from .connectors import Problem


def deliver(db, event, *, block=False):
    if block:
        db.execute("""INSERT INTO galpi_market_inbox(account,event)
            SELECT p.owner,e.id FROM galpi_market_events e JOIN galpi_plugins p ON p.id=e.source
              WHERE e.id=?
            UNION SELECT i.account,e.id FROM galpi_market_events e JOIN galpi_plugin_installs i
              ON i.plugin=e.source AND i.version::text=e.version WHERE e.id=?""", (event,event))
    else:
        db.execute("""INSERT INTO galpi_market_inbox(account,event)
            SELECT m.owner,e.id FROM galpi_market_events e JOIN galpi_market m
              ON m.kind=e.kind AND m.source=e.source
            WHERE e.id=? AND e.kind IN ('skill','plugin')""", (event,))


def _updates(db, uid, items):
    # Only a currently offered newer version can create a notice. A pending
    # market submission can't leak through a receipt or trigger a read grant.
    updates = []
    for item in items:
        when = item.pop("_offerTime", 0)
        if item["owned"] or item.get("builtin"):
            continue
        if item["kind"] == "skill" and item.get("updatedEdition"):
            version = item["version"]
            message = "지침과 공개 자료를 확인한 뒤 새 버전을 추가하세요."
        elif (item["kind"] == "plugin" and item["installed"]
              and int(item["latest"]) > int(item["version"])):
            version = item["latest"]
            message = "필요 권한과 복원 범위를 확인한 뒤 업데이트하세요."
        else:
            continue
        key = item["id"]
        updates.append(dict(id=f'update.{item["kind"]}.{key}.{version}', kind=item["kind"], source=key,
                            version=version, name=item["name"], action="업데이트", message=message,
                            created=max(when, item["created"])))
    if updates:
        read = {tuple(row) for row in db.execute("""SELECT kind,source,version
            FROM galpi_market_update_reads WHERE account=?""", (uid,))}
        for entry in updates:
            entry["read"] = (entry["kind"],entry["source"],entry["version"]) in read
    return updates


def attach(db, uid, payload):
    items = payload["items"]
    notices = _updates(db, uid, items)
    visible = [i["id"] for i in items if not i.get("builtin") and i["kind"] in ("plugin","skill")]
    if visible:
        # No SELECT * on the event table. The private reason, actor and
        # inspection receipt must never be serialized to the member client.
        for r in db.execute("""SELECT e.id,e.kind,e.source,e.version,e.name,e.action,
                    e.feedback,e.created,i.seen
                FROM galpi_market_inbox i JOIN galpi_market_events e ON e.id=i.event
                WHERE i.account=? AND e.source=ANY(?::text[]) AND
                    e.action IN ('승인','반려','게시 중지','긴급 차단','차단 해제','소유권 이전')
                ORDER BY e.created DESC,e.id LIMIT 100""", (uid,visible)):
            text = {"소유권 이전":"게시본의 담당자가 되었습니다. 직접 공유와 설치 권한을 확인하세요.", "승인":"신청한 버전이 승인되었습니다.", "반려":"보완 후 다시 신청하세요.",
                    "게시 중지":"마켓 게시가 중지되었습니다.",
                    "긴급 차단":"이 버전의 실행이 중지되었습니다. 개인 저장 데이터는 유지됩니다.",
                    "차단 해제":"이 버전의 차단이 해제되었습니다. 이용 권한을 확인하고 다시 실행하세요."}
            notices.append(dict(id=r["id"],kind=r["kind"],source=r["source"],version=r["version"],
                                name=r["name"],action=r["action"],message=r["feedback"] or text[r["action"]],
                                created=r["created"]/1_000_000,read=r["seen"]))
    notices.sort(key=lambda x:x["created"],reverse=True)
    payload.update(notifications=notices, unread=sum(not n["read"] for n in notices))
    return payload


def mark(db, uid, payload, data):
    key = data.get("notification")
    if "notification" in data and (not isinstance(key,str) or not key):
        raise Problem("읽음으로 표시할 알림을 선택하세요.")
    selected = [n for n in payload["notifications"] if key is None or n["id"] == key]
    if key and not selected:
        raise Problem("더 이상 확인할 수 없는 알림입니다.", 404)
    events = []
    for n in selected:
        if n["read"]:
            continue
        if n["action"] == "업데이트":
            db.execute("""INSERT INTO galpi_market_update_reads(account,kind,source,version)
                VALUES(?,?,?,?) ON CONFLICT(account,kind,source) DO UPDATE SET version=excluded.version""",
                (uid,n["kind"],n["source"],n["version"]))
        else:
            events.append(n["id"])
        n["read"] = True
        payload["unread"] -= 1
    if events:
        db.execute("UPDATE galpi_market_inbox SET seen=true WHERE account=? AND event=ANY(?::text[])", (uid,events))
    return payload
