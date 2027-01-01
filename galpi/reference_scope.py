"""Per-message boundaries for optional account recall, never new access grants."""
from dataclasses import dataclass
import json
import re

from .backend.request_models import input_limit, intent

# Only references to an external source extend a conversation. Words like
# “revise”, “report” or a subject shared with an older chat are insufficient.
_PAST = re.compile(
    r"^query\s+|지난\s*(?:번|주|달|대화|회의|채팅)|저번|예전에|그때|어제|지난달|"
    r"(?:다른|이전|예전|과거|지난)\s*(?:대화|채팅|세션)|(?:전에|이전에)\s*(?:우리|내가|작성|논의|정한|말한|만든)|"
    r"\b(?:last time|previous chat|yesterday|last month|prior conversation)\b", re.I)
_ORIGINAL = re.compile(
    r"(?:다른|이전|과거|지난)\s*(?:대화|채팅).{0,30}(?:자료|원문)|(?:답변|응답)(?!해|하|할|드|해줘)|"
    r"초안|문안|원고|써\s*준|작성해\s*준|복원|"
    r"\b(?:draft|reply|response|restore)\b", re.I)
_WORK = re.compile(
    r"업무공간|자료함|내\s*파일|(?:저장|업로드|올려\s*둔|올린|내부|소장|기존)\s*(?:한\s*)?(?:파일|문서|자료|계획|방안)|"
    r"(?:파일|문서|보고서|자료|원문|기록|확정본|최종본|저장본|판본)(?:에서|에\s*따라|[을를]?\s*(?:참고|참조|기준|바탕|찾|검색(?!부터|까지|과|을|의|용|률|기능)|열어|읽|비교|확인))|"
    r"\.(?:hwpx?|pdf|docx?|xlsx?|pptx?|csv|txt|md)\b|\b(?:files?|documents?|reference|search|lookup|read)\b", re.I)
# Comparing two attached items alone does not request an account lookup.
_LIBRARY = re.compile(
    r"업무공간|자료함|내\s*파일|보관함|(?:저장(?:해\s*둔|된|한)|보관한|기존|이전|예전|지난|종전|다른|내부)(?:의)?\s*"
    r"(?:[가-힣]+\s+){0,2}(?:파일|문서|자료|계획|방안|보고서|기록|원고|초안|판본|버전|규정|지침)|"
    r"(?:전에|이전에|기존에|미리|예전에)\s*(?:올린|올려|첨부|등록|저장)|\b(?:workspace|previous files?|saved documents?)\b", re.I)
_EXCLUDE = re.compile(
    r"(?:기존|이전|다른|과거|지난).{0,18}(?:참고하지|참조하지|무시|배제|제외|쓰지\s*말|사용하지|활용하지)|"
    r"(?:새로운|새)\s*맥락|(?:이번|이)\s*(?:질문|첨부|대화|자료)만|처음부터\s*새로")
# Concrete work lookups can match an established decision without a filename.
_LOOKUP = re.compile(r"후속\s*업무|진행\s*상황|담당(?:자|\s*부서)|정정|확정|채택|결정사항|우리\s*(?:부서|기관|과|팀)|"
                     r"(?:일정|예산|기한|정원|개관일|기간)(?:은|이|을|\s*확인|\s*$)")
_REVISE = re.compile(r"(?:계획|방안|운영안|추진안|보고서|초안|문안|원고).{0,24}(?:보완|보강|수정|다시\s*써|재작성|복원)")


@dataclass(frozen=True)
class OriginalFile:
    source: str
    label: str
    correction: str | None


@dataclass(frozen=True)
class References:
    documents: bool
    history: bool
    drafts: bool
    fresh: bool = False
    linked: frozenset[str] = frozenset()
    original_file: OriginalFile | None = None
    no_past: bool = False


_ADDRESS = re.compile(r"기억|선호|예전|기존\s*(?:자료|문서|파일|대화)|이전|과거|찾아|검색(?!부터|까지|과|을|의|용|률|기능)|원문|인용|출처|근거|기록|\bS\d+|memory|recall|search", re.I)
_RECALL = re.compile(_ADDRESS.pattern + r"|확정|결정|정정|담당|내가|우리", re.I)


# Only direct correction statements from the admitted user side. Do not
# promote a question about a correction, a pasted example or an AI draft.
_AMEND = re.compile(
    r"(?:으로|로)\s*(?:정정(?:한\s*상태|했|해|합|할게|하겠|합니다)|"
    r"(?:수정|변경)(?:해|했|합|할게)|바로잡|바꿔)"
    r"|^(?:정정|수정)\s*[:：]")


def correction_quotes(db, rows, field):
    eligible = {t["id"]: t for t in rows if t["access"] in ("raw", "shared")}
    marked = {r[0] for r in db.execute(
        "SELECT DISTINCT turn FROM items WHERE kind='correction' AND turn IN (SELECT value FROM json_each(?))",
        (json.dumps(list(eligible)),))}
    for tid, t in eligible.items():
        text, _ = intent(t["question"])
        for sentence in re.split(r"(?<=[.!?。])\s+|\n+", text):
            sentence = sentence.strip()
            if not sentence or (field and field not in sentence):
                continue
            if sentence.endswith("?") or sentence.startswith((">", "#", "□", "○")):
                continue
            if tid in marked or _AMEND.search(sentence):
                yield dict(turn=tid, user_correction=sentence)


def branch_uploads(params, rows, limit):
    """Use the explicit selection or the unambiguous set of branch uploads."""
    from fastapi import HTTPException
    ids = tuple(dict.fromkeys(params.files or [
        sid for t in rows if t["access"] in ("raw", "shared")
        for sid in json.loads(t["attachments"])]))
    # A named subset without a usable count needs an explicit file selection.
    # Never expand "the final document only" to every prior attachment.
    ambiguous = (not params.files and len(ids) > 1 and limit.count is None and
                 not re.search(r"(?:첨부한|첨부했던|올린|올렸던)\s*(?:모든\s*)?(?:파일|자료|문서)(?:들)?만",
                               intent(params.text)[0]))
    if not ids or ambiguous or (limit.count is not None and len(ids) != limit.count):
        raise HTTPException(409, "ambiguous_attachments")
    return ids


def recall_requested(text):
    return bool(_RECALL.search(intent(text)[0]))


# A time in the conversation is different from the time of a message.
_METADATA = re.compile(r"타임스탬프|메타데이터|(?:보낸|전송|작성|대화|발언|질문|답변|메시지|채팅)\s*(?:번호|ID)|"
                       r"\b(?:timestamp|metadata|message id)\b", re.I)
_TIME = re.compile(r"언제|몇\s*시|시각|시간|일시|날짜|며칠|\b(?:when|what time|date|time)\b", re.I)
_MESSAGE = re.compile(r"대화|메[시세]지|채팅|발언|질문|전송|보낸|보냈|작성|썼|말했|얘기했|물었|물어봤|"
                      r"\b(?:message|chat|question|said|say|ask(?:ed)?|sent|send|wrote|write)\b", re.I)
# Turn creation records the user message, not the assistant's completion.
_RESPONSE = re.compile(r"답변|응답|회신|\b(?:repl(?:y|ied)|answer(?:ed)?|response)\b", re.I)


def _message_time(query):
    return bool(_TIME.search(query) and _MESSAGE.search(query) and not _RESPONSE.search(query))


def address_requested(text, *, timestamps_visible=False):
    query = intent(text)[0]
    return bool(_ADDRESS.search(query) or _METADATA.search(query)
                or (_TIME.search(query) and _RESPONSE.search(query))
                or (not timestamps_visible and _message_time(query)))


def plain_history(store, params, frames, *, branch_only=False):
    """Keep only the requested metadata of a short, fully visible conversation."""
    show_time = branch_only and _message_time(intent(params.text)[0])
    scope = getattr(store, "references", None)
    if (not scope or scope.history or scope.documents or scope.linked or store.files or params.target
            or params.correction or params.onedit
            or (address_requested(params.text, timestamps_visible=show_time) if branch_only else recall_requested(params.text))
            or len(frames) > 17 or frames[-1].records or len(frames) != len(store.rows) + 1):
        return
    prior = frames[:-1]
    if all(row["access"] == "raw" and not json.loads(row["refs"]) and f.records == [{"turn": f.source}]
           and not f.shortened and not f.media and f.answer for f, row in zip(prior, store.rows)):
        if show_time:
            from .sources import timestamp
            # Same branch and destination only. No new read or citation grant.
            for frame, row in zip(prior, store.rows, strict=True):
                if frame.source == row["id"] and row["status"] == "completed":
                    frame.records[0]["at"] = timestamp(row["created"])
        else:
            for frame in prior:
                frame.records.clear()


def self_contained(store, params, items):
    scope = getattr(store, "references", None)
    if (not scope or scope.documents or scope.history or scope.linked or store.files
            or params.target or getattr(params, "onedit", None) or params.correction
            or recall_requested(params.text)):
        return False
    # Compaction or a branch boundary means original reads may still be needed.
    rows = store.rows
    if len(rows) > 16:
        return False
    answers = []
    for item in items:
        if item.get("role") == "assistant":
            content = item.get("content")
            answers.append("".join(p.get("text", "") for p in content)
                           if isinstance(content, list) else content)
    questions = [p.get("text") for i in items if i.get("role") == "user"
                 and isinstance(i.get("content"), list) for p in i["content"]]
    return all(r["access"] == "raw" and r["question"] in questions and r["answer"] in answers
               for r in rows)


def _records(row, key):
    data = row.get(key)
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return None
    if isinstance(data, list) and all(isinstance(item, dict) for item in data):
        return data
    return None


def _original_file(rows, q, named_only):
    """A named source on this branch, optionally followed by one correction."""
    from .core.context import _cited_numbers
    from .recall import terms

    labels = re.findall(r"(?<!\w)원(?:본|문)\s+([^\W_]+)", q)
    if len(labels) != 1 or re.search(r"제외|금지|말고|말아|마세요|지\s*(?:마|말|않)|없이|배제|다른|아니|\bS\d+", q):
        return None
    words = terms(labels[0])
    if not words or len(words[0]) < 3:
        return None
    label = words[0]
    prior = rows[-1]
    # Do not jump over a hidden turn, a new source or a scope change. A
    # request not to *edit* the original is distinct from refusing its use.
    change = prior.get("question") or ""
    correction = None
    if re.search(r"정정|수정|변경|바꿔", change):
        records = _records(prior, "receipts")
        if (records is None or any(r.get("currentOnly") or r.get("documentMode") or r.get("documentOrigins")
                                   for r in records)
                or len(rows) < 2 or not prior.get("parent") or prior["parent"] != rows[-2].get("id")
                or prior.get("attachments") not in ("[]", []) or _WORK.search(change) or _EXCLUDE.search(change)
                or re.search(r"다른\s*(?:업무|사업|파일|문서|대화|자료)|대신|제외|배제|금지|"
                             r"(?:사용|조회|열람|참조|참고|읽|보|검색|활용)(?:하)?지\s*(?:말|마|않)", change)):
            return None
        correction = prior["id"]
        prior = rows[-2]
    if prior.get("access") not in ("raw", "shared") or prior.get("attachments") not in ("[]", []):
        return None
    refs, receipts = _records(prior, "refs"), _records(prior, "receipts")
    if refs is None or receipts is None or not isinstance(prior.get("question"), str):
        return None
    numbers = _cited_numbers(prior.get("answer") or "", len(refs))
    if receipts:
        sent = receipts[-1].get("contextReferences")
        if isinstance(sent, list):
            numbers.update(n for n in sent if type(n) is int)
    matches = set()
    for n, ref in enumerate(refs, 1):
        if n not in numbers:
            continue
        sid, title = ref.get("source"), ref.get("title")
        if (isinstance(sid, str) and sid.startswith("D") and isinstance(title, str) and title
                and (not named_only or title in q)
                and label in re.findall(r"[^\W_]+", title.rsplit(".", 1)[0].casefold())
                and re.search(r"(?<!\w)" + re.escape(title), prior.get("question") or "")):
            matches.add(sid)
    if len(matches) == 1:
        # Not a grant. ThreadView rechecks approval, destination and workspace.
        return OriginalFile(next(iter(matches)), label, correction)


def references(params, workspace, rows):
    from .recall import previous_sources
    if input_limit(params):
        return References(False, False, False, True)
    q, pasted = intent(params.text.strip())
    from .recall_privacy import no_past
    if no_past(q):
        return References(bool(_WORK.search(q)), False, False, no_past=True)
    if _EXCLUDE.search(q):
        return References(False, False, False, True)
    past = bool(_PAST.search(q))
    # A specific existing assignment may be resumed in a new conversation.
    resume = not pasted and not params.parent and not params.files and bool(_REVISE.search(q))
    library = bool(params.files and _LIBRARY.search(q))
    if params.files and not past and not library:
        return References(False, False, False)
    history = past or resume or (not params.parent and not params.files and bool(_LOOKUP.search(q)))
    documents = library or history or bool(_WORK.search(q)) or bool(workspace and not params.parent)
    linked: set[str] = set()
    original = None
    if rows and not history and not params.files:
        last = rows[-1]
        if last["access"] in ("raw", "shared"):
            linked = previous_sources(last, q)
            if (not linked and not pasted and not getattr(params, "target", None)
                    and not getattr(params, "onedit", None) and params.parent and params.parent == last.get("id")):
                original = _original_file(rows, q, named_only=documents)
                if original and not documents:
                    linked.add(original.source)
    return References(documents, history, past and bool(_ORIGINAL.search(q)),
                      linked=frozenset(linked), original_file=original)



def defer_attachments(frames):
    """Keep the transcript and a readable file handle, without replaying every block."""
    from .recall import _FOLLOW, reuse_draft, terms
    q = intent(frames[-1].question)[0]
    if _FOLLOW.search(q.strip()) or _RECALL.search(q) or reuse_draft(q):
        return False
    words = tuple(w for w in terms(q) if not w.isdecimal())
    # A handle often costs more than a short excerpt plus a return trip.
    # Keep complete small attachments near the latest exchange within one
    # shared allowance. All sources were already admitted by assemble().
    remaining = 2048
    deferred = False
    for distance, frame in enumerate(reversed(frames[:-1]), 1):
        if not frame.addressable or frame.media or frame.correction or frame.selected:
            continue
        for i, rec in enumerate(frame.records):
            if not rec.get("blocks") or not rec.get("passages"):
                continue
            # Preserve original text when the question overlaps the supplied
            # document. No attachment is ever dropped from the live read view.
            if any(word in rec["name"].casefold() or
                   any(word in part.get("body", "").casefold() for part in rec["passages"])
                   for word in words):
                continue
            if distance <= 2 and remaining and len(rec["passages"]) == rec["blocks"]:
                size = len(json.dumps(rec["passages"], ensure_ascii=False).encode())
                if size <= remaining:
                    remaining -= size
                    continue
            handle = {key: rec[key] for key in ("source", "name", "version", "ref")}
            frame.records[i] = dict(handle, deferred_blocks=rec["blocks"], access="search/read")
            deferred = True
    return deferred
