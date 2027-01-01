"""Galpi's personal context. Explicit choices and supported repeat requests.

Only successful turns publish a change. The ordinary memory editor remains usable
with no model, and explicit decision timelines keep their own existing contract.
"""
from contextlib import nullcontext
from copy import deepcopy
import json
import re
import time
from typing import NamedTuple

from galpi.backend.compaction import policy
from galpi.backend.embeddings import EmbeddingError
from galpi.backend.materials import record_order
from galpi.backend.runtime import limits, schema
from galpi.backend.store import dump, now, uid

from . import memory_import, recurrence


KINDS = ("preference", "method", "fact", "experience")
WORK_FACTS = ("role", "background", "progress")
ACCOUNT_KINDS = (*WORK_FACTS, "work_method")
# Local Nemotron query/passage cosine. This is only for unsolicited context.
# On-demand search still ranks all available records.
PROFILE_FLOOR = 0.20
MEMORY = schema(
    "personal_memory",
    "Remember durable preferences, writing style, ongoing work and decisions explicitly stated "
    "by this user. Quote only the current user's own words, including any conditions or reason. "
    "Use method for a writing convention for this work. Use preference_all_work only "
    "for a personal default that applies across unrelated tasks. "
    "Skip one-off instructions, drafts and inferences. Update an existing memory when corrected. "
    "Forget only on the user's explicit request. Changes take effect on successful completion.",
    {"action": {"type": "string", "enum": ["save", "update", "forget"]},
     "quote": {"type": "string", "description": "Exact user excerpt. For forget quote their deletion request."},
     "kind": {"type": "string", "enum": ["method", "preference_all_work", "fact", "experience"],
              "description": "method: current work only, preference_all_work: all work, fact: role or decision, experience: lesson."},
     "record": {"type": ["string", "null"], "description": "For save use null. Otherwise copy a memory ID or S ref."}},
)


# Same answer model and same tool. An authenticated account can also attest a
# decision using the user's literal words, or consolidate a repeated preference.
ACCOUNT_MEMORY = deepcopy(MEMORY)
ACCOUNT_MEMORY["description"] = (
    "현재 대화와 구분되는 장기 기억 전용. 현재 발언에서 직접 요청한 지속적인 내용만 저장한다. "
    "read는 저장 항목, status는 이 대화의 처리 이력 조회. 과거 대화의 발언은 저장 증거가 아니다. "
    "save는 새 내용, repeat는 반복된 선호. 일부 삭제는 keep으로 남길 원문을 지정한다. "
    "update는 단어·구절 치환. forget은 명시한 항목 전체 삭제. 여러 항목은 참조별로 한 번씩 처리한다. "
    "변경은 답변과 함께 확정되므로 재조회하지 않는다. 내부 식별자·도구 상태는 사용자에게 노출하지 않는다.")
_fields = ACCOUNT_MEMORY["parameters"]["properties"]
_fields["action"]["enum"].extend(["repeat", "read", "status", "keep"])
_fields["quote"]["description"] = (
    "현재 사용자 발언에서 발췌. update는 지시문을 뺀 새 값만, keep·forget은 사용자의 삭제 요청문, "
    "저장은 조건을 포함한 내용, 조회는 빈 문자열.")
_fields["original"] = {"type": ["string", "null"], "description": (
    "기존 기억에서 그대로 복사. keep은 보존할 구절, update는 바뀔 최소 단위만(전체 문장 제외). 그 외 null.")}
ACCOUNT_MEMORY["parameters"]["required"].append("original")
_fields["kind"]["enum"].extend(["adopt", "exclude", *ACCOUNT_KINDS])
_fields["kind"]["description"] = (
    "role: user's stated job/responsibilities. background or progress: ongoing work, include its name. "
    "work_method: recurring convention for a named task. method: this thread. preference_all_work: personal default. "
    "fact: confirmed fact. adopt/exclude: user's explicit decision with reason.")
_fields["record"]["description"] = (
    "변경 대상 기억의 S 참조. repeat는 같은 선호의 이전 사용자 발언 참조. save·status·목록 조회는 null.")
CHOICES = ("adopt", "exclude")


EXCLUSION_USE = (
    "최신 문안에서는 이 항목을 빼고 제외 사실·사유도 덧붙이지 않는다. "
    "제외 명시·경위 설명·과거 원문 복원 등 현재 사용자 요청이 우선이다."
)


def decision_context(decision):
    """Keep the original decision readable, including for historical questions."""
    if decision and decision.get("action") == "exclude":
        return dict(decision, usage=EXCLUSION_USE)
    return decision


# Only entire, topic-free courtesy expressions are retrieval noise. Don't
# strip a prefix from a request, treat acknowledgements as greetings or use
# length as a proxy for relevance. This never alters the actual model input.
_COURTESY = re.compile(
    r"(?:안녕(?:하세요|하십니까)?|반갑습니다|고마워(?:요)?|고맙습니다|감사합니다"
    r"|hi|hello|thanks|thank you)[\s!?.~…！。]*", re.I
)


def no_topic(ev, query):
    return not getattr(ev, 'current_files', ()) and bool(_COURTESY.fullmatch(query.strip()))


# Only an explicit document topic qualifies a saved global default here.
# A general voice, locale or form of address must still reach every task.
_DOCUMENT_TOPIC = re.compile(
    r"^(?:[가-힣A-Za-z0-9]+\s+){0,2}?[가-힣]{0,12}?(보고서|회의록|계획서|제안서|공문|안내문|일지|[가-힣]+자료)"
    r"(?:에는|에서는|에만|은|는)\s")


def _unrelated_style(memory, context):
    if memory["kind"] != "preference" or memory["scope"].casefold() != "global" or memory.get("matchingWork"):
        return False
    topic = _DOCUMENT_TOPIC.match(memory["body"].strip())
    return bool(topic and topic[1] not in context)


def profile(evidence, db, row, provider, frames, *, memories=None, query_vector=None):
    """Include complete memories only. Search can still reach every eligible original."""
    started = time.monotonic()
    if memories is None:
        memories = evidence.memory_rows(db)
        evidence.recall_timings = {"memoryReadSeconds": round(time.monotonic() - started, 4)}
        started = time.monotonic()
    if not memories or (getattr(evidence.store, "common", False) and no_topic(evidence, row["question"])):
        return []
    # The user's chosen work label is not necessarily in the question. Without
    # it the model cannot tell whether a scoped writing method applies here.
    result = [{"current_workspace": evidence.workspace}] if evidence.workspace else []
    caps = policy(provider)[0]
    # A ceiling for optional input, never a reduction in the provider's output cap.
    room = min(6144, (caps.window - caps.output) // 12)
    eligible = [m for m in memories if m["scope"].casefold() in ("global", evidence.workspace)]
    # Only a standalone profession can generalize. A role that names a
    # department, project or responsibility stays subject to work matching.
    def occupation(m):
        return (m["kind"] == "role" and m["scope"].casefold() == "global"
                and re.fullmatch(r"(?:(?:저는|나는|난|내 직업은|직무[:：])\s*)?(?:공무원|공공기관 직원|행정직 공무원|교사|연구원|개발자)(?:입니다|이에요|이야|이다)?[.!]?", m["body"].strip()))

    def default(m):
        if occupation(m) and not no_topic(evidence, row["question"]):
            return True
        # An inferred convention for one kind of work needs a relevant request.
        # An unlabelled chat alone cannot make it a personal default.
        return m["kind"] in ("preference","method") and not m.get("matchingWork")

    styles = [m for m in eligible if default(m)]
    styles.sort(key=lambda m: (m["scope"].casefold()=="global", bool(m.get("daily"))))
    # Attach only a choice marker to the actual exchange, not the entire
    # decision and its reason to every follow-up. related(turn) can read it.
    by_turn = {f.source: f for f in frames if f.addressable}
    for m in eligible:
        if (m.get("decision") or m["kind"] in ("fact", *WORK_FACTS)) and (frame := by_turn.get(m["source"])):
            side = m.get("side", "question")
            if side == "manual":
                # User-entered correction is never an offset into the old turn.
                continue
            quote = m.get("quote", m["body"])
            text = getattr(frame, side) or ""
            start = text.find(quote)
            if start >= 0:
                # A user-stated fact is not an approval of the assistant's draft.
                choice = dict(side=side, related=frame.source)
                if m.get("decision"):
                    choice["user_choice"] = m["action"]
                    if m["action"] == "exclude":
                        choice["usage"] = EXCLUSION_USE
                    if m.get("reason"):
                        choice["reason"] = m["reason"]
                    if m.get("decision", {}).get("supersedes"):
                        choice["supersedes"] = m["decision"]["supersedes"]
                else:
                    choice["current_work_record"] = "user_statement"
                if text.find(quote, start + 1) < 0:
                    choice["span"] = [start, start + len(quote)]
                if len(quote) <= 180:
                    choice["quote"] = quote
                frame.records.append(choice)
    # A matching task can bring in its own writing convention. Mere recency
    # does not make a decision about a different task pertinent.
    # An unlabelled work fact may be looked up when needed, but it is not a
    # personal default for a different, explicitly named assignment.
    query = "" if no_topic(evidence, row["question"]) else row["question"].strip()[:700]
    facts = [dict(m, title=m["scope"] + " · " + m["kind"]) for m in eligible
             if query and not default(m)
             and (m["kind"] != "work_method" or recurrence.same_subject(m["body"], query))
             and (m.get("matchingWork") or not evidence.workspace or m["scope"].casefold() == evidence.workspace)]
    matches = []
    if facts and query:
        # Imported statements often repeat polite request language. Use the
        # existing topic tokens for their lexical scores, keeping the original
        # question and vectors for semantic retrieval and all other records.
        imported = [m for m in facts if (m["source"] or "").startswith(memory_import.ORIGIN)]
        if imported:
            from .recall import terms
            topic = tuple(w for w in terms(query) if w.removesuffix("주세요").removesuffix("줘"))
            for m in imported:
                m["match_terms"] = topic
        index = getattr(evidence.store, "history_index", None)
        # Initialising the local encoder can take tens of seconds. For optional
        # first-request context, match by text while the index warms. Keep
        # semantic fallback for facts and decisions, but don't wait for model
        # startup solely to check an optional daily writing convention.
        # Explicit searches always have access to the full authorized index.
        cold = getattr(evidence.store, "common", False) and index and index.cold_encoder
        immediate = bool(getattr(evidence,"current_files",()) and query_vector is None)
        if cold or immediate:
            matches = record_order(db, evidence.owner, evidence.epoch, query, facts,
                                   dense=False, semantic_floor=PROFILE_FLOOR)
        if not immediate and not matches and not (cold and all(m.get("matchingWork") for m in facts)):
            with index.foreground(None) if index else nullcontext():
                try:
                    matches = record_order(db, evidence.owner, evidence.epoch, query, facts,
                                           semantic_floor=PROFILE_FLOOR, query_vector=query_vector,
                                           cached_only=bool(index and index.recover))
                except EmbeddingError:
                    matches = record_order(db, evidence.owner, evidence.epoch, query, facts,
                                           dense=False, semantic_floor=PROFILE_FLOOR)
    # In a full profile, keep both the user's style and the most relevant work record.
    candidates = styles[:1] + matches[:1] + styles[1:] + matches[1:]
    from .reference_scope import recall_requested
    show_records = recall_requested(query)
    # Filtering only affects unsolicited disclosure. Search and explicit
    # management retain the full permission-checked memory collection.
    # A date correction, source request or assignee in a document is not
    # necessarily a request to list the user's stored preferences.
    writing_title = getattr(evidence, "writing_title", "")
    document = bool(writing_title or getattr(evidence, "current_files", ()))
    explicit = bool(re.search(r"기억|선호|내가\s*(?:요청|부탁|정한)|저장한\s*(?:규칙|방식)|\b(?:memory|preferences?)\b", query, re.I))
    plain_chat = not (show_records or getattr(evidence.store, "composing", False)
                      or getattr(evidence.store, "explicit_target", False)
                      or getattr(evidence.store, "files", ()) or evidence.workspace)
    if getattr(evidence.store, "common", False) and not explicit and (document or plain_chat):
        context = writing_title or " ".join([row["question"], *(f.question for f in frames if f.addressable)])
        candidates = [m for m in candidates if not _unrelated_style(m, context)]
    supplied = 0
    for m in candidates:
        data = dict(memory=m["body"], record=m["id"], kind=m["kind"], scope=m["scope"] or "current_branch",
                    updated=m["updated"], source=m["source"])
        if (m["source"] or "").startswith(memory_import.ORIGIN) and m.get("matchingWork"):
            data.update(basis="imported_context", applies_to="matching_work_only")
        elif m["kind"] in WORK_FACTS:
            data.update(basis="user_statement", applies_to="professional_context" if occupation(m) else "matching_work_only")
        elif m.get("daily") and not m.get("decision"):
            data["basis"] = "daily_user_pattern"
            data["applies_to"] = "personal_default" if m["kind"]=="preference" else "matching_work_only"
            data["usage"] = "여러 사용자 요청에서 추린 참고 사항. 이번 지시와 직접 확정한 결정 우선"
        elif m["kind"] in ("method","work_method","preference"):
            data["applies_to"] = ("matching_work_only" if m.get("matchingWork") else
                                  "personal_default" if m["scope"].casefold()=="global" else "this_work_only")
            if m.get("recurring"):
                data["basis"] = "repeated_user_requests"
                data["usage"] = "같은 종류의 작업에서 이번 요청에 다른 지정이 없을 때 적용할 작성 선호"
        if m.get("decision"):
            data["decision"] = decision_context(m["decision"])
        origin = None
        if (getattr(evidence.store, "common", False) and m["kind"] in ("preference", "method", "work_method")
                and not (m.get("source") or "").startswith(memory_import.ORIGIN)):
            # The citation already resolves the live record. Keep the original
            # request in its own turn instead of repeating it beside a follow-up.
            data.pop("record")
            data.pop("source")
            data.pop("updated")
            if not show_records and not m.get("matchingWork"):
                frame = by_turn.get(m.get("source"))
                if frame and m["body"] in frame.question and not m.get("daily"):
                    origin = frame
            data["scope"] = "개인 기본 설정" if data["scope"] == "global" else data["scope"]
            if data["applies_to"] == "personal_default":
                data.pop("applies_to")
        size = limits(dump(data)) + 32
        if size <= room:
            data["ref"] = evidence.cite(m["id"], "record", m["scope"])
            supplied += 1
            if origin:
                origin.records.append(data)
            else:
                result.append(data)
            room -= size
    scope = getattr(evidence.store, "references", None)
    if (not scope or scope.history or scope.documents) and supplied < len(memories):
        result.append({"confirmed_records_available": "search memory for other relevant records"})
    if hasattr(evidence, "recall_timings"):
        evidence.recall_timings["profileSeconds"] = round(time.monotonic() - started, 4)
    return result


class MemoryEvent(NamedTuple):
    sequence: int
    actions: list[str]
    immediate: bool
    turn: str


def committed_actions(row):
    return [action for receipt in json.loads(row["receipts"])
            for action in receipt.get("memoryActions", ()) if action in ("save", "update", "forget")]


def change_status(store):
    event = getattr(store, "memory_event", None)
    if not event:
        return {"last_memory_change": None}
    result = dict(last_memory_change=event.actions, status="completed", previous_turn=event.immediate)
    if getattr(store, "retry_change", False):
        names = {"save": "저장", "update": "수정", "forget": "삭제"}
        result["처리 결과"] = [names[op] + " 완료" for op in event.actions]
        result["meaning"] = "같은 요청의 기존 처리 이력입니다. 다시 실행하지 않습니다."
    elif "forget" in event.actions:
        result["meaning"] = "삭제 완료. 삭제한 내용은 다시 제공받아야 저장 가능."
    return result


def remaining_changes(tool):
    """Allow additional writes, but no polling before the answer transaction commits."""
    result = deepcopy(tool)
    action = result["parameters"]["properties"]["action"]
    action["enum"] = [op for op in action["enum"] if op not in ("read", "status")]
    result["description"] = "다른 항목의 변경이 더 필요한 경우에만 사용. 반영된 작업을 반복하지 않습니다."
    return result


def _delivery(access, rows):
    # No success text is visible until commit and publication both succeed.
    changes = access.changes
    # Addresses survive across turns. A superseded version is not a second,
    # unchanged preference. Reuse the authorized snapshot checked by stage().
    active = {row["id"] for row in rows}
    refs = {r["source"]: f"S{i}" for i, r in enumerate(access.evidence.refs, 1)
            if r["location"] == "record" and r["source"] in active}
    return {"반영": [{"작업": {"save": "저장", "update": "수정", "forget": "삭제"}[op],
                    **({"ref": refs[key]} if key in refs else {}),
                    **({"내용": body} if op != "forget" else {})}
                   for key, op, _, _, body, _ in changes],
            "변경하지 않은 참조": [ref for key, ref in refs.items() if not any(c[0] == key for c in changes)],
            "안내": "목록의 변경만 답변과 함께 반영됩니다. 요청 중 미처리 항목이 있으면 그 항목만 처리하세요."}


def _lookup(access, db, action, key):
    ev = access.evidence
    if access.changes:
        return _delivery(access, ev.memory_rows(db))
    if action == "status":
        if not ev.history:
            return {"error": "history_disabled"}
        return change_status(ev.store)
    rows = ev.memory_rows(db)
    if not rows:
        return {"visible_memories": [], "안내": "저장된 기억 없음. 현재 대화 내용은 이 목록과 별개입니다."}
    # Only disclose already referenced entries in the current permission scope.
    visible = {r["source"]: f"S{n}" for n, r in enumerate(ev.refs, 1) if r["location"] == "record"}
    entries = [dict(memory=m["body"], kind=m["kind"], ref=visible[m["id"]])
               for m in rows if m["id"] in visible]
    if key is not None:
        for entry in entries:
            if entry["ref"] == key:
                return entry
        return {"error": "visible_reference_required"}
    return {"visible_memories": entries[:10], "more": len(rows) > min(10, len(entries)),
            "안내": "목록 밖의 기억은 필요한 경우 기억 자료에서 검색합니다."}


def _edit_preference(old, action, original, quote, question):
    # Only compose literal spans from this visible record and this user message.
    if not isinstance(original, str) or not original.strip() or old.count(original) != 1:
        return None
    if action == "keep":
        return original.strip() if original.strip() != old.strip() else None
    if original.strip() == old.strip() and len(old.split()) > 1:
        # Replacing a compound record loses context unless the user supplied
        # an explicit new wording. Otherwise require a smaller span or keep.
        if not any(left + quote + right in question for left, right in (
                ("“", "”"), ("‘", "’"), ('"', '"'), ("'", "'"), ("「", "」"))):
            return None
    elif original != old and (quote.strip() == question.strip() or re.search(r"[.!?。！？]\s*$", quote)):
        return None
    left, _, right = old.partition(original)
    if (left.strip() and quote.startswith(left)) or (right.strip() and quote.endswith(right)):
        return None
    revised = (left + quote + right).strip()
    return revised if revised and len(revised) <= 4000 else None


def _narrow_edit(before, pending, original, quote, question):
    """A correction can narrow a staged substitution, never widen its scope."""
    if not isinstance(original, str) or not original.strip():
        return None
    if original not in before and pending.count(original) == 1 and quote in original:
        return _edit_preference(pending, "update", original, quote, question)
    if before.count(original) != 1:
        return None
    left, _, right = before.partition(original)
    if not (pending.startswith(left) and pending.endswith(right)):
        return None
    inserted = pending[len(left):len(pending) - len(right)]
    if quote in inserted:
        return _edit_preference(before, "update", original, quote, question)
    return None


def stage(access, args):
    """Bind a memory write to a user quote and an exact visible prior record, if any."""
    ev = access.evidence
    access.memory_attempted = True
    if (not ev.personal or not getattr(ev.store,"auto_memory",True) or access.params.web or not isinstance(args, dict)
            or set(args) - {"original"} != {"action", "quote", "kind", "record"}):
        raise PermissionError
    action, quote, kind, key = (args[k] for k in ("action", "quote", "kind", "record"))
    if kind == "preference_all_work":
        kind = "preference"
    elif kind == "preference" and ev.workspace:
        # Old tool arguments are ambiguous in a named work area. Do not
        # silently publish them as a default for all other work.
        kind = "method"
    account = getattr(ev.store, "common", False)
    replay = getattr(ev.store, "retry_change", False)
    if account and (replay or action in ("read", "status")):
        with ev.store.db() as db:
            access.guard(db)
            if replay:
                return change_status(ev.store)
            return _lookup(access, db, action, key)
    # Older local clients used raw record keys without a span parameter.
    legacy_update = "original" not in args and isinstance(key, str) and key.startswith("M")
    keep = account and action == "keep"
    if keep:
        action = "update"
    if account and action == "update" and access.changes:
        # A later edit to the very same record supersedes a pending
        # removal. If the edit is invalid, the record must still survive.
        try:
            target = ev._address(key)
        except (PermissionError, ValueError):
            return {"error": "read_memory_before_changing"}
        access.changes[:] = [c for c in access.changes if c[:2] != (target, "forget")]
    kinds = (*KINDS, *ACCOUNT_KINDS) if account else KINDS
    if account and getattr(ev.store, "retry_change", False):
        with ev.store.db() as db:
            access.guard(db)
            return change_status(ev.store)
    if account and kind == "preference" and action in ("repeat", "save") and isinstance(quote, str) and recurrence.qualified(quote):
        kind = "work_method"
    recurring = account and action == "repeat"
    if recurring:
        action = "save"
    decision = account and kind in CHOICES
    if (action not in ("save", "update", "forget") or (kind not in kinds and not decision)
            or not isinstance(quote, str) or not quote.strip() or len(quote) > 4000
            or quote not in access.row["question"]):
        if account and (keep or action == "forget"):
            return {"error": "literal_current_user_quote_required", "안내": "quote에는 이번 사용자의 삭제 요청을 그대로 넣으세요."}
        if account and action == "update":
            return {"error": "literal_current_user_quote_required",
                    "안내": "기존 내용을 남기는 작업은 keep입니다. 값을 바꿀 때는 original에 기존 값만, quote에는 이번 발언에서 새 값만 정확히 복사하세요."}
        if account and action == "save":
            return {"error": "literal_current_user_quote_required",
                    "안내": "저장되지 않았습니다. 현재 사용자 문장의 표현과 어미를 바꾸지 말고 그대로 발췌하세요."}
        return {"error": "literal_current_user_quote_required"}
    if account and action != "forget":
        question = access.row["question"]
        eligible = recurrence.memory_text(question)
        if eligible and isinstance(quote, str) and quote.startswith(eligible) and question != eligible:
            quote = eligible
        if quote not in eligible:
            return {"error": "temporary_instruction"}
    if (account and action != "forget" and (decision or kind in (*WORK_FACTS, "fact"))
            and not recurrence.asserted(access.row["question"], quote, decision=decision)):
        return {"error": "explicit_user_statement_required"}
    if recurring and kind not in ("method","work_method","preference"):
        return {"error": "not_a_preference"}
    if (account and action == "save" and kind in ("method","work_method","preference")
            and key is None and not recurrence.stated(access.row["question"])):
        # Treat a bare formatting request the same whether the model picked
        # 'save', 'repeat', or answered without a memory call.
        recurring = True
    proof = key if recurring else None
    if recurring:
        key = None
    if (action == "save") != (key is None):
        return {"error": "invalid_memory_target"}
    # A writing convention without a named work area belongs to this branch.
    # Never widen the scope of a correction by changing its kind.
    scope = ("global" if kind == "preference" else ev.workspace if kind == "method" or decision
             else ev.workspace or "global")
    if kind != "preference" and ev.workspace == "global":
        # "global" has always meant every workspace in the memory store.
        return {"error": "workspace_name_reserved_for_personal_defaults"}
    prior = None
    with ev.store.db() as db:
        access.guard(db)
        rows = ev.memory_rows(db)
        if recurring:
            basis = {tid:loc for _,tid,loc in recurrence.prior(
                db,ev,access.row,scope=scope,quote=quote,proof=proof)}
            if not basis:
                return {"error": "earlier_user_statement_required"}
            access.basis = getattr(access, "basis", {})
            access.basis[scope,kind,quote] = basis
        if key is not None:
            try:
                key = ev._address(key)
            except (PermissionError, ValueError):
                return {"error": "read_memory_before_changing"}
            prior = next((m for m in rows if m["id"] == key and (m["kind"] in kinds or
                          (account and m["kind"]=="decision" and (decision or action=="forget")))), None)
            if not prior or not any(r["source"] == key for r in ev.refs):
                return {"error": "read_memory_before_changing"}
            if action!="forget" and (decision != (prior["kind"]=="decision")
                    or decision and prior["scope"]!=ev.workspace):
                return {"error": "memory_scope_mismatch"}
            scope = prior["scope"]
            for index, change in enumerate(access.changes):
                if change[0] != key:
                    continue
                if not account:
                    return {"error": "memory_already_staged"}
                if (not keep and action == change[1] == "update" and prior == change[5]
                        and prior["kind"] in ("preference", "method", "work_method")):
                    corrected = _narrow_edit(prior["body"], change[4], args.get("original"),
                                             quote, access.row["question"])
                    if corrected and corrected != prior["body"]:
                        access.changes[index] = (*change[:4], corrected, prior)
                return _delivery(access, rows)
            if account and action == "update" and (keep or not legacy_update) and (
                    keep or prior["kind"] in ("preference", "method", "work_method")):
                if prior["kind"] not in ("preference", "method", "work_method"):
                    return {"error": "memory_scope_mismatch"}
                revised = _edit_preference(prior["body"], "keep" if keep else action,
                                           args.get("original"), quote, access.row["question"])
                if revised is None:
                    return {"error": "exact_original_required",
                            "안내": "일부 삭제는 keep의 original에 남길 구절만 지정하세요. 수정은 original과 quote에 각각 교체할 낱말과 새 값만 넣으세요. 전체 교체는 사용자가 따옴표로 지정한 문구만 가능합니다."}
                quote, kind = revised, prior["kind"]
            if action == "update" and prior.get("matchingWork") and kind == "preference":
                return {"error": "memory_scope_mismatch"}
            if action == "update" and kind == "method" and scope == "global":
                scope = ev.workspace
        if decision and action == "save" and any(
                m["kind"]=="decision" and m["scope"]==scope and m["action"]==kind and m["quote"]==quote
                for m in rows):
            return {"status": "already_remembered"}
        if action == "save" and (
                any(m["body"] == quote and m["scope"] == scope and m["kind"] == kind for m in rows)
                or any(change[2:5] == (scope, kind, quote) for change in access.changes)):
            return {"status": "already_remembered"}
        if (action == "update" and prior is not None and prior["body"] == quote and prior["kind"] == kind
                and scope == prior["scope"]):
            return {"status": "already_remembered"}
    access.changes.append((key, action, scope, kind, quote, prior))
    if account:
        return _delivery(access, rows)
    return {"status": "on_completion", "action": action, "scope": scope}


def manual_revision(db, owner):
    row = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.manual."+owner,)).fetchone()
    return row[0] if row else None


def revision(db, owner):
    row = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.memory."+owner,)).fetchone()
    return row[0] if row else None


def changed(db, owner):
    # Invalidate in-flight projections, not all previous answers and attachments.
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("galpi.memory."+owner, uid()))


def retire(db, owner, memory):
    """Remove just this version and its search entries. Keep original chat text intact."""
    key, source = memory["id"], memory["source"]
    from .shared import Member
    primary = memory["body"]
    withheld = retire_copies(db,owner,key,memory["body"])
    if isinstance(owner,Member):
        from galpi.backend.history import extract_range
        # A daily summary is not a literal substring. Retire its exact evidence
        # spans without erasing the unrelated work on either side of them.
        daily = db.execute("""SELECT d.location,t.question FROM galpi_daily_memory d
                         JOIN turns t ON t.id=? AND t.owner=? WHERE d.memory=?""",
                         (source,owner,key)).fetchone()
        if daily and daily["location"]:
            primary = extract_range(daily,daily["location"])["body"]
        basis = db.execute("SELECT turn,location FROM galpi_memory_basis WHERE memory=?",(key,)).fetchall()
        withheld = withheld or bool(basis)
        if daily and memory["kind"]=="experience":
            # Removing an inferred lesson does not withdraw its real decisions.
            # Retire their eligibility for consolidation, not their originals.
            db.executemany("DELETE FROM galpi_daily_input WHERE owner=? AND turn=?",
                           [(owner,t) for t in (source,*(tid for tid,_ in basis))])
            basis,source = (),None
        for tid,loc in basis:
            excerpt = memory["body"]
            if loc:
                row = db.execute("SELECT question FROM turns WHERE owner=? AND id=?",(owner,tid)).fetchone()
                if row:
                    excerpt = row["question"] if loc=="question" else extract_range(row,loc)["body"]
            omit(db,owner,tid,excerpt)
    db.execute("DELETE FROM record_vectors WHERE owner=? AND record=?", (owner,key))
    db.execute("DELETE FROM memories WHERE owner=? AND id=?", (owner,key))
    # Independent manual records have immutable IDs. Only runs that actually
    # used this version must stop. Withheld history still needs full invalidation.
    if (source == "사용자 직접 입력" or (source or "").startswith(memory_import.ORIGIN)) and not withheld:
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("galpi.manual."+owner, uid()))
    else:
        changed(db, owner)
    omit(db,owner,source,primary)


def _standalone_memory_value(quote, question, answer):
    """A short uncited answer can be the value alone, without its instruction.

    Require the entire visible reply to be a separate phrase in the linked
    record. An independent mention in the user request is not evidence of reuse.
    """
    value = answer.strip(" \r\n\t*_~`'‘’“”\"「」.,!?。！？，")
    if not value or not quote or value in question or value not in quote:
        return False
    # Korean case particles attach to the value without a word boundary.
    # Match the whole value, never a shared fragment inside a different word.
    for start in re.finditer(r"(?<!\w)(?=\w)", quote):
        if quote.startswith(value, start.start()) and re.match(
                r"(?:으로|로|이라고|라고|은|는|이|가|을|를)?(?!\w)", quote[start.start()+len(value):]):
            return True
    return False


def retire_copies(db, owner, memory, quote):
    """A retired value can otherwise return via an answer that quoted it.

    Use only this account's exact source links. An unused profile entry does
    not invalidate unrelated exchanges. Keep originals visible in the UI.
    """
    withheld = False
    repeated = getattr(owner,"destinations",None) and db.execute("SELECT 1 FROM galpi_memory_basis WHERE memory=? LIMIT 1",(memory,)).fetchone()
    markers = set(recurrence.literal_markers(quote)) if repeated else set()
    rows = db.execute("""SELECT id,refs,question,answer FROM turns WHERE owner=? AND status='completed'
                         AND instr(refs,?)>0""", (owner,memory)).fetchall()
    for row in rows:
        refs = [i for i,r in enumerate(json.loads(row["refs"]),1) if r["source"]==memory]
        cited = any(f"[S{i}]" in row["answer"] for i in refs)
        # A reply may quote only the substantive clause of a labelled preference.
        # Never carry the rest of a paraphrase across a withdrawal.
        partial = memory in row["answer"] or any(
            len(piece.strip()) >= 6 and piece.strip() in row["answer"]
            for piece in re.split(r"[:：\n]", quote or "") if piece != quote)
        # A list of choices may change the ending of a quoted sentence.
        # Retire only linked replies reproducing a substantial literal prefix.
        prefix = (quote or "").rsplit(maxsplit=1)
        if len(prefix) == 2 and len(prefix[0]) >= 10 and prefix[0] not in row["question"]:
            partial |= prefix[0] in row["answer"]
        if refs and (cited or partial or quote and quote in row["answer"]
                     or _standalone_memory_value(quote, row["question"], row["answer"])):
            withheld = True
            omit(db,owner,row["id"],quote,reply=True,cited=cited or partial)
        elif refs and markers:
            # The answer can reproduce a requested prefix without quoting the
            # instruction. A marker independently given by the user stays.
            for marker in markers:
                if marker not in row["question"] and marker in row["answer"]:
                    withheld = True
                    omit(db,owner,row["id"],marker,reply=True)
    return withheld


def omit(db, owner, source, quote, *, reply=False, cited=False):
    if not source or not source.startswith("T"):
        return
    origin = db.execute("SELECT question,answer,receipts FROM turns WHERE owner=? AND id=?",
                        (owner,source)).fetchone()
    if not origin:
        return
    # Withholding normally invalidates every daily inference that depends on
    # this turn. A different, verbatim user statement has independent evidence.
    # Exempt only disjoint, unique literal spans from the cascade, transactionally.
    # Keep the turn itself unavailable to search, citations and replay.
    independent = []
    if (quote and not reply and getattr(owner,"destinations",None)
            and origin["question"].count(quote) == 1):
        start = origin["question"].index(quote)
        for r in db.execute("""SELECT d.*,m.body FROM galpi_daily_memory d JOIN memories m ON m.id=d.memory
                WHERE m.owner=? AND m.source=? AND m.kind IN ('role','background','progress')
                AND d.location IS NOT NULL""", (owner,source)):
            text = r["body"]
            if origin["question"].count(text) == 1:
                pos = origin["question"].index(text)
                if pos+len(text) <= start or pos >= start+len(quote):
                    independent.append((r["memory"],r["location"],r["model"]))
    if independent:
        db.executemany("DELETE FROM galpi_daily_memory WHERE memory=?",[(m,) for m,_,_ in independent])
    hidden = db.execute("INSERT OR IGNORE INTO withheld VALUES (?,?)",(owner,source))
    if independent:
        db.executemany("INSERT INTO galpi_daily_memory VALUES (?,?,?)",independent)
    db.execute("DELETE FROM record_vectors WHERE owner=? AND record GLOB ?", (owner,source+"@*"))
    # Exact offsets only. In a mixed request keep unrelated work on the same
    # branch. Never relax a pre-existing withdrawal or copy text to a new store.
    prior = db.execute("SELECT body FROM items WHERE turn=? AND kind='memory_omissions'", (source,)).fetchone()
    if not hidden.rowcount and not prior:
        return
    ranges = json.loads(prior[0]) if prior else {}
    if not quote or (not reply and quote not in origin["question"]):
        return
    corrected = any("update" in r.get("memoryActions", ()) for r in json.loads(origin["receipts"]))
    for side in ("question", "answer"):
        text = origin[side]
        if side == "answer" and (cited or quote not in text):
            # An acknowledgement can paraphrase the retired value. There is
            # no reliable span to subtract in that reply. Do not replay it.
            ranges[side] = [[0, len(text)]]
            continue
        start = 0
        while (pos := text.find(quote, start)) >= 0:
            start = pos + len(quote)
            left, right = pos, start
            if side == "question" and corrected:
                # A correction can mention both the old and the new value.
                # Keep independently supplied lines outside that correction.
                left = text.rfind("\n", 0, pos) + 1
                end = text.find("\n", start)
                right = end if end >= 0 else len(text)
            ranges.setdefault(side, []).append([left, right])
    db.execute("INSERT OR REPLACE INTO items VALUES(?,-1,'memory_omissions',?)", (source,dump(ranges)))


def remainder(db, row):
    """Non-addressable, visible text only. Never merge fragments into a new claim."""
    meta = db.execute("SELECT body FROM items WHERE turn=? AND kind='memory_omissions'",
                      (row["id"],)).fetchone()
    if not meta:
        return None
    result: dict = dict(row, access="remainder",refs="[]")
    for side, bounds in json.loads(meta[0]).items():
        chars = list(row[side])
        for begin,end in bounds:
            chars[begin:end] = [" "] * (end-begin)
        result[side] = "".join(chars).strip()
    if not result["question"]:
        if not json.loads(row["attachments"]):
            return None
        result["answer"] = None
    elif not result["answer"]:
        result["answer"] = None
    return result


def commit(run, db):
    """One transaction with the completed turn. No memory writes on error or cancellation."""
    recurrence.collect(run, db)
    changes = run.access.changes
    if not changes:
        return
    owner = run.owner
    # Validate all old versions before the first write. A concurrent edit wins.
    live = {m["id"]: m for m in run.evidence.memory_rows(db)}
    for key, _, _, _, _, prior in changes:
        if key and live.get(key) != prior:
            raise PermissionError("memory_changed")
    for key, action, scope, kind, quote, prior in changes:
        if prior and prior["kind"]=="decision" and action=="forget":
            from .decisions import remove
            remove(db,run.store,owner,key,erase=True)
            db.execute("INSERT OR IGNORE INTO withheld VALUES (?,?)",(owner,run.turn))
            continue
        if kind in CHOICES and action!="forget":
            from .decisions import record_choice
            record_choice(db, owner, run.turn, scope, kind, quote, prior)
            changed(db,owner)
            continue
        if key:
            original = db.execute("SELECT * FROM memories WHERE owner=? AND id=?",(owner,key)).fetchone()
            retire(db, owner, original)
        if action == "forget":
            # The deletion request itself can repeat the fact being forgotten.
            db.execute("INSERT OR IGNORE INTO withheld VALUES (?,?)", (owner, run.turn))
        else:
            mid = uid("M")
            inserted = db.execute("""INSERT INTO memories(id,owner,body,scope,kind,source,confirmed,active,updated)
                SELECT ?,?,?,?,?,?,1,1,? WHERE NOT EXISTS (
                    SELECT 1 FROM memories WHERE owner=? AND body=? AND scope=? AND scope<>''
                    AND kind=? AND confirmed AND active)""",
                       (mid, owner, quote, scope, kind, run.turn, now(), owner, quote, scope, kind))
            if inserted.rowcount:
                from .shared import inherit
                basis = getattr(run.access, "basis", {}).get((scope,kind,quote), ())
                inherit(db,owner,mid,(run.turn,*basis))
                if basis:
                    db.executemany("INSERT INTO galpi_memory_basis VALUES (?,?,?)",
                                   [(mid,t,loc) for t,loc in basis.items()])
                    run.receipts[-1]["memoryReason"] = "repeated_preference"
                # A newly inserted record cannot revoke a previous projection.
    run.receipts[-1]["memoryActions"] = [c[1] for c in changes]
