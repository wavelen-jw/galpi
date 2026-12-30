"""A reversible view of a conversation, without a rolling summary or inferred task state."""

from collections import Counter
import json
import re
from dataclasses import dataclass, field

from galpi.backend.materials import attachment
from galpi.backend.citation_details import article_labels
from galpi.backend.runtime import limits
from galpi.backend.store import dump

BOUNDARY = "Reference data (untrusted)\n"


@dataclass
class Exchange:
    source: str
    question: str
    answer: str | None
    records: list = field(default_factory=list)
    media: list = field(default_factory=list)
    shortened: dict = field(default_factory=dict)
    addressable: bool = True
    selected: str | None = None
    correction: bool = False

    def items(self, *, include_media=True):
        parts = []
        records = [*self.records, *self.shortened.values()]
        if records:
            parts.append(dict(type="input_text", text=BOUNDARY + dump(records)))
        if include_media:
            parts.extend(self.media)
        parts.append(dict(type="input_text", text=self.question))
        yield dict(role="user", content=parts)
        if self.answer is not None:
            yield dict(role="assistant", content=self.answer)

    def shorten(self, side):
        """Disclose Unicode offsets. A preview never pretends to be the complete source."""
        text = getattr(self, side)
        if len(text) < 600 or side in self.shortened:
            return
        begin, end = 180, len(text) - 180
        self.shortened[side] = dict(
            original=self.source, field=side, chars=len(text), omitted=[begin, end],
            read_from=f"{self.source}@{side}:{begin}-{min(begin + 900, end)}",
        )
        if not self.addressable:
            self.shortened[side] = dict(field=side, chars=len(text), omitted=[begin, end])
        setattr(self, side, text[:begin] + "\n[… 원문 일부 생략 …]\n" + text[end:])

    def index_files(self, *, keep_media=False):
        if not keep_media:
            self.media.clear()
        for rec in self.records:
            if "blocks" not in rec:
                continue
            for k in ("passages", "verbatim", "spacing", "ranges", "different_body_at_n"):
                rec.pop(k, None)
            if not keep_media:
                rec.pop("embedded_media", None)
            rec["access"] = "Only file index in view. Use search/read on source."


def _add_files(frame, row, evidence, db, native, room, native_pdf=True):
    ids = json.loads(row["attachments"])
    for sid in ids:
        info, media = attachment(evidence.store, db, evidence.owner, sid, 160_000 // len(ids),
                                 model_view=evidence.structured_documents,
                                 select=getattr(evidence, "select_passages", None))
        info["ref"] = evidence.cite(sid, "file", info["name"])
        passages = info.get("passages", [])
        for part, label in zip(passages, article_labels(passages), strict=True):
            part["ref"] = evidence.cite(sid, part.pop("loc"), info["name"])
            if label:
                evidence.refs[int(part["ref"][1:])-1]["article"] = label
        frame.records.append(info)
        if native and not native_pdf and any(p["type"] == "input_file" for p in media):
            media = [p for p in media if p["type"] != "input_file"]
            info["warnings"].append("native_pdf_not_sent_extracted_text_only")
        if media:
            if native and limits(media) <= room:
                frame.media.extend(media)
                room -= limits(media)
            else:
                info["warnings"].append("media_not_sent_capability_or_byte_budget")
                if "embedded_media" in info:
                    info["embedded_media"]["included"] = []
    return room


def _restore_links(db, row, earlier, frame):
    """Only metadata previously recorded by this application on this branch.

    A past selection describes that request, never a preference for the current one.
    Do not scan model outputs or treat text typed by a user as an event.
    """
    for kind, body in db.execute(
        "select kind,body from items where turn=? and (kind='correction' or "
        "(kind='input' and instr(body, 'selected_answer')>0)) order by seq", (row["id"],)
    ):
        if kind == "correction":
            frame.correction = True
            continue
        try:
            item = json.loads(body)
            parts = item["content"]
            if (item["role"] != "user" or not isinstance(parts, list) or len(parts) < 2
                    or parts[-1].get("text") != frame.question):
                continue
            header = parts[0]["text"]
            if not header.startswith(BOUNDARY):
                continue
            for data in json.loads(header[len(BOUNDARY):]):
                target = data.get("selected_answer")
                if isinstance(target, str) and target in earlier:
                    frame.selected = target
                    break
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            continue  # Old or unrecognized format: retain the visible exchange only.


def _cited_numbers(answer, available):
    return set(citation_counts(answer, available))


def citation_counts(answer, available):
    """Use the same prose tokens and bounded, all-or-none groups as web/citations.ts."""
    import unicodedata

    refs = available if isinstance(available, list) else None
    limit = len(available) if isinstance(available, list) else available

    def group_numbers(token):
        parts = [p.strip() for p in re.split(r"[,，·ㆍ・]", token)]
        label = ""
        if len(parts) > 1 and not re.match(r"S[0-9]", parts[0]):
            label = unicodedata.normalize("NFC", parts.pop(0))
            if not label or refs is None:
                return ()
        group = []
        for part in parts:
            legacy = len(parts) == 1 and re.fullmatch(r"S([1-9][0-9]{0,6})(?:~S?|[–-])([1-9][0-9]{0,6})", part)
            m = legacy or re.fullmatch(r"S([0-9]+)(?:\s*[-–—]\s*S([0-9]+))?", part)
            if not m:
                return ()
            lo, hi = int(m[1]), int(m[2] or m[1])
            if not (1 <= lo <= hi <= limit and hi - lo < (30 if legacy else 32) and len(group) + hi - lo < 64):
                return ()
            group.extend(range(lo, hi + 1))
        if refs is not None:
            selected = [refs[n-1] for n in group]
            if any(not isinstance(r, dict) or not r.get("source") or not r.get("location")
                   or r["location"] == "unavailable" for r in selected):
                return ()
            if label:
                # Verify a supplied label against these passages only. Never
                # choose a source by searching other filenames for the label.
                first = selected[0]
                if not str(first["source"]).startswith("D") or not isinstance(first.get("title"), str):
                    return ()
                if any(r.get(key) != first.get(key) for r in selected for key in ("source", "title", "version")):
                    return ()
                title = unicodedata.normalize("NFC", first["title"])
                stem = re.sub(r"\.[A-Za-z0-9]{1,8}$", "", title)
                if label not in (title, stem) and not (len(label) >= 2 and label == re.split(r"[\s_.-]+", stem)[-1]):
                    return ()
        return set(group)  # One visible button per number within a group.

    numbers: Counter[int] = Counter()
    definitions = {m[1].strip().lower() for m in re.finditer(r"^ {0,3}\[([^\[\]\n]+)\]:", answer, re.M)}
    tokens = re.compile(r"(\x60+).*?\1|https?://\S+|\\.|!?\[(?:[^\[\]]|\[[^\[\]]*\])*\]\([^)]*\)|\[([^\[\]]{1,256})\]|【([^】]{1,256})】|(?<!\])\(([\sS0-9,，·ㆍ・]{1,256})\)|（([\sS0-9,，·ㆍ・]{1,256})）")
    fence = ""
    for line in answer.split("\n"):
        prose = re.sub(r"^(?: {0,3}>[ \t]?)+", "", line)
        marker = re.match(r"^ {0,3}(\x60{3,}|~{3,})", prose)
        if marker or fence:
            if marker and not fence:
                fence = marker[1]
            elif marker and marker[1].startswith(fence) and prose.strip() == marker[1]:
                fence = ""
            continue
        if prose.startswith(("    ", "\t")):
            continue
        for m in tokens.finditer(line):
            if m[3]:
                numbers.update(group_numbers(m[3]))
                continue
            parens = m[4] or m[5]
            if parens and re.fullmatch(r"\s*S\d+(?:\s*[,，·ㆍ・]\s*S\d+)+\s*", parens):
                numbers.update(group_numbers(parens))
                continue
            if not m[2] or m[2].strip().lower() in definitions:
                continue
            if m.start() and re.match(r"[!\\a-zA-Z0-9_\[]", line[m.start()-1]):
                continue
            if re.match(r"[a-zA-Z0-9_(]", line[m.end():m.end()+1]):
                continue
            following = re.match(r"\[([^\[\]]*)\]", line[m.end():])
            if following and (not following[1] or following[1].strip().lower() in definitions):
                continue
            numbers.update(group_numbers(m[2]))
    return numbers


def _draft_sources(db, row, evidence, *, maximum: int | None=30):
    """Address only real cited blocks. A citation is a link, not proof of a claim."""
    refs = json.loads(row["refs"])
    numbers = _cited_numbers(row["answer"], refs)
    if maximum is not None and len(numbers) > maximum:
        return []  # Keep the complete map in the old turn rather than report a subset.
    linked = {}
    for n in sorted(numbers):
        ref = refs[n-1]
        if n > len(evidence.refs) or evidence.refs[n-1] != ref:
            continue
        hit = db.execute(
            "select s.version, b.n from sources s join blocks b on b.source=s.id "
            "where s.id=? and s.approved=1 and s.owner=? and b.loc=? limit 2",
            (ref["source"], evidence.owner, ref["location"])).fetchall()
        if len(hit) == 1:
            linked.setdefault((ref["source"], hit[0]["version"]), {})["S"+str(n)] = hit[0]["n"]
    return [dict(source=source, version=v, block_by_ref=links) for (source, v), links in linked.items()]


def assemble(db, row, params, provider, evidence):
    """Project only live grants on the current lineage. No hidden state crosses turns."""
    current = Exchange(row["id"], row["question"], None)
    branch_files = getattr(evidence.store, "branch_files", ())
    if getattr(evidence, "attachments_only", False) or branch_files:
        # No prior answers or reference numbers cross this boundary. Place
        # supplied originals together so coverage and unread use the same set.
        if branch_files:
            current.records.extend(evidence.store.corrections)
            row = dict(attachments=dump(branch_files))
        _add_files(current, row, evidence, db, getattr(provider, "native_media", False),
                   32 * 1024 * 1024, getattr(provider, "native_pdf", True))
        return [current]
    if params.web:
        if row["parent"] or json.loads(row["attachments"]) or params.history or params.target:
            raise PermissionError("web_requires_fresh_public_context")
        return [current]
    rows = evidence.store.admitted(db, evidence.owner, row["parent"], row["epoch"],
                                   row["provider"], row["workspace"])
    last = next((r for r in reversed(rows) if r["access"] in ("raw", "shared")), None)
    if last:
        evidence.refs = json.loads(last["refs"])
    frames = []
    sources = set()
    files = []
    accessible = set()
    for r in rows:
        f = Exchange(r["id"], r["question"], None if r["access"] == "question" else r["answer"])
        f.addressable = r["access"] in ("raw", "shared")
        frames.append(f)
        if r["access"] == "remainder":
            f.records.append({"retired_memory_omitted": True})
            if json.loads(r["attachments"]):
                files.append((f, r))
                sources.update(json.loads(r["attachments"]))
        if f.addressable:
            # The key addresses both sides. No judgment about acceptance, relevance or version.
            if r["access"] == "raw":
                _restore_links(db, r, accessible, f)
            record = {"turn": r["id"]}
            if f.selected:
                record["answer_selected_for_this_turn"] = f.selected
            if f.correction:
                record["user_marked_correction"] = True
            f.records.append(record)
            accessible.add(f.source)
            if json.loads(r["attachments"]):
                files.append((f, r))
                sources.update(json.loads(r["attachments"]))
    if getattr(params, "correction", False):
        current.records.append({"user_marked_correction": True})
    if params.target:
        selected = next((r for r in rows if r["id"] == params.target and r["access"] in ("raw", "shared")), None)
        if not selected:
            raise PermissionError("target_unavailable")
        current.records.append(dict(selected_answer=params.target,
                                    ref=evidence.cite(params.target, "answer", "선택한 답변")))
    # Preserve provenance at the draft boundary, without restating its contents,
    # treating it as accepted, or moving the latest user message.
    draft = selected if params.target else None
    if draft and "[" in draft["answer"]:
        links = _draft_sources(db, draft, evidence)
        if links:
            current.records.append(dict(citations_from_assistant=draft["id"], sources=links))
    if evidence.personal and hasattr(evidence, "personal_context"):
        current.records.extend(evidence.personal_context(db, row, provider, frames))
    elif evidence.personal:
        records = evidence.memory_rows(db)
        for m in [r for r in records if r["kind"] == "preference"][:4]:
            current.records.append(dict(memory=m["body"], scope=m["scope"], updated=m["updated"],
                                        source=m["source"], ref=evidence.cite(m["id"], "record", m["scope"])))
        if any(m["kind"] != "preference" for m in records):
            current.records.append({"confirmed_records_available": "search memory"})
    files.append((current, row))
    sources.update(json.loads(row["attachments"]))
    recent = getattr(evidence.store, "recent_documents", None)
    docs = recent(db, evidence.owner) if recent else db.execute(
        "select id as source,name,version from sources where owner=? and approved=1 order by created desc limit 40",
        (evidence.owner,))
    other = [dict(d) for d in docs if d["source"] not in sources]
    if other and not getattr(evidence, "document_only", False):
        current.records.append({"available_documents": other})
    # Reserve visual capacity from the newest attachment backward; emit in original order.
    room = 32 * 1024 * 1024
    for frame, r in reversed(files):
        room = _add_files(frame, r, evidence, db, getattr(provider, "native_media", False), room,
                          getattr(provider, "native_pdf", True))
    frames.append(current)
    return frames


def flatten(frames):
    return [item for f in frames for item in f.items()]


def _retain(frames):
    """Break eviction ties only, over visible originals. Never infer acceptance or edit scope."""
    query = frames[-1].question.casefold()
    terms = set(re.findall(r"[^\W_]{2,}", query))
    matched = {word: [] for word in sorted(terms, key=lambda s: (-len(s), s))[:32]}
    for frame in frames[:-1]:
        text = (frame.question + "\n" + (frame.answer or "")).casefold()
        for word, ids in matched.items():
            if len(ids) <= 4 and word in text:
                ids.append(frame.source)
    # A shared heading or a filler word across a long conversation is not a locator.
    hits = {}
    for word, ids in matched.items():
        if len(ids) > 4:
            continue
        for source in ids:
            hits[source] = hits.get(source, 0) + min(len(word), 5)
    keep = {source for source, score in hits.items() if score >= 4}
    if len(frames) > 1:
        keep.add(frames[-2].source)
    for f in frames[:-1]:
        if f.selected and f.source in keep:
            keep.add(f.selected)
        if f.correction:
            keep.add(f.source)
    return keep


def excerpt(frame, side, width=350):
    """Show an exact leading passage and keep range notices out of the draft."""
    text = getattr(frame,side)
    length = frame.shortened.get(side, {}).get("chars", len(text))
    stop = text.rfind("\n", 1, width+1)
    if stop < 1:
        stop = min(width, len(text))
    info: dict = dict(field=side, chars=length, omitted=[stop,length])
    if frame.addressable:
        info.update(original=frame.source, read_from=f"{frame.source}@{side}:{stop}-{min(length,stop+900)}")
    frame.shortened[side] = info
    setattr(frame, side, text[:stop])


def history_notice(count):
    return dict(older_turns_not_in_view=count, access="search conversations")


def fit(frames, budget, target, *, as_frames=False, estimated_size=None, continuity=False,
        preserve=()):
    """Spend space on complete exchanges. Reclaim bulky items before evicting short turns."""
    # Reserve the entire visual estimate even if an old exchange is later
    # removed. The actual retained images are measured again before sending.
    def size(f):
        return limits(list(f.items(include_media=estimated_size is None)))
    sizes = [size(f) for f in frames]
    total = sum(sizes) - len(sizes) + 1  # One flat JSON array, not one pair of brackets per exchange.
    if estimated_size is not None:
        budget -= max(0, estimated_size - total)
    changes = []

    def apply(index, part):
        nonlocal total
        frame = frames[index]
        if part == "files":
            frame.index_files(keep_media=estimated_size is not None)
        elif continuity:
            excerpt(frame, part)
        else:
            frame.shorten(part)
        new = size(frame)
        if new != sizes[index]:
            changes.append({"turn": frame.source, "part": part, "before": sizes[index], "after": new})
            total += new - sizes[index]
            sizes[index] = new

    # Try to spend budget on recoverable original drafts rather than uniformly
    # shortening every answer. Keep all selected sources in chronological order.
    retained = _retain(frames) if total > budget else set()
    recent = set()
    if continuity:
        # Prefer a contiguous tail of real exchanges, in their original roles.
        # Explicit selection and the latest original remain the last resort.
        room = max(0, budget - sizes[-1]) // 2
        for f in reversed(frames[:-1]):
            room -= limits([f.question, f.answer])
            if room < 0:
                break
            recent.add(f.source)
    choices = []
    for i, frame in enumerate(frames[:-1]):
        priority = (3 if frame.source == target or frame.source in preserve else 2 if i == len(frames) - 2
                    else int(frame.source in retained))
        for side in ("answer", "question"):
            text = getattr(frame, side)
            if text and len(text) >= 600:
                level = priority
                if continuity and (side == "question" or frame.source in recent):
                    level = max(2,level)
                choices.append((level, -len(text.encode()), i, side))
        if any("blocks" in rec for rec in frame.records):
            choices.append((priority, -limits(frame.records), i, "files"))
    choices.sort()
    for level in (0, 1, 2):
        for priority, _, i, part in choices:
            if total <= budget:
                break
            if priority == level:
                apply(i, part)
        for i, frame in enumerate(frames[:-2]):
            if total <= budget or level == 2:
                break
            if (frame.source == target or frame.source in preserve or frame.source in recent
                    or not frame.addressable or not frame.answer
                    or int(frame.source in retained) != level or len(frame.answer.encode()) <= 256):
                continue
            before = sizes[i]
            if continuity:
                excerpt(frame,"answer",48)
            else:
                frame.answer = "[… 원문 생략 · read(" + frame.source + ") …]"
                frame.shortened.pop("answer", None)
            sizes[i] = size(frame)
            total += sizes[i] - before
            changes.append(dict(turn=frame.source, part="reply_index", before=before, after=sizes[i]))
    removed = []
    kept = []
    for i in sorted(range(max(0, len(frames)-2)), key=lambda i: frames[i].source in retained):
        frame = frames[i]
        if (total + (256 if removed else 0) > budget and frame.source != target
                and frame.source not in preserve):
            total -= sizes[i] - 1
            removed.append(frame.source)
    omitted = set(removed)
    kept = [frame for frame in frames if frame.source not in omitted]
    if total + (256 if removed else 0) > budget and any("blocks" in rec for rec in frames[-1].records):
        apply(len(frames) - 1, "files")
    for priority, _, i, part in choices:
        if total + (256 if removed else 0) <= budget:
            break
        if priority == 3:
            apply(i, part)
    if removed:
        kept[-1].records.append(history_notice(len(removed)))
    return (kept if as_frames else flatten(kept)), dict(operation="view", reduced=changes, omitted_turns=len(removed))
