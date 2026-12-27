"""Owner-controlled work snapshots. Plugin storage calls never see these records."""
from dataclasses import dataclass
import json
import re
from time import time_ns
from urllib.parse import unquote

from starlette.exceptions import HTTPException

from .plugin_store import STORAGE_LIMIT, VALUE_LIMIT, _ready


@dataclass(frozen=True, repr=False)
class Target:
    plugin: str
    name: str
    version: int
    work_key: str
    scope: str


_INVALID = "저장할 작업의 형식과 민감한 항목을 확인하세요."
_CHANGED = "저장본이 다른 화면에서 바뀌었습니다. 다시 열어 확인하세요."
_FIELD = re.compile(
    r"(text|search|number|date|time|datetime-local|week|month|range|color|checkbox|radio|textarea"
    r"|select-one|select-multiple):(?:id:[a-zA-Z0-9_!~*'().%-]+|name:[a-zA-Z0-9_!~*'().%-]+:\d+|position:\d+)"
)
_PRIVATE = re.compile(
    r"__proto__|^constructor$|^prototype$|pass(word|code|phrase|wd)|pwd|login|sign.?in|user.?name"
    r"|token|secret|credential|auth(?!or\b)|api.?key|private.?key|one.?time|otp|\bpin\b|verification"
    r"|security.?code|cvv|cvc|card.?number|cookie|session.?id|암호|비밀|비번|인증|로그인|아이디|보안.?코드|주민(등록)?.?번호|카드.?번호",
    re.I,
)


def _safe_state(value, depth=0):
    if depth > 20:
        return False
    if isinstance(value, dict):
        return all(not _PRIVATE.search(k) and _safe_state(v, depth+1) for k,v in value.items())
    if isinstance(value, list):
        return all(_safe_state(v, depth+1) for v in value)
    return True  # The JSON encoder rejects non-finite numbers.


def _safe_field(key, value):
    match = _FIELD.fullmatch(key) if len(key) <= 256 else None
    if not match or re.search(r"%(?![0-9a-fA-F]{2})", key) or _PRIVATE.search(unquote(key, errors="strict")):
        return False
    if match[1] in ("checkbox", "radio"):
        return isinstance(value, bool)
    return isinstance(value, str) and len(value) <= 60000


def _encode(draft, updated):
    """Validate independently of the host browser or any particular app."""
    if (not isinstance(draft, dict) or draft.keys() - {"fields", "state", "excerpt", "updated"}
            or type(draft.get("updated")) is not int or not 0 <= draft["updated"] < 2**53):
        raise HTTPException(400, _INVALID)
    fields = draft.get("fields")
    state = draft.get("state", {})
    excerpt = draft.get("excerpt", "")
    if (not isinstance(fields, dict) or len(fields) > 128
            or not isinstance(excerpt, str) or not (fields or state or excerpt)
            or ("state" in draft and (not isinstance(state, dict) or type(state.get("v")) is not int
                                      or not 0 < state["v"] < 2**53 or not _safe_state(state)))):
        raise HTTPException(400, _INVALID)
    try:
        if not all(_safe_field(k,v) for k,v in fields.items()):
            raise HTTPException(400, _INVALID)
        payload = json.dumps(dict(draft, updated=updated // 1000), ensure_ascii=False,
                             allow_nan=False, separators=(",", ":"))
        size = len(payload.encode())
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(400, _INVALID) from None
    if size > VALUE_LIMIT:
        raise HTTPException(413, "작업 한 건은 64 KiB까지 저장할 수 있습니다.")
    return payload, size


def _records(db, uid, target, key=None, *, read=False):
    sql = """SELECT w.id,w.plugin,w.app_name,w.version,w.updated,w.revision,
        i.work_key IS NOT NULL AS connected"""
    if read:
        sql += ",w.payload"
    sql += """ FROM galpi_plugin_work w LEFT JOIN galpi_plugin_installs i USING(account,plugin,work_key)
        WHERE w.account=?"""
    params = [uid]
    if target:
        sql += " AND w.plugin=? AND w.scope=?"
        params.extend([target.plugin, target.scope])
    if key:
        sql += " AND w.id=?"
        params.append(key)
    return db.execute(sql+" ORDER BY w.updated DESC,w.id", params)


def _metadata(row):
    return dict(key=row["id"], id=row["plugin"], name=row["app_name"], version=row["version"],
                updated=row["updated"] // 1000, revision=row["revision"], connected=row["connected"])


def _save(db, uid, target, data):
    updated = time_ns() // 1000
    payload, size = _encode(data["draft"], updated)
    slot = (uid, target.plugin, target.work_key, target.version, target.scope)
    # Under the same transaction lock as version switches, revocations and
    # personal storage. A missing row is never recreated by a stale autosave.
    old = db.execute("""SELECT id,revision FROM galpi_plugin_work
        WHERE account=? AND plugin=? AND work_key=? AND version=? AND scope=?""", slot).fetchone()
    if data["revision"] != (old["revision"] if old else ""):
        raise HTTPException(409, _CHANGED)
    used = db.execute("""SELECT coalesce(sum(octet_length(payload)),0) FROM galpi_plugin_work
        WHERE account=? AND plugin=? AND id<>?""", (uid, target.plugin, old["id"] if old else "")).fetchone()[0]
    if used + size > STORAGE_LIMIT:
        raise HTTPException(413, "이 플러그인의 작업 저장 한도 512 KiB를 초과했습니다. 내 저장 데이터에서 보관 중인 작업을 확인하세요.")
    row = db.execute("""INSERT INTO galpi_plugin_work(account,plugin,work_key,version,scope,app_name,updated,payload)
        VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(account,plugin,work_key,version,scope) DO UPDATE
        SET updated=excluded.updated,payload=excluded.payload,revision=excluded.revision
        WHERE galpi_plugin_work.revision=?
        RETURNING id,plugin,app_name,version,updated,revision,true AS connected""",
        (*slot, target.name, updated, payload, data["revision"])).fetchone()
    if not row:
        raise HTTPException(409, _CHANGED)
    return dict(item=_metadata(row))


def manage(db, uid, data, target: Target | None):
    """A live run supplies its target server-side. Account-only access never starts an app."""
    _ready(db)
    method = data.get("method")
    fields = {"action", "method"}
    if target:
        fields.add("run")
    if method == "list" and data.keys() == fields:
        return dict(items=[_metadata(r) for r in _records(db, uid, target)])
    if method == "save":
        if not target:
            raise HTTPException(403, "플러그인을 다시 실행하세요.")
        if data.keys() != fields | {"draft", "revision"} or not isinstance(data["revision"], str):
            raise HTTPException(400, _INVALID)
        return _save(db, uid, target, data)
    key = data.get("key")
    if (method not in ("read", "delete") or (method == "delete" and target)
            or data.keys() - fields - {"key", "revision", "confirm"}
            or not isinstance(key, str) or not re.fullmatch("[a-f0-9-]{36}", key)
            or not isinstance(data.get("revision"), str)):
        raise HTTPException(400, _INVALID)
    row = _records(db, uid, target, key, read=method == "read").fetchone()
    if not row:
        raise HTTPException(404, "저장한 작업을 찾을 수 없습니다.")
    if row["revision"] != data["revision"]:
        raise HTTPException(409, _CHANGED)
    if method == "delete" or (target and not row["connected"]):
        if data.get("confirm") is not True:
            raise HTTPException(409, "보관한 작업의 사용 또는 삭제를 확인하세요.")
    if method == "delete":
        db.execute("DELETE FROM galpi_plugin_work WHERE account=? AND id=? AND revision=?",
                   (uid, key, row["revision"]))
        return True
    return dict(item=_metadata(row), draft=json.loads(row["payload"]))
