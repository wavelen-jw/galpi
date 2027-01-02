"""Page only the member's authorized catalog. Never cache grants or draft editions."""
from collections import Counter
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
    private = view.get("tab") == "나만 사용"
    shared = view.get("tab") == "공유받음"
    newest = view.get("order") == "신규순"
    recommended = view.get("order") in ("추천", "관리자 추천")
    detail = view.get("detail")
    found = []
    counts = Counter()
    for item in payload["items"]:
        if detail and item["kind"] + "/" + item["id"] == detail:
            payload["detail"] = item
        if ((view.get("tab") == "둘러보기" and (item.get("owned") or item.get("direct")) and not (item.get("published") or item.get("builtin")))
                or (mine and (item.get("removed") or not (item["owned"] or item["installed"] or item["pinned"] or item.get("updatedEdition"))))
                or (private and not item.get("privateOnly"))
                or (shared and not item["direct"]) or (recommended and not item["recommended"])
                or (view.get("owned") and not item["owned"]) or (view.get("pinned") and not item["pinned"])
                or (view.get("type") and view["type"] != item["kind"])):
            continue
        if words:
            text = "\n".join(map(_compact, (item["name"], item["description"], item["author"],
                                          *item.get("aliases", []), *(row["task"] for row in item.get("exampleRows", [])),
                                          *item["tags"], item.get("short", ""), item["example"], *item["fields"], LABELS[item["kind"]])))
            if not all(w in text for w in words):
                continue
        counts.update(item["fields"])
        if not view.get("field") or view["field"] in item["fields"]:
            found.append(item)
    found.sort(key=lambda i: (mine and not i["pinned"], -i["created" if newest else "popularity"],
                              -i["users"], -i["created"], i["name"], i["kind"], i["id"]))
    # Rank before slicing so late-page recommendations appear once across pages.
    if (view.get("tab") == "둘러보기" and view.get("order") == "기본순"
            and not any(view.get(k) for k in ("term", "owned", "pinned", "field", "type"))):
        front = []
        promoted = set()
        for label, key in (("추천", "recommended"), ("인기", "popularity"), ("신규", "created")):
            candidates = [i for i in found if i[key] and (i["kind"], i["id"]) not in promoted]
            if key == "created":
                candidates.sort(key=lambda i: -i[key])
            for card in candidates[:4]:
                promoted.add((card["kind"], card["id"]))
                front.append(dict(card, showcase=label))
        found = front + [i for i in found if (i["kind"], i["id"]) not in promoted]
    payload["fieldCounts"] = dict(counts)
    start = min(offset // SIZE, max(0, len(found)-1) // SIZE) * SIZE
    payload.update(items=found[start:start+SIZE], total=len(found), offset=start, pageSize=SIZE)
    return payload
