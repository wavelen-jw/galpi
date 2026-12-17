"""Optional account context. Projections of existing grants, never new facts.

Rank source locations, not the meaning of a change. Keep the actual approved
choice and later user messages separate from assistant text. Only send exact
excerpts, with addresses the ordinary read/related tools and the UI can reopen.
"""
import json
from itertools import takewhile
import re

from chatnext.compaction import policy
from chatnext.materials import excerpt, model_passage, ranked
from chatnext.runtime import limits
from chatnext.store import dump
from .personal import profile
from .recurrence import temporary
from .sources import timestamp

# Search terms only. These never select a skill, assign a task, infer acceptance,
# parse a decision or change the question. Short references can use recency.
_HISTORY = re.compile(r"지난번|아까|지난\s*대화|저번|이전[에의 ]|앞서|지난주|그때|전에\s|직전|지난\s*달|예전에|지난\s*회의|last time|previous", re.I)
_STOP = set("""그리고 어떻게 지금 이번 오늘 내일 언제 지난 지난번 저번 관련 대한 대해 해당 상황 최근 최신
 이전 전에 앞서 오늘은 맞게 지난주 기준 내용 작성 다시 정리 작성해 써줘 해줘 알려줘 바꿔줘 만들어줘
 문서 보고서 다시써줘 안내해 설명해 준비해 해주세요 부탁해 주겠어 정리해 보여줘 무엇인지 please from this that with last time previous""".split())
_END = re.compile(r"(.{2,}?)(?:으로|에서|에게|처럼|까지|부터|에는|[을를은는이가에의과와로도])$")


def terms(query):
    words = (m[0].casefold() for m in re.finditer(r"[^\W_]{2,}", query[:700]))
    return tuple(dict.fromkeys(w for s in words if s not in _STOP
                               if (w := _END.sub(r"\1", s)) not in _STOP))[:12]


def _score(words, value):
    text = value.casefold()
    return sum(min(8, len(w)) for w in words if w in text)


def _timeline(ev, db, words, past, choices, current):
    """Select a single actual branch. Never concatenate sibling changes."""
    rows = {r["id"]: r for r in ev.history_records(db, outline=True) if r["id"] not in current}
    if not rows:
        return [], None
    # A topic may occur only in a file name or in the previous draft. Neither
    # an inferred title nor a suggested answer establishes user acceptance.
    scores = {}
    for k,r in rows.items():
        score = max(_score(words, r["question"]), _score(words, r["preview"] or ""))
        # An exception in a different thread is a bad example for a new
        # request, even if both drafts concern the same subject.
        scores[k] = 0 if score and not past and temporary(r["question"]) else score
    if words:
        names = {r["id"]: _score(words, r["name"]) for r in db.execute(
            "SELECT id,name FROM sources WHERE owner=? AND approved=1", (ev.owner,))}
        for k, r in rows.items():
            for sid in json.loads(r["attachments"]):
                scores[k] = max(scores[k], names.get(sid, 0))
    for m in choices:
        if m["source"] in rows:
            scores[m["source"]] = max(scores[m["source"]], _score(words, m["body"]))
    best = max(scores.values())
    if (not past and best < 4) or (past and best == 0 and any(len(w) >= 3 for w in words)):
        return [], None

    # Use the newest matching endpoint. Resolve only the best path and tied
    # siblings. An ambiguous branch contributes its common prefix, not a guess.
    children = {r["parent"] for r in rows.values()}
    leads = {}
    for key in reversed(rows):
        parent = rows[key]["parent"]
        root, match = leads.get(parent, (key, False))
        leads[key] = root, match or scores[key] == best
    root = None
    path = None
    for tip in rows:
        origin, match = leads[tip]
        if tip in children or not match or root and root != origin:
            continue
        root = origin
        chain, seen = [], set()
        key = tip
        while key in rows and key not in seen:
            chain.append(key)
            seen.add(key)
            key = rows[key]["parent"]
        chain.reverse()
        if path is None:
            path = chain
        else:
            path = [a for a,b in takewhile(lambda pair: pair[0]==pair[1], zip(path,chain))]
    if not path:
        return [], None
    anchor = max(reversed(path), key=scores.__getitem__) if best else path[0]
    return [rows[k] for k in path], anchor


def _turn(ev, db, key, field, words, width=900):
    r = ev.history_records(db,key).fetchone()
    if not r or not r[field]:
        return None
    text = r[field]
    offset = min((i for w in words if (i:=text.casefold().find(w)) >= 0), default=0)
    begin = max(0,min(len(text)-width,offset-120))
    end = min(len(text),begin+width)
    label = "사용자 원문" if field=="question" else "이전 답변"
    rec: dict = dict(turn=key, at=timestamp(r["created"]), role="user" if field=="question" else "assistant_draft",
               excerpt=text[begin:end], _address=(key,f"{field}:{begin}-{end}",label))
    if temporary(r["question"]):
        rec["applies_to"] = "original_request_only"
    if end-begin < len(text):
        rec.update(range=[begin,end],length=len(text))
    return rec


def _files(ev, db, words, path, selected, history):
    """Exact linked edition plus its latest permitted sibling, not all versions."""
    linked = list(dict.fromkeys([m["applied"] for m in selected if m.get("applied")] +
             [sid for r in reversed(path) for sid in json.loads(r["attachments"])]))
    if path:
        linked.extend(r[0] for r in db.execute("""SELECT s.id FROM sources s JOIN galpi_file_links l
                      ON l.source=s.id WHERE s.owner=? AND s.approved=1
                      AND l.turn IN (SELECT value FROM json_each(?))
                      ORDER BY s.created DESC,s.rowid DESC LIMIT 3""", (ev.owner,dump([r["id"] for r in path]))))
    eligible = {}
    for r in db.execute("""SELECT s.id,s.name,s.version,e.series FROM sources s LEFT JOIN galpi_editions e
          ON s.id=e.source WHERE s.owner=? AND s.approved=1 ORDER BY s.created DESC,s.rowid DESC""", (ev.owner,)):
        eligible[r["id"]] = r
    if not eligible:
        return []
    linked = [k for k in dict.fromkeys(linked) if k in eligible and k not in ev.current_files]
    # Prefer an edition explicitly marked as applied, not a merely newer draft.
    # A shared basename across two libraries is not a lineage.
    newest = {}
    for k,r in eligible.items():
        newest.setdefault(r["series"] or r["name"], k)
    keys = []
    confirmed = {m["applied"] for m in selected if m.get("applied")}
    for key in linked[:2]:
        r = eligible[key]
        recent = newest[r["series"] or r["name"]]
        keys.extend([key, recent] if key in confirmed else [recent, key])
    if words:
        by_name = sorted(eligible, key=lambda k:-_score(words, eligible[k]["name"]))
        keys += [k for k in by_name[:2] if _score(words,eligible[k]["name"]) >= (2 if history else 4)]
    hits = []
    if not keys and words and (history or any(len(w)>=4 for w in words)):
        hits = ranked(db, ev.owner, " ".join(words), limit=4, dense=False, include_structure=True)
        keys.extend(b["source"] for b in hits if _score(words,b["body"]) >= (2 if history else 4))
    results = []
    for key in list(dict.fromkeys(k for k in keys if k not in ev.current_files))[:3]:
        file = eligible[key]
        rows = [b for b in hits if b["source"]==key]
        if words and not rows:
            rows = ranked(db, ev.owner, " ".join(words), source=key, limit=2,
                          dense=False, include_structure=True)
        if not rows:
            rows = excerpt(db,key,1,2,model_view=True)
        data: dict = dict(source=key,title=file["name"],version=file["version"],
                    linked=key in linked,confirmed_applied=key in confirmed,latest_available=newest[file["series"] or file["name"]]==key)
        data["passages"] = []
        for b in rows[:2]:
            passage = model_passage(b,preview=640)
            if limits(passage)>2200:
                continue
            passage["_address"] = (key,b["loc"],file["name"])
            data["passages"].append(passage)
        if data["passages"]:
            results.append(data)
    return results


def project(ev, db, row, provider, frames):
    memories = ev.memory_rows(db)
    q = row["question"]
    past, words = bool(_HISTORY.search(q)), terms(q)
    if (ev.store.explicit_target or (frames or ev.current_files) and not past or not (words or past)):
        return profile(ev,db,row,provider,frames,memories=memories)
    choices = [m for m in memories if m["kind"] not in ("method","preference") and not m.get("daily")]
    path, anchor = _timeline(ev,db,words,past,choices,{f.source for f in frames})
    ids = [r["id"] for r in path]
    # The latest explicit correction can live in a different conversation
    # and omit the original subject entirely. Follow only the recorded chain,
    # and only when both ends were granted for this workspace and model.
    corrected = set()
    if ids and any(m.get("decision",{}).get("supersedes") for m in choices):
        corrected.update(r[0] for r in db.execute("""
            SELECT current.memory FROM galpi_decisions current
            JOIN galpi_decisions old ON old.root=current.root
            JOIN memories m ON m.id=old.memory AND m.owner=?
            WHERE current.ended IS NULL AND old.withdrawn IS NULL
              AND old.ended IS NOT NULL AND (m.scope<>'' OR old.reusable)
              AND m.source IN (SELECT value FROM json_each(?))""", (ev.owner,dump(ids))))
    selected = [m for m in choices if m["source"] in ids or m["id"] in corrected]
    selected.sort(key=lambda m: m["id"] not in corrected)
    # Include matching active decisions even for deictic questions which cannot
    # be ranked against the text of the decision on its own.
    selected_ids = {m["id"] for m in selected[:4]}
    normal = profile(ev,db,row,provider,frames,memories=[m for m in memories if m["id"] not in selected_ids])
    caps = policy(provider)[0]
    room = min(9000, (caps.window - caps.output)//10)
    result = []

    def add(data):
        nonlocal room
        if not data or not past and data.get("applies_to") == "original_request_only":
            return False
        size = limits(data)+32
        if size > room:
            return False
        result.append(data)
        room -= size
        return True

    for m in selected[:4]:
        add(dict(record=m["id"], kind=m["kind"], text=m["body"], source=m["source"],
                 confirmed_action=m.get("decision"), updated=m["updated"],
                 _address=(m["id"],"record","사용자 결정" if m.get("decision") else "저장한 기억")))
    if path:
        # Keep the latest user instructions before spending the remaining
        # space on earlier drafts. Keep roles, sequence and exact read offsets.
        chosen = 0
        order = dict.fromkeys([ids[-1], anchor, ids[0], *reversed(ids)])
        for key in order:
            if chosen >= 10 or room < 1300:
                break
            width = min(620, max(160, (room-1100)//5))
            if add(_turn(ev,db,key,"question",words,width)):
                chosen += 1
        if chosen < len(ids) and (chosen or past):
            add(dict(omitted_turns=len(ids)-chosen, available_via="related"))
    for f in _files(ev,db,words,path,selected,past):
        if not add(f) and len(f["passages"])>1:
            add(dict(f,passages=f["passages"][:1]))
    if path:
        for key in dict.fromkeys([ids[-1], anchor]):
            if room > 420:
                add(_turn(ev,db,key,"answer",words,min(900,(room-150)//4)))
    if not result:
        return normal
    # Allocate citations only after budgeting. Use source order in the
    # request and the UI, regardless of the order in which space was reserved.
    seq = {key:n for n,key in enumerate(ids,1)}
    result.sort(key=lambda m: (seq.get(m.get("turn"),0), m.get("role")=="assistant_draft"))
    for data in result:
        for item in (data, *data.get("passages", ())):
            if "_address" in item:
                source, location, title = item.pop("_address")
                if source in seq:
                    title += f" · {seq[source]}번째 문답"
                item["ref"] = ev.cite(source,location,title)
    return normal+[dict(related_work=result, provenance="Earlier messages in source order. Assistant drafts are unconfirmed. User decisions have their own scope and time.")]


def receipt(item):
    """Only the references in the actual post-budget outgoing record."""
    from astra_agent.context import BOUNDARY
    refs = []
    def scan(value):
        if not isinstance(value, dict):
            return
        ref = value.get("ref")
        if isinstance(ref,str) and re.fullmatch(r"S[1-9][0-9]*",ref):
            refs.append(int(ref[1:]))
        for child in value.get("passages",()):
            scan(child)
    for part in item.get("content", ())[:-1]:
        text = part.get("text","") if isinstance(part,dict) else ""
        if text.startswith(BOUNDARY):
            for record in json.loads(text[len(BOUNDARY):]):
                for candidate in record.get("related_work",()):
                    scan(candidate)
    return list(dict.fromkeys(refs))
