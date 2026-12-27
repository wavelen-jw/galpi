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
_EXCLUDE = re.compile(
    r"(?:기존|이전|다른|과거|지난).{0,18}(?:참고하지|참조하지|무시|배제|제외|쓰지\s*말|사용하지|활용하지)|"
    r"(?:새로운|새)\s*맥락|(?:이번|이)\s*(?:질문|첨부|대화|자료)만|처음부터\s*새로")
# Concrete work lookups can match an established decision without a filename.
_LOOKUP = re.compile(r"후속\s*업무|진행\s*상황|담당(?:자|\s*부서)|정정|확정|채택|결정사항|우리\s*(?:부서|기관|과|팀)|"
                     r"(?:일정|예산|기한|정원|개관일|기간)(?:은|이|을|\s*확인|\s*$)")
_REVISE = re.compile(r"(?:계획|방안|운영안|추진안|보고서|초안|문안|원고).{0,24}(?:보완|보강|수정|다시\s*써|재작성|복원)")


@dataclass(frozen=True)
class References:
    documents: bool
    history: bool
    drafts: bool
    fresh: bool = False
    linked: frozenset[str] = frozenset()


_RECALL = re.compile(r"기억|선호|예전|기존\s*(?:자료|문서|파일|대화)|이전|과거|찾아|검색(?!부터|까지|과|을|의|용|률|기능)|원문|인용|출처|근거|기록|확정|결정|정정|담당|내가|우리|\bS\d+|memory|recall|search", re.I)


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


def self_contained(store, params, items):
    scope = getattr(store, "references", None)
    if (not scope or scope.documents or scope.history or scope.linked or store.files
            or params.target or getattr(params, "onedit", None) or params.correction
            or _RECALL.search(intent(params.text)[0])):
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


def references(params, workspace, rows):
    from .recall import previous_sources
    if input_limit(params):
        return References(False, False, False, True)
    q, pasted = intent(params.text.strip())
    if _EXCLUDE.search(q):
        return References(False, False, False, True)
    past = bool(_PAST.search(q))
    # A specific existing assignment may be resumed in a new conversation.
    resume = not pasted and not params.parent and not params.files and bool(_REVISE.search(q))
    if params.files and not past and not re.search(r"기존|보관|업무공간|저장된|비교|대조", q):
        return References(False, False, False)
    history = past or resume or (not params.parent and not params.files and bool(_LOOKUP.search(q)))
    documents = history or bool(_WORK.search(q)) or bool(workspace and not params.parent)
    linked: set[str] = set()
    if rows and not history and not params.files:
        last = rows[-1]
        if last["access"] in ("raw", "shared"):
            linked = previous_sources(last, q)
    return References(documents, history, past and bool(_ORIGINAL.search(q)), linked=frozenset(linked))


def defer_attachments(frames):
    """Keep the transcript and a readable file handle, without replaying every block."""
    from .recall import _FOLLOW, reuse_draft, terms
    q = intent(frames[-1].question)[0]
    if _FOLLOW.search(q.strip()) or _RECALL.search(q) or reuse_draft(q):
        return False
    words = tuple(w for w in terms(q) if not w.isdecimal())
    deferred = False
    for frame in frames[:-1]:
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
            handle = {key: rec[key] for key in ("source", "name", "version", "ref")}
            frame.records[i] = dict(handle, deferred_blocks=rec["blocks"], access="search/read")
            deferred = True
    return deferred
