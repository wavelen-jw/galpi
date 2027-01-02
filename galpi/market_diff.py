"""Compare only the current publication and the submission under review."""
import json
from os.path import commonprefix
from typing import NotRequired, TypedDict

from . import plugin_compat, plugin_package, tool_market_store
from .connectors import Problem

_ROLES = {"example": "모범 사례", "knowledge": "지식 자료", "template": "출력 서식"}
_STALE = "비교할 버전이 변경되었습니다. 새로고침 후 다시 확인하세요."


def _field(result, label, before, after):
    if before != after:
        result["fields"].append(dict(label=label, before=before, after=after))


def _excerpt(before: bytes, after: bytes, limit: int) -> dict:
    # Find the first difference even at the end of a long minified script.
    # Never run an unbounded line diff or send two entire packages.
    offset, step = 0, 8192
    while offset + step <= min(len(before), len(after)) and before[offset:offset+step] == after[offset:offset+step]:
        offset += step
    offset += len(commonprefix([before[offset:offset+step], after[offset:offset+step]]))
    start = max(0, offset - limit // 4)
    end = start + limit
    return dict(line=before.count(b"\n", 0, offset) + 1,
                # Reader offsets are code points. Avoid splitting a changed
                # character or opening the next page for a deletion at EOF.
                position=len(after[:offset].decode("utf-8", errors="ignore")),
                before=before[start:end].decode("utf-8", errors="replace"),
                after=after[start:end].decode("utf-8", errors="replace"),
                partial=start > 0 or end < max(len(before), len(after)))


def _code(result, old, new):
    paths = sorted(old.keys() | new.keys())
    indices = {name: n for n, name in enumerate(sorted(new))}
    changes = [name for name in paths if old.get(name) != new.get(name)]
    result["unchanged"] = len(paths) - len(changes)
    # Every path is inspected. A large ZIP shares a single excerpt budget.
    limit = min(4096, 65536 // max(1, len(changes)))
    for name in changes:
        before, after = old.get(name), new.get(name)
        action = "추가" if before is None else "삭제" if after is None else "변경"
        entry = dict(name=name, action=action, oldSize=len(before) if before is not None else None,
                     newSize=len(after) if after is not None else None)
        if name.lower().endswith(plugin_compat.REVIEW_TEXT):
            entry.update(_excerpt(before or b"", after or b"", limit))
            if after is not None:
                entry["index"] = indices[name]
        result["files"].append(entry)


def _plugin(db, item, result, package):
    key = item["id"]
    approved, requested = int(item["live"]["version"]), int(item["version"])
    if tool_market_store.blocked(db, key, approved):
        result["note"] = "현재 게시 버전이 긴급 차단되어 코드 비교에서 제외했습니다."
        return

    def read(version, include):
        row = db.execute("""SELECT name,description,kind,address,CASE WHEN ?=1 THEN content END AS body
            FROM galpi_plugin_versions WHERE plugin=? AND version=?""", (int(include), key, version)).fetchone()
        if not row:
            raise Problem(_STALE, 409)
        return row

    old = read(approved, True)
    new = read(requested, package is None)
    for key_name, label in (("name", "이름"), ("description", "설명"), ("kind", "앱 형식"), ("address", "내부 서비스")):
        _field(result, label, old[key_name] or "", new[key_name] or "")
    if old["kind"] == new["kind"] == "url":
        modes = {"login": "사용자 로그인", "service": "등록 서비스", "static": "정적 주소"}
        _field(result, "연결 방식", *(modes[plugin_package.url_reference(bytes(v["body"]))[1]] for v in (old, new)))

    def unpack(row):
        # URL registrations contain only pinned addresses, never service code.
        if row["kind"] == "url":
            result["note"] = "내부 서비스는 저장된 등록 정보만 비교합니다. 별도 연결 시험으로 확인하세요."
            return {}
        try:
            return plugin_package.files(None, row["kind"], bytes(row["body"]))
        except ValueError:
            raise Problem("비교할 플러그인 파일을 읽을 수 없습니다.", 409) from None

    _code(result, unpack(old), unpack(new) if package is None else package)


def _material_id(asset):
    return asset["source"], asset["material"]


def _material_change(db, before, after):
    # Locate the first changed extracted block *before* slicing. A long
    # unchanged preamble need not be transferred to the reviewer.
    parts = """SELECT row_number() OVER w AS pos,
                 sum(length(body)+1) OVER w - length(body)-1 AS start_at,body
          FROM (SELECT n,body FROM blocks WHERE source=? UNION ALL
                SELECT n,body FROM galpi_skill_passages WHERE material=?) b
          WINDOW w AS (ORDER BY n)"""
    row = db.execute(f"""WITH prior AS ({parts}), submitted AS ({parts})
        SELECT pos,coalesce(s.start_at,p.start_at),left(p.body,65536),left(s.body,65536),
               greatest(length(p.body),length(s.body))
        FROM prior p FULL OUTER JOIN submitted s USING (pos)
        WHERE p.body IS DISTINCT FROM s.body ORDER BY pos LIMIT 1""",
        (*_material_id(before), *_material_id(after))).fetchone()
    if not row:
        return dict(note="추출문이 동일합니다.")
    block, start, old, new, length = row
    if old == new:
        return dict(note="변경된 구간이 매우 깁니다. 구간 전체를 확인하세요.", position=start)
    details = _excerpt((old or "").encode(), (new or "").encode(), 4096)
    details["position"] += start
    details["block"] = block
    details["partial"] = details["partial"] or length > 65536
    return details


def _materials(db, result, old, new):
    # Pair existing references before matching replacements by file name.
    remaining = dict(enumerate(old))
    pairs = {}
    for key in (_material_id, lambda a: a["name"]):
        for n, asset in enumerate(new):
            if n in pairs:
                continue
            match = next((i for i, r in remaining.items() if key(r) == key(asset)), None)
            if match is not None:
                pairs[n] = (match, remaining.pop(match))

    def label(i, asset):
        return f'{i+1}번째 · {_ROLES[asset["role"]]} · {asset["name"]}'

    for n, asset in enumerate(new):
        if n not in pairs:
            result["files"].append(dict(name=asset["name"], action="추가", newRole=label(n, asset), index=n))
            continue
        i, prev = pairs[n]
        before, after = label(i, prev), label(n, asset)
        if _material_id(prev) == _material_id(asset) and before == after:
            result["unchanged"] += 1
            continue
        change = dict(name=asset["name"], action="변경", oldRole=before, newRole=after, index=n)
        if _material_id(prev) != _material_id(asset):
            change["action"] = "교체"
            if prev["available"] and asset["available"]:
                change.update(_material_change(db, prev, asset))
            else:
                change["note"] = "현재 이용할 수 없는 자료는 추출문 비교에서 제외했습니다."
        result["files"].append(change)
    for i, prev in remaining.items():
        result["files"].append(dict(name=prev["name"], action="삭제", oldRole=label(i, prev)))


def _skill(db, item, result):
    from .writing.market_editions import read
    old, old_files = read(db, item["id"], item["live"]["version"], live=True)
    new, new_files = read(db, item["id"], item["version"])
    if not old or not new:
        raise Problem(_STALE, 409)
    for key, label in (("title", "이름"), ("description", "설명"), ("prompt", "지침")):
        _field(result, label, old[key], new[key])

    def metadata(row):
        raw = row.get("meta") or {}
        meta = json.loads(raw) if isinstance(raw, str) else raw
        connection = meta.get("connection")
        # Only the declared reference is compared. No connector lookup or credentials.
        ref = (("필수" if connection["required"] else "선택") + " · " + connection["purpose"]
               + " · " + connection["id"]) if connection else ""
        return {"공유용 서식": (meta.get("sharedForm") or {}).get("id",""),
                "한/글 서식": {"press":"보도자료","public-report":"보고서","spoken":"말씀자료"}.get(meta.get("documentStyle") or "", ""),
                "출력 형식": meta.get("outputType", ""), "태그": " · ".join(meta.get("tags", [])), "자료원": ref}

    before, after = metadata(old), metadata(new)
    for label in before | after:
        _field(result, label, before.get(label, ""), after.get(label, ""))
    _materials(db, result, old_files, new_files)


class Comparison(TypedDict):
    fields: list[dict]
    files: list[dict]
    unchanged: int
    note: NotRequired[str]


def compare(db, item, package=None) -> Comparison:
    """Called only from initial admin inspection of an authorized update."""
    from .market_review import PAGE
    result = Comparison(fields=[], files=[], unchanged=0)
    if not item.get("live") or item["status"] != "pending" or not item["inspectable"]:
        raise Problem(_STALE, 409)
    row = db.execute("""SELECT field,extra_fields,tags,example FROM galpi_market
            WHERE kind=? AND source=? AND status='public' AND version=? AND revision=?""",
            (item["kind"], item["id"], item["live"]["version"], item["revision"])).fetchone()
    if not row:
        raise Problem(_STALE, 409)
    _field(result, "업무 분야", " / ".join([row["field"], *row["extra_fields"]]), " / ".join(item["fields"]))
    _field(result, "사용 예", row["example"], item["example"])
    _field(result, "마켓 키워드", " · ".join(row["tags"]), " · ".join(item["tags"]))
    if item["kind"] == "plugin":
        _plugin(db, item, result, package)
    elif item["kind"] == "skill":
        _skill(db, item, result)
    else:
        raise Problem(_STALE, 409)
    for file in result["files"]:
        position = file.pop("position", 0)
        if "index" in file and position >= PAGE:
            file["offset"] = max(0, position - PAGE // 4)
            file["step"] = PAGE
    return result
