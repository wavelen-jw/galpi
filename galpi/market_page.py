"""Page only the member's authorized catalog. Never cache grants or draft editions."""
from unicodedata import normalize

from .connectors import Problem

SIZE = 36
LABELS = {"agent": "에이전트", "skill": "스킬", "plugin": "플러그인", "connector": "커넥터"}


def _compact(text):
    return "".join(normalize("NFKC", text).lower().split())


def paginate(payload, view):
    offset = view.get("offset", 0)
    term = view.get("term", "")
    if (type(offset) is not int or offset < 0 or not isinstance(term, str) or len(term) > 256
            or any(not isinstance(view.get(k, ""), str) for k in ("tab", "type", "field", "order", "detail"))
            or any(type(view.get(k, False)) is not bool for k in ("owned", "pinned"))):
        raise Problem("검색 조건을 확인하세요.")
    words = [_compact(word) for word in term.split()]
    mine = view.get("tab") == "내 도구"
    shared = view.get("tab") == "공유받음"
    newest = view.get("order") == "신규순"
    recommended = view.get("order") == "관리자 추천"
    detail = view.get("detail")
    found = []
    for item in payload["items"]:
        if detail and item["kind"] + "/" + item["id"] == detail:
            payload["detail"] = item
        if ((mine and (item.get("removed") or not (item["owned"] or item["installed"] or item["pinned"] or item.get("updatedEdition"))))
                or (shared and not item["direct"]) or (recommended and not item["recommended"])
                or (view.get("owned") and not item["owned"]) or (view.get("pinned") and not item["pinned"])
                or (view.get("type") and view["type"] != item["kind"])
                or (view.get("field") and view["field"] != item["field"])):
            continue
        if words:
            text = "\n".join(map(_compact, (item["name"], item["description"], item["author"],
                                          *item.get("aliases", []), *(row["task"] for row in item.get("exampleRows", [])),
                                          *item["tags"], item.get("short", ""), item["example"], item["field"], LABELS[item["kind"]])))
            if not all(w in text for w in words):
                continue
        found.append(item)
    found.sort(key=lambda i: (mine and not i["pinned"], -i["created" if newest else "popularity"],
                              -i["users"], -i["created"], i["name"], i["kind"], i["id"]))
    start = min(offset // SIZE, max(0, len(found)-1) // SIZE) * SIZE
    payload.update(items=found[start:start+SIZE], total=len(found), offset=start, pageSize=SIZE)
    return payload
