"""Per-message boundaries for optional account recall, never new access grants."""
from dataclasses import dataclass
import re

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


_BODY = re.compile(r"\n\s*(?=#{1,6} |[□○] |\[(?:원문|참고자료|본문)(?:\]|\s*·)|\x60{3})")
_EDIT = re.compile(r"줄여|줄이|다듬|요약|압축|재작성|수정|고쳐|정리|보완|바꿔")
_RECALL = re.compile(r"기억|선호|예전|기존\s*(?:자료|문서|파일|대화)|이전|과거|찾아|검색(?!부터|까지|과|을|의|용|률|기능)|원문|인용|출처|근거|기록|확정|결정|정정|담당|내가|우리|\bS\d+|memory|recall|search", re.I)


def intent(text):
    # An edit instruction followed by a pasted report. Headings and body
    # describe the source, including verbs that are not retrieval requests.
    parts = _BODY.split(text, maxsplit=1)
    if len(parts) == 2 and _EDIT.search(parts[0]):
        return parts[0].strip(), True
    return text, False


def recall_requested(text):
    return bool(_RECALL.search(intent(text)[0]))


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


def references(params, workspace, rows):
    from .recall import previous_sources
    q = params.text.strip()
    if _EXCLUDE.search(q):
        return References(False, False, False, True)
    q, pasted = intent(q)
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
