"""Galpi uses the existing single-model loop, with a joint source lookup."""

import asyncio
import json
import time
from copy import copy
from functools import cached_property, partial
from typing import cast

from galpi.core import engine, nemotron, tools
from galpi.core.context import BOUNDARY
from galpi.backend.request_models import input_limit
from galpi.backend.embeddings import EmbeddingError
from galpi.backend.store import digest, dump
from galpi.backend.runtime import (solar_nullable_search_source, limits,
                              DENSE_SEARCH_SECONDS, LEXICAL_SEARCH_SECONDS)
from .models import SOLAR, Model, features
from . import collection_plan, search_web
from .connector_auto import TOOLS as PUBLIC_TOOLS
from .tool_menu import ToolMenu, menu_reserve
from .turn_tools import SEARCH_DESCRIPTION, UNREAD, menu as menu, prepare_tools
from .backend.edit_guidance import COMMON_INSTRUCTIONS
from . import instruction_settings
from . import personal as memory
from .continuity import fit
from .skills import active, registered
from .packing import refill, select_passages
from .reading import Reading
from .sources import Library
from .writing.lookup import Lookup, check_selection
from .writing import stages, catalog, speech
from .writing.editor import edit_draft
from .writing.profiles import REPORT, REVISION, draft_key, author_guide


_COMPLETE = (" All extracted text blocks of the current attachments are already present. "
             "Use the supplied passages and their refs directly.")


def _complete_dialogue(store, items, *, allow_tools=False):
    """Verify the entire branch is still visible, even after a tool lookup."""
    from .core.solar_stream import clean_tool_text
    scope = getattr(store, "references", None)
    if allow_tools and scope:
        # Tool calls append their own items without replacing prior turns.
        # Never truncate a later user message or treat compacted history as intact.
        end = 2 * len(store.rows) + 1
        tail = items[end:]
        if tail and (tail[-1].get("type") != "function_call_output"
                     or any(t.get("role") not in (None, "assistant") for t in tail)):
            return False
        items = items[:end]
    if (not scope or scope.documents or scope.history or scope.linked or store.files
            or not store.rows or len(items) != 2 * len(store.rows) + 1 or items[-1].get("role") != "user"):
        return False
    for row, question, answer in zip(store.rows, items[:-1:2], items[1::2], strict=True):
        if (row["access"] not in ("raw", "shared") or json.loads(row["refs"])
                or question.get("role") != "user" or question["content"][-1]["text"] != row["question"]
                or answer.get("role") != "assistant" or not row["answer"] or answer["content"] != row["answer"]
                or clean_tool_text(row["answer"])[1]):
            return False
    return True


def _solar_skill_tools(menu, *, complete, delivered, selected_last=False):
    # A shared skill's materials are not in the recipient's file search. Keep
    # each description within the original menu's byte allowance.
    if delivered:
        hint = "스킬 지침과 참고 구간은 이미 제공됐습니다. 별도 근거가 필요할 때만 일반 자료를 검색하세요. "
    else:
        hint = "스킬 지식과 서식은 writing_method로 조회하세요. 별도 근거가 필요할 때만 일반 자료를 검색하세요. "
    result = []
    for tool in menu:
        name = tool.get("name")
        if complete and name in {"search", "search_in", "read", "related"}:
            # The sole collection is the current dialogue, already included
            # verbatim. Skill materials remain available via writing_method.
            continue
        if name == "search":
            tool = dict(tool, description=hint + tool["description"].removeprefix(SEARCH_DESCRIPTION))
        elif name == "search_in":
            tool = dict(tool, description="일반 자료 한 곳 검색. outline은 목차·판본. 빈 검색어로 대화나 목차를 나열합니다.")
        if name == "writing_method":
            if complete and selected_last:
                # The omitted reader more than covers this location hint.
                tool = dict(tool, description="지정한 수정 원문은 바로 앞 assistant 메시지 전문입니다. "
                            "그 문안에서 요청한 곳만 수정하세요. " + tool["description"])
            result.insert(0, tool)
        else:
            result.append(tool)
    return result


class Access(tools.Access):
    public_only = False
    gateway = False
    writing: Lookup | None = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tool_menu: ToolMenu | None = None
        self.public_call = None
        self.public_lookup = getattr(self.evidence.store, "public_lookup", None)
        self.changes = []
        self.known_reads = {}
        self.embedding_failed = False
        self.pending_read = None
        self.live_connection = None
        self.live_reads = set()
        self.private_input = False
        self.local_lookup = False
        self.collection_choices = None
        self.works_plan = None
        self.pending_works = None
        self.works_enabled = False
        self.collection_enabled = False
        self.pending_plan = None
        self.plan = None

    def accept_result(self, item):
        # Called after both tool and aggregate wire limits. Never claim that
        # rejected output, a preview, or a result from another turn was seen.
        result = json.loads(item["output"])
        if self.public_lookup:
            self.public_lookup.accept(self, result)
        if self.pending_works is not None:
            draft, expected_result = self.pending_works
            if result == expected_result:
                self.works_plan = draft
            self.pending_works = None
        if self.pending_plan is not None:
            plan, expected = self.pending_plan
            if result == expected:
                self.plan = plan
            self.pending_plan = None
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
        if name in PUBLIC_TOOLS:
            if (not self.public_lookup or self.live_connection or self.params.web
                    or self.public_only and not self.public_lookup.hits):
                raise PermissionError
            self.public_call = name
            return await self.public_lookup.execute(self, name, args)
        if self.public_lookup and self.public_lookup.hits:
            raise PermissionError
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
                    enabled = self.tool_menu.enable(args)
                    if (enabled["group"] == "memory" and getattr(self.evidence.store, "common", False)
                            and not self.live_connection and self.evidence.personal):
                        self.local_lookup = True
                        if getattr(self.evidence.store, "retry_change", False):
                            return dict(enabled, next="기존 요청의 처리 결과가 확인됐습니다.",
                                        **memory.change_status(self.evidence.store))
                        enabled["next"] = "현재 대화의 발언과 장기 기억은 별개입니다. 저장·수정·삭제는 personal_memory 실행이 필요합니다."
                        enabled["현재 조회 가능한 장기 기억 수"] = len(self.evidence.memory_rows(db))
                return enabled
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
        if name == "prepare_works":
            if (not self.works_enabled or self.works_plan or self.pending_works or time.monotonic() >= self.until
                    or args.get("feature") not in getattr(self.evidence.store, "works_offers", ())
                    or set(args) - {"feature","title","body","target","day","start","end"}
                    or any(not isinstance(v,str) or len(v)> (50000 if k=="body" else 500) for k,v in args.items())):
                raise PermissionError
            reply = {"status":"confirmation_required", "message":"네이버웍스 확인 화면을 준비했습니다. 조회·실행 전입니다."}
            self.pending_works = dict(args), reply
            return reply
        if name == "prepare_collection":
            if not self.collection_enabled or self.collection_choices is None or self.plan or time.monotonic() >= self.until:
                raise PermissionError
            store = self.evidence.store
            retry = self.params.retry_of
            prior = self.collection_choices.resolve(args)
            plan = collection_plan.prepare(args, self.row, None if retry else prior, prior if retry else None)
            with store.db() as db:
                self.guard(db)
                started = prior and plan["requestId"] == prior["requestId"] and db.execute(
                    "SELECT 1 FROM hwpx_collections WHERE manager=? AND request_id=?",
                    (self.evidence.owner.removeprefix("@account-"), prior["requestId"]),
                ).fetchone()
            if started:
                plan = dict(prior)
                if not retry:
                    plan.pop("view", None)
                    if args.get("view","board") != "board":
                        plan["view"] = args["view"]
            result = collection_plan.handoff(plan, bool(started))
            self.pending_plan = plan, result
            return result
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
            return await asyncio.to_thread(self.writing.read, args)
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
                    "characters) or a passage ref at start=1,count=1. For file blocks use the "
                    "file source D..., start from 1, count 1..30."}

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
                        "hint": "For one file copy its source D..., not a passage ref. For a whole "
                        "collection use JSON null, not the string 'null'. Read a known memory ID."}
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


_DELETION_STATUS = "\n갈피 서버 처리 결과 · 직전 요청의 기억 삭제 완료. 해당 변경 건에 한정한 기록이며 전체 기억 목록은 아님."


class Run(engine.Run):
    access: Access
    writing: Lookup | None
    evidence: Library
    managed: bool
    config: dict[str, str]
    error: str | None
    failed_provider_key: str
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

    def _prepare_tools(self, web, personal, collections):
        # engine.Run has opened the admitted view. Pin instructions for this turn only.
        model = features(self.store, self.provider)
        guide = getattr(self.provider, "instructions", None)
        self.instruction_suffix = getattr(self.provider, "instruction_suffix", "")
        self.managed = bool(model and model.compact_first and guide == COMMON_INSTRUCTIONS + self.instruction_suffix)
        self.config = instruction_settings.load(self.store)[0] if self.managed else {}
        prepared = prepare_tools(store=self.store, owner=self.owner, row=self.row, params=self.params,
                                 evidence=self.evidence, model=model, config=self.config, limit=self.limit,
                                 web=web, personal=personal, collections=collections)
        self.writing = prepared.writing
        self.collection_choices = prepared.choices
        self.light_menu = prepared.light
        self.custom_sources = prepared.custom_sources
        self.local_collections_only = prepared.local_only
        self.only_conversations = prepared.conversations_only
        self.native_web = prepared.native_web
        return prepared.tools

    def __init__(self, *args, skills=()):
        self.wording_guide = ""
        self.dialogue_guide = ""
        self.conditional_citations = False
        self.original_author_guide = None
        self.deferred_files = False
        self.menu_saving = 0
        self.drafting = False
        self.active_plan = None
        self.document_plan = None
        self.author_input = []
        self.started_at = time.monotonic()
        self.context_seconds = 0.0
        self.weekly_excerpts = None
        self.source_comparison = None
        self.memory_refs = []

        super().__init__(*args, sources=partial(Library, skills=skills), menu=self._prepare_tools, access=Access)
        context = getattr(self.params, "onedit", None)
        self._prepare_guidance(context)
        self._configure_access()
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
        transcript = getattr(self.store, "private_transcript", False)
        if not transcript and getattr(self.store, "common", False) and not getattr(self.store, "studio", False):
            from .partial import stream
            self.emit = stream(self)
        if self.form or (context and context.get("_autoSelection")):
            # Incomplete structured results never become chat text or editable suggestions.
            emit = self.emit
            async def progress(event, value) -> None:
                if event == "done" and self.form and self.form["mode"] == "working" and value["status"] == "completed":
                    value = dict(value, documentProposal=self.form["_ticket"].get("target"))
                if event != "delta":
                    await emit(event, value)
            self.emit = progress
        if transcript:
            from .clovanote_source import committed_stream
            self.emit = committed_stream(self)

    def _prepare_guidance(self, context):
        profile = features(self.store, self.provider)
        guide = getattr(self.provider, "instructions", None)
        automatic = (getattr(self.store, "auto_tools", False)
                     and getattr(self.params, "writing_mode", None) in ("auto", "off")
                     and not (context or {}).get("writing"))
        managed = self.managed
        self.system_draft = bool(managed and (self.writing or (context or {}).get("mode") == "compose"))
        config = self.config or instruction_settings.DEFAULTS
        self.base_guide = config["base"]
        self.common_guide = self.base_guide + "\n" + config["citation"]
        self.defer_author_defaults = False
        general = bool(managed and automatic and self.light_menu and not context and not self.limit)
        self.evidence.system_status = general
        if self.evidence.system_status and getattr(self.store, "memory_event", None):
            self.overhead += limits(_DELETION_STATUS)
        if managed:
            model_id = cast(Model, profile).id
            extra = config[model_id]
            self.defer_author_defaults = general and extra == instruction_settings.DEFAULTS[model_id]
            self.instruction_suffix = "\n" + extra if extra else ""
        compact = profile and profile.compact_first and guide and automatic and (self.light_menu or self.limit)
        if managed or compact:
            self.provider = copy(self.provider)
            if not managed:
                self.original_author_guide = guide
            self.provider.instructions = self.common_guide + self.instruction_suffix
            self.overhead += limits(self.provider.instructions) - limits(guide)
            self.conditional_citations = self.light_menu
            if general and config["wording"]:
                self.wording_guide = "\n" + config["wording"]
                self.overhead += limits(self.wording_guide)
            if general and getattr(self.store, "rows", ()) and config["dialogue"]:
                self.dialogue_guide = "\n" + config["dialogue"]
                self.overhead += limits(self.dialogue_guide)
        writing = self.writing
        if writing:
            writing.system_draft = self.system_draft
            if self.system_draft and writing.methods:
                if "press-release" in writing.methods:
                    press = writing.methods["press-release"]
                    size = limits(config.get("draft_press-release", author_guide(press))) + limits(config.get("format_press-release", press["principles"]))
                    writing.reserve = max(writing.reserve, 1024 + size)
                for key in [*(draft_key(k) for k in writing.methods), "revision_guide"]:
                    if key in config:
                        writing.reserve = max(writing.reserve, 1024 + limits(config[key]))

    def _configure_access(self):
        self.access.writing = self.writing
        self.access.collection_choices = self.collection_choices
        self.access.works_enabled = any(t.get("name") == "prepare_works" for t in self.tools)
        self.access.collection_enabled = any(t.get("name") == "prepare_collection" for t in self.tools)
        self.access.gateway = search_web.TOOL in self.tools
        if self.light_menu:
            self.access.tool_menu = ToolMenu(custom_sources=self.custom_sources, config=self.config,
                                             compact=bool(self.evidence.lookup_store))
            if getattr(self.params, "web_first", False):
                self.access.tool_menu.opened.add("web")
        if self.writing and self.writing.methods:
            # The full menu and the retrieved guide never travel together. The
            # largest follow-up menu still lists every method (revision only).
            # Keep policy validation inside execute(), where failures are finalized.
            capabilities = getattr(self.provider, "capabilities", None)
            if not getattr(capabilities, "exact_count", False):
                followup = self.writing.remaining(self.tools)
                self.menu_saving = max(0, limits(self.tools) - limits(followup))
            self.tool_reserve = max(0, self.writing.reserve - self.menu_saving)

    def _tool_settings(self):
        super()._tool_settings()
        if self.light_menu:
            self.overhead += menu_reserve(self.config)

    def drop_optional_tools(self):
        if (not self.access.works_enabled and not self.access.collection_enabled and not (self.writing and self.writing.methods)
                and not any(t.get("name") in PUBLIC_TOOLS for t in self.tools)):
            return False
        self.access.works_enabled = False
        self.access.collection_enabled = False
        self.menu_saving = 0
        if self.writing:
            self.writing.failed = True
            self.writing.methods.clear()
        self.tool_reserve = 0
        self.tools = [t for t in self.tools if t.get("name") not in PUBLIC_TOOLS | {"writing_method", "prepare_collection", "prepare_works"}]
        return True

    def manual_plan(self, context):
        from .onedit.context import REPORT_STYLE
        proof = context.get("writing") or {}
        if proof.get("kind") in ("personal", "studio"):
            # These guides are loaded later, under the skill owner and edition grant.
            return None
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
        context["guide"] = plan.writing
        return plan

    def view(self):
        start = time.monotonic()
        if self.limit:
            if self.limit.mode == "files" and not getattr(self.store, "branch_files", ()):
                raise PermissionError("conflicting_source_scope")
            doc = getattr(self.params, "onedit", None)
            writing = (doc or {}).get("writing") or {}
            # Admission marks only the checked, attachment-free public edition.
            outside_scope = (writing and writing.get("kind") not in ("builtin", "studio")
                             and not (writing.get("kind") == "personal" and writing.get("restrictedStarter") is True))
            if (self.params.web or (doc and doc.get("mode") not in ("file", "compose"))
                    or (self.limit.mode != "conversation" and (self.params.target or outside_scope))):
                raise PermissionError("conflicting_source_scope")
        # The validated selection carries the title even when the user simply
        # says "write this up". Do not use the attached source as a style cue.
        context = self.params.onedit or {}
        self.evidence.writing_title = context.get("writing", {}).get("title", "")
        frames = super().view()
        if self.access.collection_enabled and self.access.collection_choices is not None:
            self.access.collection_choices.annotate(frames)
        if partial_answer := getattr(self.store, "partial_answer", None):
            from .partial import prepare
            prepare(frames[-1], partial_answer)
        if self.writing and (method := self.writing.refine(self.evidence)):
            for index, tool in enumerate(self.tools):
                if tool.get("name") == "writing_method":
                    self.tools[index] = method
                    break
            else:
                # A semantic match may be the first eligible writing method.
                self.tools.append(method)
            self.tool_reserve = max(self.tool_reserve, self.writing.reserve)
            self.menu_saving = 0
            self._tool_settings()
        if getattr(self.store, "references", None) and self.store.references.original_file:
            from .recall import prepare_comparison
            prepare_comparison(self.evidence, frames)
        scope = getattr(self.store, "references", None)
        if (self.light_menu and scope and not (scope.original_file or scope.history or scope.documents or scope.linked)
                and not self.params.target and not getattr(self.params, "onedit", None)):
            from .reference_scope import defer_attachments
            self.deferred_files = defer_attachments(frames)
        from .packing import paired_changes
        paired_changes(frames[-1].records)
        if records := getattr(self.store, "connector_records", None):
            from .connectors import add_passages
            add_passages(self, frames[-1], records)
        context = getattr(self.params, "onedit", None)
        if context:
            # One turn only, before the existing budget fit. Never replay selection handles.
            from .onedit.context import document_frame
            plans = {}
            if context.get("writing", {}).get("kind") == "personal" and "guide" not in context:
                from .writing.personal import manual
                context["guide"], proof = manual(self.evidence, context["writing"], self.row["question"], plans=plans)
                context["writing"].update(proof)
                if plans:
                    context["_skillPlan"] = plans[proof["key"]]
            if "_trial" in context:
                from .writing.personal import trial
                context["guide"], context["_review"] = trial(
                    self.evidence, context["_trial"], context["_check_selection"], self.row["question"], context.get("_skillPlan"))
            if plan := context.get("_skillPlan"):
                proof = context["writing"]
                if stages.local_edit(self.row["question"]):
                    context["guide"] = self.config.get("revision_guide", REVISION)
                    proof.update(delivery="revision", singlePass=True)
                else:
                    self.document_plan = plan
                    plan.record(proof)
                    proof["delivery"] = "document"
                    if not plan.single_pass and proof.get("style") == "public-report":
                        from .onedit.context import REPORT_STYLE
                        context["style"] = REPORT_STYLE
                proof["deliveredSha256"] = digest(context["guide"].encode())
            elif context.get("writing", {}).get("style") == "press" and stages.local_edit(self.row["question"]):
                context["writing"]["delivery"] = "revision"
            if context.get("writing", {}).get("style") == "spoken" and "guide" in context:
                context["guide"] = speech.apply(context["guide"], context["writing"],
                                                self.row["question"], frames[-1].records)
            if context.get("writing", {}).get("studio") != "control":
                frames[-1] = document_frame(frames[-1], context, config=self.config, lookup=bool(self.writing and self.writing.methods))
        if self.writing and self.writing.methods:
            self.writing.annotate(frames, document=bool(context))
        if self.light_menu:
            from .reference_scope import plain_history
            plain_history(self.store, self.params, frames,
                          branch_only=self.only_conversations and self.evidence.branch_only)
        self.context_seconds += time.monotonic() - start
        return frames

    def request_tools(self, items, *, final=False):
        menu = self._request_tools(items, final=final)
        if lookup := self.access.public_lookup:
            if self.access.live_connection:
                menu = [t for t in menu if t.get("name") not in PUBLIC_TOOLS]
            return lookup.menu(menu, self.row["question"])
        return menu

    def _request_tools(self, items, *, final=False):
        if final and self.access.tool_menu:
            return []
        # Local evidence can precede a web search, never the reverse.
        if self.access.public_only:
            if self.access.public_lookup and self.access.public_lookup.hits:
                return [t for t in self.tools if t.get("name") in PUBLIC_TOOLS]
            return [search_web.TOOL] if self.access.gateway else []
        menu = self.tools
        if self.access.works_plan:
            menu = [t for t in menu if t.get("name") != "prepare_works"]
        if self.access.plan:
            menu = [t for t in menu if t.get("name") != "prepare_collection"]
        from .reference_scope import address_requested, recall_requested, self_contained
        local_text = (not self.evidence.lookup_store and self.local_collections_only
                      and self_contained(self.store, self.params, items))
        branch_text = (self.only_conversations and self.evidence.branch_only
                       and not (self.params.target or self.params.correction or self.params.onedit)
                       and self.access.tool_menu
                       and _complete_dialogue(self.store, items, allow_tools=True))
        timed = False
        if branch_text:
            from .sources import timestamp
            # Check the packed history, not the frames before budgeting. Only
            # trust the server-created field, never a match inside user text.
            timed = all(
                row["id"] in self.evidence.timed_turns or (
                    len(question["content"]) > 1 and question["content"][0].get("text") ==
                    BOUNDARY + dump([{"turn": row["id"], "at": timestamp(row["created"])}]))
                for row, question in zip(self.store.rows, items[::2])
            )
        if branch_text and self.access.tool_menu and "sources" in self.access.tool_menu.opened and not timed:
            branch_text = False
        if (local_text or branch_text) and not address_requested(self.params.text, timestamps_visible=timed):
            # All searchable text survived packing. Hide every way of reopening
            # it, including the indirect sources group in request_tools.
            menu = [t for t in menu if t.get("name") not in {"search", "search_in", "read", "related"}]
        if self.access.live_connection:
            menu = [tool for tool in menu if tool.get("name") != "search_web" and tool.get("type") != "web_search"]
        reading = getattr(self.evidence, "reading", None)
        if reading and reading.docs and not reading.summary():
            menu = [dict(tool, description=tool["description"].replace(UNREAD, _COMPLETE))
                    if tool.get("name") == "read" else tool for tool in menu]
        if self.writing and self.writing.delivered:
            menu = self.writing.remaining(menu)
        if SOLAR.matches(self.provider.key):
            manual = (getattr(self.params, "onedit", None) or {}).get("writing", {})
            if manual.get("kind") == "personal":
                menu = _solar_skill_tools(menu, complete=False, delivered=True)
            elif self.writing and any(k.startswith("personal-") for k in self.writing.methods):
                complete = bool(self.writing.personal_source and self.only_conversations
                                and not recall_requested(self.params.text)
                                and _complete_dialogue(self.store, items))
                delivered = any(p["kind"] == "personal" for p in self.writing.delivered.values())
                selected_last = complete and self.params.target == self.store.rows[-1]["id"]
                menu = _solar_skill_tools(menu, complete=complete, delivered=delivered, selected_last=selected_last)
        if self.access.changes and getattr(self.store, "common", False):
            menu = [memory.remaining_changes(t) if t.get("name") == "personal_memory" else t for t in menu]
        if self.access.tool_menu:
            # A late menu request can use the same single setup allowance as an early one.
            if reading is None and items:
                reading = Reading(items[-1], self.evidence.readable_files)
            # Hide both routes to rereading a fully delivered new document.
            # Preserve explicit source checks, incomplete reads and connectors.
            if (getattr(self.store, "attachment_search", False) and not self.custom_sources
                    and not self.store.rows and not self.store.explicit_target and not self.limit
                    and (self.evidence.writing_title or (self.writing and self.writing.methods))
                    and "sources" not in self.access.tool_menu.opened
                    and reading and reading.docs.keys() == set(self.params.files) and not reading.summary()
                    and not address_requested(self.params.text)):
                menu = [t for t in menu if t.get("name") not in {"search", "search_in", "read", "related"}]
            menu = self.access.tool_menu.select(menu, unread=self.deferred_files or bool(reading and reading.summary()),
                                                last=self.tool_round >= 3 and bool(self.setup_rounds))
        return menu

    def tool_round_limit(self):
        # Independent evidence paths can require lookup, schema, values and
        # then a local comparison. Keep the same model, token cap and deadline.
        lookup = self.access.public_lookup
        if lookup and lookup.combined:
            return 6
        return super().tool_round_limit()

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

    def press_author(self, items):
        proof = (getattr(self.params, "onedit", None) or {}).get("writing", {})
        if self.writing:
            applied = self.writing.deliveries(items)
            if applied:
                if len(applied) != 1:
                    return False
                proof = next(iter(applied.values()))
        return bool(proof) and proof.get("style") == "press" and proof.get("delivery") not in ("revision", "multiple")

    def _use_model_guidance(self):
        # Resolve again after a writing method is delivered within this turn.
        return not self.defer_author_defaults or bool(self.writing and (self.writing.returned or self.writing.delivered))

    async def measure(self, items, caps, bound, *, formatting=False):
        if formatting and (self.managed or getattr(self.store, "document_editor", None)):
            # The per-turn adapter copy keeps author-only additions out of editing.
            self.provider.instructions = self.common_guide
        elif self.managed and self.press_author(items):
            self.provider.instructions = self.common_guide if self.evidence.refs or not self.conditional_citations else self.base_guide
        elif self.conditional_citations:
            guide = self.common_guide if self.evidence.refs else self.base_guide
            if self.evidence.deletion_confirmed:
                guide += _DELETION_STATUS
            # Re-evaluate after packing and tool calls. A selected author or
            # editor receives its own instructions, never these chat defaults.
            if not (self.writing and (self.writing.returned or self.writing.delivered)):
                guide += self.wording_guide
                if self.dialogue_guide and any(i.get("role") == "assistant" and i.get("content") for i in items):
                    guide += self.dialogue_guide
            self.provider.instructions = guide + (self.instruction_suffix if self._use_model_guidance() else "")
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

    async def consume_stream(self, events, replace_partial):
        if previous := getattr(self.store, "partial_answer", None):
            from .partial import joined
            events = joined(events, previous["unfinished_answer"])
        result = await super().consume_stream(events, replace_partial)
        await self._check_transcript()
        return result

    async def attempt(self, items, final, cap, count, **options):
        if getattr(self, "context_refs", None) and items[-1].get("role") == "user":
            from .recall import comparison_receipt
            self.source_comparison = comparison_receipt(self.evidence, items, self.context_refs)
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
        if plan and plan.single_pass:
            plan = None  # Stream and persist the selected author’s answer directly.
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
        if (self.params.web or self.answer or any(options.values())
                or result.get("status") != "completed" or result.get("output") != []
                or result.get("finish_reason") != "stop" or result.get("discarded_tool_markup")
                or items[-1].get("type") != "function_call_output"
                or self.receipts[-1]["first_delta_seconds"] is not None
                # The menu can close before the round limit is reached.
                or (not final and self.request_tools(items))):
            return result
        from .core.inkling import WRITING_ROUTES
        profile = getattr(self.provider, "profile", None)
        if (profile is None or getattr(profile, "model", None) != "thinkingmachines/inkling-2-small"
                or profile.platform != "OpenRouter" or profile.route not in WRITING_ROUTES
                or result.get("model") not in {profile.model, profile.version}
                or str(result.get("provider")).casefold() != WRITING_ROUTES[profile.route].casefold()):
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

    async def _check_transcript(self, *, final=False):
        if not getattr(self.store, "private_transcript", False):
            return
        if not getattr(self, "_transcript_denied", False):
            from .clovanote_source import revalidate
            try:
                await asyncio.to_thread(revalidate, self, final)
                return
            except PermissionError:
                self._transcript_denied = True
        if not final:
            raise PermissionError("permissions_changed")

    async def _attempt(self, *args, buffer=False, **kwargs):
        await self._check_transcript()
        if getattr(self.store, "private_transcript", False):
            await self.emit("phase", "source_private")
        # Do not concatenate the private working draft and the formatted answer in SSE.
        if not (self.drafting or buffer):
            return await super().attempt(*args, **kwargs)
        send = self.emit
        stage = "draft" if self.drafting else "format"
        last_update = 0.0
        async def progress(event, data) -> None:
            nonlocal last_update
            if event != "delta":
                await send(event, data)
            elif data and time.monotonic() - last_update >= 1:
                # Never expose private draft text or an uncommitted replacement.
                last_update = time.monotonic()
                await send("writing_progress", {"stage":stage, "chars":len(self.answer)})
        self.emit = progress
        try:
            return await super().attempt(*args, **kwargs)
        finally:
            self.emit = send

    async def save(self, kind, items):
        await self._check_transcript()
        if kind == "input" and items:
            self.evidence.reading = Reading(items[-1], self.evidence.readable_files)
        if kind == "tool" and items:
            self.access.accept_result(items[0])
            if self.writing:
                self.writing.accept(items[0])
        if kind == "input" and items and getattr(self.store, "common", False):
            from .recall import input_receipts
            self.context_refs, self.memory_refs = input_receipts(self.evidence, items[-1])
        if self.drafting and kind == "output" and not any(x.get("type") == "function_call" for x in items):
            # Do not replay an intermediate assistant version or its opaque
            # reasoning. The visible draft has a separate, owner-bound item.
            return
        await super().save(kind, items)
        if kind == "tool" and items and self.access.public_call:
            self.access.public_call = None
            result = json.loads(items[0]["output"])
            await self.emit("phase", "public_results" if result.get("results") else "public_unverified")

    async def execute(self):
        self.setup_seconds = time.monotonic() - self.started_at
        await super().execute()
        if not self.drafting or not self.active_plan or self.status != "completed":
            return
        await edit_draft(self)

    def guard(self, db):
        super().guard(db)
        if shared := getattr(self.store, "shared_space", None):
            from .sharing import space_proof
            if space_proof(db, self.owner, shared[0], self.evidence.scope.destination) != shared[1]:
                raise PermissionError("permissions_changed")
        if getattr(self, "_transcript_denied", False):
            raise PermissionError("permissions_changed")
        if (self.active_plan or getattr(self.store, "private_transcript", False)) and db.execute(
                "SELECT 1 FROM run_leases WHERE turn=? AND cancelled=1", (self.turn,)).fetchone():
            raise PermissionError("stopped")
        common = getattr(self.store, "common", False)
        if common or hasattr(self.store, "memory_at_start") or hasattr(self.store, "manual_revision"):
            from .web_access import turn_revisions
            memories, manual_revision, files = turn_revisions(db, self.owner)
            if common:
                from .file_access import check_run
                check_run(db, self, current_revision=files)
            if hasattr(self.store, "memory_at_start") and self.store.memory_at_start != memories:
                raise PermissionError("memory_changed")
            if hasattr(self.store, "manual_revision") and self.store.manual_revision != manual_revision:
                used = self.evidence.used_memories.copy()
                if used and not used.issubset(m["id"] for m in self.evidence.memory_rows(db)):
                    raise PermissionError("memory_changed")
        context = getattr(self.params, "onedit", None)
        manual = (context or {}).get("writing", {})
        if manual.get("kind") == "personal":
            check_selection(db, self.owner, manual, "manual")
        elif manual.get("kind") == "builtin" and not manual.get("submissions"):
            from .writing import preferences
            if preferences.modes(db, self.owner, [manual["key"]]).get(manual["key"]) == "off":
                raise PermissionError("permissions_changed")
        if self.writing:
            self.writing.guard(db)
        if self.form or (context and "_check_selection" in context):
            from fastapi import HTTPException
            from .onedit import checkpoints
            try:
                if self.form:
                    checkpoints.guard(db, self.form["_session"], turn_store=self.store)
                elif context is not None:
                    context["_check_selection"](db)
                else:
                    raise PermissionError("editor_changed")
            except HTTPException:
                raise PermissionError("editor_changed") from None
        if getattr(self.store, "note_revisions", None):
            from .work_memo import load
            from .workspace import spaces
            allowed = spaces(db, self.owner, "", True)
            if any(s not in allowed or load(db, self.owner, s)["revision"] != revision
                   for s, revision in self.store.note_revisions.items()):
                raise PermissionError("permissions_changed")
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
        if lookup := getattr(self.store, "public_lookup", None):
            lookup.guard(db)
        if getattr(self.store, "connector_records", None) or getattr(self.store, "connector_grants", None):
            from .connectors import guard
            guard(db, self)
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
        if getattr(self.store, "common", False) and self.receipts:
            from .backend.request_models import intent
            from .recall_privacy import chat_local
            # Later replies in this branch can repeat the temporary material.
            if chat_local(intent(self.row["question"])[0]) or any(
                    '"chatLocal":true' in r["receipts"] for r in self.store.rows):
                self.receipts[-1].update(chatLocal=True, learningOff=True)
        if self.receipts and (self.row["workspace"] or getattr(self.store, "note_revisions", None)):
            self.receipts[-1]["workspaceNoteUsed"] = self.evidence.used_workspace_note
        if getattr(self, "context_refs", None) and self.receipts:
            self.receipts[-1]["contextReferences"] = self.context_refs
            if self.source_comparison and self.status == "completed":
                self.receipts[-1]["sourceComparison"] = self.source_comparison
        reading = getattr(self.evidence, "reading", None)
        if reading and self.receipts and (missing := reading.summary()):
            self.receipts[-1]["attachmentGaps"] = missing
        if self.receipts and getattr(self.store, "editor_origins", None):
            self.receipts[-1]["documentOrigins"] = sorted(self.store.editor_origins)
        from .shared import inherit_turn
        inherit_turn(db, self)
        if self.status == "completed" and self.receipts:
            from .tool_market_store import delivered_skills
            delivered_skills(db, self.owner, self.receipts)
        if records := getattr(self.store, "connector_records", None):
            from .connectors import persist
            persist(db, self, records)
            if self.access.public_lookup:
                self.access.public_lookup.record_use(db)
        memory.commit(self, db)
        if getattr(self.store, "common",False) and self.store.auto_memory:
            from .daily import enqueue
            enqueue(db, self)
        if self.status == "completed" and self.receipts and self.access.works_plan and not self.access.public_only:
            self.receipts[-1]["worksPlan"] = self.access.works_plan
        if self.receipts and self.access.plan and not self.access.public_only:
            self.receipts[-1]["collectionPlan"] = self.access.plan
        # Only a successfully committed private trial may display its excerpts.
        # Cancelled runs (including permission changes) never retain review text.
        context = getattr(self.params, "onedit", None)
        if context and "_review" in context:
            context["writing"].update(materials=context["_review"], deliveredSha256=digest(context["guide"].encode()))
        if self.status == "completed" and self.receipts and self.memory_refs:
            self.receipts[-1]["memoryReferences"] = self.memory_refs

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
        if self.access.changes and self.status != "completed":
            self.answer = ""
        if self.drafting or (self.status == "cancelled" and any(
                r.get("operation") == "policy_format" for r in self.receipts)):
            # Neither buffered pass has been accepted as a visible answer.
            self.answer = ""
        # Keep the explicit one-turn display choice with the existing receipt,
        # never in the model history, memory or a preference for the next turn.
        context = getattr(self.params, "onedit", None)
        mode = getattr(self.params, "writing_mode", None)
        document = context.get("mode") if context else None
        if context and context.get("_autoSelection"):
            from .onedit.context import selection_result
            document = "ask"
            if self.status == "completed":
                document, self.answer = selection_result(self.answer, context["data"]["selection"])
            else:
                self.answer = ""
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
        if self.status == "completed" and self.receipts:
            speech.record(self.receipts, self.answer)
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
        if self.receipts and getattr(self.params, "resume_of", None):
            self.receipts[0]["resumeOf"] = self.params.resume_of
        if self.receipts:
            self.receipts[-1]["postSeconds"] = round(time.monotonic()-post_start, 3)
        if getattr(self.store, "private_transcript", False):
            if self.status == "completed":
                await self.emit("phase", "source_recheck")
            else:
                self.answer = ""
            await self._check_transcript(final=True)
        await super().finish()


async def generate(store, owner, turn, params, provider, emit, *, skills=()):
    """In-process entry. Source discovery needs no separate model call."""
    factory = partial(Run, skills=registered(skills))
    with nemotron.selected():
        await engine.generate(store, owner, turn, params, provider, emit, run_factory=factory)
