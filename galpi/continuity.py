"""An extractive, reversible view of just the history displaced by the context limit."""
import re
from dataclasses import replace

from galpi.core.context import excerpt, fit as fit_originals, flatten, history_notice
from galpi.backend.runtime import limits
from galpi.backend.store import dump


def _work(frames):
    """Rank actual branch links only. A draft, a save or recency alone is not approval."""
    previous = frames[:-1]
    if previous and previous[-1].selected:
        yield previous[-1].selected
    # An active decision and its explicitly selected baseline precede
    # unrelated later statements. The baseline remains an assistant draft.
    for frame in reversed(previous):
        if frame.addressable and any("user_choice" in r for r in frame.records):
            yield frame.source
            if frame.selected:
                yield frame.selected
    for frame in reversed(previous):
        if frame.addressable and (frame.correction or any("current_work_record" in r for r in frame.records)):
            yield frame.source
            if frame.selected:
                yield frame.selected


def _choice_excerpts(source, choices, question, answer):
    """If the full turn cannot fit, recover the exact marked words before a generic excerpt."""
    selected = []
    for choice in choices:
        item = dict(choice)
        side = choice.get("side")
        if "span" in choice and side in ("question","answer"):
            start, end = choice["span"]
            text = (question if side == "question" else answer) or ""
            if 0 <= start < end <= len(text):
                item["quote"] = text[start:end]
                item["read"] = f"{source}@{side}:{start}-{min(start+900,end)}"
        selected.append(item)
    return selected


def _excerpt(source, field, original, offset, terms):
    # Exact contiguous quotes, not generated claims. Prefer a matching sentence,
    # otherwise the last visible point (the leading passage is already in view).
    start = max(0, len(original) - 180)
    match = False
    for word in terms:
        hit = original.rfind(word, offset)
        if hit != -1:
            start = max(offset, min(hit - 60, len(original) - 180))
            boundary = original.rfind("\n", start, hit)
            if boundary >= start:
                start = boundary + 1
            match = True
            break
    start = max(offset, start)
    end = min(len(original), start + 180)
    return dict(quote=original[start:end], read=f"{source}@{field}:{start}-{end}"), match


def _digest(kept, originals, room, target):
    if room < 200:
        return 0
    terms = sorted(set(re.findall(r"[^\W_]{2,}", kept[-1].question)),
                   key=lambda word: (-len(word), word))[:16]
    remaining = {f.source: f for f in kept}
    candidates = []
    for n, (source, question, answer, correction, choices) in enumerate(originals):
        frame = remaining.get(source)
        if frame and not frame.shortened:
            continue
        item = {"turn": source}
        if correction:
            item["user_marked_correction"] = True
        relevant = False
        prefer_pair = source == target or correction
        for name, role, text in (("question", "user", question), ("answer", "assistant_draft", answer)):
            if not text or (frame and name not in frame.shortened):
                continue
            offset = frame.shortened[name]["omitted"][0] if frame else 0
            item[role], matched = _excerpt(source, name, text, offset, terms)
            relevant |= matched
            if role == "assistant_draft":
                prefer_pair |= matched
        if "user" in item or "assistant_draft" in item:
            if choices and not frame:
                item["user_choices"] = _choice_excerpts(source,choices,question,answer)
            adopted = any("user_choice" in r for r in choices)
            rank = (source == target, adopted, bool(choices), correction, relevant, "user" in item, n)
            candidates.append((rank, item, frame, prefer_pair))
    # Keep chronological order when returning the chosen excerpts. Shortened
    # exchanges carry their own annotations so a later full refill removes them.
    earlier = []
    drafts = []
    count = 0
    for rank, item, frame, prefer_pair in sorted(candidates, reverse=True):
        if frame:
            for choice in frame.records:
                if not ("user_choice" in choice or "current_work_record" in choice):
                    continue
                if "quote" in choice or choice.get("side") not in frame.shortened:
                    continue
                source, question, answer, _, _ = originals[rank[-1]]
                expanded, = _choice_excerpts(source, [choice], question, answer)
                cost = limits(dump(expanded)) - limits(dump(choice))
                if cost <= room:
                    choice.update(expanded)
                    room -= cost
                    count += 1
            for name, role in (("question", "user"), ("answer", "assistant_draft")):
                if role not in item:
                    continue
                cost = limits(dump(item[role])) + 32
                if cost <= room:
                    frame.shortened[name]["summary_excerpt"] = item[role]
                    room -= cost
                    count += 1
        else:
            overhead = 4 if earlier else 140
            cost = limits(dump(item)) + overhead
            # For an omitted exchange a draft can crowd out several original
            # user requests. Keep direct draft matches and marked work together
            # when possible, then spend spare bytes on other replies in rank order.
            if ("user" in item and "assistant_draft" in item and "user_choices" not in item
                    and (not prefer_pair or cost > room)):
                draft = item.pop("assistant_draft")
                user_cost = limits(dump(item)) + overhead
                if cost <= room:
                    drafts.append((item, draft, cost - user_cost))
                cost = user_cost
            if cost > room and "user_choices" in item:
                item.pop("assistant_draft",None)
                item.pop("user",None)
                cost = limits(dump(item)) + overhead
                if cost > room:
                    for choice in item["user_choices"]:
                        if "read" in choice:
                            choice.pop("quote", None)
                    cost = limits(dump(item)) + overhead
            if cost <= room:
                earlier.append((rank[-1], item))
                room -= cost
                count += 1
        if room < 100:
            break
    for item, draft, extra in drafts:
        if extra <= room:
            item["assistant_draft"] = draft
            room -= extra
    if earlier:
        kept[-1].records.append(dict(earlier_turn_summary=[v for _, v in sorted(earlier)],
                                     excerpts_only=True))
    return count


def fit(frames, budget, target, *, as_frames=False, estimated_size=None):
    """Reserve output and tools upstream. Spend only remaining input on a history digest."""
    def size(f):
        return limits(list(f.items(include_media=estimated_size is None))) - 1

    def preview_saving():
        previous = replace(frames[-2], shortened={})
        for side in ("answer", "question"):
            if len(getattr(previous, side) or "") >= 600:
                excerpt(previous, side)
        return max(0, sizes[-2] - size(previous))

    sizes = [size(f) for f in frames]
    total = sum(sizes) + 1
    if estimated_size is not None:
        budget -= max(0, estimated_size - total)
    latest = frames[-1]
    trimmed = 0
    protected = total
    previewed = False
    # A large list of other files or optional memories must not displace a
    # selected passage, a working copy, the current question or recent dialogue.
    if total > budget:
        protected = 1 + sum(b for i, b in enumerate(sizes)
                            if i >= len(frames) - 2 or frames[i].source == target)
        for field in ("available_documents", "confirmed_records_available", "related_work", "memory"):
            if (field == "memory" and len(frames) >= 2 and frames[-2].source != target
                    and sizes[-2] >= budget):
                # The preceding exchange must be excerpted even with an empty
                # request. Charge the actual excerpt and missing-history notice
                # before deciding which whole preferences still fit.
                protected -= preview_saving()
                previewed = True
                if len(frames) > 2:
                    notice = history_notice(len(frames) - 2)
                    protected += size(replace(latest, records=[*latest.records, notice])) - sizes[-1]
            for i in range(len(latest.records)-1, -1, -1):
                if protected <= budget:
                    break
                rec = latest.records[i]
                if field in rec:
                    latest.records.pop(i)
                    saved = sizes[-1] - size(latest)
                    protected -= saved
                    total -= saved
                    sizes[-1] -= saved
                    trimmed += 1
    originals = [(f.source, f.question, f.answer, f.correction,
                  [r for r in f.records if "user_choice" in r or "current_work_record" in r]) for f in frames[:-1]
                 if f.addressable] if total > budget else []
    preserve = set()
    if originals:
        # An oversized last reply will be shortened by fit_originals anyway.
        # Account for its real preview before discarding earlier confirmed work.
        if not previewed and protected > budget and len(frames) >= 3 and frames[-2].source != target:
            protected -= preview_saving()
        # The working copy, current request, selected answer and immediate
        # predecessor are already counted. Spend only real remaining space.
        costs = {f.source:cost for f,cost in zip(frames[:-2],sizes) if f.addressable}
        for source in _work(frames):
            if source in costs and source != target and source not in preserve and protected+costs[source]+256 <= budget:
                preserve.add(source)
                protected += costs[source]
    reserve = min(4800, max(0, budget - protected) // 8) if originals else 0
    if preserve:
        reserve = min(reserve, budget - protected - 256)
    kept, audit = fit_originals(frames, budget - reserve, target, as_frames=True,
                                estimated_size=0 if estimated_size is not None else None,
                                continuity=True, preserve=preserve)
    if preserve:
        audit["work_turns_preserved"] = [f.source for f in kept if f.source in preserve and not f.shortened]
    if originals:
        room = budget - sum(size(f) for f in kept) - 1
        count = _digest(kept, originals, min(4800, room), target)
        if count:
            audit.update(summary="extractive", summary_excerpts=count)
    if trimmed:
        audit["optional_records_omitted"] = trimmed
    return (kept if as_frames else flatten(kept)), audit
