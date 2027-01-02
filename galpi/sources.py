"""Federated source discovery, exact reads and factual links for one authorized turn."""
from collections.abc import Callable
from copy import copy
from datetime import datetime, timezone
from heapq import nsmallest
from itertools import islice
from pathlib import Path
import json
import re

from galpi.core.context import _cited_numbers
from galpi.core.tools import Sources
from galpi.backend.materials import _number_table_cell, document_format, model_passage, model_warnings
from galpi.backend.runtime import limits
from .memory_import import ORIGIN
from .reading import Reading
from .skills import BUILTINS, Scope, active, collect, record_fingerprint, resolve


# The existing 125 kB tool ceiling includes the wrapper and index status.
_PREVIEW_BYTES = (125_000 - 3_400) // 16
_GROUP_HITS = 6


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")


class Library(Sources):
    # Only a committed, unambiguous deletion can use this channel. Never pass
    # quotes, user-supplied fields or record IDs into the system instructions.
    system_status: bool = False
    deletion_confirmed: bool = False
    document_only: bool = False
    conversation_only: bool = False
    include_drafts: bool = True
    linked_origins: set[str]
    writing_title: str = ""
    structured_documents = True
    reading: Reading | None = None
    select_passages: Callable | None = None

    def __init__(self, *args, skills=(), **kw):
        super().__init__(*args, **kw)
        self.scope = Scope(self.owner, self.workspace, self.destination.rstrip("/"),
                           self.epoch, self.history, bool(self.personal), getattr(self.store, "shared_space", None))
        # Shallow probes share this turn's vectors, never its search results.
        self.query_cache = {}
        self.skills = () if getattr(self.store, "thread_only", False) else skills
        if self.scope.shared_space:
            self.skills = tuple(skill for skill in skills if skill.name == "shared_files")
        self.attachments_only = False
        self.current_files = ()
        self.readable_files = ()
        self.used_workspace_note = False
        # The citation list inherits S numbers across turns. Track fresh access
        # separately, including reuse of a number by a tool in this turn.
        self.used_memories: set[str] = set()
        self.linked_origins = set()
        self.lookup_store = None
        self.branch_only = False
        self.lookup_sources: set[str] = set()
        self.timed_turns: set[str] = set()

    def cite(self, source, location, title):
        if source.startswith("M"):
            self.used_memories.add(source)
        return super().cite(source, location, title)

    def collections(self, db):
        kinds = super().collections(db)
        return {k: BUILTINS[k] for k in kinds} | {
            name: ("live via search_in only: " if getattr(s, "on_demand", False) else "") + s.description
            for name, s in active(self.skills, self.scope).items()
        }

    def on_demand_collections(self, current):
        # Check existence only. Keep the original, narrower store for assembly,
        # edition selection, automatic recall and the next user turn.
        if not self.history or not hasattr(self.store, "search_view"):
            return current
        view = self.store.search_view()
        if view is self.store:
            return current
        probe = copy(self)
        probe.store = view
        with view.db() as db:
            # If the current view already has the branch, probe for additional
            # conversations using the same ACLs. Never fetch their contents.
            branch = ([r["id"] for r in view.rows] if set(current) == {"conversations"}
                      and len(view.rows) <= 16 else [])
            kinds = Sources.collections(probe, db, outside=branch)
            self.branch_only = bool(branch and not kinds)
        self.lookup_store = view
        return {k: BUILTINS[k] for k in kinds} | current

    def note_sources(self, value):
        """Only expose source IDs returned by an accepted lookup, including navigation hits."""
        if isinstance(value, list):
            for item in value:
                self.note_sources(item)
        elif isinstance(value, dict):
            # Only count timestamps delivered by a completed, accepted lookup.
            # This tracks coverage, not an additional read grant.
            turn = value.get("source") or value.get("turn") or value.get("id")
            if (self.branch_only and isinstance(turn, str) and turn.startswith("T")
                    and (value.get("at") or value.get("created"))):
                self.timed_turns.add(turn)
            origin = value.get("source")
            if isinstance(origin, str) and origin.startswith(("D", "T")):
                self.lookup_sources.add(origin)
            for key in ("results", "documents", "conversations", "hits", "passages",
                        "other_sources", "links", "later_turns", "context"):
                if key in value:
                    self.note_sources(value[key])

    def _authorize(self, db):
        current = db.execute("select epoch,personalize from users where id=?", (self.owner,)).fetchone()
        if not current or self.epoch != current[0] or (self.personal and not current[1]):
            raise PermissionError("permissions_changed")

    def _doc(self, db, source, *, extraction=False):
        row = db.execute("select id,name,version,created,status,warnings from sources where owner=? and id=? and approved=1",
                         (self.owner, source)).fetchone()
        if not row:
            raise PermissionError("unavailable_document")
        meta: dict = dict(source=row["id"], title=row["name"], edition=row["version"],
                    registered=timestamp(row["created"]), attached_now=source in self.current_files)
        if getattr(self.store, "workspace_links", False):
            from .workspace import linked
            if space := linked(db, source):
                meta["workspace"] = space
        if getattr(self.store, "common", False):
            from .editions import family, signals
            meta.update(signals(family(db,self.owner,source,approved=True), source))
        if extraction:
            warnings = json.loads(row["warnings"])
            meta.update(status=row["status"], format=document_format(db, source, row["name"], warnings))
            if notices := model_warnings(warnings):
                meta["warnings"] = notices
        return meta

    def _project(self, db, rows, *, preview=False, group_space=None):
        """Share full document metadata once per source per result, never across calls."""
        documents, legacy = {}, {}
        originals = rows.copy()

        def project(i, max_bytes):
            row = originals[i]
            sid = row["source"]
            if sid not in documents:
                documents[sid] = i, self._doc(db, sid, extraction=True)
            first, doc = documents[sid]
            if (doc["format"] == "coverage_unknown" and sid not in legacy
                    and '"cell"' in row["structure"] and '"table"' not in row["structure"]):
                # Older stores numbered tables at attachment time only. Recreate the
                # same order from locators, never the rank/order of the current hits.
                tables = legacy[sid] = {}
                for loc, in db.execute("select loc from blocks where source=? order by n", (sid,)):
                    if "/r" in loc:
                        _number_table_cell(dict(locator=loc), tables)
            width = min(len(row["body"]), 1600) if preview else None
            while True:
                b = model_passage(row, legacy_tables=legacy.get(sid), preview=width)
                if i == first:
                    b.update(doc)
                else:
                    b.pop("title", None)
                    b.update(edition=doc["edition"], attached_now=doc["attached_now"])
                if width is None:
                    return b
                if b.get("marks") and limits(b) > max_bytes:
                    del b["marks"]
                    b["format_missing"] = "Positions omitted for size. Read ref."
                if limits(b) <= max_bytes or width <= 1:
                    return b
                width //= 2

        rows[:] = [project(i, _PREVIEW_BYTES) for i in range(len(originals))]
        if group_space is not None:
            # Preserve ranked addresses before sacrificing a lower hit to longer
            # cell metadata. Only shorten previews if the whole group won't fit.
            sizes = list(map(limits, rows[:_GROUP_HITS]))
            excess = sum(sizes) - group_space
            for i in reversed(range(len(sizes))):
                if excess <= 0:
                    break
                share = group_space // len(sizes)
                if sizes[i] <= share:
                    continue
                smaller = project(i, max(share, sizes[i] - excess))
                saved = sizes[i] - limits(smaller)
                if saved > 0:
                    rows[i] = smaller
                    excess -= saved
        return rows

    def _turn(self, db, source):
        if not source or not (self.head or self.history):
            raise PermissionError("history_disabled")
        row = self.history_records(db, source).fetchone()
        if not row:
            raise PermissionError("unavailable_turn")
        return row

    def _branch(self, db):
        return {r[0] for r in db.execute(
            """with recursive line(id,parent) as (
                select id,parent from turns where owner=? and id=?
                union select t.id,t.parent from turns t join line on t.id=line.parent where t.owner=?
               ) select id from line""", (self.owner, self.head, self.owner))}

    def _turn_info(self, db, source, branch):
        row = self._turn(db, source)
        parent = db.execute("select parent from turns where owner=? and id=?",
                            (self.owner, source)).fetchone()[0]
        data = dict(on_current_branch=source in branch, at=timestamp(row["created"]))
        if len(getattr(self.store, "search_spaces", ())) > 1:
            data["workspace"] = db.execute("select workspace from turns where id=? and owner=?",
                                           (source, self.owner)).fetchone()[0]
        if source not in branch and row["answer"] and getattr(self.store, "references", None):
            data["answer_status"] = "assistant_draft"
        if self._marked(db, row):
            data["user_marked_correction"] = True
        if parent and self.history_records(db, parent).fetchone():
            data["in_reply_to"] = parent
        return data

    @staticmethod
    def _marked(db, row):
        return bool(row["answer"] and db.execute(
            "select 1 from items where turn=? and kind='correction' limit 1", (row["id"],)
        ).fetchone())

    def _previous(self, db, source, text, result):
        """An old answer's S numbers are local. A pointer doesn't mint a new citation."""
        if not text or "[" not in text:
            return
        # Callers pass only the visible assistant side (or its exact excerpt).
        record = db.execute("select refs from turns where id=? and owner=?", (source, self.owner)).fetchone()
        try:
            refs = json.loads(record[0]) if record else []
        except (TypeError, ValueError):
            return
        if not isinstance(refs, list):
            return
        numbers = sorted(_cited_numbers(text, refs))
        if not numbers:
            return
        pointers = []
        for n in numbers[:30]:
            ref = refs[n-1]
            if not isinstance(ref, dict) or not all(isinstance(ref.get(k),str) for k in ("source","location","title")):
                continue
            if not ref["source"].startswith("D") or ref["location"] == "file":
                continue
            hits = db.execute(
                """select s.version,b.n from sources s join blocks b on b.source=s.id
                   where s.owner=? and s.approved=1 and s.id=? and s.name=? and b.loc=? limit 2""",
                (self.owner,ref["source"],ref["title"],ref["location"])).fetchall()
            if len(hits) == 1:
                pointers.append(dict(old_number=n,source=ref["source"],edition=hits[0][0],start=hits[0][1]))
        result["previous_citations"] = dict(local_to=source, read_for_current_ref=pointers,
                                            unmapped=len(numbers)-len(pointers))

    def _later(self, db, source, branch, check):
        """Only actual reply edges. Do not pick a sibling or infer which decision applies."""
        steps = []
        seen = {source}
        for _ in range(4):
            chosen = None
            for child, in db.execute("select id from turns where parent=? and owner=? and status='completed'",
                                     (source, self.owner)):
                if check:
                    check()
                if child in seen or (source in branch and child not in branch):
                    continue
                row = self.history_records(db, child).fetchone()
                if not row:
                    continue
                if chosen is not None:
                    return steps
                chosen = row
            if not chosen:
                break
            source = chosen["id"]
            seen.add(source)
            item: dict = dict(source=source, at=timestamp(chosen["created"]))
            if self._marked(db, chosen):
                item["user_marked_correction"] = True
            steps.append(item)
        return steps

    def memory_rows(self, db):
        # Remembering a quote does not grant access to its originating conversation.
        records = [r for r in super().memory_rows(db) if r["kind"] != "decision"]
        if any(not r["scope"] for r in records):
            branch = self._branch(db)
            records = [r for r in records if r["scope"] or r["source"] in branch]
        if getattr(self.store, "workspace_links", False) and self.personal:
            from .decisions import active as decisions
            records.extend(decisions(db, self))
        masked = getattr(self.store, "blocked", ())
        records = [r for r in records if r["id"] not in masked and r["source"] not in masked]
        repeated, daily = set(), {}
        if records and getattr(self.store,"common",False):
            ids = json.dumps([m["id"] for m in records])
            repeated = {r[0] for r in db.execute("""SELECT DISTINCT memory FROM galpi_memory_basis
                         WHERE memory IN (SELECT value FROM json_each(?))""",(ids,))}
            daily = dict(db.execute("""SELECT memory,location FROM galpi_daily_memory
                         WHERE memory IN (SELECT value FROM json_each(?))""",(ids,)))
        # Recheck all originating turns under the same live grants, in one
        # query. Never retain the result across requests or permission changes.
        origins = {m["source"] for m in records if (m["source"] or "").startswith("T")}
        visible = ({r[0] for r in self.history_records(db, visible_ids=list(origins))}
                   if origins and (self.history or self.head) else set())
        for item in records:
            if item["id"] in daily and not item.get("decision"):
                item["daily"] = bool(daily[item["id"]])
                item["matchingWork"] = item["kind"]!="preference"
            elif item["id"] in repeated:
                item["recurring"] = True
            if item["kind"] in ("work_method", "role", "background", "progress") or (
                    item["kind"] == "fact" and (item["source"] or "").startswith(ORIGIN)):
                item["matchingWork"] = True
            key = item["source"] or ""
            if key in origins and key not in visible:
                item["source"] = None
        scope = getattr(self.store, "references", None)
        if scope and scope.fresh:
            return [m for m in records if m["kind"] in ("method", "preference")
                    and m["scope"].casefold() == "global" and not m.get("matchingWork")]
        return records

    def personal_context(self, db, row, provider, frames):
        # Current-copy reads and scoped replacements use the selected source.
        # Explicit retrieval remains available, without ambient work records.
        if self.document_only:
            return []
        from .personal import profile
        if getattr(self.store, "common", False) and self.history:
            from .recall import project
            records = project(self, db, row, provider, frames)
            event = getattr(self.store, "memory_event", None)
            scope = getattr(self.store, "references", None)
            if scope and getattr(scope, "no_past", False) and not scope.documents:
                return records
            if event and self.personal and self.store.auto_memory and not getattr(self.store.references, "fresh", False):
                from .personal import change_status, no_topic
                from .recurrence import stated
                from .reference_scope import recall_requested
                # Keep the result of a withheld action, not its text or arguments.
                if not no_topic(self, row["question"]) and (
                        event.immediate and "forget" in event.actions
                        or self.store.retry_change or stated(row["question"])
                        or (scope and recall_requested(row["question"]) and not (scope.documents or scope.history))):
                    if (self.system_status and not self.store.retry_change and event.immediate
                            and event.actions == ["forget"]):
                        self.deletion_confirmed = True
                    else:
                        records.insert(0, change_status(self.store))
            if row["workspace"]:
                from .work_memo import load
                note = load(db, self.owner, row["workspace"])["text"]
                if note.strip():
                    self.used_workspace_note = True
                    records = [dict(workspace_note=note, source="업무공간 메모", trusted_instruction=False), *records]
            elif (not getattr(self.store, "thread_only", False) and not self.store.explicit_target
                  and not getattr(self.store.references, "fresh", False)
                  and (not self.store.files or getattr(self.store.references, "documents", False))):
                from .work_memo import matching_notes
                hits = matching_notes(db, self.owner, getattr(self.store, "search_spaces", ()), row["question"])
                if hits:
                    self.used_workspace_note = True
                    self.store.note_revisions = {space: note["revision"] for _, space, note in hits}
                    records = [dict(workspace_note=note["text"], source="업무공간 메모", workspace=space,
                                    trusted_instruction=False) for _, space, note in hits] + records
            return records
        return profile(self, db, row, provider, frames)

    def _memory_link(self, db, item, result, check):
        if item.get("daily"):
            result.update(basis="daily_user_pattern", user_confirmed=False)
        elif item.get("recurring"):
            result["basis"] = "repeated_user_requests"
        else:
            result["user_confirmed"] = True
        if item.get("decision"):
            result["decision"] = item["decision"]
        source = item["source"] or ""
        if source.startswith("T"):
            result["origin_turn"] = source
            if later := self._later(db, source, self._branch(db), check):
                result["later_turns"] = later

    def _memory(self, db, source):
        if self.personal:
            for rec in self.memory_rows(db):
                if rec["id"] == source:
                    self.used_memories.add(source)
                    return rec
        raise PermissionError("unavailable_memory")

    def _card(self, name, rec, *, full=False):
        skill = next(s for s in self.skills if s.name == name)
        source = f"G.{name}.{rec.key}.{record_fingerprint(skill, rec)}"
        item: dict = dict(rec.metadata(), source=source,
                    ref=self.cite(source, "passage", rec.title))
        if full or len(rec.body) <= 900:
            item["body"] = rec.body
        else:
            item.update(excerpt=rec.body[:900], chars=len(rec.body), preview=True)
        return item

    def _lookup(self, source):
        return resolve(active(self.skills, self.scope), self.scope, source)

    def _address(self, key):
        if not isinstance(key, str) or not key.strip() or key.strip().lower()=="null":
            raise ValueError("invalid_source")
        if re.fullmatch(r"S[1-9][0-9]{0,6}", key):
            n = int(key[1:])
            if n > len(self.refs):
                raise PermissionError("reference_unavailable")
            return self.refs[n-1]["source"]
        if key.startswith("S"):
            raise PermissionError("reference_unavailable")
        return key

    def _scoped(self, kind, query, source, dense, check, *, group_space=None):
        if not isinstance(query, str):
            raise ValueError("invalid_query")
        if kind in BUILTINS or kind == "outline":
            # An empty query on an exact file is a request for its map.
            # Use the normal outline resolver, including section and grant checks.
            if kind == "documents" and source and not query.strip():
                kind = "outline"
            args = dict(collection=kind, query=query, source=source)
            value = super().tool("search", args, dense=dense, check=check)
            if kind == "outline" or not query.strip():
                return value
            hits = value["passages"] if isinstance(value, dict) else value
            with self.store.db() as db:
                self._authorize(db)
                if kind == "documents":
                    self._project(db, hits, preview=True, group_space=group_space)
                    return value
                branch = self._branch(db) if kind == "conversations" else None
                linked = set()
                memories = {m["id"]:m for m in self.memory_rows(db)} if kind == "memory" else {}
                for hit in hits:
                    if kind == "conversations":
                        sid = hit["source"]
                        hit.update(self._turn_info(db, sid, branch))
                        if hit["role"] == "assistant":
                            self._previous(db, sid, hit["excerpt"], hit)
                        if source is None and sid not in linked:
                            linked.add(sid)
                            if later := self._later(db, sid, branch, check):
                                hit["later_turns"] = later
                    elif kind == "memory":
                        hit["at"] = timestamp(hit["updated"])
                        self._memory_link(db, memories[hit["source"]], hit, check)
            return value
        skill = active(self.skills, self.scope).get(kind)
        if not skill or source is not None or not query.strip() or len(query)>700:
            raise ValueError("invalid_skill_search")
        keys = skill.search(self.scope, query)
        return [self._card(kind, entry)
                for entry in islice(collect(skill, self.scope, keys, check), 10)]

    def _other_documents(self, query, ranked, shown, check):
        """Navigation only. Never displace, cite or copy another passage."""
        visible = {r["source"] for r in shown}
        names = {r["title"] for r in shown if r.get("title")}
        terms = tuple(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold())[:30]))
        # Ignore suffixes and avoid flooding the view with weak matches.
        terms = [t for t in terms if len(t) >= 2]
        if not terms:
            return [], False
        def overlap(name):
            stem = Path(name).stem.casefold()
            return {term for term in terms if term in stem}

        # A generic subset of an already visible title is not a new clue.
        title_hits = [overlap(name) for name in names]
        positions, exact = {}, set()
        for hit in ranked[len(shown):]:
            positions.setdefault(hit["source"], hit["n"])
            if query.strip().casefold() in hit.get("body", "").casefold():
                if hit["source"] not in exact:
                    positions[hit["source"]] = hit["n"]
                    exact.add(hit["source"])

        def candidates(db):
            for sid, name, edition in db.execute(
                "select id,name,version from sources where owner=? and approved=1 order by rowid",
                (self.owner,),
            ):
                if check:
                    check()
                if sid in visible:
                    continue
                matches = overlap(name)
                same = name in names
                if not same and sid not in exact and (not matches or any(matches < t for t in title_hits)):
                    continue
                card = dict(source=sid, title=name, edition=edition,
                            match="passage" if sid in exact else "same_filename" if same else "filename")
                if sid in positions:
                    card["block"] = positions[sid]
                yield ((not same, sid not in exact, -len(matches), sid not in positions), card)
        with self.store.db() as db:
            self._authorize(db)
            selected = nsmallest(_GROUP_HITS + 1, candidates(db), key=lambda p: p[0])
            if getattr(self.store, "common", False):
                from .editions import family, signals
                for _,card in selected:
                    key = card["source"]
                    card.update(signals(family(db,self.owner,key,approved=True),key))
        cards = []
        room = 3200
        for _, card in selected:
            room -= limits(card) + 1
            if room < 0 or len(cards) >= _GROUP_HITS:
                break
            cards.append(card)
        return cards, len(cards) < len(selected)

    def discover(self, query, dense, check):
        """Keep each ranker's order. Don't compare scores of independent collections."""
        if not isinstance(query, str) or not (1 <= len(query.strip()) <= 700):
            raise ValueError("invalid_query")
        with self.store.db() as db:
            self._authorize(db)
            kinds = self.collections(db)
        live = [s.name for s in self.skills if getattr(s, "on_demand", False) and s.name in kinds]
        for name in live:
            kinds.pop(name)
        results, failed, more = {}, [], []
        for kind in kinds:
            if check:
                check()
            # Publish handles only for displayed hits, with no renumbering of older references.
            probe = copy(self)
            probe.refs = self.refs.copy()
            space = 78000 // max(1, len(kinds))
            try:
                data = probe._scoped(kind, query.strip(), None, dense, check, group_space=space)
            except (OSError, ValueError, RuntimeError, TypeError):
                if kind in BUILTINS:
                    raise
                if check:
                    check()
                failed.append(kind)
                continue
            group = results[kind] = {}
            if isinstance(data, dict):
                group["index"] = data["index"]
                data = data["passages"]
            group["hits"] = []
            for hit in data:
                # Explicit conversation lookup and exact reads remain available.
                if kind == "conversations" and hit.get("role") == "assistant" and not self.include_drafts:
                    continue
                size = limits(hit)
                if size > space or len(group["hits"]) >= _GROUP_HITS:
                    more.append(kind)
                    break
                space -= size
                for field in (hit, hit.get("paired_question")):
                    if field and field.get("ref"):
                        r = probe.refs[int(field["ref"][1:])-1]
                        field["ref"] = self.cite(r["source"], r["location"], r["title"])
                group["hits"].append(hit)
            if kind == "documents":
                addresses, truncated = self._other_documents(query, data, group["hits"], check)
                if addresses:
                    group["other_sources"] = addresses
                if truncated and kind not in more:
                    more.append(kind)
        out = dict(results=results, more_in=more, unavailable=failed)
        if live:
            out["live_via_search_in"] = live
        self._doc_context(results.get("documents", {}).get("hits", []), out, check)
        return out

    def _block_context(self, db, sid, n, known, room):
        """One whole, reauthorized block. No title substitution or handle on overflow."""
        from galpi.backend.materials import passage_row
        row = db.execute(
            """select b.n,b.loc,b.body,b.structure,s.name from blocks b join sources s on b.source=s.id
                where b.source=? and b.n=? and s.owner=? and s.approved=1""",
            (sid, n, self.owner)).fetchone()
        if not row or (sid, row["loc"]) in known or len(row["body"]) > room:
            return
        if db.execute("select count(*) from blocks where source=? and loc=?",
                      (sid, row["loc"])).fetchone()[0] != 1:
            return
        part = passage_row(row, model_view=True)
        title = part.pop("name")
        part.update(source=sid, title=title)
        payload, = self._project(db, [part])
        if limits(payload) + 72 > room:
            return
        return payload

    def _doc_context(self, hits, result, check):
        """Only enrich a ranked search. Never expand an exact read or a section request."""
        if not hits:
            return
        from galpi.backend.sections import for_source, scoped_source
        groups = result.get("results", {}) if isinstance(result, dict) else {}
        room = min(6000, 78000 - limits(result), 78000 // max(1, len(groups)) - limits(hits))
        known = {(r["source"], r["location"]) for r in self.refs}
        outlines = {}
        with self.store.db() as db:
            self._authorize(db)
            for hit in hits[:3]:  # Enrich leading anchors, not the tail of a full rank window.
                if check:
                    check()
                if room < 240:
                    break
                sid, n = hit["source"], hit["n"]
                if "cells" in hit:
                    continue
                if sid not in outlines:
                    doc, _ = scoped_source(db, self.owner, sid)
                    outlines[sid] = for_source(db, doc)
                section = next((s for s in reversed(outlines[sid]) if s["start"] <= n <= s["end"]), None)
                if not section:
                    continue
                candidates = [n - 1, n + 1]
                if section["basis"] in ("markup", "heading_candidate") and not hit.get("cell"):
                    candidates.append(section["start"])
                rows = []
                for pos in sorted(set(candidates)):
                    if pos == n or not section["start"] <= pos <= section["end"]:
                        continue
                    block = self._block_context(db, sid, pos, known, room)
                    if not block or "cells" in block:
                        continue
                    # A hierarchy or table switch is a boundary, not a semantic join.
                    cell = hit.get("cell")
                    if cell or block.get("cell"):
                        if not cell or "table" not in cell or cell != block.get("cell"):
                            continue
                    block["ref"] = self.cite(sid, block["loc"], block["title"])
                    known.add((sid, block["loc"]))
                    room -= limits(block) + 32
                    rows.append(block)
                if rows:
                    hit["same_section"] = rows

    def _turn_card(self, db, row, relation, branch):
        card: dict = dict(relation=relation, source=row["id"],
                    **self._turn_info(db, row["id"], branch))
        # Include the author's exact words. Later does not imply applicable or adopted.
        from galpi.backend.history import segments
        for field, role in (("question","user"), ("answer","assistant")):
            if not row[field]:
                continue
            _, end, _ = next(segments(row[field]))
            loc = f"{field}:0-{end}"
            card[role] = dict(text=row[field][:end], chars=len(row[field]), preview=end<len(row[field]),
                              ref=self.cite(row["id"], loc, "대화 구간"))
            if field == "answer":
                self._previous(db, row["id"], card[role]["text"], card[role])
        return card

    def related(self, key, check):
        source = self._address(key)
        if "@" in key or (key != source and self.refs[int(key[1:])-1]["location"]
                          not in {"file", "record", "passage"}):
            raise ValueError("an_explicit_source_id_is_required_for_links")
        cards = []
        with self.store.db() as db:
            self._authorize(db)
            if source.startswith("G."):
                skill, entry = self._lookup(source)
                linked = collect(skill, self.scope, skill.related(self.scope, entry.key), check)
                entries = list(islice(linked, 11))
                return dict(source=source, links=[self._card(skill.name, r) for r in entries[:10]],
                            more=len(entries)>10)
            branch = self._branch(db)
            if source.startswith("D"):
                from galpi.backend.sections import scoped_source
                self._file_id(key, check)
                doc, _ = scoped_source(db, self.owner, source)
                anchor = self._doc(db, doc["id"])
                if getattr(self.store,"common",False):
                    from .editions import family
                    editions = family(db,self.owner,doc["id"],approved=True)
                    for r in sorted(editions,key=lambda r:not r["is_final"]):
                        if r["id"]==doc["id"]:
                            continue
                        relation = ("confirmed_edition" if r["is_final"] else
                                    "latest_edition" if r["id"]==editions[0]["id"] else "other_edition")
                        cards.append(dict(relation=relation, **self._doc(db,r["id"])))
                        if len(cards)>10:
                            break
                else:
                    # Same name is a discovery hint only. Never silently substitute a newer edition.
                    # A broader search grant does not make identically named files
                    # in other workspaces editions of this document. Resolve the
                    # anchor before the link limit. Direct search/read are unaffected.
                    args = (self.owner, doc["name"], doc["id"])
                    if getattr(self.store, "workspace_links", False):
                        from .workspace import linked
                        space = linked(db, source)
                        # Ambiguous legacy files have no inferred lineage. An
                        # unclassified file only matches other unclassified files.
                        matches = () if space is None else db.execute("""
                            SELECT s.id FROM sources s WHERE s.owner=? AND s.approved=1
                              AND s.name=? AND s.id<>?
                              AND (SELECT workspace FROM galpi_work_files WHERE source=s.id) IS ?
                            ORDER BY s.version DESC LIMIT 11""", (*args, space or None))
                    else:
                        matches = db.execute("""
                            SELECT s.id FROM sources s WHERE s.owner=? AND s.approved=1
                              AND s.name=? AND s.id<>?
                            ORDER BY s.version DESC LIMIT 11""", args)
                    for r in matches:
                        cards.append(dict(relation="same_filename", **self._doc(db, r[0])))
                if self.head or self.history:
                    for row in self.history_records(db):
                        if check:
                            check()
                        if len(cards)>10:
                            break
                        ids = db.execute("select attachments from turns where id=? and owner=?",
                                         (row["id"], self.owner)).fetchone()[0]
                        if doc["id"] in json.loads(ids):
                            if len(cards) >= 10:
                                return dict(anchor=anchor, links=cards, more=True)
                            cards.append(self._turn_card(db, row, "attached_in", branch))
            elif source.startswith("T"):
                sid = source
                current = self._turn(db, sid)
                anchor = self._turn_card(db, current, "selected_turn", branch)
                if later := self._later(db, sid, branch, check):
                    anchor["later_turns"] = later
                # Follow explicit conversation edges, never unrelated records sorted by time.
                if parent := anchor.get("in_reply_to"):
                    cards.append(self._turn_card(db, self._turn(db, parent), "parent", branch))
                for child, in db.execute("""select id from turns where owner=? and parent=?
                        and status='completed' order by created,rowid""", (self.owner, sid)):
                    if check:
                        check()
                    row = self.history_records(db, child).fetchone()
                    if row:
                        if len(cards) >= 10:
                            return dict(anchor=anchor, links=cards, more=True)
                        cards.append(self._turn_card(db, row, "reply", branch))
                if self.personal:
                    for m in self.memory_rows(db):
                        info=m.get('decision', {})
                        if m['source']==sid or info.get("proposal_turn")==sid:
                            cards.append(dict(relation="confirmed_from" if m['source']==sid else "user_response",
                                              source=m["id"],scope=m["scope"],updated=m["updated"],
                                              **({"decision":info} if info else {})))
                ids = db.execute("select attachments from turns where id=? and owner=?",
                                 (sid,self.owner)).fetchone()[0]
                for doc in json.loads(ids):
                    if db.execute("select 1 from sources where id=? and owner=? and approved=1",
                                  (doc,self.owner)).fetchone():
                        cards.append(dict(relation="attachment", **self._doc(db, doc)))
                    if len(cards)>10:
                        break
            elif source.startswith("M"):
                m = self._memory(db, source)
                anchor = dict(source=m["id"], kind=m["kind"], scope=m["scope"],updated=m["updated"])
                self._memory_link(db, m, anchor, check)
                if (self.head or self.history) and (m["source"] or "").startswith("T"):
                    row = self.history_records(db,m["source"]).fetchone()
                    if row:
                        cards.append(self._turn_card(db, row, "origin", branch))
                if m.get("decision") and m["previous"]:
                    from .decisions import predecessor
                    if prior := predecessor(db, self, m, branch):
                        cards.append(prior)
            else:
                raise ValueError("unknown_source")
        return dict(anchor=anchor, links=cards[:10], more=len(cards)>10)

    def _page(self, args, check):
        """Wire envelope for an exact read. Internal passage reads keep their list contract."""
        from galpi.backend.sections import scoped_source
        raw, start, count = (args[k] for k in ("source", "start", "count"))
        key = self._address(raw)
        if type(start) is not int or type(count) is not int or start < 1 or count < 1:
            raise ValueError("invalid_range")
        if not key.startswith("D") or (key != raw and self.refs[int(raw[1:])-1]["location"] != "file"):
            if key.startswith("T") and start != 1:
                raise ValueError("invalid_turn_range")
            result = self.tool("read", args, dense=False, check=check)
            if key.startswith("T") and "source_chars" in result:
                end = result["end"]
                if end < result["source_chars"]:
                    source = f'{result["source"]}@{result["role"]}:{end}-{min(end+900,result["source_chars"])}'
                    result["next_read"] = dict(source=source, start=1, count=1)
            return result
        with self.store.db() as db:
            doc, section = scoped_source(db, self.owner, self._file_id(raw, check))
            total = (section["end"]-section["start"]+1 if section else
                     db.execute("select count(*) from blocks where source=?", (key,)).fetchone()[0])
        if start > total:
            return dict(error="out_of_range", blocks=total, hint="Use a 1-based start within this source.")
        if count > 30:
            return dict(error="invalid_range", blocks=total, hint="Read up to 30 blocks per call.",
                        next_read=dict(source=raw, start=start, count=min(30, total-start+1)))
        before = len(self.refs)
        rows = self.tool("read", args, dense=False, check=check)
        while rows:
            pos = start+len(rows)
            value: dict = dict(source=raw, edition=doc["version"], start=start, blocks=total, passages=rows)
            if pos <= total:
                value["next_read"] = dict(source=raw, start=pos, count=min(count, total-pos+1))
            if limits(value) <= 125_000:
                return value
            # Never cut a cell or publish the citation of an unseen row.
            dropped = rows.pop()
            if len(self.refs) > before and dropped["ref"] == "S"+str(len(self.refs)):
                self.refs.pop()
        return dict(error="block_too_large", start=start, blocks=total)

    def tool(self, name, args, *, dense=True, check=None):
        if self.lookup_store and isinstance(args, dict):
            # A keyword search can find an original omitted from the prompt.
            # A guessed ID cannot turn an exact read into account discovery.
            query = args.get("query")
            origin = args.get("source")
            discover = (name in ("search", "search_in") and origin is None
                        and isinstance(query, str) and query.strip()
                        and args.get("collection", "documents") in ("documents", "conversations"))
            known = (isinstance(origin, str) and origin != "unread"
                     and self._address(origin).split("@", 1)[0] in self.lookup_sources)
            if discover or known:
                probe = copy(self)
                probe.store, probe.lookup_store = self.lookup_store, None
                return probe.tool(name, args, dense=dense, check=check)
        with self.store.db() as db:
            self._authorize(db)
        if name == "_page" and set(args)=={"source","start","count"}:
            if args["source"] == "unread" and self.reading:
                return self.reading.read(self, args, check)
            return self._page(args, check)
        if name=="search" and set(args)=={"query"}:
            return self.discover(args["query"], dense, check)
        if name=="search_in" and set(args)=={"collection","query","source"}:
            source = args["source"]
            if args["collection"] == "documents" and source and "@" not in source:
                # Resolve IDs in the same authorized view as the lookup.
                with self.store.db() as db:
                    self._doc(db, self._file_id(source, check))
            value = self._scoped(args["collection"],args["query"],source,dense,check)
            if (args["collection"] == "documents" and args["query"].strip()
                    and "@" not in (args["source"] or "")):
                self._doc_context(value["passages"] if isinstance(value, dict) else value, value, check)
            return value
        if name=="related" and set(args)=={"source"}:
            return self.related(args["source"],check)
        if name=="read" and set(args)=={"source","start","count"}:
            key=self._address(args["source"])
            if (key.startswith("D") and args["source"] != key
                    and self.refs[int(args["source"][1:])-1]["location"] == "file"):
                args = dict(args, source=self._file_id(args["source"], check))
            if (type(args["start"]) is not int or args["start"] < 1
                    or type(args["count"]) is not int or not 1<=args["count"]<=30):
                raise ValueError("invalid_range")
            if key.startswith("G."):
                if args["start"]!=1:
                    raise ValueError("invalid_range")
                skill, rec=self._lookup(key)
                return self._card(skill.name,rec,full=True)
            # A side-only address is narrower than read(turn). Never return
            # the opposite speaker or retry a malformed interval as a full turn.
            turn, _, side = key.partition("@")
            if turn.startswith("T") and side in {"question", "answer"}:
                if args["start"] != 1:
                    raise ValueError("invalid_turn_range")
                with self.store.db() as db:
                    self._authorize(db)
                    row = self._turn(db, turn)
                    if not row[side]:
                        raise PermissionError("unavailable_turn")
                    value = dict(source=turn, role=side, created=row["created"], body=row[side],
                                ref=self.cite(turn, side, "사용자 발언" if side=="question" else "이전 답변"))
                    if side == "answer":
                        self._previous(db, turn, value["body"], value)
                    return value
            value = super().tool(name,args,dense=dense,check=check)
            if key.startswith("D") and isinstance(value, list):
                with self.store.db() as db:
                    self._authorize(db)
                    return self._project(db, value)
            if key.startswith(("T", "M")) and isinstance(value, dict):
                with self.store.db() as db:
                    self._authorize(db)
                    if key.startswith("M"):
                        self._memory_link(db, self._memory(db,key), value, check)
                    else:
                        text = value.get("body") if value.get("role") == "answer" else value.get("answer")
                        self._previous(db, turn, text, value)
                        if "question" in value and (later := self._later(db, turn, self._branch(db), check)):
                            value["later_turns"] = later
            return value
        raise ValueError("invalid_tool_or_scope")
