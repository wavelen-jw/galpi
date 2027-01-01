"""Recognise repeated, literal writing conventions from permitted user text.

No assistant output, embeddings, generated summary or extra model request. Only
the comparison key is normalised. The stored quote and both origins are literal.
"""
import re
from unicodedata import normalize

from galpi.backend.history import extract_range


def temporary(text):
    text = "".join(text.casefold().split())
    return bool(re.search(
        r"(?:이번|오늘|지금|이문서|이보고서|이대화|이작업|이경우)"
        r"(?:에|에서|한번|문서|요청|건|답변|보고서|작업|대화|경우)?"
        r"(?:(?:에서|에)?만|에한(?:해|해서|하여))|"
        r"이번엔|이번에는|이번한번|(?:이번|해당|이)[가-힣]{1,8}에(?:서)?만|한번만|일회성|임시로|"
        r"(?:이것|이거|여기|이번것|이번거)(?:에서|서|에)?만|(?:이것|여기|이번건)에한(?:해|정|함)|"
        r"(?:저장|기억|학습)(?:하지(?:는)?(?:마|말)|금지|하지않)|"
        r"justthistime|thistimeonly|only(?:for)?this(?:time|document|request)|"
        r"forthis(?:document|request)only|donotremember", text))


def durable(text):
    """An independent, trailing *output* instruction can have its own duration.

    Return a prefix of the original, so all stored Unicode offsets still refer
    to the user's message. Do not split a privacy request or an ambiguous clause.
    """
    from .recall_privacy import chat_local
    if chat_local(text):
        return ""
    if not temporary(text):
        return text
    parts = re.split(r"(?<=[.!?。])\s+|\n+", text.rstrip())
    if len(parts) < 2:
        return ""
    tail = re.sub(r"^(?:단|다만)[,，]?\s*", "", parts[-1])
    if (not temporary(tail) or re.search(
            r"기억|저장|학습|삭제|잊어|철회|참고|remember|forget|store", tail, re.I) or
            not re.match(r"(?:이번(?:에|한\s*번)?만\s*(?:답변|응답|문체|형식|분량|말투|출력)|"
                         r"이번\s*(?:답변|응답|문체|형식|분량|말투|출력)(?:에|에서)?만)", tail)):
        return ""
    earlier = text.rstrip()[:-len(parts[-1])].rstrip()
    return earlier if not temporary(earlier) else ""


# A short answer constraint is not permission to persist the task as a fact.
# Keep a literal prefix for independently stated memory requests. Do not infer
# new boundaries within a sentence, e.g. a condition on the saved choice.
_CHANGE = re.compile(r"기억해|기억하|저장해|저장하|(?:기억|저장).*(?:바꿔|정정|수정|변경)|"
                     r"앞으로|평소|항상|매번|선호해|선호합니다|\b(?:remember|always|save)\b", re.I)
_REMOVE = re.compile(r"삭제(?!됐|되|된)|제거(?!됐|되|된)|잊어|지워(?!지|졌|진)|철회|없애|\b(?:forget|delete|remove)\b", re.I)
_OUTPUT = re.compile(r"[?？]|(?:만|(?:답|말|작성|정리|설명|표시|출력|확인)해|"
                     r"알려|보여|써|적어|요약해|추천해)\s*(?:줘요?|주세요|주십시오)?[.!。！]*$")


def memory_text(text):
    """Current user text eligible for automatic writes, never for reads."""
    body = durable(text).rstrip()
    if not body:
        return ""
    explicit = _CHANGE.search(body)
    if explicit:
        boundary = re.search(r"(?<=[.!?。])\s+|\n+", body[explicit.end():])
        if boundary and re.search(r"기억해|저장해|remember|save", explicit[0], re.I):
            pos = explicit.end() + boundary.start()
            tail = body[pos:].strip()
            if (not _CHANGE.search(tail)
                    and all(_OUTPUT.search(part) for part in re.split(r"(?<=[.!?。])\s+|\n+", tail))):
                return body[:pos]
        return body
    # A literal writing convention still needs independent proof in prior().
    if any(literal == body for _, literal in instructions(body)):
        return body
    if _OUTPUT.search(body) or re.match(r"^(?:오늘|이번|지금|방금)(?:\s|은|의|에)", body):
        return ""
    return body


def offer_change(text):
    return bool(_REMOVE.search(text) or memory_text(text))


def asserted(text, quote, *, decision=False):
    """Do not accept an apparent fact cut out of a question or example."""
    if not quote or text.count(quote) != 1:
        return False
    before, _, after = text.partition(quote)
    context = (re.split(r"(?<=[.!?。])\s+|\n", before)[-1] + quote +
               ("" if quote.endswith((".", "!", "。")) else re.split(r"(?<=[.!?。])\s+|\n", after)[0]))
    if decision and re.search(r"검토\s*중|미확정|미결정|(?:결정|확정)하지\s*않", context):
        return False
    return not re.search(r"[?？]|(?m:^\s*(?:[>|#\x60]|(?:예시|예문|원문|인용문)\s*[:：]))|"
                         r"예를\s*들|가정하|할(?:까|지)", context)


def stated(text):
    """A writing imperative by itself isn't a declaration of a lasting choice."""
    return bool(re.search(r"기억|저장해|앞으로|평소|매번|항상|기본(?:값|으로)|선호|좋아해|"
                          r"모든\s*업무|계속해서|\b늘\s|\b(?:remember|prefer|always|i like)\b",
                          text, re.I))


def qualified(quote):
    """Keep an explicit condition with its instruction, even on exact repeats.

    A named context ('…에서는', '…할 때') is not a global default. Other
    paraphrases and scope judgments stay with the existing model.
    """
    return bool(re.search(r"\S{2,}(?:에서는|에선|에서만|의 경우|할 때|할때|용으로)|"
                          r"(?:할|쓸|적을|만들|작성하는)\s*때(?:는|마다|\s)|"
                          r"\b(?:when (?:writing|drafting)|for .*? only)\b", quote, re.I)
                and not re.search(r"(?:다른|모든|여러|어떤)\s*(?:업무|대화|문서)", quote))


def same_subject(text, query):
    """Matching the formatting operation alone cannot activate a scoped rule."""
    title = re.search(r"""(?:제목|파일명|문서명)(?:이|은|는|가)?\s*['"‘“「〈]([^'"’”」〉\n]+)['"’”」〉].{0,24}?(?:에만|에서만|에 한해)""", text)
    if title:
        return normalize("NFC", title[1]).casefold() in normalize("NFC", query).casefold()
    clause = re.search(r"([\w-]{2,})(?:에서는|에선|에서만)\s", text)
    if not clause or not qualified(text) or not _format(text):
        return True
    return clause[1].casefold() in query.casefold()


# A recurring subject, task verb or length alone is not a durable convention.
# These markers limit unattended learning to the *form* of an answer. Other
# preferences and decisions still use the main model's normal memory tool.
_FORM = re.compile(
    r"문체|어조|말투|높임말|존댓말|경어체|반말|개조식|명사형|종결|두괄식|문장끝|"
    r"표기|단위|소수점|자릿수|날짜형식|구분자|첫줄|마지막줄|머리말|제목(?:맨|앞|뒤|에는|은|에)|"
    r"글꼴|글씨체|글자크기|줄간격|들여쓰기|글머리|불릿|마침표|구두점|"
    r"정렬|가나다순|번호매기|굵게|결론부터|요점부터|핵심부터|먼저요약|"
    r"markdown|마크다운|bulletpoints|dateformat|decimalplaces")
_REQUEST = re.compile(
    r"(?:줘요?|주세요|주십시오|부탁(?:해요?|합니다)?|해|하자|해라|마|도록|작성|정리|표기|선호해요?|선호합니다|좋아)$")
_DECLARED = re.compile(r"^(?:나는|저는|난|전)\s+.+\s+선호(?:해요?|합니다|한다)[.!。！]?$")
_LOCAL = re.compile(r"^(?:이|해당|지금|현재|이번)(?:글|문서|보고서|초안|답변|경우|대화|건|표|자료|작업)|이번|오늘은")
# Compare only inflection, not values, qualifiers, punctuation or polarity.
_END = re.compile(r"(?:고쳐|바꿔|맞춰|통일해|적어|작성해|써|표기해|표시해)?(?:줘요?|주세요|주십시오)$")


def key(quote):
    text = normalize("NFC", quote).rstrip(".。!！ ")
    text = re.sub(r"\s+표기(?:는|를)\s+", " ", text)
    text = re.sub(r"(?<=[가-힣])(?:은|는|을|를)(?=\s)", "", text)
    return _END.sub("", "".join(text.split()))


def literal_markers(text):
    """Only delimited format tokens, never keywords or inferred equivalents."""
    for m in re.finditer(r"""\[[^\[\]\n]{1,32}\]|【[^【】\n]{1,32}】|[‘“"']([^’”"'\n]{2,40})[’”"']""",text):
        marker = (m[1] or m[0]).strip()
        if len(marker)>=3 and re.search(r"[^\w\s]",marker) and re.search(r"\w",marker):
            yield marker


def _format(literal):
    return _FORM.search("".join(normalize("NFC",literal).casefold().split()))


def instructions(text, *, include_counterparts=False):
    if (not text or len(text) > 4000 or temporary(text)
            or '~~~' in text or "```" in text
            or re.search(r"(?m)^\s*(?:[>|]|#{1,6} |(?:예시|예문|인용문|원문)\s*[:：])", text)):
        return
    for token in re.finditer(r'.+?(?:(?<=[.!?。！？])(?=\s)|$)', text, re.M):
        literal = token[0].strip()
        if not 6 <= len(literal) <= 180 or literal[0] in '>#"“「|':
            continue
        raw = "".join(normalize("NFC",literal).casefold().split()).rstrip(".。!！")
        if (_LOCAL.search(raw) or not _REQUEST.search(raw)
                or any(t in raw for t in ("예시:", "예문:", "예를들어", "잊어", "기억에서", "저장된기억",
                                          "알려", "추천", "조회", "검색", "계산", "확인해"))):
            continue
        k = key(literal)
        # The other occurrence may spell out a missing "표기는". Keep a
        # possible counterpart only for comparison, never as evidence alone.
        counterpart = include_counterparts and k.endswith("로") and _END.search(raw)
        if len(k) >= 4 and (_FORM.search(raw) or _DECLARED.fullmatch(literal) or counterpart):
            yield k, literal


def different_thread(db, ev, prior, branch):
    """A sibling fork is not independent evidence of a personal default."""
    if not branch:
        return True
    return not any(r[0] in branch for r in db.execute("""
        WITH RECURSIVE lineage(id,parent) AS (
          SELECT id,parent FROM turns WHERE owner=? AND id=?
          UNION SELECT t.id,t.parent FROM turns t JOIN lineage p ON t.id=p.parent WHERE t.owner=?
        ) SELECT id FROM lineage""", (ev.owner,prior,ev.owner)))


def _eligible(ev):
    return (ev.history and ev.personal and ev.store.auto_memory and ev.store.auto_tools
            and ev.workspace != "global")


def paused(db, owner, scope):
    """A user's stop or review choice takes priority over automatic collection."""
    return {key(r[0]) for r in db.execute(
        "SELECT body FROM memories WHERE owner=? AND scope=? AND (NOT active OR NOT confirmed)",
        (owner,scope))}


def _same_request(current, previous):
    # An explicitly cited instruction can carry a new scope qualifier.
    # Do not accept a substring elsewhere, an example or a negation.
    if current == previous:
        return True
    return (len(previous) >= 6 and current.endswith(previous)
            and re.fullmatch(r"(?:앞으로|항상|지난번처럼|(?:다른|모든|여러)(?:업무|대화)에서(?:도)?)+",
                             current[:-len(previous)]) is not None)


def prior(db, ev, row, *, scope, quote=None, proof=None, current=None):
    """Share the exact history grant with search. Never infer from inactive records."""
    if not _eligible(ev):
        return
    source = location = None
    if proof is not None:
        if (not isinstance(proof,str) or not re.fullmatch(r"S[1-9][0-9]{0,6}",proof)
                or int(proof[1:]) > len(ev.refs)):
            return
        ref = ev.refs[int(proof[1:])-1]
        source, location = ref["source"],ref["location"]
        if not source.startswith("T") or not (location=="question" or location.startswith("question:")):
            return
    if current is None:
        current = dict(instructions(row["question"], include_counterparts=True))
    if not current:
        return
    if quote is not None:
        requested = key(quote)
        if (len(quote.strip())<5 or requested in paused(db,ev.owner,scope)
                or not any(_same_request(k,requested) for k in current)):
            return
    independent = quote is None or scope=="global"
    branch = ev._branch(db)
    history = ev.history_records(db, source, user_before=row["id"])
    for turn in history:
        tid, text = turn["id"], turn["question"]
        if (not scope and tid not in branch) or (independent and tid in branch):
            continue
        if location and location!="question":
            if temporary(text):
                continue
            try:
                text = extract_range(turn,location)["body"]
            except ValueError:
                return
        for k, old in instructions(text, include_counterparts=True):
            value = current.get(k)
            if quote is not None:
                value = quote if (requested==k or proof and _same_request(requested,k)) else None
            if not value:
                continue
            # Two generic tasks such as "편지로 써 줘" do not count.
            if not (_format(old) or _format(value) or _DECLARED.fullmatch(value)):
                continue
            if independent and not different_thread(db,ev,tid,branch):
                break
            start = turn["question"].index(old)
            yield value, tid, f"question:{start}-{start+len(old)}"


def collect(run, db):
    """Local evidence only, staged in the same transaction as a completed turn."""
    ev, access = run.evidence, run.access
    if (not getattr(ev.store,"common",False) or not run.receipts or run.params.web
            or not _eligible(ev) or ev.store.explicit_target or getattr(ev.store, "retry_change", False)
            or run.receipts[-1].get("chatLocal")
            or access.public_only or getattr(access,"memory_attempted",False)):
        return
    scope,kind = (ev.workspace,"method") if ev.workspace else ("global","preference")
    # An unambiguous first-person declaration is already explicit. Never
    # make an imperative into a default on its first occurrence.
    current = dict(instructions(run.row["question"], include_counterparts=True))
    if not current:
        return
    matches = {q:{} for q in current.values() if _DECLARED.fullmatch(q)}
    for quote, tid, loc in prior(db,ev,run.row,scope=scope,current=current):
        matches.setdefault(quote,{})[tid] = loc
    if not matches:
        return
    seen = {key(m["body"]):m for m in ev.memory_rows(db) if m["kind"] in ("preference","method","work_method")}
    for k in paused(db,ev.owner,scope):
        seen.setdefault(k,None)
    for quote,basis in matches.items():
        if not ev.workspace:
            kind = "work_method" if qualified(quote) else "preference"
        k = key(quote)
        if k in seen:
            # Link a further occurrence to the same version, so deleting or
            # correcting that version also retires its later supporting text.
            existing = seen[k]
            if existing and existing["scope"] == scope:
                start = run.row["question"].index(quote)
                db.execute("""INSERT OR IGNORE INTO galpi_memory_basis
                             SELECT ?,?,? WHERE EXISTS (SELECT 1 FROM galpi_memory_basis WHERE memory=?)""",
                           (existing["id"],run.turn,f"question:{start}-{start+len(quote)}",existing["id"]))
                seen[k] = None
            continue
        access.changes.append((None,"save",scope,kind,quote,None))
        access.basis = getattr(access,"basis",{})
        access.basis[scope,kind,quote] = basis
