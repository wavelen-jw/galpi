"""Galpi uses the existing single-model loop, with a joint source lookup."""

import asyncio
import json
import time
from copy import copy
from functools import cached_property, partial

from galpi.core import engine, nemotron, tools
from galpi.core.context import BOUNDARY
from galpi.core.solar import ProviderProblem
from galpi.backend.compaction import policy
from galpi.backend.request_models import input_limit
from galpi.backend.embeddings import EmbeddingError
from galpi.backend.store import digest, dump
from galpi.backend.runtime import (schema, solar_nullable_search_source, limits,
                              DENSE_SEARCH_SECONDS, LEXICAL_SEARCH_SECONDS)
from .models import features
from .tool_menu import ToolMenu, menu_reserve
from .backend.edit_guidance import COMMON_INSTRUCTIONS
from . import instruction_settings
from . import search_web
from . import personal as memory
from .continuity import fit
from .skills import active, registered
from .packing import refill, select_passages
from .reading import Reading
from .sources import Library
from .writing.lookup import Lookup
from .writing import stages, catalog
from .writing.profiles import REPORT, REVISION, ATTACHMENT, draft_key


_UNREAD = (" For whole-file review, read(source='unread',start=1,count=30) batches remaining "
           "blocks of current attachments across files. Follow next_read for gaps. "
           "Disclose incomplete coverage.")
_COMPLETE = (" All extracted text blocks of the current attachments are already present. "
             "Use the supplied passages and their refs directly.")


def menu(web, personal, collections):
    if web:
        return tools.available(True, False, ())
    options = [memory.MEMORY] if personal else []
    if not collections:
        return options
    text = {"type": "string"}
    kinds = list(collections)
    if "documents" in kinds:
        kinds.append("outline")
    search = schema(
        "search", "Find relevant originals across files, past chats and local collections "
        "by keyword and meaning, even when the user gives no filename. "
        "Results are original passages grouped by source, not decisions. "
        + " ".join(f"{k}: {desc}." for k, desc in collections.items()),
        {"query": text})
    scoped = schema(
        "search_in", "Narrow a search to one collection. Use outline for file sections "
        "and editions. Empty query lists conversations or a source's outline.",
        {"query": text, "collection": {"type": "string", "enum": kinds},
         "source": {"type": ["string", "null"], "description":
                    "Exact file, section or turn ID. Use JSON null for the whole collection."}})
    reader = tools.available(False, False)[1]
    reader["description"] += " An S number reads its cited passage."
    if "documents" in kinds:
        scoped["parameters"]["properties"]["source"]["description"] = (
            "Copy the file header ref (S number), section source or turn ID. "
            "Use JSON null for the whole collection.")
        reader["description"] += (" A file header ref reads that edition's blocks, count 1..30. "
                                  "Copy next_read to continue. For a passage ref use start=1,count=1.")
    links = schema(
        "related", "Use an exact source ID to look up adjacent turns by role and branch, "
        "attached files, same-name editions, or a confirmed record's origin. "
        "Links alone imply neither acceptance nor precedence.", {"source": text})
    return [search, scoped, reader, links] + options


class Access(tools.Access):
    public_only = False
    gateway = False
    writing = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tool_menu: ToolMenu | None = None
        self.changes = []
        self.known_reads = {}
        self.embedding_failed = False
        self.pending_read = None
        self.live_connection = None
        self.live_reads = set()
        self.private_input = False
        self.local_lookup = False

    def accept_result(self, item):
        # Called after both tool and aggregate wire limits. Never claim that
        # rejected output, a preview, or a result from another turn was seen.
        result = json.loads(item["output"])
        if self.evidence.lookup_store:
            self.evidence.note_sources(result)
        if self.live_connection and isinstance(result, list):
            prefix = f"G.{self.live_connection}."
            self.live_reads.update(r["source"] for r in result
                                   if isinstance(r, dict) and r.get("source", "").startswith(prefix))
        if reading := getattr(self.evidence, "reading", None):
            reading.record(result)
        if self.pending_read and isinstance(result, dict) and result.get("passages"):
            self.known_reads[self.pending_read] = (
                result["edition"], result["blocks"], [p["ref"] for p in result["passages"]])
        self.pending_read = None

    def _provided_range(self, sid, start, count):
        # A differently sized subrange can already be visible in this turn.
        # Never infer coverage from requested length (wire limits may trim it).
        if start < 1 or not 1 <= count <= 30:
            return None
        for (source, first, _), (edition, total, refs) in self.known_reads.items():
            end = min(start + count, total + 1)
            if source != sid or not first <= start < end <= first + len(refs):
                continue
            with self.evidence.store.db() as db:
                self.guard(db)
                if self.evidence._doc(db, sid)["edition"] != edition:
                    return None
            value: dict = dict(source=sid, start=start, edition=edition, already_provided=True,
                         refs=refs[start-first:end-first])
            if end <= total:
                value["next_read"] = dict(source=sid, start=end, count=min(count, total-end+1))
            return value
        return None

    def _check_source_flow(self, name, args):
        if not any(getattr(s, "on_demand", False) for s in self.evidence.skills):
            return None
        source = None
        if name == "search_in":
            kind = args.get("collection")
        elif name in ("read", "related"):
            try:
                source = self.evidence._address(args.get("source"))
            except (ValueError, PermissionError):
                # Keep the existing invalid-reference errors on the local path.
                source = ""
            kind = source.split(".", 2)[1] if source.startswith("G.") else None
        else:
            kind = None
        skill = active(self.evidence.skills, self.evidence.scope).get(kind)
        if not getattr(skill, "on_demand", False):
            if self.live_connection:
                return {"error": "live_source_isolated", "hint": "Only this live collection can be used in this turn."}
            if name in ("search", "search_in", "read", "related", "personal_memory"):
                self.local_lookup = True
            return None
        if self.local_lookup or (self.live_connection and self.live_connection != kind):
            return {"error": "live_source_isolated", "hint": "Use a separate turn to consult this live collection."}
        if source is not None:
            if source not in self.live_reads:
                return {"error": "live_reference_required", "hint": "Search this collection and copy a reference returned in this turn."}
        elif self.private_input or self.live_connection:
            # A literal passage of this user's current question cannot contain
            # private history, an attachment or text supplied by a source.
            query = args.get("query")
            if not isinstance(query, str) or not query.strip() or query not in self.row["question"]:
                return {"error": "live_query_requires_user_text", "hint": "Copy a search phrase from the current user message."}
        self.live_connection = kind
        return None

    async def _use(self, name, args):
        self.pending_read = None
        if self.tool_menu:
            if self.public_only and not (self.gateway and name == "search_web"):
                raise PermissionError
            if name not in self.tool_menu.offered:
                raise PermissionError
            if name == "request_tools":
                with self.evidence.store.db() as db:
                    self.guard(db)
                if time.monotonic() >= self.until:
                    raise TimeoutError
                return self.tool_menu.enable(args)
        if (self.evidence.attachments_only or self.evidence.conversation_only) and not (name == "writing_method" and self.writing):
            source = args.get("source") if isinstance(args, dict) else None
            if name != "read" or not self.evidence.readable_files or not isinstance(source, str):
                return {"error": "current_attachments_only"}
            if source != "unread" and self.evidence._address(source) not in self.evidence.readable_files:
                return {"error": "current_attachments_only"}
        if not self.public_only and not self.params.web:
            if error := self._check_source_flow(name, args):
                return error
        if name == "search_web" and self.gateway:
            with self.evidence.store.db() as db:
                self.guard(db)
            result = await search_web.lookup(args, self.until - time.monotonic())
            with self.evidence.store.db() as db:
                self.guard(db)
            if result.get("results"):
                self.public_only = True
                for hit in result["results"]:
                    hit["ref"] = self.evidence.cite(hit["url"], "web", hit["title"])
            return result
        if self.public_only:
            raise PermissionError
        if name == "personal_memory":
            if time.monotonic() >= self.until:
                raise TimeoutError
            return memory.stage(self, args)
        if name == "writing_method":
            if not self.writing or not self.writing.methods or self.params.web:
                raise PermissionError
            with self.evidence.store.db() as db:
                self.guard(db)
            if time.monotonic() >= self.until:
                raise TimeoutError
            return self.writing.read(args)
        context = getattr(self.params, "onedit", None)
        if (context and context.get("mode") == "working" and name == "read"
                and isinstance(args, dict) and args.get("source") == "working"):
            from .onedit.working import read
            with self.evidence.store.db() as db:
                self.guard(db)
            return read(context, args)
        if self.params.web:
            if self.gateway:
                raise PermissionError
            return await super()._use(name, args)
        if name not in ("search_in", "search", "read", "related"):
            raise PermissionError
        try:
            value = await self._lookup(name, args)
            if (self.tool_menu and name in ("search", "search_in", "read")
                    and not (isinstance(value, dict) and value.get("error"))):
                # Expand on the next offer only. The current batch stays frozen.
                self.tool_menu.opened.add("sources")
            return value
        except PermissionError as exc:
            if str(exc) not in {"unavailable_document", "unavailable_reference", "reference_unavailable",
                                "unavailable_source", "unavailable_turn", "history_disabled",
                                "changed_or_unavailable_record"}:
                raise
            return {"error": "source_unavailable", "hint": "Copy the exact source or file header "
                    "ref for this version from the current context. A passage ref is read-only "
                    "at start=1,count=1. No other source was searched."}
        except ValueError as exc:
            if str(exc) == "live_source_unavailable":
                return {"error": "live_source_unavailable"}
            if str(exc) in {"invalid_source", "missing_read_source", "an_explicit_source_id_is_required_for_links"}:
                return {"error": "invalid_source", "hint": "Use a full source ID or file header ref. "
                        "For a cited passage use read at start=1,count=1."}
            if str(exc) == "unknown_section":
                return {"error": "unknown_section", "hint": "Copy a section source from this file's outline."}
            if name != "read" or str(exc) not in {
                "invalid_turn_range", "unavailable_turn_range", "invalid_reference_range", "invalid_range"
            }:
                raise
            return {"error": "invalid_range", "hint": "Use the returned range_source (max 900 "
                    "characters) or its ref with start=1. File blocks are 1-based, count 1..30."}

    async def _lookup(self, name, args):
        with self.evidence.store.db() as db:
            self.guard(db)
        left = self.until - time.monotonic()
        if name == "read":
            if isinstance(args, dict) and set(args) == {"source", "start", "count"}:
                source = args["source"]
                if isinstance(source, str) and source != "unread" and all(
                        type(args[k]) is int for k in ("start", "count")):
                    sid = self.evidence._address(source)
                    if sid.startswith("D") and "@" not in sid and (
                            sid == source or self.evidence.refs[int(source[1:])-1]["location"] == "file"):
                        key = (sid, args["start"], args["count"])
                        if provided := self._provided_range(*key):
                            return provided
                        self.pending_read = key
            return await self._read("_page", args, False, left)
        if name == "related":
            return await self._read(name, args, False, left)
        if name == "search_in":
            args = solar_nullable_search_source(
                self.provider, self.evidence.store, self.evidence.owner, self.row, self.params.target,
                args, scoped_memory=self.evidence.personal and not getattr(self.params, "onedit", None))
            if args is None or (args["source"] is not None and
                                (args["collection"] == "memory" or not isinstance(args["source"], str)
                                 or args["source"].strip().lower() in {"", "null"})):
                return {"error": "invalid_search_source_scope",
                        "hint": "Use an exact ID, or JSON null for the collection. Read a known memory ID."}
            source = args["source"]
            if (not args["query"].strip() and args["collection"] != "conversations"
                    and not (args["collection"] in {"documents","outline"} and args["source"])):
                return {"error": "missing_query", "hint": "Use a search term or an exact file ID for its outline."}
            if any(s.name == args["collection"] and getattr(s, "on_demand", False)
                   for s in self.evidence.skills):
                # A live read does not have a second, local lexical index to retry.
                return await self._read(name, args, False, left)
        elif name != "search":
            raise PermissionError
        if not args["query"].strip() or args.get("collection") == "outline":
            return await self._read(name, args, False, left)
        if self.dense:
            try:
                return await self._read(name, args, True, min(DENSE_SEARCH_SECONDS, left-LEXICAL_SEARCH_SECONDS))
            except TimeoutError:
                self.dense = False
            except EmbeddingError:
                self.dense = False
                self.embedding_failed = True
        value = await self._read(name, args, False, min(LEXICAL_SEARCH_SECONDS, self.until-time.monotonic()))
        mode = "lexical_only_after_embedding_error" if self.embedding_failed else "lexical_only_after_timeout"
        return dict(search_mode=mode, results=value)


class MediaCountError(ValueError):
    code = "media_input_count_unavailable"


def _completed_lookup(items):
    """A fresh terminal view of this turn's completed results only. No calls or hidden state."""
    pos = next((i for i in range(len(items)-1, -1, -1) if items[i].get("role") == "user"), None)
    if pos is None or not isinstance(items[pos].get("content"), list):
        return None
    tail = items[pos+1:]
    ids = [x["call_id"] for x in tail if x.get("type") == "function_call"]
    results = [dict(call_id=x["call_id"], result=x["output"]) for x in tail
               if x.get("type") == "function_call_output"]
    if not ids or ids != [x["call_id"] for x in results] or len(set(ids)) != len(ids):
        return None
    part = dict(type="input_text", text=BOUNDARY + dump(results))
    return [*items[:pos], dict(items[pos], content=[part, *items[pos]["content"]])]


class Run(engine.Run):
    access: Access
    evidence: Library
    refill = staticmethod(refill)
    fit = staticmethod(fit)

    @cached_property
    def limit(self):
        if hasattr(self.store, "input_limit"):
            return self.store.input_limit
        return input_limit(self.params)

    def current_input_only(self):
        # Skip discovery before the restricted tool menu is built.
        return self.limit is not None

    def __init__(self, *args, skills=()):
        self.conditional_citations = False
        self.original_author_guide = None
        self.local_collections_only = False
        self.light_menu = False
        self.custom_sources = False
        self.deferred_files = False
        self.native_web = False
        self.writing = None
        self.menu_saving = 0
        self.drafting = False
        self.active_plan = None
        self.document_plan = None
        self.author_input = []
        self.started_at = time.monotonic()
        self.context_seconds = 0.0
        self.weekly_excerpts = None

        def active_menu(web, personal, collections):
            # Pin admin settings before building any tool descriptions.
            model = features(self.store, self.provider)
            guide = getattr(self.provider, "instructions", None)
            self.instruction_suffix = getattr(self.provider, "instruction_suffix", "")
            self.managed = bool(model and model.compact_first and guide == COMMON_INSTRUCTIONS + self.instruction_suffix)
            self.config = instruction_settings.load(self.store)[0] if self.managed else {}
            self.evidence.current_files = tuple(json.loads(self.row["attachments"]))
            self.evidence.readable_files = getattr(self.store, "branch_files", ()) or self.evidence.current_files
            if self.limit:
                if self.limit.mode == "conversation" and hasattr(self.store, "files"):
                    self.evidence.readable_files = tuple(sorted(self.store.files))
                self.evidence.attachments_only = self.limit.mode == "current"
                self.evidence.conversation_only = not self.evidence.attachments_only
                self.evidence.personal = self.evidence.history = False
                limited = []
                if self.evidence.readable_files:
                    reader = tools.available(False, False)[1]
                    reader["description"] = "Read only the supplied attachment IDs or passage references."
                    if self.evidence.current_files or self.limit.mode == "files":
                        reader["description"] += _UNREAD
                    limited.append(reader)
                if getattr(self.params,"writing_mode",None)=="auto":
                    self.writing = Lookup.for_model(model)
                    self.writing.config = self.config
                    option = self.writing.offer(None,None,None)
                    if option:
                        limited.append(option)
                return limited
            doc = getattr(self.params, "onedit", None)
            self.light_menu = bool(not web and model and model.compact_first and getattr(self.store, "auto_tools", False)
                                   and (getattr(self.params, "writing_mode", None) in ("auto", "off")
                                        or (doc and doc.get("mode") == "compose")))
            if self.light_menu and collections is not None:
                collections = self.evidence.on_demand_collections(collections)
                self.custom_sources = any(s.name in collections for s in self.evidence.skills)
            self.local_collections_only = bool(collections) and set(collections) <= {"memory", "conversations"}
            tracking = getattr(self.store, "auto_memory", True)
            available = menu(web, personal and tracking, collections)
            if getattr(self.store, "common", False) and personal and tracking and not web:
                available = [memory.ACCOUNT_MEMORY if t is memory.MEMORY else t for t in available]
            if (not web and getattr(self.params, "writing_mode", None) == "auto"
                    and not self.params.correction and
                    (not doc or doc == {"mode": "compose"} or doc.get("mode") == "file")):
                # Only public, reviewed packages. No access to the user's files or
                # previous provider's guides when switching models on a thread.
                self.writing = Lookup.for_model(model)
                target = self.params.target or (doc or {}).get("_writing_turn")
                self.writing.config = self.config
                option = self.writing.offer(self.store, self.row, target)
                if option:
                    available.append(option)
            if doc and doc.get("mode") == "working" and not web:
                reader = next((t for t in available if t["name"] == "read"), None)
                if reader is None:
                    reader = tools.available(False, False)[1]
                    available.append(reader)
                reader["description"] += " For this working copy use source 'working', start = F number."
            if not web and json.loads(self.row["attachments"]):
                for tool in available:
                    if tool.get("name") == "read":
                        tool["description"] += (
                            _UNREAD + " " + self.config.get("attachment", ATTACHMENT))
            if web or (getattr(self.store, "auto_tools", False) and model):
                if search_web.configured():
                    # The legacy web-only mode must also stay inside the gateway.
                    return [search_web.TOOL] if web else [*available, search_web.TOOL]
                if not web and model and model.public_web:
                    self.native_web = True
                    return [*available, {"type": "web_search"}]
            return available

        super().__init__(*args, sources=partial(Library, skills=skills), menu=active_menu, access=Access)
        profile = features(self.store, self.provider)
        guide = getattr(self.provider, "instructions", None)
        context = getattr(self.params, "onedit", None)
        automatic = (getattr(self.store, "auto_tools", False)
                     and getattr(self.params, "writing_mode", None) in ("auto", "off")
                     and not (context or {}).get("writing"))
        managed = self.managed
        self.system_draft = bool(managed and (self.writing or (context or {}).get("mode") == "compose"))
        config = self.config or instruction_settings.DEFAULTS
        self.base_guide = config["base"]
        self.common_guide = self.base_guide + "\n" + config["citation"]
        if managed:
            extra = config[profile.id]
            self.instruction_suffix = "\n" + extra if extra else ""
        compact = profile and profile.compact_first and guide and automatic and (self.light_menu or self.limit)
        if managed or compact:
            self.provider = copy(self.provider)
            if not managed:
                self.original_author_guide = guide
            self.provider.instructions = self.common_guide + self.instruction_suffix
            self.overhead += limits(self.provider.instructions) - limits(guide)
            self.conditional_citations = self.light_menu
        if self.writing:
            self.writing.system_draft = self.system_draft
            if self.system_draft and self.writing.methods:
                for key in [*(draft_key(k) for k in self.writing.methods), "revision_guide"]:
                    if key in config:
                        self.writing.reserve = max(self.writing.reserve, 1024 + limits(config[key]))
        self.access.writing = self.writing
        self.access.gateway = search_web.TOOL in self.tools
        if self.light_menu:
            self.access.tool_menu = ToolMenu(custom_sources=self.custom_sources, config=self.config,
                                             compact=bool(self.evidence.lookup_store))
            if getattr(self.params, "web_first", False):
                self.access.tool_menu.opened.add("web")
            # Keep the full menu reserve for expansion, including the short request.
            self.overhead += menu_reserve(self.config)
        if self.writing and self.writing.methods:
            # The full menu and the retrieved guide never travel together. The
            # largest follow-up menu still lists every method (revision only).
            # Keep policy validation inside execute(), where failures are finalized.
            capabilities = getattr(self.provider, "capabilities", None)
            if not getattr(capabilities, "exact_count", False):
                followup = self.writing.remaining(self.tools)
                self.menu_saving = max(0, limits(self.tools) - limits(followup))
            self.tool_reserve = max(0, self.writing.reserve - self.menu_saving)
        self.evidence.document_only = self.evidence.conversation_only or bool(context and context.get("mode") in ("working", "ask", "edit"))
        from .recall import reuse_draft, terms
        scope = getattr(self.store, "references", None)
        self.evidence.include_drafts = scope.drafts if scope else reuse_draft(self.row["question"])
        self.evidence.select_passages = partial(select_passages, words=terms(self.row["question"]))
        if self.writing and self.writing.scoped:
            self.writing.local_edit = stages.local_edit(self.row["question"])
        if context and context["mode"] == "compose":
            model = features(self.store, self.provider)
            if model and model.scoped_writing:
                self.document_plan = self.manual_plan(context)
        self.form = context if context and context.get("mode") in ("form", "working") else None
        if self.form:
            # Incomplete structured results never become chat text or editable suggestions.
            emit = self.emit
            async def progress(event, value) -> None:
                if event == "done" and self.form and self.form["mode"] == "working" and value["status"] == "completed":
                    value = dict(value, documentProposal=self.form["_ticket"].get("target"))
                if event != "delta":
                    await emit(event, value)
            self.emit = progress

    def manual_plan(self, context):
        from .onedit.context import REPORT_STYLE
        proof = context.get("writing") or {}
        if proof.get("kind") in ("draft", "reference"):
            from .writing import PAIR, GUIDE
            name, prefix = ("pair", PAIR) if proof["kind"] == "draft" else ("reference", GUIDE)
            # Keep the server-bound file identifiers and role restrictions intact.
            if name in self.config and context["guide"].startswith(prefix + "\n"):
                context["guide"] = self.config[name] + context["guide"][len(prefix):]
        if proof.get("submissions") or proof.get("kind") == "draft":
            if proof.get("submissions") and "weekly" in self.config:
                context["guide"] = self.config["weekly"]
                proof["deliveredSha256"] = digest(context["guide"].encode())
            return None  # compilation and skill extraction have their own contracts
        if not proof and context.get("style") != REPORT_STYLE:
            return None
        if stages.local_edit(self.row["question"]):
            context["guide"] = self.config.get("revision_guide", REVISION) + ("\n" + context["guide"] if proof.get("kind") == "reference" else "")
            if proof:
                proof.update(singlePass=True, delivery="revision", deliveredSha256=digest(context["guide"].encode()))
            return None
        if proof.get("kind") == "builtin":
            item = next(i for i in catalog() if i["key"] == proof["key"] and i["sha256"] == proof["sha256"])
        elif proof.get("kind") == "reference":
            item = dict(key="reference", title="사용자가 지정한 문서")
        else:
            item = dict(key="public-report", title="공공보고서")
        plan = stages.plan(item, context.get("guide", REPORT), system_draft=self.system_draft,
                           config=self.config)
        if proof:
            plan.record(proof)
        context["guide"] = plan.content
        return plan

    def view(self):
        start = time.monotonic()
        if self.limit:
            if self.limit.mode == "files" and not getattr(self.store, "branch_files", ()):
                raise PermissionError("conflicting_source_scope")
            doc = getattr(self.params, "onedit", None)
            if (self.params.web or (doc and doc.get("mode") not in ("file", "compose"))
                    or (self.limit.mode != "conversation" and (self.params.target or
                        (doc and doc.get("writing") and doc["writing"].get("kind") != "builtin")))):
                raise PermissionError("conflicting_source_scope")
        frames = super().view()
        scope = getattr(self.store, "references", None)
        if (self.light_menu and scope and not (scope.history or scope.documents or scope.linked)
                and not self.params.target and not getattr(self.params, "onedit", None)):
            from .reference_scope import defer_attachments
            self.deferred_files = defer_attachments(frames)
        from .packing import paired_changes
        paired_changes(frames[-1].records)
        context = getattr(self.params, "onedit", None)
        if context:
            # One turn only, before the existing budget fit. Never replay selection handles.
            from .onedit.context import document_frame
            frames[-1] = document_frame(frames[-1], context, config=self.config, lookup=bool(self.writing and self.writing.methods))
        if self.writing and not context:
            self.writing.annotate(frames)
        self.context_seconds += time.monotonic() - start
        return frames

    def request_tools(self, items, *, final=False):
        if final and self.access.tool_menu:
            return []
        # Local evidence can precede a web search, never the reverse.
        if self.access.public_only:
            return [search_web.TOOL] if self.access.gateway else []
        menu = self.tools
        from .reference_scope import self_contained
        if (not self.evidence.lookup_store and self.local_collections_only
                and self_contained(self.store, self.params, items)):
            menu = [t for t in menu if t.get("name") not in {"search", "search_in", "read", "related"}]
        if self.access.live_connection:
            menu = [tool for tool in menu if tool.get("name") != "search_web" and tool.get("type") != "web_search"]
        reading = getattr(self.evidence, "reading", None)
        if reading and reading.docs and not reading.summary():
            menu = [dict(tool, description=tool["description"].replace(_UNREAD, _COMPLETE))
                    if tool.get("name") == "read" else tool for tool in menu]
        if self.writing and self.writing.delivered:
            menu = self.writing.remaining(menu)
        if self.access.tool_menu:
            # A late menu request can use the same single setup allowance as an early one.
            if reading is None and items:
                reading = Reading(items[-1], self.evidence.readable_files)
            menu = self.access.tool_menu.select(menu, unread=self.deferred_files or bool(reading and reading.summary()),
                                                last=self.tool_round >= 3 and bool(self.setup_rounds))
        return menu

    def setup_only(self, calls):
        menu = self.access.tool_menu
        return bool(menu and menu.enabled_this_round and all(c["name"] == "request_tools" for c in calls))

    def release_tool_space(self, call, value, available):
        # Only an intact result issued by this lookup triggers remaining().
        # A discarded result must leave the original menu and budget intact.
        if (self.menu_saving and self.writing and call.get("name") == "writing_method"
                and value.get("output") in self.writing.returned
                and limits(value) + 1 <= available + self.menu_saving):
            saving, self.menu_saving = self.menu_saving, 0
            self.overhead -= saving
            return saving
        return 0

    def author_plan(self, items):
        if self.writing:
            delivered = self.writing.deliveries(items)
            if len(delivered) == 1:
                proof = next(iter(delivered.values()))
                if proof.get("delivery") == "document":
                    return self.writing.plans.get(proof["key"])
        return self.document_plan

    async def measure(self, items, caps, bound, *, formatting=False):
        if formatting and (self.managed or getattr(self.store, "document_editor", None)):
            # The per-turn adapter copy keeps author-only additions out of editing.
            self.provider.instructions = self.common_guide
        elif self.conditional_citations:
            guide = self.common_guide if self.evidence.refs else self.base_guide
            self.provider.instructions = guide + self.instruction_suffix
        if caps.exact_count:
            return await super().measure(items, caps, bound)
        media = [p for item in items if isinstance(item.get("content"), list)
                 for p in item["content"] if p.get("type") in {"input_image", "input_file"}]
        if not media:
            return await super().measure(items, caps, bound)
        estimate = getattr(self.provider, "media_input_estimate", None)
        if (not callable(estimate) or not getattr(self.provider, "native_media", False)
                or any(p["type"] != "input_image" for p in media)):
            raise MediaCountError(MediaCountError.code)
        with self.store.db() as db:
            self.guard(db)
        result = await asyncio.to_thread(estimate, items)
        text_floor = limits(items) - sum(limits(p) for p in media)
        if (not isinstance(result, tuple) or len(result) != 2 or type(result[0]) is not int
                or type(result[1]) is not int or result[1] != len(media) or result[0] <= text_floor):
            raise MediaCountError(MediaCountError.code)
        self.receipts.append(dict(operation="media_token_estimate", images=result[1],
                                  estimated_item_tokens=result[0], wire_bytes=limits(items)))
        return result[0] + self.overhead

    async def attempt(self, items, final, cap, count, **options):
        if not self.access.private_input:
            self.access.private_input = len(items) != 1 or items[0] != dict(
                role="user", content=[dict(type="input_text", text=self.row["question"])])
        # Only a delivered, single document method can start a draft. A string
        # from a file, a previous turn or a discarded tool result cannot.
        if self.writing and self.writing.returned:
            self.writing.observe(items)
            # Restore the model's authoring guide only after an intact tool result.
            # Subsequent evidence lookups during this draft must keep that guide.
            if self.original_author_guide and self.writing.delivered:
                self.provider.instructions = self.original_author_guide
                self.conditional_citations = False
        manual = (getattr(self.params, "onedit", None) or {}).get("writing")
        if manual and manual.get("submissions") and self.weekly_excerpts is None:
            # Measure only the packed first request, not the initial extractor
            # output. A later read is neither required nor credited here.
            from .onedit.weekly import excerpted_submissions
            self.weekly_excerpts = excerpted_submissions(items, manual["submissions"])
        plan = self.author_plan(items)
        if plan and not self.drafting:
            await self.emit("phase", "policy_content")
        self.drafting = bool(plan)
        self.active_plan = plan
        if plan:
            # Keep the admitted sources for the finisher, including later reads.
            self.author_input = list(items)
        if self.form and self.form.get("_pages"):
            for item in items:
                if item.get("type") == "function_call_output":
                    self.form["_known"].update(self.form["_pages"].pop(item["output"], ()))
        result = await self._attempt(items, final, cap, count, **options)
        if self.native_web and any(x["type"] == "web_search_call" for x in result["output"]):
            # Native web output must never trigger a read of local data in
            # the same turn, even if both requests arrive in one response.
            self.access.public_only = True
        # Only a clean, fully accounted stop after a completed tool exchange.
        # No partial stream or speculative retries. A native stop with an
        # empty body can repeat on this route even without the tool schema.
        if (not final or self.params.web or self.answer or any(options.values())
                or result.get("status") != "completed" or result.get("output") != []
                or result.get("finish_reason") != "stop" or result.get("discarded_tool_markup")
                or items[-1].get("type") != "function_call_output"
                or self.receipts[-1]["first_delta_seconds"] is not None):
            return result
        profile = getattr(self.provider, "profile", None)
        if (profile is None or getattr(profile, "model", None) != "thinkingmachines/inkling-2-small"
                or profile.platform != "OpenRouter" or profile.route != "primeintellect/fp4"
                or result.get("model") not in {profile.model, profile.version}
                or str(result.get("provider")).casefold() != "primeintellect"):
            return result
        usage = result.get("usage") or {}
        used, out = usage.get("input_tokens"), usage.get("output_tokens")
        if (type(used) is not int or used <= 0 or type(out) is not int or not 0 <= out < cap
                or usage.get("total_tokens") != used + out
                or max(count, used) + cap > min(self.remaining, self.provider.capabilities.window)
                or time.monotonic() + max(5, self.receipts[-1]["seconds"]) >= self.deadline):
            return result
        recovery = _completed_lookup(items)
        if recovery is None:
            return result
        size = await self.measure(recovery, self.provider.capabilities, self.remaining)
        if (size + cap > min(self.remaining, self.provider.capabilities.window)
                or time.monotonic() + 5 >= self.deadline):
            return result
        self.receipts.append(dict(operation="empty_stop_recovery", original_status="empty_body",
                                  tool_results_as_reference=True, tools_enabled=False, output_cap=cap))
        await self.emit("retry", "")
        terminal = await self._attempt(recovery, True, cap, size, omit_tools=True)
        return terminal | {"recovery_exhausted": True}

    async def _attempt(self, *args, buffer=False, **kwargs):
        # Do not concatenate the private working draft and the formatted answer in SSE.
        if not (self.drafting or buffer):
            return await super().attempt(*args, **kwargs)
        send = self.emit
        async def progress(event, data) -> None:
            if event != "delta":
                await send(event, data)
        self.emit = progress
        try:
            return await super().attempt(*args, **kwargs)
        finally:
            self.emit = send

    def save(self, kind, items):
        if kind == "input" and items:
            self.evidence.reading = Reading(items[-1], self.evidence.readable_files)
        if kind == "tool" and items:
            self.access.accept_result(items[0])
        if kind == "input" and items and getattr(self.store, "common", False):
            from .recall import receipt
            self.context_refs = receipt(items[-1])
        if self.drafting and kind == "output" and not any(x.get("type") == "function_call" for x in items):
            # Do not replay an intermediate assistant version or its opaque
            # reasoning. The visible draft has a separate, owner-bound item.
            return
        super().save(kind, items)

    async def _format_with_recovery(self, items, cap, size, window, info):
        try:
            return await self._attempt(items, True, cap, size, omit_tools=True, buffer=True, formatting=True)
        except ProviderProblem as exc:
            # Only transport/service failures qualify. No new search, draft,
            # provider or quality review. An interrupted response may be billed.
            transient = (exc.code in {"provider_rate_limit", "provider_stream_error", "incomplete_provider_stream"}
                         or (exc.code == "provider_network_or_status" and
                             (exc.http_status is None or exc.http_status == 408 or exc.http_status >= 500)))
            if not transient:
                raise
            if exc.code != "provider_rate_limit":
                self.remaining -= size + cap
            delay = exc.retry_after if exc.retry_after is not None else (10 if exc.code == "provider_rate_limit" else 3)
            if (size + cap > min(self.remaining, window) or
                    time.monotonic() + delay + 5 >= self.deadline or
                    (self.timer and self.timer.expired())):
                raise
            info["retryError"] = exc.code
            if exc.http_status is not None:
                info["retryHttpStatus"] = exc.http_status
            info["retryDelaySeconds"] = round(delay, 3)
            self.answer = ""
            await self.emit("phase", "policy_format_retry")
            await asyncio.sleep(delay)
            return await self._attempt(items, True, cap, size, omit_tools=True, buffer=True, formatting=True)

    async def execute(self):
        self.setup_seconds = time.monotonic() - self.started_at
        await super().execute()
        if not self.drafting or not self.active_plan or self.status != "completed":
            return
        self.drafting = False
        draft = self.answer
        self.answer = ""
        self.status, self.error = "incomplete", "policy_format_unavailable"
        info: dict = dict(operation="policy_format", draftSha256=digest(draft.encode()),
                    draftChars=len(draft), result="not_started")
        self.receipts.append(info)
        self.save("initial_draft", [dict(text=draft)])
        editor = getattr(self.store, "document_editor", None)
        if editor is None:  # Single-provider applications with no separate editor binding.
            return await self._edit_document(draft, info)
        from .core.gemma import GemmaEditor
        info.update(editor=GemmaEditor.profile.model, route=GemmaEditor.profile.route)
        if not editor:
            self.error = "document_editor_unavailable"
            info["result"] = "unavailable"
            return
        author, overhead = self.provider, self.overhead
        self.provider = copy(editor)
        self.provider.instructions = self.common_guide
        self.overhead = 2048 + limits(self.common_guide)
        try:
            health = getattr(self.store, "model_health", None)
            if health and (reason := health.pause_reason(editor.key)):
                self.error = reason
                info["result"] = "paused"
                return
            await self._edit_document(draft, info, isolated=True)
        except ProviderProblem:
            self.failed_provider_key = editor.key
            raise
        finally:
            self.provider, self.overhead = author, overhead

    async def _edit_document(self, draft, info, *, isolated=False):
        items = self.active_plan.compose(self.author_input, self.row["question"], draft, info,
                                         isolated=isolated)
        caps, _, _ = policy(self.provider)
        cap = caps.output
        available = min(self.remaining, caps.window) - cap
        now = time.monotonic()
        if available <= 0 or now >= self.deadline:
            self.error = "token_budget" if available <= 0 else "time_budget"
            info["result"] = "budget"
            return
        format_started = None
        try:
            size = await self.measure(items, caps, available, formatting=True)
            if size > available:
                self.error = "token_budget"
                info["result"] = "budget"
                return
            # A long first pass can consume nearly the full turn. Reserve at
            # most one normal window for the already selected, tool-free pass.
            # The same time/token budget also bounds any technical recovery.
            now = time.monotonic()
            if now >= self.deadline or (self.timer and self.timer.expired()):
                self.error = "time_budget"
                info["result"] = "budget"
                return
            extra = min(now + engine.TURN_SECONDS, self.started + 2 * engine.TURN_SECONDS) - self.deadline
            if extra > 0 and self.timer and (scheduled := self.timer.when()) is not None:
                self.timer.reschedule(scheduled + extra)
                self.deadline += extra
                info["format_extension_ms"] = round(extra * 1000)
            await self.emit("phase", "policy_format")
            self.answer = ""
            format_started = time.monotonic()
            result = await self._format_with_recovery(items, cap, size, caps.window, info)
            # At most one recovery in this stage, including a measured length exit.
            retry = None if "retryError" in info else self.length_retry(result, cap, items, False, caps.window)
            if retry:
                self.save("incomplete_output", result["output"])
                larger, size = retry
                self.receipts.append(dict(operation="output_recovery", previous_cap=cap,
                                          next_cap=larger, finish_only=True, partial_chars=len(self.answer)))
                self.answer = ""
                result = await self._attempt(items, True, larger, size, omit_tools=True, buffer=True, formatting=True)
            output = result["output"]
            if (result.get("status") != "completed" or not self.answer.strip()
                    or not any(x["type"] == "message" for x in output)
                    or any(x["type"] not in {"message", "reasoning", "lab_reasoning"} for x in output)):
                self.save("incomplete_output", output)
                info["result"] = "incomplete"
                if result.get("status") != "completed":
                    reason = (result.get("incomplete_details") or {}).get("reason")
                    self.error = (reason if isinstance(reason, str) and reason.isidentifier()
                                  and len(reason) < 64 else "provider_incomplete")
                elif any(x["type"] == "function_call" for x in output):
                    self.error = "unexpected_tool_call"
                else:
                    self.error = "empty_body"
                return
            if not stages.delivered_document(self.answer):
                info["result"] = "no_document"
                self.error = "empty_body"
                return
            self.save("output", output)
            info.update(result="completed", finalChars=len(self.answer), finalSha256=digest(self.answer.encode()))
            self.status, self.error = "completed", None
            await self.emit("delta", self.answer)
        except ProviderProblem as exc:
            if exc.http_status is not None:
                info["httpStatus"] = exc.http_status
            raise
        finally:
            if format_started is not None:
                info["seconds"] = round(time.monotonic() - format_started, 3)
            if self.status != "completed":
                self.answer = ""
                if info["result"] == "not_started":
                    info["result"] = "interrupted"

    def guard(self, db):
        super().guard(db)
        if self.active_plan and db.execute(
                "SELECT 1 FROM run_leases WHERE turn=? AND cancelled=1", (self.turn,)).fetchone():
            raise PermissionError("stopped")
        if getattr(self.store, "common", False):
            from .file_access import check_run
            check_run(db, self)
        if (hasattr(self.store, "memory_at_start")
                and self.store.memory_at_start != memory.revision(db, self.owner)):
            raise PermissionError("memory_changed")
        if hasattr(self.store, "manual_revision"):
            revision = memory.manual_revision(db, self.owner)
            if revision != self.store.manual_revision:
                used = self.evidence.used_memories.copy()
                if used and not used.issubset(m["id"] for m in self.evidence.memory_rows(db)):
                    raise PermissionError("memory_changed")
        context = getattr(self.params, "onedit", None)
        if self.form or (context and "_check_selection" in context):
            from fastapi import HTTPException
            from .onedit import checkpoints
            try:
                if self.form:
                    checkpoints.guard(db, self.form["_session"])
                elif context is not None:
                    context["_check_selection"](db)
                else:
                    raise PermissionError("editor_changed")
            except HTTPException:
                raise PermissionError("editor_changed") from None
        if hasattr(self.store, "correction_at_start"):
            from .decisions import correction
            if self.store.correction_at_start != correction(db, self.owner, self.store.search_spaces):
                raise PermissionError("decision_changed")
        if self.form and self.form['mode']=='working':
            from .onedit.policy import ms
            s, ticket = self.form['_session'], self.form['_ticket']
            if (ticket is not s.edit or ticket['turn']!=self.turn or ticket['binding']!=s.current
                    or min(ticket['expiresAt'],s.expires)<=ms()):
                raise PermissionError("editor_changed")
        elif self.form:
            from .onedit.policy import ms
            s, scan = self.form["_session"], self.form["_scan"]
            if (s.form is not scan or scan.turn != self.turn or scan.bound != s.current
                    or min(s.expires, scan.expires) <= ms()):
                raise PermissionError("form_stale")
        # Revalidate before sending a follow-up and before publishing a citation.
        for ref in self.evidence.refs:
            if ref["source"].startswith("G."):
                # No network inside a write transaction or on unrelated later turns.
                # An explicit read/citation re-resolves the exact live version.
                name = ref["source"].split(".", 2)[1]
                live = next((s for s in self.evidence.skills if s.name == name and
                             getattr(s, "on_demand", False)), None)
                if live and live.enabled(self.evidence.scope):
                    continue
                try:
                    self.evidence._lookup(ref["source"])
                except (OSError, RuntimeError, ValueError, TypeError):
                    raise PermissionError("source_changed") from None

    def commit(self, db):
        if self.form and self.form["mode"]=="working" and self.status=="completed" and hasattr(db,"before_commit"):
            from .onedit.transient import working_result
            working_result(db,self.form["_session"])
        if getattr(self.store,"common",False) and self.receipts and (
                not self.evidence.personal or not self.evidence.history or not self.store.auto_memory
                or self.params.web or self.access.public_only or not self.store.auto_tools
                or self.store.explicit_target):
            self.receipts[-1]["learningOff"] = True
        if self.row["workspace"] and self.receipts:
            self.receipts[-1]["workspaceNoteUsed"] = self.evidence.used_workspace_note
        if getattr(self, "context_refs", None) and self.receipts:
            self.receipts[-1]["contextReferences"] = self.context_refs
        reading = getattr(self.evidence, "reading", None)
        if reading and self.receipts and (missing := reading.summary()):
            self.receipts[-1]["attachmentGaps"] = missing
        if self.receipts and getattr(self.store, "editor_origins", None):
            self.receipts[-1]["documentOrigins"] = sorted(self.store.editor_origins)
        from .shared import inherit_turn
        inherit_turn(db, self)
        memory.commit(self, db)
        if getattr(self.store, "common",False) and self.store.auto_memory:
            from .daily import enqueue
            enqueue(db, self)

    async def finish(self):
        post_start = time.monotonic()
        if self.receipts:
            if self.evidence.attachments_only:
                self.receipts[-1]["currentOnly"] = True
            elif self.limit:
                self.receipts[-1]["sourceLimit"] = self.limit.mode
            self.receipts[-1].update(getattr(self.evidence, "recall_timings", {}))
            self.receipts[-1]["setupSeconds"] = round(getattr(self, "setup_seconds", 0.), 4)
            self.receipts[-1]["contextSeconds"] = round(self.context_seconds, 3)
            self.receipts[-1]["toolSeconds"] = round(self.tool_seconds, 3)
            self.receipts[-1]["generationSeconds"] = round(time.monotonic()-self.started_at, 3)
        for receipt in self.receipts:
            if receipt.get("operation") == "policy_format":
                if receipt.get("result") != "completed":
                    receipt["error"] = "cancelled" if self.status == "cancelled" else self.error or "policy_format_unavailable"
                elif receipt.get("onePage"):
                    self.receipts[-1]["onePage"] = True
        if self.drafting or (self.status == "cancelled" and any(
                r.get("operation") == "policy_format" for r in self.receipts)):
            # Neither buffered pass has been accepted as a visible answer.
            self.answer = ""
        # Keep the explicit one-turn display choice with the existing receipt,
        # never in the model history, memory or a preference for the next turn.
        context = getattr(self.params, "onedit", None)
        mode = getattr(self.params, "writing_mode", None)
        document = context.get("mode") if context else None
        retry_document = document in ("ask", "edit", "working", "compose")
        if retry_document or mode:
            # Also keep the user's choice on timeout before the first response.
            # Never replay an editor pin, approval or session.
            if not self.receipts:
                self.receipts.append(dict(operation="request_options"))
            receipt = self.receipts[-1]
            if retry_document:
                receipt["documentMode"] = document
                if context and context.get("_memoProofs"):
                    receipt["memoReview"] = {"targets": context["_memoProofs"],
                                             "until": int(time.time()*1000) + 900000}
                if document == "working" and context:
                    receipt["documentStart"] = {k: v["start"] for k, v in context["data"]["scope"].items()}
            if mode:
                receipt["writingMode"] = mode
            if document == "compose" and context is not None:
                from .onedit.context import REPORT_STYLE
                if context.get("style") == REPORT_STYLE:
                    receipt["presentation"] = REPORT_STYLE
                if "writing" in context:
                    # A requested method is not proof of a successful delivery.
                    field = "writingSkill" if self.status == "completed" else "requestedWriting"
                    receipt[field] = context["writing"]
                    if self.weekly_excerpts:
                        receipt[field] = dict(receipt[field], initialExcerpts=self.weekly_excerpts)
        if self.status == "completed" and self.receipts and self.writing:
            self.writing.record(self.receipts, self.answer)
        if self.form:
            from .onedit.form_skill import finalize
            if self.status == "completed":
                if self.form['mode']=='working':
                    from .onedit.working import finish
                    result = finish(self.form,self.answer,self.row["question"])
                else:
                    result = finalize(self.form, self.turn, self.answer, self.evidence.refs)
                if not isinstance(result, str):
                    result = ""
                    self.status = "incomplete"
                    self.error = "editor_unknown_target" if self.form['mode']=='working' else "form_invalid_answer"
                self.answer = result or ""
            else:
                self.answer = ""
        if self.receipts:
            self.receipts[-1]["postSeconds"] = round(time.monotonic()-post_start, 3)
        await super().finish()


async def generate(store, owner, turn, params, provider, emit, *, skills=()):
    """In-process entry. Source discovery needs no separate model call."""
    factory = partial(Run, skills=registered(skills))
    with nemotron.selected():
        await engine.generate(store, owner, turn, params, provider, emit, run_factory=factory)
